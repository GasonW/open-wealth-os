"""Self-contained, mobile-first interactive HTML financial & portfolio dashboard."""
from __future__ import annotations

import html
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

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
from .accounts import account_owner, included, fund_accounts
from .wealth import products, split_value
from .reconcile_audit import LIQUID_SNAPSHOT_TYPES
from .signals import gap_matches
from .storage import decimal
from .sync import policy_detail_path
from .trades import ZERO
from .valuation import verified_snapshots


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
        quote = market.price((mkt, code, curr), through)
        price = quote[1] if quote else None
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
            "quoteDate": quote[0] if quote else "-",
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
        metrics_holdings.append(item | {"cumCny": cum_cny, "valueCny": val_cny})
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
        quote = market.price((mkt, code, curr), through)
        price = quote[1] if quote else None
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
            "quoteDate": quote[0] if quote else "-",
            "quoteSource": quote[2] if quote else "-",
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
    for item in active_account_items:
        if item["valueCny"] is not None and total_mkt_cny > 0:
            item["weightPct"] = round(item["valueCny"] / float(total_mkt_cny) * 100, 2)
        else:
            item["weightPct"] = 0.0
    active_account_items.extend(r | {"valueCny": _q(r["valueCny"])} for r in household.get("observed_holdings", []))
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
        totals = monthly_totals[month]
        totals["count"] += 1
        if amount_cny is None:
            totals["missing"] += 1
        else:
            totals[row["type"]] += amount_cny
        expense_rows.append(row | {
            "month": month,
            "account": account_label(row["account_id"], store),
            "typeLabel": expense_type_label(row["type"]),
            "amountCny": _q(amount_cny),
        })
    monthly_expenses = []
    for month, totals in sorted(monthly_totals.items(), reverse=True):
        income, expense = totals["income"], totals["expense"]
        net = income - expense
        monthly_expenses.append({
            "month": month, "count": totals["count"], "incomeCny": _q(income), "expenseCny": _q(expense),
            "netCny": _q(net), "missing": totals["missing"],
            "rate": _q(net / income * 100, 1) if income and not totals["missing"] else None,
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

    # 5. Plans & Reconciliation (reverse chronological, active before closed on same date)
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
    stock = defaultdict(Decimal)
    pnl = defaultdict(Decimal)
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
            buckets[owner]["现金货币"] += decimal(r["amount"]) * fx
    active_holdings = active_holdings + household.get("observed_holdings", [])
    for r in active_holdings:
        acct = r.get("accountId", "")
        if not included(store, acct):
            continue
        owner = r.get("owner") or account_owner(store, acct)
        if r.get("cumCny") is not None:
            pnl[owner] += decimal(r["cumCny"])
        if r["valueCny"] is None or not r.get("sharesNum", 1):
            continue
        amount = decimal(r["valueCny"])
        stock[owner] += amount
        buckets[owner]["宽基指数" if r["code"] in broad_codes else "个股权益"] += amount
    resolved = list(products(store, market, through))
    for r in accounts:
        acct = r["account_id"]
        if acct in funds and r["amount_cny"] is not None:
            weights = policy.get("fund_lookthrough", {}).get(acct)
            if weights is None:
                continue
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
        items.append(dict(accountId=acct, owner=owner, account=account_label(acct, store),
                          name=pf["name"], assetClass=pf["asset_class"], category=pf["category"],
                          subAccount=pf["sub_account"], group=group, active=bool(amount and amount > ZERO),
                          valueCny=_q(amount), pnlCny=_q(rv["cum_pnl_cny"]), asOf=rv["as_of"], note=rv["note"]))
    # Preserve a lump-sum account as unclassified when no component balances exist.
    detailed = {key[0] for key in liquid_rows} | {r.get("accountId") for r in active_holdings}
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
        fx = market.fx(ccy, through)
        name = store.accounts.get(acct, {}).get("mmf_labels", {}).get(ccy, f"{ccy} 货币基金")
        items.append(dict(accountId=acct, owner=r.get("owner") or account_owner(store, acct), name=name,
                          account=account_label(acct, store), group="mmf", active=True, assetClass="现金货币",
                          valueCny=_q(decimal(r["amount"]) * fx) if fx else None, pnlCny=None, asOf=r["date"]))

    colors = {"现金货币": "#0e9f6e", "债券固收": "#6366f1", "宽基指数": "#1d5cff",
              "个股权益": "#d97706", "行业主题权益": "#e11d48", "黄金商品": "#ca8a04"}
    for parts in buckets.values():
        for label in parts:
            colors.setdefault(label, "#64748b")
    # Split rounding residuals at displayed precision, preserving family totals.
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
        product_pnl = ZERO
        for item in items:
            if item["owner"] in owners:
                product_pnl += decimal(item["pnlCny"] or 0)
                if item["active"]:
                    groups[item["group"]] += decimal(item["valueCny"] or 0)
        active = sum(groups.values(), ZERO)
        invest = stocks + active
        views[scope] = dict(debtRatioPct=round(float(debt / (net + debt) * 100), 1) if net + debt > ZERO else 0.0,
                            financialCny=_q(fin), propertyCny=_q(homes), debtCny=_q(debt),
                            mortgageCny=_q(mortgage), otherDebtCny=_q(debt-mortgage), homeEquityCny=_q(homes-mortgage),
                            grossCny=_q(net+debt), netWorthCny=_q(net), stocksCny=_q(stocks),
                            investTotalCny=_q(invest), fundBondActiveCny=_q(active), otherCashCny=_q(fin-invest),
                            stocksPnlCny=_q(stock_pnl), investPnlCny=_q(stock_pnl+product_pnl),
                            props=prop, debts=debts, debtCount=len(debts), assetCount=len(rows)-len(debts),
                            **{k+"Cny": _q(groups[k]) for k in ("fund", "gold", "mmf", "wmp", "otherFund")})
    return dict(householdAccounts=accounts, householdAllocation=alloc["all"]["items"],
                householdAllocTotalCny=alloc["all"]["totalCny"], allocByOwner=alloc, ownerViews=views,
                fundAndBondItems=items, fundAndBondActiveCny=views["all"]["fundBondActiveCny"],
                bondLookthroughCny=alloc["all"]["items"] and _q(buckets["all"]["债券固收"]) or 0,
                missingFx=sorted(missing_fx))


def render_dashboard_html(payload, *, inline_thread=False, report_prefix=""):
    """Self-contained dashboard. Escape ledger text and never embed it as executable script."""
    def esc(v):
        return html.escape(str(v if v is not None else "—"))

    def table(title, rows, fields):
        if not rows:
            return ""
        headers = "".join(f"<th>{esc(t)}</th>" for t in fields.values())
        body = "".join("<tr>" + "".join(f"<td>{esc(r.get(k))}</td>" for k in fields) + "</tr>" for r in rows)
        return f"<section><h2>{title}</h2><div><table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table></div></section>"

    members = payload["members"]
    scopes = [("all", "全家庭")]
    if len(members) > 1:
        scopes.extend((m["id"], m["name"]) for m in members)
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>财务看板</title>
<style>body{font:15px/1.6 system-ui;color:#193b40;background:#f2f6f5;max-width:1080px;margin:auto;padding:1rem}
h1{font-size:26px}h2{font-size:17px}strong{font-size:clamp(26px,5vw,44px);display:block}
section,article{background:white;border-radius:15px;padding:1rem;margin:1rem 0}article{background:#144747;color:white}
button{border:0;padding:.6rem 1rem;border-radius:1rem;background:white;margin-right:.5rem;cursor:pointer}
button[aria-pressed=true]{background:#207363;color:white}section div{overflow:auto}table{width:100%;border-collapse:collapse}
td,th{text-align:right;white-space:nowrap;padding:.6rem;font-variant-numeric:tabular-nums;border-bottom:1px solid #dae5e4}
td:first-child,th:first-child{text-align:left}th,small{color:#577578}a{color:#14635c}p{overflow-wrap:anywhere}</style>''',
             f'<h1>财务看板　<small>{esc(payload["asOf"])}</small></h1>']
    progress = payload.get("onboarding")
    if progress:
        parts.append(f'<aside>上手引导 · 已完成 {progress["completed"]}/6　'
                     f'<progress max="6" value="{progress["completed"]}"></progress>　'
                     f'{esc(progress["next_action"])}</aside>')
    if len(scopes) > 1:
        parts.append('<nav id="owner-switch">' + "".join(
            f'<button aria-pressed="{str(i == 0).lower()}" data-owner="{esc(k)}">{esc(name)}</button>'
            for i, (k, name) in enumerate(scopes)) + "</nav>")
    modules = payload["modules"]
    if payload["signals"]:
        parts.append(table("提醒与核验", payload["signals"], {"类别": "类别", "说明": "说明"}))
    for ident, label in scopes:
        view = payload["ownerViews"][ident]
        parts.append(f'<main data-view="{esc(ident)}" {"" if ident == "all" else "hidden"}>')
        if modules.get("networth"):
            parts.append(f'<article>{esc(label)} · 净资产（CNY）<strong>¥{view["netWorthCny"]:,.2f}</strong>'
                         f'金融资产 {view["financialCny"]:,.2f}　房产 {view["propertyCny"]:,.2f}　负债 {view["debtCny"]:,.2f}</article>')
            parts.append(table("资产与负债", [r for r in payload["householdAccounts"] if ident in ("all", r["owner"])],
                               dict(account="账户", basis="口径", amount_cny="金额（元）", note="说明")))
        if modules.get("portfolio"):
            parts.append(table("资产配置", payload["allocByOwner"][ident]["items"], dict(label="类别", valueCny="金额（元）", pct="占比 %")))
            for key, title in (("accountHoldings", "证券持仓"), ("fundAndBondItems", "基金及理财")):
                parts.append(table(title, [r for r in payload[key] if ident in ("all", r["owner"])],
                                   dict(account="账户", name="资产", valueCny="市值（元）", **({"cumCny":"累计损益"} if key=="accountHoldings" else {"pnlCny":"累计损益"}))))
        parts.append("</main>")
    if modules.get("portfolio"):
        summaries = (payload.get("performance") or {}).get("summaries", {})
        rows = []
        for label, data in summaries.items():
            row = dict(data, name=label)
            if data["xirr"] is None:
                reason = data.get("reason") or "缺少可求解的正负现金流"
                row.update(rate="尚未解锁", reason=reason + "。补齐期初或出入金、期末估值与汇率，观测满 30 天后重算 XIRR。")
                if data["data_status"] == "insufficient_data" and not data["cum_net_inflow_cny"] and not data["end_nav_cny"]:
                    row.update(cum_net_inflow_cny=None, end_nav_cny=None)
            else:
                row["rate"] = f'{data["xirr"]:.2%}'
            rows.append(row)
        parts.append(table("家庭投资表现", rows,
                           dict(name="组合", cum_net_inflow_cny="累计净投入", end_nav_cny="净值", total_pnl_cny="盈亏", rate="XIRR", reason="说明")))
        parts.append(table("成交流水", payload["allTrades"], dict(date="日期", account="账户", name="标的", side="方向", quantity="数量", price="价格")))
        parts.append(table("资金流水", payload["allFlows"], dict(date="日期", account="账户", type="类型", amount="金额", currency="币种")))
    if modules.get("expenses"):
        parts.append(table("收支", payload["expenseRows"], dict(date="日期", account="账户", typeLabel="方向", category="分类", amountCny="金额（元）")))
    if modules.get("plans"):
        parts.append(table("投资计划", payload["plans"], dict(date="日期", title="主题", status="状态")))
    if modules.get("insurance"):
        parts.append(table("保险", payload["policies"], dict(member="被保人", product="产品", status="状态")))
    for _, title, path in payload.get("periodArchives", []):
        parts.append(f'<a href="{esc(report_prefix + path)}">{esc(path.split("/")[-1])}</a> ')
    if len(scopes) > 1:
        parts.append('''<script>for(const b of document.querySelectorAll("button[data-owner]"))b.onclick=()=>{
for(const v of document.querySelectorAll("main"))v.hidden=v.dataset.view!==b.dataset.owner;
for(const t of document.querySelectorAll("button"))t.setAttribute("aria-pressed",t===b)}</script>''')
    return "".join(parts) + "</html>"
