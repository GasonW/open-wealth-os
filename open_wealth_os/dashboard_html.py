"""Self-contained, mobile-first interactive HTML financial & portfolio dashboard."""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

from . import __version__, weekly_chart
from .accounts import account_owner, fund_accounts, included
from .events import LABELS
from .market import BENCHMARKS
from .i18n import (
    CURRENCY_SYMBOLS,
    account_label,
    asset_name,
    cashflow_type_label,
    expense_type_label,
    normalize_plan_status,
    plan_display,
    plan_status_label,
    side_label,
    snapshot_type_label,
    verification_label,
)
from .reconcile_audit import LIQUID_SNAPSHOT_TYPES, PAIRED
from .signals import gap_matches
from .storage import decimal
from .sync import policy_detail_path
from .trades import ZERO
from .valuation import VALUATION_WINDOW_DAYS, mmf_yield, verified_snapshots
from .wealth import products, split_value


def _q(val: Decimal | None, places: int = 2) -> float | None:
    if val is None:
        return None
    return float(val.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _fmt(val: Decimal | None, places: int = 2) -> str:
    if val is None:
        return "-"
    quantized = val.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f"{quantized:,.{places}f}"


def _shares_str(val: Decimal) -> str:
    text = format(val.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def build_dashboard_payload(
    store,
    through: str,
    household: dict,
    signals: list[dict],
    merged_positions: dict,
    account_positions: dict,
    gaps: list[tuple],
    expense_totals: tuple,
    trades: list[dict],
    flows: list[dict],
    policies: list[dict],
    cards: dict,
    manifest: list[dict],
    market,
    *,
    period: tuple[str, str, str] | None = None,
    cash_balances: dict | None = None,
    events=(),
    snapshots=(),
    expenses=(),
    audit: dict | None = None,
    performance: dict | None = None,
    freshness: dict | None = None,
    weekly_curve: dict | None = None,
) -> dict:
    # 1. Build structured merged & per-account position items
    per_code_accounts: dict[tuple[str, str], list[dict]] = defaultdict(list)
    account_items = []
    metrics_holdings = []
    for (acct_id, mkt, code, curr), p in sorted(account_positions.items()):
        quote_row = market.price((mkt, code, curr), through)
        price = quote_row[1] if quote_row else None
        fx = market.fx(curr, through)
        cur_val = price * p.shares if price is not None else (ZERO if not p.shares else None)
        val_cny = cur_val * fx if cur_val is not None and fx else None
        unreal = cur_val - p.cost if cur_val is not None and not p.missing_cost else None
        unreal_cny = val_cny - p.cost_cny if val_cny is not None and not p.missing_fx and not p.missing_cost else None
        cum = (p.realized + unreal + p.dividends) if (unreal is not None and not p.missing_cost) else None
        cum_cny = (p.realized_cny + unreal_cny + p.dividends_cny) if (unreal_cny is not None and not p.missing_cost) else None
        acct_name = account_label(acct_id, store)
        name = asset_name(store, code, mkt) or code
        item = {
            "account": acct_name, "accountId": acct_id, "owner": account_owner(store, acct_id),
            "market": mkt,
            "code": code,
            "name": name,
            "currency": curr,
            "symbol": CURRENCY_SYMBOLS.get(curr, curr + " "),
            "shares": _shares_str(p.shares),
            "sharesNum": float(p.shares),
            "avgCost": _q(p.cost / p.shares, 4) if p.shares and not p.missing_cost else None,
            "price": _q(price, 4),
            "quoteDate": quote_row[0] if quote_row else "-",
            "costOrig": _q(None if p.missing_cost else p.cost),
            "valueOrig": _q(cur_val),
            "unrealOrig": _q(unreal),
            "realizedOrig": _q(p.realized),
            "divOrig": _q(p.dividends),
            "cumOrig": _q(cum),
            "costCny": _q(None if p.missing_fx or p.missing_cost else p.cost_cny),
            "valueCny": _q(val_cny),
            "unrealCny": _q(unreal_cny),
            "realizedCny": _q(None if p.missing_fx else p.realized_cny),
            "divCny": _q(None if p.missing_fx else p.dividends_cny),
            "cumCny": _q(cum_cny),
        }
        account_items.append(item)
        metrics_holdings.append(item | {
            "cumCny": cum_cny,
            "valueCny": val_cny,
            "realizedCnyRaw": None if p.missing_fx or p.missing_cost else p.realized_cny,
            "unrealCnyRaw": unreal_cny,
            "divCnyRaw": None if p.missing_fx else p.dividends_cny,
        })
        if p.shares > 0:
            per_code_accounts[(mkt, code)].append({
                "account": acct_name, "accountId": acct_id, "owner": account_owner(store, acct_id),
                "shares": _shares_str(p.shares),
                "avgCost": _fmt(p.cost / p.shares, 2) if p.shares and not p.missing_cost else "-",
            })

    active_holdings = []
    closed_holdings = []
    total_mkt_cny = ZERO
    total_cost_cny = ZERO
    total_realized_cny = ZERO
    total_unrealized_cny = ZERO
    total_div_cny = ZERO
    market_buckets: dict[str, Decimal] = defaultdict(Decimal)

    for (mkt, code, curr), p in sorted(merged_positions.items()):
        quote_row = market.price((mkt, code, curr), through)
        price = quote_row[1] if quote_row else None
        fx = market.fx(curr, through)
        cur_val = price * p.shares if price is not None else (ZERO if not p.shares else None)
        val_cny = cur_val * fx if cur_val is not None and fx else None
        unreal = cur_val - p.cost if cur_val is not None and not p.missing_cost else None
        unreal_cny = val_cny - p.cost_cny if val_cny is not None and not p.missing_fx and not p.missing_cost else None
        cum = (p.realized + unreal + p.dividends) if (unreal is not None and not p.missing_cost) else None
        cum_cny = (p.realized_cny + unreal_cny + p.dividends_cny) if (unreal_cny is not None and not p.missing_cost) else None

        if not p.missing_fx:
            total_realized_cny += p.realized_cny
            total_div_cny += p.dividends_cny
        if p.shares > 0 and val_cny is not None:
            total_mkt_cny += val_cny
            market_buckets[mkt] += val_cny
        if p.shares > 0 and not p.missing_fx:
            total_cost_cny += p.cost_cny
        if p.shares > 0 and unreal_cny is not None:
            total_unrealized_cny += unreal_cny

        flags = []
        if p.missing_cost:
            flags.append("成本待核")
        if p.missing_fee:
            flags.append("手续费待核")
        if p.missing_fx or fx is None:
            flags.append("缺汇率")
        if cur_val is None:
            flags.append("缺报价")

        pct_return = float(unreal / p.cost * 100) if (p.shares > 0 and p.cost > 0 and unreal is not None) else None
        name = asset_name(store, code, mkt) or code
        entry = {
            "account": "合并",
            "market": mkt,
            "code": code,
            "name": name,
            "currency": curr,
            "symbol": CURRENCY_SYMBOLS.get(curr, curr + " "),
            "shares": _shares_str(p.shares),
            "sharesNum": float(p.shares),
            "avgCost": _q(p.cost / p.shares, 4) if p.shares and not p.missing_cost else None,
            "exFeeCost": _q(p.ex_fee / p.shares, 4) if p.shares and not p.missing_cost else None,
            "price": _q(price, 4),
            "quoteDate": quote_row[0] if quote_row else "-",
            "quoteSource": quote_row[2] if quote_row else "-",
            "costOrig": _q(None if p.missing_cost else p.cost),
            "valueOrig": _q(cur_val),
            "unrealOrig": _q(unreal),
            "unrealPct": round(pct_return, 2) if pct_return is not None else None,
            "realizedOrig": _q(p.realized),
            "divOrig": _q(p.dividends),
            "cumOrig": _q(cum),
            "costCny": _q(None if p.missing_fx or p.missing_cost else p.cost_cny),
            "valueCny": _q(val_cny),
            "unrealCny": _q(unreal_cny),
            "realizedCny": _q(None if p.missing_fx else p.realized_cny),
            "divCny": _q(None if p.missing_fx else p.dividends_cny),
            "cumCny": _q(cum_cny),
            "note": "；".join(flags) if flags else "",
            "breakdown": per_code_accounts.get((mkt, code), []),
        }
        if p.shares > 0:
            active_holdings.append(entry)
        else:
            closed_holdings.append(entry)

    for item in active_holdings:
        if item["valueCny"] is not None and total_mkt_cny > 0:
            item["weightPct"] = round(item["valueCny"] / float(total_mkt_cny) * 100, 2)
        else:
            item["weightPct"] = 0.0

    active_holdings.sort(key=lambda x: -(x["valueCny"] or 0.0))
    closed_holdings.sort(key=lambda x: -(abs(x["cumCny"] or 0.0)))
    active_account_items = [x for x in account_items if x["sharesNum"] > 0]
    for r in household.get("observed_holdings", []):
        curr = r.get("currency", "CNY")
        val_cny = _q(r["valueCny"])
        active_account_items.append({
            "account": r["account"], "accountId": r["accountId"], "owner": r["owner"],
            "market": r["market"], "code": r["code"], "name": r["name"],
            "currency": curr, "symbol": CURRENCY_SYMBOLS.get(curr, curr + " "),
            "shares": _shares_str(decimal(r["sharesNum"])), "sharesNum": r["sharesNum"],
            "avgCost": None, "price": None, "quoteDate": "-",
            "costOrig": None, "valueOrig": None, "unrealOrig": None,
            "realizedOrig": None, "divOrig": None, "cumOrig": None,
            "costCny": None, "valueCny": val_cny, "unrealCny": None,
            "realizedCny": None, "divCny": None, "cumCny": None,
            "note": "快照持仓",
        })
    acct_total_cny = sum((x["valueCny"] or 0.0) for x in active_account_items)
    denom_cny = float(total_mkt_cny) if total_mkt_cny > 0 else acct_total_cny
    for item in active_account_items:
        if item["valueCny"] is not None and denom_cny > 0:
            item["weightPct"] = round(item["valueCny"] / denom_cny * 100, 2)
        else:
            item["weightPct"] = 0.0
    active_account_items.sort(key=lambda x: -(x["valueCny"] or 0.0))

    totals, cat_totals, expense_count, missing_expenses = expense_totals
    inc_cny, exp_cny = totals["income"], totals["expense"]

    expense_cats = [
        {
            "type": expense_type_label(kind),
            "category": cat,
            "amountCny": _q(val),
        }
        for (kind, cat), val in sorted(cat_totals.items(), key=lambda x: -x[1])
    ]

    expense_rows = []
    monthly_totals = defaultdict(lambda: {"income": ZERO, "expense": ZERO, "count": 0, "missing": 0})
    if not period:
        monthly_totals[through[:7]]
    for row in sorted(expenses, key=lambda r: (r["date"], r["id"]), reverse=True):
        if row["date"] > through or period and row["date"] < period[2]:
            continue
        amount = decimal(row["amount"])
        fx = market.fx(row["currency"], row["date"])
        amount_cny = amount * fx if fx is not None else None
        month = row["date"][:7]
        mt = monthly_totals[month]
        mt["count"] += 1
        if amount_cny is None:
            mt["missing"] += 1
        else:
            mt[row["type"]] += amount_cny
        expense_rows.append(row | {
            "month": month,
            "account": account_label(row["account_id"], store),
            "typeLabel": expense_type_label(row["type"]),
            "amountCny": _q(amount_cny),
        })
    monthly_expenses = []
    for month, mt in sorted(monthly_totals.items(), reverse=True):
        income, expense = mt["income"], mt["expense"]
        net = income - expense
        monthly_expenses.append({
            "month": month, "count": mt["count"], "incomeCny": _q(income), "expenseCny": _q(expense),
            "netCny": _q(net), "missing": mt["missing"],
            "rate": _q(net / income * 100, 1) if income and not mt["missing"] else None,
        })

    all_trades = []
    period_trades = [r for r in trades if r["trade_date"] <= through and (not period or r["trade_date"] >= period[2])]
    for r in sorted(period_trades, key=lambda r: (r["trade_date"], r["id"]), reverse=True):
        all_trades.append({
            "id": r["id"],
            "date": r["trade_date"],
            "account": account_label(r["account_id"], store),
            "market": r["market"],
            "name": asset_name(store, r["code"], r["market"]) or r["code"],
            "code": r["code"],
            "side": side_label(r["side"]),
            "quantity": _shares_str(decimal(r["quantity"])),
            "price": _shares_str(decimal(r["price"])),
            "fee": _shares_str(decimal(r["fee"])) if r["fee"] != "" else "",
            "currency": r["currency"],
            "verification": verification_label(r["verification_status"]),
            "verified": r["verification_status"].startswith("verified_"),
            "plan": plan_display(r["plan_id"], cards),
            "planPath": cards[r["plan_id"]][0].relative_to(store.vault).as_posix() if r["plan_id"] in cards else "",
            "note": "；".join(filter(None, (r["reason"], r["review"], r["cost_note"]))),
        })

    all_flows = []
    period_flows = [r for r in flows if r["date"] <= through and (not period or r["date"] >= period[2])]
    period_invest_income = defaultdict(lambda: ZERO)
    for r in sorted(period_flows, key=lambda r: (r["date"], r["id"]), reverse=True):
        code = r["code"]
        name = asset_name(store, code)
        if r["type"] in {"DIVIDEND", "DIVIDEND_TAX", "INTEREST"}:
            fx = market.fx(r["currency"], r["date"])
            if fx is not None:
                bucket = "投资利息收益" if r["type"] == "INTEREST" else "证券股息分红"
                period_invest_income[bucket] += decimal(r["amount"]) * fx
        all_flows.append({
            "id": r["id"],
            "date": r["date"],
            "account": account_label(r["account_id"], store),
            "type": cashflow_type_label(r["type"]),
            "asset": f"{name} · {code}" if name and name != code else code,
            "amount": r["amount"],
            "currency": r["currency"],
            "verification": verification_label(r["verification_status"]),
            "verified": r["verification_status"].startswith("verified_"),
            "note": r["note"],
        })

    snapshot_items = []
    for row in household.get("snapshot_items", ()):
        amount = decimal(row["amount"])
        fx = market.fx(row["currency"], through)
        snapshot_items.append(row | {
            "account": account_label(row["account_id"], store),
            "typeLabel": snapshot_type_label(row["type"]),
            "amountCny": _q((-abs(amount) if row["type"] == "liability" else amount) * fx) if fx is not None else None,
            "verification": verification_label(row["verification_status"]),
            "verified": row["verification_status"].startswith("verified_"),
        })

    policy_rows = []
    for row in sorted(policies, key=lambda r: (r["member"], r["category"], r["product"], r["id"])):
        path = policy_detail_path(row["detail"])
        policy_rows.append(row | {"detailPath": path.as_posix() if path else ""})
    coverage = [
        (member, sum(row["member"] == member and row["status"] == "生效" for row in policies))
        for member in store.settings["insured_members"]
    ]

    plan_items = []
    for plan_id, (path, fields, _) in cards.items():
        stem = path.stem
        title = stem.split(" - ", 1)[1] if " - " in stem else stem
        date_part = stem.split(" - ", 1)[0] if " - " in stem else (fields.get("created", "")[:10] or "-")
        raw_digits = "".join(ch for ch in date_part if ch.isdigit())[:8]
        if len(raw_digits) != 8:
            raw_digits = "".join(ch for ch in str(fields.get("created", ""))[:10] if ch.isdigit())[:8]
        tickers = fields.get("tickers", [])
        ticker_names = [f"{asset_name(store, c) or c} ({c})" if asset_name(store, c) and asset_name(store, c) != c else c for c in tickers]
        norm_status = normalize_plan_status(fields.get("status", ""))
        plan_items.append({
            "id": plan_id,
            "date": date_part,
            "sortDate": raw_digits or "00000000",
            "isClosed": norm_status == "closed",
            "title": title,
            "market": fields.get("market", "-"),
            "direction": side_label(fields.get("direction", "-")),
            "path": path.relative_to(store.vault).as_posix(),
            "status": plan_status_label(fields.get("status", "")),
            "statusCode": norm_status or fields.get("status", ""),
            "tickers": "、".join(ticker_names) if ticker_names else "-",
        })
    plan_items.sort(key=lambda p: (p["sortDate"], 0 if p["isClosed"] else 1, p["id"]), reverse=True)

    gap_items = []
    matched_count = 0
    for acct_id, code, scr, calc, diff, day in gaps:
        is_ok = gap_matches(diff)
        if is_ok:
            matched_count += 1
        gap_items.append({
            "account": account_label(acct_id, store),
            "code": code,
            "name": asset_name(store, code) or code,
            "screenshot": scr,
            "ledger": calc,
            "diff": diff,
            "date": day,
            "ok": is_ok,
        })

    pdf_total = sum(1 for r in manifest if r["type"] == "pdf")
    pdf_pending = sum(1 for r in manifest if r["type"] == "pdf" and r["status"] == "pending")
    verified_trades = sum(1 for r in trades if r["verification_status"] == "verified_statement")

    total_cum_cny = total_realized_cny + total_unrealized_cny + total_div_cny
    if any(p.missing_cost for p in merged_positions.values()):
        total_cum_cny = total_cost_cny = total_unrealized_cny = total_realized_cny = None
    markets_dist = [
        {
            "market": mkt,
            "valueCny": _q(val),
            "pct": round(float(val / total_mkt_cny * 100), 1) if total_mkt_cny > 0 else 0.0,
        }
        for mkt, val in sorted(market_buckets.items(), key=lambda x: -x[1])
    ]

    metrics = investment_metrics(store, through, household, metrics_holdings, total_mkt_cny, total_cum_cny,
                                 market, snapshots, flows, period)
    owner_views = metrics["ownerViews"]
    audit_view = None
    if audit:
        audit_view = audit | {
            "账户资金守恒": [
                r | {"account": account_label(r["account_id"], store)}
                for r in audit.get("账户资金守恒", ())
            ],
            "跨账户划转互验": [
                r | {
                    "legs": [
                        leg | {"account": account_label(leg["account_id"], store)}
                        for leg in r.get("legs", ())
                    ]
                }
                for r in audit.get("跨账户划转互验", ())
            ],
            "未配对疑似划转": [
                c | {
                    "outflow_label": account_label(c["outflow_account"], store),
                    "inflow_label": account_label(c["inflow_account"], store),
                }
                for c in audit.get("未配对疑似划转", ())
            ],
            "去重净投入汇总": audit.get("去重净投入汇总", {}),
        }

    for pr in policy_rows:
        m_name = pr.get("member") or ""
        pr["owner"] = next((m["id"] for m in store.settings["members"] if m_name in (m["name"], m["id"])), "shared")

    property_cny = decimal(owner_views["all"]["propertyCny"])
    debt_cny = decimal(owner_views["all"]["debtCny"])
    financial_cny = decimal(owner_views["all"]["financialCny"])

    return {
        "asOf": through, "members": store.settings["members"], "modules": store.settings["enabled_modules"],
        "accountLabels": {k: account_label(k, store) for k in store.accounts},
        "audit": audit_view,
        "performance": performance,
        "freshness": freshness,
        **metrics,
        "corporateEvents": [r | {"name": asset_name(store, r["code"], r["market"]) or r["code"],
                                 "account": account_label(r["account_id"], store)}
                            for r in [e for e in events if e["status"] != "reconciled"]
                            + [e for e in events if e["status"] == "reconciled"][:10]],
        "period": period,
        "periodTradeCount": len(period_trades),
        "periodInvestIncome": [
            {"source": label, "amountCny": _q(val)}
            for label, val in sorted(period_invest_income.items(), key=lambda x: -x[1])
            if val > 0
        ],
        "cashBalances": [
            (account_label(account, store), currency, _q(amount))
            for (account, currency), amount in sorted((cash_balances or {}).items())
        ],
        "kpis": {
            "holdingsCny": _q(total_mkt_cny),
            "holdingsCostCny": _q(total_cost_cny),
            "activeCount": len(active_holdings),
            "closedCount": len(closed_holdings),
            "cumPnlCny": _q(total_cum_cny),
            "realizedCny": _q(total_realized_cny),
            "unrealizedCny": _q(total_unrealized_cny),
            "dividendsCny": _q(total_div_cny),
            "householdTotalCny": _q(household["total_cny"]),
            "householdVerifiedCny": _q(household["verified_cny"]),
            "householdProvisionalCny": _q(household["provisional_cny"]),
            "householdFinancialCny": _q(financial_cny),
            "householdPropertyCny": _q(property_cny),
            "householdDebtCny": _q(debt_cny),
            "monthIncomeCny": _q(inc_cny),
            "monthExpenseCny": _q(exp_cny),
            "monthNetCny": _q(inc_cny - exp_cny),
            "monthExpenseCount": expense_count,
            "missingExpenses": missing_expenses,
            "savingsRate": round(float((inc_cny - exp_cny) / inc_cny * 100), 1) if inc_cny > 0 and not missing_expenses else None,
        },
        "markets": markets_dist,
        "activeHoldings": active_holdings,
        "accountHoldings": active_account_items,
        "closedHoldings": closed_holdings,
        "householdCoverage": household["coverage"],
        "signals": signals,
        "expenseCategories": expense_cats,
        "expenseRows": expense_rows,
        "monthlyExpenses": monthly_expenses,
        "snapshotItems": snapshot_items,
        "policies": policy_rows,
        "policyCoverage": coverage,
        "allTrades": all_trades,
        "allFlows": all_flows,
        "plans": plan_items,
        "weeklyCurve": weekly_curve,
        "reconciliation": {
            "pdfTotal": pdf_total,
            "pdfVerified": pdf_total - pdf_pending,
            "pdfPending": pdf_pending,
            "tradesTotal": len(trades),
            "tradesVerified": verified_trades,
            "gapsMatched": matched_count,
            "gapsTotal": len(gap_items),
            "gaps": gap_items,
        },
    }


def investment_metrics(store, through, household, active_holdings, total_mkt_cny, total_cum_cny,
                       market, snapshots, flows, period=None):
    """Build owner KPIs and independent allocation totals for both HTML and audit."""
    from .opening import increments
    initial, _, flows, snapshots = increments(store, through, [], flows, snapshots)
    policy = store.config("cashflow_policy") or {}
    broad_codes = set(policy.get("broad_index_codes", ()))
    liquid_rows = {}
    mmf_rows = verified_snapshots(snapshots, "mmf", through)
    for r in initial:
        if r["kind"] in LIQUID_SNAPSHOT_TYPES:
            key = r["account_id"], r["kind"], r["currency"]
            liquid_rows[key] = r | {"amount": r["opening_value"], "type": r["kind"]}
            if r["kind"] == "mmf":
                mmf_rows.setdefault((r["account_id"], r["currency"]), liquid_rows[key])
    for row in sorted(snapshots, key=lambda r: (r["date"], r["id"])):
        if row["date"] > through:
            continue
        if row["type"] in LIQUID_SNAPSHOT_TYPES:
            liquid_rows[(row["account_id"], row["type"], row["currency"])] = row

    members = [m["id"] for m in store.settings["members"]]
    buckets = {key: defaultdict(Decimal) for key in members}
    cash_by_owner = defaultdict(Decimal)
    stock = defaultdict(Decimal)
    pnl = defaultdict(Decimal)
    stock_realized = defaultdict(Decimal)
    stock_unrealized = defaultdict(Decimal)
    stock_div = defaultdict(Decimal)
    missing_fx = set()
    accounts = [r | {"amount_cny": _q(r["amount_cny"]), "owner": r.get("owner") or account_owner(store, r["account_id"])}
                for r in household["accounts"]]
    funds = fund_accounts(store)
    items = []
    for r in liquid_rows.values():
        acct = r["account_id"]
        if not included(store, acct):
            continue
        owner = r.get("owner") or account_owner(store, acct)
        fx = market.fx(r["currency"], through)
        if fx is None:
            missing_fx.add(r["currency"])
        else:
            val_cny = decimal(r["amount"]) * fx
            buckets[owner]["现金货币"] += val_cny
            if r["type"] == "cash":
                cash_by_owner[owner] += val_cny
    all_holdings = active_holdings + household.get("observed_holdings", [])
    for r in all_holdings:
        acct = r.get("accountId", "")
        if not included(store, acct):
            continue
        owner = r.get("owner") or account_owner(store, acct)
        if r.get("cumCny") is not None:
            pnl[owner] += decimal(r["cumCny"])
        if r.get("realizedCnyRaw") is not None:
            stock_realized[owner] += decimal(r["realizedCnyRaw"])
        if r.get("unrealCnyRaw") is not None and r.get("sharesNum", 0):
            stock_unrealized[owner] += decimal(r["unrealCnyRaw"])
        if r.get("divCnyRaw") is not None:
            stock_div[owner] += decimal(r["divCnyRaw"])
        if r["valueCny"] is None or not r.get("sharesNum", 1):
            continue
        amount = decimal(r["valueCny"])
        stock[owner] += amount
        buckets[owner]["宽基指数" if r["code"] in broad_codes else "个股权益"] += amount
    resolved = list(products(store, market, through))
    fund_lookthrough_as_of = ""
    for r in accounts:
        acct = r["account_id"]
        if acct in funds and r["amount_cny"] is not None:
            weights = policy.get("fund_lookthrough", {}).get(acct)
            if weights is None:
                continue
            if weights.get("as_of") and not fund_lookthrough_as_of:
                fund_lookthrough_as_of = str(weights["as_of"])
            for label, amount in split_value(decimal(r["amount_cny"]), weights, "未穿透基金").items():
                buckets[r["owner"]][label] += amount
    for pf, rv in resolved:
        acct = pf["account_id"]
        if not included(store, acct):
            continue
        owner = account_owner(store, acct)
        amount = rv["value_cny"]
        if rv.get("reason") == "缺汇率":
            missing_fx.add(pf["currency"])
        if amount and not (acct in funds and acct in policy.get("fund_lookthrough", {})):
            weights = json.loads(pf["lookthrough_json"] or "{}")
            for label, part in split_value(amount, weights, pf["asset_class"]).items():
                buckets[owner][label] += part
        group = "fund" if acct in funds else {"债券固收": "wmp", "黄金商品": "gold"}.get(pf["asset_class"], "otherFund")
        is_active = bool(amount and amount > ZERO)
        cost_cny = rv.get("cost_cny")
        orig_disp = f'¥{_fmt(cost_cny, 2)}' if cost_cny is not None else "—"
        items.append(dict(
            accountId=acct, owner=owner, account=account_label(acct, store),
            name=pf["name"], assetClass=pf["asset_class"], category=pf["category"] or "场外基金",
            subAccount=pf["sub_account"], group=group, active=is_active,
            status=pf.get("status") or ("在持" if is_active else "已清仓"),
            origDisplay=orig_disp, returnPct=rv.get("return_pct"),
            valueCny=_q(amount), pnlCny=_q(rv["cum_pnl_cny"]), asOf=rv["as_of"], note=rv["note"],
        ))
    detailed = {key[0] for key in liquid_rows} | {r.get("accountId") for r in all_holdings}
    detailed.update(i["accountId"] for i in items)
    for r in accounts:
        if (r["account_id"] not in detailed | funds and r["basis"] not in {"房产", "负债"}
                and r["amount_cny"] is not None):
            buckets[r["owner"]]["未分类金融资产"] += decimal(r["amount_cny"])
    for acct in sorted(funds):
        if acct in policy.get("fund_lookthrough", {}) or any(r["accountId"] == acct for r in items):
            continue
        for r in accounts:
            if r["account_id"] == acct and r["amount_cny"]:
                buckets[r["owner"]]["未穿透基金"] += decimal(r["amount_cny"])
    for (acct, ccy), r in sorted(mmf_rows.items()):
        if not included(store, acct) or decimal(r["amount"]) <= 0:
            continue
        amt = decimal(r["amount"])
        fx = market.fx(ccy, through)
        sym = CURRENCY_SYMBOLS.get(ccy, ccy + " ")
        acct_cfg = store.accounts.get(acct, {})
        mmf_label = acct_cfg.get("mmf_labels", {}).get(ccy, f"{account_label(acct, store)} {ccy} 货币基金")
        sub_label = "活钱货基" if acct_cfg.get("kind") == "bank" else "券商货基"
        gain = mmf_yield(r, flows)
        mmf_pnl = "随每日结息滚动" if ccy == "CNY" else "—"
        mmf_pnl_cny = None
        if gain is not None:
            mmf_pnl = f"{'+' if gain >= ZERO else '-'}{sym}{_fmt(abs(gain))}"
            if fx is not None:
                gain_cny = gain * fx
                mmf_pnl_cny = f"{'+' if gain_cny >= ZERO else '-'}¥{_fmt(abs(gain_cny))}"
        items.append(dict(
            accountId=acct, owner=r.get("owner") or account_owner(store, acct), name=mmf_label,
            account=account_label(acct, store), group="mmf", active=True, assetClass="现金货币",
            category="货币基金 (T+0)", subAccount=sub_label, status="在持", currency=ccy,
            origDisplay=f"{sym}{_fmt(amt, 2)} ({ccy})", valueOrigDisplay=f"{sym}{_fmt(amt, 2)}",
            valueCny=_q(amt * fx) if fx else None, pnlCny=None,
            pnlText=mmf_pnl, pnlTextCny=mmf_pnl_cny, returnPct=None,
            note=r.get("note", ""), asOf=r["date"],
        ))

    colors = {"现金货币": "#0e9f6e", "债券固收": "#6366f1", "宽基指数": "#1d5cff",
              "个股权益": "#d97706", "行业主题权益": "#e11d48", "黄金商品": "#ca8a04"}
    for parts in buckets.values():
        for label in parts:
            colors.setdefault(label, "#64748b")
    remaining = decimal(_q(sum((sum(p.values(), ZERO) for p in buckets.values()), ZERO)))
    for owner in members:
        parts = buckets[owner]
        target = remaining if owner == members[-1] else decimal(_q(sum(parts.values(), ZERO)))
        remaining -= target
        rounded = {label: decimal(_q(parts[label])) for label in colors}
        cents = int((target - sum(rounded.values(), ZERO)) * 100)
        order = sorted(colors, key=lambda k: parts[k] - rounded[k], reverse=cents > 0)
        for i in range(abs(cents)):
            rounded[order[i % len(order)]] += Decimal("0.01") if cents > 0 else Decimal("-0.01")
        buckets[owner] = rounded
    for values in (stock, pnl):
        rest = decimal(_q(sum(values.values(), ZERO)))
        participating = [m for m in members if values[m]]
        for m in participating:
            values[m] = rest if m == participating[-1] else decimal(_q(values[m]))
            rest -= values[m]
    buckets["all"] = {label: sum(buckets[m][label] for m in members) for label in colors}
    alloc, views = {}, {}
    for scope, parts in buckets.items():
        total = sum(parts.values(), ZERO)
        alloc[scope] = dict(totalCny=_q(total), items=[
            dict(label=k, valueCny=_q(v), color=colors[k], pct=round(float(v / total * 100), 1) if total else 0)
            for k, v in parts.items() if v])
        owners = members if scope == "all" else [scope]
        rows = [r for r in accounts if r["owner"] in owners]
        prop = [r for r in rows if r["basis"] == "房产"]
        debts = [r for r in rows if r["basis"] == "负债"]

        def subtotal(group):
            return sum((decimal(r["amount_cny"] or 0) for r in group), ZERO)

        net, homes, debt = subtotal(rows), subtotal(prop), -subtotal(debts)
        mortgage = -subtotal(r for r in debts if any(k in r["note"] for k in ("房贷", "住房贷款", "一手房贷款")))
        fin = net + debt - homes
        stocks = sum((stock[o] for o in owners), ZERO)
        stock_pnl = sum((pnl[o] for o in owners), ZERO)
        groups = defaultdict(Decimal)
        pnl_groups = defaultdict(Decimal)
        product_pnl = ZERO
        for item in items:
            if item["owner"] in owners:
                item_pnl = decimal(item["pnlCny"] or 0)
                product_pnl += item_pnl
                if item["pnlCny"] is not None:
                    pnl_groups[item["group"]] += item_pnl
                if item["active"]:
                    groups[item["group"]] += decimal(item["valueCny"] or 0)
        active = sum(groups.values(), ZERO)
        invest = stocks + active
        cash_real = sum((cash_by_owner[o] for o in owners), ZERO)
        residual = fin - invest - cash_real
        views[scope] = dict(
            debtRatioPct=round(float(debt / (net + debt) * 100), 1) if net + debt > ZERO else 0.0,
            financialCny=_q(fin), propertyCny=_q(homes), debtCny=_q(debt),
            mortgageCny=_q(mortgage), otherDebtCny=_q(debt - mortgage), homeEquityCny=_q(homes - mortgage),
            grossCny=_q(net + debt), netWorthCny=_q(net), stocksCny=_q(stocks),
            investTotalCny=_q(invest), fundBondActiveCny=_q(active),
            cashCny=_q(cash_real), valuationResidualCny=_q(residual), otherCashCny=_q(fin - invest),
            stocksPnlCny=_q(stock_pnl), investPnlCny=_q(stock_pnl + product_pnl),
            stocksRealizedCny=_q(sum((stock_realized[o] for o in owners), ZERO)),
            stocksUnrealizedCny=_q(sum((stock_unrealized[o] for o in owners), ZERO)),
            stocksDividendsCny=_q(sum((stock_div[o] for o in owners), ZERO)),
            fundPnlCny=_q(pnl_groups["fund"]),
            goldPnlCny=_q(pnl_groups["gold"]),
            wmpPnlCny=_q(pnl_groups["wmp"]),
            otherFundPnlCny=_q(pnl_groups["otherFund"]),
            props=prop, debts=debts, debtCount=len(debts), assetCount=len(rows) - len(debts),
            **{k + "Cny": _q(groups[k]) for k in ("fund", "gold", "mmf", "wmp", "otherFund")},
        )
    return dict(
        householdAccounts=accounts, householdAllocation=alloc["all"]["items"],
        householdAllocTotalCny=alloc["all"]["totalCny"],
        householdAllocAsOf=fund_lookthrough_as_of or through,
        allocByOwner=alloc, ownerViews=views,
        itemLabels=store.settings.get("item_labels") or {},
        fundAndBondItems=items, fundAndBondActiveCny=views["all"]["fundBondActiveCny"],
        bondLookthroughCny=alloc["all"]["items"] and _q(buckets["all"]["债券固收"]) or 0,
        missingFx=sorted(missing_fx),
    )


DASHBOARD_CSS = """
:root {
  --bg: var(--background, #f6f7f9);
  --surface: var(--card, #ffffff);
  --surface-muted: var(--secondary, #eff2f6);
  --text: var(--foreground, #111827);
  --muted-text: var(--muted-foreground, #64748b);
  --line: var(--border, rgba(15, 23, 42, 0.08));
  --accent-color: var(--primary, #1d5cff);
  --accent-soft: rgba(29, 92, 255, 0.09);
  --pos: #d9383a;
  --pos-soft: rgba(217, 56, 58, 0.10);
  --neg: #158458;
  --neg-soft: rgba(21, 132, 88, 0.10);
  --warn: #b86b11;
  --warn-soft: rgba(184, 107, 17, 0.12);
  --chart-a: #1d5cff;
  --chart-b: #0e9f6e;
  --chart-c: #d97706;
  --radius-box: var(--radius, 14px);
  --font-ui: var(--font-sans, -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, sans-serif);
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: var(--background, #0b0f17);
    --surface: var(--card, #131924);
    --surface-muted: var(--secondary, #1b2332);
    --text: var(--foreground, #f1f5f9);
    --muted-text: var(--muted-foreground, #94a3b8);
    --line: var(--border, rgba(148, 163, 184, 0.14));
    --accent-color: var(--primary, #6094ff);
    --accent-soft: rgba(96, 148, 255, 0.14);
    --pos: #f26461;
    --pos-soft: rgba(242, 100, 97, 0.15);
    --neg: #34d399;
    --neg-soft: rgba(52, 211, 153, 0.14);
    --warn: #f5b041;
    --warn-soft: rgba(245, 176, 65, 0.15);
  }
}
html[data-theme="dark"] {
  --bg: #0b0f17;
  --surface: #131924;
  --surface-muted: #1b2332;
  --text: #f1f5f9;
  --muted-text: #94a3b8;
  --line: rgba(148, 163, 184, 0.14);
  --accent-color: #6094ff;
  --accent-soft: rgba(96, 148, 255, 0.14);
  --pos: #f26461;
  --pos-soft: rgba(242, 100, 97, 0.15);
  --neg: #34d399;
  --neg-soft: rgba(52, 211, 153, 0.14);
  --warn: #f5b041;
  --warn-soft: rgba(245, 176, 65, 0.15);
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  font-family: var(--font-ui);
  font-size: 14px;
  line-height: 1.5;
  color: var(--text);
  font-variant-numeric: tabular-nums;
  -webkit-text-size-adjust: 100%;
}
body.standalone {
  background: var(--bg);
}
body.inline-thread {
  background: transparent;
}
body.inline-thread .shell {
  max-width: 100%;
  padding: 4px 0 12px;
}
.shell {
  max-width: 1120px;
  margin: 0 auto;
  padding: clamp(14px, 3vw, 32px);
}
.masthead {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}
body.inline-thread .masthead-title {
  display: none;
}
.masthead h1 {
  margin: 0;
  font-size: clamp(22px, 3vw, 28px);
  font-weight: 650;
  letter-spacing: -0.02em;
  line-height: 1.25;
}
.masthead-sub {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--muted-text);
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.seg {
  display: inline-flex;
  background: var(--surface-muted);
  padding: 3px;
  border-radius: 10px;
}
.seg label {
  padding: 6px 11px;
  font-size: 13px;
  font-weight: 500;
  color: var(--muted-text);
  border-radius: 7px;
  cursor: pointer;
  user-select: none;
  transition: background-color 160ms cubic-bezier(0.22, 1, 0.36, 1), color 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 18px;
}
@media (max-width: 820px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
}
.kpi-box {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius-box);
  padding: 16px;
}
.kpi-label {
  font-size: 13px;
  color: var(--muted-text);
  margin: 0 0 6px;
}
.kpi-val {
  font-size: clamp(19px, 2.4vw, 24px);
  font-weight: 650;
  letter-spacing: -0.02em;
  line-height: 1.2;
  margin: 0 0 6px;
}
.kpi-foot {
  font-size: 13px;
  color: var(--muted-text);
  margin: 0;
}
.pos { color: var(--pos); }
.neg { color: var(--neg); }
.warn-text { color: var(--warn); }
.nav-tabs {
  display: flex;
  gap: 4px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 18px;
  overflow-x: auto;
  scrollbar-width: none;
}
.nav-tabs::-webkit-scrollbar { display: none; }
.tab-item {
  appearance: none;
  background: none;
  border: 0;
  border-bottom: 2px solid transparent;
  padding: 10px 14px;
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  color: var(--muted-text);
  cursor: pointer;
  white-space: nowrap;
  transition: color 160ms cubic-bezier(0.22, 1, 0.36, 1), border-color 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
.panel { display: none; }
.dashboard-footer { padding:6px 0; font-size:12px; color:var(--muted-text); text-align:center }
.home-note { padding:12px 0; border-top:1px solid var(--line); overflow-wrap:anywhere }
.home-note:last-child { padding-bottom:0 }
.home-note summary { font-weight:550; cursor:pointer }
.home-note small { display:block; margin-top:4px; color:var(--muted-text); font-weight:400; font-size:12px }
.home-note article { margin-top:10px; line-height:1.75; white-space:pre-wrap }

.panel-block {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius-box);
  padding: 20px;
  margin-bottom: 16px;
}
.block-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 14px;
}
.block-title-wrap {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.block-head h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.015em;
}
.block-meta {
  font-size: 14px;
  font-weight: 600;
  color: var(--muted-text);
  font-variant-numeric: tabular-nums;
}
.info-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 12px;
  font-weight: 400;
  color: var(--muted-text);
  cursor: pointer;
  user-select: none;
}
.info-btn::before { content: "ⓘ"; font-size: 11px; opacity: .75; }
.info-tip-body {
  display: none;
  margin: -4px 0 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-muted);
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--muted-text);
  max-width: 68ch;
}
.tip-toggle:checked ~ .info-tip-body { display: block; }
.tip-toggle:checked ~ .block-head .info-btn { color: var(--accent-color); }
.acct-group { margin-bottom: 14px; }
.acct-group:last-child { margin-bottom: 0; }
.acct-group-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 0 6px;
  border-bottom: 1px solid var(--line);
  font-size: 13.5px;
  font-weight: 650;
}
.acct-group-val { font-variant-numeric: tabular-nums; color: var(--muted-text); }
.alloc-grid {
  display: grid;
  grid-template-columns: 1fr 1.5fr;
  gap: 20px;
}
@media (max-width: 760px) {
  .alloc-grid { grid-template-columns: 1fr; gap: 16px; }
}
.stack-bar {
  display: flex;
  height: 12px;
  border-radius: 6px;
  overflow: hidden;
  background: var(--surface-muted);
  margin: 10px 0 12px;
}
.stack-seg { height: 100%; }
.legend-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.legend-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 14px;
}
.dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
  margin-right: 8px;
  vertical-align: middle;
}
.conc-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.conc-row {
  display: grid;
  grid-template-columns: 96px 1fr 122px;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}
@media (max-width: 480px) {
  .conc-row { grid-template-columns: 74px 1fr 118px; gap: 8px; }
}
.conc-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 500;
  color: var(--text);
}
.conc-track {
  height: 8px;
  background: var(--surface-muted);
  border-radius: 4px;
  overflow: hidden;
}
.conc-fill {
  height: 100%;
  background: var(--accent-color);
  border-radius: 4px;
}
.conc-val {
  text-align: right;
  white-space: nowrap;
  color: var(--muted-text);
}
.table-wrap {
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
table.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
}
table.data-table th,
table.data-table td {
  padding: 10px 8px;
  border-bottom: 1px solid var(--line);
  text-align: right;
  white-space: nowrap;
}
@media (max-width: 900px) {
  table.data-table { font-size: 13px; }
  table.data-table th,
  table.data-table td { padding: 9px 5px; }
}
table.data-table th:first-child,
table.data-table td:first-child,
table.data-table th.left,
table.data-table td.left {
  text-align: left;
}
table.data-table th {
  font-size: 13px;
  font-weight: 600;
  color: var(--muted-text);
}
table.data-table tbody tr:last-child td {
  border-bottom: 0;
}
table.data-table tbody tr:hover {
  background: var(--surface-muted);
}
.asset-primary {
  font-weight: 600;
  color: var(--text);
}
.asset-sub {
  font-size: 13px;
  color: var(--muted-text);
  margin-left: 4px;
}
.mobile-cards {
  display: none;
}
@media (max-width: 640px) {
  .desktop-only-table { display: none; }
  .mobile-cards { display: block; }
}
.m-row {
  padding: 13px 2px;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
}
.m-row:last-child { border-bottom: 0; }
.m-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 8px;
}
.m-top > :first-child {
  min-width: 0;
  flex: 1;
}
.m-value-group {
  flex-shrink: 0;
  white-space: nowrap;
  text-align: right;
}
.m-title {
  font-size: 14px;
  font-weight: 600;
}
.m-meta {
  font-size: 13px;
  color: var(--muted-text);
  margin-left: 6px;
  font-weight: 400;
}
.m-val {
  font-size: 14px;
  font-weight: 600;
}
.m-grid {
  display: grid;
  grid-template-columns: 1.05fr 0.85fr 1.1fr;
  gap: 8px;
  font-size: 13px;
}
.m-grid > :last-child {
  text-align: right;
  white-space: nowrap;
}
.m-cell-label {
  color: var(--muted-text);
  display: block;
}
.m-detail {
  display: none;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
  font-size: 13px;
  color: var(--muted-text);
}
.m-row[open] .m-detail {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 12px;
}
.split-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
@media (max-width: 780px) {
  .split-two { grid-template-columns: 1fr; }
}
.list-clean {
  display: flex;
  flex-direction: column;
}
.list-item {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  font-size: 14px;
}
.list-item > :first-child {
  min-width: 0;
  flex: 1;
}
.list-item:last-child { border-bottom: 0; }
.list-item-sub {
  font-size: 13px;
  color: var(--muted-text);
  margin-top: 2px;
}
.status-text {
  font-size: 13px;
  font-weight: 500;
}
.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
}
.badge-ok {
  color: var(--neg);
  background: var(--neg-soft);
}
.badge-warn {
  color: var(--warn);
  background: var(--warn-soft);
}
.badge-danger {
  color: var(--pos);
  background: var(--pos-soft);
}
.badge-info {
  color: var(--accent-color);
  background: var(--accent-soft);
}
.sub-head {
  margin: 16px 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
}
.cell-note {
  font-size: 12px;
  color: var(--muted-text);
  white-space: normal;
  margin-top: 2px;
  max-width: 340px;
}
.perf-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
@media (max-width: 720px) {
  .perf-kpis { grid-template-columns: 1fr; }
}
.perf-kpi {
  background: var(--surface-muted);
  border: 0;
  border-radius: 10px;
  padding: 12px 14px;
}
.perf-kpi-label { font-size: 12px; color: var(--muted-text); margin: 0 0 4px; }
.perf-kpi-val { font-size: 19px; font-weight: 700; margin: 0 0 3px; letter-spacing: -0.02em; }
.perf-kpi-sub { font-size: 12px; color: var(--muted-text); margin: 0; }
.perf-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 24px;
  margin-bottom: 16px;
}
@media (max-width: 860px) {
  .perf-charts { grid-template-columns: 1fr; gap: 20px; }
}
.chart-card {
  border: 0;
  padding: 0;
  background: transparent;
}
.chart-card + .chart-card {
  border-top: 1px solid var(--line);
  padding-top: 18px;
}
@media (min-width: 861px) {
  .chart-card + .chart-card { border-top: 0; padding-top: 0; }
}
.chart-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 6px;
  margin-bottom: 8px;
}
.chart-title { font-size: 13px; font-weight: 600; margin: 0; }
.chart-legend { display: flex; flex-wrap: wrap; gap: 10px; font-size: 11.5px; color: var(--muted-text); }
.perf-svg { display: block; width: 100%; height: auto; }
.svg-grid { stroke: var(--line); stroke-dasharray: 3 3; stroke-width: 1; }
.svg-axis { stroke: var(--line); stroke-width: 1.3; }
.svg-txt { fill: var(--muted-text); font-size: 11px; }
.svg-val { fill: var(--text); font-size: 11px; font-weight: 600; }
.timing-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}
.timing-cell {
  background: var(--surface-muted);
  border-radius: 8px;
  padding: 8px 10px;
}
.timing-lbl { font-size: 11.5px; color: var(--muted-text); margin: 0 0 2px; }
.timing-val { font-size: 15px; font-weight: 700; margin: 0; }
.attr-list { display: flex; flex-direction: column; gap: 9px; }
.attr-row {
  display: grid;
  grid-template-columns: 112px 1fr 78px;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}
@media (max-width: 480px) {
  .attr-row { grid-template-columns: 106px 1fr 68px; gap: 8px; font-size: 13px; }
}
.attr-track {
  position: relative;
  height: 10px;
  background: var(--surface-muted);
  border-radius: 5px;
  overflow: hidden;
}
.attr-mid {
  position: absolute;
  left: 50%;
  top: 0;
  bottom: 0;
  width: 1px;
  background: var(--line);
}
.attr-bar {
  position: absolute;
  top: 1px;
  bottom: 1px;
  border-radius: 4px;
}
.attr-amt { text-align: right; font-weight: 600; white-space: nowrap; }
.chart-card table.data-table { font-size: 12.5px; }
.chart-card table.data-table th,
.chart-card table.data-table td { padding: 7px 4px; }
.notice-line {
  font-size: 13px;
  color: var(--muted-text);
  margin: 0 0 12px;
}
@media (prefers-reduced-motion: reduce) {
  .seg label, .tab-item, .kpi-clickable { transition: none; }
}
.state-radio { position: fixed; top: 0; left: 0; opacity: 0; width: 1px; height: 1px; margin: 0; pointer-events: none; }
.v-orig, .scope, .fbscope { display: none; }
#ccy-orig:checked ~ .shell .v-orig { display: inline; }
#ccy-orig:checked ~ .shell .v-cny { display: none; }
.m-summary { list-style: none; }
.m-summary::-webkit-details-marker { display: none; }
.m-summary::marker { content: ""; }
.m-value-group { text-align: right; }
.m-detail-icon { display: inline-block; color: var(--muted-text); margin-left: 6px; }
.m-row[open] .m-detail-icon { transform: rotate(180deg); }
.list-value { text-align: right; flex-shrink: 0; white-space: nowrap; }
.attention-banner {
  margin: 0 0 14px;
  background: var(--surface);
  border: 1px solid rgba(184, 107, 17, 0.28);
  border-radius: 12px;
  padding: 0 14px;
}
.attention-banner.is-danger {
  border-color: rgba(217, 56, 58, 0.30);
}
.attention-banner summary {
  padding: 10px 0;
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.attention-banner summary::-webkit-details-marker { display: none; }
.attention-banner summary::marker { content: ""; }
.attn-sum-text { display: flex; align-items: center; gap: 7px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.attn-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--warn); flex-shrink: 0; }
.attention-banner.is-danger .attn-dot { background: var(--pos); }
.attn-chev { font-size: 11px; color: var(--muted-text); flex-shrink: 0; transition: transform .15s; }
.attention-banner[open] .attn-chev { transform: rotate(90deg); }
.attn-list {
  border-top: 1px solid var(--line);
  padding: 2px 0 6px;
}
.attn-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 0;
  border-bottom: 1px solid var(--line);
}
.attn-item:last-child { border-bottom: 0; }
.attn-main { min-width: 0; }
.attn-act { font-size: 13px; font-weight: 600; color: var(--text); line-height: 1.4; }
.attn-why { font-size: 12px; color: var(--muted-text); margin-top: 2px; line-height: 1.45; }
.attn-pill {
  flex-shrink: 0;
  white-space: nowrap;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  margin-top: 1px;
}
.pill-hi { background: var(--pos-soft); color: var(--pos); }
.pill-md { background: var(--warn-soft); color: var(--warn); }
.pill-lo { background: var(--surface-muted); color: var(--muted-text); }
.market-check { margin: 0 0 12px; font-size: 13px; border: 1px solid var(--line); border-radius: 12px; padding: 0 12px; }
.market-check summary { padding: 10px 0; cursor: pointer; font-weight: 600; }
.market-check .badge { margin-left: 5px; }
.quote-check { border-top: 1px solid var(--line); padding: 10px 0; }
.quote-check div { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }
.quote-check time { font-variant-numeric: tabular-nums; color: var(--muted-text); }
.quote-check p { margin: 4px 0 0; font-size: 12px; color: var(--muted-text); overflow-wrap: anywhere; }
.policy-alert-box {
  margin: 0 0 14px;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--warn-soft);
  border: 1px solid rgba(184, 107, 17, 0.25);
  font-size: 13px;
}
.policy-alert-box ul { margin: 6px 0 0; padding-left: 18px; }
.policy-alert-box li { margin: 3px 0; }
.data-table button[data-sort] {
  display: none;
  border: 0;
  padding: 0;
  background: none;
  color: inherit;
  font: inherit;
  cursor: pointer;
}
.has-js .data-table button[data-sort] { display: inline; }
.has-js .data-table .sort-label { display: none; }
.data-table [aria-sort="ascending"] button::after { content: " ↑"; }
.data-table [aria-sort="descending"] button::after { content: " ↓"; }
.record-table .data-table td, .record-table .data-table th { white-space: normal; }
.record-table td { overflow-wrap: anywhere; }
.record-view [hidden] { display: none !important; }
.ledger-expand {
  margin-top: 12px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius-box);
  padding: 0 16px;
}
.panel-block .ledger-expand {
  background: transparent;
  border: 0;
  border-top: 1px solid var(--line);
  border-radius: 0;
  padding: 0;
}
.ledger-expand summary {
  padding: 14px 0;
  cursor: pointer;
  font-weight: 600;
  color: var(--text);
  font-size: 14px;
}
.ledger-expand .panel-block {
  background: transparent;
  border: 0;
  border-radius: 0;
  padding: 14px 0 6px;
  margin-bottom: 10px;
  border-top: 1px solid var(--line);
}
.ledger-expand .panel-block:first-of-type {
  border-top: 0;
  padding-top: 6px;
}
.coverage-strip, .archive-links {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  list-style: none;
  padding: 0;
  margin: 0 0 12px;
}
.coverage-strip li, .archive-links a {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 0;
  background: var(--surface-muted);
  border-radius: 8px;
  padding: 7px 10px;
}
.archive-links a, .record-link { color: var(--accent-color); }
.filter-bar { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; margin: 8px 0; }
.filter-bar label { display: grid; gap: 4px; flex: 1 1 135px; min-width: 0; color: var(--muted-text); font-size: 13px; }
.filter-bar input, .filter-bar select {
  box-sizing: border-box;
  min-width: 0;
  width: 100%;
  min-height: 40px;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 6px 8px;
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: 16px;
}
.filter-bar output { color: var(--muted-text); font-size: 13px; }
@media (max-width: 640px) {
  .shell { padding: 14px 12px 28px; }
  .kpi-strip { gap: 8px; margin-bottom: 14px; }
  .kpi-box { padding: 12px 12px; }
  .kpi-label { font-size: 12px; margin-bottom: 4px; }
  .kpi-val { font-size: 18px; margin-bottom: 4px; }
  .kpi-foot { font-size: 11.5px; line-height: 1.35; }
  .panel-block {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: 14px;
    padding: 14px;
    margin-bottom: 12px;
  }
  .ledger-expand { padding: 0 14px; }
  .panel-block .ledger-expand { padding: 0; }
  .nav-tabs { display: grid; grid-auto-columns: minmax(0, 1fr); grid-auto-flow: column; gap: 0; margin-bottom: 12px; }
  .tab-item { padding: 10px 2px; text-align: center; white-space: nowrap; font-size: 13px; }
  .record-table { overflow: visible; }
  .record-table .data-table, .record-table tbody { display: block; }
  .record-table thead { display: none; }
  .record-table tbody tr {
    display: grid;
    gap: 6px;
    border: 0;
    border-bottom: 1px solid var(--line);
    border-radius: 0;
    margin-top: 0;
    padding: 12px 0;
  }
  .record-table tbody tr:last-child { border-bottom: 0; }
  .record-table .data-table tbody td {
    display: grid;
    grid-template-columns: minmax(4.5em, 32%) minmax(0, 1fr);
    gap: 8px;
    padding: 0;
    text-align: left;
    border: 0;
  }
  .record-table td::before { content: attr(data-label); color: var(--muted-text); }
  .record-table td:not([data-label]) { display: block; }
}
.kpi-clickable {
  display: block;
  cursor: pointer;
  transition: border-color .15s ease, box-shadow .15s ease, transform .1s ease;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}
.kpi-clickable:hover { border-color: var(--accent-color); }
.kpi-clickable:active { transform: scale(0.99); }
.kpi-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.kpi-hint {
  font-size: 11px;
  color: var(--accent-color);
  opacity: .85;
  white-space: nowrap;
}
.kpi-drawer {
  display: none;
  margin: -4px 0 14px;
  padding: 14px 16px;
  background: var(--surface);
  border: 1px solid var(--accent-color);
  border-radius: 12px;
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.08);
}
.kpi-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
}
.kpi-drawer-title { font-size: 14px; font-weight: 600; margin: 0; }
.kpi-close {
  font-size: 12px;
  color: var(--muted-text);
  background: var(--surface-muted);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 2px 10px;
  cursor: pointer;
}
.kpi-rows { display: grid; gap: 7px; font-size: 13px; }
.kpi-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.kpi-row-sub {
  font-size: 12px;
  color: var(--muted-text);
  padding-left: 10px;
}
.kpi-row-total {
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  font-weight: 700;
  font-size: 14px;
}
.kpi-row-val { font-variant-numeric: tabular-nums; white-space: nowrap; font-weight: 600; }
.kpi-drawer-note { margin: 10px 0 0; font-size: 12px; color: var(--muted-text); }
"""

EMPTY_CSS = """
.kpi-val.pending { color:var(--muted-text); font-weight:500; font-size:clamp(16px,2vw,20px); line-height:1.42 }
.module-empty, .asset-gap { display:flex; align-items:center; justify-content:space-between; gap:16px }
.module-empty h2 { margin:0; font-size:16px; font-weight:600 }
.module-empty small { margin-left:10px; font-weight:400; font-size:12px; color:var(--muted-text) }
.module-empty p { margin:6px 0 0; font-size:13px; color:var(--muted-text); line-height:1.65; text-wrap:pretty }
.copy-prompt {
  flex:none; border:1px solid var(--line); background:transparent; color:var(--muted-text);
  font:500 12px/1.5 var(--font-ui); border-radius:999px; min-height:32px; padding:6px 12px;
  min-width:7.2em; white-space:nowrap; cursor:pointer; touch-action:manipulation
}
.module-empty .copy-prompt { min-width:8.6em }
.copy-prompt:hover, .copy-prompt:focus-visible { color:var(--text); background:var(--surface-muted) }
.copy-prompt.copied { color:var(--neg) }
.asset-gaps { margin:0; padding:0; list-style:none }
.asset-gap { padding:11px 0; border-top:1px solid var(--line); font-weight:500 }
.asset-gap:last-child { padding-bottom:0 }
.asset-gap span { display:flex; align-items:center; gap:10px }
.asset-gap span::before { content:""; width:6px; height:6px; border-radius:50%; border:1px solid var(--muted-text) }
.asset-gap small, .manual-prompt { font-size:12px; font-weight:400; color:var(--muted-text) }
.manual-prompt { overflow-wrap:anywhere; cursor:pointer }
@media (max-width:640px) {
  .module-empty { gap:10px }
  .module-empty h2 { font-size:15px }
  .module-empty small { margin-left:7px; font-size:11px }
  .module-empty p { font-size:12px }
  .asset-gap, .asset-gap span { gap:7px; font-size:13px }
  .asset-gap small { font-size:11.5px }
  .copy-prompt { padding:6px 9px; min-height:34px; min-width:6em }
  .module-empty .copy-prompt { min-width:7.8em }
}
@media (max-width:350px) { .asset-gap small { display:none } }
"""

COPY_SCRIPT = r"""
<script>
for (const button of document.querySelectorAll('[data-copy]')) {
  button.hidden = false;
  const label = button.textContent;
  let reset;
  button.addEventListener('click', async () => {
    const text = button.dataset.copy;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.cssText = 'position:fixed;top:0;opacity:0;font-size:16px';
      document.body.append(area);
      area.select();
      try {
        if (!document.execCommand('copy')) throw Error();
      } catch {
        window.prompt('请复制指令发给 Agent', text);
        return;
      } finally {
        area.remove();
        button.focus({preventScroll:true});
      }
    }
    clearTimeout(reset);
    button.textContent = '已复制';
    button.classList.add('copied');
    reset = setTimeout(() => {
      button.textContent = label;
      button.classList.remove('copied');
    }, 1600);
  });
}
</script>
"""

STATIC_GROUPS = (
    ("ccy", "计价币种", (("ccy-cny", "人民币 CNY"), ("ccy-orig", "原币种"))),
    ("view", "看板视图", (("tab-1", "持仓"), ("tab-2", "收支"), ("tab-3", "保险"), ("tab-4", "流水"), ("tab-5", "资产负债"))),
    ("scope", "持仓范围", (("sc-active", "在持"), ("sc-account", "分账户"), ("sc-closed", "已清仓"))),
    ("fbscope", "基金范围", (("fb-active", "在持"), ("fb-account", "分账户"), ("fb-closed", "已清仓"))),
)
KPI_DRAWER_IDS = ("kpi-d0", "kpi-d1", "kpi-d2", "kpi-d3", "kpi-d4")

VIEW_SCRIPT = r"""
<script>
// The standalone reports alias shares the home page's bytes, one directory deeper.
if (location.pathname.endsWith('/reports/dashboard.html')) {
  for (const link of document.querySelectorAll('a[href]')) {
    const href = link.getAttribute('href');
    if (href.startsWith('vault/') || href.startsWith(encodeURIComponent('月度看板') + '/')) {
      link.setAttribute('href', '../' + href);
    }
  }
}
const views = new Map([
  ['持仓','tab-1'], ['holdings','tab-1'], ['总览','tab-1'], ['overview','tab-1'],
  ['收支','tab-2'], ['cashflow','tab-2'],
  ['保险','tab-3'], ['insurance','tab-3'], ['保障','tab-3'],
  ['流水','tab-4'], ['ledger','tab-4'],
  ['资产负债','tab-5'], ['balance','tab-5'], ['assets','tab-5']
]);
function selectView() {
  let key;
  try { key = decodeURIComponent(location.hash.slice(1)).toLowerCase(); } catch { return; }
  const radio = document.getElementById(views.get(key || '持仓'));
  if (radio) radio.checked = true;
}
document.addEventListener('DOMContentLoaded', selectView);
window.addEventListener('hashchange', selectView);
for (const radio of document.querySelectorAll('input[name="view"]')) {
  radio.addEventListener('change', () => {
    location.hash = document.getElementById('label-' + radio.id).textContent;
  });
}
</script>
"""

DASHBOARD_SCRIPT = r"""
<script>
for (const button of document.querySelectorAll('button[data-sort]')) {
  button.addEventListener('click', () => {
    const header = button.closest('th');
    const table = header.closest('table');
    const body = table.tBodies[0];
    const direction = header.getAttribute('aria-sort') === 'descending' ? 'ascending' : 'descending';
    const sign = direction === 'ascending' ? 1 : -1;
    const origEl = document.getElementById('ccy-orig');
    const key = (origEl && origEl.checked) ? 'sortOrig' : 'sortCny';
    const rows = Array.from(body.querySelectorAll('tr[data-holding], tr[data-ledger-row]'));
    rows.sort((a, b) => {
      const left = a.cells[header.cellIndex].dataset[key];
      const right = b.cells[header.cellIndex].dataset[key];
      if (left === '' || right === '') return (left === '') - (right === '');
      const order = button.dataset.sort === 'number'
        ? Number(left) - Number(right) : left.localeCompare(right, 'zh-CN');
      return sign * order;
    });
    for (const row of rows) body.append(row);
    table.querySelector('[aria-sort]')?.removeAttribute('aria-sort');
    header.setAttribute('aria-sort', direction);
  });
}
document.documentElement.classList.add('has-js');
for (const lbl of document.querySelectorAll('label.kpi-clickable')) {
  lbl.addEventListener('click', event => {
    const target = document.getElementById(lbl.getAttribute('for'));
    if (target && target.checked) {
      event.preventDefault();
      const closeRadio = document.getElementById('kpi-d0');
      if (closeRadio) closeRadio.checked = true;
    }
  });
}
for (const filters of document.querySelectorAll('.filter-bar')) {
  const rows = Array.from(filters.parentElement.querySelectorAll('tr[data-ledger-row]'));
  const choices = Array.from(filters.querySelectorAll('select[data-filter]'));
  const search = filters.querySelector('input[type="search"]');
  const output = filters.querySelector('output');
  const text = value => value.normalize('NFKC').toLocaleLowerCase('zh-CN');
  const indexed = rows.map(row => [row, text(row.textContent)]);
  const apply = () => {
    const terms = text(search.value).trim().split(/\s+/).filter(Boolean);
    let visible = 0;
    for (const [row, content] of indexed) {
      const matches = choices.every(choice => !choice.value || row.dataset[choice.dataset.filter] === choice.value)
        && terms.every(term => content.includes(term));
      row.hidden = !matches;
      if (matches) visible++;
    }
    output.textContent = visible ? `${visible} / ${rows.length} 条` : '没有匹配记录';
  };
  filters.addEventListener('input', apply);
  filters.hidden = false;
  apply();
}
if (parent !== window) {
  const shell = document.querySelector('.shell');
  const notifyHeight = () => parent.postMessage({
    type: 'feishu-html-embed-resize', height: Math.ceil(shell.getBoundingClientRect().height)
  }, '*');
  new ResizeObserver(notifyHeight).observe(shell);
  window.addEventListener('load', notifyHeight);
  window.addEventListener('message', event => {
    if (event.source === parent && ['light', 'dark'].includes(event.data?.theme)) {
      document.documentElement.dataset.theme = event.data.theme;
    }
  });
}
</script>
"""


def _owner_context(payload):
    """Return (scopes, owner_slug_map) where scopes is [(scope_id, label, radio_id, css_slug), ...]."""
    members = payload.get("members") or []
    scopes = [("all", "全家庭", "own-all", "all")]
    slug_map = {"all": "all", "shared": "shared"}
    if len(members) > 1:
        for idx, member in enumerate(members, 1):
            slug = f"m{idx}"
            scopes.append((member["id"], member["name"], f"own-{slug}", slug))
            slug_map[member["id"]] = slug
    elif len(members) == 1:
        slug_map[members[0]["id"]] = "all"
    return scopes, slug_map


def _build_state_css(scopes):
    owner_choices = tuple((radio_id, label) for _, label, radio_id, _ in scopes)
    groups = (*STATIC_GROUPS, ("owner", "成员视角", owner_choices))
    state_ids = [key for _, _, choices in groups for key, _ in choices]
    owner_hide_rules = []
    if len(scopes) > 1:
        all_slugs = [slug for _, _, _, slug in scopes]
        member_slugs = [slug for sc, _, _, slug in scopes if sc != "all"]
        for sc, _, radio_id, slug in scopes:
            for other in all_slugs:
                if other != slug:
                    owner_hide_rules.append(f"#{radio_id}:checked ~ .shell .only-{other}")
            if sc != "all":
                for other_m in member_slugs:
                    if other_m != slug:
                        owner_hide_rules.append(f'#{radio_id}:checked ~ .shell [data-owner="{other_m}"]')
    owner_css = (",\n".join(owner_hide_rules) + " { display: none !important; }\n") if owner_hide_rules else ""
    return (
        ",\n".join(f'#{key}:checked ~ .shell label[for="{key}"]' for key in state_ids if not key.startswith("tab-"))
        + " { color: var(--accent-color); background: var(--surface); box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06); font-weight: 600; }\n"
        + ",\n".join(f'#{key}:checked ~ .shell label[for="{key}"]' for key in state_ids if key.startswith("tab-"))
        + " { color: var(--accent-color); border-bottom-color: var(--accent-color); font-weight: 600; }\n"
        + ",\n".join(f'#{key}:focus-visible ~ .shell label[for="{key}"]' for key in state_ids)
        + " { outline: 2px solid var(--accent-color); outline-offset: -2px; }\n"
        + ",\n".join(f"#{key}:checked ~ .shell .panel-{key[-1]}" for key in state_ids if key.startswith("tab-"))
        + ",\n"
        + ",\n".join(f"#{key}:checked ~ .shell .scope-{key[3:]}" for key in state_ids if key.startswith("sc-"))
        + ",\n"
        + ",\n".join(f"#{key}:checked ~ .shell .fbscope-{key[3:]}" for key in state_ids if key.startswith("fb-"))
        + " { display: block; }\n"
        + owner_css
        + ",\n".join(f"#kpi-d{i}:checked ~ .shell .kpi-drawer-{i}" for i in range(1, 5))
        + " { display: block; }\n"
        + ",\n".join(f'#kpi-d{i}:checked ~ .shell label[for="kpi-d{i}"]' for i in range(1, 5))
        + " { border-color: var(--accent-color); box-shadow: 0 0 0 1px var(--accent-color); }\n"
    )


def _escape(value):
    return html.escape(str(value if value is not None else ""))


def _money(value, places=0, symbol="¥", *, signed=False):
    if value is None:
        return "—"
    sign = "-" if value < 0 else "+" if value > 0 and signed else ""
    return f"{sign}{symbol}{_fmt(Decimal(str(abs(value))), places)}"


def _pnl(value):
    return "pos" if value and value > 0 else "neg" if value and value < 0 else ""


def _dual(row, key, places=0, *, signed=False):
    return "".join(
        f'<span class="v-{cls} {_pnl(value) if signed else ""}">'
        f'{_escape(_money(value, places, symbol, signed=signed))}</span>'
        for cls, value, symbol in (
            ("cny", row.get(key + "Cny"), "¥"), ("orig", row.get(key + "Orig"), row.get("symbol", "¥"))
        )
    )


def _seg_group(group, title, choices, *, labels=None, elem_id=""):
    is_tabs = group == "view"
    if is_tabs and labels is not None:
        choices = tuple(labels.items())
    style = "nav-tabs" if is_tabs else "seg"
    klass = ' class="tab-item"' if is_tabs else ""
    id_attr = f' id="{_escape(elem_id)}"' if elem_id else ""
    return f'<div class="{style}"{id_attr} role="group" aria-label="{_escape(title)}">' + "".join(
        f'<label id="label-{key}" for="{key}"{klass}>{_escape((labels or {}).get(key, label))}</label>'
        for key, label in choices
    ) + "</div>"


def _seg(index, labels=None):
    group, title, choices = STATIC_GROUPS[index]
    return _seg_group(group, title, choices, labels=labels)


def _table(headers, rows, *, row_attrs=None):
    head = "".join(f'<th scope="col" role="columnheader">{_escape(title)}</th>' for title in headers)
    body = "".join(
        f'<tr role="row"{(row_attrs[idx] if row_attrs and idx < len(row_attrs) else "")}>' + "".join(
            f'<td role="cell" data-label="{_escape(title)}"><span>{cell}</span></td>'
            for title, cell in zip(headers, row)
        ) + "</tr>"
        for idx, row in enumerate(rows)
    )
    return _table_markup(head, body, len(headers), cards=True)


def _table_markup(head, body, width, *, cards=False):
    body = body or f'<tr><td colspan="{width}">暂无记录</td></tr>'
    if cards:
        return (f'<div class="table-wrap record-table"><table class="data-table" role="table">'
                f'<thead role="rowgroup"><tr role="row">{head}</tr></thead>'
                f'<tbody role="rowgroup">{body}</tbody></table></div>')
    return f'<div class="table-wrap"><table class="data-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _sort_heading(label, kind):
    label = _escape(label)
    return f'<span class="sort-label">{label}</span><button type="button" data-sort="{kind}">{label}</button>'


def _block(title, body, controls="", *, tip="", meta=""):
    tip_id = f"tip-{hashlib.md5(title.encode('utf-8')).hexdigest()[:8]}" if tip else ""
    tip_input = f'<input type="checkbox" class="state-radio tip-toggle" id="{tip_id}">' if tip else ""
    tip_btn = f'<label class="info-btn" for="{tip_id}">口径</label>' if tip else ""
    tip_body = f'<div class="info-tip-body">{_escape(tip)}</div>' if tip else ""
    meta_html = f'<span class="block-meta">{meta}</span>' if meta else ""
    return (
        f'<div class="panel-block">{tip_input}'
        f'<div class="block-head"><div class="block-title-wrap"><h2>{title}</h2>{meta_html}{tip_btn}</div>{controls}</div>'
        f'{tip_body}{body}</div>'
    )


def _notice(text):
    return f'<p class="notice-line">{_escape(text)}</p>'


def _wan_short(val, *, signed=False):
    if val is None:
        return "—"
    v = float(val)
    sign = "-" if v < 0 else ("+" if signed and v > 0 else "")
    av = abs(v)
    if av >= 10000:
        return f"{sign}¥{av / 10000:.1f}万"
    return f"{sign}¥{av:,.0f}"


def _short_item_label(item, fallback, item_labels=None):
    code = (item.get("code") or "").strip()
    if item_labels and code and item_labels.get(code):
        return str(item_labels[code]).strip()
    note = (item.get("note") or "").strip()
    if note:
        head = note.split("（")[0].split("(")[0].split("；")[0].split(";")[0].strip()
        for noise in ("保守估值", "参考估值", "现值估算", "估值", "本人名下"):
            head = head.replace(noise, "").strip()
        if head:
            return head if len(head) <= 16 else head[:15] + "…"
    return item.get("account") or fallback


def _pending_kpis(payload):
    # Absence is workspace-wide. A member with a zero balance still has a real KPI.
    pending = {}
    if not payload["householdAccounts"]:
        pending[1] = "录入账户余额查看净资产"
    if not payload["hasSecurities"]:
        pending[2] = "导入持仓查看投资市值"
    if not (payload["activeHoldings"] or payload["closedHoldings"] or payload["fundAndBondItems"]
            or (payload["hasFlows"] and payload["hasSecurities"])):
        pending[3] = "补充成本与成交查看损益"
    if not payload["hasExpenses"]:
        pending[4] = "记一笔收支即可点亮"
    return pending


def _kpis(payload, scopes):
    k = payload["kpis"]
    period = payload["period"]
    cash_label = "本期" if period else "当月"
    missing_fx = k["missingExpenses"]
    rate = f'{k["savingsRate"]:.1f}%' if k["savingsRate"] is not None else "—"
    cash_foot = f'收入 {_money(k["monthIncomeCny"], 2)} · 支出 {_money(k["monthExpenseCny"], 2)} · 储蓄率 {rate}'
    if missing_fx:
        cash_foot += f' · {len(missing_fx)} 笔缺汇率'
    cash = (f"{cash_label}收支结余", _money(k["monthNetCny"], 2, signed=True) if k["monthExpenseCount"] else "待录入",
            _pnl(k["monthNetCny"]), cash_foot if k["monthExpenseCount"] else "暂无登记收支")
    if period:
        fin_cny = k.get("householdFinancialCny") or 0
        prop_cny = k.get("householdPropertyCny") or 0
        debt_cny = k.get("householdDebtCny") or 0
        if prop_cny > 0 or debt_cny > 0:
            parts = [f'金融资产 {_money(fin_cny)}']
            if prop_cny > 0:
                parts.append(f'+ 房产 {_money(prop_cny)}')
            if debt_cny > 0:
                parts.append(f'− 负债 {_money(debt_cny)}')
            home_foot = " ".join(parts)
        else:
            home_foot = f'已核验 {_money(k["householdVerifiedCny"])} · 待核 {_money(k["householdProvisionalCny"])}'
        home = ("期末家庭参考净资产", _money(k["householdTotalCny"]), "", home_foot)
        holdings = f'在持 {k["activeCount"]} 只'
        active_pnl = sum(row["cumCny"] or 0 for row in payload["activeHoldings"])
        activity = ("本期证券成交", f'{payload["periodTradeCount"]} 笔', "",
                    f'{sum(t["verification"] == verification_label("verified_statement") for t in payload["allTrades"])} 笔经官方结单核验')
        securities = ("期末在持证券市值", _money(k["holdingsCny"]), "",
                      f'{holdings} · 在持累计损益 {_money(active_pnl, signed=True)}')
        cards = (cash, activity, home, securities)
        return "".join(
            f'<div class="kpi-box"><p class="kpi-label">{_escape(label)}</p>'
            f'<p class="kpi-val {klass}">{_escape(value)}</p><p class="kpi-foot">{_escape(foot)}</p></div>'
            for label, value, klass, foot in cards
        )

    ov = payload.get("ownerViews") or {}
    members = payload.get("members") or []
    has_trends = len((payload.get("weeklyCurve") or {}).get("points") or []) >= 2

    pending = _pending_kpis(payload)

    def _scope_card(drawer_idx, label_fn, val_fn, klass_fn, foot_fn):
        inner = []
        for sc, sc_name, _, slug in scopes:
            m = ov.get(sc) or {}
            lbl = label_fn(sc, sc_name, m)
            val = val_fn(sc, m)
            cls = klass_fn(sc, m)
            ft = foot_fn(sc, m)
            if drawer_idx in pending:
                val, cls, ft = "待点亮", "pending", pending[drawer_idx]
            hint = "走势·明细 ▾" if sc == "all" and has_trends else "明细 ▾"
            inner.append(
                f'<div class="only-{slug}">'
                f'<div class="kpi-head-row"><p class="kpi-label">{_escape(lbl)}</p><span class="kpi-hint">{hint}</span></div>'
                f'<p class="kpi-val {cls}">{_escape(val)}</p>'
                f'<p class="kpi-foot">{_escape(ft)}</p>'
                f'</div>'
            )
        return f'<label class="kpi-box kpi-clickable" for="kpi-d{drawer_idx}">{"".join(inner)}</label>'

    def _nw_foot(sc, m):
        fin = m.get("financialCny") or 0
        prop = m.get("propertyCny") or 0
        debt = m.get("debtCny") or 0
        heq = m.get("homeEquityCny") or 0
        wk_suffix = ""
        if sc == "all":
            latest_wk = (payload.get("weeklyCurve") or {}).get("latest") or {}
            if latest_wk.get("wowNetWorthCny") is not None and not _week_boundary(latest_wk, 1):
                wk_suffix = f' · 周 {_wan_short(latest_wk["wowNetWorthCny"], signed=True)}'
        if prop > 0:
            return f'金融 {_wan_short(fin)} · 房净 {_wan_short(heq)}{wk_suffix}'
        if debt > 0:
            return f'金融 {_wan_short(fin)} − 债 {_wan_short(debt)}{wk_suffix}'
        return f'金融资产 {_money(fin)}{wk_suffix}'

    def _inv_foot(sc, m):
        stk = m.get("stocksCny") or 0
        fb = m.get("fundBondActiveCny") or 0
        gld = m.get("goldCny") or 0
        wmp = m.get("wmpCny") or 0
        mmf = m.get("mmfCny") or 0
        if stk <= 0 and (gld > 0 or wmp > 0 or mmf > 0):
            return f'黄金 {_wan_short(gld)} · 理财货基 {_wan_short(wmp + mmf)}'
        if fb > 0:
            return f'股票 {_wan_short(stk)} · 基金理财 {_wan_short(fb)}'
        if payload["accountHoldings"] and not k["activeCount"]:
            return "持仓快照 · 已含在净资产"
        return f'在持股票 {k["activeCount"]} 只 · 已含在净资产'

    def _pnl_foot(sc, m):
        if sc == "all" and len(members) > 1:
            parts = []
            for mem in members:
                mp = (ov.get(mem["id"]) or {}).get("investPnlCny")
                if mp is not None and abs(mp) > 0:
                    parts.append(f'{mem["name"]} {_wan_short(mp, signed=True)}')
            if len(parts) > 1:
                return " · ".join(parts[:3])
        stk_p = m.get("stocksPnlCny") or 0
        fnd_p = m.get("fundPnlCny") or 0
        if abs(stk_p) > 0 or abs(fnd_p) > 0:
            return f'股票 {_wan_short(stk_p, signed=True)} · 基金 {_wan_short(fnd_p, signed=True)}'
        gw = (m.get("goldPnlCny") or 0) + (m.get("wmpPnlCny") or 0)
        oth = m.get("otherFundPnlCny") or 0
        if abs(gw) > 0 or abs(oth) > 0:
            return f'金/理财 {_wan_short(gw, signed=True)} · 主题基 {_wan_short(oth, signed=True)}'
        return "暂无累计投资损益"

    c1 = _scope_card(
        1,
        lambda sc, sn, m: f"{sn}净资产",
        lambda sc, m: _money(m.get("netWorthCny")),
        lambda sc, m: "",
        _nw_foot,
    )
    c2 = _scope_card(
        2,
        lambda sc, sn, m: f"{sn}在持投资",
        lambda sc, m: _money(m.get("investTotalCny")),
        lambda sc, m: "",
        _inv_foot,
    )
    c3 = _scope_card(
        3,
        lambda sc, sn, m: f"{sn}投资损益",
        lambda sc, m: _money(m.get("investPnlCny"), signed=True),
        lambda sc, m: _pnl(m.get("investPnlCny")),
        _pnl_foot,
    )
    cash_short = (
        f'收入 {_wan_short(k["monthIncomeCny"])} · 支出 {_wan_short(k["monthExpenseCny"])}'
        if k["monthExpenseCount"] else "暂无登记收支"
    )
    cash_value = _money(k["monthNetCny"], 2, signed=True) if k["monthExpenseCount"] else "待录入"
    cash_class = _pnl(k["monthNetCny"])
    if 4 in pending:
        cash_value, cash_class, cash_short = "待点亮", "pending", pending[4]
    c4 = (
        f'<label class="kpi-box kpi-clickable" for="kpi-d4">'
        f'<div class="kpi-head-row"><p class="kpi-label">当月收支结余</p><span class="kpi-hint">明细 ▾</span></div>'
        f'<p class="kpi-val {cash_class}">{_escape(cash_value)}</p>'
        f'<p class="kpi-foot">{_escape(cash_short)}</p>'
        f'</label>'
    )
    return c1 + c2 + c3 + c4


def _kpi_drawers(payload, scopes):
    if payload["period"]:
        return ""
    k = payload["kpis"]
    ov = payload.get("ownerViews") or {}

    def _drow(label, val, *, sub=False, total=False, val_cls=""):
        cls = "kpi-row" + (" kpi-row-sub" if sub else "") + (" kpi-row-total" if total else "")
        return f'<div class="{cls}"><span>{_escape(label)}</span><span class="kpi-row-val {val_cls}">{_escape(val)}</span></div>'

    points = (payload.get("weeklyCurve") or {}).get("points") or []

    pending = _pending_kpis(payload)

    def _wrap_drawer(idx, title, body):
        if idx in pending:
            body = _notice(pending[idx])
        trend = _weekly_trend(points, idx) if idx <= 3 and len(points) >= 2 else ""
        if idx == 3:
            trend = _stock_history((payload.get("weeklyCurve") or {}).get("stockHistory")) + trend
        return (
            f'<section class="kpi-drawer kpi-drawer-{idx}" aria-label="{_escape(title)}">'
            f'<div class="kpi-drawer-head"><h3 class="kpi-drawer-title">{_escape(title)}</h3>'
            f'<label class="kpi-close" for="kpi-d0">✕ 收起</label></div>'
            f'{trend}{body}</section>'
        )

    # Drawer 1: Net worth waterfall
    item_labels = payload.get("itemLabels") or {}
    d1_parts = []
    for sc, sn, _, slug in scopes:
        m = ov.get(sc) or {}
        rows = [
            _drow("金融资产（股票 + 基金理财 + 黄金 + 现金）", _money(m.get("financialCny"))),
        ]
        if (m.get("propertyCny") or 0) > 0:
            rows.append(_drow("房产净值（房产参考估值 − 房贷余额）", _money(m.get("homeEquityCny"), signed=True)))
            for p in m.get("props") or ():
                plbl = _short_item_label(p, "房产", item_labels)
                plbl = plbl if "估值" in plbl else f"{plbl}（估值）"
                rows.append(_drow(f"· {plbl}", _money(p.get("amount_cny")), sub=True))
            for d in m.get("debts") or ():
                if any(kw in (d.get("note") or "") for kw in ("房贷", "住房贷款", "一手房贷款")):
                    dlbl = _short_item_label(d, "房贷", item_labels)
                    rows.append(_drow(f"· 减：{dlbl}", _money(d.get("amount_cny")), sub=True))
        if (m.get("otherDebtCny") or 0) > 0:
            rows.append(_drow("其他短期负债（信用卡账单等）", _money(-(m.get("otherDebtCny") or 0))))
        rows.append(_drow(f"{sn}净资产合计", _money(m.get("netWorthCny"), 2), total=True))
        note = (
            f'总资产 {_money(m.get("grossCny"))} − 总负债 {_money(m.get("debtCny"))}'
            f' · 资产负债率 {m.get("debtRatioPct", 0):.1f}%'
        )
        if sc != "all" and (m.get("propertyCny") or 0) > 0:
            note += "（房产与房贷按各成员登记归属分列）"
        d1_parts.append(f'<div class="only-{slug}"><div class="kpi-rows">{"".join(rows)}</div><p class="kpi-drawer-note">{_escape(note)}</p></div>')

    # Drawer 2: Active investments breakdown
    d2_parts = []
    for sc, sn, _, slug in scopes:
        m = ov.get(sc) or {}
        rows = []
        if (m.get("stocksCny") or 0) > 0:
            cost_note = f'，剩余成本 {_money(k["holdingsCostCny"])}' if sc == "all" and k.get("holdingsCostCny") is not None else ""
            rows.append(_drow(f'直持股票（在持 {k["activeCount"]} 只{cost_note}）' if sc == "all" else "直持股票", _money(m.get("stocksCny"))))
        if (m.get("fundCny") or 0) > 0:
            rows.append(_drow("场外基金组合", _money(m.get("fundCny"))))
        if (m.get("goldCny") or 0) > 0:
            rows.append(_drow("黄金与商品资源", _money(m.get("goldCny"))))
        if (m.get("wmpCny") or 0) > 0:
            rows.append(_drow("银行固收理财", _money(m.get("wmpCny"))))
        if (m.get("otherFundCny") or 0) > 0:
            rows.append(_drow("行业主题及其他基金", _money(m.get("otherFundCny"))))
        if (m.get("mmfCny") or 0) > 0:
            rows.append(_drow("货币基金 / 活钱货基（T+0）", _money(m.get("mmfCny"))))
        rows.append(_drow(f"{sn}在持投资合计", _money(m.get("investTotalCny")), total=True))
        if abs(m.get("cashCny") or 0) >= 1:
            rows.append(_drow("活期与公积金现金", _money(m.get("cashCny")), sub=True))
        if abs(m.get("valuationResidualCny") or 0) >= 1:
            rows.append(_drow("未拆明细 / 估值口径差额", _money(m.get("valuationResidualCny"), signed=True), sub=True))
        note = f'以上在持投资 + 活期与公积金现金 + 口径差额 = 金融资产 {_money(m.get("financialCny"))}，已全额计入上方净资产，不重复叠加。'
        d2_parts.append(f'<div class="only-{slug}"><div class="kpi-rows">{"".join(rows)}</div><p class="kpi-drawer-note">{_escape(note)}</p></div>')

    # Drawer 3: Cumulative investment PnL breakdown
    d3_parts = []
    for sc, sn, _, slug in scopes:
        m = ov.get(sc) or {}
        rows = []
        if (m.get("stocksCny") or 0) > 0 or abs(m.get("stocksPnlCny") or 0) > 0:
            rows.append(_drow("股票累计损益", _money(m.get("stocksPnlCny"), signed=True), val_cls=_pnl(m.get("stocksPnlCny"))))
            real_v = k["realizedCny"] if sc == "all" else m.get("stocksRealizedCny")
            unrl_v = k["unrealizedCny"] if sc == "all" else m.get("stocksUnrealizedCny")
            div_v = k["dividendsCny"] if sc == "all" else m.get("stocksDividendsCny")
            rows.append(_drow("· 已实现损益", _money(real_v, signed=True), sub=True, val_cls=_pnl(real_v)))
            rows.append(_drow("· 当前浮动损益", _money(unrl_v, signed=True), sub=True, val_cls=_pnl(unrl_v)))
            rows.append(_drow("· 累计净分红", _money(div_v, signed=True), sub=True, val_cls=_pnl(div_v)))
        if (m.get("fundCny") or 0) > 0 or abs(m.get("fundPnlCny") or 0) > 0:
            rows.append(_drow("场外基金累计损益（含已清仓产品）", _money(m.get("fundPnlCny"), signed=True), val_cls=_pnl(m.get("fundPnlCny"))))
        if (m.get("goldCny") or 0) > 0 or abs(m.get("goldPnlCny") or 0) > 0:
            rows.append(_drow("黄金与商品持仓累计损益", _money(m.get("goldPnlCny"), signed=True), val_cls=_pnl(m.get("goldPnlCny"))))
        if (m.get("wmpCny") or 0) > 0 or abs(m.get("wmpPnlCny") or 0) > 0:
            rows.append(_drow("银行固收理财累计损益", _money(m.get("wmpPnlCny"), signed=True), val_cls=_pnl(m.get("wmpPnlCny"))))
        if (m.get("otherFundCny") or 0) > 0 or abs(m.get("otherFundPnlCny") or 0) > 0:
            rows.append(_drow("行业/主题基金累计损益", _money(m.get("otherFundPnlCny"), signed=True), val_cls=_pnl(m.get("otherFundPnlCny"))))
        rows.append(_drow(f"{sn}累计损益合计", _money(m.get("investPnlCny"), signed=True), total=True, val_cls=_pnl(m.get("investPnlCny"))))
        note = "不含货基日常滚存利息。"
        d3_parts.append(f'<div class="only-{slug}"><div class="kpi-rows">{"".join(rows)}</div><p class="kpi-drawer-note">{_escape(note)}</p></div>')

    # Drawer 4: Cashflow breakdown + recent complete months average
    rate = f'{k["savingsRate"]:.1f}%' if k["savingsRate"] is not None else "—"
    d4_rows = [
        _drow("当月已登记收入", _money(k["monthIncomeCny"], 2)),
        _drow("当月已登记支出", _money(k["monthExpenseCny"], 2)),
        _drow("当月收支结余", _money(k["monthNetCny"], 2, signed=True), total=True, val_cls=_pnl(k["monthNetCny"])),
    ]
    complete_months = [r for r in (payload.get("monthlyExpenses") or []) if r["month"] < payload["asOf"][:7] and (r.get("incomeCny") or 0) > 0][:6]
    if complete_months:
        n_m = len(complete_months)
        avg_inc = sum(r["incomeCny"] for r in complete_months) / n_m
        avg_exp = sum(r["expenseCny"] for r in complete_months) / n_m
        avg_net = avg_inc - avg_exp
        avg_rate = (avg_net / avg_inc * 100) if avg_inc > 0 else 0.0
        d4_rows.append(_drow(f"近 {n_m} 个完整月月均收入", _money(avg_inc), sub=True))
        d4_rows.append(_drow(f"近 {n_m} 个完整月月均支出", _money(avg_exp), sub=True))
        d4_rows.append(_drow(f"近 {n_m} 个完整月月均结余（储蓄率 {avg_rate:.1f}%）", _money(avg_net, signed=True), sub=True, val_cls=_pnl(avg_net)))
    d4_note = f'当月共 {k["monthExpenseCount"]} 笔登记（储蓄率 {rate}）；切换下方「收支」Tab 可查逐月与逐笔明细。'
    d4_body = f'<div class="kpi-rows">{"".join(d4_rows)}</div><p class="kpi-drawer-note">{_escape(d4_note)}</p>'

    return "".join((
        _wrap_drawer(1, "净资产构成明细", "".join(d1_parts)),
        _wrap_drawer(2, "在持投资明细", "".join(d2_parts)),
        _wrap_drawer(3, "投资累计损益明细", "".join(d3_parts)),
        _wrap_drawer(4, "收支结余明细", d4_body),
    ))


def _allocation(payload, scopes):
    colors = ("var(--chart-a)", "var(--chart-b)", "var(--chart-c)", "#8b5cf6")
    market_bar, legend = [], []
    for i, row in enumerate(payload["markets"]):
        pct, color = row["pct"], colors[i % len(colors)]
        name = _escape(row["market"])
        market_bar.append(f'<div class="stack-seg" style="width:{pct}%;background:{color}" title="{name} {pct}%"></div>')
        legend.append(f'<div class="legend-row"><span><span class="dot" style="background:{color}"></span>'
                      f'{name}</span><span>{_money(row["valueCny"])} ({pct:.1f}%)</span></div>')
    empty = _notice("暂无在持证券")
    alloc_by_owner = payload.get("allocByOwner") or {}
    ov = payload.get("ownerViews") or {}
    if payload.get("householdAllocation"):
        scope_blocks = []
        for sc, sc_name, _, slug in scopes:
            data = alloc_by_owner.get(sc) or {"items": [], "totalCny": 0.0}
            items = data.get("items") or []
            if not items:
                scope_blocks.append(f'<div class="only-{slug}">{_notice(f"{sc_name}暂无可穿透金融资产")}</div>')
                continue
            lt_bar, lt_legend = [], []
            for row in items:
                pct, color = row["pct"], row["color"]
                name = _escape(row["label"])
                lt_bar.append(f'<div class="stack-seg" style="width:{pct}%;background:{color}" title="{name} {pct}%"></div>')
                lt_legend.append(
                    f'<div class="legend-row"><span><span class="dot" style="background:{color}"></span>'
                    f'{name}</span><span>{_money(row["valueCny"])} ({pct:.1f}%)</span></div>'
                )
            lt_head = f'{sc_name} {len(items)} 大类穿透占比 · {_money(data.get("totalCny"))}'
            has_stocks = ((ov.get(sc) or {}).get("stocksCny") or 0) > 0 and bool(payload["markets"])
            right_col = (
                f'<div>{_notice("直接持仓股票市场分布")}'
                f'<div class="stack-bar">{"".join(market_bar)}</div>'
                f'<div class="legend-list">{"".join(legend) or empty}</div></div>'
                if has_stocks else ""
            )
            grid_cls = "alloc-grid" if right_col else ""
            scope_blocks.append(
                f'<div class="only-{slug}">'
                f'<div class="{grid_cls}">'
                f'<div>{_notice(lt_head)}'
                f'<div class="stack-bar">{"".join(lt_bar)}</div>'
                f'<div class="legend-list">{"".join(lt_legend)}</div></div>'
                f'{right_col}</div></div>'
            )
        alloc_tip = f'含股票、场外基金底层穿透、银行理财、黄金商品及现金货基；基准日 {payload.get("householdAllocAsOf") or payload["asOf"]}。'
        return _block("大类资产穿透配置", "".join(scope_blocks), tip=alloc_tip)
    return _block("市场分布", f'''
      <div class="alloc-grid">
        <div>{_notice("按折合人民币市值统计")}
          <div class="stack-bar" id="market-bar">{''.join(market_bar)}</div>
          <div class="legend-list" id="market-legend">{''.join(legend) or empty}</div></div>
      </div>''')


def _concentration_block(payload):
    top = payload["activeHoldings"][:8]
    max_pct = max((row["weightPct"] for row in top), default=0) or 1
    top_rows = "".join(
        f'<div class="conc-row"><span class="conc-name" title="{_escape(row["name"])}">{_escape(row["name"])}</span>'
        f'<div class="conc-track"><div class="conc-fill" style="width:{row["weightPct"] / max_pct:.1%}"></div></div>'
        f'<span class="conc-val">{_money(row["valueCny"])} · {row["weightPct"]:.1f}%</span></div>'
        for row in top
    )
    return _block(
        "直接持仓重仓集中度",
        f'<div class="conc-list" id="top-concentration">{top_rows or _notice("暂无在持证券")}</div>',
    )


def _pct_str(val: float | None, *, signed: bool = True, places: int = 2) -> str:
    if val is None:
        return "—"
    pct = val * 100
    sign = "+" if signed and pct > 0 else ""
    return f"{sign}{pct:.{places}f}%"


def _nice_ceil(value: float, step: float) -> float:
    if value <= 0:
        return step
    return math.ceil(value / step) * step


def _performance_block(payload):
    perf = payload.get("performance")
    if not perf:
        return ""
    years = perf.get("years") or []
    summaries = perf.get("summaries") or {}
    stk = summaries.get("股票") or summaries.get("股票三账户") or {}
    fnd = summaries.get("基金") or summaries.get("雪球基金") or {}
    cmb = summaries.get("全家庭合并") or {}
    if not years and not summaries:
        return ""

    def _wan(val):
        if val is None:
            return "—"
        return f"¥{val / 10000:,.2f}万"

    def _unlock_note(data):
        reason = data.get("reason") or "缺少可求解的正负现金流"
        return f"{reason}。补齐期初或出入金、期末估值与汇率，观测满 30 天后重算 XIRR。"

    prev_xirr_note = (
        f' · 上年末曾达 {_pct_str(stk.get("prev_year_end_xirr"))}'
        if stk.get("prev_year_end_xirr") is not None
        else ""
    )
    stk_unlocked = stk.get("xirr") is not None
    fnd_unlocked = fnd.get("xirr") is not None
    cmb_unlocked = cmb.get("xirr") is not None

    kpi_cards = [
        (
            "股票组合全周期 XIRR",
            _pct_str(stk.get("xirr")) if stk_unlocked else "尚未解锁",
            _pnl(stk.get("xirr")) if stk_unlocked else "",
            f'累计净投入 {_wan(stk.get("cum_net_inflow_cny"))} · 净盈亏 {_money(stk.get("total_pnl_cny"), 0, signed=True)}{prev_xirr_note}'
            if stk_unlocked else _unlock_note(stk),
        ),
        (
            "场外基金全周期 XIRR",
            _pct_str(fnd.get("xirr")) if fnd_unlocked else ("尚未解锁" if fnd else "—"),
            _pnl(fnd.get("xirr")) if fnd_unlocked else "",
            f'累计净投入 {_wan(fnd.get("cum_net_inflow_cny"))} · 当前 {_wan(fnd.get("end_nav_cny"))}（含已清仓产品收益）'
            if fnd_unlocked else (_unlock_note(fnd) if fnd.get("cum_net_inflow_cny") or fnd.get("end_nav_cny") else "暂无场外基金历史流水"),
        ),
        (
            "本人证券与基金合并 XIRR",
            _pct_str(cmb.get("xirr")) if cmb_unlocked else "尚未解锁",
            _pnl(cmb.get("xirr")) if cmb_unlocked else "",
            f'已建绩效账本合计：净投入 {_wan(cmb.get("cum_net_inflow_cny"))} · 当前 {_wan(cmb.get("end_nav_cny"))} · 累计盈亏 {_money(cmb.get("total_pnl_cny"), 0, signed=True)}（不含配偶银行理财/基金）'
            if cmb_unlocked else _unlock_note(cmb),
        ),
    ]
    kpis_html = '<div class="perf-kpis">' + "".join(
        f'<div class="perf-kpi"><p class="perf-kpi-label">{_escape(lbl)}</p>'
        f'<p class="perf-kpi-val {cls}">{_escape(val)}</p>'
        f'<p class="perf-kpi-sub">{_escape(sub)}</p></div>'
        for lbl, val, cls, sub in kpi_cards
    ) + "</div>"

    has_chart_years = bool(years) and any(
        y.get("dietz_return") is not None or (y.get("stock_net_inflow_cny") or 0) > 0 or (y.get("fund_net_inflow_cny") or 0) > 0
        for y in years
    )
    if not has_chart_years:
        return _block("历年收益率（XIRR）", kpis_html)

    # Chart 1: Single-axis Cumulative Principal (Stock + Fund when observed) + Cumulative PnL = Year-End NAV
    w, h = 520, 236
    left, right, top, bottom = 44, 506, 28, 178
    plot_w, plot_h = right - left, bottom - top
    n = len(years)
    slot = plot_w / max(n, 1)
    bar_w = min(34.0, max(16.0, slot * 0.44))

    series_rows = []
    for y in years:
        has_fund = y.get("fund_end_nav_cny") is not None and y.get("cum_fund_inflow_cny") is not None
        stk_in_w = max(0.0, (y.get("cum_stock_inflow_cny") or 0.0) / 10000.0)
        fnd_in_w = max(0.0, (y.get("cum_fund_inflow_cny") or 0.0) / 10000.0) if has_fund else 0.0
        tot_in_w = stk_in_w + fnd_in_w
        if y.get("end_nav_cny") is None:
            nav_w = None
            pnl_w = None
        else:
            nav_cny = y["end_nav_cny"] + (y["fund_end_nav_cny"] if has_fund else 0.0)
            nav_w = max(0.0, nav_cny / 10000.0)
            pnl_w = nav_w - tot_in_w
        series_rows.append((y, has_fund, stk_in_w, fnd_in_w, tot_in_w, nav_w, pnl_w))

    max_raw = max([max(r[4], r[5] if r[5] is not None else 0.0) for r in series_rows] + [10.0])
    y_step = 50.0 if max_raw > 130 else (30.0 if max_raw > 60 else (20.0 if max_raw > 35 else 10.0))
    max_y = _nice_ceil(max_raw * 1.15, y_step)
    tick_cnt = max(2, int(round(max_y / y_step)))
    if tick_cnt > 5:
        y_step = _nice_ceil(max_y / 4.0, 10.0)
        max_y = y_step * 4
        tick_cnt = 4

    has_any_fund = any(r[1] and r[3] > 0 for r in series_rows)
    has_any_loss = any(r[6] is not None and r[6] < -0.05 for r in series_rows)

    c1_parts = [
        '<defs><pattern id="perfLossHatch" width="5" height="5" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">'
        '<line x1="0" y1="0" x2="0" y2="5" stroke="var(--neg)" stroke-width="1.3" stroke-opacity="0.55"/></pattern></defs>'
    ]
    for k_idx in range(tick_cnt + 1):
        val_t = y_step * k_idx
        yy = bottom - (val_t / max_y) * plot_h
        cls = "svg-axis" if k_idx == 0 else "svg-grid"
        c1_parts.append(f'<line class="{cls}" x1="{left}" y1="{yy:.1f}" x2="{right}" y2="{yy:.1f}"/>')
        c1_parts.append(f'<text class="svg-txt" x="{left - 6}" y="{yy + 4:.1f}" text-anchor="end">{val_t:.0f}万</text>')

    nav_pts = []
    for idx, (y, has_fund, stk_in_w, fnd_in_w, tot_in_w, nav_w, pnl_w) in enumerate(series_rows):
        cx = left + slot * (idx + 0.5)
        bx = cx - bar_w / 2
        lbl = str(y["year"]) + ("*" if "YTD" in y.get("period_label", "") else "")
        if nav_w is None or pnl_w is None:
            stk_h = stk_in_w / max_y * plot_h
            if stk_h > 0:
                c1_parts.append(
                    f'<rect x="{bx:.1f}" y="{bottom - stk_h:.1f}" width="{bar_w:.1f}" '
                    f'height="{stk_h:.1f}" rx="2" fill="var(--chart-a)" opacity="0.35" stroke="var(--chart-a)" stroke-dasharray="3 2"/>'
                )
            c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{max(16.0, bottom - stk_h - 6):.1f}" text-anchor="middle" style="fill:var(--warn);font-weight:600">缺报价</text>')
            c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 15}" text-anchor="middle" style="fill:var(--text);font-weight:600">{_escape(lbl)}</text>')
            c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 28}" text-anchor="middle" style="font-size:9.5px">本金{tot_in_w:.1f}</text>')
            c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 40}" text-anchor="middle" style="font-size:9.5px;fill:var(--muted-text)">待补报价</text>')
            nav_pts.append((cx, None, None, False, has_fund))
            continue

        nav_y = bottom - (nav_w / max_y * plot_h)
        if pnl_w >= 0:
            stk_h = stk_in_w / max_y * plot_h
            fnd_h = fnd_in_w / max_y * plot_h
            pnl_h = pnl_w / max_y * plot_h
            if stk_h > 0:
                c1_parts.append(
                    f'<rect x="{bx:.1f}" y="{bottom - stk_h:.1f}" width="{bar_w:.1f}" '
                    f'height="{stk_h:.1f}" rx="2" fill="var(--chart-a)" opacity="0.86"/>'
                )
            if fnd_h > 0:
                c1_parts.append(
                    f'<rect x="{bx:.1f}" y="{bottom - stk_h - fnd_h:.1f}" width="{bar_w:.1f}" '
                    f'height="{fnd_h:.1f}" rx="1.5" fill="var(--chart-b)" opacity="0.88"/>'
                )
            if pnl_h > 0.6:
                pnl_y = bottom - stk_h - fnd_h - pnl_h
                c1_parts.append(
                    f'<rect x="{bx:.1f}" y="{pnl_y:.1f}" width="{bar_w:.1f}" '
                    f'height="{pnl_h:.1f}" rx="2" fill="var(--pos)" opacity="0.82"/>'
                )
                if pnl_h >= 15.0:
                    c1_parts.append(
                        f'<text x="{cx:.1f}" y="{pnl_y + pnl_h / 2 + 3.5:.1f}" text-anchor="middle" '
                        f'style="fill:#fff;font-size:9.5px;font-weight:600">+{pnl_w:.1f}</text>'
                    )
        else:
            rem_h = max(0.0, nav_w / max_y * plot_h)
            tot_h = tot_in_w / max_y * plot_h
            loss_h = max(1.0, tot_h - rem_h)
            if rem_h > 0:
                c1_parts.append(
                    f'<rect x="{bx:.1f}" y="{bottom - rem_h:.1f}" width="{bar_w:.1f}" '
                    f'height="{rem_h:.1f}" rx="2" fill="var(--chart-a)" opacity="0.86"/>'
                )
            c1_parts.append(
                f'<rect x="{bx:.1f}" y="{bottom - tot_h:.1f}" width="{bar_w:.1f}" '
                f'height="{loss_h:.1f}" fill="url(#perfLossHatch)" stroke="var(--neg)" stroke-width="1" stroke-dasharray="2 2"/>'
            )

        scope_step = idx > 0 and has_fund != series_rows[idx - 1][1]
        nav_pts.append((cx, nav_y, nav_w, scope_step, has_fund))
        pnl_color = "var(--pos)" if pnl_w >= 0 else "var(--neg)"
        c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 15}" text-anchor="middle" style="fill:var(--text);font-weight:600">{_escape(lbl)}</text>')
        c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 28}" text-anchor="middle" style="font-size:9.5px">本金{tot_in_w:.1f}</text>')
        c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 40}" text-anchor="middle" style="font-size:9.5px;font-weight:600;fill:{pnl_color}">{pnl_w:+.1f}万</text>')

    for idx in range(1, len(nav_pts)):
        x0, y0, _, _, _ = nav_pts[idx - 1]
        x1, y1, _, scope_step, _ = nav_pts[idx]
        if y0 is None or y1 is None:
            continue
        dash = ' stroke-dasharray="4 3"' if scope_step else ""
        c1_parts.append(
            f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" '
            f'stroke="var(--chart-c)" stroke-width="2.3"{dash}/>'
        )
    for idx, (cx, ny, nv, scope_step, has_fund) in enumerate(nav_pts):
        if ny is None or nv is None:
            continue
        if scope_step:
            c1_parts.append(f'<circle cx="{cx:.1f}" cy="{ny:.1f}" r="4.3" fill="var(--surface)" stroke="var(--chart-c)" stroke-width="2.2"/>')
            badge_txt = "+纳入基金" if has_fund else "口径调整"
            bx_pos = max(left + 32, min(right - 32, cx))
            by_pos = max(12.0, ny - 23.0)
            c1_parts.append(
                f'<rect x="{bx_pos - 26:.1f}" y="{by_pos - 10:.1f}" width="52" height="14" rx="7" '
                f'fill="var(--warn-soft, rgba(217,119,6,0.14))"/>'
                f'<text x="{bx_pos:.1f}" y="{by_pos:.1f}" text-anchor="middle" '
                f'style="fill:var(--chart-c);font-size:9px;font-weight:600">{badge_txt}</text>'
            )
            ly = max(12.0, ny - 8.0)
        else:
            c1_parts.append(f'<circle cx="{cx:.1f}" cy="{ny:.1f}" r="3.6" fill="var(--chart-c)" stroke="var(--surface)" stroke-width="1.3"/>')
            ly = max(12.0, ny - 9.0)
        c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{ly:.1f}" text-anchor="middle" style="fill:var(--chart-c);font-weight:700">{nv:.1f}万</text>')

    svg_inflow = f'<svg class="perf-svg" viewBox="0 0 {w} {h}" role="img" aria-label="累计投入本金、累计损益与年末净值">{"".join(c1_parts)}</svg>'

    # Chart 2: Annual Stock Modified Dietz Returns (Diverging Bars)
    rets = [y.get("dietz_return") * 100.0 if y.get("dietz_return") is not None else None for y in years]
    valid_rets = [r for r in rets if r is not None]
    max_r = _nice_ceil(max(max(valid_rets + [15.0]) * 1.18, 15.0), 5.0)
    min_r = -_nice_ceil(max(abs(min(valid_rets + [-15.0])) * 1.18, 15.0), 5.0)
    span_r = max(1.0, max_r - min_r)
    r_top, r_bot = 28.0, 186.0
    r_h = r_bot - r_top
    zero_y = r_top + (max_r / span_r) * r_h

    c2_parts = []
    for tick in (max_r, max_r / 2, 0.0, min_r):
        yy = r_top + ((max_r - tick) / span_r) * r_h
        cls = "svg-axis" if tick == 0.0 else "svg-grid"
        c2_parts.append(f'<line class="{cls}" x1="{left}" y1="{yy:.1f}" x2="{right}" y2="{yy:.1f}"/>')
        sign = "+" if tick > 0 else ""
        c2_parts.append(f'<text class="svg-txt" x="{left - 6}" y="{yy + 4:.1f}" text-anchor="end">{sign}{tick:.0f}%</text>')

    for idx, y in enumerate(years):
        cx = left + slot * (idx + 0.5)
        r_val = rets[idx]
        if r_val is not None:
            bh = abs(r_val) / span_r * r_h
            is_pos = r_val >= 0
            by = zero_y - bh if is_pos else zero_y
            color = "var(--pos)" if is_pos else "var(--neg)"
            c2_parts.append(
                f'<rect x="{cx - bar_w / 2:.1f}" y="{by:.1f}" width="{bar_w:.1f}" '
                f'height="{max(1.5, bh):.1f}" rx="2.5" fill="{color}" opacity="0.88"/>'
            )
            ly = max(13.0, by - 5) if is_pos else min(r_bot + 10, by + bh + 12)
            c2_parts.append(f'<text class="svg-val" x="{cx:.1f}" y="{ly:.1f}" text-anchor="middle" style="fill:{color}">{r_val:+.1f}%</text>')
        lbl = str(y["year"]) + ("*" if "YTD" in y.get("period_label", "") else "")
        c2_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{r_bot + 24}" text-anchor="middle">{_escape(lbl)}</text>')

    svg_ret = f'<svg class="perf-svg" viewBox="0 0 {w} {h}" role="img" aria-label="股票组合逐年收益率">{"".join(c2_parts)}</svg>'

    c1_legend = ['<span><span class="dot" style="background:var(--chart-a)"></span>股票本金</span>']
    if has_any_fund:
        c1_legend.append('<span><span class="dot" style="background:var(--chart-b)"></span>基金本金</span>')
    c1_legend.append('<span><span class="dot" style="background:var(--pos)"></span>累计盈利</span>')
    if has_any_loss:
        c1_legend.append('<span><span class="dot" style="background:transparent;border:1.5px dashed var(--neg)"></span>累计亏损</span>')
    c1_legend.append('<span><span class="dot" style="background:var(--chart-c);border-radius:50%"></span>年末净值</span>')

    charts_html = f'''<div class="perf-charts">
      <div class="chart-card">
        <div class="chart-head">
          <p class="chart-title">累计投入本金 + 累计损益 = 年末净值（单轴同尺标）</p>
          <div class="chart-legend">{"".join(c1_legend)}</div>
        </div>
        {svg_inflow}
      </div>
      <div class="chart-card">
        <div class="chart-head">
          <p class="chart-title">股票组合逐年收益率（资金加权 Dietz）</p>
          <div class="chart-legend">
            <span><span class="dot" style="background:var(--pos)"></span>正收益</span>
            <span><span class="dot" style="background:var(--neg)"></span>负收益</span>
          </div>
        </div>
        {svg_ret}
      </div>
    </div>'''

    t_rows = []
    for y in years:
        pnl = y.get("pnl_cny")
        dietz = y.get("dietz_return")
        cxirr = y.get("cum_xirr")
        t_rows.append((
            f'<strong>{_escape(y["period_label"])}</strong>',
            _money(y.get("stock_net_inflow_cny"), 0),
            _money(y.get("fund_net_inflow_cny"), 0) if y.get("fund_net_inflow_cny") else "—",
            _money(y.get("end_nav_cny"), 0),
            f'<span class="{_pnl(pnl)}">{_escape(_money(pnl, 0, signed=True))}</span>',
            f'<span class="{_pnl(dietz)}"><strong>{_escape(_pct_str(dietz))}</strong></span>',
            f'<span class="{_pnl(cxirr)}">{_escape(_pct_str(cxirr))}</span>',
        ))
    table_html = _table(
        ("年份", "股票净投入", "基金净投入", "股票年末净值", "股票当年盈亏", "当年收益率", "截至年末累计 XIRR"),
        t_rows,
    )
    xirr_tip = (
        "股票组合已剔除跨户内部划转；"
        "年末净值按各年末收盘价及汇率估值，含分红、利息与汇兑。* 为本年截至今日（YTD）。"
    )
    return _block("历年收益率（XIRR）", kpis_html + charts_html + table_html, tip=xirr_tip)


def _attribution_and_benchmark_block(payload):
    perf = payload.get("performance")
    if not perf:
        return ""
    benchmarks = perf.get("benchmarks") or {}
    attr = perf.get("attribution") or {}
    stk = (perf.get("summaries") or {}).get("股票") or (perf.get("summaries") or {}).get("股票三账户") or {}
    if not benchmarks and not attr.get("top_winners") and not attr.get("top_losers") and attr.get("twr_annualized") is None:
        return ""

    # 1. Left Card: Dollar-Matched Benchmark Comparison
    bench_items = []
    if stk.get("xirr") is not None:
        bench_items.append(("股票组合", stk.get("xirr"), stk.get("total_pnl_cny"), None, None, True))
    preferred = ("QQQ", "SPY", "CSI300")
    ordered_keys = [k for k in preferred if k in benchmarks] + [k for k in benchmarks if k not in preferred]
    for key in ordered_keys:
        b = benchmarks.get(key)
        if b and b.get("xirr") is not None:
            bench_items.append((b["label"], b["xirr"], b.get("total_pnl_cny"), b.get("alpha"), b.get("excess_pnl_cny"), False))

    max_abs_xirr = max((abs(x[1] or 0.0) for x in bench_items), default=0.1) or 0.1
    bench_bars = []
    bench_rows = []
    for lbl, xr, pnl, alpha, ex_pnl, is_self in bench_items:
        half_w = min(49.0, abs(xr) / max_abs_xirr * 47.0)
        left_pct = 50.0 if xr >= 0 else 50.0 - half_w
        bar_col = "var(--accent-color)" if is_self else ("var(--pos)" if xr >= 0 else "var(--neg)")
        name_html = f'<strong>{_escape(lbl)}</strong>' if is_self else _escape(lbl)
        bench_bars.append(
            f'<div class="attr-row"><span class="conc-name" title="{_escape(lbl)}">{name_html}</span>'
            f'<div class="attr-track"><div class="attr-mid"></div>'
            f'<div class="attr-bar" style="left:{left_pct:.1f}%;width:{max(1.5, half_w):.1f}%;background:{bar_col}"></div></div>'
            f'<span class="attr-amt {_pnl(xr)}">{_escape(_pct_str(xr))}</span></div>'
        )
        if not is_self:
            bench_rows.append((
                _escape(lbl),
                f'<span class="{_pnl(pnl)}">{_escape(_money(pnl, 0, signed=True))}</span>',
                f'<span class="{_pnl(alpha)}"><strong>{_escape(_pct_str(alpha))}</strong></span>',
                f'<span class="{_pnl(ex_pnl)}">{_escape(_money(ex_pnl, 0, signed=True))}</span>',
            ))

    left_card = (
        '<div class="chart-card">'
        '<div class="chart-head"><p class="chart-title">同日同额基准对照</p></div>'
        + "".join(_notice(f'{key} · {b.get("quote_date") or "缺报价"} · ' +
                          ("对比暂停" if not b.get("quote_usable")
                           else b["verification"])) for key, b in benchmarks.items() if b.get("verification"))
        + (f'<div class="attr-list" style="margin-bottom:12px">{"".join(bench_bars)}</div>' if bench_bars else _notice("满足 30 天观测期后自动解锁同日同额宽基对照"))
        + (_table(("对照基准", "基准盈亏", "超额 XIRR", "超额盈亏"), bench_rows) if bench_rows else "")
        + "</div>"
    )

    # 2. Right Card: 5-Bucket P&L Attribution + TWR vs XIRR Timing Gap
    twr_ann = attr.get("twr_annualized")
    timing_gap = attr.get("timing_gap")
    timing_html = (
        '<div class="timing-strip">'
        f'<div class="timing-cell"><p class="timing-lbl">时间加权收益 (Dietz近似)</p><p class="timing-val {_pnl(twr_ann)}">{_escape(_pct_str(twr_ann))}</p></div>'
        f'<div class="timing-cell"><p class="timing-lbl">资金加权 XIRR</p><p class="timing-val {_pnl(stk.get("xirr"))}">{_escape(_pct_str(stk.get("xirr")))}</p></div>'
        f'<div class="timing-cell"><p class="timing-lbl">加仓节奏差</p><p class="timing-val {_pnl(timing_gap)}">{_escape(_pct_str(timing_gap))}</p></div>'
        '</div>'
    )
    buckets = attr.get("pnl_buckets") or {}
    bucket_order = (
        ("原币证券价差_CNY", "原币证券价差"),
        ("股息净收入_CNY", "股息净收入"),
        ("利息与货基收益_CNY", "利息与货基"),
        ("显性交易税费_CNY", "显性交易税费"),
        ("汇率与残差影响_CNY", "汇率与残差"),
    )
    max_abs_b = max((abs(buckets.get(k, 0.0) or 0.0) for k, _ in bucket_order), default=1.0) or 1.0
    b_bars = []
    for k, lbl in bucket_order:
        val = buckets.get(k, 0.0) or 0.0
        half_w = min(49.0, abs(val) / max_abs_b * 47.0)
        left_pct = 50.0 if val >= 0 else 50.0 - half_w
        col = "var(--pos)" if val >= 0 else "var(--neg)"
        b_bars.append(
            f'<div class="attr-row"><span class="conc-name">{_escape(lbl)}</span>'
            f'<div class="attr-track"><div class="attr-mid"></div>'
            f'<div class="attr-bar" style="left:{left_pct:.1f}%;width:{max(1.5, half_w):.1f}%;background:{col}"></div></div>'
            f'<span class="attr-amt {_pnl(val)}">{_escape(_money(val, 0, signed=True))}</span></div>'
        )
    idx_stk = attr.get("index_vs_stocks") or {}
    idx_note = (
        f'五项合计 {_money(attr.get("total_pnl_cny"), 2, signed=True)}（100% 对平总盈亏）；'
        f'标的分类：宽基指数 {_money(idx_stk.get("broad_index_cny"), 0, signed=True)} · '
        f'个股 {_money(idx_stk.get("individual_stocks_cny"), 0, signed=True)}。'
    )
    right_card = (
        '<div class="chart-card">'
        '<div class="chart-head"><p class="chart-title">盈亏五项溯源与加仓节奏</p></div>'
        + timing_html
        + f'<div class="attr-list">{"".join(b_bars)}</div>'
        + "</div>"
    )

    # 3. Bottom Split: Top 5 Winners & Top 5 Losers (Active + Closed)
    def _rank_list(rows):
        if not rows:
            return _notice("暂无记录")
        items = []
        for r in rows:
            sub = f'{r["code"]} · {r["market"]} · {r["status"]}'
            detail = f'已实现 {_money(r["realized_cny"], 0, signed=True)} · 浮盈 {_money(r["unrealized_cny"], 0, signed=True)} · 分红 {_money(r["div_cny"], 0, signed=True)}'
            items.append(_list_item(
                f'<strong>{_escape(r["name"])}</strong> <span class="asset-sub">{_escape(sub)}</span>',
                _escape(detail),
                f'<strong class="{_pnl(r["cum_cny"])}">{_escape(_money(r["cum_cny"], 0, signed=True))}</strong>',
            ))
        return f'<div class="list-clean">{"".join(items)}</div>'

    rank_html = (
        '<div class="split-two">'
        f'<div class="chart-card"><h3 class="sub-head" style="margin-top:0">全历史盈利 Top 5 标的（含分红与已清仓）</h3>{_rank_list(attr.get("top_winners") or [])}</div>'
        f'<div class="chart-card"><h3 class="sub-head" style="margin-top:0">全历史亏损 Top 5 标的（含已清仓）</h3>{_rank_list(attr.get("top_losers") or [])}</div>'
        '</div>'
    )

    attr_tip = f'基准按完全相同投入日期与金额含息复权折人民币对照；TWR 看选股，XIRR 看落袋。{idx_note}'
    return _block(
        "收益归因",
        f'<div class="perf-charts">{left_card}{right_card}</div>{rank_html}',
        tip=attr_tip,
    )


def _freshness_block(payload):
    fresh = payload.get("freshness")
    if not fresh or not fresh.get("items"):
        return ""
    items = fresh["items"]
    counts = defaultdict(int)
    for item in items:
        counts[item["status"]] += 1
    attention_count = counts["已过期"] + counts["缺失"] + counts["待更新"]
    summary = (
        f'共监测 {len(items)} 项数据源与保障项：'
        f'新鲜 {counts["新鲜"]} · 待更新 {counts["待更新"]} · 已过期 {counts["已过期"]} · 缺失 {counts["缺失"]}。'
    )

    attention_rows, fresh_rows = [], []
    fresh_quotes, fresh_fx = [], []
    for item in items:
        if item["category"] == "持仓报价" and item["status"] == "新鲜":
            fresh_quotes.append(item)
            continue
        if item["category"] == "汇率" and item["status"] == "新鲜":
            fresh_fx.append(item)
            continue
        if item["status"] == "新鲜":
            fresh_rows.append(item)
        else:
            attention_rows.append(item)

    if fresh_quotes:
        latest_q = min((x["latest_date"] or "" for x in fresh_quotes), default="-")
        max_age = max((x["age_days"] or 0 for x in fresh_quotes), default=0)
        fresh_rows.append({
            "category": "行情报价",
            "label": f'在持证券报价（{len(fresh_quotes)} 只全部新鲜）',
            "latest_date": latest_q,
            "age_days": max_age,
            "threshold_days": fresh_quotes[0]["threshold_days"],
            "status": "新鲜",
            "detail": f'按各市场收盘时间核对，最早一笔报价为 {latest_q}',
        })
    if fresh_fx:
        latest_f = min((x["latest_date"] or "" for x in fresh_fx), default="-")
        max_age = max((x["age_days"] or 0 for x in fresh_fx), default=0)
        fresh_rows.append({
            "category": "汇率报价",
            "label": f'外币汇率（{len(fresh_fx)} 币种全部新鲜）',
            "latest_date": latest_f,
            "age_days": max_age,
            "threshold_days": fresh_fx[0]["threshold_days"],
            "status": "新鲜",
            "detail": f'最早一笔汇率为 {latest_f}',
        })

    order_rank = {"已过期": 0, "缺失": 1, "待更新": 2, "新鲜": 3}
    attention_rows.sort(key=lambda r: (order_rank.get(r["status"], 9), r["category"], r["label"]))
    fresh_rows.sort(key=lambda r: (r["category"], r["label"]))

    def _to_cells(subset):
        out = []
        for item in subset:
            st = item["status"]
            bcls = "badge-ok" if st == "新鲜" else ("badge-danger" if st == "已过期" else "badge-warn")
            age_str = f'{item["age_days"]} 天' if item.get("age_days") is not None else "—"
            th_str = ("应到 " + item["expected"] if item.get("expected") else
                      f'≤ {item["threshold_days"]} 天' if item.get("threshold_days") is not None else "—")
            out.append((
                f'<strong>{_escape(item["label"])}</strong><div class="cell-note">{_escape(item["detail"])}</div>',
                _escape(item["category"]),
                _escape(item.get("latest_date") or "—"),
                _escape(age_str),
                _escape(th_str),
                f'<span class="badge {bcls}">{_escape(st)}</span>',
            ))
        return out

    headers = ("监测项与说明", "类别", "最新日期", "距今", "保鲜阈值", "状态")
    if attention_rows:
        body = (
            _notice(summary)
            + _table(headers, _to_cells(attention_rows))
            + (
                f'<details class="ledger-expand"><summary>展开其余 {counts["新鲜"]} 项已新鲜数据源</summary>'
                + _table(headers, _to_cells(fresh_rows))
                + "</details>"
                if fresh_rows else ""
            )
        )
        return _block(
            "数据新鲜度",
            body,
            meta=f'<span class="badge {"badge-danger" if counts["已过期"] else "badge-warn"}">需关注 {attention_count} 项</span>',
        )

    return (
        f'<details class="ledger-expand"><summary>数据新鲜度 · 全部 {len(items)} 项均新鲜</summary>'
        + _block("数据新鲜度", _notice(summary) + _table(headers, _to_cells(fresh_rows)))
        + "</details>"
    )


def _funds_and_bonds_block(payload, scopes, slug_map):
    items = payload.get("fundAndBondItems") or []
    if not items:
        return ""
    ov = payload.get("ownerViews") or {}
    bond_cny = payload.get("bondLookthroughCny") or 0
    meta_html = "".join(
        f'<span class="only-{slug}">{_money((ov.get(sc) or {}).get("fundBondActiveCny") or 0)}</span>'
        for sc, _, _, slug in scopes
    )
    fb_tip = (
        f'穿透债券固收敞口合计 {_money(bond_cny, 2)}（含场外基金底层债基与银行固收理财）；'
        f'混合型或固收+产品底层含权益敞口，并非纯债。'
    )

    active_items = sorted([x for x in items if x["active"]], key=lambda x: -(x["valueCny"] or 0))
    closed_items = [x for x in items if not x["active"]]
    active_counts = "".join(
        f'<span class="only-{slug}">在持 ({len(active_items) if sc == "all" else sum(1 for x in active_items if x["owner"] == sc)})</span>'
        for sc, _, _, slug in scopes
    )
    closed_counts = "".join(
        f'<span class="only-{slug}">已清仓 ({len(closed_items) if sc == "all" else sum(1 for x in closed_items if x["owner"] == sc)})</span>'
        for sc, _, _, slug in scopes
    )
    fb_controls = (
        '<div class="seg" role="group" aria-label="基金范围">'
        f'<label id="label-fb-active" for="fb-active">{active_counts}</label>'
        f'<label id="label-fb-account" for="fb-account">分账户</label>'
        f'<label id="label-fb-closed" for="fb-closed">{closed_counts}</label>'
        '</div>'
    )

    def _render_item(item, *, closed=False):
        owner_slug = slug_map.get(item.get("owner", "all"), "all")
        sub_note = f'<div class="cell-note">{_escape(item["note"])}</div>' if item.get("note") else ""
        title_html = (
            f'<div><span class="asset-primary">{_escape(item["name"])}</span>'
            f'<span class="asset-sub">{_escape(item["account"])}'
            f'{(" · " + _escape(item["subAccount"])) if item.get("subAccount") else ""}</span>'
            f'{sub_note}</div>'
        )
        st = item.get("status") or ("在持" if item["active"] else "已清仓")
        status_cls = "badge-info" if "定投" in st else ("badge-ok" if item["active"] else "badge-warn")
        status_html = f'<span class="badge {status_cls}">{_escape(st)}</span>'
        if item.get("pnlCny") is not None:
            pct_str = f' ({item["returnPct"]:+.2f}%)' if item.get("returnPct") is not None else ""
            pnl_html = f'<span class="{_pnl(item["pnlCny"])}">{_escape(_money(item["pnlCny"], 2, signed=True))}{_escape(pct_str)}</span>'
        elif item.get("pnlText"):
            def _txt_cls(text):
                s = str(text)
                return "pos" if s.startswith("+") else ("neg" if s.startswith("-") else "asset-sub")
            if item.get("pnlTextCny") and item["pnlTextCny"] != item["pnlText"]:
                pnl_html = (
                    f'<span class="v-cny {_txt_cls(item["pnlTextCny"])}">{_escape(item["pnlTextCny"])}</span>'
                    f'<span class="v-orig {_txt_cls(item["pnlText"])}">{_escape(item["pnlText"])}</span>'
                )
            else:
                pnl_html = f'<span class="{_txt_cls(item["pnlText"])}">{_escape(item["pnlText"])}</span>'
        else:
            pnl_html = '<span class="asset-sub">—</span>'
        if item["active"]:
            if item.get("valueOrigDisplay") and item.get("currency", "CNY") != "CNY":
                val_html = (
                    f'<span class="v-cny">{_money(item["valueCny"], 2)}</span>'
                    f'<span class="v-orig">{_escape(item["valueOrigDisplay"])}</span>'
                )
            else:
                val_html = _money(item["valueCny"], 2)
        else:
            val_html = "已清仓"
        orig_disp = item.get("origDisplay") or "—"
        cat = item.get("category") or "场外基金"
        row_tuple = (
            title_html,
            _escape(cat),
            status_html,
            _escape(orig_disp),
            f'<strong>{val_html if item["active"] else "¥0.00"}</strong>',
            pnl_html,
        )
        acct_cell = _escape(item["account"])
        if st and st not in ("在持", "已清仓"):
            acct_cell += f' · {_escape(st)}'
        cost_label = "原币余额" if cat == "货币基金 (T+0)" else "投入本金"
        card_html = (
            f'''<details class="m-row" data-owner="{owner_slug}">
              <summary class="m-summary"><span class="m-top">
                <span><span class="m-title">{_escape(item["name"])}</span><span class="m-meta">{_escape(cat)}</span></span>
                <span class="m-value-group"><span class="m-val">{val_html}</span><span class="m-detail-icon" aria-hidden="true">⌄</span></span>
              </span><span class="m-grid">
                <span><span class="m-cell-label">账户</span>{acct_cell}</span>
                <span><span class="m-cell-label">{cost_label}</span>{_escape(orig_disp)}</span>
                <span><span class="m-cell-label">累计收益</span>{pnl_html}</span>
              </span></summary>
              <div class="m-detail"><div>状态 {_escape(st)}</div><div>核验日期 {_escape(item.get("asOf") or "—")}</div><div style="grid-column:1/-1">说明 {_escape(item.get("note") or "—")}</div></div>
            </details>'''
        )
        return row_tuple, f' data-owner="{owner_slug}"', card_html

    def _scope_view(subset, scope_cls, *, closed=False):
        if not subset:
            return f'<div class="fbscope fbscope-{scope_cls}">{_notice("暂无记录")}</div>'
        rows, row_attrs, cards = [], [], []
        for it in subset:
            rt, ra, ch = _render_item(it, closed=closed)
            rows.append(rt)
            row_attrs.append(ra)
            cards.append(ch)
        tbl = _table(("产品与账户", "类别", "状态", "投入本金 / 原币", "当前市值", "累计收益"), rows, row_attrs=row_attrs)
        return (
            f'<div class="fbscope fbscope-{scope_cls}">'
            f'<div class="desktop-only-table">{tbl}</div>'
            f'<div class="mobile-cards">{"".join(cards)}</div>'
            f'</div>'
        )

    acct_groups = defaultdict(list)
    for it in active_items:
        acct_groups[(it["account"], slug_map.get(it.get("owner", "all"), "all"))].append(it)
    grouped_html = []
    for (acct_name, owner_slug), grp in sorted(acct_groups.items(), key=lambda kv: -sum((x["valueCny"] or 0) for x in kv[1])):
        grp_sum = sum((x["valueCny"] or 0) for x in grp)
        rows, row_attrs, cards = [], [], []
        for it in grp:
            rt, ra, ch = _render_item(it)
            rows.append(rt)
            row_attrs.append(ra)
            cards.append(ch)
        tbl = _table(("产品与账户", "类别", "状态", "投入本金 / 原币", "当前市值", "累计收益"), rows, row_attrs=row_attrs)
        grouped_html.append(
            f'<div class="acct-group" data-owner="{owner_slug}">'
            f'<div class="acct-group-head"><span>{_escape(acct_name)}（{len(grp)} 项）</span>'
            f'<span class="acct-group-val">{_money(grp_sum, 2)}</span></div>'
            f'<div class="desktop-only-table">{tbl}</div>'
            f'<div class="mobile-cards">{"".join(cards)}</div>'
            f'</div>'
        )
    account_view = f'<div class="fbscope fbscope-account">{"".join(grouped_html) or _notice("暂无记录")}</div>'

    return _block(
        "基金理财明细",
        _scope_view(active_items, "active") + account_view + _scope_view(closed_items, "closed", closed=True),
        fb_controls,
        tip=fb_tip,
        meta=meta_html,
    )


def _holding_views(rows, scope):
    closed = scope == "closed"
    labels = (
        ("标的", "市场", "已实现损益", "累计净分红", "累计损益", "参考价") if closed else
        ("账户与标的" if scope == "account" else "标的", "持股", "均价", "现价", "市值", "占比", "浮动损益", "累计损益")
    )
    head = "".join(
        f'<th scope="col">{_sort_heading(label, "text" if i == 0 or closed and i == 1 else "number")}</th>'
        for i, label in enumerate(labels)
    )
    table_rows, cards = [], []
    for row in rows:
        symbol = row.get("symbol", "¥")
        sub = row["account"] if scope == "account" else row["market"]
        sub = _escape(f'{row["code"]} · {sub}')
        name = _escape(row["name"])
        pct = f' ({row["unrealPct"]:+.1f}%)' if row.get("unrealPct") is not None else ""
        price = _escape(_money(row.get("price"), 2, symbol))
        avg = _escape(_money(row.get("avgCost"), 2, symbol))
        realized = _dual(row, "realized", signed=True)
        payout = _dual(row, "div", 2, signed=True)
        pnl = _dual(row, "cum", signed=True)
        note = f'<div class="warn-text">{_escape(row["note"])}</div>' if row.get("note") else ""
        cells = [(f'<span class="asset-primary">{name}</span><span class="asset-sub">{sub}</span>{note}',
                  row["name"], row["name"])]
        if closed:
            cells += [
                (_escape(row["market"]), row["market"], row["market"]),
                (_dual(row, "realized", 2, signed=True), row.get("realizedCny"), row.get("realizedOrig")),
                (payout, row.get("divCny"), row.get("divOrig")),
                (_dual(row, "cum", 2, signed=True), row.get("cumCny"), row.get("cumOrig")),
                (price, row.get("price"), row.get("price")),
            ]
            headline = pnl
            fields = (("已实现损益", realized), ("累计分红", payout), ("参考价", price))
        else:
            value = _dual(row, "value")
            unreal = _dual(row, "unreal", signed=True) + pct
            weight = f'{row.get("weightPct", 0.0):.1f}%' if row.get("valueCny") is not None else "—"
            cells += [
                (_escape(row.get("shares", "0")), row.get("sharesNum"), row.get("sharesNum")),
                (avg, row.get("avgCost"), row.get("avgCost")),
                (price, row.get("price"), row.get("price")),
                (value, row.get("valueCny"), row.get("valueOrig")),
                (weight, row.get("weightPct") if row.get("valueCny") is not None else None,
                 row.get("weightPct") if row.get("valueCny") is not None else None),
                (unreal, row.get("unrealCny"), row.get("unrealOrig")),
                (pnl, row.get("cumCny"), row.get("cumOrig")),
            ]
            headline = value + f'<span class="m-meta">{weight}</span>'
            fields = (("持股 / 均价", f'{_escape(row.get("shares", "0"))} · {avg}'), ("最新价", price), ("浮动损益", unreal))
        table_rows.append("<tr data-holding>" + "".join(
            f'<td data-sort-cny="{_escape(cny)}" data-sort-orig="{_escape(orig)}">{value}</td>'
            for value, cny, orig in cells
        ) + "</tr>")
        breakdown = " / ".join(f'{b["account"]} {b["shares"]} 股，均价 {b["avgCost"]}'
                               for b in row.get("breakdown", ())) or row["account"]
        grid = "".join(f'<span><span class="m-cell-label">{label}</span>{value}</span>' for label, value in fields)
        cards.append(f'''<details class="m-row">
          <summary class="m-summary"><span class="m-top">
            <span><span class="m-title">{name}</span><span class="m-meta">{sub}</span></span>
            <span class="m-value-group"><span class="m-val">{headline}</span><span class="m-detail-icon" aria-hidden="true">⌄</span></span>
          </span><span class="m-grid">{grid}</span></summary>
          <div class="m-detail"><div>累计总损益 {pnl}</div><div>已实现损益 {realized}</div>
            <div>净分红 {payout}</div><div>剩余成本 {_dual(row, "cost", 2)}</div>
            <div>账户分布 {_escape(breakdown)}</div><div>行情日期 {_escape(row.get("quoteDate", "-"))}</div>{note}
          </div></details>''')
    table = _table_markup(head, "".join(table_rows), len(labels))
    return (f'<div class="scope scope-{scope}"><div class="desktop-only-table">{table}</div>'
            f'<div class="mobile-cards">{"".join(cards) or _notice("暂无记录")}</div></div>')


def _list_item(title, subtitle, value, value_detail=""):
    return (f'<div class="list-item"><div>{title}<div class="list-item-sub">{subtitle}</div></div>'
            f'<div class="list-value">{value}<div class="list-item-sub">{value_detail}</div></div></div>')


def _text(value):
    return _escape(value) if value not in (None, "") else "—"


def _badge(label, active):
    return f'<span class="badge {"badge-ok" if active else "badge-warn"}">{_escape(label)}</span>'


def _record_link(label, path, report_prefix):
    if not path:
        return _text(label)
    href = _escape(report_prefix + "../" + quote(path, safe="/"))
    return f'<a class="record-link" href="{href}">{_escape(label)}</a>'


def _record_table(headers, rows, *, fields=(), filters=(), slug_map=None):
    """Render one semantic table that becomes a list of labeled cards on narrow screens."""
    head = "".join(
        f'<th scope="col" role="columnheader">{_sort_heading(label, kind)}</th>'
        for label, kind in headers
    )
    body = []
    for row, values in rows:
        attrs = "".join(
            f' data-{field}="{_escape(slug_map.get(row[field], row[field]) if (field == "owner" and slug_map) else row[field])}"'
            for field in fields
        )
        cells = "".join(
            f'<td role="cell" data-label="{label}" data-sort-cny="{_escape(raw)}" data-sort-orig="{_escape(raw)}">'
            f'<span>{value}</span></td>'
            for (label, _), (value, raw) in zip(headers, values)
        )
        body.append(f'<tr role="row" data-ledger-row data-id="{_escape(row.get("id", ""))}"{attrs}>{cells}</tr>')
    if not body:
        return _notice("暂无记录")
    controls = ""
    if filters:
        controls = '<div class="filter-bar" hidden>'
        for field, label, choices in filters:
            options = "".join(f'<option value="{_escape(value)}">{_escape(value)}</option>' for value in choices)
            controls += (f'<label>{label}<select data-filter="{field}"><option value="">全部</option>'
                         f'{options}</select></label>')
        controls += ('<label>关键词<input type="search" data-filter="text"></label>'
                     '<output aria-live="polite"></output></div>')
    return (f'<div class="record-view">{controls}'
            + _table_markup(head, "".join(body), len(headers), cards=True) + "</div>")


def _plain_cells(*values):
    return [(_text(value), value) for value in values]


def _week_boundary(point, drawer):
    info = point.get("insight", {})
    if info.get("refreshed") or info.get("firstPrice"):
        return True
    if drawer == 1:
        return bool(point.get("scopeChanged") or info.get("coverageChanged", False))
    if not info:
        return bool(point.get("scopeChanged"))
    return any(r["event"] and r["kind"] != "货基" for r in info.get("funds", ()))


def _week_context(point, drawer):
    info = point.get("insight", {})
    if drawer == 1 and point.get("scopeChanged"):
        added = [r["kind"] for r in info.get("accounts", ()) if r["event"] == "新纳入"]
        if added:
            labels = [k for k in ("房产", "负债") if k in added]
            if "金融账户" in added:
                labels.append(f'{added.count("金融账户")} 个账户')
            return f'注：本周纳入{"、".join(labels)}，非真实涨跌'
        return "注：本周统计口径变化，非真实涨跌"
    if info.get("refreshed") or info.get("firstPrice"):
        cnt = (info.get("refreshed") or 0) + (info.get("firstPrice") or 0)
        return f"注：本周 {cnt} 只持仓补齐或刷新报价，不能按单周盈亏解读"
    if _week_boundary(point, drawer):
        if drawer != 1 and any(r["event"] == "新纳入" and r["kind"] != "货基" for r in info.get("funds", ())):
            return "注：本周新增投资/理财项目，非真实涨跌"
        return "注：本周统计口径变化，非真实涨跌"
    if drawer == 1 and point.get("anomaly"):
        tail = "（部分账户只计持仓，卖出后的现金可能未计入）" if info.get("holdingsOnly") else ""
        return f'注：金融资产异常变动（{_money(point.get("wowFinancialCny"), signed=True)}），请核查{tail}'
    if drawer == 1 and info.get("holdingsOnly"):
        return "注：部分账户只计持仓，卖出后的现金可能未计入"
    if info.get("stale") or info.get("missing"):
        cnt = (info.get("stale") or 0) + (info.get("missing") or 0)
        return f"注：{cnt} 只持仓报价偏旧或缺失，变动仅供参考"
    return ""


def _short_gap_target(gap):
    return (gap.get("target") or gap.get("account") or "").split("（")[0].split("(")[0].strip()


def _gap_subtext(gap_list):
    names = []
    for g in gap_list:
        t = _short_gap_target(g)
        if t and t not in names:
            names.append(t)
    if not names:
        return "余额尚未更新"
    shown = "、".join(names[:2]) + (f" 等 {len(names)} 项" if len(names) > 2 else "")
    return f"{shown}尚未更新"


def _week_drivers(point, drawer, *, collapsed=False):
    info = point.get("insight", {})
    key = "pnlDelta" if drawer == 3 else "delta"
    items = info.get("accounts", []) if drawer == 1 else info.get("securities", []) + info.get("funds", [])
    summary_label = ("按账户明细", "调仓与持仓明细", "标的贡献明细")[drawer - 1]
    gaps_by_acct = defaultdict(list)
    if drawer == 1:
        for g in point.get("pendingGaps") or ():
            acct_name = g.get("account") or ""
            if acct_name:
                gaps_by_acct[acct_name].append(g)

    def line(row, *, is_account=False):
        ev = row.get("event") or ""
        # Hide internal valuation-basis switch jargon on household account rows; keep scope and share-count events.
        if is_account and " → " in ev:
            ev = ""
        acct_gaps = gaps_by_acct.get(row["name"], ()) if is_account else ()
        badge = '<span class="wk-gap-tag">待核对</span>' if acct_gaps else ""
        sub_parts = [p for p in (ev, _gap_subtext(acct_gaps) if acct_gaps else "") if p]
        extra = f'<small>{_escape(" · ".join(sub_parts))}</small>' if sub_parts else ""
        # Only pure market PnL uses red/green coloring; buys, sells, transfers and debt paydowns stay neutral.
        use_pnl_color = drawer == 3 or (
            drawer == 2 and not row.get("quantityChanged") and row.get("event") not in {"新纳入", "移出"}
        )
        cls = _pnl(row[key]) if use_pnl_color else ""
        return (f'<div class="wk-line"><span>{_escape(row["name"])}{badge}{extra}</span>'
                f'<b class="{cls}">{_money(row[key], 2, signed=True)}</b></div>')

    nonzero_items = [r for r in sorted(items, key=lambda r: -abs(r[key])) if r[key]]
    rows = [line(r, is_account=(drawer == 1)) for r in nonzero_items]
    if drawer == 1 and gaps_by_acct:
        seen = {r["name"] for r in nonzero_items}
        for acct_name, acct_gaps in gaps_by_acct.items():
            if acct_name in seen:
                continue
            rows.append(
                f'<div class="wk-line"><span>{_escape(acct_name)}<span class="wk-gap-tag">待核对</span>'
                f'<small>{_escape(_gap_subtext(acct_gaps))}</small></span>'
                f'<b class="wk-unverified">未更新</b></div>'
            )
    extra_rows = []
    if drawer == 3 and info.get("realizedDelta") is not None and info["realizedDelta"]:
        rd = info["realizedDelta"]
        extra_rows.append(
            f'<div class="wk-line"><span>本周股票卖出已实现损益</span>'
            f'<b class="{_pnl(rd)}">{_money(rd, 2, signed=True)}</b></div>'
        )
    if drawer == 1 and info.get("holdingsOnly"):
        changed = [r for r in info.get("securities", ()) if r.get("quantityChanged")]
        if changed:
            extra_rows.append('<div class="wk-rule">持仓数量有变的证券 · 市值差额</div>' + "".join(map(line, changed)))
    all_rows = rows + extra_rows
    if not all_rows:
        return ""
    if collapsed:
        return (f'<div class="wk-rule"><details><summary>{summary_label}（{len(rows)} 项）</summary>'
                f'{"".join(all_rows)}</details></div>')
    body = f'<div class="wk-rule"><strong>{summary_label}</strong></div>' + "".join(all_rows[:3])
    if len(all_rows) > 3:
        body += f'<details><summary>其余 {len(all_rows)-3} 项</summary>{"".join(all_rows[3:])}</details>'
    return body


def _stock_history(history):
    pts = (history or {}).get("points", [])
    if len(pts) < 2:
        return ""

    def reading(point):
        diff = point["wowPnlCny"]
        amount = _money(point["stocksPnlCny"], 2, signed=True)
        if diff is not None:
            delta = f'较上周 <b class="{_pnl(diff)}">{_money(diff, 2, signed=True)}</b>'
        elif point["warnings"]:
            delta = "本周数据不足"
        else:
            delta = "本段起点"
        head = f'<div class="wk-price"><strong>{amount}</strong><span>{delta}</span></div><div class="wk-legend"><span>股票与 ETF 累计损益 · {_escape(point["date"])}</span></div>'
        notes = point["changes"] + point["warnings"]
        if point["changes"]:
            notes.append("持仓范围变化，暂停比较本周涨跌")
        info = f'<p class="wk-warning">{_escape("。".join(notes))}</p>' if notes else ""
        if point["priceDates"]:
            info += f'<p>持仓报价日 · {_escape("、".join(point["priceDates"]))}</p>'
        if point["stocksCny"] is not None:
            info += f'<div class="wk-line"><span>在持市值</span><b>{_money(point["stocksCny"], 2)}</b></div>'
        return head, info + _week_drivers(point, 3)

    series = [("stocksPnlCny", "股票与 ETF 累计损益", "var(--chart-b)")]
    cuts = [bool(p["changes"] or p["warnings"] or (i and pts[i-1]["warnings"])) for i, p in enumerate(pts)]
    chart = weekly_chart.chart(pts, series, "累计损益 · 人民币", 3, cuts, reading, history=True)
    notes = list(history["estimates"])
    if history["missingWeeks"]:
        notes.append(f'{history["missingWeeks"]} 周数据不足，曲线留空')
    warnings = "".join(f'<p class="wk-warning">{_escape(note)}</p>' for note in notes)
    return ('<details class="weekly-trends wk-history only-all">'
            f'<summary>股票与 ETF 历史损益 · 自 {pts[0]["date"][:7]} 起</summary>'
            '<p>按每周持仓、截至当周的最近报价和历史汇率重算。含已实现损益、浮动损益和税后分红，'
            '不含现金、场外基金和房产。</p>'
            f'{warnings}{chart}</details>')


def _weekly_trend(pts, drawer):
    stocks = ("stocksCny", "直持股票", "var(--chart-c)")
    pnl = drawer == 3
    if drawer == 1:
        title, change = "家庭资产周度曲线", "wowNetWorthCny"
        series = [("netWorthCny", "家庭净资产", "var(--accent-color)"),
                  ("financialCny", "金融资产", "var(--chart-b)"), stocks]
    elif drawer == 2:
        title, change = "在持投资周度曲线", "wowInvestCny"
        series = [("investTotalCny", "在持投资合计", "var(--accent-color)"), stocks]
    else:
        title, change = "投资累计损益周度曲线", "wowPnlCny"
        series = [("investPnlCny", "全家庭累计损益", "var(--accent-color)"),
                  ("stocksPnlCny", "直持股票累计损益", "var(--chart-c)")]

    def delta(point, key=change):
        diff = point.get(key)
        if diff is None:
            return "基期"
        pct = point.get(key.removesuffix("Cny") + "Pct")
        info = point.get("insight", {})
        limited = _week_boundary(point, drawer) or info.get("stale") or info.get("missing")
        provisional = drawer == 1 and key == "wowNetWorthCny" and bool(point.get("pendingGaps"))
        if limited:
            return f'账面差额 <b class="">{_money(diff, 2, signed=True)}</b>'
        if provisional:
            return f'暂估 <b class="">{_money(diff, 2, signed=True)}</b>'
        suffix = f" ({pct:+.1f}%)" if pct is not None else ""
        return f'较上周 <b class="{_pnl(diff)}">{_money(diff, 2, signed=True)}{suffix}</b>'

    legend = "".join(f'<span><i style="color:{color}"></i>{name}</span>' for _, name, color in series)
    prev_by_date = {pts[i]["date"]: pts[i - 1] for i in range(1, len(pts))}

    def _dline(label, val_str, *, sub="", cls="", badge=""):
        sub_html = f"<small>{_escape(sub)}</small>" if sub else ""
        return f'<div class="wk-line"><span>{_escape(label)}{badge}{sub_html}</span><b class="{cls}">{_escape(val_str)}</b></div>'

    def reading(point):
        raw_val = point[series[0][0]]
        amount = "数据不足" if raw_val is None else _money(raw_val, 2, signed=pnl)
        head = (f'<div class="wk-price"><strong>{amount}</strong><span>{delta(point)}</span></div>'
                f'<div class="wk-legend"><span class="wk-solo">{series[0][1]} · {_escape(point["date"])}</span>'
                f'<div class="wk-multi">{legend}<span>· {_escape(point["date"])}</span></div></div>')
        facts = point.get("insight", {})
        note = _week_context(point, drawer)
        explanation = f'<p class="wk-warning">{_escape(note)}</p>' if note else ""
        prev = prev_by_date.get(point["date"])
        boundary = _week_boundary(point, drawer)
        rows = []
        if prev is not None and not boundary and point.get(change) is not None and raw_val is not None:
            wow_pnl = Decimal(str(point.get("wowPnlCny") or 0))
            stocks_pnl_chg = Decimal(str(point.get("stocksPnlCny") or 0)) - Decimal(str(prev.get("stocksPnlCny") or 0))
            funds_pnl_chg = wow_pnl - stocks_pnl_chg
            if drawer == 1:
                wow_nw = Decimal(str(point["wowNetWorthCny"]))
                prop_chg = Decimal(str(point["propertyCny"])) - Decimal(str(prev["propertyCny"]))
                debt_impact = -(Decimal(str(point["debtCny"])) - Decimal(str(prev["debtCny"])))
                cash_other = wow_nw - wow_pnl - prop_chg - debt_impact
                rows.append(_dline("投资盈亏", _money(wow_pnl, 2, signed=True), cls=_pnl(wow_pnl)))
                if prop_chg:
                    rows.append(_dline("房产估值变动", _money(prop_chg, 2, signed=True)))
                if debt_impact:
                    d_label = "负债减少" if debt_impact > 0 else "新增负债"
                    d_sub = "贷款本金归还，负债余额下降（对应还款支出见现金项）" if debt_impact > 0 else "负债余额增加"
                    rows.append(_dline(d_label, _money(debt_impact, 2, signed=True), sub=d_sub))
                gaps = point.get("pendingGaps") or []
                if cash_other or gaps:
                    if gaps:
                        short_names = []
                        for g in gaps:
                            t = (g.get("target") or g.get("account") or "").split("（")[0].split("(")[0].strip()
                            if t and t not in short_names:
                                short_names.append(t)
                        shown = "、".join(short_names[:2]) + (f" 等 {len(short_names)} 项" if len(short_names) > 2 else "")
                        gap_badge = f'<span class="wk-gap-tag">{len(gaps)} 项余额待核对</span>'
                        gap_sub = f"{shown}尚未更新，补录后自动校准" if shown else "部分活期或在途余额尚未更新，补录后自动校准"
                    else:
                        gap_badge = ""
                        gap_sub = "外币汇兑、活期变动与核验校准"
                    rows.append(_dline(
                        "现金、汇率与其他", _money(cash_other, 2, signed=True),
                        sub=gap_sub, badge=gap_badge,
                    ))
            elif drawer == 2:
                wow_inv = Decimal(str(point["wowInvestCny"]))
                net_flow = wow_inv - wow_pnl
                pnl_sub_parts = []
                if stocks_pnl_chg:
                    pnl_sub_parts.append(f"股票 {_wan_short(stocks_pnl_chg, signed=True)}")
                if funds_pnl_chg:
                    pnl_sub_parts.append(f"基金理财 {_wan_short(funds_pnl_chg, signed=True)}")
                rows.append(_dline(
                    "市场盈亏", _money(wow_pnl, 2, signed=True),
                    sub=" · ".join(pnl_sub_parts), cls=_pnl(wow_pnl),
                ))
                rows.append(_dline(
                    "资金调拨与汇兑", _money(net_flow, 2, signed=True),
                    sub="含货基转入转出、分红转现金与汇率折算",
                ))
            else:
                top_names = [
                    r["name"].split(" (")[0].split("（")[0]
                    for r in sorted(facts.get("securities", ()), key=lambda x: -abs(x.get("pnlDelta") or 0))
                    if r.get("pnlDelta")
                ][:3]
                stock_sub = f'主要：{"、".join(top_names)}' if top_names else ""
                rows.append(_dline("股票盈亏", _money(stocks_pnl_chg, 2, signed=True), sub=stock_sub, cls=_pnl(stocks_pnl_chg)))
                rows.append(_dline("基金理财盈亏", _money(funds_pnl_chg, 2, signed=True), cls=_pnl(funds_pnl_chg)))
        elif prev is None:
            rows.append(_dline("基期起点", "首周记录，次周起显示周度变动拆解"))
        return head, explanation + "".join(rows) + _week_drivers(point, drawer, collapsed=True)

    cuts = [_week_boundary(p, drawer) for p in pts]
    provisional = [bool(drawer == 1 and p.get("pendingGaps")) for p in pts]
    chart = weekly_chart.chart(pts, series, title, drawer, cuts, reading, provisional=provisional)
    headers = ["截至日", *(name for _, name, _ in series), "本周变动"]
    rows = []
    for point in reversed(pts):
        values = [_money(point[key], 2, signed=pnl) for key, _, _ in series]
        row = [_escape(point["date"]), *values, delta(point)]
        if drawer == 1:
            financial_delta = delta(point, "wowFinancialCny")
            if point.get("anomaly"):
                financial_delta += '<br><span class="badge badge-danger">异常波动</span>'
            row.append(financial_delta)
        row.append(_escape(_week_context(point, drawer)) or "—")
        rows.append(row)
    if drawer == 1:
        headers.append("金融周环比")
    headers.append("数据说明")
    return (
        f'<div class="weekly-trends only-all">{chart}'
        f'<details class="ledger-expand"><summary>逐周明细表 · {len(rows)} 周</summary>'
        + _table(headers, rows) + '</details></div>'
    )


def _household(payload, scopes, slug_map):
    ov = payload.get("ownerViews") or {}
    asset_rows = [r for r in payload["householdAccounts"] if r.get("basis") != "负债"]
    debt_rows = [r for r in payload["householdAccounts"] if r.get("basis") == "负债"]

    summary_blocks = []
    for sc, sn, _, slug in scopes:
        m = ov.get(sc) or {}
        label_prefix = "家庭" if sc == "all" else sn
        cards_html = "".join((
            f'<div class="perf-kpi"><p class="perf-kpi-label">{_escape(label_prefix)}净资产</p>'
            f'<p class="perf-kpi-val">{_money(m.get("netWorthCny"))}</p>'
            f'<p class="kpi-foot">金融 {_money(m.get("financialCny"))} + 房产净值 {_money(m.get("homeEquityCny"))}</p></div>',
            f'<div class="perf-kpi"><p class="perf-kpi-label">{_escape(label_prefix)}总资产（含未扣贷房产）</p>'
            f'<p class="perf-kpi-val">{_money(m.get("grossCny"))}</p>'
            f'<p class="kpi-foot">金融资产 {_money(m.get("financialCny"))} + 房产估值 {_money(m.get("propertyCny"))}</p></div>',
            f'<div class="perf-kpi"><p class="perf-kpi-label">{_escape(label_prefix)}总负债</p>'
            f'<p class="perf-kpi-val">{_money(m.get("debtCny"))}</p>'
            f'<p class="kpi-foot">共 {m.get("debtCount", 0)} 项 · 资产负债率 {m.get("debtRatioPct", 0):.1f}%</p></div>',
        ))
        summary_blocks.append(f'<div class="perf-kpis only-{slug}">{cards_html}</div>')

    def _acct_table(rows_list, basis_header):
        data = (
            (row, _plain_cells(row["account"], row["basis"])
             + [(_money(row["amount_cny"], 2), row["amount_cny"])] + _plain_cells(row["note"]))
            for row in rows_list
        )
        return _record_table(
            (("账户", "text"), (basis_header, "text"), ("折合人民币", "number"), ("说明", "text")),
            data,
            fields=("owner",),
            slug_map=slug_map,
        )

    debt_section = ""
    if debt_rows:
        debt_summary = "".join(
            f'<span class="only-{slug}">展开{_escape("家庭" if sc == "all" else sn)}负债明细（共 {(ov.get(sc) or {}).get("debtCount", 0)} 项 · 合计 {_money((ov.get(sc) or {}).get("debtCny"), 2)}）</span>'
            for sc, sn, _, slug in scopes
        )
        debt_section = f'<details class="ledger-expand"><summary>{debt_summary}</summary>' + _acct_table(debt_rows, "负债口径") + "</details>"
    asset_summary = "".join(
        f'<span class="only-{slug}">展开{_escape("家庭" if sc == "all" else sn)}资产分账户明细（共 {(ov.get(sc) or {}).get("assetCount", 0)} 项 · 合计 {_money((ov.get(sc) or {}).get("grossCny"), 2)}）</span>'
        for sc, sn, _, slug in scopes
    )
    asset_section = f'<details class="ledger-expand"><summary>{asset_summary}</summary>' + _acct_table(asset_rows, "资产口径") + "</details>"

    items = (
        (row, _plain_cells(row["account"], row["date"], row["typeLabel"])
         + [(f'{_escape(row["amount"])} {_escape(row["currency"])}', row["amount"]),
            (_money(row["amountCny"], 2), row["amountCny"]),
            (_badge(row["verification"], row["verified"]), row["verification"])]
         + _plain_cells(row["note"], row["source"]))
        for row in payload["snapshotItems"]
    )
    snapshots_table = _record_table(
        (("账户", "text"), ("快照日", "text"), ("项目", "text"), ("原币金额", "number"),
         ("折合人民币", "number"), ("核验状态", "text"), ("说明", "text"), ("来源", "text")), items,
    )
    return _block("家庭资产负债表",
                  "".join(summary_blocks)
                  + debt_section
                  + asset_section
                  + f'<details class="ledger-expand"><summary>展开全部原始快照明细（共 {len(payload["snapshotItems"])} 条）</summary>'
                  + snapshots_table + "</details>",
                  tip=" ".join(payload["householdCoverage"]))


def _policies_block(payload, report_prefix, slug_map):
    coverage = "".join(
        f'<li><strong>{_escape(member)}</strong>{_badge(f"生效 {count} 张" if count else "待补保单", count)}</li>'
        for member, count in payload["policyCoverage"]
    )
    policy_alerts = [
        item for item in (payload.get("freshness") or {}).get("items", ())
        if item["category"] == "保险保障" and item["status"] in {"已过期", "待更新", "缺失"}
    ]
    alert_html = ""
    if policy_alerts:
        lis = "".join(
            f'<li><span class="badge {"badge-danger" if it["status"] == "已过期" else "badge-warn"}">{_escape(it["status"])}</span> '
            f'{_escape(it["detail"])}</li>'
            for it in policy_alerts
        )
        alert_html = (
            f'<div class="policy-alert-box"><strong>续保与保障提醒（{len(policy_alerts)} 项）</strong>'
            f'<ul>{lis}</ul></div>'
        )
    rows = (
        (row, _plain_cells(row["member"], row["category"], row["product"], row["coverage"])
         + [(_text(f'{row["annual_premium"]} {row["currency"]}' if row["annual_premium"] else ""),
             row["annual_premium"])]
         + _plain_cells(row["renewal_date"])
         + [(_badge(row["status"], row["status"] == "生效"), row["status"])]
         + _plain_cells(row["gap"], row["source"])
         + [(_record_link("详情", row["detailPath"], report_prefix) if row["detailPath"] else "—", row["detailPath"])])
        for row in payload["policies"]
    )
    headers = (("被保人", "text"), ("险种", "text"), ("产品", "text"), ("保障摘要", "text"),
               ("年化保费", "number"), ("续保日", "text"), ("状态", "text"), ("保障缺口 / 备注", "text"),
               ("来源", "text"), ("保单详情", "text"))
    active_count = sum(1 for row in payload["policies"] if row["status"] == "生效")
    total_prem = sum((decimal(row["annual_premium"]) for row in payload["policies"]
                      if row["status"] == "生效" and row.get("annual_premium") and row.get("currency") == "CNY"), ZERO)
    meta = f'生效 {active_count} 张 · 年保费 {_money(float(total_prem), 0)}' if active_count else ""
    cov_strip = f'<ul class="coverage-strip">{coverage}</ul>' if coverage else ""
    return _block(
        "家庭保单",
        alert_html + cov_strip + _record_table(headers, rows, fields=("owner",), slug_map=slug_map),
        meta=meta,
    )


def _monthly_expenses_block(payload):
    rows = (
        (row, _plain_cells(row["month"], row["count"])
         + [(_money(row[key], 2, signed=key == "netCny") if row["count"] > row["missing"] else "—",
             row[key] if row["count"] > row["missing"] else None)
            for key in ("incomeCny", "expenseCny", "netCny")]
         + [(f'{row["rate"]:.1f}%' if row["rate"] is not None else "—", row["rate"])]
         + _plain_cells(row["missing"]))
        for row in payload["monthlyExpenses"]
    )
    headers = (("月份", "text"), ("笔数", "number"), ("折合收入", "number"), ("折合支出", "number"),
               ("折合结余", "number"), ("储蓄率", "number"), ("缺汇率笔数", "number"))
    return _block("月度收支汇总", _record_table(headers, rows))


def _expense_note_display(row):
    note = (row.get("note") or "").strip()
    ccy = (row.get("currency") or "CNY").upper()
    if ccy != "CNY":
        orig = f'{row["amount"]} {ccy}'
        note = f'{note}（原币 {orig}）' if note else f'原币 {orig}'
    return note or "—"


def _expense_table_html(expenses, *, filters=(), fields=()):
    headers = (("日期", "text"), ("类型", "text"), ("分类", "text"),
               ("金额", "number"), ("账户", "text"), ("事项说明", "text"))

    def make_cells(row):
        cat = " / ".join(filter(None, (row["category"], row["subcategory"])))
        amt_str = _money(row["amountCny"], 2) if row["amountCny"] is not None else f'{row["amount"]} {row["currency"]}（缺汇率）'
        note = _expense_note_display(row)
        note_html = f'<span class="note-clip" title="{_escape(note)}">{_escape(note)}</span>'
        return (
            _plain_cells(row["date"], row["typeLabel"], cat)
            + [(amt_str, row["amountCny"])]
            + _plain_cells(row["account"])
            + [(note_html, note)]
        )

    rows = ((row, make_cells(row)) for row in expenses)
    return f'<div class="exp-table-clean">{_record_table(headers, rows, fields=fields, filters=filters)}</div>'


def _expense_ledger_block(payload):
    period = payload["period"]
    categories = "".join(_list_item(
        _escape(f'{row["type"]} · {row["category"]}'), "", _money(row["amountCny"], 2)
    ) for row in payload["expenseCategories"])
    missing = payload["kpis"]["missingExpenses"]
    missing_note = _notice(f'{len(missing)} 笔缺汇率，未计入折算合计。') if missing else ""
    expenses = payload["expenseRows"]
    filters = _ledger_filters(expenses)
    return _block(
        "收支明细",
        f'<h3>{"本期" if period else "当月"}收支分类</h3><div id="expense-box">'
        + (categories or _notice("暂无已折算收支")) + missing_note + "</div>"
        + '<h3>逐笔收支</h3>' + _expense_table_html(expenses, fields=("month", "account"), filters=filters),
    )


def _period_archives_block(payload, report_prefix):
    body = "".join(
        f'<li><a href="{_escape(report_prefix + quote(path, safe="/"))}">{_escape(key)} {title}</a></li>'
        for key, title, path in payload.get("periodArchives", ())
    )
    return _block("历史结单", f'<ul class="archive-links">{body}</ul>' if body else _notice("暂无历史结单"))


def _ledger_filters(rows):
    return (
        ("month", "月份", sorted({row["month"] for row in rows}, reverse=True)),
        ("account", "账户", sorted({row["account"] for row in rows})),
    )


def _full_ledgers_block(payload, report_prefix):
    trades = [row | {"month": row["date"][:7]} for row in payload["allTrades"]]
    flows = [row | {"month": row["date"][:7]} for row in payload["allFlows"]]
    trade_headers = (
        ("日期", "text"), ("账户", "text"), ("市场", "text"), ("标的", "text"), ("方向", "text"),
        ("数量", "number"), ("成交价", "number"), ("费用", "number"), ("核验状态", "text"),
        ("关联决策", "text"), ("备注", "text"),
    )
    flow_headers = (
        ("日期", "text"), ("账户", "text"), ("业务类型", "text"), ("关联标的", "text"), ("原币金额", "number"),
        ("核验状态", "text"), ("摘要说明", "text"),
    )

    def trade_cells(row):
        asset = f'{row["name"]} · {row["code"]}' if row["name"] != row["code"] else row["code"]
        return (
            _plain_cells(row["date"], row["account"], row["market"], asset, row["side"], row["quantity"])
            + [(_escape(f'{row["price"]} {row["currency"]}'), row["price"]),
               (_escape(f'{row["fee"]} {row["currency"]}') if row["fee"] else "待核", row["fee"]),
               (_badge(row["verification"], row["verified"]), row["verification"]),
               (_record_link(row["plan"], row["planPath"], report_prefix), row["plan"])]
            + _plain_cells(row["note"])
        )

    def flow_cells(row):
        return (
            _plain_cells(row["date"], row["account"], row["type"], row["asset"])
            + [(_escape(f'{row["amount"]} {row["currency"]}'), row["amount"]),
               (_badge(row["verification"], row["verified"]), row["verification"])]
            + _plain_cells(row["note"])
        )

    sections = []
    for label, headers, rows, cell_fn in (
        ("证券成交", trade_headers, trades, trade_cells),
        ("资金流水", flow_headers, flows, flow_cells),
    ):
        records = [(row, cell_fn(row)) for row in rows]
        if payload["period"]:
            sections.append(f'<h3>{label}</h3>' + _record_table(headers, records))
        else:
            sections.append(
                f'<h3>近期{label}</h3>' + _record_table(headers, records[:15])
                + f'<details class="ledger-expand"><summary>展开全部{label}（共 {len(rows)} 笔）</summary>'
                + _record_table(headers, records, fields=("month", "account"), filters=_ledger_filters(rows))
                + "</details>"
            )
    return _block("本期成交流水" if payload["period"] else "证券流水台账",
                  "".join(sections))


def _event_block(payload):
    rows = []
    for r in payload["corporateEvents"]:
        payout = r["event_type"] == "DIVIDEND"
        cells = [r["name"] + " · " + r["code"], r["account"], LABELS[r["status"]],
                 "分红" if payout else "拆股", r["ex_date"] or "待定", r["shares"],
                 r["per_share"] + (" " + r["currency"] if payout else " 倍"),
                 r["gross_amount"] + " " + r["currency"] if payout else "—",
                 r["net_estimate"] + " " + r["currency"] if payout else "—"]
        rows.append([_escape(cell) for cell in cells])
    return _block("分红跟踪", _table(("标的", "账户", "状态", "类型", "除息日", "权益股数",
                                         "每股派息 / 比例", "预计税前", "预计实收"), rows))


def _audit_block(payload):
    audit_data = payload.get("audit")
    if not audit_data:
        if not payload["cashBalances"]:
            return ""
        return _block("历史已识别流水净变动", _notice("各账户按原币累计。期初余额、未覆盖流水与融资待补。")
                      + _table(("账户", "币种", "累计现金变动"), (
                          (_escape(account), _escape(ccy), _escape(_money(value, 2, "")))
                          for account, ccy, value in payload["cashBalances"]
                      )))
    accounts = audit_data.get("账户资金守恒", [])
    transfers = audit_data.get("跨账户划转互验", [])
    candidates = audit_data.get("未配对疑似划转", [])
    totals = audit_data.get("去重净投入汇总", {})

    ok_count = sum(1 for r in accounts if r["status"] == "已平账")
    net_cny = totals.get("去重累计净投入_CNY")
    net_cny_str = _money(float(net_cny), 2) if net_cny is not None else "待补汇率"
    summary = (
        f'账户内现金守恒 {ok_count}/{len(accounts)} 项平账（公式：入金 - 出金 + 换汇 + 卖股 - 买股 + 分红/利息 - 税费 == 实盘快照）；'
        f'跨账户划转 {len(transfers)} 组（剔除内部划转后，全家庭去重累计外部净投入 {net_cny_str}，疑似未配对 {len(candidates)} 组）。'
    )

    cons_rows = []
    for row in accounts:
        mode_lbl = "自由现金（含货基申赎）" if row["mode"] == "free_cash" else "总现金（含货基）"
        diff_val = decimal(row["diff"])
        is_ok = row["status"] == "已平账"
        badge = f'<span class="badge {"badge-ok" if is_ok else "badge-warn"}">{_escape(row["status"])}</span>'
        note = "—"
        if not is_ok and row["ambiguous_count"]:
            amb_net = decimal(row["ambiguous_net"])
            if_incl = decimal(row["diff_if_ambiguous_included"])
            note = f'待归类 {row["ambiguous_count"]} 笔（净额 {amb_net:+,.2f}；计入后残差 {if_incl:+,.2f}）'
        elif is_ok and row.get("snapshot_mmf") is not None and row["mode"] == "free_cash":
            note = f'另持货基 {decimal(row["snapshot_mmf"]):,.2f} {row["currency"]}'
        cons_rows.append((
            f'<strong>{_escape(row.get("account", row["account_id"]))}</strong> · {_escape(row["currency"])}',
            _escape(mode_lbl),
            _escape(row["snapshot_date"]),
            _escape(f'{decimal(row["ledger_calc"]):,.2f}'),
            _escape(f'{decimal(row["snapshot_target"]):,.2f}'),
            f'<span class="{"" if is_ok else "warn-text"}">{diff_val:+,.2f}</span>',
            badge,
            f'<span class="asset-sub">{_escape(note)}</span>',
        ))

    xfer_rows = []
    for row in transfers:
        is_ok = row["status"] in PAIRED
        badge = f'<span class="badge {"badge-ok" if is_ok else "badge-warn"}">{_escape(row["status"])}</span>'
        legs_desc = " / ".join(
            f'{leg["date"]} {leg.get("account", leg["account_id"])} {decimal(leg["amount"]):+,.2f} {leg["currency"]}'
            for leg in row["legs"]
        )
        net_desc = " · ".join(f'{ccy} {decimal(amt):+,.2f}' for ccy, amt in row["net_by_currency"].items())
        xfer_rows.append((
            f'<strong>{_escape(row["group_id"])}</strong>',
            _escape(legs_desc),
            _escape(net_desc),
            badge,
        ))
    for c in candidates:
        xfer_rows.append((
            '<span class="warn-text">未配对候选</span>',
            _escape(f'{c["outflow_date"]} {c.get("outflow_label", c["outflow_account"])} → {c["inflow_date"]} {c.get("inflow_label", c["inflow_account"])} {decimal(c["amount"]):,.2f} {c["currency"]}'),
            f'间隔 {c["days_apart"]} 天',
            '<span class="badge badge-warn">疑似未配对划转</span>',
        ))

    return _block(
        "资金对账",
        _notice(summary)
        + '<h3 class="sub-head">账户内现金守恒校验</h3>'
        + _table(("账户与币种", "比对口径", "快照日", "账本推算", "实盘快照", "差额", "状态", "备注"), cons_rows)
        + '<h3 class="sub-head">跨账户资金划转配对校验</h3>'
        + _table(("划转组", "双向流水明细", "同币轧差", "状态"), xfer_rows),
    )


def _plans_block(payload, report_prefix):
    plans = []
    for p in payload["plans"]:
        status_cls = "badge-warn" if p["statusCode"] == "draft" else (
            "badge-info" if not p["isClosed"] else ""
        )
        status_html = (
            f'<span class="badge {status_cls}">{_escape(p["status"])}</span>'
            if status_cls else f'<span class="status-text">{_escape(p["status"])}</span>'
        )
        plans.append(_list_item(
            f'<strong>{_record_link(p["title"], p["path"], report_prefix)}</strong>',
            _escape(f'{p["date"]} · {p["market"]} · {p["tickers"]}'),
            status_html,
            _escape(p["direction"]),
        ))
    return _block("投资决策台账", "".join(plans) or _notice("暂无决策卡"))


def _self_check_block(payload):
    r = payload["reconciliation"]
    audit_data = payload.get("audit") or {}
    anomalies = audit_data.get("异常项") or {}
    audit_issues = (
        list(anomalies.get("统一审计") or ())
        + list(anomalies.get("账户资金守恒") or ())
        + list(anomalies.get("跨账户划转互验") or ())
        + list(anomalies.get("未配对疑似划转") or ())
    )
    has_gap_issue = r["gapsMatched"] < r["gapsTotal"] or r["pdfPending"] > 0
    has_issue = bool(audit_issues or has_gap_issue)

    accounts = audit_data.get("账户资金守恒") or []
    transfers = audit_data.get("跨账户划转互验") or []
    ok_acct = sum(1 for row in accounts if row["status"] == "已平账")
    ok_xfer = sum(1 for row in transfers if row["status"] in PAIRED)

    summary_text = (
        f'本地登记结单 {r["pdfTotal"]} 份（已核验 {r["pdfVerified"]} 份，待核 {r["pdfPending"]} 份）。'
        f'交易流水 {r["tradesTotal"]} 笔（官方结单核验 {r["tradesVerified"]} 笔）。'
        f'截图持仓对账 {r["gapsMatched"]}/{r["gapsTotal"]} 项一致。'
    )
    gaps = ((_escape(g["account"]), f'{_escape(g["name"])} · {_escape(g["code"])}', _escape(g["screenshot"]),
             _escape(g["ledger"]), "一致" if g["ok"] else f'<span class="warn-text">{_escape(g["diff"])}</span>',
             _escape(g["date"]))
            for g in r["gaps"])
    holdings_check = _block("持仓核验", _notice(summary_text) + _table(("账户", "标的", "截图股数", "流水股数", "差额", "截图日期"), gaps))

    inner = _audit_block(payload) + holdings_check
    if has_issue:
        issue_count = len(audit_issues) + (r["gapsTotal"] - r["gapsMatched"]) + r["pdfPending"]
        label = f'账务自检 · 发现 {issue_count} 项待核查（现金 {ok_acct}/{len(accounts)} · 划转 {ok_xfer}/{len(transfers)} · 持仓核验 {r["gapsMatched"]}/{r["gapsTotal"]}）'
        return f'<details class="ledger-expand" open><summary><span class="badge badge-warn">待核查</span> {_escape(label)}</summary>{inner}</details>'
    label = f'账务自检 · 全部已平账（现金 {ok_acct}/{len(accounts)} · 划转 {ok_xfer}/{len(transfers)} · 持仓核验 {r["gapsMatched"]}/{r["gapsTotal"]}）'
    return f'<details class="ledger-expand"><summary>{_escape(label)}</summary>{inner}</details>'


def _market_check(payload):
    checks = (payload.get("freshness") or {}).get("benchmarks", {})
    if not checks or all(check.get("usable") for check in checks.values()):
        return ""
    counts = defaultdict(int)
    rows = []
    for key, check in checks.items():
        if check.get("usable"):
            continue
        label, color = "暂停对比", "danger"
        counts[label] += 1
        parts = []
        if not check["usable"]:
            parts.append("应到 " + check["expected"])
        if check.get("primary_error"):
            parts.append("Yahoo " + check["primary_error"])
        if check.get("conflict"):
            parts.append(check["conflict"])
        if check.get("secondary_error"):
            parts.append("备源 " + check["secondary_error"])
        if check.get("retry_at"):
            parts.append("备源冷却至 " + check["retry_at"][:16].replace("T", " "))
        if check.get("backup_date"):
            parts.append("备源截至 " + check["backup_date"])
        comparison = check.get("comparison")
        if comparison:
            parts.append(f'共同 {comparison["共同交易日"]} 日，最大偏差 {comparison["最大相对偏差_bp"]:.3f} bp')
        for field, name in (("checked_at", "检查"), ("last_success", "上次更新"), ("last_verified", "上次核对通过")):
            if check.get(field) and (field == "checked_at" or check[field] != check["checked_at"]):
                parts.append(name + " " + check[field][:16].replace("T", " "))
        text = " · ".join(parts) or "尚无本机核对记录"
        name = BENCHMARKS[key][2] if key in {"CSI300", "HSI", "HSTECH"} else key
        rows.append(f'<div class="quote-check"><div><strong>{_escape(name)}</strong>'
                    f'<time>{_escape(check["latest_date"] or "缺报价")}</time>'
                    f'<span class="badge badge-{color}">{label}</span></div><p>{_escape(text)}</p></div>')
    summary = "".join(f'<span class="badge badge-{color}">{counts[label]} 项{label}</span>'
                      for label, color in (("暂停对比", "danger"), ("单源", "warn"), ("双源已核对", "ok"))
                      if counts[label])
    return ('<details class="market-check" id="market-health"><summary>宽基行情' + summary +
            '</summary>' + "".join(rows) + '</details>')


def _shorten_reason(text, limit=36):
    cleaned = re.sub(r"（[^）]*）|\([^)]*\)", "", str(text or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip("，。；· ")
    first = cleaned.split("；")[0].strip("，。；· ")
    if len(first) <= limit:
        return first
    cut = first[:limit]
    for sep in ("，", "、", " "):
        idx = cut.rfind(sep)
        if idx >= limit // 2:
            return cut[:idx].rstrip("，、 ") + "…"
    return cut.rstrip("，、 ") + "…"


def _format_attention_item(kind, text, acct_labels, *, issue=None):
    """Map an audit issue or signal string to (rank, action, why, pill, pill_cls, bucket)."""
    if issue is not None:
        code = issue.get("code") or ""
        msg = issue.get("message") or ""
        if code == "A01":
            m = re.match(r"^(\S+)\s+最近变动\s+(\d{4}-\d{2}-\d{2})\s+未被净值快照覆盖（(\d{4}-\d{2}-\d{2})）", msg)
            if m:
                acct_id, chg_day, snap_day = m.groups()
                acct_name = acct_labels.get(acct_id, acct_id)
                return (
                    0,
                    f"拍一张{acct_name}最新资产截图",
                    f"{chg_day[5:]} 有变动，上次快照停在 {snap_day[5:]}",
                    "优先", "pill-hi", "账户余额",
                )
        for aid, alabel in acct_labels.items():
            if aid in msg:
                msg = msg.replace(aid, alabel)
        return (0, f"核对账务异常（{code}）" if code else "核对账务异常", _shorten_reason(msg, 44), "优先", "pill-hi", "账务核对")

    if kind == "口径待补录":
        m = re.match(r"^\[[^\]]+\]\s*([^·]+)·\s*([^：]+)：(.+)$", text)
        if m:
            acct_txt, target_raw, rest = (s.strip() for s in m.groups())
            due_m = re.search(r"·\s*截止\s+(\d{4}-\d{2}-\d{2})(（已到期）)?", rest)
            due_day = due_m.group(1) if due_m else ""
            overdue = bool(due_m and due_m.group(2))
            has_close_hint = "检测到" in rest and "新快照" in rest
            reason = re.split(r"\s*·\s*(?:截止|检测到)", rest)[0].strip()
            short_target = target_raw.split("（")[0].split("(")[0].strip()
            if "缴存" in short_target:
                act = f"完成{short_target.split('与')[0]}并更新余额"
            elif any(k in short_target for k in ("更新", "补录", "核对")):
                act = short_target
            elif any(short_target.endswith(sfx) for sfx in ("余额", "快照", "净值")):
                act = f"更新{short_target}"
            else:
                act = f"更新{short_target}余额"
            why = "已有新快照，核对后即可销号" if has_close_hint else _shorten_reason(reason, 36)
            if overdue:
                pill, pcls, rank = "已到期", "pill-hi", 0
            elif due_day:
                pill, pcls, rank = f"{due_day[5:]} 前", "pill-md", 1
            else:
                pill, pcls, rank = "待更新", "pill-md", 1
            return (rank, act, why, pill, pcls, "账户余额")
        if "跨户双计" in text or "外部入金" in text:
            return (0, "核查大额入金是否存在跨户双计", _shorten_reason(text, 44), "优先", "pill-hi", "账务核对")
        return (1, "补录账户口径记录", _shorten_reason(text, 44), "待更新", "pill-md", "账户余额")

    if kind == "数据新鲜度":
        parts = [p.strip() for p in text.split(" · ")]
        if len(parts) >= 3 and ("续保" in text or "保单" in text or "保障截止日" in text):
            member = parts[0]
            prod = re.sub(r"（[^）]*）|\([^)]*\)", "", parts[1]).strip()
            tail = parts[-1]
            if "缺续保" in tail:
                return (2, f"补录{member}保单续保日期", f"{prod}缺续保日", "有空补", "pill-lo", "保单资料")
            if "已超过" in tail:
                dm = re.search(r"(\d{4}-\d{2}-\d{2})", tail)
                when = dm.group(1) if dm else ""
                return (0, f"核对{member}过期保单状态", f"{prod}已过截止日 {when}".strip(), "已过期", "pill-hi", "保单资料")
            if "到达续保" in tail:
                dm = re.search(r"(\d{4}-\d{2}-\d{2})", tail)
                pill = f"{dm.group(1)[5:]} 前" if dm else "待续保"
                return (1, f"确认{member}保单续保安排", f"{prod}临近到期", pill, "pill-md", "保单资料")
            return (2, f"核实{member}保单状态", prod, "有空补", "pill-lo", "保单资料")
        if "报价" in text or "汇率" in text:
            return (1, "刷新行情与汇率", _shorten_reason(text, 40), "待更新", "pill-md", "行情与结单")
        if "结单" in text:
            return (1, "补齐最新邮件结单", _shorten_reason(text, 40), "待更新", "pill-md", "行情与结单")
        return (1, "更新过期待核数据", _shorten_reason(text, 40), "待更新", "pill-md", "行情与结单")

    if kind == "资产周度异动":
        return (0, "核查本周资产异常波动", _shorten_reason(text, 44), "优先", "pill-hi", "账务核对")

    if "PDF 结单待核验" in text:
        return (1, "核验待处理 PDF 结单", _shorten_reason(text, 42), "待处理", "pill-md", "账务核对")
    if "iCloud 冲突" in text:
        return (0, "合并 iCloud 冲突文件", _shorten_reason(text, 42), "优先", "pill-hi", "账务核对")
    if "门禁违规" in text:
        return (1, "补齐成交对应的计划卡", _shorten_reason(text, 42), "待处理", "pill-md", "账务核对")
    return (1, "核对账务对账项", _shorten_reason(text, 44), "待处理", "pill-md", "账务核对")


def _attention_banner(payload):
    acct_labels = dict(payload.get("accountLabels") or {})
    for row in payload.get("householdAccounts") or ():
        if row.get("account_id") and row.get("account"):
            acct_labels.setdefault(row["account_id"], row["account"])
    for row in (payload.get("audit") or {}).get("账户资金守恒") or ():
        if row.get("account_id") and row.get("account"):
            acct_labels.setdefault(row["account_id"], row["account"])

    actions = []
    seen_raw = set()
    audit_anomalies = (payload.get("audit") or {}).get("异常项") or {}
    for issue in audit_anomalies.get("统一审计") or ():
        msg = issue.get("message") or ""
        prefixed = f'{issue.get("severity", "")} {issue.get("code", "")} · {msg}'.strip()
        seen_raw.add(msg)
        seen_raw.add(prefixed)
        actions.append(_format_attention_item("统一审计", msg, acct_labels, issue=issue))

    separate = {row["detail"] for row in (payload.get("freshness") or {}).get("items", ())
                if row["category"] == "宽基行情"}
    for s in payload.get("signals") or ():
        msg = s["说明"]
        if msg in separate or msg in seen_raw:
            continue
        cat = s["类别"]
        # Passive broker dividend waits stay in the corporate-events section instead of the top action checklist.
        if cat in {"合规与对账待办", "口径待补录", "资产周度异动", "数据新鲜度"}:
            seen_raw.add(msg)
            actions.append(_format_attention_item(cat, msg, acct_labels))

    if not actions:
        if any(not c.get("usable") for c in (payload.get("freshness") or {}).get("benchmarks", {}).values()):
            return ""
        return '<p class="notice-line" id="signals-overview">账务已平账 · 数据均新鲜</p>'

    actions.sort(key=lambda it: it[0])
    has_danger = any(it[0] == 0 for it in actions)
    bucket_counts = defaultdict(int)
    for it in actions:
        bucket_counts[it[5]] += 1
    bucket_phrases = (
        ("账户余额", lambda n: f"更新 {n} 个账户余额"),
        ("账务核对", lambda n: f"核对 {n} 项账务"),
        ("保单资料", lambda n: f"补 {n} 份保单日期"),
        ("行情与结单", lambda n: f"更新 {n} 项行情/结单"),
    )
    summary_parts = [fmt(bucket_counts[k]) for k, fmt in bucket_phrases if bucket_counts.get(k)]
    head = f'需处理 {len(actions)} 项' + (f' · {"、".join(summary_parts)}' if summary_parts else "")
    rows_html = "".join(
        f'<div class="attn-item"><div class="attn-main">'
        f'<div class="attn-act">{_escape(act)}</div>'
        + (f'<div class="attn-why">{_escape(why)}</div>' if why else "")
        + f'</div><span class="attn-pill {pcls}">{_escape(pill)}</span></div>'
        for _, act, why, pill, pcls, _ in actions
    )
    cls = "attention-banner is-danger" if has_danger else "attention-banner"
    return (
        f'<details class="{cls}" id="signals-overview">'
        f'<summary><span class="attn-sum-text"><i class="attn-dot"></i>{_escape(head)}</span>'
        f'<span class="attn-chev">▸</span></summary>'
        f'<div class="attn-list">{rows_html}</div></details>'
    )


EXPENSE_CLEAN_CSS = """
.exp-table-clean th:nth-child(1),.exp-table-clean td:nth-child(1),
.exp-table-clean th:nth-child(2),.exp-table-clean td:nth-child(2),
.exp-table-clean th:nth-child(3),.exp-table-clean td:nth-child(3),
.exp-table-clean th:nth-child(4),.exp-table-clean td:nth-child(4),
.exp-table-clean th:nth-child(5),.exp-table-clean td:nth-child(5){white-space:nowrap}
.exp-table-clean th:nth-child(2),.exp-table-clean td:nth-child(2),
.exp-table-clean th:nth-child(3),.exp-table-clean td:nth-child(3),
.exp-table-clean th:nth-child(5),.exp-table-clean td:nth-child(5),
.exp-table-clean th:nth-child(6),.exp-table-clean td:nth-child(6){text-align:left}
.exp-table-clean td:nth-child(6){max-width:260px}
.exp-table-clean .note-clip{display:block;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.inv-table-clean th:nth-child(1),.inv-table-clean td:nth-child(1),
.inv-table-clean th:nth-child(2),.inv-table-clean td:nth-child(2),
.inv-table-clean th:nth-child(3),.inv-table-clean td:nth-child(3),
.inv-table-clean th:nth-child(4),.inv-table-clean td:nth-child(4),
.inv-table-clean th:nth-child(5),.inv-table-clean td:nth-child(5){white-space:nowrap}
.inv-table-clean th:nth-child(2),.inv-table-clean td:nth-child(2),
.inv-table-clean th:nth-child(3),.inv-table-clean td:nth-child(3),
.inv-table-clean th:nth-child(4),.inv-table-clean td:nth-child(4),
.inv-table-clean th:nth-child(6),.inv-table-clean td:nth-child(6){text-align:left}
.inv-table-clean td:last-child{max-width:240px}
.inv-table-clean .note-clip{display:block;max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
"""

PERIOD_STMT_CSS = EXPENSE_CLEAN_CSS + """
.stmt-nav-btn{display:inline-flex;align-items:center;gap:6px;padding:7px 13px;border-radius:999px;border:1px solid var(--line);background:var(--surface);color:var(--text);text-decoration:none;font-size:12.5px;font-weight:600;white-space:nowrap}
.stmt-nav-btn:hover{border-color:var(--accent-color);color:var(--accent-color)}
.ratio-list{display:flex;flex-direction:column;gap:12px}
.ratio-item{display:flex;flex-direction:column;gap:5px}
.ratio-top{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:13px}
.ratio-name{font-weight:600;color:var(--text)}
.ratio-val{font-variant-numeric:tabular-nums;font-size:12.5px;color:var(--text);font-weight:600}
.ratio-pct{color:var(--muted-text);font-size:12px;margin-left:6px;font-weight:500}
.ratio-track{height:7px;background:var(--surface-muted);border-radius:999px;overflow:hidden}
.ratio-fill{height:100%;border-radius:999px;background:var(--accent-color)}
.ratio-fill.inc{background:var(--chart-b)}
.sub-tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:2px}
.sub-tag{font-size:11.5px;color:var(--muted-text);background:var(--surface-muted);border:1px solid var(--line);border-radius:6px;padding:2px 7px}
.stmt-mini-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:12px}
.stmt-mini{background:var(--surface-muted);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.stmt-mini-k{font-size:11.5px;color:var(--muted-text);margin-bottom:4px}
.stmt-mini-v{font-size:16px;font-weight:700;color:var(--text)}
.stmt-mini-s{font-size:11.5px;color:var(--muted-text);margin-top:3px}
.stmt-mini-s a{color:var(--accent-color);text-decoration:none;font-weight:600}
"""


def _ratio_rows_html(items, total, *, fill_class=""):
    if not items or total <= 0:
        return ""
    out = []
    for name, amt, subs in items:
        pct = amt / total * 100
        sub_html = ""
        if subs:
            tags = "".join(
                f'<span class="sub-tag">{_escape(sub_name)} {_money(sub_amt, 2)} ({sub_amt / total * 100:.1f}%)</span>'
                for sub_name, sub_amt in subs
            )
            sub_html = f'<div class="sub-tags">{tags}</div>'
        out.append(
            f'<div class="ratio-item">'
            f'<div class="ratio-top"><span class="ratio-name">{_escape(name)}</span>'
            f'<span class="ratio-val">{_money(amt, 2)}<span class="ratio-pct">{pct:.1f}%</span></span></div>'
            f'<div class="ratio-track"><div class="ratio-fill {fill_class}" style="width:{min(pct, 100):.1f}%"></div></div>'
            f'{sub_html}</div>'
        )
    return '<div class="ratio-list">' + "".join(out) + "</div>"


def _render_period_statement_html(payload: dict, *, inline_thread: bool = False, report_prefix: str = "") -> str:
    period = payload["period"]
    through = payload["asOf"]
    title = f'{period[0]} {period[1]}财务结单'
    dates = f'{period[2]} 至 {through}'
    k = payload["kpis"]
    expenses = payload["expenseRows"]

    inc_by_source = defaultdict(float)
    exp_by_cat = defaultdict(float)
    exp_sub_by_cat = defaultdict(lambda: defaultdict(float))
    inc_count = exp_count = 0
    for row in expenses:
        amt = row.get("amountCny")
        if row["type"] == "income":
            inc_count += 1
            if amt is not None:
                label = row["category"] or "其他收入"
                inc_by_source[label] += float(amt)
        elif row["type"] == "expense":
            exp_count += 1
            if amt is not None:
                cat = row["category"] or "未分类"
                sub = row.get("subcategory") or ""
                exp_by_cat[cat] += float(amt)
                if sub:
                    exp_sub_by_cat[cat][sub] += float(amt)
    invest_inc_total = 0.0
    for item in payload.get("periodInvestIncome", ()):
        amt = float(item["amountCny"] or 0)
        if amt > 0:
            inc_by_source[item["source"]] += amt
            invest_inc_total += amt

    total_income = sum(inc_by_source.values())
    total_expense = sum(exp_by_cat.values())
    net_saving = total_income - total_expense
    saving_rate = (net_saving / total_income * 100) if total_income > 0 else None

    income_items = [(name, amt, []) for name, amt in sorted(inc_by_source.items(), key=lambda x: -x[1])]
    expense_items = [
        (cat, amt, sorted(exp_sub_by_cat[cat].items(), key=lambda x: -x[1]))
        for cat, amt in sorted(exp_by_cat.items(), key=lambda x: -x[1])
    ]

    inc_sub = f'日常 {inc_count} 笔' + (f' · 含投资分红/利息 {_money(invest_inc_total, 2)}' if invest_inc_total > 0 else '')
    exp_sub = f'共 {exp_count} 笔支出' if exp_count else '暂无登记收支'
    net_cls = _pnl(net_saving)
    net_sub = f'储蓄率 {saving_rate:.1f}%' if saving_rate is not None else ('暂无登记收支' if not expenses else '本期暂未登记收入')
    kpi_cards = "".join(
        f'<div class="kpi-box"><div class="kpi-label">{_escape(lbl)}</div>'
        f'<div class="kpi-val {cls}">{val}</div><div class="kpi-sub">{_escape(sub)}</div></div>'
        for lbl, val, cls, sub in (
            ("本期总收入", _money(total_income, 2), "", inc_sub),
            ("本期总支出", _money(total_expense, 2), "", exp_sub),
            ("本期净结余", _money(net_saving, 2, signed=True) if (expenses or invest_inc_total) else "待录入", net_cls, net_sub),
            ("期末家庭参考净资产", _money(k["householdTotalCny"]), "",
             f'在持证券 {_money(k["holdingsCny"])} · 本期成交 {payload["periodTradeCount"]} 笔'),
        )
    )

    missing = k["missingExpenses"]
    missing_note = _notice(f'{len(missing)} 笔收支缺汇率，未计入折算合计。') if missing else ""
    inc_panel = _block(
        "收入来源占比",
        _ratio_rows_html(income_items, total_income, fill_class="inc")
        or _notice("本期暂无已登记收入（含工资与分红/利息）。"),
    )
    exp_panel = _block(
        "支出分类占比",
        (_ratio_rows_html(expense_items, total_expense) or _notice("本期暂无登记收支。")) + missing_note,
    )

    filters = (("account", "账户", sorted({row["account"] for row in expenses})),) if expenses else ()
    expense_table = _block(
        "本期收支明细",
        _expense_table_html(expenses, fields=("account",), filters=filters) if expenses else _notice("本期暂无登记收支。"),
    )

    main_href = _escape(report_prefix + quote(payload.get("homeName", "财务看板.html"), safe="/"))
    flows_count = len(payload["allFlows"])
    trades_count = payload["periodTradeCount"]
    invest_summary = (
        f'<div class="stmt-mini-grid">'
        f'<div class="stmt-mini"><div class="stmt-mini-k">期末证券总市值</div>'
        f'<div class="stmt-mini-v">{_money(k["holdingsCny"])}</div>'
        f'<div class="stmt-mini-s">在持 {k["activeCount"]} 只 · <a href="{main_href}">看持仓与历史业绩 →</a></div></div>'
        f'<div class="stmt-mini"><div class="stmt-mini-k">本期证券成交</div>'
        f'<div class="stmt-mini-v">{trades_count} 笔</div>'
        f'<div class="stmt-mini-s">仅统计 {dates} 内成交</div></div>'
        f'<div class="stmt-mini"><div class="stmt-mini-k">本期资金流水</div>'
        f'<div class="stmt-mini-v">{flows_count} 笔</div>'
        f'<div class="stmt-mini-s">含出入金、换汇、分红与费用</div></div>'
        f'</div>'
    )

    parts = [invest_summary]
    if trades_count:
        t_headers = (("日期", "text"), ("账户", "text"), ("方向", "text"),
                     ("标的", "text"), ("数量 × 均价", "number"), ("备注", "text"))
        t_records = []
        for row in payload["allTrades"]:
            asset = f'{row["name"]} · {row["code"]}' if row["name"] != row["code"] else row["code"]
            fill = f'{row["quantity"]} × {row["price"]} {row["currency"]}'
            note = (row.get("note") or "").strip() or "—"
            note_html = f'<span class="note-clip" title="{_escape(note)}">{_escape(note)}</span>'
            cells = (
                _plain_cells(row["date"], row["account"], row["side"], asset)
                + [(_escape(fill), row["price"])]
                + [(note_html, note)]
            )
            t_records.append((row, cells))
        parts.append('<h3>本期证券成交</h3><div class="inv-table-clean">' + _record_table(t_headers, t_records) + '</div>')
    if flows_count:
        f_headers = (("日期", "text"), ("账户", "text"), ("类型", "text"), ("金额", "number"), ("说明", "text"))
        f_records = []
        for row in payload["allFlows"]:
            note = " · ".join(filter(None, (row.get("asset"), row.get("note")))) or "—"
            note_html = f'<span class="note-clip" title="{_escape(note)}">{_escape(note)}</span>'
            cells = (
                _plain_cells(row["date"], row["account"], row["type"])
                + [(_escape(f'{row["amount"]} {row["currency"]}'), row["amount"])]
                + [(note_html, note)]
            )
            f_records.append((row, cells))
        parts.append('<h3>本期资金流水</h3><div class="inv-table-clean">' + _record_table(f_headers, f_records) + '</div>')
    invest_block = _block("本期投资变动", "".join(parts))

    p_start = period[2]
    period_events = [
        r for r in payload["corporateEvents"]
        if r["status"] != "reconciled"
        or (r.get("ex_date") and p_start <= r["ex_date"] <= through)
        or (r.get("pay_date") and p_start <= r["pay_date"] <= through)
    ]
    e_rows = []
    for r in period_events:
        payout = r["event_type"] == "DIVIDEND"
        e_rows.append([_escape(cell) for cell in (
            f'{r["name"]} · {r["code"]}',
            r["account"],
            LABELS[r["status"]],
            r["ex_date"] or "待定",
            r["per_share"] + (" " + r["currency"] if payout else " 倍"),
            (r["net_estimate"] + " " + r["currency"]) if payout else "—",
        )])
    events_block = _block(
        "分红跟踪",
        _table(("标的", "账户", "状态", "除息日", "每股派息", "预计实收"), e_rows),
    )

    body_class = "inline-thread" if inline_thread else "standalone"
    return f'''<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{_escape(title)}</title>
<style>{DASHBOARD_CSS}{PERIOD_STMT_CSS}</style>
</head>
<body class="{body_class}">
<main class="shell">
  <header class="masthead">
    <div class="masthead-title"><h1>{_escape(title)}</h1><p class="masthead-sub">{_escape(dates)} · 人民币基准</p></div>
    <div class="toolbar"><a class="stmt-nav-btn" href="{main_href}">← 全景财务看板</a></div>
  </header>
  <section class="kpi-strip" id="kpi-strip" aria-label="本期核心汇总">{kpi_cards}</section>
  <div class="split-two">{inc_panel}{exp_panel}</div>
  {expense_table}
  {invest_block}
  {events_block}
</main>
{DASHBOARD_SCRIPT}
</body>
</html>
'''


def _copy_prompt(text, label="复制给 Agent"):
    prompt = _escape(text)
    return (f'<button type="button" hidden class="copy-prompt" data-copy="{prompt}" aria-live="polite">{label}</button>'
            f'<noscript><details class="manual-prompt"><summary>查看指令</summary>{prompt}</details></noscript>')


def _empty_module(title, description, prompt):
    return (f'<div class="panel-block module-empty"><div><h2>{title}<small>待点亮</small></h2>'
            f'<p>{description}</p></div>{_copy_prompt(prompt)}</div>')


def _asset_gaps(payload):
    modules = (
        ("hasCash", "现金/银行卡", "汇总可用余额", "帮我把现金和银行卡余额录进 Open WealthOS"),
        ("hasProvident", "住房公积金", "跟踪账户余额", "帮我把住房公积金余额录进 Open WealthOS"),
        ("hasProperty", "房产与房贷", "了解住房净值", "帮我录入房产估值和房贷剩余本金，更新家庭资产负债表"),
        ("hasSecurities", "证券/基金投资", "合并账户持仓", "帮我把证券和基金持仓纳入家庭资产负债表"),
    )
    rows = "".join(
        f'<li class="asset-gap"><span>{name}<small>{why}</small></span>{_copy_prompt(prompt, "复制指令")}</li>'
        for key, name, why, prompt in modules if not payload[key]
    )
    return _block("可继续完善的家庭资产版图", f'<ul class="asset-gaps">{rows}</ul>') if rows else ""


def _analyses(payload):
    notes = []
    for item in payload.get("analyses", [])[:5]:
        body = item["body"].strip()
        meta = " · ".join(filter(None, (item["created"][:10], item["category"], item["summary"] if body else "")))
        notes.append(
            f'<details class="home-note"><summary>{_escape(item["title"])}<small>{_escape(meta)}</small></summary>'
            f'<article>{_escape(body or item["summary"])}</article></details>'
        )
    return _block("最近专题分析", "".join(notes)) if notes else ""


def _holdings_panel(payload, scopes, slug_map, caution):
    k = payload["kpis"]
    ov = payload["ownerViews"]
    stock_owners = [sc for sc, _, _, _ in scopes if sc != "all" and (ov[sc]["stocksCny"] or 0) > 0]
    owner = f' data-owner="{slug_map[stock_owners[0]]}"' if len(stock_owners) == 1 else ""
    panel = _allocation(payload, scopes) if payload["householdAllocation"] or payload["markets"] else ""
    if not payload["hasSecurities"]:
        panel += _empty_module("证券与基金持仓", "汇总股票/ETF、场外基金、银行理财与黄金积存，查看配置与盈亏。",
                               "帮我把券商或基金持仓截图导进 Open WealthOS")
    if payload["activeHoldings"] or payload["accountHoldings"] or payload["closedHoldings"]:
        holdings = "".join(_holding_views(payload[key], scope) for key, scope in (
            ("activeHoldings", "active"), ("accountHoldings", "account"), ("closedHoldings", "closed")
        ))
        snapshot_only = payload["accountHoldings"] and not k["activeCount"]
        active_label = "按成交" if snapshot_only else f'在持 ({k["activeCount"]})'
        controls = _seg(2, {"sc-active": active_label, "sc-closed": f'已清仓 ({k["closedCount"]})'})
        meta = "快照持仓" if snapshot_only else _money(k["holdingsCny"])
        panel += f'<div{owner}>{_block("证券持仓", holdings, controls, meta=meta)}</div>'
    panel += _funds_and_bonds_block(payload, scopes, slug_map)
    if payload["hasSecurities"] or payload["hasFlows"] or payload["closedHoldings"] or payload["fundAndBondItems"]:
        analytics = caution + _concentration_block(payload) + _performance_block(payload) + _attribution_and_benchmark_block(payload)
        panel += (f'<details class="ledger-expand"{owner}>'
                  f'<summary>展开深度分析（重仓集中度 · 历年 XIRR · 收益归因）</summary>{analytics}</details>')
    return panel + _analyses(payload)


def render_dashboard_html(payload: dict, *, inline_thread: bool = False, report_prefix: str = "", archive_prefix: str | None = None) -> str:
    period = payload["period"]
    if period:
        return _render_period_statement_html(payload, inline_thread=inline_thread, report_prefix=report_prefix)
    through = payload["asOf"]
    title = "家庭财务看板"
    dates = f'数据截至 {through}'
    footer = f'{dates} · Open WealthOS v{__version__}'
    if payload.get("versionHint"):
        footer += " · " + payload["versionHint"]
    scopes, slug_map = _owner_context(payload)
    owner_choices = tuple((radio_id, label) for _, label, radio_id, _ in scopes)
    all_groups = (*STATIC_GROUPS, ("owner", "成员视角", owner_choices))
    state_css = _build_state_css(scopes)
    # Screenshot-only positions live in the per-account table, not the merged trade ledger.
    defaults = {group: choices[0][0] for group, _, choices in all_groups}
    if payload["accountHoldings"] and not payload["activeHoldings"]:
        defaults["scope"] = "sc-account"
    state = "".join(
        f'<input type="radio" class="state-radio" name="{group}" id="{key}" '
        f'aria-labelledby="label-{key}" {"checked" if key == defaults[group] else ""}>'
        for group, _, choices in all_groups for key, _ in choices
    ) + "".join(
        f'<input type="radio" class="state-radio" name="kpi-detail" id="{key}" {"checked" if i == 0 else ""}>'
        for i, key in enumerate(KPI_DRAWER_IDS)
    )
    tabs = _seg(1)
    owner_toolbar = _seg_group("owner", "成员视角", owner_choices, elem_id="owner-switch") if len(scopes) > 1 else ""
    gaps = _asset_gaps(payload)
    has_empty = bool(gaps) or not (payload["hasExpenses"] and payload["hasPolicies"] and payload["hasFlows"])
    household = (_household(payload, scopes, slug_map) if payload["householdAccounts"] or payload["snapshotItems"]
                 else _block("家庭资产负债表", _notice("录入资产与负债后，可按成员查看家庭净资产构成。")))
    policies_panel = (_policies_block(payload, report_prefix, slug_map) if payload["hasPolicies"] else
                      _empty_module("家庭保单", "按成员梳理全家保障，汇总年缴保费，查看续保到期提醒。",
                                    "帮我把家里现有的保单录进 Open WealthOS"))
    statements = (_monthly_expenses_block(payload) + _expense_ledger_block(payload) if payload["hasExpenses"] else
                  _empty_module("日常收支记账", "查看本月收支结余、分类占比、月度趋势与现金安全垫。",
                                "帮我记一笔日常收支，并更新家庭财务看板"))
    statements += _period_archives_block(payload, report_prefix if archive_prefix is None else archive_prefix)
    flow_panel = (_full_ledgers_block(payload, report_prefix) if payload["hasFlows"] else
                  _empty_module("成交与资金流水", "导入结单或出入金记录，核算 XIRR 年化收益、对比宽基并核对资金。",
                                "帮我导入券商成交或出入金流水，解锁收益与宽基对比"))
    if payload["hasFlows"] or payload["corporateEvents"]:
        flow_panel += _event_block(payload)
    if payload["hasFlows"] or payload["plans"]:
        flow_panel += _plans_block(payload, report_prefix)
    flow_panel += _freshness_block(payload)
    if payload["hasFlows"] or payload["householdAccounts"] or payload["reconciliation"]["pdfTotal"]:
        flow_panel += _self_check_block(payload)
    issues = (payload.get("audit") or {}).get("异常项", {}).get("统一审计", [])
    degraded = any(r["code"] in {"A01", "A02", "A04", "A05"} for r in issues)
    caution = _notice("净值或收益归因未通过审计，XIRR 与收益归因待核验。") if degraded else ""
    attention = _attention_banner(payload) if payload["householdAccounts"] or payload["signals"] or issues else ""
    body_class = "inline-thread" if inline_thread else "standalone"
    return f'''<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{_escape(title)}</title>
<style>{DASHBOARD_CSS}{weekly_chart.CSS}{state_css}{EXPENSE_CLEAN_CSS}{EMPTY_CSS if has_empty else ""}</style>
</head>
<body class="{body_class}">
<div class="app-state">
  {state}
  <main class="shell">
    <header class="masthead">
      <div class="masthead-title"><h1>{_escape(title)}</h1><p class="masthead-sub">{_escape(dates)} · 人民币基准</p></div>
      <div class="toolbar">{owner_toolbar}{_seg(0)}</div>
    </header>
    <section class="kpi-strip" id="kpi-strip" aria-label="核心数据">{_kpis(payload, scopes)}</section>
    {_kpi_drawers(payload, scopes)}
    {_market_check(payload)}
    {caution}{attention}
    <nav aria-label="看板视图">{tabs}</nav>
    <section class="panel panel-1">{_holdings_panel(payload, scopes, slug_map, caution)}</section>
    <section class="panel panel-2">{statements}</section>
    <section class="panel panel-3">{policies_panel}</section>
    <section class="panel panel-4">{flow_panel}</section>
    <section class="panel panel-5">{household}{gaps}</section>
    <footer class="dashboard-footer">{_escape(footer)}</footer>
  </main>
</div>
{VIEW_SCRIPT}{DASHBOARD_SCRIPT}{COPY_SCRIPT if has_empty else ""}
<script>{weekly_chart.SCRIPT}</script>
</body>
</html>
'''
