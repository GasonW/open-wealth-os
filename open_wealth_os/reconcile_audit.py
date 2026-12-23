"""Reconcile settled cash against independent snapshots and external capital against transfers."""
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .i18n import account_label
from .storage import decimal
from .trades import ZERO, portfolio, trade_cash_amount
from .valuation import (account_valuations, mmf_yield,
                        nav_conflict, verified_snapshots)

from .accounts import brokerage_accounts, fund_accounts, unledgered_accounts
from .opening import increments, epoch

LIQUID_SNAPSHOT_TYPES = {"cash", "mmf"}
CASH_COMPONENTS = (
    "DEPOSIT", "WITHDRAWAL", "FX", "BUY_STOCK", "SELL_STOCK",
    "DIVIDEND", "DIVIDEND_TAX", "INTEREST", "FEE", "FUND_SWEEP",
)
CAPITAL_TYPES = {"DEPOSIT", "WITHDRAWAL"}
PAIRED = {"已平账", "跨币种已平账"}
TOLERANCE = Decimal("1.00")


def cash_conservation(trades, flows, snapshots, through, opening_balances=None, *, store=None):
    """Compare each verified snapshot date with actual settlements through that date."""
    initial, starts = epoch(store, through, opening_balances)
    ignored = unledgered_accounts(store) if store else set()
    observations = defaultdict(list)
    for row in snapshots:
        if (row["type"] in LIQUID_SNAPSHOT_TYPES and row["date"] <= through
                and row["verification_status"].startswith("verified_")
                and row["account_id"] not in ignored and row["date"] >= starts.get(row["account_id"], "")):
            observations[row["account_id"], row["currency"]].append(row)
    trade_book, flow_book = defaultdict(list), defaultdict(list)
    for row in trades:
        if row["side"] in {"BUY", "SELL"}:
            trade_book[row["account_id"], row["currency"]].append(row)
    for row in flows:
        flow_book[row["account_id"], row["currency"]].append(row)

    funded_accounts = starts.keys() | {r["account_id"] for records in (trades, flows) for r in records}
    output = []
    for (account, currency), rows in sorted(observations.items()):
        day = max(row["date"] for row in rows)
        # No opening or settled history exists to compare a first screenshot against.
        if store and account not in funded_accounts:
            continue
        # Combine balances observed on the same day, keeping the latest row per type.
        snapshot = {row["type"]: row for row in sorted(rows, key=lambda r: r["id"])
                    if row["date"] == day}
        cash = decimal(snapshot["cash"]["amount"]) if "cash" in snapshot else None
        mmf = decimal(snapshot["mmf"]["amount"]) if "mmf" in snapshot else None
        components = dict.fromkeys(CASH_COMPONENTS, ZERO)
        opening_mmf = ZERO
        for item in initial:
            if (item["account_id"], item["currency"]) == (account, currency):
                if item["kind"] == "cash":
                    components["OPENING"] = components.get("OPENING", ZERO) + decimal(item["opening_value"])
                elif item["kind"] == "mmf":
                    opening_mmf += decimal(item["opening_value"])
        for row in trade_book[account, currency]:
            if row["trade_date"] <= starts.get(account, ""):
                continue
            if row["trade_date"] <= day and (row["settle_date"] or row["trade_date"]) <= day:
                components[row["side"] + "_STOCK"] += trade_cash_amount(row)
        ambiguous = []
        has_sweep = False
        for row in flow_book[account, currency]:
            if row["date"] <= starts.get(account, "") or row["date"] > day or (row["settle_date"] or row["date"]) > day:
                continue
            kind = row["type"]
            if kind in components:
                components[kind] += decimal(row["amount"])
            if kind == "AMBIGUOUS":
                ambiguous.append(row)
            has_sweep |= kind == "FUND_SWEEP"

        # Trade settlements and broker subaccount migrations are reference rows.
        # Stock settlements are already represented by net_amount on the trade.
        ledger_free = sum(components.values(), ZERO)
        ledger_total = ledger_free + opening_mmf - components["FUND_SWEEP"]
        free_cash_mode = has_sweep and cash is not None
        ledger = ledger_free if free_cash_mode else ledger_total
        target = cash if free_cash_mode else (cash or ZERO) + (mmf or ZERO)
        diff = target - ledger
        ambiguous_net = sum((decimal(row["amount"]) for row in ambiguous), ZERO)
        output.append({
            "account_id": account, "currency": currency, "snapshot_date": day,
            "snapshot_ids": sorted(row["id"] for row in snapshot.values()),
            "mode": "free_cash" if free_cash_mode else "total_cash",
            "components": components, "snapshot_free_cash": cash, "snapshot_mmf": mmf,
            "snapshot_target": target, "ledger_free_cash": ledger_free, "ledger_total_cash": ledger_total,
            "ledger_calc": ledger, "diff": diff, "status": "已平账" if abs(diff) <= TOLERANCE else "待核查",
            "ambiguous_count": len(ambiguous), "ambiguous_net": ambiguous_net,
            "ambiguous_ids": sorted(row["id"] for row in ambiguous),
            "diff_if_ambiguous_included": diff - ambiguous_net,
        })
    return output


def transfer_audit(flows, market, through):
    """Pair explicit groups and report possible matches without changing the ledger."""
    rows = sorted((r for r in flows if r["date"] <= through and (r["settle_date"] or r["date"]) <= through),
                  key=lambda r: (r["date"], r["id"]))
    groups = defaultdict(list)
    for row in rows:
        if row["group_id"]:
            groups[row["group_id"]].append(row)
    paired_ids, transfers = set(), []
    for group_id, legs in sorted(groups.items()):
        accounts = {row["account_id"] for row in legs}
        if len(accounts) < 2 and not group_id.startswith("XFER-"):
            continue
        net = defaultdict(Decimal)
        incoming, outgoing = set(), set()
        for row in legs:
            amount = decimal(row["amount"])
            net[row["currency"]] += amount
            if amount > ZERO:
                incoming.add(row["account_id"])
            if amount < ZERO:
                outgoing.add(row["account_id"])
        crosses_accounts = any(a != b for a in incoming for b in outgoing)
        if len(legs) == 1:
            status = "单边孤立"
        elif len(net) == 1:
            status = "已平账" if crosses_accounts and sum(net.values()) == ZERO else "配对不平"
        else:
            status = "跨币种已平账" if crosses_accounts else "单边孤立"
            if crosses_accounts:
                converted = [(decimal(r["amount"]), market.fx(r["currency"], r["date"])) for r in legs]
                if all(fx is not None for _, fx in converted):
                    paid = -sum((amount * fx for amount, fx in converted if amount < ZERO), ZERO)
                    received = sum((amount * fx for amount, fx in converted if amount > ZERO), ZERO)
                    if abs(received - paid) > paid * Decimal("0.15"):
                        status = "跨币种金额异常"
        if status in PAIRED:
            paired_ids.update(row["id"] for row in legs)
        transfers.append({
            "group_id": group_id, "status": status, "accounts": sorted(accounts),
            "net_by_currency": dict(sorted(net.items())),
            "legs": [{key: row[key] for key in ("id", "date", "account_id", "currency", "type")}
                     | {"amount": decimal(row["amount"])} for row in legs],
        })

    capital = [row for row in rows if row["type"] in CAPITAL_TYPES and row["id"] not in paired_ids]
    deposits = defaultdict(list)
    for row in capital:
        amount = decimal(row["amount"])
        if row["type"] == "DEPOSIT" and amount > ZERO:
            deposits[row["currency"], amount].append(row)
    candidates = []
    for out in capital:
        amount = -decimal(out["amount"])
        if out["type"] != "WITHDRAWAL" or amount <= ZERO:
            continue
        for inc in deposits[out["currency"], amount]:
            if out["account_id"] == inc["account_id"] or (out["group_id"] and out["group_id"] == inc["group_id"]):
                continue
            days = abs((date.fromisoformat(inc["date"]) - date.fromisoformat(out["date"])).days)
            if days <= 3:
                candidates.append({
                    "status": "疑似未配对划转", "currency": out["currency"], "amount": amount, "days_apart": days,
                    "outflow_id": out["id"], "outflow_account": out["account_id"], "outflow_date": out["date"],
                    "inflow_id": inc["id"], "inflow_account": inc["account_id"], "inflow_date": inc["date"],
                })

    net_by_currency = defaultdict(Decimal)
    cny, missing_fx = ZERO, []
    for row in capital:
        currency, amount = row["currency"], decimal(row["amount"])
        net_by_currency[currency] += amount
        fx = market.fx(currency, row["date"])
        if fx is None:
            missing_fx.append(row["id"])
        else:
            cny += amount * fx
    totals = {
        "去重累计净投入": dict(sorted(net_by_currency.items())),
        "去重累计净投入_CNY": cny.quantize(Decimal("0.01")) if not missing_fx else None,
        "已折算净投入_CNY": cny.quantize(Decimal("0.01")),
        "缺汇率流水": missing_fx, "外部入出金笔数": len(capital),
        "已剔除内部划转组数": sum(row["status"] in PAIRED for row in transfers),
        "折算口径": "按各笔资金流水日期的账本汇率折算，疑似划转待确认后去重。",
    }
    return transfers, candidates, totals


def dashboard_differences(metrics):
    """Check displayed cents independently of the owner and asset-class grouping rules."""
    views = metrics["ownerViews"]
    active = [r for r in metrics["fundAndBondItems"] if r["active"] and r["valueCny"] is not None]
    for scope, view in views.items():
        amount = sum((decimal(r["valueCny"]) for r in active if scope == "all" or r["owner"] == scope), ZERO)
        stocks = decimal(view["stocksCny"])
        checks = {
            "基金与货基": amount - decimal(view["fundBondActiveCny"]),
            "投资合计": stocks + amount - decimal(view["investTotalCny"]),
            "金融资产": stocks + amount + decimal(view["otherCashCny"]) - decimal(view["financialCny"]),
            "投资分类": amount - sum(decimal(view[k]) for k in
                                   ("fundCny", "wmpCny", "goldCny", "otherFundCny", "mmfCny")),
        }
        for label, diff in checks.items():
            if diff:
                yield f"{scope} {label}", diff
    for key in ("financialCny", "investTotalCny", "fundBondActiveCny", "netWorthCny", "otherCashCny"):
        diff = decimal(views["all"][key]) - sum(decimal(v[key]) for k, v in views.items() if k != "all")
        if diff:
            yield f"家庭成员合计 {key}", diff
    diff = decimal(metrics["fundAndBondActiveCny"]) - decimal(views["all"]["fundBondActiveCny"])
    if diff:
        yield "在持基金合计", diff
    items = metrics["householdAllocation"]
    diff = sum((decimal(r["valueCny"]) for r in items), ZERO) - decimal(metrics["householdAllocTotalCny"])
    if diff:
        yield "穿透分类合计", diff
    allocation = metrics["allocByOwner"]
    for scope, view in allocation.items():
        diff = sum((decimal(r["valueCny"]) for r in view["items"]), ZERO) - decimal(view["totalCny"])
        if diff:
            yield f"{scope} 分类合计", diff
    diff = decimal(allocation["all"]["totalCny"]) - sum(decimal(allocation[k]["totalCny"]) for k in allocation if k != "all")
    if diff:
        yield "家庭成员配置合计", diff


def _dashboard_metrics(store, trades, actions, flows, snapshots, market, through, values):
    from .dashboard_html import investment_metrics
    from .reports import household_assets

    positions, _ = portfolio(trades, actions, flows, market, through, store=store)
    household = household_assets(store, snapshots, positions, market, through, valuations=values)
    active, total = [], ZERO
    for (account, venue, code, currency), position in positions.items():
        if position.shares <= ZERO:
            continue
        quote, fx = market.price((venue, code, currency), through), market.fx(currency, through)
        if quote and fx is not None:
            amount = position.shares * quote[1] * fx
            total += amount
            active.append({"accountId": account, "code": code, "valueCny": amount})
    return investment_metrics(store, through, household, active, total, ZERO, market, snapshots, flows)


def audit_all(store, trades, actions, flows, snapshots, market, through, *, performance=None,
              metrics=None, transfers=None):
    """Return actionable P0 findings. Snapshot checks use observations available on each date."""
    from .performance import annual_performance

    through = str(through)
    issues = []

    def flag(code, message, **fields):
        issues.append({"code": code, "severity": "P0", "message": message, **fields})

    values = account_valuations(store, trades, actions, flows, snapshots, market, through)
    stocks = brokerage_accounts(store) if store else {r["account_id"] for r in trades}
    funds = fund_accounts(store) if store else set()
    for account in sorted(stocks | funds):
        v = values[account]
        if v.snapshot_stale or (account in funds and v.latest_activity_date and not v.verified_snapshot_date):
            flag("A05" if account in funds else "A01",
                 f"{account} 最近变动 {v.latest_activity_date} 未被净值快照覆盖（{v.verified_snapshot_date or '缺失'}）",
                 account_id=account, snapshot_date=v.verified_snapshot_date, activity_date=v.latest_activity_date)

    observations = defaultdict(list)
    for row in snapshots:
        if (row["date"] <= through and row["verification_status"].startswith("verified_")
                and row["type"] in {"mmf", "account_net"}):
            observations[row["date"]].append(row)
    for day, rows in sorted(observations.items()):
        for (account, currency), row in verified_snapshots(rows, "mmf", day).items():
            gain = mmf_yield(row, flows)
            if gain is not None:
                principal = decimal(row["amount"]) - gain
                if gain < -50 or gain > max(3000, abs(principal) * Decimal("0.25")):
                    flag("A03", f"{account} {day} {currency} 货基隐含收益 {gain:+,.2f} 异常",
                         account_id=account, snapshot_date=day, currency=currency, implied_yield=gain,
                         net_sweep_principal=principal)
        nets = verified_snapshots(rows, "account_net", day)
        if not nets.keys() & stocks:
            continue
        on_day = values if day == through else account_valuations(store, trades, actions, flows, snapshots, market, day)
        for account in sorted(nets.keys() & stocks):
            v = on_day[account]
            if not nav_conflict(v):
                continue
            diff = v.unexplained_diff_cny
            flag("A02", f"{account} {day} 账户净值差额 ¥{diff:+,.2f}", account_id=account,
                 snapshot_date=day, unexplained_diff_cny=diff)

    if store is not None:
        if performance is None:
            performance = annual_performance(store, trades, actions, flows, snapshots, market, through)
        residual = performance["attribution"]["pnl_buckets"]["汇率与残差影响_CNY"]
        nav = performance["summaries"]["股票"]["end_nav_cny"]
        if residual is not None and abs(decimal(residual)) > max(30000, abs(decimal(nav)) * Decimal("0.08")):
            flag("A04", f"汇率与残差影响 ¥{residual:+,.2f} 超出容差", residual_cny=residual)
        if metrics is None:
            metrics = _dashboard_metrics(store, trades, actions, flows, snapshots, market, through, values)
        for label, diff in dashboard_differences(metrics):
            flag("A06", f"看板 {label} 差额 ¥{diff:+,.2f}", diff_cny=diff)
    if transfers is None:
        transfers = transfer_audit(flows, market, through)[0]
    for row in transfers:
        if row["status"] == "跨币种金额异常":
            flag("A09", f'划转 {row["group_id"]} · {row["status"]}', group_id=row["group_id"])
    return issues


def reconcile_audit(trades, flows, snapshots, market, through, *, store=None, actions=None, performance=None):
    _, trades, flows, snapshots = increments(store, through, trades, flows, snapshots)
    accounts = cash_conservation(trades, flows, snapshots, through, store=store)
    transfers, candidates, totals = transfer_audit(flows, market, through)
    if actions is None:
        actions = store.read("corporate_actions") if store else []
    findings = audit_all(store, trades, actions, flows, snapshots, market, through,
                         performance=performance, transfers=transfers)
    return {
        "截至": through, "账户资金守恒": accounts, "跨账户划转互验": transfers,
        "去重净投入汇总": totals, "未配对疑似划转": candidates,
        "异常项": {
            "统一审计": findings,
            "账户资金守恒": [r for r in accounts if r["status"] != "已平账"],
            "跨账户划转互验": [r for r in transfers if r["status"] not in PAIRED],
            "未配对疑似划转": candidates,
        },
    }


def audit_messages(store, audit, trades):
    brokers = brokerage_accounts(store) | {row["account_id"] for row in trades}
    anomalies = audit["异常项"]
    for issue in anomalies.get("统一审计", ()):
        yield f'{issue["severity"]} {issue["code"]} · {issue["message"]}'
    for row in anomalies["账户资金守恒"]:
        if row["account_id"] in brokers:
            yield (f'{account_label(row["account_id"], store)} {row["currency"]} '
                   f'资金守恒差额 {row["diff"]:+,.2f}（{row["snapshot_date"]}，'
                   f'待归类 {row["ambiguous_count"]} 笔，净额 {row["ambiguous_net"]:+,.2f}）')
    for row in anomalies["跨账户划转互验"]:
        if row["status"] != "跨币种金额异常":
            yield f'划转 {row["group_id"]} · {row["status"]}'
    for row in anomalies["未配对疑似划转"]:
        source = account_label(row["outflow_account"], store)
        target = account_label(row["inflow_account"], store)
        yield (f'疑似未配对划转 {source} → {target} {row["currency"]} {row["amount"]:,.2f}'
               f'（{row["outflow_date"]} / {row["inflow_date"]}，{row["outflow_id"]} / {row["inflow_id"]}）')
