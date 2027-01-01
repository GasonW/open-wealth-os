"""Weekly household net-worth, active-investment, and cumulative-PnL curves with anomaly detection."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .accounts import brokerage_accounts, fund_accounts, included
from .i18n import account_label, asset_display
from .reconcile_audit import CAPITAL_TYPES, PAIRED, transfer_audit
from .wealth import products
from .opening import epoch, opening_nav
from .storage import decimal
from .trades import ZERO, merged_positions, portfolio
from .valuation import VALUATION_WINDOW_DAYS, account_valuations, stale_quote, verified_snapshots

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


def _scope_keys(household: dict) -> set[tuple[str, str]]:
    keys = set()
    for row in household.get("accounts", ()):
        kind = row["basis"] if row["basis"] in {"房产", "负债"} else "金融账户"
        keys.add((row["account_id"], kind))
    return keys


def _describe_scope_change(prev_keys: set[tuple[str, str]], cur_keys: set[tuple[str, str]]) -> str:
    added = cur_keys - prev_keys
    removed = prev_keys - cur_keys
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
    return "口径变更（" + "/".join(tags) + "）" if tags else "口径变更"


def _stocks_metrics_at(positions, market, pt_str: str, detail=None) -> tuple[Decimal | None, Decimal, bool]:
    """Compute active stock market value, cumulative stock PnL (CNY), and missing-quote flag."""
    mkt_total = ZERO
    cum_pnl_total = ZERO
    missing_val = False
    for (mkt, code, curr), p in merged_positions(positions).items():
        quote = market.price((mkt, code, curr), pt_str)
        price = quote[1] if quote else None
        fx = market.fx(curr, pt_str)
        cur_val = price * p.shares if price is not None else (ZERO if not p.shares else None)
        val_cny = cur_val * fx if cur_val is not None and fx else None
        if p.shares > ZERO:
            if val_cny is None:
                missing_val = True
            else:
                mkt_total += val_cny
        pnl = None
        if not p.missing_fx and not p.missing_cost:
            if p.shares > ZERO:
                if val_cny is not None:
                    unreal_cny = val_cny - p.cost_cny
                    pnl = p.realized_cny + unreal_cny + p.dividends_cny
            else:
                pnl = p.realized_cny + p.dividends_cny
        cum_pnl_total += pnl or ZERO
        if detail is not None:
            detail[mkt, code, curr] = (p, quote, val_cny, pnl)
    return (None if missing_val else mkt_total), cum_pnl_total, missing_val


def _fund_and_mmf_metrics_at(
    store, household: dict, snapshots: list[dict], fund_flows: list[dict], market, pt_str: str, detail=None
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
            pnl = value - net if net else sum((rv["cum_pnl_cny"] or ZERO for pf, rv in resolved
                                               if pf["account_id"] == account), ZERO)
            fund_pnl += pnl
            if detail is not None:
                detail[account, "基金", ""] = (value, pnl, "")
    for pf, rv in resolved:
        if pf["account_id"] not in funds and pf["account_id"] in present_accounts:
            fund_value += rv["value_cny"] or ZERO
            fund_pnl += rv["cum_pnl_cny"] or ZERO
            if detail is not None:
                detail[pf["account_id"], "产品", pf["id"]] = (rv["value_cny"], rv["cum_pnl_cny"], pf["name"])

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
            if detail is not None:
                detail[acct, "货基", ccy] = (amt * fx, ZERO, ccy + " 货基")

    return fund_value + mmf_val, fund_pnl


def _account_parts(rows):
    # Keep liabilities signed. A household can have multiple properties under one account ID.
    parts = defaultdict(Decimal)
    bases = defaultdict(list)
    for row in rows:
        kind = row["basis"] if row["basis"] in {"房产", "负债"} else "金融账户"
        key = row["account_id"], kind
        parts[key] += row["amount_cny"] or ZERO
        bases[key].append(row["basis"] if row["amount_cny"] is not None else "缺估值")
    return parts, {k: sorted(v) for k, v in bases.items()}


def _explain(store, previous, current, *, show_prices=False):
    """Compare the actual inputs of consecutive observations, without repricing either week.

    Deltas measure changes to the *reported* totals. An item previously omitted
    for lack of a price has no implicit zero cost or inferred weekly return.
    """
    day, rows, equity, funds = current
    prior_day, prior_rows, prior_equity, prior_funds = previous or current
    before, old_bases = _account_parts(prior_rows)
    after, bases = _account_parts(rows)
    accounts, securities, other = [], [], []
    coverage_changed = False
    for key in sorted(before.keys() | after.keys()):
        acct, kind = key
        change = after.get(key, ZERO) - before.get(key, ZERO)
        old, new = old_bases.get(key), bases.get(key)
        event = ""
        if not old or not new:
            event = "新纳入" if new else "移出"
        elif len(old) != len(new):
            event = "项目数变化"
            coverage_changed = True
        elif old != new:
            event = "、".join(old) + " → " + "、".join(new)
            # Switching between a verified NAV and a rolled-forward NAV is
            # routine. Starting to include cash in a holdings-only view isn't.
            if {"账本持仓", "缺估值"}.intersection(old + new):
                coverage_changed = True
        if change or event:
            label = account_label(acct, store)
            accounts.append(dict(name=label if kind == "金融账户" else f"{label} · {kind}",
                                 kind=kind, delta=_q2(change), event=event))

    stale = missing = refreshed = first_price = 0
    repriced_pnl = realized = ZERO
    realized_known = True
    for key in sorted(prior_equity.keys() | equity.keys()):
        venue, code, currency = key
        pos, quote, value, pnl = equity.get(key, (None, None, ZERO, ZERO))
        prior, old_quote, last_value, last_pnl = prior_equity.get(key, (None, None, ZERO, ZERO))
        shares, held = pos.shares if pos else ZERO, prior.shares if prior else ZERO
        if any(p and (p.missing_fx or p.missing_cost) for p in (pos, prior)):
            realized_known = False
        realized += (pos.realized_cny if pos else ZERO) - (prior.realized_cny if prior else ZERO)
        if shares and stale_quote(store, venue, day, quote):
            stale += 1
        if value is None or pnl is None:
            missing += 1
        events = []
        delta = (value or ZERO) - (last_value or ZERO)
        pnl_delta = (pnl or ZERO) - (last_pnl or ZERO)
        if held and shares and quote and not old_quote:
            events.append(f"首次报价 {quote[0]}")
            first_price += 1
            repriced_pnl += pnl_delta
        elif (held and shares and old_quote and quote and quote[0] != old_quote[0]
              and stale_quote(store, venue, prior_day, old_quote)):
            events.append(f"报价 {old_quote[0]} → {quote[0]}")
            refreshed += 1
            repriced_pnl += pnl_delta
        elif shares and stale_quote(store, venue, day, quote):
            events.append(f"沿用 {quote[0]} 报价")
        if shares != held:
            events.append(f"持仓 {held.normalize():,f} → {shares.normalize():,f}")
        if show_prices and (held or shares):
            prices = [f"{q[1].normalize():,f}" for qty, q in ((held, old_quote), (shares, quote)) if qty and q]
            if prices:
                events.append(f"{currency} 报价 " + " → ".join(prices))
        if delta or pnl_delta or shares != held:
            securities.append(dict(name=asset_display(store, code, venue), delta=_q2(delta),
                                   pnlDelta=_q2(pnl_delta), quantityChanged=shares != held, event=" · ".join(events)))

    for key in sorted(prior_funds.keys() | funds.keys()):
        acct, kind, _ = key
        value, pnl, label = funds.get(key, (ZERO, ZERO, ""))
        old_value, old_pnl, old_label = prior_funds.get(key, (ZERO, ZERO, ""))
        delta = (value or ZERO) - (old_value or ZERO)
        pnl_delta = (pnl or ZERO) - (old_pnl or ZERO)
        event = "新纳入" if key not in prior_funds else "移出" if key not in funds else ""
        if delta or pnl_delta or event:
            name = " · ".join(filter(None, (account_label(acct, store), label or old_label)))
            other.append(dict(name=name, kind=kind, event=event,
                              delta=_q2(delta), pnlDelta=_q2(pnl_delta)))

    return dict(accounts=accounts, securities=securities, funds=other,
                stale=stale, missing=missing, refreshed=refreshed, firstPrice=first_price,
                repricedPnlDelta=_q2(repriced_pnl), coverageChanged=coverage_changed,
                realizedDelta=_q2(realized) if previous and realized_known else None,
                holdingsOnly=any(r["basis"] == "账本持仓" for r in rows))


def _weekly_cash_other_breakdown(
    store,
    prev_day: date,
    pt_day: date,
    flows: list[dict],
    fund_flows: list[dict],
    market,
    prev_accounts: list[dict],
    cur_accounts: list[dict],
    cur_insight: dict,
    paired_ids: set[str],
) -> dict:
    """Decompose weekly non-PnL, non-property, non-debt net-worth residual into concrete drivers."""
    prev_s, pt_s = prev_day.isoformat(), pt_day.isoformat()
    brokers = brokerage_accounts(store)
    funds = fund_accounts(store)

    # 1. External / cross-account capital flows recorded on investment accounts during (prev_day, pt_day]
    flow_items = []
    ext_flows_cny = ZERO
    for r in flows:
        if not (prev_s < r["date"] <= pt_s):
            continue
        if r["type"] not in CAPITAL_TYPES or r["id"] in paired_ids:
            continue
        if not included(store, r["account_id"]):
            continue
        fx = market.fx(r["currency"], pt_s) or market.fx(r["currency"], r["date"])
        if fx is None:
            continue
        amt_cny = decimal(r["amount"]) * fx
        if amt_cny == ZERO:
            continue
        ext_flows_cny += amt_cny
        direction = "汇入" if amt_cny > ZERO else "转出"
        flow_items.append(dict(
            label=f'{account_label(r["account_id"], store)}{direction}',
            amountCny=_q2(amt_cny),
        ))
    for r in fund_flows:
        if not (prev_s < r["date"] <= pt_s):
            continue
        if not included(store, r["account_id"]):
            continue
        amt_cny = decimal(r["amount_cny"])
        if amt_cny == ZERO:
            continue
        ext_flows_cny += amt_cny
        direction = "申购" if amt_cny > ZERO else "赎回"
        flow_items.append(dict(
            label=f'{account_label(r["account_id"], store)}{direction}',
            amountCny=_q2(amt_cny),
        ))

    # Merge same-label flow items for compact display
    merged_flows = defaultdict(Decimal)
    for item in flow_items:
        merged_flows[item["label"]] += decimal(item["amountCny"])
    flow_drivers = [
        dict(label=lbl, amountCny=_q2(val))
        for lbl, val in sorted(merged_flows.items(), key=lambda kv: -abs(kv[1]))
        if abs(val) >= Decimal("1")
    ]

    # 2. Pure bank/wallet/provident cash balance changes (excluding newly added/removed accounts & fund/product PnL)
    prev_map, _ = _account_parts(prev_accounts)
    cur_map, _ = _account_parts(cur_accounts)
    product_pnl_by_acct = defaultdict(Decimal)
    for f in cur_insight.get("funds", ()):
        if f.get("pnlDelta"):
            product_pnl_by_acct[f["name"].split(" · ")[0]] += decimal(f["pnlDelta"])

    bank_delta_cny = ZERO
    bank_drivers = []
    timing_offset_cny = ZERO
    timing_drivers = []
    for key in sorted(prev_map.keys() & cur_map.keys()):
        acct_id, kind = key
        if kind != "金融账户" or acct_id in brokers or acct_id in funds:
            continue
        acct_name = account_label(acct_id, store)
        raw_delta = cur_map[key] - prev_map[key]
        # Wealth/gold product PnL already counted inside wowPnl for this bank account
        acct_prod_pnl = sum(
            (decimal(f["pnlDelta"]) for f in cur_insight.get("funds", ())
             if f.get("pnlDelta") and f["name"].startswith(acct_name)),
            ZERO,
        )
        if raw_delta == ZERO and abs(acct_prod_pnl) >= Decimal("1"):
            # Account total snapshot stayed flat while underlying product quotes moved:
            # this creates an exact timing offset between wowNw and wowPnl.
            timing_offset_cny -= acct_prod_pnl
            timing_drivers.append(dict(label=acct_name, amountCny=_q2(-acct_prod_pnl)))
        else:
            net_cash_delta = raw_delta - acct_prod_pnl
            if abs(net_cash_delta) >= Decimal("1"):
                bank_delta_cny += net_cash_delta
                bank_drivers.append(dict(label=acct_name, amountCny=_q2(net_cash_delta)))
    bank_drivers.sort(key=lambda d: -abs(d["amountCny"]))
    timing_drivers.sort(key=lambda d: -abs(d["amountCny"]))

    return dict(
        externalFlowsCny=_q2(ext_flows_cny),
        externalFlowDrivers=flow_drivers[:4],
        bankCashDeltaCny=_q2(bank_delta_cny),
        bankCashDrivers=bank_drivers[:3],
        snapshotTimingOffsetCny=_q2(timing_offset_cny),
        snapshotTimingDrivers=timing_drivers[:3],
    )


def weekly_stock_series(store, through, *, trades=None, actions=None, flows=None, market=None):
    """Replay the equity ledger independently of later household snapshots."""
    from .market import MarketData

    end = str(through)
    opening = store.read("opening_balances")
    initial, starts = epoch(store, end, opening)
    rows = store.read("trades") if trades is None else trades
    trades = [r for r in rows if r["account_id"] != "UNASSIGNED" and included(store, r["account_id"])
              and starts.get(r["account_id"], "") < r["trade_date"] <= end]
    events = defaultdict(list)
    dates = []
    estimates = []
    for r in initial:
        if r["kind"] == "holding" and included(store, r["account_id"]):
            dates.append(r["date"])
            events[r["date"]].append(f'{r["code"]} 纳入期初持仓')
    for r in trades:
        day = r["trade_date"]
        dates.append(day)
        if r["side"].startswith("TRANSFER"):
            label = "转入" if r["side"] == "TRANSFER_IN" else "转出"
            note = f'{r["code"]} {label} {r["quantity"]} 股'
            if r["side"] == "TRANSFER_IN" and r["verification_status"].startswith("provisional"):
                note += f'，成本暂按 {r["price"]} {r["currency"]}/股'
                estimates.append(f"{day} {note}")
            events[day].append(note)
    if not dates:
        return dict(points=[], estimates=[], pointCount=0, missingWeeks=0)
    actions = store.read("corporate_actions") if actions is None else actions
    flows = store.read("cashflows") if flows is None else flows
    if market is None:
        market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
    first, last = date.fromisoformat(min(dates)), date.fromisoformat(end)
    points = []
    previous = previous_pnl = None
    previous_date = ""
    for week, day in _week_endpoints(first, last, max_weeks=(last-first).days // 7 + 2):
        stamp = day.isoformat()
        positions, _ = portfolio(trades, actions, flows, market, stamp, opening_balances=opening)
        equity = {}
        value, pnl, _ = _stocks_metrics_at({k: p for k, p in positions.items() if included(store, k[0])},
                                       market, stamp, equity)
        changes = [note for d, notes in events.items() if previous_date < d <= stamp for note in notes]
        warnings = []
        price_dates = set()
        for (venue, code, ccy), (pos, quote, _, gain) in equity.items():
            if gain is None:
                warnings.append(f"{code} 缺报价、成本或汇率")
            elif pos.shares:
                price_dates.add(quote[0])
                fx = market.fx_observation(ccy, stamp)
                if stale_quote(store, venue, day, quote):
                    warnings.append(f"{code} 报价停在 {quote[0]}")
                elif any(a["market"] == venue and a["code"] == code and quote[0] < a["date"] <= stamp
                         for a in actions):
                    warnings.append(f"{code} 缺拆股后报价")
                if not fx or (day - date.fromisoformat(fx[0])).days > VALUATION_WINDOW_DAYS:
                    warnings.append(f"{ccy} 汇率缺失或过期")
        current = (day, [], equity, {})
        comparable = previous is not None and not changes and not warnings
        insight = _explain(store, previous, current, show_prices=True) if comparable else {}
        points.append(dict(week=week, date=stamp, stocksPnlCny=None if warnings else _q2(pnl),
                           stocksCny=None if warnings else _q2(value),
                           wowPnlCny=_q2(pnl - previous_pnl) if comparable else None,
                           changes=changes, warnings=warnings, priceDates=sorted(price_dates), insight=insight))
        previous = None if warnings else current
        previous_pnl, previous_date = pnl, stamp
    return dict(points=points, estimates=estimates, pointCount=len(points),
                missingWeeks=sum(bool(p["warnings"]) for p in points))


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
    explain=False,
    legacy_schema=False,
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
    baseline = (store.settings or {}).get("networth_baseline_date")
    if baseline:
        baseline_day = date.fromisoformat(str(baseline))
        if baseline_day <= end_day:
            start_day = max(start_day, baseline_day)
    endpoints = _week_endpoints(start_day, end_day, max_weeks=max_weeks)

    gap_windows: list[tuple[date, date | None, dict]] = []
    verified_dates_by_acct: dict[str, list[date]] = defaultdict(list)
    for row in snapshots:
        if (row["date"] <= day_str and row["type"] in {"account_net", "account_display", "holding", "cash", "mmf"}
                and row["verification_status"].startswith("verified_")):
            verified_dates_by_acct[row["account_id"]].append(date.fromisoformat(row["date"]))
    for ds in verified_dates_by_acct.values():
        ds.sort()
    for row in store.read("pending_reconciliations"):
        if row.get("kind") not in {"snapshot_gap", "in_transit", "double_count_risk"}:
            continue
        created_d = date.fromisoformat(row["created_at"]) if row.get("created_at") else end_day
        if created_d > end_day:
            continue
        acct = row.get("account_id") or ""
        acct_dates = verified_dates_by_acct.get(acct, [])
        if row.get("since_date"):
            eff_from = date.fromisoformat(row["since_date"])
        elif row["kind"] in {"snapshot_gap", "double_count_risk"}:
            prior = [d for d in acct_dates if d <= created_d]
            if prior:
                snap_sun = prior[-1] + timedelta(days=6 - prior[-1].weekday())
                eff_from = snap_sun + timedelta(days=1)
            else:
                eff_from = created_d
        else:
            eff_from = created_d
        eff_until: date | None = None
        if row["kind"] in {"snapshot_gap", "double_count_risk"}:
            closing_after = [d for d in acct_dates if d > created_d]
            if closing_after:
                eff_until = closing_after[0]
        if row.get("status") != "open":
            closing = [d for d in acct_dates if d >= eff_from]
            if closing:
                eff_until = closing[0]
            elif row.get("resolved_at"):
                eff_until = date.fromisoformat(row["resolved_at"])
            else:
                continue
        gap_windows.append((eff_from, eff_until, {
            "id": row["id"],
            "account": account_label(acct, store) if acct else "家庭全局",
            "target": row.get("target") or "",
            "kind": row["kind"],
        }))

    points = []
    prev_point = None
    prev_inputs = None
    prev_keys: set[tuple[str, str]] | None = None
    paired_ids: set[str] = set()
    if explain:
        transfers, _, _ = transfer_audit(flows, market, day_str)
        paired_ids = {leg["id"] for group in transfers if group["status"] in PAIRED for leg in group["legs"]}

    for week_label, pt_day in endpoints:
        pt_str = pt_day.isoformat()
        positions, _ = portfolio(trades, actions, flows, market, pt_str, store=store)
        vals = account_valuations(store, trades, actions, flows, snapshots, market, pt_str)
        hh = household_assets(store, snapshots, positions, market, pt_str, valuations=vals)

        incomplete_hh = bool(hh.get("incomplete"))
        financial = None if incomplete_hh else sum((a["amount_cny"] or ZERO for a in hh["accounts"] if a["basis"] not in ("房产", "负债")), ZERO)
        prop = sum((a["amount_cny"] or ZERO for a in hh["accounts"] if a["basis"] == "房产"), ZERO)
        debt = sum((-(a["amount_cny"] or ZERO) for a in hh["accounts"] if a["basis"] == "负债"), ZERO)
        net_worth = None if incomplete_hh else hh["total_cny"]

        equity, funds = ({}, {}) if explain else (None, None)
        stocks, stocks_pnl, stocks_missing = _stocks_metrics_at(
            {k: v for k, v in positions.items() if included(store, k[0])}, market, pt_str, equity)
        fund_bond_active, non_stock_pnl = _fund_and_mmf_metrics_at(
            store, hh, snapshots, fund_flows, market, pt_str, funds)
        invest_total = None if stocks_missing or stocks is None else stocks + fund_bond_active
        invest_pnl = None if stocks_missing else stocks_pnl + non_stock_pnl
        keys = _scope_keys(hh)

        wow_nw = wow_nw_pct = wow_fin = wow_fin_pct = None
        wow_invest = wow_invest_pct = wow_pnl = None
        scope_changed = False
        scope_note = ""
        anomaly = False
        anomaly_note = ""

        if prev_point is not None and prev_keys is not None:
            prev_nw = Decimal(str(prev_point["netWorthCny"])) if prev_point["netWorthCny"] is not None else None
            prev_fin = Decimal(str(prev_point["financialCny"])) if prev_point["financialCny"] is not None else None
            prev_inv = Decimal(str(prev_point["investTotalCny"])) if prev_point["investTotalCny"] is not None else None
            prev_pnl = Decimal(str(prev_point["investPnlCny"])) if prev_point["investPnlCny"] is not None else None
            if net_worth is not None and prev_nw is not None:
                wow_nw = net_worth - prev_nw
                wow_nw_pct = (wow_nw / abs(prev_nw) * Decimal("100")) if prev_nw else None
            if financial is not None and prev_fin is not None:
                wow_fin = financial - prev_fin
                wow_fin_pct = (wow_fin / abs(prev_fin) * Decimal("100")) if prev_fin else None
            if invest_total is not None and prev_inv is not None:
                wow_invest = invest_total - prev_inv
                wow_invest_pct = (wow_invest / abs(prev_inv) * Decimal("100")) if prev_inv else None
            if invest_pnl is not None and prev_pnl is not None:
                wow_pnl = invest_pnl - prev_pnl

            if keys != prev_keys:
                scope_changed = True
                scope_note = _describe_scope_change(prev_keys, keys)
            elif wow_fin is not None and wow_nw is not None:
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

        pt_gaps = [
            info for eff_from, eff_until, info in gap_windows
            if pt_day >= eff_from and (eff_until is None or pt_day < eff_until)
        ]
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
            "stocksPnlCny": None if stocks_missing else _q2(stocks_pnl),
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
        if not legacy_schema:
            point["pendingGaps"] = pt_gaps
        if explain:
            inputs = (pt_day, hh["accounts"], equity, funds)
            ins = _explain(store, prev_inputs, inputs)
            if prev_inputs is not None:
                ins["cashOther"] = _weekly_cash_other_breakdown(
                    store, prev_inputs[0], pt_day, flows, fund_flows, market,
                    prev_inputs[1], hh["accounts"], ins, paired_ids,
                )
            point["insight"] = ins
            prev_inputs = inputs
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
