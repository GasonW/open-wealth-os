"""Deterministic, Agent-friendly workflows and unified health gates."""
from __future__ import annotations

from datetime import date, timedelta

from .cloud import post_write_sync, pre_pull
from .events import PENDING, event_view
from .freshness import freshness_report
from .i18n import account_label, asset_display, normalize_plan_status
from .mail import fetch_mail
from .accounts import gate_active
from .notify import _unpack_statements
from .plans import inventory
from .reconcile_audit import audit_messages, reconcile_audit
from .reconcile_gaps import GAP_CATEGORY, gap_alerts
from .reports import build, gap_rows
from .signals import gap_matches
from .statements import import_pdfs, local_statement
from .storage import FinanceError, icloud_files, ticker
from .trades import GATE_VIOLATION, load_positions
from .weekly_curve import weekly_household_series


def lifecycle_closeouts(store, positions, cards) -> list[dict]:
    """Find closed holdings that still carry active watchpoints or unclosed trade plans."""
    open_codes = {code for (_, _, code, _), pos in positions.items() if pos.shares > 0}
    items = []

    watchpoints = (store.config("watchpoints") or {}).get("holdings") or {}
    for code, point in sorted(watchpoints.items()):
        if code not in open_codes:
            market = point.get("market", "")
            items.append({
                "类别": "生命周期收口",
                "对象": f"watchpoint:{code}",
                "说明": f"{asset_display(store, code, market)} 已清仓，但 watchpoints.json 仍保留观察锚点，建议清理",
            })

    for plan_id, (path, fields, _) in sorted(cards.items()):
        status = normalize_plan_status(fields.get("status", ""))
        if status not in {"frozen", "active"}:
            continue
        raw_tickers = fields.get("tickers") or []
        market = fields.get("market") or ""
        normalized = []
        for raw in raw_tickers:
            try:
                normalized.append(ticker(raw, market) if market else str(raw).upper())
            except FinanceError:
                normalized.append(str(raw).upper())
        if normalized and not any(code in open_codes for code in normalized):
            items.append({
                "类别": "生命周期收口",
                "对象": f"plan:{plan_id}",
                "说明": f"决策卡 {path.stem}（{plan_id}）涉及标的均已清仓，建议补写复盘并标记结案",
            })
    return items


def health_gate(store, through: str | date | None = None) -> dict:
    """Single deterministic health assessment and next-action contract for Agents."""
    today = date.fromisoformat(str(through)) if through else date.today()
    day_str = today.isoformat()
    trades, actions, flows, market, positions = load_positions(store, day_str)
    snapshots = store.read("asset_snapshots")
    manifest = store.read("sources_manifest")
    policies = store.read("insurance_policies")
    expenses = store.read("expenses")
    cards = inventory(store) if store.vault.is_dir() else {}
    gaps = gap_rows(snapshots, trades, actions, flows, market, day_str, store)
    audit = reconcile_audit(trades, flows, snapshots, market, day_str, store=store, actions=actions)
    freshness = freshness_report(store, snapshots, manifest, positions, market, policies, expenses, day_str)
    gap_info = gap_alerts(store, flows, snapshots, market, day_str)
    weekly = weekly_household_series(store, day_str, trades=trades, actions=actions, flows=flows, snapshots=snapshots, market=market)
    pending_events = [r for r in event_view(store, store.read("corporate_events"), day_str) if r["status"] in PENDING]
    pending_icloud, conflicts = icloud_files(store.vault) if store.vault.is_dir() else (set(), set())
    closeouts = lifecycle_closeouts(store, positions, cards)

    blockers = []
    attention = []
    next_actions = []

    def add_action(cmd: str):
        if cmd not in next_actions:
            next_actions.append(cmd)

    # 1. Hard P0 audit & reconciliation blockers
    for issue in audit["异常项"]["统一审计"]:
        blockers.append({"类别": "统一审计", "代码": issue["code"], "说明": issue["message"]})
        if issue["code"] in {"A01", "A02", "A05"}:
            add_action("fin audit # 核查快照覆盖与账户净值勾稽")
    for message in audit_messages(store, audit, trades):
        if not message.startswith("P0 "):
            blockers.append({"类别": "资金与划转对账", "说明": message})
            add_action("fin audit")

    pending_pdfs = sorted(r["source_alias"] for r in manifest if r["type"] == "pdf" and r["status"] == "pending")
    for alias in pending_pdfs:
        blockers.append({"类别": "待核验PDF", "说明": f"PDF 结单待核验：{alias}"})
        add_action("fin workflow statements --no-mail")

    violations = [r for r in trades if gate_active(store, r["trade_date"]) and r["plan_id"] == GATE_VIOLATION and r["trade_date"] <= day_str]
    if violations:
        ids = "、".join(r["id"] for r in sorted(violations, key=lambda r: (r["trade_date"], r["id"])))
        blockers.append({"类别": "门禁违规", "说明": f"{len(violations)} 笔成交待补决策卡：{ids}"})

    for account, code, _, _, diff, snap_day in gaps:
        if not gap_matches(diff):
            blockers.append({
                "类别": "持仓对账",
                "说明": f"{account_label(account, store)} {asset_display(store, code)} 股数差额 {diff}（{snap_day}）",
            })

    from .reports import household_assets
    from .valuation import verified_snapshots
    from .wealth import products
    from .storage import decimal

    household = household_assets(store, snapshots, positions, market, day_str)
    if household.get("incomplete"):
        blockers.append({
            "类别": "缺失估值",
            "说明": f"以下账户缺报价或汇率无法估值：{'、'.join(household.get('missing_accounts') or [])}",
        })
        add_action("fin refresh-market && fin build")

    # Per-account sub-item reconciliation check (catch stale product rows vs account_net)
    net_snaps = verified_snapshots(snapshots, "account_net", day_str)
    cash_snaps = verified_snapshots(snapshots, "cash", day_str)
    mmf_snaps = verified_snapshots(snapshots, "mmf", day_str)
    prod_rows = list(products(store, market, day_str))
    for acct, cfg in sorted(store.accounts.items()):
        if cfg.get("accounting_mode") != "snapshot_only" or acct not in net_snaps:
            continue
        net_row = net_snaps[acct]
        net_fx = market.fx(net_row["currency"], day_str)
        if net_fx is None:
            continue
        net_cny = decimal(net_row["amount"]) * net_fx
        sub_cny = decimal(0)
        has_sub = False
        stale_prods = []
        for (a, ccy), r in cash_snaps.items():
            if a == acct:
                fx = market.fx(ccy, day_str)
                if fx is not None:
                    sub_cny += decimal(r["amount"]) * fx
                    has_sub = True
        for (a, ccy), r in mmf_snaps.items():
            if a == acct:
                fx = market.fx(ccy, day_str)
                if fx is not None:
                    sub_cny += decimal(r["amount"]) * fx
                    has_sub = True
        for pf, rv in prod_rows:
            if pf["account_id"] == acct and rv.get("value_cny") is not None:
                sub_cny += rv["value_cny"]
                has_sub = True
                if pf["as_of"] < net_row["date"] and pf["valuation_mode"] == "manual_value":
                    stale_prods.append(f'{pf["id"]}({pf["name"]})')
        if has_sub and abs(net_cny - sub_cny) > decimal("500"):
            diff_val = net_cny - sub_cny
            stale_hint = f"；落后于总览的手工产品：{'、'.join(stale_prods[:3])}" if stale_prods else ""
            attention.append({
                "类别": "账户明细差额",
                "优先级": "关注",
                "目标": acct,
                "账户": acct,
                "状态": "存在差额",
                "说明": f'{account_label(acct, store)} 总览快照（{net_row["date"]}）与子项合计差额 ¥{diff_val:+,.2f}{stale_hint}',
            })

    # 2. Actionable non-blocking attention items
    for item in gap_info["open_items"]:
        attention.append({
            "类别": GAP_CATEGORY,
            "优先级": "紧急" if item["urgent"] else "关注",
            "目标": item["id"],
            "账户": item["account_id"],
            "状态": "已到期" if item["overdue"] else "待补录",
            "说明": item["detail"],
        })
        add_action("核对并补录待平账快照后运行 fin gap resolve <ID>")
    for risk in gap_info["auto_deposit_risks"]:
        attention.append({
            "类别": GAP_CATEGORY,
            "优先级": "紧急",
            "目标": risk["id"],
            "账户": risk["account_id"],
            "状态": "疑似双计",
            "说明": risk["detail"],
        })
        add_action("核实跨户资金来源并补录关联账户快照（fin snapshot add）")
    recent_anom = weekly.get("recentAnomaly")
    if recent_anom:
        attention.append({
            "类别": "资产周度异动",
            "优先级": "紧急",
            "目标": recent_anom["week"],
            "状态": "异常波动",
            "说明": f'{recent_anom["week"]}（{recent_anom["date"]}）{recent_anom["anomalyNote"]}',
        })
        add_action("fin networth-weekly # 复核家庭资产周度异动原因")

    for rel in sorted(conflicts):
        attention.append({"类别": "iCloud冲突", "说明": f"存在 iCloud 冲突副本待核对清理：{rel}"})
        add_action("核对并清理 iCloud 冲突副本后运行 fin build")
    for rel in sorted(pending_icloud):
        attention.append({"类别": "iCloud未下载", "说明": f"iCloud 文件尚未下载到本地：{rel}"})

    for item in freshness["items"]:
        if item["status"] in {"已过期", "待更新", "缺失"}:
            attention.append({
                "类别": "数据新鲜度",
                "优先级": "紧急" if item["status"] == "已过期" else "关注",
                "目标": item["target"],
                "状态": item["status"],
                "说明": item["detail"],
            })
            if item["category"] == "保险保障":
                add_action("与用户核实临期保单续保状态后运行 fin policy upsert")
            elif item["category"] == "邮件结单":
                add_action("fin workflow statements")
            elif item["category"] in {"持仓报价", "汇率"}:
                add_action("fin refresh-market && fin build")
            elif item["category"] == "宽基行情":
                add_action("fin market-health")
                add_action("fin refresh-market --benchmarks-only && fin build")
            elif item["category"] == "公司行动查询":
                add_action("fin event refresh && fin build")
            elif item["category"] == "账户快照":
                add_action("fin snapshot add ...")

    if pending_events:
        ex_waiting = [e for e in pending_events if e["status"] == "ex_pending_statement"]
        announced = [e for e in pending_events if e["status"] == "announced"]
        if ex_waiting:
            attention.append({"类别": "分红待核销", "说明": f"{len(ex_waiting)} 笔已除息公司行动待结单核销"})
            add_action("fin workflow statements")
        if announced:
            attention.append({"类别": "分红已公告", "说明": f"{len(announced)} 笔已公告待除息公司行动"})

    attention.extend(closeouts)
    # Delivery reminders are independent of ledger health.
    state = "BLOCKED" if blockers else ("WARN" if attention else "OK")
    from .patrol import overdue
    for label in overdue(store, today):
        attention.append({"类别": "巡检逾期", "说明": f"{label} 到期未完成，请运行 fin patrol run --cadence due"})
        add_action("fin patrol run --cadence due")

    return {
        "截至": day_str,
        "健康状态": state,
        "宽基行情": {k: {field: row[field] for field in ("latest_date", "expected", "status", "verification", "usable")}
                   for k, row in freshness["benchmarks"].items()},
        "阻断项": blockers,
        "需关注项": attention,
        "需立即关注": attention,
        "建议下一步": next_actions,
        "摘要计数": {
            "阻断总数": len(blockers),
            "关注总数": len(attention),
            "P0审计异常": len(audit["异常项"]["统一审计"]),
            "待核验PDF": len(pending_pdfs),
            "iCloud冲突": len(conflicts),
            "数据新鲜度异常": sum(1 for i in freshness["items"] if i["status"] in {"已过期", "待更新", "缺失"}),
            "口径待补录": len(gap_info["open_items"]) + len(gap_info["auto_deposit_risks"]),
            "周度资产异动": 1 if recent_anom else 0,
            "待核销公司行动": len(pending_events),
            "待收口生命周期": len(closeouts),
        },
    }


def post_write_summary(store, today: date | None = None) -> dict:
    """Compact audit & lifecycle gate attached to write commands."""
    gate = health_gate(store, today or date.today())
    closeouts = [item["说明"] for item in gate["需关注项"] if item["类别"] == "生命周期收口"]
    return {
        "健康状态": gate["健康状态"],
        "通过": len(gate["阻断项"]) == 0,
        "阻断项": [item["说明"] for item in gate["阻断项"]],
        "需收口项": closeouts,
        "建议下一步": gate["建议下一步"][:3],
    }


def sync_statements_workflow(
    store,
    *,
    since: str | None = None,
    provider: str = "all",
    account=None,
    sync_mail: bool = True,
    rebuild: bool = True,
    push_mode: str = "off",
    today: date | None = None,
) -> dict:
    """One-command deterministic workflow: pull mail -> unpack ZIP -> import PDF+snapshots -> build -> audit -> sync."""
    today = today or date.today()
    since_day = since or (today - timedelta(days=30)).isoformat()
    steps = []
    warnings = []
    mail_results = {}

    pull_info = pre_pull(store, push_mode=push_mode)
    if pull_info:
        steps.append({"步骤": "写前拉取远端", "结果": pull_info})

    if sync_mail:
        mail_results = fetch_mail(store, since_day, provider)
        steps.append({"步骤": "拉取邮箱结单", "结果": mail_results})

    folder = store.root / "raw" / "statements"
    import_report = {"文件重复": 0, "文件导入": 0, "文件待核验": [], "新增": 0, "升级": 0, "重复": 0, "新增资金流水": 0, "新增快照": 0}
    if folder.is_dir():
        _unpack_statements(folder, warnings, store=store)
        if any(p.suffix.lower() == ".pdf" and local_statement(p) for p in folder.rglob("*")):
            import_report = import_pdfs(store, folder, account=account)
            steps.append({"步骤": "PDF解析与快照提取", "结果": import_report})
        else:
            steps.append({"步骤": "PDF解析与快照提取", "结果": "无本地待解析 PDF"})
    else:
        steps.append({"步骤": "PDF解析与快照提取", "结果": "未配置本地 raw/statements 目录"})

    if rebuild and store.vault.is_dir():
        build_res = build(store, None, today.isoformat()[:7], today)
        warnings.extend(build_res.get("同步告警") or ())
        steps.append({"步骤": "重算月度与全景看板", "结果": {"HTML数": len(build_res["HTML看板"]), "同步告警": build_res["同步告警"]}})

    gate = health_gate(store, today)
    steps.append({"步骤": "统一审计与健康门禁", "结果": gate["摘要计数"]})

    synced = None
    if push_mode != "off":
        if gate["阻断项"]:
            warnings.append("存在审计阻断项，已暂停自动推送远端，请先核查")
            synced = {"状态": "存在阻断项，已跳过自动推送", "已推送远端": False}
        elif import_report["文件导入"] or import_report["新增快照"]:
            synced = post_write_sync(
                store,
                message=f"chore(statement): 导入 {import_report['文件导入']} 份结单并自动核验快照",
                push_mode=push_mode, rebuild=rebuild,
            )
        else:
            synced = {"状态": "无新增结单变更，无需推送", "已推送远端": False}

    return {
        "workflow": "sync_statements",
        "截至": today.isoformat(),
        "健康状态": gate["健康状态"],
        "执行步骤": steps,
        "结单结果": import_report,
        "阻断项": gate["阻断项"],
        "需关注项": gate["需关注项"],
        "建议下一步": gate["建议下一步"],
        "过程告警": list(dict.fromkeys(warnings)),
    } | ({"云端同步": synced} if synced is not None else {})
