"""Deterministic reminders from the local ledger and dated market observations."""
from collections import defaultdict
from decimal import Decimal

from .freshness import FRESHNESS_CATEGORY, freshness_report
from .i18n import account_label, asset_display, normalize_plan_status, plan_status_label
from .reconcile_audit import audit_messages
from .reconcile_gaps import GAP_CATEGORY, gap_alerts
from .storage import icloud_files, icloud_warning
from .accounts import gate_active
from .trades import GATE_VIOLATION, ZERO

GAP_TOLERANCE = Decimal("0.001")


def gap_matches(value):
    return value != "待确认" and abs(Decimal(value)) <= GAP_TOLERANCE


def holding_values(positions, market, through):
    for key, position in positions.items():
        if position.shares <= 0:
            continue
        _, kind, code, currency = key
        quote = market.price((kind, code, currency), through)
        fx = market.fx(currency, through)
        yield key, quote[1] * position.shares * fx if quote and fx else None


def collect_signals(store, through, positions, market, household, gaps, cards, trades, manifest,
                    policies, bad_count=0, *, include_sync_context=True, events=None, audit=None,
                    freshness=None, flows=None, snapshots=None, weekly_curve=None):
    signals = []

    def add(category, message):
        signals.append({"类别": category, "说明": message})

    compliance = "合规与对账待办"
    # Lead with the audit gate so P0 failures survive the abbreviated status summary.
    if audit is not None:
        for message in audit_messages(store, audit, trades):
            add(compliance, message)
    snaps = store.read("asset_snapshots") if snapshots is None else snapshots
    cashflows = store.read("cashflows") if flows is None else flows
    gap_info = gap_alerts(store, cashflows, snaps, market, through)
    for message in gap_info["alerts"]:
        add(GAP_CATEGORY, message)
    if weekly_curve and weekly_curve.get("recentAnomaly"):
        anom = weekly_curve["recentAnomaly"]
        add("资产周度异动", f'{anom["week"]}（{anom["date"]}）{anom["anomalyNote"]}')
    pending, conflicts = icloud_files(store.vault) if include_sync_context else ((), ())
    for rel in sorted(pending):
        add(compliance, icloud_warning(rel))
    for rel in sorted(conflicts):
        add(compliance, f"iCloud 冲突副本待合并：{rel}")
    violations = [r for r in trades if gate_active(store, r["trade_date"]) and r["plan_id"] == GATE_VIOLATION and r["trade_date"] <= through]
    if violations:
        ids = "、".join(r["id"] for r in sorted(violations, key=lambda r: (r["trade_date"], r["id"])))
        add(compliance, f"{len(violations)} 笔门禁违规成交待补卡：{ids}")
    pending = [r["source_alias"] for r in manifest if r["type"] == "pdf" and r["status"] == "pending"]
    if pending:
        add(compliance, f"{len(pending)} 份 PDF 结单待核验：{'、'.join(sorted(pending))}")
    if bad_count and include_sync_context:
        add(compliance, f"{bad_count} 行手写录入待修正，见对应笔记末尾")
    for account, code, _, _, gap, day in gaps:
        if not gap_matches(gap):
            difference = gap if gap == "待确认" else f"{gap} 股"
            add(compliance, f"{account_label(account, store)} {asset_display(store, code)} 对账差额 {difference}（{day}）")

    events = store.read("corporate_events") if events is None else events
    announced = [r for r in events if r["status"] == "announced"]
    waiting = sum(r["status"] == "ex_pending_statement" for r in events)
    if announced or waiting:
        summary = []
        if announced:
            row = announced[0]
            value = (f'预计 {row["currency"]} {Decimal(row["net_estimate"]):,.2f}' if row["event_type"] == "DIVIDEND"
                     else f'拆股比例 {row["per_share"]}')
            summary.append(f'{asset_display(store, row["code"], row["market"])} {value}（共 {len(announced)} 笔已公告待除息）')
        if waiting:
            summary.append(f"{waiting} 笔已除息公司行动待核销")
        add("分红提醒", "；".join(summary))

    values = defaultdict(Decimal)
    for (_, kind, code, _), value in holding_values(positions, market, through):
        if value is not None:
            values[kind, code] += value
    total = sum(values.values(), ZERO)
    net = household["total_cny"]
    for (kind, code), value in sorted(values.items()):
        if total and value / total >= Decimal("0.18"):
            household_share = f"{value / net:.1%}" if net > 0 else "待核"
            add("集中度提示", f"{asset_display(store, code, kind)} 占在持证券 {value / total:.1%}，占已登记家庭参考净资产 {household_share}")

    decisions = "决策跟踪与新仓预演"
    for ident, (path, fields, _) in sorted(cards.items()):
        status = normalize_plan_status(fields.get("status", ""))
        if status in {"draft", "frozen"}:
            add(decisions, f"{path.stem}（{ident}）· {plan_status_label(status)}")
    for (account, kind, code, currency), position in sorted(positions.items()):
        if not position.shares or not position.bound_plans or position.cost <= 0 or position.missing_cost:
            continue
        quote = market.price((kind, code, currency), through)
        if quote:
            change = (quote[1] * position.shares - position.cost) / position.cost
            if change <= Decimal("-0.25"):
                add(decisions, f"{account_label(account, store)} {asset_display(store, code, kind)} 浮亏 {change:.1%}，"
                    f"复核第 7 栏极端波动预演（{'、'.join(sorted(position.bound_plans))}）")

    if freshness is None:
        freshness = freshness_report(
            store, store.read("asset_snapshots"), manifest, positions, market,
            policies, store.read("expenses"), through,
        )
    for message in freshness["alerts"]:
        add(FRESHNESS_CATEGORY, message)
    return signals
