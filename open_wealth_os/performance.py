"""Offline investment cashflows, annual Modified Dietz and money-weighted returns."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from math import exp, expm1, fsum, log, prod

from .i18n import asset_name
from .market import BENCHMARKS
from .reconcile_audit import CAPITAL_TYPES, PAIRED, transfer_audit
from .storage import decimal, iso_date
from .trades import ZERO, merged_positions, portfolio
from .opening import increments, epoch, opening_nav
from .accounts import brokerage_accounts
from .valuation import account_valuations, mmf_yield, verified_snapshots


def xirr(cashflows):
    """Return an annualized rate for dated (day, investor-side amount) pairs."""
    by_day = defaultdict(Decimal)
    for day, amount in cashflows:
        by_day[date.fromisoformat(day) if isinstance(day, str) else day] += decimal(amount)
    amounts = sorted((day, amount) for day, amount in by_day.items() if amount)
    if (len(amounts) < 2 or (amounts[-1][0] - amounts[0][0]).days < 30
            or not any(amount < 0 for _, amount in amounts)
            or not any(amount > 0 for _, amount in amounts)):
        return None
    if sum(by_day.values(), ZERO) == ZERO:
        return 0.0

    # Solve in log(1 + rate) and normalize exponents to avoid overflow.
    scale = max(abs(amount) for _, amount in amounts)
    terms = [((day - amounts[0][0]).days / 365, float(amount / scale)) for day, amount in amounts]

    def npv(log_rate):
        offset = max(0.0, -terms[-1][0] * log_rate)
        return fsum(amount * exp(-elapsed * log_rate - offset) for elapsed, amount in terms)

    # Search for a bracket near zero first, then extend into high positive rates.
    bounds = (log(1e-15), log(1e300))
    at_zero = npv(0.0)
    last = [(0.0, at_zero), (0.0, at_zero)]
    radii = [step / 4 for step in range(1, 21)] + [10, 20, 40, 80, 160, 320, bounds[1]]
    for radius in radii:
        for index, probe in enumerate((max(-radius, bounds[0]), min(radius, bounds[1]))):
            previous, previous_value = last[index]
            if probe == previous:
                continue
            value = npv(probe)
            if value == 0:
                return expm1(probe)
            if (value > 0) != (previous_value > 0):
                left, right = previous, probe
                for _ in range(64):
                    middle = (left + right) / 2
                    if (npv(middle) > 0) == (previous_value > 0):
                        left = middle
                    else:
                        right = middle
                return expm1((left + right) / 2)
            last[index] = probe, value
    return None


def _stock_cashflows(trades, flows, market, through):
    transfers, _, _ = transfer_audit(flows, market, through)
    paired_ids = {leg["id"] for group in transfers if group["status"] in PAIRED for leg in group["legs"]}
    legs = [(r["date"], r["currency"], decimal(r["amount"])) for r in flows
            if r["type"] in CAPITAL_TYPES and r["id"] not in paired_ids]
    for row in trades:
        if row["side"] in {"TRANSFER_IN", "TRANSFER_OUT"}:
            amount = decimal(row["quantity"]) * decimal(row["price"])
            legs.append((row["trade_date"], row["currency"], amount if row["side"] == "TRANSFER_IN" else -amount))

    cashflows, missing = [], []
    for day, currency, amount in legs:
        if not amount:
            continue
        fx = market.fx(currency, day)
        if fx is None:
            missing.append((date.fromisoformat(day), currency))
        else:
            cashflows.append((date.fromisoformat(day), amount * fx))
    return sorted(cashflows), sorted(missing)


def _stock_nav(store, stocks, trades, actions, flows, snapshots, market, end, through, *, values=None):
    if values is None:
        values = account_valuations(store, trades, actions, flows, snapshots, market, end, historical=end != through)
    total, missing_prices, missing_fx, snapshot_dates = ZERO, set(), set(), {}
    unknown = False
    for account in sorted(stocks):
        value = values[account]
        if value.uses_snapshot:
            snapshot_dates[account] = value.verified_snapshot_date
        if value.effective_nav_cny is None:
            unknown = True
            missing_prices.update(value.missing_prices)
            missing_fx.update(value.missing_fx)
        else:
            total += value.effective_nav_cny
    return (None if unknown else total), missing_prices, missing_fx, snapshot_dates


def _difference(value, *deductions):
    return None if value is None or None in deductions else value - sum(deductions, ZERO)


def _money(value):
    return None if value is None else float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _portfolio_xirr(flows, nav, end, minimum_days=30):
    if nav is None or not flows or (end - flows[0][0]).days < minimum_days:
        return None
    return xirr([(day, -amount) for day, amount in flows] + [(end, nav)])


def _summary(flows, net, nav, end, *, changed=True, estimated=False, flow_coverage="observed"):
    reason = ""
    if not flows or net is None:
        reason = "缺少期初净值、资金流或汇率"
    elif not changed:
        reason = "仅有期初余额，尚无期后变动"
    elif nav is None:
        reason = "期末净值不可算，缺少报价或汇率"
    elif (end - flows[0][0]).days < 30:
        reason = "观测期不足 30 天"
    unverified_flows = not reason and flow_coverage == "unverified_zero"
    is_estimated = estimated or unverified_flows
    if not reason and unverified_flows:
        status_reason = "未核实期间外部资金流（按零出入金估算）"
    elif not reason and estimated:
        status_reason = "期末按账本估值"
    else:
        status_reason = reason
    return {
        "data_status": "insufficient_data" if reason else ("estimated" if is_estimated else "complete"),
        "flow_coverage": flow_coverage,
        "reason": status_reason,
        "cum_net_inflow_cny": _money(net),
        "end_nav_cny": _money(nav),
        "total_pnl_cny": None if reason else _money(_difference(nav, net)),
        "xirr": _portfolio_xirr(flows, nav, end) if not reason else None,
    }


def _dietz(begin, pnl, flows, start, end):
    days = (end - start).days
    if not days or begin is None or pnl is None:
        return None
    capital = begin + sum((amount * (end - day).days / days for day, amount in flows), ZERO)
    return float(pnl / capital) if capital > ZERO else None


# ChinaBond 10-Year Government Bond annualized yield quarterly reference curve (%).
# Workspaces may extend/override via config/cashflow_policy -> "cn10y_yields": [["YYYY-MM-DD", rate_pct], ...].
CN10Y_QUARTERLY_YIELDS: tuple[tuple[str, float], ...] = (
    ("2020-01-01", 2.95), ("2020-04-01", 2.75), ("2020-07-01", 3.02), ("2020-10-01", 3.22),
    ("2021-01-01", 3.20), ("2021-04-01", 3.12), ("2021-07-01", 2.90), ("2021-10-01", 2.84),
    ("2022-01-01", 2.78), ("2022-04-01", 2.78), ("2022-07-01", 2.70), ("2022-10-01", 2.80),
    ("2023-01-01", 2.87), ("2023-04-01", 2.70), ("2023-07-01", 2.62), ("2023-10-01", 2.64),
    ("2024-01-01", 2.40), ("2024-04-01", 2.28), ("2024-07-01", 2.15), ("2024-10-01", 1.92),
    ("2025-01-01", 1.75), ("2025-04-01", 1.70), ("2025-07-01", 1.72), ("2025-10-01", 1.80),
    ("2026-01-01", 1.65), ("2026-04-01", 1.60), ("2026-07-01", 1.60), ("2026-10-01", 1.55),
)


def _cn10y_benchmark(stock_flows, stock_missing, through: date, stock: dict, custom_yields=None) -> dict | None:
    """Compute dollar-matched compound return of China 10-Year Treasury using quarterly/monthly yield steps."""
    if not stock_flows or stock_missing:
        return None
    merged = {d: float(r) for d, r in CN10Y_QUARTERLY_YIELDS}
    for item in (custom_yields or ()):
        if isinstance(item, (list, tuple)) and len(item) == 2:
            merged[str(item[0])] = float(item[1])
    curve = sorted((date.fromisoformat(d), r / 100.0) for d, r in merged.items())
    if not curve:
        return None

    def compound(amount: Decimal, start_d: date, end_d: date) -> Decimal:
        if start_d >= end_d or not amount:
            return amount
        factor = 1.0
        cur = start_d
        for idx, (seg_start, rate) in enumerate(curve):
            seg_end = curve[idx + 1][0] if idx + 1 < len(curve) else end_d
            if seg_end <= cur:
                continue
            if seg_start > end_d:
                break
            lo = max(cur, seg_start) if idx > 0 else cur
            hi = min(end_d, seg_end)
            if hi > lo:
                factor *= (1.0 + rate) ** ((hi - lo).days / 365.0)
                cur = hi
            if cur >= end_d:
                break
        if cur < end_d:
            factor *= (1.0 + curve[-1][1]) ** ((end_d - cur).days / 365.0)
        return amount * Decimal(str(factor))

    net = sum((amt for _, amt in stock_flows), ZERO)
    nav = sum((compound(amt, day, through) for day, amt in stock_flows), ZERO)
    summary = _summary(stock_flows, net, nav, through)
    if summary.get("xirr") is None:
        return None
    diff = _difference(
        decimal(stock["total_pnl_cny"]) if stock.get("total_pnl_cny") is not None else None,
        decimal(summary["total_pnl_cny"]) if summary.get("total_pnl_cny") is not None else None,
    )
    latest_d = max(d for d, _ in curve if d <= through)
    q_num = (latest_d.month - 1) // 3 + 1
    return {
        "label": "中国 10 年期国债",
        **summary,
        "years": [],
        "alpha": (stock["xirr"] - summary["xirr"]) if stock.get("xirr") is not None else None,
        "excess_pnl_cny": _money(diff),
        "quote_date": f"{latest_d.year}-Q{q_num}",
        "expected_date": f"{latest_d.year}-Q{q_num}",
        "verification": "中债季度参考",
        "quote_note": "中债 10 年期国债季度收益率",
        "quote_usable": True,
        "is_rate_baseline": True,
    }


def benchmark_comparison(quotes, stock_flows, stock_missing, market, through, years, stock, enabled=None):
    history = defaultdict(list)
    for row in quotes:
        history[row["benchmark_id"]].append((row["date"], decimal(row["adj_close"], positive=True)))
    for series in history.values():
        series.sort()
    definitions = {key: (label, {key: Decimal(1)}) for key, (_, _, label) in BENCHMARKS.items()}
    first = min((day for day, _ in stock_flows + stock_missing), default=None)
    if first is None:
        return {}

    def price(benchmark_id, day):
        series = history[benchmark_id]
        day = day.isoformat()
        index = bisect_right(series, day, key=lambda row: row[0])
        fx = market.fx(BENCHMARKS[benchmark_id][1], day)
        if index and fx is not None:
            observed, adj_close = series[index - 1]
            return observed, adj_close * fx
        return None, None

    benchmarks = {}
    for key, (label, weights) in definitions.items():
        if enabled is not None and key not in enabled:
            continue
        units = dict.fromkeys(weights, ZERO)
        begin, start = ZERO, first
        missing_prices, annual = set(), []
        nav = net = None
        for year in (row for row in years if row["year"] >= first.year):
            end = date.fromisoformat(year["end_date"])
            annual_flows = [(day, amount) for day, amount in stock_flows if day.year == end.year]
            for day, amount in annual_flows:
                for component, weight in weights.items():
                    _, entry = price(component, day)
                    if entry is None:
                        missing_prices.add(f"{component} {day}")
                    else:
                        units[component] += amount * weight / entry
            observations = {component: price(component, end) for component in weights}
            missing_value = [component for component, (_, value) in observations.items() if value is None]
            flow_fx_missing = any(day <= end for day, _ in stock_missing)
            net = None if flow_fx_missing else sum((a for d, a in stock_flows if d <= end), ZERO)
            nav = None
            if not (missing_prices or missing_value or flow_fx_missing):
                nav = sum((units[c] * value for c, (_, value) in observations.items()), ZERO)
            pnl = _difference(nav, begin, sum((a for _, a in annual_flows), ZERO))
            annual.append({
                "year": end.year, "end_date": end.isoformat(), "begin_nav_cny": _money(begin),
                "end_nav_cny": _money(nav), "pnl_cny": _money(pnl),
                "dietz_return": _dietz(begin, pnl, annual_flows, start, end),
                "quote_dates": {c: day for c, (day, _) in observations.items()},
                "missing_prices": sorted(missing_prices | {f"{c} {end}" for c in missing_value}),
            })
            begin, start = nav, end
        summary = _summary(stock_flows, net, nav, through)
        difference = _difference(decimal(stock["total_pnl_cny"]) if stock["total_pnl_cny"] is not None else None,
                                 decimal(summary["total_pnl_cny"]) if summary["total_pnl_cny"] is not None else None)
        benchmarks[key] = {
            "label": label, **summary, "years": annual,
            "units": {component: float(amount) if not missing_prices and net is not None else None
                      for component, amount in units.items()},
            "alpha": stock["xirr"] - summary["xirr"] if stock["xirr"] is not None and summary["xirr"] is not None else None,
            "excess_pnl_cny": _money(difference),
        }
    return benchmarks


def return_attribution(store, trades, actions, flows, snapshots, market, through, years, stock, stock_start):
    stocks = {a for a in brokerage_accounts(store) if store.accounts[a]["include_in_portfolio"]}
    openings = [r for r in store.read("opening_balances") if r["account_id"] in stocks]
    positions, _ = portfolio(trades, actions, flows, market, through.isoformat(), openings)
    price_pnl, dividends, interest, fees = ZERO, ZERO, ZERO, ZERO
    gaps, contributions = set(), []
    index_codes = store.config("cashflow_policy").get("broad_index_codes", [])
    index_total = stock_total = ZERO
    for (venue, code, currency), position in sorted(merged_positions(positions).items()):
        quote = market.price((venue, code, currency), through.isoformat())
        fx = market.fx(currency, through.isoformat())
        value = ZERO if not position.shares else position.shares * quote[1] if quote else None
        if position.missing_cost:
            gaps.add(f"{venue} {code}")
            continue
        price_pnl += position.realized_ex_fee_cny
        if value is not None and fx is not None:
            price_pnl += (value - position.ex_fee) * fx
        if (value is None or (position.shares and fx is None) or position.missing_fx
                or position.missing_cost or position.missing_fee):
            gaps.add(f"{venue} {code}")
        if value is None or (position.shares and fx is None) or position.missing_fx or position.missing_cost:
            continue
        unrealized = value * (fx or ZERO) - position.cost_cny
        cumulative = position.realized_cny + unrealized + position.dividends_cny
        if code in index_codes:
            index_total += cumulative
        else:
            stock_total += cumulative
        contributions.append((cumulative, {
            "code": code, "name": asset_name(store, code, venue) or code, "market": venue,
            "status": "在持" if position.shares else "已清仓", "cum_cny": _money(cumulative),
            "realized_cny": _money(position.realized_cny), "unrealized_cny": _money(unrealized),
            "div_cny": _money(position.dividends_cny),
        }))

    def converted(row, day, amount):
        fx = market.fx(row["currency"], day)
        if fx is None and amount:
            gaps.add(f'{row["currency"]}/CNY {day}')
        return amount * (fx or ZERO)

    for row in trades:
        fees -= converted(row, row["trade_date"], decimal(row["fee"]) if row["fee"] else ZERO)
    for row in flows:
        day = row["settle_date"] or row["date"]
        if day > through.isoformat():
            continue
        kind, amount = row["type"], decimal(row["amount"])
        if kind in {"DIVIDEND", "DIVIDEND_TAX"}:
            dividends += converted(row, day, amount)
        elif kind == "INTEREST":
            interest += converted(row, day, amount)
        elif kind == "FEE":
            fees += converted(row, day, amount)
    for row in verified_snapshots(snapshots, "mmf", through.isoformat()).values():
        gain = mmf_yield(row, flows)
        if gain is not None:
            interest += converted(row, row["date"], gain)

    has_foreign = (
        any(ccy != "CNY" for (_, _, ccy) in merged_positions(positions))
        or any(r["currency"] != "CNY" for r in trades)
        or any(r["currency"] != "CNY" for r in flows)
        or any(r["currency"] != "CNY" for r in openings)
    )
    fx_translation = ZERO if not has_foreign else None
    if has_foreign:
        fx_sum = ZERO
        fx_ok = True
        for row in openings:
            if row["currency"] == "CNY" or row["kind"] != "account_nav" or not row["opening_value"]:
                continue
            r0 = market.fx(row["currency"], row["date"])
            r1 = market.fx(row["currency"], through.isoformat())
            if r0 is None or r1 is None:
                fx_ok = False
                break
            fx_sum += decimal(row["opening_value"]) * (r1 - r0)
        for row in flows:
            day = row["settle_date"] or row["date"]
            if day > through.isoformat() or row["currency"] == "CNY" or row["type"] not in CAPITAL_TYPES:
                continue
            r0 = market.fx(row["currency"], day)
            r1 = market.fx(row["currency"], through.isoformat())
            if r0 is None or r1 is None:
                fx_ok = False
                break
            fx_sum += decimal(row["amount"]) * (r1 - r0)
        if fx_ok and (any(r["currency"] != "CNY" and r["kind"] == "account_nav" for r in openings)
                      or any(r["currency"] != "CNY" and r["type"] in CAPITAL_TYPES for r in flows)):
            fx_translation = fx_sum

    buckets = {
        "原币证券价差_CNY": _money(price_pnl), "股息净收入_CNY": _money(dividends),
        "利息与货基收益_CNY": _money(interest), "显性交易税费_CNY": _money(fees),
    }
    total = stock["total_pnl_cny"]
    residual = None if total is None else decimal(total) - sum((decimal(v) for v in buckets.values()), ZERO)
    unexplained = None if residual is None else (residual if fx_translation is None else residual - fx_translation)
    buckets["汇率折算影响_CNY"] = _money(fx_translation)
    buckets["未解释残差_CNY"] = _money(unexplained)
    buckets["汇率与残差影响_CNY"] = _money(residual)
    rates = [r["dietz_return"] for r in years if stock_start and r["year"] >= stock_start.year]
    days = (through - stock_start).days if stock_start else 0
    chain = prod(1 + rate for rate in rates) if rates and all(r is not None and r >= -1 for r in rates) else None
    annualized = chain ** (365 / days) - 1 if chain is not None and days >= 30 else None
    return {
        "twr_cumulative": chain - 1 if chain is not None else None, "twr_annualized": annualized,
        "timing_gap": stock["xirr"] - annualized if annualized is not None and stock["xirr"] is not None else None,
        "total_pnl_cny": total, "pnl_buckets": buckets, "component_gaps": sorted(gaps),
        "top_winners": [r for amount, r in sorted(contributions, key=lambda pair: -pair[0]) if amount > 0][:5],
        "top_losers": [r for amount, r in sorted(contributions, key=lambda pair: pair[0]) if amount < 0][:5],
        "index_vs_stocks": {"broad_index_cny": _money(index_total), "individual_stocks_cny": _money(stock_total)},
    }


def annual_performance(store, trades, actions, flows, snapshots, market, through, *, diagnostics=False, legacy_schema=False):
    """Build the annual stock series and cumulative stock, fund and combined summaries."""
    through_day = iso_date(through)
    initial, trades, flows, snapshots = increments(store, through, trades, flows, snapshots)
    _, starts = epoch(store, through)
    selected = {k for k, v in store.accounts.items() if v["include_in_portfolio"]}
    stocks = selected & brokerage_accounts(store)
    funds = selected - stocks
    current = account_valuations(store, trades, actions, flows, snapshots, market, through)
    # A snapshot without an opening or a capital history cannot be counted as profit.
    funded = {r["account_id"] for r in flows if r["type"] in CAPITAL_TYPES}
    funded.update(r["account_id"] for r in trades if r["side"] in {"TRANSFER_IN", "TRANSFER_OUT"})
    funded.update(r["account_id"] for r in store.read("fund_cashflows")
                  if starts.get(r["account_id"], "") < r["date"] <= through)
    funded.update(r["account_id"] for r in initial)
    other_flows = [r for r in flows if r["account_id"] in funds and r["type"] in CAPITAL_TYPES]
    trades = [r for r in trades if r["account_id"] in stocks]
    flows = [r for r in flows if r["account_id"] in stocks]
    stock_flows, stock_missing = _stock_cashflows(trades, flows, market, through)
    fund_flows = [(iso_date(r["date"]), decimal(r["amount_cny"])) for r in store.read("fund_cashflows")
                  if r["account_id"] in funds and starts.get(r["account_id"], "") < r["date"] <= through]
    missing_fund_fx = set()
    for row in other_flows:
        fx = market.fx(row["currency"], row["date"])
        if fx is None:
            missing_fund_fx.add(row["currency"])
        else:
            fund_flows.append((iso_date(row["date"]), decimal(row["amount"]) * fx))
    fund_changed = bool(fund_flows)
    stock_changed = bool(trades or flows)
    for r in snapshots:
        acct = r["account_id"]
        if acct in starts and r["date"] > starts[acct] and r["type"] == "account_net":
            stock_changed |= acct in stocks
            fund_changed |= acct in funds
    incomplete = {acct for acct in selected - funded if acct in current and current[acct].effective_nav_cny}
    observed_days = [iso_date(r["trade_date"]) for r in trades] + [iso_date(r["date"]) for r in flows]
    observed_days.extend(iso_date(r["date"]) for r in snapshots if r["account_id"] in stocks & starts.keys()
                         and r["type"] == "account_net" and r["date"] > starts[r["account_id"]])
    for acct, day, amount in opening_nav(initial, market):
        if acct not in selected:
            continue
        if amount is None:
            incomplete.add(acct)
        elif amount:
            (stock_flows if acct in stocks else fund_flows).append((iso_date(day), amount))
    stock_flows.sort()
    fund_flows.sort()
    first = min((day for day, _ in stock_flows + fund_flows + stock_missing), default=None)
    years, annual_pnls, cumulative_pnls = [], [], []
    begin, start = ZERO, first
    prev_fund_nav: Decimal | None = ZERO
    stock_nav = stock_net = ZERO
    calendar_years = range(first.year, through_day.year + 1) if first else ()
    for year in calendar_years:
        end = min(date(year, 12, 31), through_day)
        stock_nav, missing_prices, missing_fx, snapshot_dates = _stock_nav(
            store, stocks, trades, actions, flows, snapshots, market, end, through_day, values=current if end == through_day else None,
        )
        annual_flows = [(day, amount) for day, amount in stock_flows if day.year == year]
        cum_flows = [(day, amount) for day, amount in stock_flows if day <= end]
        missing_annual = {currency for day, currency in stock_missing if day.year == year}
        net = None if missing_annual else sum((amount for _, amount in annual_flows), ZERO)
        fund = sum((amount for day, amount in fund_flows if day.year == year), ZERO)
        stock_net = None if any(day <= end for day, _ in stock_missing) else sum(
            (amount for _, amount in cum_flows), ZERO,
        )
        covered = (bool(cum_flows) and not (incomplete & stocks) and stock_net is not None
                   and any(d <= end for d in observed_days) and (end - cum_flows[0][0]).days >= 30)
        pnl = _difference(stock_nav, begin, net) if covered else None
        cumulative_pnl = _difference(stock_nav, stock_net) if covered else None
        if pnl is not None:
            annual_pnls.append(pnl)
        if cumulative_pnl is not None:
            cumulative_pnls.append((year, cumulative_pnl))
        days = (end - start).days
        avg = None
        if days and begin is not None and net is not None:
            avg = begin + sum((amount * (end - day).days / days for day, amount in annual_flows), ZERO)
        label = str(year)
        if end.month != 12 or end.day != 31:
            label += " YTD"
        elif year == first.year and first.month != 1:
            label += f" ({first.month}–12月)"
        fund_cum_net = None
        if fund_flows and not missing_fund_fx and not (incomplete & funds):
            prior_fund = [amount for day, amount in fund_flows if day <= end]
            if prior_fund:
                fund_cum_net = sum(prior_fund, ZERO)
        fund_year_nav = None
        if funds and fund_cum_net is not None:
            f_source = current if end == through_day else account_valuations(
                store, trades, actions, flows, snapshots, market, end, historical=True,
            )
            f_vals = [f_source[a] for a in sorted(funds) if a in f_source and
                      (f_source[a].verified_snapshot_date or f_source[a].has_capital_flows
                       or f_source[a].latest_activity_date
                       or f_source[a].coverage_status == "estimated_from_snapshot")]
            if f_vals and all(
                v.effective_nav_cny is not None and (
                    end == through_day
                    or (v.verified_snapshot_date and 0 <= (end - date.fromisoformat(v.verified_snapshot_date)).days <= 45)
                )
                for v in f_vals
            ):
                fund_year_nav = sum((v.effective_nav_cny for v in f_vals), ZERO)
        combined_end_nav = (stock_nav + fund_year_nav) if (stock_nav is not None and fund_year_nav is not None) else None
        combined_dietz = None
        combined_pnl = None
        if combined_end_nav is not None and begin is not None and prev_fund_nav is not None and net is not None:
            combined_begin = begin + prev_fund_nav
            annual_fund_flows = [(day, amount) for day, amount in fund_flows if day.year == year]
            combined_pnl = _difference(combined_end_nav, combined_begin, net + fund)
            combined_dietz = _dietz(combined_begin, combined_pnl, sorted(annual_flows + annual_fund_flows), start, end)
        years.append({
            "year": year, "period_label": label, "end_date": end.isoformat(),
            "begin_nav_cny": _money(begin), "stock_net_inflow_cny": _money(net),
            "fund_net_inflow_cny": _money(fund), "end_nav_cny": _money(stock_nav),
            "pnl_cny": _money(pnl), "avg_capital_cny": _money(avg),
            "dietz_return": _dietz(begin, pnl, annual_flows, start, end),
            "cum_stock_inflow_cny": _money(stock_net),
            **({} if legacy_schema else {
                "cum_fund_inflow_cny": _money(fund_cum_net),
                "fund_end_nav_cny": _money(fund_year_nav),
                "combined_end_nav_cny": _money(combined_end_nav),
                "combined_pnl_cny": _money(combined_pnl),
                "combined_dietz_return": combined_dietz,
            }),
            "cum_xirr": _portfolio_xirr(cum_flows, stock_nav, end, 90) if covered else None,
            "missing_prices": sorted(missing_prices), "missing_fx": sorted(missing_fx | missing_annual),
            "stock_snapshot_dates": snapshot_dates,
        })
        begin, start = stock_nav, end
        prev_fund_nav = fund_year_nav if fund_cum_net is not None else ZERO

    if not years:
        stock_nav, _, _, _ = _stock_nav(store, stocks, trades, actions, flows, snapshots, market, through_day, through_day, values=current)
    peak_year, peak_cum_pnl = max(cumulative_pnls, key=lambda item: item[1], default=(None, None))
    if incomplete & stocks or (not stock_flows and stock_nav):
        stock_net = None
    stock_has_explicit_flows = bool(
        [r for r in flows if r["type"] in CAPITAL_TYPES]
        or [r for r in trades if r["side"] in {"TRANSFER_IN", "TRANSFER_OUT"}]
    )
    stock_flow_coverage = "unverified_zero" if (stocks & starts.keys() and not stock_has_explicit_flows) else "observed"
    stock = _summary(stock_flows, stock_net, stock_nav, through_day, changed=stock_changed,
                     estimated=any(not current[a].uses_snapshot and current[a].effective_nav_cny for a in stocks),
                     flow_coverage=stock_flow_coverage)
    stock.update({
        "prev_year_end_xirr": years[-2]["cum_xirr"] if len(years) >= 2 else None,
        "peak_year_pnl": _money(max(annual_pnls, default=None)),
        "peak_cum_pnl_cny": _money(peak_cum_pnl),
        "peak_cum_pnl_year": peak_year,
    })
    fund_values = [current[a] for a in sorted(funds) if a in current and
                   (current[a].verified_snapshot_date or current[a].has_capital_flows or current[a].latest_activity_date
                    or current[a].coverage_status == "estimated_from_snapshot")]
    fund_nav = (sum((v.effective_nav_cny for v in fund_values), ZERO) if fund_values
                and all(v.effective_nav_cny is not None for v in fund_values) else None)
    fund_net = sum((amount for _, amount in fund_flows), ZERO) if fund_flows and not missing_fund_fx and not incomplete & funds else None
    fund_has_explicit_flows = bool(
        [r for r in store.read("fund_cashflows") if r["account_id"] in funds and starts.get(r["account_id"], "") < r["date"] <= through]
        or other_flows
    )
    fund_flow_coverage = "unverified_zero" if (funds & starts.keys() and not fund_has_explicit_flows) else "observed"
    fund = _summary(fund_flows, fund_net, fund_nav, through_day, changed=fund_changed,
                    estimated=any(not v.uses_snapshot for v in fund_values),
                    flow_coverage=fund_flow_coverage)
    fund.update(snapshot_date=max((v.verified_snapshot_date for v in fund_values if v.verified_snapshot_date), default=None),
                missing_fx=sorted(missing_fund_fx.union(*(v.missing_fx for v in fund_values))))
    if any(v.snapshot_stale for v in fund_values):
        fund["coverage_status"] = "stale_snapshot"
    fund_present = bool(fund_flows or fund_values)
    combined_net, combined_nav = stock_net, stock_nav
    if fund_present:
        combined_net = stock_net + fund_net if stock_net is not None and fund_net is not None else None
        combined_nav = stock_nav + fund_nav if stock_nav is not None and fund_nav is not None else None
    combined_flow_coverage = (
        "unverified_zero"
        if (stock_flow_coverage == "unverified_zero" or (fund_present and fund_flow_coverage == "unverified_zero"))
        else "observed"
    )
    open_portfolio_gaps = [
        r for r in store.read("pending_reconciliations")
        if r.get("status") == "open" and r.get("account_id") in selected
        and (not r.get("created_at") or r["created_at"] <= through)
        and r.get("kind") in {"snapshot_gap", "in_transit", "double_count_risk"}
    ]
    combined = _summary(sorted(stock_flows + fund_flows), combined_net, combined_nav, through_day,
                        changed=stock_changed or fund_changed,
                        estimated=any(x["data_status"] == "estimated" for x in (stock, fund)) or bool(open_portfolio_gaps),
                        flow_coverage=combined_flow_coverage)
    stock_start = min((day for day, _ in stock_flows + stock_missing), default=None)
    benchmarks_map = benchmark_comparison(
        store.read("benchmark_quotes"), stock_flows, stock_missing, market, through_day, years, stock, store.settings["benchmarks"],
    ) if stock["data_status"] != "insufficient_data" else {}
    if not legacy_schema and stock["data_status"] != "insufficient_data":
        custom_cn10y = (store.config("cashflow_policy") or {}).get("cn10y_yields")
        cn10y = _cn10y_benchmark(stock_flows, stock_missing, through_day, stock, custom_yields=custom_cn10y)
        if cn10y:
            benchmarks_map["CN10Y"] = cn10y
    result = {
        "through": through, "years": years, "data_status": combined["data_status"], "reason": combined["reason"],
        "summaries": {"股票": stock, "基金": fund, "全家庭合并": combined},
        "benchmarks": benchmarks_map,
        "attribution": return_attribution(
            store, trades, actions, flows, snapshots, market, through_day, years, stock, stock_start,
        ),
    }
    if diagnostics:
        portfolio_flows = sorted(stock_flows + fund_flows)
        comparison = result["benchmarks"]
        twr = result["attribution"]["twr_annualized"]
        method = "年度 Modified Dietz 连乘年化"
        if fund_present:
            comparison, twr = {}, None
            method = "全期 Modified Dietz 年化估算"
            if combined["xirr"] is not None:
                comparison = benchmark_comparison(store.read("benchmark_quotes"), portfolio_flows, [],
                                                  market, through_day, years, combined, store.settings["benchmarks"])
                rate = _dietz(ZERO, combined_nav - combined_net, portfolio_flows, first, through_day)
                if rate is not None and rate >= -1:
                    twr = (1 + rate) ** (365 / (through_day - first).days) - 1
        result["portfolio"] = dict(benchmarks=comparison, twr=twr, method=method)
    return result


def performance_report(store, trades, actions, flows, snapshots, market, through, *, diagnostics=False):
    """Keep historical ledger calculations intact. Publish only comparable terminal values."""
    from .market_health import benchmark_health

    report = annual_performance(store, trades, actions, flows, snapshots, market, through, diagnostics=diagnostics)
    health = benchmark_health(store, through)
    for group in (report, report.get("portfolio", {})):
        for key, item in group.get("benchmarks", {}).items():
            if key not in health:
                continue
            check = health[key]
            item.update(quote_date=check["latest_date"], expected_date=check["expected"],
                        verification=check["verification"], quote_note=check["detail"], quote_usable=check["usable"])
            if check["usable"]:
                continue
            item.update(
                reference_xirr=item.get("xirr"),
                reference_alpha=item.get("alpha"),
                reference_total_pnl_cny=item.get("total_pnl_cny"),
                reference_excess_pnl_cny=item.get("excess_pnl_cny"),
                data_status="insufficient_data", reason=check["detail"],
                xirr=None, alpha=None, excess_pnl_cny=None, total_pnl_cny=None, end_nav_cny=None,
            )
            for year in item["years"]:
                if year["end_date"] == str(through):
                    year.update(end_nav_cny=None, pnl_cny=None, dietz_return=None)
    return report
