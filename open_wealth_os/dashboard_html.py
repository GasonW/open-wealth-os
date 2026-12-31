"""Self-contained, mobile-first interactive HTML financial & portfolio dashboard."""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

from . import __version__, weekly_chart
from .accounts import account_owner, fund_accounts, included
from .dashboard_style import DASHBOARD_CSS, EMPTY_CSS, PERIOD_STMT_CSS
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

THEME_INIT = """
<script>
try {
  const theme = localStorage.getItem('owos-theme');
  if (['light', 'dark'].includes(theme)) document.documentElement.dataset.theme = theme;
} catch {}
</script>
"""

THEME_BUTTON = """
<button type="button" class="icon-btn" id="theme-btn" aria-label="切换明暗主题" title="切换明暗，双击恢复跟随系统">
  <svg class="i-moon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"><path d="M13.5 9.6A5.6 5.6 0 0 1 6.4 2.5a5.6 5.6 0 1 0 7.1 7.1Z"/></svg>
  <svg class="i-sun" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"><circle cx="8" cy="8" r="3"/><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1"/></svg>
</button>
"""

DASHBOARD_SCRIPT = r"""
<script>
const root = document.documentElement;
const themeButton = document.getElementById('theme-btn');
themeButton.addEventListener('click', () => {
  const dark = getComputedStyle(root).colorScheme === 'dark';
  root.dataset.theme = dark ? 'light' : 'dark';
  try { localStorage.setItem('owos-theme', root.dataset.theme); } catch {}
});
themeButton.addEventListener('dblclick', () => {
  root.removeAttribute('data-theme');
  try { localStorage.removeItem('owos-theme'); } catch {}
});

for (const list of document.querySelectorAll('.list')) {
  const select = list.querySelector('.sort-select select');
  if (!select) continue;
  const reverse = list.querySelector('[data-reverse]');
  const buttons = list.querySelectorAll('button[data-sort]');
  const controls = list.querySelector('.sortbar');
  if (!list.classList.contains('hold') && !list.closest('.xp')) {
    list.closest('.panel-block').querySelector('.block-head').append(controls);
  }
  let index = '', ascending = false;
  function sort(next, direction = false) {
    ascending = direction;
    index = next;
    select.value = index;
    const numeric = select.selectedOptions[0].dataset.sort === 'number';
    const key = document.getElementById('ccy-orig')?.checked ? 'sortOrig' : 'sortCny';
    for (const group of list.querySelectorAll('.row-set')) {
      const rows = Array.from(group.children, row => [row, row.querySelectorAll('dd')[index]?.dataset[key] || '']);
      rows.sort(([, a], [, b]) => {
        if (!a || !b) return Number(!a) - Number(!b);
        const order = numeric ? Number(a) - Number(b) : a.localeCompare(b, 'zh-CN');
        return ascending ? order : -order;
      });
      for (const [row] of rows) group.append(row);
    }
    if (list.closest('.record-view')) {
      // Sorting applies to every match, including records beyond the initial preview.
      if (index === '0') {
        const groups = Array.from(list.querySelectorAll('.row-group'));
        groups.sort((a, b) => (ascending ? 1 : -1) *
          a.querySelector('.dx').dataset.month.localeCompare(b.querySelector('.dx').dataset.month));
        for (const group of groups) list.append(group);
      }
      list.dispatchEvent(new Event('sorted'));
    }
    for (const button of buttons) {
      const active = index === button.dataset.index;
      button.setAttribute('aria-pressed', active);
      if (button.closest('.dhead')) {
        button.parentElement.setAttribute('aria-sort', active ? (ascending ? 'ascending' : 'descending') : 'none');
      }
      if (active) button.dataset.dir = ascending ? 'asc' : 'desc';
      else delete button.dataset.dir;
    }
    reverse.hidden = false;
    reverse.textContent = ascending ? '↑' : '↓';
    select.previousElementSibling.textContent = select.selectedOptions[0].textContent + ' ▾';
  }
  for (const button of buttons) button.addEventListener('click', () => sort(button.dataset.index, button.dataset.index === index && !ascending));
  select.addEventListener('change', () => {
    if (select.value) sort(select.value, false);
    else select.value = index;
  });
  reverse.addEventListener('click', () => sort(index, !ascending));
  document.querySelectorAll('input[name="ccy"]').forEach(radio => radio.addEventListener('change', () => {
    if (index && list.classList.contains('hold')) sort(index, ascending);
  }));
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
for (const view of document.querySelectorAll('.record-view')) {
  const bar = view.querySelector('.filter-bar');
  const choices = Array.from(bar.querySelectorAll('select'));
  const kinds = bar.querySelectorAll('[data-kind]');
  const search = view.querySelector('input[type="search"]');
  const toggle = bar.querySelector('.fsearch');
  const more = view.querySelector('.more');
  const text = value => value.normalize('NFKC').toLocaleLowerCase('zh-CN');
  const rows = Array.from(view.querySelectorAll('[data-ledger-row]'), row => [row, text(row.textContent)]);
  let kind = '', expanded = false;
  function apply() {
    const terms = text(search.value).trim().split(/\s+/).filter(Boolean);
    const limit = expanded || terms.length || kind || choices.some(s => s.value) ? Infinity : Number(view.dataset.clip);
    let count = 0;
    for (const [row, content] of rows) {
      const match = (!kind || row.dataset.kind === kind) && terms.every(term => content.includes(term))
        && choices.every(s => !s.value || row.dataset[s.dataset.filter] === s.value);
      row.hidden = !match || count >= limit;
      if (match) count++;
    }
    for (const group of view.querySelectorAll('.row-group')) {
      const visible = group.querySelectorAll('.dx:not([hidden])').length;
      group.hidden = !visible;
      group.querySelector('.grp .r').textContent = visible + ' 笔';
    }
    for (const select of choices) {
      select.parentElement.classList.toggle('on', !!select.value);
      select.previousElementSibling.textContent = select.value || select.getAttribute('aria-label');
    }
    for (const button of kinds) button.setAttribute('aria-pressed', button.dataset.kind === kind);
    bar.querySelector('output').textContent = count + ' 条';
    view.querySelector('.no-results').hidden = count !== 0;
    more.hidden = count <= limit;
    more.textContent = '显示全部 ' + count + ' 笔';
  }
  for (const button of kinds) button.addEventListener('click', () => { kind = button.dataset.kind; apply(); });
  bar.addEventListener('change', apply);
  search.addEventListener('input', apply);
  const showAll = () => { expanded = true; apply(); };
  more.addEventListener('click', showAll);
  view.querySelector('.list').addEventListener('sorted', showAll);
  const searchRow = search.parentElement;
  function setSearch(open) {
    searchRow.classList.toggle('open', open);
    toggle.setAttribute('aria-expanded', open);
    if (open) search.focus();
    else { search.value = ''; toggle.focus(); apply(); }
  }
  toggle.addEventListener('click', () => setSearch(!searchRow.classList.contains('open')));
  searchRow.querySelector('button').addEventListener('click', () => setSearch(false));
  search.addEventListener('keydown', event => { if (event.key === 'Escape') setSearch(false); });
  bar.hidden = false;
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
                owner_hide_rules.append(
                    f'#{radio_id}:checked ~ .shell .row-group:has(.dx[data-owner])'
                    f':not(:has(.dx[data-owner="{slug}"], .dx[data-owner="shared"], .dx[data-owner="all"]))'
                )
                for other_m in member_slugs:
                    if other_m != slug:
                        owner_hide_rules.append(f'#{radio_id}:checked ~ .shell [data-owner="{other_m}"]')
    owner_css = (",\n".join(owner_hide_rules) + " { display: none !important; }\n") if owner_hide_rules else ""
    return (
        ",\n".join(f'#{key}:checked ~ .shell label[for="{key}"]' for key in state_ids if not key.startswith("tab-"))
        + " { color: var(--text); background: var(--thumb); box-shadow: var(--shadow-thumb); font-weight: 600; }\n"
        + ",\n".join(f'#{key}:checked ~ .shell label[for="{key}"]' for key in state_ids if key.startswith("tab-"))
        + " { color: var(--text); font-weight: 600; }\n"
        + ",\n".join(f'#{key}:checked ~ .shell label[for="{key}"]::after' for key in state_ids if key.startswith("tab-"))
        + " { opacity: 1; }\n"
        + ",\n".join(f'#{key}:focus-visible ~ .shell label[for="{key}"]' for key in (*state_ids, *KPI_DRAWER_IDS))
        + " { outline: 2px solid var(--accent); outline-offset: -2px; }\n"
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
        + " { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }\n"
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


def _table(headers, rows):
    head = "".join(f'<th scope="col" role="columnheader">{_escape(title)}</th>' for title in headers)
    body = "".join(
        '<tr role="row">' + "".join(
            f'<td role="cell" data-label="{_escape(title)}"><span>{cell}</span></td>'
            for title, cell in zip(headers, row)
        ) + "</tr>"
        for row in rows
    )
    body = body or f'<tr><td colspan="{len(headers)}">暂无记录</td></tr>'
    return (f'<div class="table-wrap record-table"><table class="data-table" role="table">'
            f'<thead role="rowgroup"><tr role="row">{head}</tr></thead>'
            f'<tbody role="rowgroup">{body}</tbody></table></div>')


def _dense_row(stamp, title, subtitle, value, secondary, fields, *, wide=(), spark="", attrs="", bars=""):
    """Render one responsive row. Display fragments are HTML, sort keys are raw values."""
    details = []
    for field in fields:
        label, content, *keys = field
        sort = ""
        if keys:
            sort = f' data-sort-cny="{_escape(keys[0])}" data-sort-orig="{_escape(keys[-1])}"'
        span = ' class="wide"' if label in {"说明", "备注", "账户分布", "保障摘要", "保障缺口 / 备注", "来源"} else ""
        details.append(f'<div{span}><dt>{_escape(label)}</dt><dd{sort}>{content}</dd></div>')
    cols = "".join(f'<span class="w w{i}">{cell}</span>' for i, cell in enumerate(wide, 1))
    main = bars or f'<span class="t">{title}</span><span class="m">{subtitle}</span>'
    return (
        f'<details class="dx"{attrs}><summary><span class="drow">'
        f'<span class="g">{_escape(stamp)}</span>{main}{spark}{cols}'
        f'<span class="v num">{value}</span><span class="s num">{secondary}</span>'
        f'<span class="chev" aria-hidden="true"></span></span></summary>'
        f'<dl class="dkv">{"".join(details)}</dl></details>'
    )


def _group(label, body, meta="", *, sticky=False, attrs=""):
    style = "grp sticky" if sticky else "grp"
    return (f'<div class="row-group"{attrs}><div class="{style}"><span>{_escape(label)}</span>'
            f'<span class="r">{_escape(meta)}</span></div><div class="row-set">{body}</div></div>')


def _sort_controls(headers, preferred=()):
    def button(index):
        label, kind = headers[index]
        return (f'<button type="button" data-sort="{kind}" data-index="{index}" '
                f'aria-pressed="false">{_escape(label)}</button>')

    options = "".join(f'<option value="{i}" data-sort="{kind}">{_escape(label)}</option>'
                      for i, (label, kind) in enumerate(headers))
    return ('<div class="sortbar">' + "".join(button(i) for i in preferred)
            + '<label class="sort-select"><span>排序 ▾</span><select aria-label="排序字段">'
            + '<option value="">选择字段</option>' + options + '</select></label>'
            + '<button type="button" data-reverse hidden aria-label="反转顺序">↓</button></div>')


def _dense_list(kind, columns, body, *, headers=(), preferred=(), grouped=False):
    if not body:
        return _notice("暂无记录")
    head = []
    if columns:
        names = ["main", *[f"w{i}" for i in range(1, len(columns) - 1)], "aside"]
        for slot, column in zip(names, columns):
            label = column
            if isinstance(column, int):
                title, sort = headers[column]
                label = (f'<button type="button" data-sort="{sort}" data-index="{column}" '
                         f'aria-pressed="false">{_escape(title)}</button>')
            head.append(f'<span class="h-{slot}">{label}</span>')
    controls = _sort_controls(headers, preferred) if headers else ""
    head_html = f'<div class="dhead">{"".join(head)}</div>' if head else ""
    rows = body if grouped else f'<div class="row-set">{body}</div>'
    return f'<div class="list has-g {kind}">{controls}{head_html}{rows}</div>'


def _sparkline(values, *, hero=False):
    if len(values) < 2 or any(v is None or not math.isfinite(v) for v in values):
        return ""
    lo, hi = min(values), max(values)
    width, height = (340, 40) if hero else (44, 16)
    step = (width - 2) / (len(values) - 1)
    points = " ".join(
        f'{1 + i * step:.1f},{2 + (hi - v) * (height - 4) / (hi - lo) if hi > lo else height / 2:.1f}'
        for i, v in enumerate(values)
    )
    color = "chart-line" if hero or hi == lo else "up" if values[-1] >= values[0] else "down"
    area = f'<polygon points="1,40 {points} 339,40" fill="var(--chart-area)"/>' if hero else ""
    return (f'<svg class="{"k-spark" if hero else "sp"}" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" preserveAspectRatio="none" aria-hidden="true">{area}'
            f'<polyline points="{points}" fill="none" stroke="var(--{color})" stroke-width="1.5" '
            f'stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>')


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
        pending[2] = "导入持仓即可点亮"
    if not (payload["activeHoldings"] or payload["closedHoldings"] or payload["fundAndBondItems"]
            or (payload["hasFlows"] and payload["hasSecurities"])):
        pending[3] = "补充成本与成交"
    if not payload["hasExpenses"]:
        pending[4] = "记一笔收支即可点亮"
    return pending


def _kpis(payload, scopes):
    k = payload["kpis"]
    ov = payload.get("ownerViews") or {}
    members = payload.get("members") or []
    points = (payload.get("weeklyCurve") or {}).get("points") or []
    has_trends = len(points) >= 2
    spark = _sparkline([p.get("netWorthCny") for p in points[-13:]], hero=True)

    pending = _pending_kpis(payload)

    def foot(text, short):
        if len(text) <= 9:
            short = text
        if text in pending.values():
            short = text.replace("即可点亮", "")
        return (f'<p class="kpi-foot" title="{_escape(text)}"><span class="k-long">{_escape(text)}</span>'
                f'<span class="k-short">{_escape(short)}</span></p>')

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
            hint = "走势·明细" if sc == "all" and has_trends else "明细"
            amount = f'<p class="kpi-val {cls}">{_escape(val)}</p>'
            chart = ""
            if drawer_idx == 1 and drawer_idx not in pending:
                number = _money(m.get("netWorthCny"), symbol="")
                amount = f'<div class="k-big"><span class="cur">¥</span>{number}</div>'
                chart = spark if sc == "all" else ""
            if drawer_idx == 1:
                caption = f'<p class="kpi-foot">{_escape(ft)}</p>'
            elif drawer_idx == 2:
                short = "股票与基金理财" if m.get("fundBondActiveCny") and m.get("stocksCny") else ft.split(" · ")[0]
                caption = foot(ft, short)
            else:
                caption = foot(ft, f"{sc_name}累计")
            inner.append(
                f'<div class="only-{slug}">'
                f'<div class="kpi-head-row"><p class="kpi-label">{_escape(lbl)}</p><span class="kpi-hint">{hint}</span></div>'
                f'{amount}{caption}{chart}'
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
            if latest_wk.get("pendingGaps"):
                wk_suffix = " · 待核对"
            elif _week_boundary(latest_wk, 1):
                wk_suffix = " · 口径变动"
            elif latest_wk.get("wowNetWorthCny") is not None:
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
        lambda sc, sn, m: "在持投资",
        lambda sc, m: _money(m.get("investTotalCny")),
        lambda sc, m: "",
        _inv_foot,
    )
    c3 = _scope_card(
        3,
        lambda sc, sn, m: "投资损益",
        lambda sc, m: _money(m.get("investPnlCny"), signed=True),
        lambda sc, m: _pnl(m.get("investPnlCny")),
        _pnl_foot,
    )
    cash_short = (
        f'收入 {_wan_short(k["monthIncomeCny"])} · 支出 {_wan_short(k["monthExpenseCny"])}'
        if k["monthExpenseCount"] else "暂无登记收支"
    )
    cash_value = _money(k["monthNetCny"], signed=True) if k["monthExpenseCount"] else "待录入"
    cash_class = _pnl(k["monthNetCny"])
    if 4 in pending:
        cash_value, cash_class, cash_short = "待点亮", "pending", pending[4]
    cash_hint = f'储蓄率 {k["savingsRate"]:.1f}%' if k["savingsRate"] is not None else f'{k["monthExpenseCount"]} 笔收支'
    c4 = (
        f'<label class="kpi-box kpi-clickable" for="kpi-d4">'
        f'<div class="kpi-head-row"><p class="kpi-label">当月结余</p><span class="kpi-hint">明细</span></div>'
        f'<p class="kpi-val {cash_class}">{_escape(cash_value)}</p>'
        f'{foot(cash_short, cash_hint)}'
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
            f'<div class="dr-body">{trend}<div>{body}</div></div></section>'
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


ALLOCATION_COLORS = {
    "个股权益": "stock", "现金货币": "cash", "债券固收": "bond", "宽基指数": "broad",
    "行业主题权益": "sector", "多元基金": "sector", "行业基金": "sector", "多元/行业基金": "sector", "黄金商品": "gold",
}


def _hundred_cells(values):
    """Hamilton apportionment with a one-cell floor for nonzero exposures."""
    amounts = [decimal(v) for v in values]
    total = sum(amounts, ZERO)
    if total <= 0 or any(v < 0 for v in amounts) or sum(v > 0 for v in amounts) > 100:
        return []
    quotas = [100 * v / total for v in amounts]
    counts = [max(int(q), int(q > 0)) for q in quotas]
    while sum(counts) < 100:
        i = max(range(len(counts)), key=lambda j: quotas[j] - counts[j])
        counts[i] += 1
    while sum(counts) > 100:
        i = max((j for j, n in enumerate(counts) if n > 1), key=lambda j: counts[j] - quotas[j])
        counts[i] -= 1
    return counts


def _market_strip(markets):
    if not markets:
        return ""
    bars, legend = [], []
    for r in markets:
        idx = {"A股": 1, "美股": 2, "港股": 3}.get(r["market"], 4)
        color = f"background:var(--mk-{idx})"
        amount = _money(r["valueCny"], 2)
        bars.append(f'<i style="flex:{r["valueCny"]};{color}"></i>')
        legend.append(f'<li title="{amount}"><i style="{color}"></i>{_escape(r["market"])}'
                      f'<b>{r["pct"]:.1f}%</b><span class="sr">{amount}</span></li>')
    total = _money(sum(r["valueCny"] for r in markets))
    return (f'<div class="mstrip"><div class="lbl"><span>直接持股市场分布</span><span>{total}</span></div>'
            f'<div class="bar">{"".join(bars)}</div><ul>{"".join(legend)}</ul></div>')


def _allocation(payload, scopes):
    blocks, meta = [], []
    has_matrix = False
    for sc, name, _, slug in scopes:
        data = payload["allocByOwner"].get(sc, {})
        items = data.get("items", [])
        counts = _hundred_cells([r["valueCny"] for r in items])
        if counts:
            has_matrix = True
            cells, legend, labels = [], [], []
            for r, count in zip(items, counts):
                color = ALLOCATION_COLORS.get(r["label"], "other")
                swatch = f'<i style="background:var(--a-{color})"></i>'
                cells.append(swatch * count)
                amount = _money(r["valueCny"])
                label = _escape(r["label"])
                labels.append(f'{label} {r["pct"]:.1f}%')
                legend.append(f'<div>{swatch}<span class="n">{label}<small>{amount}</small></span>'
                              f'<span class="p">{r["pct"]:g}<small>%</small></span>'
                              f'<span class="amt">{amount}</span></div>')
            meta.append(f'<span class="only-{slug}">{_money(data["totalCny"])}</span>')
            body = (f'<div class="alloc"><div class="waffle" role="img" aria-label="{"，".join(labels)}">'
                    f'{"".join(cells)}</div><div class="wleg">{"".join(legend)}</div></div>')
        else:
            rows = [r for r in payload["householdAccounts"] if sc == "all" or r["owner"] == sc]
            body = "".join(_list_item(_escape(r["account"]), _escape(r["basis"]), _money(r["amount_cny"], 2))
                           for r in rows) or _notice(f"{name}暂无可穿透金融资产")
        markets = payload["markets"]
        if sc != "all":
            values = defaultdict(float)
            for holding in payload["accountHoldings"]:
                if holding["owner"] == sc and holding.get("valueCny") and holding.get("price") is not None:
                    values[holding["market"]] += holding["valueCny"]
            total = sum(values.values())
            markets = [dict(market=k, valueCny=v, pct=v * 100 / total) for k, v in values.items()] if total else []
        blocks.append(f'<div class="only-{slug}">{body}{_market_strip(markets)}</div>')
    tip = (f'含股票、场外基金底层穿透、银行理财、黄金商品及现金货基，基准日 {payload.get("householdAllocAsOf") or payload["asOf"]}。'
           '每格约占 1%，按最大余数法取整，非零类别至少一格。以图例金额与实际占比为准。'
           '无法按正值分配时列示账户汇总。')
    return _block("大类资产穿透配置" if has_matrix else "账户净值汇总", "".join(blocks),
                  meta="".join(meta), tip=tip)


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
            c1_parts.append(f'<text class="svg-txt" x="{cx:.1f}" y="{bottom + 40}" text-anchor="middle" style="font-size:9.5px;fill:var(--text-3)">待补报价</text>')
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
                        f'style="fill:var(--on-accent);font-size:9.5px;font-weight:600">+{pnl_w:.1f}</text>'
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
        bar_col = "var(--accent)" if is_self else ("var(--pos)" if xr >= 0 else "var(--neg)")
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

    def _render_item(item):
        owner_slug = slug_map.get(item.get("owner", "all"), "all")
        st = item.get("status") or ("在持" if item["active"] else "已清仓")
        st = {"active": "在持", "closed": "已清仓"}.get(st, st)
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
        account = " · ".join(filter(None, [item["account"], item.get("subAccount")]))
        principal = _text(item.get("origDisplay"))
        cat = item.get("category") or "场外基金"
        label = "原币余额" if cat == "货币基金 (T+0)" else "投入本金"
        fields = [("产品", _text(item["name"])), ("账户", _text(account)), ("类别", _text(cat)),
                  ("状态", _text(st)), (label, principal), ("当前市值", val_html if item["active"] else "¥0.00"),
                  ("累计收益", pnl_html), ("核验日期", _text(item.get("asOf"))), ("说明", _text(item.get("note")))]
        stamp = {"gold": "金", "wmp": "理", "mmf": "货"}.get(item.get("group"), "基")
        badge = f'<span class="chip-s info">{_escape(st)}</span>' if st not in ("在持", "已清仓") else ""
        summary_pnl = pnl_html
        if item.get("pnlCny") is not None:
            rate = f' {item["returnPct"]:+.1f}%' if item.get("returnPct") is not None else ""
            summary_pnl = (f'<span class="{_pnl(item["pnlCny"])}">'
                           f'{_money(item["pnlCny"], signed=True)}{rate}</span>')
        return _dense_row(stamp, _escape(item["name"]) + badge, _escape(f"{cat} · {account}"), val_html,
                          summary_pnl, fields, wide=(principal, _text(st)), attrs=f' data-owner="{owner_slug}"')

    def render(subset, scope):
        groups = defaultdict(list)
        if scope == "account":
            for item in subset:
                groups[item["account"], slug_map.get(item["owner"], "all")].append(item)
        if groups:
            def subtotal(group):
                return sum(x["valueCny"] or 0 for x in group)

            body = "".join(
                _group(f"{account} · {len(group)} 项", "".join(_render_item(x) for x in group),
                       _money(subtotal(group), 2), attrs=f' data-owner="{owner}"')
                for (account, owner), group in sorted(groups.items(), key=lambda pair: -subtotal(pair[1]))
            )
        else:
            body = "".join(_render_item(x) for x in subset)
        listing = _dense_list("fund", ("产品 / 类别", "本金 / 原币", "状态", "市值 / 累计收益"), body, grouped=bool(groups))
        return f'<div class="fbscope fbscope-{scope}">{listing}</div>'

    return _block("基金理财明细", render(active_items, "active") + render(active_items, "account")
                  + render(closed_items, "closed"), fb_controls, tip=fb_tip, meta=meta_html)


def _holding_views(rows, scope, slug_map):
    closed = scope == "closed"
    labels = (("标的", "市场", "已实现损益", "累计净分红", "累计损益", "参考价") if closed else
              ("账户与标的" if scope == "account" else "标的", "持股", "均价", "现价", "市值", "占比", "浮动损益", "累计损益", "涨跌幅"))
    headers = [(label, "text" if i == 0 or closed and i == 1 else "number") for i, label in enumerate(labels)]
    cards = []
    for row in rows:
        def dual_field(index, key, signed=True):
            return labels[index], _dual(row, key, 2, signed=signed), row.get(key + "Cny"), row.get(key + "Orig")

        symbol = row["symbol"]
        price = _escape(_money(row.get("price"), 2, symbol))
        avg = _escape(_money(row.get("avgCost"), 2, symbol))
        sub = row["account"] if scope == "account" else row["market"]
        caption = _escape(f'{row["code"]} · {sub}')
        name = _escape(row["name"])
        fields = [(labels[0], f"{name} · {caption}", row["name"])]
        if closed:
            fields.extend([("市场", _text(row["market"]), row["market"]), dual_field(2, "realized"),
                           dual_field(3, "div"), dual_field(4, "cum"), ("参考价", price, row["price"])])
            wide = (fields[2][1], fields[3][1], price)
            value = _dual(row, "cum", signed=True)
            secondary = "累计损益"
        else:
            pct = f'{row["unrealPct"]:+.1f}%' if row.get("unrealPct") is not None else "—"
            weight = row.get("weightPct") if row["valueCny"] is not None else None
            weight_text = f"{weight:.1f}%" if weight is not None else "—"
            fields.extend([("持股", _text(row["shares"]), row["sharesNum"]), ("均价", avg, row["avgCost"]),
                           ("现价", price, row["price"]), dual_field(4, "value", False), ("占比", weight_text, weight),
                           dual_field(6, "unreal"), dual_field(7, "cum"), ("涨跌幅", pct, row.get("unrealPct")),
                           ("已实现损益", _dual(row, "realized", 2, signed=True)), ("净分红", _dual(row, "div", 2, signed=True))])
            caption += f" · {weight_text}"
            value = _dual(row, "value")
            secondary = _dual(row, "unreal", signed=True)
            if pct != "—":
                secondary += f' <span class="{_pnl(row["unrealPct"])}">{pct}</span>'
            wide = (f'{_text(row["shares"])} · {avg}', price, _dual(row, "cum", signed=True))
        breakdown = " / ".join(f'{b["account"]} {b["shares"]} 股，均价 {b["avgCost"]}'
                               for b in row.get("breakdown", ())) or row["account"]
        fields.extend([("剩余成本", _dual(row, "cost", 2)), ("行情日期", _text(row.get("quoteDate"))),
                       ("账户分布", _text(breakdown))])
        if row.get("note"):
            fields.append(("说明", _text(row["note"])))
            name = '<i class="vdot"></i>' + name
        attrs = ' data-holding'
        if scope == "account":
            attrs += f' data-owner="{slug_map.get(row["owner"], "all")}"'
        cards.append(_dense_row(row["market"][:1], name, caption, value, secondary, fields, wide=wide,
                                spark=_sparkline(row.get("prices", [])), attrs=attrs))
    columns = (0, 2, 3, 5, 4) if closed else (0, "持股 / 均价", 3, 7, 4)
    listing = _dense_list("hold", columns, "".join(cards), headers=headers,
                          preferred=(4, 2, 3) if closed else (4, 6, 8, 0))
    return f'<div class="scope scope-{scope}">{listing}</div>'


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
        series = [("netWorthCny", "家庭净资产", "var(--chart-line)"),
                  ("financialCny", "金融资产", "var(--chart-compare)"), stocks]
    elif drawer == 2:
        title, change = "在持投资周度曲线", "wowInvestCny"
        series = [("investTotalCny", "在持投资合计", "var(--chart-line)"), stocks]
    else:
        title, change = "投资累计损益周度曲线", "wowPnlCny"
        series = [("investPnlCny", "全家庭累计损益", "var(--chart-line)"),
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


def _account_group(row, kinds):
    if row["amount_cny"] == 0:
        return "已登记零余额"
    if row["basis"] in ("房产", "负债"):
        return row["basis"]
    kind = kinds.get(row["account_id"])
    if kind == "bank" and ("公积金" in row["account"] or "provident" in row["account_id"].lower()):
        return "住房公积金"
    return {"bank": "银行与现金", "wallet": "银行与现金", "brokerage": "证券账户",
            "wealth": "基金与理财", "fund_platform": "基金与理财"}.get(kind, "其他金融资产")


def _household(payload, scopes, slug_map):
    members = {m["id"]: m["name"] for m in payload["members"]}
    summaries = []
    for sc, name, _, slug in scopes:
        m = payload["ownerViews"][sc]
        assets, debts = m["grossCny"], m["debtCny"]
        scale = max(assets, debts, 1)
        ratio = f'{m["debtRatioPct"]:.1f}%'
        bars, legend = [], []
        for key, label, color in (("financialCny", "金融", "stock"), ("propertyCny", "房产", "bond")):
            amount = m[key]
            if amount > 0:
                bars.append(f'<i style="flex:{amount};background:var(--a-{color})"></i>')
            legend.append(f'<span><i style="background:var(--a-{color})"></i>{label} {_money(amount)}</span>')
        summaries.append(f'''
          <div class="only-{slug}">
            <div class="bs-top">
              <div class="bs-hero"><div class="lbl">{_escape(name)}净资产</div>
                <div class="big"><span class="cur">¥</span>{_money(m["netWorthCny"], symbol="")}</div>
              </div>
              <div class="section-bar">
                <div class="row"><span>资产</span><div class="track" style="width:{max(0, assets)/scale:.4%}">{"".join(bars)}</div></div>
                <div class="row"><span>负债</span><div class="track"><i class="hatch" style="width:{debts/scale:.4%}"></i></div></div>
                <div class="legend">{"".join(legend)}<span><i class="hatch"></i>负债 {ratio}</span></div>
              </div>
            </div>
            <div class="bs-eq">
              <div><div class="k">总资产</div><div class="v">{_money(assets)}</div><div class="s">金融 + 房产估值</div></div>
              <div><div class="k">总负债</div><div class="v">{_money(debts)}</div><div class="s">共 {m["debtCount"]} 项</div></div>
              <div><div class="k">资产负债率</div><div class="v">{ratio}</div><div class="s">房净 {_wan_short(m["homeEquityCny"])}</div></div>
            </div>
          </div>''')

    groups = defaultdict(list)
    headers = (("账户", "text"), ("资产口径", "text"), ("折合人民币", "number"), ("说明", "text"))
    for row in payload["householdAccounts"]:
        member = members.get(row["owner"], "家庭")
        basis, amount = row["basis"], row["amount_cny"]
        status = "已核验" if row.get("verified") else "待核验"
        fields = [("账户", _text(row["account"]), row["account"]), ("口径", _text(basis), basis),
                  ("折合人民币", _money(amount, 2), amount), ("说明", _text(row["note"]), row["note"]),
                  ("成员", _text(member)), ("核验状态", status)]
        group = _account_group(row, payload.get("accountKinds", {}))
        groups[group].append(_dense_row(
            member[:1], _text(row["account"]), _escape(f"{member} · {basis}"), _money(amount, 2), status, fields,
            wide=(_text(member), _text(row["note"])), attrs=f' data-owner="{slug_map.get(row["owner"], "all")}"',
        ))
    order = ("银行与现金", "住房公积金", "证券账户", "基金与理财", "其他金融资产", "房产", "负债", "已登记零余额")
    accounts = "".join(_group(label, "".join(groups[label])) for label in order if label in groups)
    listing = _dense_list("acct", (0, "成员", 3, 2), accounts, headers=headers, grouped=True)

    snapshots = []
    snap_headers = (("账户", "text"), ("快照日", "text"), ("项目", "text"), ("原币金额", "number"),
                    ("折合人民币", "number"), ("核验状态", "text"), ("说明", "text"), ("来源", "text"))
    for r in payload["snapshotItems"]:
        raw = (r["account"], r["date"], r["typeLabel"], r["amount"], r["amountCny"], r["verification"], r["note"], r["source"])
        original = _escape(f'{r["amount"]} {r["currency"]}')
        shown = [_text(v) for v in raw]
        shown[3:6] = [original, _money(r["amountCny"], 2), _badge(r["verification"], r["verified"])]
        fields = [(label, content, key) for (label, _), content, key in zip(snap_headers, shown, raw)]
        snapshots.append(_dense_row(r["typeLabel"][:1], shown[0], f"{shown[1]} · {shown[2]}",
                                    shown[4], shown[5], fields, wide=(shown[1], original)))
    raw_list = _dense_list("acct", (0, 1, 3, 4), "".join(snapshots), headers=snap_headers)
    return _block("家庭资产负债表", "".join(summaries) + listing
                  + f'<details class="xp"><summary>原始快照明细 · {len(snapshots)} 条</summary>{raw_list}</details>',
                  tip=" ".join(payload["householdCoverage"]))


def _policies_block(payload, report_prefix, slug_map):
    names = {member["id"]: member["name"] for member in payload["members"]}
    coverage = "".join(
        f'<li><strong>{_escape(names.get(member, member))}</strong>{_badge(f"生效 {count} 张" if count else "待补保单", count)}</li>'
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
         + [(_record_link("详情", row["detailPath"], report_prefix) if row["detailPath"] else _text(row.get("detail")), row["detailPath"] or row.get("detail"))])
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
    groups = defaultdict(list)
    for row, cells in rows:
        fields = [(label, value, raw) for (label, _), (value, raw) in zip(headers, cells)]
        renewal = row["renewal_date"]
        hint = renewal or "续保日待补"
        if renewal and row["status"] == "生效":
            try:
                days = (date.fromisoformat(renewal) - date.fromisoformat(payload["asOf"])).days
                hint = f"{days} 天后续保" if days > 0 else ("今日续保" if days == 0 else f"已过续保日 {-days} 天")
            except ValueError:
                pass
        title = (f'<span>{_text(row["product"])}</span>'
                 f'<span class="chip-s">{_escape(row["status"])}</span>')
        if row.get("annual_premium") and row["currency"] == "CNY":
            premium = _money(decimal(row["annual_premium"]))
        else:
            premium = cells[4][0]
        groups[row["member"]].append(_dense_row(
            row["category"][:1], title, _escape(f'{row["category"]} · {row["coverage"]}'),
            premium, _escape(hint), fields, wide=(cells[3][0], cells[5][0]),
            attrs=f' data-owner="{slug_map.get(row["owner"], "all")}"',
        ))
    body = "".join(_group(names.get(member, member), "".join(cards)) for member, cards in groups.items())
    return _block("家庭保单", alert_html + cov_strip
                  + _dense_list("pol", (2, 3, 5, 4), body, headers=headers, grouped=True), meta=meta)


def _monthly_expenses_block(payload, prefix):
    archives = {month: _escape(prefix + quote(path, safe="/")) for month, _, path in payload.get("periodArchives", ())}
    headers = (("月份", "text"), ("笔数", "number"), ("折合收入", "number"), ("折合支出", "number"),
               ("折合结余", "number"), ("储蓄率", "number"), ("缺汇率笔数", "number"))
    months = payload["monthlyExpenses"]
    scale = max([1] + [max(r["incomeCny"], r["expenseCny"]) for r in months])
    body = []
    for r in months:
        month = r["month"]
        known = r["count"] > r["missing"]
        rate = f'{r["rate"]:.1f}%' if r["rate"] is not None else "—"
        fields = [("月份", month, month), ("笔数", r["count"], r["count"])]
        for label, key in (("折合收入", "incomeCny"), ("折合支出", "expenseCny"), ("折合结余", "netCny")):
            amount = r[key] if known else None
            fields.append((label, _money(amount, 2, signed=key == "netCny"), amount))
        fields.extend([("储蓄率", rate, r["rate"]), ("缺汇率笔数", r["missing"], r["missing"])])
        if month in archives:
            fields.append(("历史结单", f'<a href="{archives[month]}">查看月度看板 →</a>'))
        bars = (f'<span class="mbars"><span class="in" style="width:{r["incomeCny"]/scale:.3%}"></span>'
                f'<span class="ex" style="width:{r["expenseCny"]/scale:.3%}"></span></span>')
        net = f'<span class="{_pnl(r["netCny"])}">{fields[4][1]}</span>'
        sub = f'{r["count"]} 笔 · 储蓄率 {rate}' if not r["missing"] else f'{r["missing"]} 笔缺汇率'
        body.append(_dense_row(month, "", "", net, sub, fields, bars=bars))
    legend = ('<div class="mleg"><span><i style="background:var(--accent)"></i>收入</span>'
              '<span><i style="background:var(--line-3)"></i>支出</span></div>')
    return _block("月度收支汇总", legend + _dense_list("mrow", (), "".join(body), headers=headers))


def _expense_note_display(row):
    note = (row.get("note") or "").strip()
    ccy = (row.get("currency") or "CNY").upper()
    if ccy != "CNY":
        orig = f'{row["amount"]} {ccy}'
        note = f'{note}（原币 {orig}）' if note else f'原币 {orig}'
    return note or "—"


def _record_view(records, kinds, headers, columns, *, kind="trade", period=False):
    """Keep the full ledger searchable and readable even when scripting is disabled."""
    if not records:
        return _notice("暂无记录")
    controls = "".join(
        f'<button type="button" data-kind="{key}" aria-pressed="false">{label}</button>' for key, label in kinds
    )
    chips = []
    for field, label in (("month", "月份"), ("account", "账户")):
        if period and field == "month":
            continue
        values = sorted({r[field] for r, _, _ in records}, reverse=field == "month")
        options = "".join(f'<option>{_escape(v)}</option>' for v in values if v)
        chips.append(f'<label class="fchip"><span>{label}</span><select data-filter="{field}" aria-label="{label}">'
                     f'<option value="">全部{label}</option>{options}</select></label>')
    groups = defaultdict(list)
    for r, category, render in sorted(records, key=lambda entry: entry[0]["date"], reverse=True):
        attrs = (f' data-ledger-row data-id="{_escape(r["id"])}" data-kind="{category}"'
                 f' data-month="{_escape(r["month"])}" data-account="{_escape(r["account"])}"')
        groups[r["month"]].append(_dense_row(**render, attrs=attrs))
    rows = "".join(_group(month, "".join(items), f"{len(items)} 笔", sticky=True) for month, items in groups.items())
    listing = _dense_list(kind, columns, rows, headers=headers, grouped=True)
    return (
        f'<div class="record-view" data-clip="{len(records) if period else 6}">'
        f'<div class="filter-bar" hidden><div class="fseg">{controls}</div>{"".join(chips)}'
        '<button type="button" class="fsearch" aria-label="搜索" aria-expanded="false">'
        '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">'
        '<circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/></svg></button>'
        '<output aria-live="polite"></output></div>'
        '<div class="fsearch-row"><input type="search" data-filter="text" placeholder="搜索名称、账户或备注" aria-label="关键词">'
        '<button type="button">取消</button></div>'
        f'{listing}<p class="no-results notice-line" hidden>没有匹配记录</p>'
        '<button class="more" type="button" hidden></button></div>'
    )


def _expense_table_html(expenses, *, period=False):
    headers = (("日期", "text"), ("类型", "text"), ("分类", "text"),
               ("金额", "number"), ("账户", "text"), ("事项说明", "text"))
    records = []
    for row in expenses:
        cat = " / ".join(filter(None, (row["category"], row["subcategory"])))
        amount = row["amountCny"]
        value = _money(amount, 2) if amount is not None else _escape(f'{row["amount"]} {row["currency"]}（缺汇率）')
        note = _expense_note_display(row)
        raw = (row["date"], row["typeLabel"], cat, amount, row["account"], note)
        fields = [(label, value if i == 3 else _text(key), key) for i, ((label, _), key) in enumerate(zip(headers, raw))]
        records.append((row, row["type"], dict(
            stamp=row["typeLabel"][:1], title=_text(row.get("note") or cat),
            subtitle=_escape(f'{row["date"][5:]} · {row["account"]}'), value=value, secondary=_text(cat),
            fields=fields, wide=(_text(row["account"]), _text(cat)),
        )))
    return _record_view(records, (("", "全部"), ("income", "收入"), ("expense", "支出")),
                        headers, (5, 4, 2, 3), kind="exp", period=period)


def _expense_ledger_block(payload):
    categories = defaultdict(list)
    for row in payload["expenseCategories"]:
        categories[row["type"]].append((row["category"], row["amountCny"], []))
    ratios = "".join(f'<h3>当月{_escape(label)}分类</h3>' + _ratio_rows_html(items, sum(x[1] for x in items))
                     for label, items in categories.items())
    missing = payload["kpis"]["missingExpenses"]
    missing_note = _notice(f'{len(missing)} 笔缺汇率，未计入折算合计。') if missing else ""
    return (_block("收支明细", (ratios or _notice("暂无已折算收支")) + missing_note)
            + _block("逐笔收支", _expense_table_html(payload["expenseRows"])))


def _period_archives_block(payload, report_prefix):
    body = "".join(
        f'<li><a href="{_escape(report_prefix + quote(path, safe="/"))}">{_escape(key)} {title}</a></li>'
        for key, title, path in payload.get("periodArchives", ())
    )
    return _block("历史结单", f'<ul class="archive-links">{body}</ul>' if body else _notice("暂无历史结单"))


def _full_ledgers_block(payload, report_prefix):
    headers = (("日期", "text"), ("账户", "text"), ("标的 / 事项", "text"), ("方向 / 业务类型", "text"),
               ("原币金额", "number"), ("核验状态", "text"), ("备注", "text"), ("市场", "text"),
               ("数量", "number"), ("成交价", "number"), ("费用", "number"), ("关联决策", "text"))
    records = []
    for kind, rows in (("trade", payload["allTrades"]), ("flow", payload["allFlows"])):
        for r in rows:
            currency = _escape(r["currency"])
            if kind == "trade":
                asset = f'{r["name"]} · {r["code"]}' if r["code"] != r["name"] else r["code"]
                action = r["side"]
                amount = decimal(r["quantity"]) * decimal(r["price"])
                price = f'{_text(r["price"])} {currency}'
                fee = f'{_text(r["fee"])} {currency}' if r["fee"] else "待核"
                plan = _record_link(r["plan"], r["planPath"], report_prefix)
                wide = (_text(r["quantity"]), price, fee)
                caption = f'{_text(r["quantity"])} × {_text(r["price"])}'
                extra = [("市场", _text(r["market"]), r["market"]), ("数量", wide[0], r["quantity"]),
                         ("成交价", price, r["price"]), ("费用", fee, r["fee"]), ("关联决策", plan, r["plan"]),
                         ("委托号", _text(r.get("orderId"))), ("成交额", f"{_shares_str(amount)} {currency}")]
            else:
                action = r["type"]
                asset = r["asset"] or action
                amount = decimal(r["amount"])
                wide = ("—", "—", "—")
                caption = _text(action)
                extra = []
            stamp = {"股息分红": "息", "股息税": "税", "利息": "息"}.get(action, action[:1])
            raw = [r["date"], r["account"], asset, action, amount, r["verification"], r["note"]]
            shown = [_text(v) for v in raw]
            shown[4] = f"{_shares_str(amount)} {currency}"
            shown[5] = _badge(r["verification"], r["verified"])
            fields = [(label, value, key) for (label, _), value, key in zip(headers, shown, raw)]
            value = f"{_fmt(amount)}<small>{currency}</small>"
            title = _text(asset)
            if not r["verified"]:
                title = '<i class="vdot"></i>' + title
            records.append((r | {"month": r["date"][:7]}, kind, dict(
                stamp=stamp, title=title, subtitle=_escape(f'{r["date"][5:]} · {r["account"]}'),
                value=value, secondary=caption, fields=fields + extra, wide=wide,
            )))
    body = _record_view(records, (("", "全部"), ("trade", "成交"), ("flow", "资金")),
                        headers, (2, 8, 9, 10, 4), period=bool(payload["period"]))
    meta = f'成交 {len(payload["allTrades"])} · 资金 {len(payload["allFlows"])}'
    return body if payload["period"] else _block("证券流水台账", body, meta=meta)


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


def _attention_banner(payload, caution=""):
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

    checks = (payload.get("freshness") or {}).get("benchmarks", {})
    usable = sum(bool(c.get("usable")) for c in checks.values())
    market = f"行情 {usable}/{len(checks)} 可用" if checks else "暂无宽基行情"
    detail = _market_check(payload)
    if not detail and checks:
        detail = _notice(" · ".join(f'{key} {check.get("latest_date") or "可用"}' for key, check in checks.items()))
    actions.sort(key=lambda it: it[0])
    has_danger = any(it[0] == 0 for it in actions)
    blocked = any(issue.get("severity") == "P0" for issue in audit_anomalies.get("统一审计") or ())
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
    if not actions:
        fresh = "数据均新鲜" if usable == len(checks) else "宽基待更新"
        head = f"账务已平衡 · {fresh}" if payload.get("householdAccounts") else "暂无待处理项"
    danger = ' is-danger' if has_danger else (' needs-action' if actions or usable < len(checks) else '')
    severity = "阻断 · " if blocked else "优先 · " if has_danger else ""
    summary = f"{severity}{head.split(' · ')[0] if actions else head} · {market}"
    return (
        f'<details class="status{danger}" id="signals-overview">'
        f'<summary><span class="txt"><i class="dot"></i>{_escape(summary)}</span><span class="arrow">⌄</span></summary>'
        f'{_notice(head)}{caution}{rows_html}{detail}</details>'
    )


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
            f'<div class="cat"><span class="n" title="{_escape(name)}">{_escape(name)}</span>'
            f'<span class="trk"><i class="{fill_class}" style="width:{min(pct, 100):.1f}%"></i></span>'
            f'<span class="a">{_money(amt, 2)}</span><span class="p">{pct:.1f}%</span></div>{sub_html}'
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

    expense_table = _block(
        "本期收支明细",
        _expense_table_html(expenses, period=True) if expenses else _notice("本期暂无登记收支。"),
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

    activity = _full_ledgers_block(payload, report_prefix) if trades_count or flows_count else ""
    invest_block = _block("本期投资变动", invest_summary + activity)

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
{THEME_INIT}
<style>{DASHBOARD_CSS}{PERIOD_STMT_CSS}</style>
</head>
<body class="stage {body_class}">
<main class="shell">
  <header class="masthead">
    <div class="mh-row"><div class="mh-title"><h1>{_escape(title)}</h1><p class="mh-sub">{_escape(dates)} · 人民币基准</p></div>
        <div class="mh-tools">{THEME_BUTTON}</div></div>
    <div class="toolbar"><a class="stmt-nav-btn" href="{main_href}">← 全景财务看板</a></div>
  </header>
  <section class="kpi-strip" id="kpi-strip" aria-label="本期核心汇总">{kpi_cards}</section>
  <div class="statement"><div class="cols-2">{inc_panel}{exp_panel}</div>
  {expense_table}
  {invest_block}
  {events_block}</div>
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
    panel = _allocation(payload, scopes) if payload["householdAllocation"] or payload["markets"] or payload["householdAccounts"] else ""
    if not payload["hasSecurities"]:
        panel += _empty_module("证券与基金持仓", "汇总股票/ETF、场外基金、银行理财与黄金积存，查看配置与盈亏。",
                               "帮我把券商或基金持仓截图导进 Open WealthOS")
    securities = ""
    if payload["activeHoldings"] or payload["accountHoldings"] or payload["closedHoldings"]:
        holdings = "".join(_holding_views(payload[key], scope, slug_map) for key, scope in (
            ("activeHoldings", "active"), ("accountHoldings", "account"), ("closedHoldings", "closed")
        ))
        snapshot_only = payload["accountHoldings"] and not k["activeCount"]
        active_label = "按成交" if snapshot_only else f'在持 ({k["activeCount"]})'
        controls = _seg(2, {"sc-active": active_label, "sc-closed": f'已清仓 ({k["closedCount"]})'})
        meta = "快照持仓" if snapshot_only else _money(k["holdingsCny"])
        securities = f'<div{owner}>{_block("证券持仓", holdings, controls, meta=meta)}</div>'
    funds = _funds_and_bonds_block(payload, scopes, slug_map)
    panel += f'<div class="cols-2">{securities}{funds}</div>' if securities and funds else securities + funds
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
    update_hint = _notice(payload["versionHint"]) if payload.get("versionHint") else ""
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
        f'<input type="radio" class="state-radio" name="kpi-detail" aria-label="{("收起", "净资产", "在持投资", "投资损益", "当月结余")[i]}" id="{key}" {"checked" if i == 0 else ""}>'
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
    archive_base = report_prefix if archive_prefix is None else archive_prefix
    statements = (_monthly_expenses_block(payload, archive_base) + _expense_ledger_block(payload) if payload["hasExpenses"] else
                  _empty_module("日常收支记账", "查看本月收支结余、分类占比、月度趋势与现金安全垫。",
                                "帮我记一笔日常收支，并更新家庭财务看板"))
    statements += _period_archives_block(payload, archive_base)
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
    attention = _attention_banner(payload, caution)
    body_class = "inline-thread" if inline_thread else "standalone"
    return f'''<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{_escape(title)}</title>
{THEME_INIT}
<style>{DASHBOARD_CSS}{weekly_chart.CSS}{state_css}{EMPTY_CSS if has_empty else ""}</style>
</head>
<body class="stage {body_class}">
<div class="app-state">
  {state}
  <main class="shell">
    <header class="masthead">
      <div class="mh-row"><div class="mh-title"><h1>{_escape(title)}</h1><p class="mh-sub">{_escape(dates)} · 人民币基准</p></div>
        <div class="mh-tools">{THEME_BUTTON}</div></div>
      <div class="toolbar">{owner_toolbar}{_seg(0)}</div>
    </header>
    <section class="kpi-strip" id="kpi-strip" aria-label="核心数据">{_kpis(payload, scopes)}</section>
    {_kpi_drawers(payload, scopes)}
    {attention}
    <nav aria-label="看板视图">{tabs}</nav>
    <section class="panel panel-1">{_holdings_panel(payload, scopes, slug_map, caution)}</section>
    <section class="panel panel-2">{statements}</section>
    <section class="panel panel-3">{policies_panel}</section>
    <section class="panel panel-4">{flow_panel}</section>
    <section class="panel panel-5">{household}{gaps}</section>
    {update_hint}<footer class="dashboard-footer">{_escape(footer)}</footer>
  </main>
</div>
{VIEW_SCRIPT}{DASHBOARD_SCRIPT}{COPY_SCRIPT if has_empty else ""}
<script>{weekly_chart.SCRIPT}</script>
</body>
</html>
'''
