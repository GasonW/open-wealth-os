"""Deterministic localized Markdown views and mobile-first HTML dashboard generation."""
from __future__ import annotations

import os
import re
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from . import home, notes, updater
from .dashboard_html import build_dashboard_payload, render_dashboard_html
from .freshness import freshness_report
from .i18n import (
    CURRENCY_SYMBOLS,
    account_label,
    asset_display,
)
from .market import MarketData
from .performance import performance_report
from .plans import inventory, mirror
from .reconcile_audit import LIQUID_SNAPSHOT_TYPES, reconcile_audit
from .signals import collect_signals, holding_values
from .events import event_view, reconcile_events
from .accounts import included, account_owner
from .opening import epoch, increments
from .storage import BOOK, EXPENSES, MARKETS, REPORTS, FinanceError, atomic_write, decimal
from .sync import sync
from .trades import ZERO, merged_positions, portfolio
from .valuation import account_valuations, observed_holdings
from .vault_bridge import (
    EXPENSE_FILE, OBSOLETE_MARKDOWN, OBSOLETE_PERIOD_REPORTS, PERIOD_REPORTS,
    mirror_generated_views, write_generated, write_sync_notice,
)
from .weekly_curve import weekly_household_series, weekly_stock_series

def number(value, places=2):
    if value is None:
        return "-"
    return format(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), f",.{places}f")


def plain_number(value, places=2):
    if value is None:
        return "-"
    return format(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), f".{places}f")


def money(value, currency, places=2):
    if value is None:
        return "-"
    q = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    sym = CURRENCY_SYMBOLS.get(currency, f"{currency} ")
    sign = "-" if q < 0 else ""
    return f"{sign}{sym}{abs(q):,.{places}f}"


def shares(value):
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def position_rows(positions, market_data, through, store=None):
    """Structured rows used by `fin context`."""
    result = []
    for key, p in sorted(positions.items()):
        account, market, code, currency = key if len(key) == 4 else ("合并", *key)
        quote = market_data.price((market, code, currency), through)
        price = quote[1] if quote else None
        current_val = price * p.shares if price is not None else ZERO if not p.shares else None
        fx = market_data.fx(currency, through)
        value_cny = current_val * fx if current_val is not None and fx else None
        unrealized = current_val - p.cost if current_val is not None else None
        unrealized_cny = value_cny - p.cost_cny if value_cny is not None and not p.missing_fx else None
        cumulative = p.realized + unrealized + p.dividends if unrealized is not None else None
        cumulative_cny = p.realized_cny + unrealized_cny + p.dividends_cny if unrealized_cny is not None else None
        flags = []
        if p.missing_cost:
            flags.append(f"卖出成本覆盖不足 {shares(p.oversold)} 股")
        if p.missing_fee:
            flags.append("手续费待核")
        if p.missing_fx or fx is None:
            flags.append("缺汇率")
        if current_val is None:
            flags.append("缺报价")
        if p.missing_cost:
            cumulative = cumulative_cny = unrealized_cny = None
        result.append({
            "账户": account_label(account, store),
            "市场": market,
            "代码": code,
            "名称": asset_display(store, code, market) if store else code,
            "币种": currency,
            "持股数": shares(p.shares),
            "含费均价": plain_number(p.cost / p.shares if p.shares and not p.missing_cost else None, 4),
            "最新价": plain_number(price, 4),
            "报价日期": quote[0] if quote else "-",
            "当前市值_CNY": plain_number(value_cny),
            "浮动损益_CNY": plain_number(unrealized_cny),
            "已实现损益_CNY": plain_number(None if p.missing_fx or p.missing_cost else p.realized_cny),
            "净分红_CNY": plain_number(None if p.missing_fx else p.dividends_cny),
            "累计损益_CNY": plain_number(cumulative_cny),
            "提示": "；".join(flags) or "正常",
        })
    return result


def expense_summary(entries, market, start=None, end=None):
    totals = {"income": ZERO, "expense": ZERO}
    categories = defaultdict(Decimal)
    missing = []
    rows = [r for r in entries if (not start or r["date"] >= start) and (not end or r["date"] <= end)]
    for row in rows:
        fx = market.fx(row["currency"], row["date"])
        if fx is None:
            missing.append(row["id"])
            continue
        amount = decimal(row["amount"]) * fx
        totals[row["type"]] += amount
        categories[row["type"], row["category"]] += amount
    return totals, categories, len(rows), missing


def gap_rows(snapshot_rows, trades, actions, flows, market_data, through, store=None):
    _, starts = epoch(store, through)
    ledger = starts.keys() | {r["account_id"] for r in trades if r["trade_date"] <= through}
    holdings = [r for r in snapshot_rows if r["account_id"] in ledger and r["date"] >= starts.get(r["account_id"], "") and r["type"] == "holding" and
                r["verification_status"] in {"verified_screenshot", "verified_statement"} and r["date"] <= through]
    latest = {}
    for row in sorted(holdings, key=lambda r: r["date"]):
        venue = row.get("market") or next((m for m, c in MARKETS.items() if c == row["currency"]), "")
        latest[row["account_id"], row["currency"], venue] = row["date"]
    observed = {}
    for row in holdings:
        venue = row.get("market") or next((m for m, c in MARKETS.items() if c == row["currency"]), "")
        key = row["account_id"], row["currency"], venue
        if row["date"] == latest[key]:
            observed[key + (row["code"],)] = row
    by_date = {day: portfolio(trades, actions, flows, market_data, day, store=store)[0] for day in set(latest.values())}
    result = []
    for (account, currency, venue), day in sorted(latest.items()):
        positions = by_date[day]
        codes = {r[3] for r in observed if r[:3] == (account, currency, venue)}
        codes.update(code for (a, m, code, c), p in positions.items()
                     if (a, c, m) == (account, currency, venue) and p.shares)
        for code in sorted(codes):
            row = observed.get((account, currency, venue, code))
            screenshot = decimal(row["quantity"]) if row else None
            calculated = positions[account, venue, code, currency].shares
            gap = screenshot - calculated if screenshot is not None else None
            result.append((account, code, shares(screenshot) if screenshot is not None else "未列出",
                           shares(calculated), shares(gap) if gap is not None else "待确认", day))
    return result


def household_assets(store, rows, positions, market, through, *, valuations=None):
    if valuations is None:
        valuations = account_valuations(store, store.read("trades"), store.read("corporate_actions"),
                                        store.read("cashflows"), rows, market, through)
    _, starts = epoch(store, through)
    rows = [r for r in rows if r["date"] >= starts.get(r["account_id"], "")]
    latest, detail = {}, {}
    for row in sorted(
        rows,
        key=lambda r: (r["date"], r["verification_status"] == "verified_statement", r["id"]),
    ):
        if row["date"] <= through and row["type"] != "holding":
            verified_family = (row["verification_status"].startswith("verified_")
                               if row["type"] in {"account_net", "account_display"} else None)
            # An account has only one total net value regardless of reporting currency (e.g. CNY vs HKD).
            currency_key = "" if row["type"] == "account_net" else row["currency"]
            key = row["account_id"], row["type"], currency_key, row["code"]
            latest[key + (verified_family,)] = row
            if row["verification_status"].startswith("verified_") or not detail.get(key, {}).get(
                "verification_status", ""
            ).startswith("verified_"):
                detail[key] = row
    by_account = defaultdict(list)
    for (account, *_), row in latest.items():
        by_account[account].append(row)
    ledger = starts.keys() | {a for a, *_ in positions}
    observed = observed_holdings(rows, through, ledger)
    for row in observed:
        by_account[row["account_id"]].append(row)
    securities, missing = defaultdict(Decimal), defaultdict(int)
    for (account, *_), value in holding_values(positions, market, through):
        if value is None:
            missing[account] += 1
        else:
            securities[account] += value

    summary = {"verified_cny": ZERO, "provisional_cny": ZERO, "accounts": [], "coverage": []}
    # A trade-only import has no opening cash balance. Preserve its holdings-only view.
    ledger_accounts = {a for a in valuations
                       if valuations[a].has_capital_flows and valuations[a].effective_nav_cny is not None}
    for account in sorted(by_account.keys() | securities.keys() | missing.keys() | ledger_accounts):
        if not included(store, account):
            continue
        rows = by_account[account]
        verified = [r for r in rows if r["verification_status"].startswith("verified_")]
        net = [r for r in verified if r["type"] == "account_net"]
        display = [r for r in verified if r["type"] == "account_display"]
        provisional = [r for r in rows if r["type"] in {"account_net", "account_display"}
                       and r["verification_status"].startswith("provisional_")]
        cash = [r for r in rows if r["type"] in LIQUID_SNAPSHOT_TYPES | {"holding"}]
        label = account_label(account, store)
        market_value = securities[account]

        def add(selected, basis, is_verified, *, position_amount=ZERO, difference=False, valuation=None):
            cny = valuation.effective_nav_cny if valuation else position_amount
            unknown = set()
            for row in ([] if valuation else selected):
                fx = market.fx(row["currency"], through)
                if fx is None:
                    unknown.add(row["currency"])
                else:
                    amount = decimal(row["amount"])
                    cny += (-abs(amount) if row["type"] == "liability" else amount) * fx
            if unknown:
                summary["coverage"].append(f"{label} {basis}缺少{'、'.join(sorted(unknown))}汇率")
            dates = "、".join(sorted({row["date"] for row in selected}))
            note = f"快照 {dates}" if dates else f"估值 {through}"
            if len(selected) == 1 and selected[0]["type"] in ("property", "liability") and selected[0].get("note"):
                note = f'{selected[0]["note"]}（{note}）'
            if valuation and valuation.snapshot_stale:
                note += f"；后续变动至 {valuation.latest_activity_date}，按账本估算"
                summary["coverage"].append(f"{label} {note}")
            if cny is None:
                summary["coverage"].append(f"{label} 缺报价或汇率，无法估值")
            elif difference and (market_value or missing[account]):
                note += f"；其中账本在持证券市值 {money(market_value, 'CNY')}（{through}）"
                if not unknown and not missing[account]:
                    note += f"；推算现金/其他差额 {money(cny - market_value, 'CNY')}"
            if selected and all(row["currency"] in unknown for row in selected) and not position_amount:
                amount_cny = None
            else:
                amount_cny = cny
            owner = (selected[0].get("owner") if selected else None) or account_owner(store, account)
            item_code = selected[0].get("code", "") if len(selected) == 1 else ""
            summary["accounts"].append({"account_id": account, "owner": owner, "account": label, "basis": basis,
                                        "code": item_code, "amount_cny": amount_cny, "verified": is_verified, "note": note})
            summary["verified_cny" if is_verified else "provisional_cny"] += cny or ZERO

        value = valuations.get(account)
        if value and (net or (account in ledger_accounts and not (display or provisional or cash))):
            verified_total = value.uses_snapshot and value.effective_nav_cny is not None
            add(net, "已核验账户净值" if verified_total else "账本估值", verified_total,
                difference=True, valuation=value)
        elif display:
            add(display, "已核验栏目资产", True, difference=True)
        elif provisional:
            totals = [r for r in provisional if r["type"] == "account_net"]
            add(totals or provisional, "口述/待核账户总额", False, difference=True)
        elif cash or market_value or missing[account]:
            basis = "账本持仓与现金" if cash else "账本持仓"
            groups = defaultdict(list)
            for item in cash:
                groups[item.get("owner") or account_owner(store, account)].append(item)
            default = account_owner(store, account)
            if market_value or missing[account]:
                groups.setdefault(default, [])
            for owner, selected in groups.items():
                securities_cny = market_value if owner == default else ZERO
                add(selected, basis, bool(selected and not securities_cny and not missing[account]
                                          and all(r in verified for r in selected)), position_amount=securities_cny)
        for kind, basis in (("property", "房产"), ("liability", "负债")):
            for row in (r for r in rows if r["type"] == kind):
                add([row], basis, row in verified)
        if missing[account]:
            summary["coverage"].append(f"{label}有 {missing[account]} 个在持标的缺报价或汇率")

    missing_accounts = [a["account"] for a in summary["accounts"] if a["amount_cny"] is None]
    summary["incomplete"] = bool(missing_accounts)
    summary["missing_accounts"] = missing_accounts
    summary["total_cny"] = summary["verified_cny"] + summary["provisional_cny"]
    summary["coverage"].insert(0, "汇总覆盖已登记资产与负债。账户总额优先取已核验快照，后续交易与入出金按账本估值，汇率取报告日。")
    summary["observed_holdings"] = [
        dict(accountId=r["account_id"], owner=r.get("owner") or account_owner(store, r["account_id"]),
             account=account_label(r["account_id"], store), code=r["code"], market=r["market"],
             currency=r["currency"], name=asset_display(store, r["code"], r["market"]),
             sharesNum=float(r["quantity"]), valueCny=decimal(r["amount"]) * fx if fx else None, cumCny=None)
        for r in observed if included(store, r["account_id"]) for fx in [market.fx(r["currency"], through)]
    ]
    summary["snapshot_items"] = [detail[key] for key in sorted(detail)]
    return summary


def vault_reports(store):
    # Legacy workspaces predate the marker and expect the numbered report tree.
    return bool(store.mirror_vault or store.settings.get("obsidian_root")
                or not (store.root / ".wealth-os.json").is_file())


def month_keys(store):
    if vault_reports(store):
        return period_keys(store.vault, 0, include_legacy=False)
    return period_keys(store.root, 0, include_legacy=False, plain=True)


def _dashboard_modules(store, payload, snapshots):
    """A recorded module can span several rows even when valuation selects one balance."""
    opening, _, _, balances = increments(store, payload["asOf"], [], [], snapshots)
    balances.extend(row | {"type": row["kind"]} for row in opening)
    cash = provident = property_recorded = False
    for row in balances:
        account = row["account_id"]
        if not included(store, account):
            continue
        kind = store.accounts.get(account, {}).get("kind")
        label = " ".join((account, account_label(account, store), row.get("code", ""), row.get("note", ""))).lower()
        if row["type"] == "property" or (row["type"] == "liability" and any(
                word in label for word in ("房贷", "住房贷款", "按揭", "mortgage", "home_loan"))):
            property_recorded = True
        elif row["type"] in {"cash", "account_net", "account_display", "account_nav"}:
            if "公积金" in label or "provident" in label:
                provident = True
            elif row["type"] == "cash" or kind in {"bank", "wallet"}:
                cash = True

    return dict(
        hasCash=cash, hasProvident=provident, hasProperty=property_recorded,
        hasSecurities=bool(payload["activeHoldings"] or payload["accountHoldings"]
                           or any(item["active"] for item in payload["fundAndBondItems"])),
        hasExpenses=bool(payload["expenseRows"]), hasPolicies=bool(payload["policies"]),
        hasFlows=bool(payload["allTrades"] or payload["allFlows"]),
    )


def current(store, data, market, through):
    trades, actions, flows = (store.read(name) for name in ("trades", "corporate_actions", "cashflows"))
    positions, cash = portfolio(trades, actions, flows, market, through, store=store)
    gaps = gap_rows(data["asset_snapshots"], trades, actions, flows, market, through, store=store)
    cards = inventory(store)

    perf = performance_report(store, trades, actions, flows, data["asset_snapshots"], market, through,
                              diagnostics=(store.state / "onboarding.json").exists())
    payload = dashboard_data(store, data, market, through, positions, gaps, cards, trades, flows, cash,
                             performance=perf)
    payload.update(versionHint=updater.hint(), analyses=notes.entries(store, limit=5, content=True))
    in_vault = vault_reports(store)
    folder, title, _, _ = PERIOD_REPORTS[0]
    payload["periodArchives"] = [(key, title, f"{folder if in_vault else home.MONTHS}/{key}_{title}.html")
                                 for key in sorted(month_keys(store), reverse=True)]
    prefix = f"vault/{REPORTS}/"
    atomic_write(store.root / home.NAME, render_dashboard_html(
        payload, report_prefix=prefix, archive_prefix=prefix if in_vault else ""))
    if in_vault:
        atomic_write(store.root / "reports/dashboard.html",
                     render_dashboard_html(payload, report_prefix="../" + prefix))
    else:
        home.compatibility_link(store)
    # A byte-identical build still acknowledges changed input files via mtime.
    if not home.metadata(store)["是否最新"]:
        os.utime(store.root / home.NAME, None)
    if (store.state / "onboarding.json").exists():
        from .onboarding import onboard
        onboard(store, through=through, performance=perf)
    if in_vault:
        write_generated(store.vault / REPORTS / "财务看板.html", render_dashboard_html(payload))
        mirror_generated_views(store)


def dashboard_data(store, data, market, through, positions, gaps, cards, trades, flows, cash=None, *,
                   period=None, performance=None):
    trades = [row for row in trades if row["trade_date"] <= through]
    flows = [row for row in flows if row["date"] <= through]
    manifest = store.read("sources_manifest")
    policies = data["insurance_policies"]
    if period:
        cards = {key: entry for key, entry in cards.items()
                 if str(entry[1].get("created") or "")[:10] <= through
                 and (not re.match(r"^\d{8}", entry[0].stem) or entry[0].stem[:8] <= through.replace("-", ""))}
        day = date.fromisoformat(through)
        complete_month = day.day == monthrange(day.year, day.month)[1]
        manifest = [row for row in manifest if (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["period"]) and row["period"] <= through
            or re.fullmatch(r"\d{4}-\d{2}", row["period"]) and (row["period"] < through[:7] or complete_month and row["period"] == through[:7])
        )]
        policies = []
    start = period[2] if period else through[:7] + "-01"
    household = household_assets(store, data["asset_snapshots"], positions, market, through)
    events = store.read("corporate_events")
    if period or through != str(date.today()):
        events = event_view(store, events, through)
    audit = reconcile_audit(trades, flows, data["asset_snapshots"], market, through, store=store, performance=performance)
    freshness = freshness_report(
        store, data["asset_snapshots"], manifest, positions, market, policies, data["expenses"], through,
    )
    weekly_curve = (
        weekly_household_series(
            store, through, trades=trades, flows=flows, snapshots=data["asset_snapshots"], market=market, explain=True
        )
        if period is None else None
    )
    if weekly_curve is not None:
        weekly_curve["stockHistory"] = weekly_stock_series(
            store, through, trades=trades, flows=flows, market=market)
    signals = collect_signals(
        store, through, positions, market, household, gaps, {} if period else cards,
        trades, manifest, policies,
        include_sync_context=period is None, events=events, audit=audit, freshness=freshness,
        flows=flows, snapshots=data["asset_snapshots"], weekly_curve=weekly_curve,
    )
    payload = build_dashboard_payload(
        store, through, household, signals, merged_positions(positions), positions, gaps,
        expense_summary(data["expenses"], market, start, through), trades, flows, policies,
        cards, manifest, market, period=period, cash_balances=cash, events=events,
        snapshots=data["asset_snapshots"], expenses=data["expenses"],
        audit=audit, performance=performance, freshness=freshness, weekly_curve=weekly_curve,
    )
    # Presentation data only. Keep valuation inputs and the audited payload builder unchanged.
    orders = {r["id"]: r.get("broker_order_id", "") for r in trades}
    for row in payload["allTrades"]:
        row["orderId"] = orders.get(row["id"], "")
    if period is None:
        payload["accountKinds"] = {k: v["kind"] for k, v in store.accounts.items()}
        for key in ("activeHoldings", "accountHoldings"):
            for holding in payload[key]:
                asset = holding["market"], holding["code"], holding["currency"]
                daily = {day: float(price) for day, price, _ in market.quotes.get(asset, ())
                         if day <= through and day <= holding["quoteDate"]}
                if len(daily) >= 2:
                    holding["prices"] = list(daily.values())[-30:]
        payload.update(_dashboard_modules(store, payload, data["asset_snapshots"]))
    return payload


def windows(week, month):
    if week is not None and not re.fullmatch(r"\d{4}-W\d{2}", week):
        raise FinanceError("报告日期需要 YYYY-Www 和 YYYY-MM")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise FinanceError("报告日期需要 YYYY-MM")
    first = date.fromisoformat(month + "-01")
    next_month = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (
        (month, first, next_month - timedelta(days=1), "月结单", "月度看板"),
    )


def period_keys(vault_root, index, *, include_legacy=True, plain=False):
    folder, title, legacy, window = PERIOD_REPORTS[index]
    suffixes = [f"_{title}.html"]
    if include_legacy:
        suffixes.append(f"_{legacy}.md")
    keys = set()
    directory = vault_root / home.MONTHS if plain else vault_root / REPORTS / folder
    for path in directory.iterdir() if directory.is_dir() else ():
        if not path.is_file():
            continue
        name = path.name
        if name.startswith(".") and name.endswith(".icloud"):
            if not include_legacy:
                continue
            name = name[1:-len(".icloud")]
        for suffix in suffixes:
            if name.endswith(suffix) and re.fullmatch(window, key := name.removesuffix(suffix)):
                try:
                    if folder == "周结单":
                        date.fromisocalendar(int(key[:4]), int(key[-2:]), 1)
                    else:
                        date.fromisoformat(key + "-01")
                except ValueError:
                    continue
                keys.add(key)
    return keys


def cleanup_obsolete_markdown_views(vault_root):
    root = vault_root.resolve()
    paths = set(OBSOLETE_MARKDOWN)
    paths.update(path.relative_to(vault_root) for path in (vault_root / EXPENSES).glob("*_收支明细.md")
                 if EXPENSE_FILE.fullmatch(path.name))
    for folder, title, legacy, window in (*PERIOD_REPORTS, *OBSOLETE_PERIOD_REPORTS):
        folder_dir = vault_root / REPORTS / folder
        paths.update(path.relative_to(vault_root) for path in folder_dir.glob(f"*_{legacy}.md"))
    for folder, title, _, window in OBSOLETE_PERIOD_REPORTS:
        folder_dir = vault_root / REPORTS / folder
        if folder_dir.is_dir():
            for path in folder_dir.iterdir():
                if path.is_file() and re.fullmatch(rf"{window}_{title}\.html", path.name):
                    paths.add(path.relative_to(vault_root))
    for rel in sorted(paths):
        path = vault_root / rel
        if path.parent.resolve() == root / rel.parent and (path.is_file() or path.is_symlink()):
            path.unlink()
    obsolete_dirs = (BOOK, EXPENSES, *(REPORTS / folder for folder, *_ in OBSOLETE_PERIOD_REPORTS))
    for rel in obsolete_dirs:
        directory = vault_root / rel
        if directory.is_dir() and directory.resolve() == root / rel and not any(directory.iterdir()):
            directory.rmdir()


def build(store, week=None, month=None, today=None, *, baselines=None, extra_months=()):
    today = today or date.today()
    month = month or today.isoformat()[:7]
    windows_to_build = list(windows(week, month))
    in_vault = vault_reports(store)
    vaults = tuple(filter(None, (store.vault, store.mirror_vault))) if in_vault else ()
    for index in range(len(PERIOD_REPORTS)):
        keys = {key for vault in vaults for key in period_keys(vault, index)} if in_vault else month_keys(store)
        keys.update(extra_months or ())
        for key in sorted(keys - {windows_to_build[index][0]}):
            windows_to_build.append(windows(None, key)[0])
    data = sync(store, baselines=baselines)
    write_sync_notice(store, data.warnings)
    mirror(store)
    market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
    through = today.isoformat()
    reconcile_events(store)
    trades, actions, flows = (store.read(name) for name in ("trades", "corporate_actions", "cashflows"))
    cards = inventory(store)

    dashboards = [str(store.root / home.NAME)]
    if in_vault:
        dashboards.extend([str(store.root / "reports/dashboard.html"), str(store.vault / REPORTS / "财务看板.html")])
    # Sort oldest -> newest so newer statements get strictly newer mtime (newest-first in Obsidian mtime sort)
    ordered_windows = sorted(windows_to_build, key=lambda item: (item[3], item[0]))
    base_ts = int(datetime.now().timestamp()) - len(ordered_windows) * 2
    for idx, (key, start, end, folder, title) in enumerate(ordered_windows):
        cutoff = min(end, today).isoformat()
        start_str = start.isoformat()
        positions, cash = portfolio(trades, actions, flows, market, cutoff, store=store)
        gaps = gap_rows(data["asset_snapshots"], trades, actions, flows, market, cutoff, store=store)
        payload = dashboard_data(
            store, data, market, cutoff, positions, gaps, cards, trades, flows, cash,
            period=(key, title[:2], start_str),
        )
        directory = store.vault / REPORTS / folder if in_vault else store.root / home.MONTHS
        target = directory / f"{key}_{title}.html"
        if not in_vault:
            payload["homeName"] = home.NAME
        back_prefix = "../" * (folder.count("/") + 1)
        write_generated(target, render_dashboard_html(payload, report_prefix=back_prefix))
        if target.exists():
            ts = base_ts + idx * 2
            os.utime(target, (ts, ts))
        dashboards.append(str(target))
    current(store, data, market, through)
    for vault in vaults:
        cleanup_obsolete_markdown_views(vault)
        for index, (folder, title, _, _) in enumerate(PERIOD_REPORTS):
            keys = sorted(period_keys(vault, index, include_legacy=False))
            for idx, key in enumerate(keys):
                p = vault / REPORTS / folder / f"{key}_{title}.html"
                if p.exists():
                    ts = base_ts + idx * 2
                    os.utime(p, (ts, ts))

    return {
        "收支": len(data["expenses"]),
        "保单": len(data["insurance_policies"]),
        "家庭快照": len(data["asset_snapshots"]),
        "交易": len(trades),
        "资金流水": len(flows),
        "周": week,
        "月": month,
        "同步告警": data.warnings,
        "HTML看板": dashboards,
        "首页": home.metadata(store),
    }
