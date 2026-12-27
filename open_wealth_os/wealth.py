"""CSV product valuations. An account NAV always takes precedence over its details."""
import json
from collections import defaultdict
from decimal import Decimal

from .accounts import fund_accounts
from .opening import epoch
from .market import resolve_fund_portfolio_valuation
from .storage import FIELDS, FinanceError, decimal


def legacy_holdings(store):
    policy = store.config("cashflow_policy")
    funds = fund_accounts(store)
    result = []
    for index, pf in enumerate(policy.get("fund_portfolios", []), 1):
        acct = pf.get("account_id") or (next(iter(funds)) if len(funds) == 1 else None)
        if not acct:
            raise FinanceError("旧版产品需指定账户")
        mode = "snapshot_bridged" if acct in funds else "manual_value"
        if pf.get("gold_grams") or (pf.get("fund_code") and pf.get("shares")):
            mode = "unit_quote"
        data = dict(pf, account_id=acct, currency=pf.get("currency", "CNY"),
                    id=pf.get("id", f"W-{index}"), valuation_mode=mode,
                    lookthrough_json=json.dumps(policy.get("fund_lookthrough", {}).get(acct, {}), ensure_ascii=False))
        for key in ("cost", "value", "cum_pnl"):
            data[key + "_amount"] = pf.get(key + "_cny")
        result.append({k: "" if data.get(k) is None else str(data[k]) for k in FIELDS["wealth_holdings"]})
    return result


def products(store, market, through):
    rows = store.read("wealth_holdings")
    _, starts = epoch(store, through)
    flows = [r for r in store.read("fund_cashflows") if r["date"] > starts.get(r["account_id"], "")]
    latest_by_id = {}
    order = []
    for idx, row in enumerate(rows):
        if row["as_of"] > through:
            continue
        ident = row["id"]
        if ident not in latest_by_id:
            order.append(ident)
            latest_by_id[ident] = (row["as_of"], idx, row)
        elif (row["as_of"], idx) >= (latest_by_id[ident][0], latest_by_id[ident][1]):
            latest_by_id[ident] = (row["as_of"], idx, row)
    active_rows = [latest_by_id[ident][2] for ident in order]
    for row in active_rows:
        mode = row["valuation_mode"]
        if mode not in {"unit_quote", "snapshot_bridged", "manual_value"}:
            raise FinanceError(f"未知产品估值模式 {mode}")
        acct, ccy = row["account_id"], row["currency"] or "CNY"
        fx = market.fx(ccy, through)
        pf = row | {key + "_cny": row[key + "_amount"] or "0" for key in ("cost", "value", "cum_pnl")}
        if mode == "unit_quote" and not pf["fund_code"] and pf["shares"]:
            pf["fund_code"] = pf["quote_code"]
        rv = resolve_fund_portfolio_valuation(pf, market, through)
        missing = fx is None or (not rv["auto_mode"] and not row["value_amount"])
        if missing:
            yield row, dict(rv, value_cny=None, cum_pnl_cny=None, cost_cny=None,
                            reason="缺汇率" if fx is None else "缺少估值")
            continue
        for key in ("value_cny", "cost_cny", "cum_pnl_cny"):
            rv[key] *= fx
        if not row["cost_amount"]:
            rv["cost_cny"] = None
            rv["cum_pnl_cny"] = decimal(row["cum_pnl_amount"]) * fx if row["cum_pnl_amount"] else None
        elif not row["cum_pnl_amount"]:
            rv["cum_pnl_cny"] = rv["value_cny"] - rv["cost_cny"]
        if mode == "snapshot_bridged":
            delta = sum((decimal(f["amount_cny"]) for f in flows if f["account_id"] == acct
                         and row["as_of"] < f["date"] <= through and
                         (f["product"] in {row["name"], row["id"], row["sub_account"]} and f["product"]
                          or sum(r["account_id"] == acct for r in active_rows) == 1)), Decimal(0))
            rv["value_cny"] += delta
            if rv["cost_cny"] is not None:
                rv["cost_cny"] += delta
        yield row, rv


def split_value(amount, weights, fallback):
    aliases = {"货币现金": "现金货币", "宽基与QDII指数": "宽基指数", "主动权益与混合": "个股权益"}
    parts = defaultdict(Decimal)
    for label, ratio in weights.items():
        if label not in {"as_of", "raw_classes", "note", "source"}:
            parts[aliases.get(label, label)] += amount * decimal(ratio, nonnegative=True)
    remainder = amount - sum(parts.values())
    if remainder:
        parts[fallback or "未穿透基金"] += remainder
    return parts
