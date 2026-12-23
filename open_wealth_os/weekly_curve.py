"""Weekly household net-worth, active-investment, and cumulative-PnL curves with anomaly detection."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .accounts import fund_accounts, included
from .wealth import products
from .opening import epoch, opening_nav
from .storage import decimal
from .trades import ZERO, merged_positions, portfolio
from .valuation import account_valuations, verified_snapshots

ANOMALY_FIN_DIFF_CNY = Decimal("50000")
ANOMALY_FIN_PCT = Decimal("4.0")
ANOMALY_NW_DIFF_CNY = Decimal("80000")
ANOMALY_NW_PCT = Decimal("4.0")


def _q2(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _week_endpoints(start_day: date, end_day: date, max_weeks: int = 52) -> list[tuple[str, date]]:
    """Return ISO-week endpoints (Sunday, clamped to end_day for the current week)."""
    if start_day > end_day:
        return []
    first_sunday = start_day + timedelta(days=6 - start_day.weekday())
    points: list[tuple[str, date]] = []
    cursor = first_sunday
    while cursor < end_day:
        iso_year, iso_week, _ = cursor.isocalendar()
        points.append((f"{iso_year}-W{iso_week:02d}", cursor))
        cursor += timedelta(days=7)
    iso_year, iso_week, _ = end_day.isocalendar()
    end_label = f"{iso_year}-W{iso_week:02d}"
    if points and points[-1][0] == end_label:
        points[-1] = (end_label, end_day)
    else:
        points.append((end_label, end_day))
    return points[-max_weeks:]


def _scope_keys(household: dict) -> set[tuple[str, str, bool]]:
    keys = set()
    for row in household.get("accounts", ()):
        kind = row["basis"] if row["basis"] in {"房产", "负债"} else "金融账户"
        is_oral = row["basis"] == "口述/待核账户总额"
        keys.add((row["account_id"], kind, is_oral))
    return keys


def _describe_scope_change(prev_keys: set[tuple[str, str, bool]], cur_keys: set[tuple[str, str, bool]]) -> str:
    prev_base = {(a, k) for a, k, _ in prev_keys}
    cur_base = {(a, k) for a, k, _ in cur_keys}
    added = cur_base - prev_base
    removed = prev_base - cur_base
    tags = []
    if any(k == "房产" for _, k in added):
        tags.append("+房产")
    if any(k == "负债" for _, k in added):
        tags.append("+负债")
    other_added = {a for a, k in added if k == "金融账户"}
    if other_added:
        tags.append(f"+{len(other_added)}账户")
    if removed:
        tags.append(f"-{len(removed)}项")
    if not tags and prev_keys != cur_keys:
        tags.append("口述→核验校准")
    return "口径变更（" + "/".join(tags) + "）" if tags else "口径变更"


def _stocks_metrics_at(positions, market, pt_str: str) -> tuple[Decimal, Decimal]:
    """Compute active stock market value and cumulative stock PnL (CNY) as of pt_str."""
    mkt_total = ZERO
    cum_pnl_total = ZERO
    for (mkt, code, curr), p in merged_positions(positions).items():
        quote = market.price((mkt, code, curr), pt_str)
        price = quote[1] if quote else None
        fx = market.fx(curr, pt_str)
        cur_val = price * p.shares if price is not None else (ZERO if not p.shares else None)
        val_cny = cur_val * fx if cur_val is not None and fx else None
        if p.shares > ZERO and val_cny is not None:
            mkt_total += val_cny
        if not p.missing_fx and not p.missing_cost:
            if p.shares > ZERO:
                if val_cny is not None:
                    unreal_cny = val_cny - p.cost_cny
                    cum_pnl_total += p.realized_cny + unreal_cny + p.dividends_cny
            else:
                cum_pnl_total += p.realized_cny + p.dividends_cny
    return mkt_total, cum_pnl_total


def _fund_and_mmf_metrics_at(
    store, household: dict, snapshots: list[dict], fund_flows: list[dict], market, pt_str: str
) -> tuple[Decimal, Decimal]:
    """Compute active fund/WMP/gold/MMF total and non-stock cumulative PnL (CNY) as of pt_str."""
    initial, starts = epoch(store, pt_str)
    bases = {acct: val for acct, day, val in opening_nav(initial, market)}
    present_accounts = {a["account_id"] for a in household.get("accounts", ())}

    fund_value = fund_pnl = ZERO
    funds = fund_accounts(store)
    resolved = list(products(store, market, pt_str))
    for account in funds:
        value = sum((a["amount_cny"] or ZERO for a in household["accounts"] if a["account_id"] == account), ZERO)
        fund_value += value
        if value > ZERO:
            net = sum((decimal(r["amount_cny"]) for r in fund_flows
                       if r["account_id"] == account and starts.get(account, "") < r["date"] <= pt_str), ZERO)
            net += bases.get(account) or ZERO
            fund_pnl += value - net if net else sum((rv["cum_pnl_cny"] or ZERO for pf, rv in resolved
                                                     if pf["account_id"] == account), ZERO)
    for pf, rv in resolved:
        if pf["account_id"] not in funds and pf["account_id"] in present_accounts:
            fund_value += rv["value_cny"] or ZERO
            fund_pnl += rv["cum_pnl_cny"] or ZERO

    mmf_val = ZERO
    mmfs = verified_snapshots(snapshots, "mmf", pt_str)
    for r in initial:
        if r["kind"] == "mmf":
            mmfs.setdefault((r["account_id"], r["currency"]), {"amount": r["opening_value"]})
    for (acct, ccy), row in mmfs.items():
        amt = decimal(row["amount"])
        if amt <= ZERO or not included(store, acct):
            continue
        fx = market.fx(ccy, pt_str)
        if fx is not None:
            mmf_val += amt * fx

    return fund_value + mmf_val, fund_pnl


def weekly_household_series(
    store,
    through: str | date,
    *,
    max_weeks: int = 52,
    trades=None,
    actions=None,
    flows=None,
    snapshots=None,
    market=None,
) -> dict:
    """Compute deterministic weekly household net-worth, investment, and cumulative-PnL progression."""
    from .market import MarketData
    from .reports import household_assets

    day_str = str(through)
    end_day = date.fromisoformat(day_str)
    trades = store.read("trades") if trades is None else trades
    actions = store.read("corporate_actions") if actions is None else actions
    flows = store.read("cashflows") if flows is None else flows
    snapshots = store.read("asset_snapshots") if snapshots is None else snapshots
    fund_flows = store.read("fund_cashflows")
    market = MarketData(store.read("fx_rates"), store.read("price_quotes")) if market is None else market

    _, starts = epoch(store, day_str)
    snapshots = [r for r in snapshots if r["date"] >= starts.get(r["account_id"], "")]
    snap_dates = [r["date"] for r in snapshots if r["date"] <= day_str]
    snap_dates.extend(r["date"] for r in epoch(store, day_str)[0])
    snap_dates.extend(r["as_of"] for r in store.read("wealth_holdings") if r["as_of"] and r["as_of"] <= day_str)
    if not snap_dates:
        return {"asOf": day_str, "pointCount": 0, "points": [], "latest": None, "anomalies": [], "recentAnomaly": None}

    start_day = date.fromisoformat(min(snap_dates))
    endpoints = _week_endpoints(start_day, end_day, max_weeks=max_weeks)

    points = []
    prev_point = None
    prev_keys: set[tuple[str, str, bool]] | None = None

    for week_label, pt_day in endpoints:
        pt_str = pt_day.isoformat()
        positions, _ = portfolio(trades, actions, flows, market, pt_str, store=store)
        vals = account_valuations(store, trades, actions, flows, snapshots, market, pt_str)
        hh = household_assets(store, snapshots, positions, market, pt_str, valuations=vals)

        financial = sum((a["amount_cny"] or ZERO for a in hh["accounts"] if a["basis"] not in ("房产", "负债")), ZERO)
        prop = sum((a["amount_cny"] or ZERO for a in hh["accounts"] if a["basis"] == "房产"), ZERO)
        debt = sum((-(a["amount_cny"] or ZERO) for a in hh["accounts"] if a["basis"] == "负债"), ZERO)
        net_worth = hh["total_cny"]

        stocks, stocks_pnl = _stocks_metrics_at({k:v for k,v in positions.items() if included(store,k[0])}, market, pt_str)
        fund_bond_active, non_stock_pnl = _fund_and_mmf_metrics_at(store, hh, snapshots, fund_flows, market, pt_str)
        invest_total = stocks + fund_bond_active
        invest_pnl = stocks_pnl + non_stock_pnl
        keys = _scope_keys(hh)

        wow_nw = wow_nw_pct = wow_fin = wow_fin_pct = None
        wow_invest = wow_invest_pct = wow_pnl = None
        scope_changed = False
        scope_note = ""
        anomaly = False
        anomaly_note = ""

        if prev_point is not None and prev_keys is not None:
            prev_nw = Decimal(str(prev_point["netWorthCny"]))
            prev_fin = Decimal(str(prev_point["financialCny"]))
            prev_inv = Decimal(str(prev_point["investTotalCny"]))
            prev_pnl = Decimal(str(prev_point["investPnlCny"]))
            wow_nw = net_worth - prev_nw
            wow_fin = financial - prev_fin
            wow_invest = invest_total - prev_inv
            wow_pnl = invest_pnl - prev_pnl
            wow_nw_pct = (wow_nw / abs(prev_nw) * Decimal("100")) if prev_nw else None
            wow_fin_pct = (wow_fin / abs(prev_fin) * Decimal("100")) if prev_fin else None
            wow_invest_pct = (wow_invest / abs(prev_inv) * Decimal("100")) if prev_inv else None

            if keys != prev_keys:
                scope_changed = True
                scope_note = _describe_scope_change(prev_keys, keys)
            else:
                fin_jump = (
                    abs(wow_fin) >= ANOMALY_FIN_DIFF_CNY
                    and wow_fin_pct is not None
                    and abs(wow_fin_pct) >= ANOMALY_FIN_PCT
                )
                nw_jump = (
                    abs(wow_nw) >= ANOMALY_NW_DIFF_CNY
                    and wow_nw_pct is not None
                    and abs(wow_nw_pct) >= ANOMALY_NW_PCT
                    and prop == Decimal(str(prev_point["propertyCny"]))
                    and debt == Decimal(str(prev_point["debtCny"]))
                )
                if fin_jump or nw_jump:
                    anomaly = True
                    pct_txt = f"{wow_fin_pct:+.1f}%" if wow_fin_pct is not None else ""
                    anomaly_note = (
                        f"金融资产周变动 ¥{wow_fin:+,.0f}（{pct_txt}），超出常规波动阈值，"
                        "请核查是否存在跨户双计、大额出入金未同步或漏录快照"
                    )

        point = {
            "week": week_label,
            "date": pt_str,
            "netWorthCny": _q2(net_worth),
            "financialCny": _q2(financial),
            "propertyCny": _q2(prop),
            "debtCny": _q2(debt),
            "stocksCny": _q2(stocks),
            "fundBondActiveCny": _q2(fund_bond_active),
            "investTotalCny": _q2(invest_total),
            "stocksPnlCny": _q2(stocks_pnl),
            "investPnlCny": _q2(invest_pnl),
            "accountCount": len(hh["accounts"]),
            "wowNetWorthCny": _q2(wow_nw),
            "wowNetWorthPct": _q2(wow_nw_pct),
            "wowFinancialCny": _q2(wow_fin),
            "wowFinancialPct": _q2(wow_fin_pct),
            "wowInvestCny": _q2(wow_invest),
            "wowInvestPct": _q2(wow_invest_pct),
            "wowPnlCny": _q2(wow_pnl),
            "scopeChanged": scope_changed,
            "scopeNote": scope_note,
            "anomaly": anomaly,
            "anomalyNote": anomaly_note,
        }
        points.append(point)
        prev_point = point
        prev_keys = keys

    anomalies = [p for p in points if p["anomaly"]]
    recent_anomaly = next((p for p in reversed(points[-2:]) if p["anomaly"]), None)
    return {
        "asOf": day_str,
        "pointCount": len(points),
        "points": points,
        "latest": points[-1] if points else None,
        "anomalies": anomalies,
        "recentAnomaly": recent_anomaly,
    }
