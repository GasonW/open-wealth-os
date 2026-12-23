"""Pure as-of evaluation. All percentages in patrol.json are percentage points."""
from datetime import date, timedelta
from hashlib import sha256

from .cashflow_review import cashflow_review
from .freshness import freshness_report
from .reconcile_audit import audit_messages, reconcile_audit
from .reconcile_gaps import gap_alerts
from .reports import expense_summary
from .storage import MARKETS, decimal
from .trades import load_positions
from .watchpoints import holding_observations
from .weekly_curve import weekly_household_series

MODULES = {
    "portfolio_risk": {"portfolio", "networth"},
    "stock_watchpoints": {"portfolio"},
    "data_freshness": {"portfolio", "networth", "expenses", "insurance"},
    "cashflow_budget": {"expenses"},
    "insurance_renewal": {"insurance"},
    "reconcile_audit": {"portfolio", "networth"},
}


def domains(store, cfg):
    enabled = {k for k, v in store.settings["enabled_modules"].items() if v}
    return [key for key in cfg["enabled_domains"] if MODULES[key] & enabled]


def evaluate(store, cfg, today):
    day = str(today)
    active = domains(store, cfg)
    modules = store.settings["enabled_modules"]
    rules = cfg["rules"]
    signals, summary, by_period = {}, {}, {}

    def add(rule, target, detail):
        key = f"{rule}:{target}"
        signals[key] = dict(rule_key=key, detail=detail)

    if not active:
        return [], summary, by_period
    trades, actions, flows, market, positions = load_positions(store, day)
    snaps = store.read("asset_snapshots")
    policies = store.read("insurance_policies") if modules.get("insurance") else []
    expenses = store.read("expenses") if modules.get("expenses") else []
    if "data_freshness" in active:
        result = freshness_report(store, snaps, store.read("sources_manifest"), positions,
                                  market, policies, expenses, day)
        for item in result["items"]:
            if item["status"] == "新鲜":
                continue
            if item["category"] == "保险保障" and item["latest_date"]:
                continue  # Renewal windows have their own thresholds.
            add("data_freshness", item["category"] + ":" + item["target"], item["detail"])
    if "insurance_renewal" in active:
        for row in policies:
            if row["status"] == "终止" or not row["renewal_date"]:
                continue
            left = (date.fromisoformat(row["renewal_date"]) - today).days
            window = min((d for d in rules["policy_renewal_advance_days"] if left <= d), default=None)
            if window is not None:
                timing = f"剩余 {left} 天" if left >= 0 else f"已逾期 {-left} 天"
                add("policy_renewal_advance_days", f'{row["id"]}:{window}',
                    f'{row["product"]} 续保日 {row["renewal_date"]}，{timing}')
    if "reconcile_audit" in active:
        if modules.get("portfolio"):
            audit = reconcile_audit(trades, flows, snaps, market, day, store=store, actions=actions)
            for msg in audit_messages(store, audit, trades):
                add("reconcile_audit", sha256(msg.encode()).hexdigest()[:16], msg)
        if modules.get("networth"):
            gaps = gap_alerts(store, flows, snaps, market, day)
            for item in gaps["open_items"] + gaps["auto_deposit_risks"]:
                if item.get("created_at", "") <= day:
                    add("reconcile_audit", item["id"], item["detail"])
    risk = "portfolio_risk" in active
    if risk and modules.get("networth"):
        point = weekly_household_series(store, day, max_weeks=2, trades=trades, actions=actions,
                                        flows=flows, snapshots=snaps, market=market)["latest"] or {}
        change = point.get("wowNetWorthPct")
        if point:
            summary["净资产 CNY"] = point["netWorthCny"]
        if change is not None and not point.get("scopeChanged"):
            summary["净资产周环比 %"] = change
            if abs(change) >= rules["weekly_networth_anomaly_pct"]:
                add("weekly_networth_anomaly_pct", point["week"], f"净资产周环比 {change:+.2f}%")
    if "cashflow_budget" in active or (risk and modules.get("portfolio") and modules.get("networth")):
        review = cashflow_review(store, today=today)
        data = review["全景家庭财务与资金路由"]
        if "cashflow_budget" in active:
            starts = dict(daily=today, weekly=today - timedelta(days=today.weekday()),
                          monthly=today.replace(day=1), annual=today.replace(month=1, day=1))
            for name, start in starts.items():
                totals, _, count, missing = expense_summary(expenses, market, str(start), day)
                by_period[name] = {"统计起日": str(start), "收支笔数": count,
                                   "期间收入 CNY": str(totals["income"]), "期间支出 CNY": str(totals["expense"]),
                                   "未折算笔数": len(missing)}
            months = data["安全垫覆盖月数"]
            if months is not None and modules.get("networth"):
                summary["安全垫月数"] = f"{months:.2f}"
                if months < decimal(rules["min_cash_buffer_months"]):
                    add("min_cash_buffer_months", "cash", f"现金安全垫仅覆盖 {months:.2f} 个月")
        if risk and modules.get("portfolio") and modules.get("networth"):
            for label, row in data["配置对比"].items():
                drift = row["偏离"]
                if drift is not None and abs(drift * 100) >= decimal(rules["allocation_drift_pct"]):
                    add("allocation_drift_pct", label, f"{label}偏离目标 {drift * 100:+.2f} 个百分点")
    if modules.get("portfolio") and (risk or "stock_watchpoints" in active):
        rows = holding_observations(store, positions, market, day)
        total = sum(r["value_cny"] or 0 for r in rows) if all(r["value_cny"] is not None for r in rows) else None
        summary["持仓数"] = len(rows)
        broad = store.config("cashflow_policy").get("broad_index_codes", [])
        points = store.config("watchpoints").get("holdings", {})
        for row in rows:
            venue, code, price = row["market"], row["code"], row["price"]
            key = venue + ":" + code
            if "stock_watchpoints" in active:
                point = points.get(code, {})
                if point.get("deadline") and day >= point["deadline"]:
                    add("deadline", key, f"{key} 观察窗口到期")
                for field, label in (("stop_price", "止损"), ("trim_price", "减仓"), ("add_price", "加仓")):
                    if price is not None and point.get(field):
                        limit = decimal(point[field])
                        if (price >= limit if field == "trim_price" else price <= limit):
                            add(field, key, f"{key} 现价 {price} 触及{label}线 {limit}")
            if price is None:
                continue
            history = {d: p for d, p, _ in market.quotes[venue, code, MARKETS[venue]] if d <= day}
            if "stock_watchpoints" in active and len(history) >= 2 and row["quote_date"] == day:
                move = (price / list(history.values())[-2] - 1) * 100
                if abs(move) >= decimal(rules["daily_price_move_pct"]):
                    add("daily_price_move_pct", key, f"{key} 较前一报价日涨跌 {move:+.2f}%")
            if risk and history:
                drawdown = (1 - price / max(history.values())) * 100
                if drawdown >= decimal(rules["holding_drawdown_alert_pct"]):
                    add("holding_drawdown_alert_pct", key, f"{key} 较历史报价峰值回撤 {drawdown:.2f}%")
            if risk and total and code not in broad:
                weight = row["value_cny"] / total * 100
                if weight > decimal(rules["single_stock_max_pct"]):
                    add("single_stock_max_pct", key, f"{key} 占证券市值 {weight:.2f}%")
    return [signals[k] for k in sorted(signals)], summary, by_period
