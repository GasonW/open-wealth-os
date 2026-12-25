"""Freshness and renewal checks against the local ledger as of a report date."""
from calendar import monthrange
from datetime import date
import json

from .i18n import account_label, asset_display
from .market_calendar import CLOSE, expected_session
from .market_health import benchmark_health

FRESHNESS_CATEGORY = "数据新鲜度"
DEFAULT_THRESHOLDS = {
    "funds_snapshot_days": 35,
    "broker_snapshot_days": 45,
    "statement_feed_days": 45,
    "market_quote_days": 7,
    "policy_renewal_days": 30,
    "expense_gap_day_of_month": 10,
}
SNAPSHOT_TYPES = {"account_net", "account_display", "holding", "cash", "mmf"}
from .accounts import statement_feeds, brokerage_accounts


def freshness_report(store, snapshots, manifest, positions, market, policies, expenses, through):
    through = str(through)
    today = date.fromisoformat(through)
    limits = DEFAULT_THRESHOLDS | store.config("cashflow_policy").get("freshness_thresholds", {})
    items = []
    modules = store.settings["enabled_modules"]
    enabled = {k for k, v in store.accounts.items() if modules.get("portfolio" if v["include_in_portfolio"] else "networth")}
    feeds = {k: v for k, v in statement_feeds(store).items() if k in enabled and modules.get("portfolio")}
    if not modules.get("insurance"):
        policies = []


    def add(category, target, label, observed, days, limit, status, detail):
        items.append({
            "category": category, "target": target, "label": label, "latest_date": observed,
            "age_days": days, "threshold_days": limit, "status": status, "detail": detail,
        })

    def observation(category, target, label, day, limit, action, *, period=None):
        age = (today - day).days if day else None
        status = "缺失" if day is None else "已过期" if age > limit else "新鲜"
        observed = period or (day.isoformat() if day else None)
        detail = (f"{label}最近记录为 {observed}（{age} 天前），{action}"
                  if status == "已过期" else f"{label}缺少记录，{action}" if status == "缺失"
                  else f"{label}最近记录为 {observed}")
        add(category, target, label, observed, age, limit, status, detail)

    active = {(account, venue, code, currency) for (account, venue, code, currency), p in positions.items()
              if p.shares > 0 and account in enabled and modules.get("portfolio")}
    observed_accounts = {account for account, *_ in active}
    observed_currencies = {currency for *_, currency in active}
    latest = {}
    for row in snapshots:
        account = row["account_id"]
        if (row["date"] > through or row["type"] not in SNAPSHOT_TYPES
                or account not in enabled):
            continue
        observed_accounts.add(account)
        if row["verification_status"].startswith("verified_"):
            latest[account] = max(latest.get(account, ""), row["date"])
    observed_currencies.update(
        row["currency"] for row in snapshots
        if row["date"] == latest.get(row["account_id"]) and row["type"] in SNAPSHOT_TYPES
        and row["verification_status"].startswith("verified_")
    )
    for account in sorted(observed_accounts):
        limit = store.accounts[account]["freshness_days"] or limits[
            "broker_snapshot_days" if account in brokerage_accounts(store) else "funds_snapshot_days"]
        day = date.fromisoformat(latest[account]) if account in latest else None
        observation("账户快照", account, f"{account_label(account, store)}快照", day, limit, "请补录已核验快照")

    periods = {}
    for row in manifest:
        provider, period = row["provider"], row["period"]
        candidates = [key for key, value in feeds.items() if value == provider]
        account = row.get("account_id") or (candidates[0] if len(candidates) == 1 else "")
        if account not in candidates or row["status"] not in {"ingested", "legacy_audited"}:
            continue
        try:
            start = date.fromisoformat(period + "-01" if len(period) == 7 else period.split("..")[-1])
        except ValueError:
            continue
        if start > today:
            continue
        end = start.replace(day=monthrange(start.year, start.month)[1]) if len(period) == 7 else start
        periods[account] = max(periods.get(account, (date.min, "")), (min(end, today), period))
    for account, provider in feeds.items():
        day, period = periods.get(account, (None, None))
        observation("邮件结单", account, f"{account_label(account, store)}邮件结单", day,
                    limits["statement_feed_days"], "请检查邮箱结单同步并补齐缺月", period=period)

    current = today == date.today()
    sessions = {}
    for venue, code, currency in sorted({key[1:] for key in active}):
        quote = market.price((venue, code, currency), through)
        if current and venue in CLOSE:
            if venue not in sessions:
                sessions[venue] = expected_session(venue, today, store.market_calendar)
            expected = sessions[venue]
            observation("持仓报价", f"{venue}:{code}", f"{asset_display(store, code, venue)}报价",
                        date.fromisoformat(quote[0]) if quote else None, (today - expected).days,
                        f"{venue}应到 {expected}，请刷新行情")
            items[-1]["expected"] = str(expected)
            continue
        observation("持仓报价", f"{venue}:{code}", f"{asset_display(store, code, venue)}报价",
                    date.fromisoformat(quote[0]) if quote else None, limits["market_quote_days"], "请刷新行情")
    benchmarks = {}
    if current and modules.get("portfolio") and (active or store.read("benchmark_quotes") or
                                                  store.read("opening_balances") or store.read("trades")):
        benchmarks = benchmark_health(store, today)
        for key, check in benchmarks.items():
            latest = check["latest_date"]
            age = (today - date.fromisoformat(latest)).days if latest else None
            note = check["detail"] + ("" if check["usable"] else "，当期对比暂停")
            add("宽基行情", key, key + " 复权行情", latest, age, None, check["status"], note)
            items[-1]["expected"] = check["expected"]
    if current and modules.get("portfolio"):
        try:
            events = json.loads((store.state / "event-check.json").read_text())
            age = (today - date.fromisoformat(events["day"])).days
            failures = int(events["failed"])
        except (OSError, ValueError, TypeError, KeyError):
            pass
        else:
            if failures and age >= 0:
                note = f'{events["day"]} 分红与拆股检查有 {failures} 次来源查询失败，可能遗漏公司行动'
                add("公司行动查询", "events", "分红与拆股检查", events["day"], age, None, "待更新", note)
    for currency in sorted(observed_currencies - {"CNY"}):
        fx = market.fx_observation(currency, through)
        observation("汇率", currency, f"{currency}/CNY 汇率", date.fromisoformat(fx[0]) if fx else None,
                    limits["market_quote_days"], "请补齐汇率")

    active_policies = sorted((row for row in policies if row["status"] != "终止"), key=lambda row: row["id"])
    if modules.get("insurance") and not active_policies:
        add("保险保障", "coverage", "保单登记", None, None, limits["policy_renewal_days"], "缺失", "未登记在跟踪保单")
    for row in active_policies:
        # The existing ledger represents policy deadlines in renewal_date.
        deadline = min(filter(None, (row.get("end_date"), row.get("renewal_date"))), default=None)
        days_left = (date.fromisoformat(deadline) - today).days if deadline else None
        limit = limits["policy_renewal_days"]
        label = " · ".join(filter(None, (row.get("member"), row.get("product"), row["category"]))) or "保单"
        if days_left is not None and days_left < 0:
            status, detail = "已过期", f"{label}已超过续保或保障截止日 {deadline}，请核对续保和保障状态"
        elif days_left is not None and days_left <= limit:
            status, detail = "待更新", f"{label}将于 {deadline} 到达续保或保障截止日（剩余 {days_left} 天），请核对续保安排"
        elif row["status"] in {"待续保", "待核验"}:
            status, detail = "待更新", f"{label}{row['status']}，请核实保单状态和保障期限"
        elif row["category"] == "企业团险/补充医疗" and not deadline:
            status, detail = "新鲜", f"{label}随在职有效（无固定续保日）"
        elif not row.get("renewal_date"):
            status, detail = "待更新", f"{label}缺续保日期，请补录"
        elif deadline:
            status, detail = "新鲜", f"{label}续保或保障截止日为 {deadline}"
        else:
            status, detail = "缺失", f"{label}缺续保或保障截止日，请补录"
        add("保险保障", row["id"], label, deadline, -days_left if days_left is not None else None,
            limit, status, detail)

    if modules.get("expenses"):
        month = through[:7]
        month_rows = [row["date"] for row in expenses if row["type"] == "expense" and month + "-01" <= row["date"] <= through]
        last_expense = max(month_rows, default=None)
        limit = limits["expense_gap_day_of_month"]
        if last_expense:
            age = (today - date.fromisoformat(last_expense)).days
            add("支出记录", month, "当月支出", last_expense, age, limit, "新鲜", f"当月已登记 {len(month_rows)} 笔支出")
        else:
            status = "待更新" if today.day >= limit else "缺失"
            add("支出记录", month, "当月支出", None, None, limit, status, "当月尚无支出记录，请核对是否漏记")
    urgent = [
        row for row in items
        if row["status"] == "已过期"
        or (row["category"] in {"宽基行情", "持仓报价"} and row["status"] == "缺失")
        or (row["category"] == "宽基行情" and benchmarks[row["target"]].get("conflict"))
        or row["category"] == "公司行动查询"
        or (row["category"] == "保险保障" and row["status"] == "待更新"
            and row["age_days"] is not None and row["age_days"] >= -14)
    ]
    return {
        "through": through,
        "benchmarks": benchmarks,
        "items": items,
        "alerts": [row["detail"] for row in items if row["status"] in {"已过期", "待更新"}
                   or row["status"] == "缺失" and row["category"] in {"宽基行情", "持仓报价"}],
        "urgent_items": urgent,
        "urgent_alerts": [row["detail"] for row in urgent],
    }
