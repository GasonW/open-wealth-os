"""Point-in-time account NAVs shared by household reports, returns and reconciliation."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .storage import MARKETS, decimal
from .trades import ZERO, portfolio, trade_cash_amount

from .accounts import brokerage_accounts, fund_accounts
from .opening import increments, opening_nav, epoch
from .wealth import products

VALUATION_WINDOW_DAYS = 7


def stale_quote(store, venue, day, quote):
    if not quote or (day - date.fromisoformat(quote[0])).days <= VALUATION_WINDOW_DAYS:
        return False
    # Only the exact last session may be carried across a documented closure.
    closures = getattr(store, "market_calendar", {}).get(venue, {})
    return closures.get(quote[0], "") < day.isoformat()


@dataclass
class AccountValuation:
    account_id: str
    as_of: str
    verified_snapshot_date: str | None = None
    latest_activity_date: str | None = None
    snapshot_stale: bool = False
    settled_cash: dict[str, Decimal] = field(default_factory=dict)
    unsettled_net: dict[str, Decimal] = field(default_factory=dict)
    mmf_value: dict[str, Decimal] = field(default_factory=dict)
    securities_value_cny: Decimal = ZERO
    reported_nav_cny: Decimal | None = None
    calculated_nav_cny: Decimal | None = None
    effective_nav_cny: Decimal | None = None
    unexplained_diff_cny: Decimal | None = None
    coverage_status: str = "estimated_from_ledger"
    missing_prices: set[str] = field(default_factory=set)
    missing_fx: set[str] = field(default_factory=set)
    uses_snapshot: bool = False
    has_capital_flows: bool = False


def observed_holdings(snapshots, through, excluded):
    """Latest complete holding screenshot per market, only without a position ledger."""
    groups = defaultdict(dict)
    dates = {}
    for r in snapshots:
        if r["type"] != "holding" or r["date"] > through or r["account_id"] in excluded:
            continue
        venue = r.get("market") or next((m for m, c in MARKETS.items() if c == r["currency"]), "")
        key = r["account_id"], venue, r["currency"]
        if r["date"] > dates.get(key, ""):
            dates[key] = r["date"]
            groups[key].clear()
        if r["date"] == dates[key]:
            groups[key][r["code"]] = r | {"market": venue}
    return [row for entries in groups.values() for row in entries.values()]


def verified_snapshots(snapshots, kind, through):
    """One account total regardless of currency, one MMF balance per currency."""
    latest = {}
    for row in sorted(snapshots, key=lambda r: (r["date"], r["verification_status"] == "verified_statement", r["id"])):
        if row["date"] <= through and row["type"] == kind and row["verification_status"].startswith("verified_"):
            key = row["account_id"] if kind == "account_net" else (row["account_id"], row["currency"])
            latest[key] = row
    return latest


def sweep_principals(flows, through):
    totals = defaultdict(Decimal)
    for row in flows:
        if (row["type"] == "FUND_SWEEP" and row["date"] <= through
                and (row["settle_date"] or row["date"]) <= through):
            totals[row["account_id"], row["currency"]] -= decimal(row["amount"])
    return dict(totals)


def mmf_yield(row, flows):
    principal = sweep_principals(flows, row["date"]).get((row["account_id"], row["currency"]))
    return None if principal is None else decimal(row["amount"]) - principal


def nav_conflict(value):
    return (value.unexplained_diff_cny is not None and
            abs(value.unexplained_diff_cny) > max(Decimal("2000"), abs(value.reported_nav_cny) * Decimal("0.03")))


def _excluded_bank_cash(store, row, snapshots, value, market):
    """A securities-only screenshot excludes linked bank deposits from its settled cash."""
    if store is None or row["date"] != value.as_of:
        return ZERO
    scope = store.accounts.get(value.account_id, {}).get("securities_only_snapshots", {})
    cash_id = scope.get(row["id"])
    if not cash_id:
        return ZERO
    for cash in snapshots:
        if (cash["id"] == cash_id and cash["date"] == value.as_of and cash["type"] == "cash"
                and cash["account_id"] == value.account_id and cash["verification_status"].startswith("verified_")):
            currency = cash["currency"]
            fx = market.fx(currency, value.as_of)
            if fx is not None:
                return (value.settled_cash.get(currency, ZERO) - decimal(cash["amount"])) * fx
    return ZERO


def account_valuations(store, trades, actions, flows, snapshots, market, through, *, historical=False):
    """Value at the reporting date. Historical year ends require recent closing snapshots."""
    through = str(through)
    end = date.fromisoformat(through)
    initial, trades, flows, snapshots = increments(store, through, trades, flows, snapshots)
    stocks = brokerage_accounts(store) if store else set()
    fund_ids = fund_accounts(store) if store else set()
    _, starts = epoch(store, through)
    opening = {a: (day, value) for a, day, value in opening_nav(initial, market)}
    wealth = defaultdict(list)
    if store:
        for product, rv in products(store, market, through):
            wealth[product["account_id"]].append((product, rv))
    nets = verified_snapshots(snapshots, "account_net", through)
    fallback = {}
    for r in sorted(snapshots, key=lambda r: (r["date"], r["id"])):
        if r["type"] in {"account_net", "account_display", "cash", "mmf"}:
            fallback.setdefault(r["account_id"], {})[r["type"], r["currency"]] = r
    ledger = starts.keys() | {r["account_id"] for r in trades}
    for r in observed_holdings(snapshots, through, ledger):
        fallback.setdefault(r["account_id"], {})["holding", r["market"], r["code"]] = r
    mmfs = verified_snapshots(snapshots, "mmf", through)
    principals = sweep_principals(flows, through)
    positions, balances = portfolio(trades, actions, flows, market, through, initial)
    activity = defaultdict(str)
    unsettled = defaultdict(Decimal)
    funded = set()
    for row in trades:
        account, day = row["account_id"], row["trade_date"]
        if day <= through:
            activity[account] = max(activity[account], day)
            if row["side"] in {"BUY", "SELL"} and through < (row["settle_date"] or day):
                unsettled[account, row["currency"]] += trade_cash_amount(row)
    for row in flows:
        if row["date"] <= through and row["type"] != "FUND_SWEEP":
            account = row["account_id"]
            activity[account] = max(activity[account], row["date"])
            if row["type"] in {"DEPOSIT", "WITHDRAWAL"}:
                funded.add(account)
    funds = [r for r in store.read("fund_cashflows") if starts.get(r["account_id"], "") < r["date"] <= through] if store else []
    for flow in funds:
        key = flow["account_id"]
        activity[key] = max(activity[key], flow["date"])
    splits = {}
    for row in actions:
        if row["date"] <= through and row["type"] == "SPLIT":
            key = row["market"], row["code"]
            splits[key] = max(splits.get(key, ""), row["date"])

    accounts = stocks | fund_ids | opening.keys() | wealth.keys() | nets.keys() | activity.keys() | {a for a, _ in mmfs.keys() | principals.keys()}
    values = {account: AccountValuation(account, through) for account in sorted(accounts)}
    for (account, currency), amount in balances.items():
        values[account].settled_cash[currency] = amount
    for (account, currency), amount in unsettled.items():
        values[account].unsettled_net[currency] = amount
    for key in mmfs.keys() | principals.keys():
        account, currency = key
        value = values[account]
        if key in principals:
            # Carry the last verified yield forward, applying only subsequent principal movements.
            gain = mmf_yield(mmfs[key], flows) if key in mmfs else None
            value.mmf_value[currency] = principals[key] + (gain or ZERO)
        else:
            # Without sweep entries the broker cash ledger already includes the MMF.
            amount = decimal(mmfs[key]["amount"])
            value.mmf_value[currency] = amount
            if currency in value.settled_cash:
                value.settled_cash[currency] -= amount

    for item in initial:
        acct, ccy = item["account_id"], item["currency"]
        if item["kind"] == "mmf":
            value = values[acct]
            key = acct, ccy
            if key not in mmfs:
                value.mmf_value[ccy] = value.mmf_value.get(ccy, ZERO) + decimal(item["opening_value"])
            elif key not in principals and ccy in value.settled_cash:
                value.settled_cash[ccy] += decimal(mmfs[key]["amount"])

    for (account, venue, code, currency), position in positions.items():
        if not position.shares:
            continue
        value = values[account]
        quote = market.price((venue, code, currency), through)
        fx = market.fx(currency, through)
        if fx is None:
            value.missing_fx.add(currency)
        if (not quote or stale_quote(store, venue, end, quote)
                or quote[0] < splits.get((venue, code), "")):
            value.missing_prices.add(f"{venue} {code}")
        elif fx is not None:
            value.securities_value_cny += position.shares * quote[1] * fx

    for account, value in values.items():
        row = nets.get(account)
        value.latest_activity_date = activity.get(account)
        value.has_capital_flows = account in funded or account in opening or account in wealth
        if row:
            value.verified_snapshot_date = row["date"]
            value.snapshot_stale = activity[account] > row["date"]
            fx = market.fx(row["currency"], through)
            if fx is not None:
                value.reported_nav_cny = decimal(row["amount"]) * fx
        total = value.securities_value_cny
        for components in (value.settled_cash, value.unsettled_net, value.mmf_value):
            for currency, amount in components.items():
                if amount:
                    fx = market.fx(currency, through)
                    if fx is None:
                        value.missing_fx.add(currency)
                    else:
                        total += amount * fx
        config = store.accounts.get(account, {}) if store else {}
        mode = config.get("accounting_mode", "full_ledger")
        details = wealth.get(account, ())
        if details and not row:
            for pf, rv in details:
                if rv["value_cny"] is None:
                    if rv["reason"] == "缺汇率":
                        value.missing_fx.add(pf["currency"])
                    else:
                        value.missing_prices.add(pf["name"])
                else:
                    total += rv["value_cny"]
        nav_only = account in opening and all(r["kind"] == "account_nav" for r in initial if r["account_id"] == account)
        if row and mode != "full_ledger":
            baseline = value.reported_nav_cny
            if baseline is not None and mode == "snapshot_plus_flows":
                baseline += sum((decimal(r["amount_cny"]) for r in funds
                                 if r["account_id"] == account and r["date"] > row["date"]), ZERO)
                for flow in flows:
                    if flow["account_id"] == account and flow["date"] > row["date"] and flow["type"] in {"DEPOSIT", "WITHDRAWAL"}:
                        fx = market.fx(flow["currency"], flow["date"])
                        if fx is None:
                            value.missing_fx.add(flow["currency"])
                        else:
                            baseline += decimal(flow["amount"]) * fx
            value.calculated_nav_cny = None if value.missing_fx else baseline
        elif nav_only and not details:
            base = opening[account][1]
            if base is not None and not value.missing_fx and not value.missing_prices:
                value.calculated_nav_cny = base + total + sum((decimal(f["amount_cny"]) for f in funds
                                                              if f["account_id"] == account), ZERO)
        elif account in fund_ids and not details and account not in opening:
            value.calculated_nav_cny = None
        elif not value.missing_prices and not value.missing_fx:
            value.calculated_nav_cny = total
            if value.reported_nav_cny is not None and value.latest_activity_date:
                value.unexplained_diff_cny = value.reported_nav_cny - total
                value.unexplained_diff_cny += _excluded_bank_cash(store, row, snapshots, value, market)
        if account in opening and not activity[account] and not row and value.missing_prices:
            value.calculated_nav_cny = opening[account][1]
        if not row and not value.latest_activity_date and account not in opening and not details and account in fallback:
            observations = list(fallback[account].values())
            totals = [r for r in observations if r["type"] in {"account_net", "account_display"}]
            selected = [max(totals, key=lambda r: r["date"])] if totals else observations
            subtotal = ZERO
            for item in selected:
                fx = market.fx(item["currency"], through)
                if fx is None:
                    value.missing_fx.add(item["currency"])
                else:
                    subtotal += decimal(item["amount"]) * fx
            value.calculated_nav_cny = subtotal if not value.missing_fx else None
            value.coverage_status = "estimated_from_snapshot"
        if row and not value.latest_activity_date and account not in opening and not details:
            value.calculated_nav_cny = value.reported_nav_cny
        same_day_required = (
            mode == "full_ledger" and value.has_capital_flows and value.calculated_nav_cny is not None
            # Explicit legacy statement replay. Normal full ledgers mark to market.
            and not (store and store.settings.get("valuation_basis") == "last_verified")
        )
        value.uses_snapshot = bool(row and not value.snapshot_stale and (
            row["date"] == through if same_day_required
            else (not historical or (end - date.fromisoformat(row["date"])).days <= VALUATION_WINDOW_DAYS)
        ))
        value.effective_nav_cny = value.reported_nav_cny if value.uses_snapshot else value.calculated_nav_cny
        if value.snapshot_stale:
            value.coverage_status = "stale_snapshot"
        elif value.uses_snapshot:
            value.coverage_status = "conflict" if nav_conflict(value) or value.reported_nav_cny is None else "verified"
        if row and value.reported_nav_cny is None and (value.uses_snapshot or account in fund_ids):
            value.missing_fx.add(row["currency"])
    return values
