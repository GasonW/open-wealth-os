"""Local onboarding. Re-evaluate evidence on every read, including after undo/pull."""
from datetime import date
import json

from .storage import FinanceError, atomic_write, decimal
from .workspace import write_json

STEPS = {
    "profile_and_sync": "确认成员、模块与协作方式，运行 fin onboard complete profile_and_sync",
    "accounts": "使用 fin account add 登记账户",
    "initial_assets": "使用 fin stage create 核对并提交首批资产",
    "first_dashboard": "运行 fin build 和 fin check，处理阻断项",
    "preferences": "确认基准与风险偏好，运行 fin onboard complete preferences 或 skip preferences",
    "patrol_and_connect": "确认巡检频率和接入方式，或运行 fin onboard skip patrol_and_connect",
}
OPTIONAL = {"preferences", "patrol_and_connect"}


def evidence(store, through):
    from .staging import normalize
    facts = set()
    for table, key in (("asset_snapshots", "date"), ("opening_balances", "date"),
                       ("wealth_holdings", "as_of"), ("trades", "trade_date")):
        for row in store.read(table):
            if row[key] > through or row.get("superseded_by"):
                continue
            try:
                normalize(store, table, row, "", existing=True)
            except (ValueError, ArithmeticError):
                continue
            facts.add(table)
            break
    return facts


def readiness(store, through, performance=None, facts=None):
    from .performance import annual_performance
    from .trades import load_positions
    if facts is None:
        facts = evidence(store, through)
    if performance is None and facts:
        try:
            trades, actions, flows, market, _ = load_positions(store, through)
            performance = annual_performance(store, trades, actions, flows, store.read("asset_snapshots"), market, through, diagnostics=True)
        except (ValueError, ArithmeticError):
            performance = None
    perf = performance or {}
    returns = perf.get("summaries", {}).get("全家庭合并", {}).get("xirr") is not None
    benchmarks = perf.get("portfolio", {}).get("benchmarks", perf.get("benchmarks", {}))
    comparison = bool(benchmarks) and all(b["alpha"] is not None for b in benchmarks.values())
    detail = bool(facts - {"asset_snapshots"})
    attribution = perf.get("attribution", {})
    timing = attribution.get("timing_gap") is not None
    tier = 4 if returns and comparison and timing and "trades" in facts else 3 if returns else 2 if detail else 1
    has_holdings = detail or any(r["type"] == "holding" and r["date"] <= through
                                  for r in store.read("asset_snapshots"))
    caps = dict(networth=bool(facts), holdings=has_holdings, xirr=returns, benchmarks=comparison,
                timing=timing, trade_review="trades" in facts)
    return dict(tier=f"tier{tier}", unlocked=[k for k, v in caps.items() if v],
                locked=[k for k, v in caps.items() if not v])


def onboard(store, operation="status", step=None, *, patrol=None, connect_via=None, through=None, performance=None):
    from .workflows import health_gate
    through = through or str(date.today())
    path = store.state / "onboarding.json"
    saved = json.loads(path.read_text()) if path.exists() and operation != "reset" else {}
    confirmations = saved.get("confirmations", {})
    skipped = set(saved.get("skipped", []))
    if operation in {"complete", "skip"}:
        if step not in STEPS or (operation == "skip" and step not in OPTIONAL):
            raise FinanceError("仅偏好和巡检接入步骤可跳过")
        skipped.discard(step)
        if operation == "skip":
            skipped.add(step)
            confirmations.pop(step, None)
    cfg = store.settings
    policy = store.config("cashflow_policy")
    profile = {k: cfg[k] for k in ("members", "enabled_modules", "storage_backend", "view_adapters", "git_sync")}
    prefs = dict(benchmarks=cfg["benchmarks"], single_stock_max_pct=cfg["single_stock_max_pct"],
                 target_cash_buffer_months=policy.get("target_cash_buffer_months"),
                 target_allocation=policy.get("target_allocation"))
    patrol_cfg = store.config("patrol")
    if operation == "complete" and step == "patrol_and_connect":
        if patrol:
            from .patrol import configuration
            patrol_cfg = configuration(store)
            patrol_cfg["frequency"] = patrol
            for name, schedule in patrol_cfg["schedules"].items():
                schedule["enabled"] = name == patrol
        if connect_via:
            patrol_cfg["connect_via"] = connect_via
        if patrol or connect_via:
            write_json(store.root / "config/patrol.json", patrol_cfg)
    options = {"profile_and_sync": profile, "preferences": prefs, "patrol_and_connect": patrol_cfg}
    facts = evidence(store, through)
    reasons = {}
    if (not cfg["members"] or not any(cfg["enabled_modules"].values())
            or cfg["storage_backend"] not in {"local", "git", "feishu"}):
        reasons["profile_and_sync"] = "缺少有效的成员、模块或后端"
    elif cfg["storage_backend"] == "git":
        from .remote_sync import remote_url
        if not cfg["git_sync"].get("enabled") or not remote_url(store.root):
            reasons["profile_and_sync"] = "请先绑定 Git 工作区"
    if not store.accounts:
        reasons["accounts"] = "尚未登记账户"
    if not facts:
        reasons["initial_assets"] = "未找到有效的期初、快照、产品或成交"
    dashboard = store.root / "reports/dashboard.html"
    if not facts or not dashboard.is_file() or not dashboard.stat().st_size:
        reasons["first_dashboard"] = "缺少初始资产或看板"
    else:
        try:
            blockers = health_gate(store, through)["阻断项"]
            if blockers:
                reasons["first_dashboard"] = "；".join(b["说明"] for b in blockers)
        except (ValueError, ArithmeticError) as exc:
            reasons["first_dashboard"] = str(exc)
    if (not prefs["benchmarks"] or not prefs["target_allocation"] or prefs["target_cash_buffer_months"] is None
            or decimal(prefs["target_cash_buffer_months"]) < 0 or not 0 < decimal(prefs["single_stock_max_pct"]) <= 100):
        reasons["preferences"] = "请配置宽基、集中度、安全垫和目标比例"
    if (patrol_cfg.get("frequency") not in {"daily", "weekly", "monthly", "annual", "off"}
            or not patrol_cfg.get("connect_via")):
        reasons["patrol_and_connect"] = "请指定 --patrol 与 --connect-via"
    if operation == "complete" and step not in reasons and step in options:
        confirmations[step] = options[step]
    steps = {}
    for key, action in STEPS.items():
        reason = reasons.get(key, "")
        if key in skipped:
            status, reason = "skipped", ""
        elif reason:
            previous = saved.get("steps", {}).get(key, {}).get("status")
            status = "blocked" if (step == key or previous in {"completed", "blocked"} or
                                   (key == "first_dashboard" and facts and dashboard.is_file())) else "pending"
        elif key in options and confirmations.get(key) != options[key]:
            status, reason = "partial", "请确认当前配置"
        else:
            status = "completed"
        steps[key] = dict(status=status, reason=reason, next_action=action)
    remaining = [k for k in STEPS if steps[k]["status"] not in {"completed", "skipped"}]
    next_step = remaining[0] if remaining else None
    result = dict(steps=steps, completed=6-len(remaining), next_step=next_step,
                  next_action=STEPS.get(next_step, "fin diagnose"),
                  **readiness(store, through, performance, facts))
    write_json(path, dict(result, confirmations=confirmations, skipped=sorted(skipped)))
    local = store.root / "vault"
    if local.is_dir() and not local.is_symlink():
        lines = ["# 上手引导", "", f"已完成 {result['completed']}/6 · {result['tier']}", ""]
        for key, value in steps.items():
            mark = "x" if value["status"] == "completed" else " "
            lines.append(f"- [{mark}] {key} · {value['status']} · {value['reason'] or STEPS[key]}")
        atomic_write(local / "00_上手引导_Checklist.md", "\n".join(lines) + "\n")
    if step:
        result.update(step=step, status=steps[step]["status"], reason=steps[step]["reason"])
    return result
