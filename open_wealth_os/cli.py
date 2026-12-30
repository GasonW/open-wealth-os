"""Single entry point for local bookkeeping and reporting."""
import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

from . import commands, home, notes, updater
from .briefs import context, dictionary, redteam, status
from .cashflow_review import cashflow_review
from .cloud import cloud_sync, post_write_sync, pre_pull
from .counterfactual import counterfactual_report, hold_review
from .events import PENDING, confirm_event, reconcile_events, refresh_events, upsert_event
from .freshness import freshness_report
from .notify import run_watch
from .pulse import pulse
from .watchpoints import PLAYBOOKS, list_radar, list_watchpoints, set_radar, set_watchpoint
from .i18n import (
    effective_category_aliases, normalize_account, normalize_side,
    remove_alias, upsert_category_alias, upsert_date_alias,
)
from .market import MarketData, refresh, refresh_benchmarks
from .market_health import benchmark_health
from .performance import performance_report
from .plans import check, freeze, inventory, mirror, new_plan, promote_plan
from .reconcile_audit import reconcile_audit
from .reconcile_gaps import GAP_KINDS, add_gap, list_gaps, resolve_gap
from .reports import build, current, gap_rows, household_assets
from .signals import collect_signals
from .statements import import_pdfs, import_zhangle_xlsx
from .storage import FIELDS, FinanceError, Store, complete, iso_date, parse_date
from .sync import count_bad_rows, normalize_md_row, sync
from .vault_bridge import write_sync_notice
from .trades import SIDES, load_positions, portfolio, reconcile
from .weekly_curve import weekly_household_series, weekly_stock_series
from .workflows import health_gate, post_write_summary, sync_statements_workflow


def _add_push_flags(sub):
    group = sub.add_mutually_exclusive_group()
    group.add_argument(
        "--push", "--sync", dest="push", action="store_const", const=True, default=None,
        help="工作区启用 Git 同步后，写入并推送到配置的分支",
    )
    group.add_argument(
        "--no-push", "--no-sync", dest="push", action="store_const", const=False,
        help="仅写入本地账本，跳过自动 Git 提交与推送",
    )


def _resolve_push_mode(args) -> str:
    flag = getattr(args, "push", None)
    if flag is False:
        return "off"
    if flag is True:
        return "force"
    if os.environ.get("WEALTH_OS_NO_PUSH", "").strip().lower() in {"1", "true", "yes"}:
        return "off"
    return "auto"


def parser():
    p=argparse.ArgumentParser(description="个人财务与投资账本")
    p.add_argument("--workspace", type=Path)
    p.add_argument("--vault",type=Path,help="使用指定的 Obsidian 个人财务目录")
    cmd=p.add_subparsers(dest="command",required=True)
    commands.register(cmd)
    context=cmd.add_parser("context")
    context.add_argument("--ticker")
    context.add_argument("--full", action="store_true")
    status_cmd = cmd.add_parser("status")
    status_cmd.add_argument("--card", action="store_true")
    status_cmd.add_argument("--verbose", action="store_true")
    check_cmd = cmd.add_parser("check", help="统一系统健康与审计门禁检查（返回阻断项与下一步命令）")
    check_cmd.add_argument("--through", type=iso_date)
    wf_cmds = cmd.add_parser("workflow", help="Agent 友好的单命令确定性工作流").add_subparsers(dest="workflow_command", required=True)
    wf_health = wf_cmds.add_parser("health", help="统一系统健康检查与下一步建议")
    wf_health.add_argument("--through", type=iso_date)
    wf_stmt = wf_cmds.add_parser("statements", help="一步闭环：拉邮件结单→解压ZIP→导入PDF与快照→重算看板→审计门禁")
    wf_stmt.add_argument("--account")
    wf_stmt.add_argument("--since", default="")
    wf_stmt.add_argument("--provider", default="all")
    wf_stmt.add_argument("--no-mail", action="store_true", help="跳过邮箱下载，直接处理本地 raw/statements")
    wf_stmt.add_argument("--no-build", action="store_true", help="跳过看板重算")
    _add_push_flags(wf_stmt)
    cmd.add_parser("dict")
    alias_cmds = cmd.add_parser("alias").add_subparsers(dest="alias_command", required=True)
    alias_cmds.add_parser("list")
    alias_cat = alias_cmds.add_parser("category")
    alias_cat.add_argument("alias", help="口语分类别名（如 顺风车、理发）")
    alias_cat.add_argument("--to", required=True, help="已有标准二级分类（如 打车 或 交通/打车）")
    alias_cat.add_argument("--force", action="store_true", help="允许改写已存在的同名别名")
    _add_push_flags(alias_cat)
    alias_date = alias_cmds.add_parser("date")
    alias_date.add_argument("alias", help="口语日期别名（如 前天、前日）")
    alias_date.add_argument("--offset", type=int, required=True, help="相对今天的天数偏移（0-7）")
    alias_date.add_argument("--force", action="store_true", help="允许改写已存在的同名别名")
    _add_push_flags(alias_date)
    alias_rm = alias_cmds.add_parser("remove")
    alias_rm.add_argument("kind", choices=["category", "date"])
    alias_rm.add_argument("alias")
    alias_rm.add_argument("--force", action="store_true")
    _add_push_flags(alias_rm)
    rt = cmd.add_parser("redteam")
    rt.add_argument("ticker_or_plan_id")
    rt.add_argument("--market", choices=["美股", "港股", "A股"])
    rt.add_argument("--side", default="买入")
    rt.add_argument("--amount-cny")
    hr = cmd.add_parser("hold-review", help="卖出前持有/退出强制核查（防卖飞与恐慌割肉）")
    hr.add_argument("ticker_or_plan_id")
    hr.add_argument("--market", choices=["美股", "港股", "A股"])
    hr.add_argument("--reason", default="", help="本次拟卖出的具体理由")
    hr.add_argument("--replacement", default="", help="卖出后资金去向及替代标的")
    cf = cmd.add_parser("counterfactual", help="历史核心个股反事实复盘（实际 vs 首买持有 vs 只买不卖 vs 配置宽基）")
    cf.add_argument("--tickers", default="", help="逗号分隔标的代码，默认按成交额和笔数选取前五")
    cf.add_argument("--through", type=iso_date)
    cmd.add_parser("sync", help="校验 CSV 账本并双向同步手写笔记")
    exp_cmds = cmd.add_parser("expense").add_subparsers(dest="expense_command", required=True)
    expense = exp_cmds.add_parser("add")
    expense.add_argument("--date", default="today")
    expense.add_argument("--type", default="支出", help="支出(expense) 或 收入(income)")
    expense.add_argument("--category", required=True)
    expense.add_argument("--subcategory", default="")
    expense.add_argument("--amount", required=True)
    expense.add_argument("--currency", default="CNY")
    expense.add_argument("--account", default="")
    expense.add_argument("--id", default="")
    _add_push_flags(expense)
    exp_batch = exp_cmds.add_parser("batch")
    exp_batch.add_argument("payload", nargs="?", default="-", help="JSON 数组或 JSONL；省略或 '-' 时从标准输入读取")
    exp_batch.add_argument("--file", type=Path, help="从文件读取 JSON 数组或 JSONL")
    _add_push_flags(exp_batch)
    snapshot = cmd.add_parser("snapshot").add_subparsers(required=True).add_parser("add")
    for flag in ("account", "type", "amount"):
        snapshot.add_argument("--" + flag, required=True)
    for flag, default in {"currency": "CNY", "date": "today", "code": "", "quantity": "",
                          "status": "口述待核", "source": "CLI", "note": "", "id": ""}.items():
        snapshot.add_argument("--" + flag, default=default)
    snapshot.add_argument("--owner", default="")
    snapshot.add_argument("--market", default="")
    _add_push_flags(snapshot)
    policy = cmd.add_parser("policy").add_subparsers(required=True).add_parser("upsert")
    for flag in ("member", "category", "product"):
        policy.add_argument("--" + flag, required=True)
    for flag, default in {"coverage": "", "premium": "", "currency": "CNY", "renewal": "",
                          "status": "生效", "gap": "", "source": "CLI", "id": ""}.items():
        policy.add_argument("--" + flag, default=default)
    _add_push_flags(policy)
    expense.add_argument("--note",required=True)
    plans=cmd.add_parser("plan").add_subparsers(dest="plan_command",required=True)
    plan=plans.add_parser("check")
    plan.add_argument("plan_id_or_path")
    plan.add_argument("--ticker")
    plans.add_parser("freeze").add_argument("plan_id_or_path")
    promo = plans.add_parser("promote", help="L1 侦察仓右侧晋升 L2 主仓门禁")
    promo.add_argument("plan_id_or_path")
    promo.add_argument("--evidence", required=True, help="已兑现的一手基本面因变量硬证据")
    promo.add_argument("--forward-pe", default="", help="按最新盈利重算的 Forward PE 或 FCF Yield")
    promo.add_argument("--thesis-beat", action="store_true", help="浮亏超10%时显式声明存在新超预期硬证据")
    new=plans.add_parser("new")
    for flag in ("ticker","market","side","title"):
        new.add_argument("--"+flag,required=True)
    events = cmd.add_parser("event").add_subparsers(dest="operation", required=True)
    events.add_parser("refresh")
    events.add_parser("list").add_argument("--pending", action="store_true")
    event = events.add_parser("upsert")
    event.add_argument("--market", required=True, choices=["A股", "港股", "美股"])
    for flag in ("ticker", "account", "per-share"):
        event.add_argument("--" + flag, required=True)
    event.add_argument("--type", required=True, choices=["DIVIDEND", "SPLIT"])
    for flag in ("announce-date", "ex-date", "pay-date", "note"):
        event.add_argument("--" + flag, default="")
    confirm = events.add_parser("confirm")
    confirm.add_argument("event_id")
    confirm.add_argument("--net-amount")
    confirm.add_argument("--date")
    confirm.add_argument("--build", action="store_true")
    points = cmd.add_parser("watchpoint").add_subparsers(dest="operation", required=True)
    points.add_parser("list")
    points.add_parser("radar-list", help="查看高赔率进攻雷达候选池")
    radar = points.add_parser("radar-set", help="维护高赔率进攻雷达候选标的")
    radar.add_argument("ticker")
    radar.add_argument("--market", choices=["A股", "港股", "美股"])
    radar.add_argument("--strike-price", help="高赔率估值击球价")
    radar.add_argument("--target-pe", help="目标 Forward PE")
    radar.add_argument("--catalyst-date", help="关键财报或催化验证日（YYYY-MM-DD）")
    radar.add_argument("--kpi", help="一手核心基本面检验指标")
    radar.add_argument("--thesis", help="核心不对称赔率逻辑")
    radar.add_argument("--employer-corr", choices=["low", "medium", "high"], help="与雇主业务相关性")
    radar.add_argument("--note", help="备注")
    point = points.add_parser("set")
    point.add_argument("ticker")
    point.add_argument("--market", choices=["A股", "港股", "美股"])
    point.add_argument("--playbook", choices=[k for k in PLAYBOOKS if k != "unclassified"], required=True)
    for flag in ("role", "add-price", "trim-price", "stop-price", "deadline", "anchor", "note"):
        point.add_argument("--" + flag)
    for flag in ("pillar", "falsifier"):
        point.add_argument("--" + flag, action="extend", nargs="+")
    cmd.add_parser("cashflow-review").add_argument("--month")
    sentinel = cmd.add_parser("pulse")
    sentinel.add_argument("--refresh", action="store_true")
    sentinel.add_argument("--ack", action="store_true")
    cmd.add_parser("signals")
    cmd.add_parser("audit", help="核对账户现金与跨账户划转")
    cmd.add_parser("performance", help="历年投资投入与收益率").add_argument("--through", type=iso_date)
    nw_wk = cmd.add_parser("networth-weekly", help="家庭资产周度变化曲线与异动检测")
    nw_wk.add_argument("--through", type=iso_date)
    nw_wk.add_argument("--weeks", type=int, default=52)
    nw_wk.add_argument("--stocks-only", action="store_true", help="从首笔持仓起重算股票与 ETF 损益周线")
    gaps_cmd = cmd.add_parser("gap", help="登记与核销已知待补录/口径失真项").add_subparsers(dest="gap_command", required=True)
    gap_ls = gaps_cmd.add_parser("list", help="查看待补录与口径失真清单")
    gap_ls.add_argument("--all", action="store_true", help="包含已核销项")
    gap_add = gaps_cmd.add_parser("add", help="登记待补录或资金在途项")
    gap_add.add_argument("--account", required=True, help="受影响账户 ID 或中文简称")
    gap_add.add_argument("--target", required=True, help="具体待补录对象或项目")
    gap_add.add_argument("--kind", default="snapshot_gap", choices=sorted(GAP_KINDS), help="待补录类型")
    gap_add.add_argument("--reason", required=True, help="口径偏差说明与补录动作")
    gap_add.add_argument("--impact", default="", help="估算影响的金额（CNY）")
    gap_add.add_argument("--due", default="", help="预计到账或最晚补录日期（YYYY-MM-DD）")
    gap_add.add_argument("--note", default="", help="附加备注")
    gap_add.add_argument("--id", default="", help="自定义编号")
    _add_push_flags(gap_add)
    gap_res = gaps_cmd.add_parser("resolve", help="标记某条待补录项已核销闭环")
    gap_res.add_argument("gap_id", help="待补录编号")
    gap_res.add_argument("--note", default="", help="核销说明")
    _add_push_flags(gap_res)
    cmd.add_parser("freshness", help="数据保鲜与保障告警").add_argument("--through", type=iso_date)
    trade=cmd.add_parser("trade").add_subparsers(required=True).add_parser("add")
    for flag in ("date","account","market","ticker","quantity","price"):
        trade.add_argument("--"+flag,required=True)
    trade.add_argument("--side",required=True,help="买入(BUY) 或 卖出(SELL)")
    trade.add_argument("--currency",choices=["USD","HKD","CNY"],required=True)
    trade.add_argument("--plan-id",default="HIST-UNPLANNED")
    trade.add_argument("--fee",default="")
    trade.add_argument("--settle-date",default="")
    trade.add_argument("--broker-order-id",default="")
    trade.add_argument("--id")
    trade.add_argument("--source",default="手工录入")
    trade.add_argument("--note",default="")
    _add_push_flags(trade)
    for writer in (expense, exp_batch, snapshot, policy, trade):
        commands.build_flags(writer)
    pdf=cmd.add_parser("reconcile-pdf",aliases=["reconcile"])
    pdf.add_argument("path",type=Path,nargs="?",default=None)
    pdf.add_argument("--account")
    pdf.add_argument("--plan-id")
    mail=cmd.add_parser("sync-mail")
    mail.add_argument("--since",default="")
    mail.add_argument("--provider",default="all")
    cmd.add_parser("refresh-market").add_argument("--benchmarks-only", action="store_true",
                                                help="只刷新宽基并核对两路行情")
    cmd.add_parser("market-health", help="离线查看宽基行情时点与双源核对结果")
    history = cmd.add_parser("backfill-market", help="按持仓历史补缺失的日收盘价，默认只预览")
    history.add_argument("--start", type=iso_date)
    history.add_argument("--through", type=iso_date, help="截止日期，默认上周日")
    history.add_argument("--apply", action="store_true", help="仅追加新行情，不改写已有记录")
    report=cmd.add_parser("build")
    report.add_argument("--week")
    report.add_argument("--month")
    csync=cmd.add_parser("cloud-sync")
    csync.add_argument("--auto",action="store_true",help="后台静默模式，离线时安全跳过")
    csync.add_argument("-m","--message",help="自定义 Git 提交说明")
    watch_cmd = cmd.add_parser("watch", help="每日自动拉结单、刷新行情并推送桌面与邮件提醒")
    watch_cmd.add_argument("--no-mail", action="store_true", help="跳过邮箱结单拉取")
    watch_cmd.add_argument("--no-refresh", action="store_true", help="跳过行情与分红事件联网刷新")
    watch_cmd.add_argument("--no-notify", action="store_true", help="不发送桌面与邮件通知")
    watch_cmd.add_argument("--test-notify", action="store_true", help="发送双通道连通性自检提醒")
    return p


BATCH_EXPENSE_KEYS = {
    "id", "date", "type", "category", "subcategory",
    "amount", "currency", "account", "account_id", "note", "source",
}


def parse_expense_batch(raw_text: str) -> list[dict]:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()
    if not text:
        raise FinanceError("批量记账输入为空，请传入 JSON 数组或每行一条 JSON")
    try:
        parsed = json.loads(text)
        items = [parsed] if isinstance(parsed, dict) else parsed
    except json.JSONDecodeError:
        items = []
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip().rstrip(",")
            if not stripped or stripped in {"[", "]"}:
                continue
            try:
                items.append(json.loads(stripped))
            except json.JSONDecodeError as exc:
                raise FinanceError(f"第 {lineno} 行 JSON 解析失败：{exc.msg}") from None
    if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
        raise FinanceError("批量记账需提供非空 JSON 对象数组")
    for idx, item in enumerate(items, 1):
        unknown = set(item) - BATCH_EXPENSE_KEYS
        if unknown:
            raise FinanceError(f"第 {idx} 条包含未知字段 {', '.join(sorted(unknown))}")
        for req in ("category", "amount", "note"):
            if item.get(req) is None or str(item.get(req)).strip() == "":
                raise FinanceError(f"第 {idx} 条缺少必填字段 {req}")
    return items


def _rebuild_for_months(store, today, dates):
    year, week, _ = today.isocalendar()
    cur_week = f"{year}-W{week:02d}"
    cur_month = today.isoformat()[:7]
    build(store, cur_week, cur_month, today, extra_months={d[:7] for d in dates})


def run(store,args):
    command=args.command
    if command in commands.COMMANDS:
        return commands.dispatch(store, args, _resolve_push_mode(args))
    today=date.today()
    if command == "event":
        if args.operation == "refresh":
            return refresh_events(store)
        if args.operation == "upsert":
            return upsert_event(store, args, today)
        if args.operation == "confirm":
            row = confirm_event(store, args.event_id, args.net_amount, args.date, today)
            if args.build:
                _rebuild_for_months(store, today, [row["ex_date"], args.date or today.isoformat()])
            return row
        return {"items": [r for r in store.read("corporate_events") if not args.pending or r["status"] in PENDING]}
    if command == "watchpoint":
        if args.operation == "set":
            return set_watchpoint(store, args, today)
        if args.operation == "radar-set":
            return set_radar(store, args, today)
        if args.operation == "radar-list":
            return list_radar(store, str(today))
        return list_watchpoints(store, str(today))
    if command == "cashflow-review":
        return cashflow_review(store, args.month, today)
    if command == "audit":
        market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
        return reconcile_audit(store.read("trades"), store.read("cashflows"),
                               store.read("asset_snapshots"), market, today.isoformat(), store=store)
    if command == "performance":
        trades, actions, flows, snapshots = (store.read(name) for name in (
            "trades", "corporate_actions", "cashflows", "asset_snapshots",
        ))
        market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
        return performance_report(store, trades, actions, flows, snapshots, market,
                                  (args.through or today).isoformat())
    if command == "networth-weekly":
        through = (args.through or today).isoformat()
        if args.stocks_only:
            return weekly_stock_series(store, through)
        return weekly_household_series(store, through, max_weeks=max(2, args.weeks), explain=True)
    if command == "gap":
        if args.gap_command == "list":
            items = list_gaps(store, include_resolved=args.all, through=today)
            return {
                "截至": today.isoformat(),
                "未闭环数": sum(1 for it in items if it["status"] == "open"),
                "记录": items,
            }
        push_mode = _resolve_push_mode(args)
        pre_pull(store, push_mode=push_mode)
        if args.gap_command == "add":
            rec = add_gap(
                store,
                account_id=args.account,
                target=args.target,
                kind=args.kind,
                reason=args.reason,
                impact_cny=args.impact,
                due_date=args.due,
                note=args.note,
                ident=args.id,
                today=today,
            )
            msg = f"chore(gap): 登记待补录 {rec['id']} ({rec['account_id']} · {rec['target']})"
        else:
            rec = resolve_gap(store, args.gap_id, note=args.note, today=today)
            msg = f"chore(gap): 核销待补录 {rec['id']}"
        synced = post_write_sync(store, message=msg, push_mode=push_mode)
        return rec | ({"云端同步": synced} if synced is not None else {})
    if command == "freshness":
        through = (args.through or today).isoformat()
        _, _, _, market, positions = load_positions(store, through)
        return freshness_report(
            store, store.read("asset_snapshots"), store.read("sources_manifest"), positions, market,
            store.read("insurance_policies"), store.read("expenses"), through,
        )
    if command == "pulse":
        refreshed = {}
        if args.refresh:
            refreshed["行情刷新"] = refresh(store)
            refreshed["事件来源告警"] = refresh_events(store)["来源告警"]
            year, week, _ = today.isocalendar()
            refreshed["看板同步告警"] = build(store, f"{year}-W{week:02d}", str(today)[:7])["同步告警"]
        return pulse(store, today, args.ack) | refreshed
    if command=="context":
        return context(store, args.ticker, full=args.full, today=today)
    if command == "dict":
        return dictionary(store)
    if command == "alias":
        if args.alias_command == "list":
            return {"分类别名": effective_category_aliases(store), "日期别名": store.date_aliases}
        push_mode = _resolve_push_mode(args)
        pre_pull(store, push_mode=push_mode)
        if args.alias_command == "category":
            res = upsert_category_alias(store, args.alias, args.to, force=args.force)
        elif args.alias_command == "date":
            res = upsert_date_alias(store, args.alias, args.offset, force=args.force)
        else:
            res = remove_alias(store, args.kind, args.alias, force=args.force)
        synced = post_write_sync(store, message="chore(alias): 更新共享别名映射", push_mode=push_mode)
        return res | ({"云端同步": synced} if synced is not None else {})
    if command == "status":
        return status(store, today.isoformat(), verbose=args.verbose)
    if command == "open":
        return home.open_home(store, args.tab, args.no_browser)
    if command == "home":
        return home.publish(store, args)
    if command == "note":
        if args.operation == "list":
            return {"items": notes.entries(store)}
        body = args.file.read_text(encoding="utf-8-sig") if args.file else (
            "" if sys.stdin.isatty() else sys.stdin.read())
        return notes.save(store, args.title, args.category, args.summary, body)
    if command == "check":
        return health_gate(store, (args.through or today).isoformat())
    if command == "workflow":
        if args.workflow_command == "health":
            return health_gate(store, (args.through or today).isoformat())
        if args.workflow_command == "statements":
            return sync_statements_workflow(
                store,
                since=args.since or None,
                provider=args.provider, account=args.account,
                sync_mail=not args.no_mail,
                rebuild=not args.no_build,
                push_mode=_resolve_push_mode(args),
                today=today,
            )
    if command == "redteam":
        return redteam(store, args.ticker_or_plan_id, today.isoformat(), market_filter=args.market,
                       side=args.side, amount=args.amount_cny)
    if command == "hold-review":
        return hold_review(store, args.ticker_or_plan_id, today.isoformat(), market_filter=args.market,
                           reason=args.reason, replacement=args.replacement)
    if command == "counterfactual":
        raw_tickers = [t.strip() for t in args.tickers.split(",") if t.strip()] if args.tickers else None
        return counterfactual_report(store, raw_tickers, (args.through or today).isoformat())
    if command=="plan":
        if args.plan_command=="new":
            return new_plan(store,args.ticker,args.market,args.side,args.title)
        if args.plan_command == "freeze":
            return freeze(store, args.plan_id_or_path)
        if args.plan_command == "promote":
            return promote_plan(store, args.plan_id_or_path, evidence=args.evidence,
                                forward_pe=args.forward_pe, thesis_beat=args.thesis_beat)
        return check(store,args.plan_id_or_path,args.ticker)
    if not store.vault.is_dir():
        raise FinanceError(f"个人财务目录不存在 {store.vault}")
    if command=="signals":
        through=today.isoformat()
        market=MarketData(store.read("fx_rates"),store.read("price_quotes"))
        trades,actions,flows,snapshots,manifest,policies=(
            store.read(name) for name in ("trades","corporate_actions","cashflows","asset_snapshots",
                                         "sources_manifest","insurance_policies")
        )
        positions,_=portfolio(trades,actions,flows,market,through,store=store)
        household=household_assets(store,snapshots,positions,market,through)
        gaps=gap_rows(snapshots,trades,actions,flows,market,through,store)
        audit = reconcile_audit(trades, flows, snapshots, market, through, store=store, actions=actions)
        freshness = freshness_report(store, snapshots, manifest, positions, market,
                                     policies, store.read("expenses"), through)
        return {"报告日":through,"信号":collect_signals(store,through,positions,market,household,gaps,
                    inventory(store),trades,manifest,policies,count_bad_rows(store), audit=audit, freshness=freshness)}
    if command == "expense":
        push_mode = _resolve_push_mode(args)
        if getattr(args, "expense_command", "add") == "batch":
            if args.file:
                raw_payload = args.file.read_text(encoding="utf-8")
            elif args.payload and args.payload != "-":
                raw_payload = args.payload
            else:
                raw_payload = sys.stdin.read()
            items = parse_expense_batch(raw_payload)
            pre_pull(store, push_mode=push_mode)
            records = []
            for idx, item in enumerate(items, 1):
                try:
                    day = iso_date(parse_date(item.get("date", "today"), today, date_aliases=store.date_aliases))
                    rec = complete(
                        "expenses",
                        id=str(item.get("id") or f"EXP-{day:%Y%m%d}-{uuid4().hex[:12]}"),
                        date=str(day),
                        type=str(item.get("type") or "支出"),
                        category=str(item["category"]),
                        subcategory=str(item.get("subcategory") or ""),
                        amount=str(item["amount"]),
                        currency=str(item.get("currency") or "CNY").upper(),
                        account_id=str(item.get("account") or item.get("account_id") or ""),
                        note=str(item["note"]),
                        source=str(item.get("source") or "CLI"),
                    )
                    records.append(normalize_md_row(store, "expenses", rec, today=today))
                except FinanceError as exc:
                    raise FinanceError(f"第 {idx} 条记录无效：{exc}") from None
            data = sync(store, records)
            months = sorted({r["date"][:7] for r in records})
            synced = post_write_sync(
                store,
                message=f"chore(expense): 批量记录 {len(records)} 笔收支",
                push_mode=push_mode, rebuild=args.build,
                extra_months=months,
            )
            out = {"写入笔数": len(records), "记录": records}
            if data.warnings:
                out["同步告警"] = data.warnings
            if synced is not None:
                out["云端同步"] = synced
            return out
        pre_pull(store, push_mode=push_mode)
        day = iso_date(parse_date(args.date, today, date_aliases=store.date_aliases))
        record = complete("expenses", id=getattr(args, "id", "") or f"EXP-{day:%Y%m%d}-{uuid4().hex[:12]}", date=str(day),
                          type=args.type, category=args.category, subcategory=args.subcategory,
                          amount=args.amount, currency=args.currency.upper(), account_id=args.account,
                          note=args.note, source="CLI")
        record = normalize_md_row(store, "expenses", record, today=today)
        data = sync(store, record)
        kind_cn = "支出" if record["type"] == "expense" else "收入"
        synced = post_write_sync(
            store,
            message=f"chore(expense): 记录{kind_cn} {record['note'][:24]} {record['amount']} {record['currency']}",
            push_mode=push_mode, rebuild=args.build,
            extra_months=[record["date"][:7]],
        )
        out = dict(record)
        if data.warnings:
            out["同步告警"] = data.warnings
        if synced is not None:
            out["云端同步"] = synced
        return out
    if command == "snapshot":
        push_mode = _resolve_push_mode(args)
        pre_pull(store, push_mode=push_mode)
        day = iso_date(parse_date(args.date, today, date_aliases=store.date_aliases))
        name = "asset_snapshots"
        record = complete(name, id=args.id or f"SNAP-{day:%Y%m%d}-{uuid4().hex[:12]}", date=str(day),
                          account_id=args.account, type=args.type, amount=args.amount, owner=args.owner, market=args.market,
                          currency=args.currency.upper(), code=args.code, quantity=args.quantity,
                          verification_status=args.status, source=args.source, note=args.note)
        record = normalize_md_row(store, name, record, today=today)
        data = sync(store, upsert=(name, record))
        synced = post_write_sync(
            store,
            message=f"chore(snapshot): 更新快照 {record['account_id']} {record['type']}",
            extra_months=[record["date"][:7]],
            push_mode=push_mode, rebuild=args.build,
        )
        out = dict(record)
        if data.warnings:
            out["同步告警"] = data.warnings
        if synced is not None:
            out["云端同步"] = synced
        return out
    if command == "policy":
        push_mode = _resolve_push_mode(args)
        pre_pull(store, push_mode=push_mode)
        name = "insurance_policies"
        key = json.dumps([args.member, args.category, args.product], ensure_ascii=False)
        ident = args.id or ("POL-AUTO-" + hashlib.sha256(key.encode()).hexdigest()[:16])
        record = complete(name, id=ident, member=args.member, category=args.category,
                          product=args.product, coverage=args.coverage, annual_premium=args.premium,
                          currency=args.currency.upper(), renewal_date=args.renewal, status=args.status,
                          gap=args.gap, source=args.source)
        data = sync(store, upsert=(name, record))
        synced = post_write_sync(
            store,
            message=f"chore(policy): 更新保单 {record['member']} {record['product'][:20]}",
            push_mode=push_mode, rebuild=args.build,
        )
        out = dict(data.upserted)
        if data.warnings:
            out["同步告警"] = data.warnings
        if synced is not None:
            out["云端同步"] = synced
        return out
    if command == "sync":
        data = sync(store)
        mirror(store)
        write_sync_notice(store, data.warnings)
        return {name: len(rows) for name, rows in data.items()} | {"同步告警": data.warnings}
    if command == "market-health":
        return benchmark_health(store)
    if command == "refresh-market":
        return refresh_benchmarks(store) if args.benchmarks_only else refresh(store)
    if command == "backfill-market":
        from .history import backfill
        return backfill(store, start=args.start, through=args.through, apply=args.apply)
    if command=="build":
        year,week,_=today.isocalendar()
        return build(store,args.week or f"{year}-W{week:02d}",args.month or today.isoformat()[:7])
    if command=="cloud-sync":
        return cloud_sync(store,auto=args.auto,message=args.message)
    if command == "watch":
        return run_watch(
            store,
            today=today,
            sync_mail=not args.no_mail,
            refresh_market=not args.no_refresh,
            notify=not args.no_notify,
            test_notify=args.test_notify,
        )
    if command=="trade":
        push_mode = _resolve_push_mode(args)
        pre_pull(store, push_mode=push_mode)
        day=iso_date(parse_date(args.date, today, date_aliases=store.date_aliases))
        if day>today:
            raise FinanceError("交易流水需要实际成交日期")
        acct=normalize_account(args.account,store)
        side=normalize_side(args.side)
        if side not in SIDES:
            raise FinanceError("交易方向须为 买入/BUY 或 卖出/SELL")
        row=complete("trades",id=args.id or f"TR-{day:%Y%m%d}-{uuid4().hex[:12]}",
                     trade_date=str(day),account_id=acct,market=args.market,code=args.ticker,
                     side=side,quantity=args.quantity,price=args.price,currency=args.currency,
                     plan_id=args.plan_id,fee=args.fee,settle_date=parse_date(args.settle_date, today, date_aliases=store.date_aliases) if args.settle_date else "",
                     broker_order_id=args.broker_order_id,source=args.source,reason=args.note,
                     verification_status="provisional_manual")
        rows,summary=reconcile(store,store.read("trades"),[row])
        sync(store)
        with store.transaction("trades", "corporate_events"):
            store.write("trades", rows)
            reconcile_events(store)
        mirror(store)
        synced = post_write_sync(
            store,
            message=f"chore(trade): 记录成交 {row['side']} {row['code']}",
            extra_months=[row["trade_date"][:7]],
            push_mode=push_mode, rebuild=args.build,
        )
        out = {"记录": row["id"], **summary, "审计门禁": post_write_summary(store, today)}
        if synced is not None:
            out["云端同步"] = synced
        return out
    if command == "sync-mail":
        from .mail import fetch_mail
        return fetch_mail(store, args.since, args.provider)
    if command in {"reconcile-pdf","reconcile"}:
        target_path = args.path or (store.root / "raw" / "statements")
        if command == "reconcile" and target_path.suffix.lower() == ".xlsx":
            result = import_zhangle_xlsx(store, target_path, args.plan_id, account=args.account)
            if result["文件导入"] or result["文件待核验"]:
                year, week, _ = today.isocalendar()
                build(store, f"{year}-W{week:02d}", today.isoformat()[:7], today)
            return result
        if command == "reconcile" and target_path.suffix.lower() == ".csv":
            with target_path.open(encoding="utf-8-sig",newline="") as handle:
                reader=csv.DictReader(handle)
                if reader.fieldnames != FIELDS["trades"]:
                    raise FinanceError("对账 CSV 须采用与 trades.csv 相同的列定义")
                incoming=list(reader)
            if any(None in row or None in row.values() or row["verification_status"]!="verified_statement"
                   for row in incoming):
                raise FinanceError("对账 CSV 需要完整列和已核实结单状态")
            if args.plan_id:
                for row in incoming:
                    row["plan_id"]=args.plan_id
            combined,result=reconcile(store,store.read("trades"),incoming)
            data=sync(store)
            with store.transaction("trades", "corporate_events"):
                store.write("trades", combined)
                reconcile_events(store)
            mirror(store)
            current(store,data,MarketData(store.read("fx_rates"),store.read("price_quotes")),today.isoformat())
            return result
        result=import_pdfs(store,target_path,args.plan_id, account=args.account)
        if result["文件导入"] or result["文件待核验"]:
            data=sync(store)
            mirror(store)
            current(store,data,MarketData(store.read("fx_rates"),store.read("price_quotes")),today.isoformat())
        result["审计门禁"] = post_write_summary(store, today)
        return result
    raise FinanceError("未知命令")


def main():
    global_args = argparse.ArgumentParser(add_help=False)
    global_args.add_argument("--workspace", type=Path)
    global_args.add_argument("--vault", type=Path)
    options, rest = global_args.parse_known_args()
    return _run_cli(parser().parse_args(rest, namespace=options))


def _with_home(store, args, result):
    command = args.command
    writing = command in {"expense", "snapshot", "policy", "trade"} or (
        command == "note" and args.operation == "save")
    if writing and args.build and not result.get("云端同步", {}).get("已推送远端"):
        dates = [r["date"] for r in result["记录"]] if command == "expense" and args.expense_command == "batch" else []
        if command == "trade":
            dates.append(parse_date(args.date, date.today(), date_aliases=store.date_aliases))
        elif result.get("date"):
            dates.append(result["date"])
        try:
            _rebuild_for_months(store, date.today(), dates)
        except (OSError, ValueError) as exc:
            result["build_error"] = f"已保存，请勿重复写入。看板生成失败 {exc}"
    if (writing or command in {"status", "check", "workflow"}
            or (command == "stage" and args.operation == "commit")):
        result["首页"] = home.metadata(store)
    return result


def _run_cli(args):
    try:
        result = commands.bootstrap(args)
        if result is None:
            readonly = (args.command in {"status", "check", "market-health", "freshness", "patrol", "schedule", "feishu", "insight"} and
                        not (args.command == "feishu" and args.operation == "pull" and not args.dry_run))
            store = Store(args.workspace, vault=args.vault, readonly=readonly)
            with store.lock(timeout=20):
                store.reload_config()
                result = _with_home(store, args, run(store, args))
            if args.command in {"status", "check"}:
                update = updater.automatic()
                if update:
                    result["版本更新"] = update
                if getattr(args, "card", False):
                    result["状态卡"] = home.card(result)
        compact = args.command in {"status", "dict", "redteam", "context"} and not getattr(args, "full", False)
        print(json.dumps(result, ensure_ascii=False, default=str, indent=None if compact else 2,
                         separators=(",", ":") if compact else None))
        return int(bool(result.get("文件待核验") or result.get("status") == "blocked" or result.get("build_error")))
    except (FinanceError,OSError,ValueError) as exc:
        print(f"错误：{exc}",file=sys.stderr)
        return 2
