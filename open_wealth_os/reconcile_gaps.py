"""Tracked data-reconciliation gaps, in-transit cash flows, and cross-account double-count guards."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from .accounts import brokerage_accounts
from .i18n import account_label, normalize_account
from .storage import FinanceError, complete, decimal, iso_date

GAP_CATEGORY = "口径待补录"
GAP_KINDS = {
    "snapshot_gap": "账户快照待补录",
    "in_transit": "资金在途待到账",
    "double_count_risk": "跨户调拨双计风险",
    "data_gap": "数据缺口待补录",
}
VALID_STATUSES = {"open", "resolved"}
SNAPSHOT_TYPES = {"account_net", "account_display", "holding", "cash", "mmf"}


def _latest_verified_snapshot_dates(snapshots: list[dict], through: str) -> dict[str, str]:
    latest: dict[str, str] = {}
    for row in snapshots:
        if (row["date"] <= through and row["type"] in SNAPSHOT_TYPES
                and row["verification_status"].startswith("verified_")):
            acct = row["account_id"]
            if row["date"] > latest.get(acct, ""):
                latest[acct] = row["date"]
    return latest


def list_gaps(
    store,
    *,
    include_resolved: bool = False,
    through: str | date | None = None,
    snapshots: list[dict] | None = None,
) -> list[dict]:
    today = date.fromisoformat(str(through)) if through else date.today()
    day_str = today.isoformat()
    snaps = store.read("asset_snapshots") if snapshots is None else snapshots
    latest_snaps = _latest_verified_snapshot_dates(snaps, day_str)
    rows = store.read("pending_reconciliations")
    items = []
    for row in sorted(rows, key=lambda r: (r["status"] != "open", r["due_date"] or "9999-12-31", r["created_at"], r["id"])):
        if row.get("created_at") and row["created_at"] > day_str:
            continue
        if not include_resolved and row["status"] != "open":
            continue
        due = row.get("due_date") or ""
        overdue = bool(row["status"] == "open" and due and day_str >= due)
        created = row.get("created_at") or day_str
        age_days = (today - date.fromisoformat(created)).days
        acct = row["account_id"]
        snap_date = latest_snaps.get(acct, "")
        can_verify_close = bool(
            row["status"] == "open"
            and row["kind"] in {"snapshot_gap", "double_count_risk"}
            and snap_date
            and snap_date > created
        )
        impact = Decimal(row["impact_cny"]) if row.get("impact_cny") else None
        items.append({
            **row,
            "account_label": account_label(acct, store) if acct else "家庭全局",
            "kind_label": GAP_KINDS.get(row["kind"], row["kind"]),
            "overdue": overdue,
            "age_days": age_days,
            "latest_snapshot_date": snap_date,
            "can_verify_close": can_verify_close,
            "impact_amount": impact,
            "urgent": row["status"] == "open" and (overdue or row["kind"] == "double_count_risk"),
        })
    return items


def add_gap(
    store,
    *,
    account_id: str,
    target: str,
    kind: str,
    reason: str,
    impact_cny: str = "",
    due_date: str = "",
    note: str = "",
    ident: str = "",
    today: date | None = None,
) -> dict:
    today = today or date.today()
    acct = normalize_account(account_id, store) if account_id else next((k for k,v in store.accounts.items() if v["kind"] == "household"), "")
    if acct not in store.accounts:
        raise FinanceError(f"未知账户 {account_id!r}")
    if kind not in GAP_KINDS:
        raise FinanceError(f"无效待补录类型 {kind!r}，可选：{' / '.join(sorted(GAP_KINDS))}")
    if not str(target or "").strip():
        raise FinanceError("待补录对象 target 不能为空")
    if not str(reason or "").strip():
        raise FinanceError("待补录原因 reason 不能为空")
    impact_str = ""
    if str(impact_cny or "").strip():
        impact_str = f"{decimal(impact_cny, nonnegative=True):.2f}"
    due_str = ""
    if str(due_date or "").strip():
        due_str = iso_date(str(due_date).strip()).isoformat()
    else:
        due_str = (today + timedelta(days=3)).isoformat()

    rows = store.read("pending_reconciliations")
    by_id = {row["id"]: row for row in rows}
    gap_id = str(ident or "").strip() or f"REC-{today:%Y%m%d}-{uuid4().hex[:6].upper()}"
    created_at = by_id[gap_id]["created_at"] if gap_id in by_id else today.isoformat()
    record = complete(
        "pending_reconciliations",
        id=gap_id,
        created_at=created_at,
        account_id=acct,
        target=str(target).strip(),
        kind=kind,
        impact_cny=impact_str,
        reason=str(reason).strip(),
        due_date=due_str,
        status="open",
        resolved_at="",
        note=str(note or "").strip(),
    )
    by_id[gap_id] = record
    merged = sorted(by_id.values(), key=lambda r: (r["created_at"], r["id"]))
    store.write("pending_reconciliations", merged)
    return record


def resolve_gap(store, ident: str, *, note: str = "", today: date | None = None) -> dict:
    today = today or date.today()
    rows = store.read("pending_reconciliations")
    target = None
    for row in rows:
        if row["id"] == ident:
            target = row
            break
    if target is None:
        raise FinanceError(f"未找到待补录记录 {ident!r}")
    target["status"] = "resolved"
    target["resolved_at"] = today.isoformat()
    if str(note or "").strip():
        existing_note = (target.get("note") or "").strip()
        target["note"] = f"{existing_note}；{note.strip()}" if existing_note else note.strip()
    store.write("pending_reconciliations", rows)
    return target


def detect_unmatched_large_deposits(
    store,
    flows: list[dict],
    snapshots: list[dict],
    market,
    through: str | date,
    *,
    lookback_days: int = 30,
    min_cny: Decimal = Decimal("30000"),
) -> list[dict]:
    """Flag large recent brokerage deposits when other funding accounts have neither matching outflows nor fresher snapshots."""
    day_str = str(through)
    end_day = date.fromisoformat(day_str)
    start_day = (end_day - timedelta(days=lookback_days)).isoformat()
    latest_snaps = _latest_verified_snapshot_dates(snapshots, day_str)
    fund_flows = store.read("fund_cashflows")

    # Paired cross-account transfer IDs (explicitly linked via group_id across >=2 accounts)
    groups: dict[str, set[str]] = {}
    for row in flows:
        if row.get("group_id") and row["date"] <= day_str:
            groups.setdefault(row["group_id"], set()).add(row["account_id"])
    paired_groups = {gid for gid, accts in groups.items() if len(accts) >= 2}

    alerts = []
    for row in flows:
        if (row["type"] != "DEPOSIT" or row["date"] < start_day or row["date"] > day_str
                or row["account_id"] not in brokerage_accounts(store)):
            continue
        if row.get("group_id") in paired_groups:
            continue
        fx = market.fx(row["currency"], row["date"])
        if fx is None:
            continue
        amount_cny = abs(decimal(row["amount"])) * fx
        if amount_cny < min_cny:
            continue

        dep_day = date.fromisoformat(row["date"])
        win_start = (dep_day - timedelta(days=7)).isoformat()
        win_end = min(end_day, dep_day + timedelta(days=2)).isoformat()

        # Check offsetting outflows recorded in other accounts around the deposit window
        offset_cny = Decimal("0")
        for other in flows:
            if (other["account_id"] != row["account_id"] and other["type"] == "WITHDRAWAL"
                    and win_start <= other["date"] <= win_end):
                ofx = market.fx(other["currency"], other["date"])
                if ofx is not None:
                    offset_cny += abs(decimal(other["amount"])) * ofx
        for frow in fund_flows:
            if frow["account_id"] != row["account_id"] and win_start <= frow["date"] <= win_end:
                amt = decimal(frow["amount_cny"])
                if amt < 0:
                    offset_cny += abs(amt)

        if offset_cny >= amount_cny * Decimal("0.70"):
            continue

        stale_sources = [
            f"{account_label(acct, store)}({latest_snaps[acct]})"
            for acct in sorted(k for k, v in store.accounts.items() if v["kind"] in {"bank", "wallet", "brokerage", "fund_platform", "wealth"})
            if acct != row["account_id"] and acct in latest_snaps and latest_snaps[acct] < row["date"]
        ]
        if not stale_sources:
            continue

        alerts.append({
            "id": f"AUTO-DEP-{row['id']}",
            "date": row["date"],
            "account_id": row["account_id"],
            "account_label": account_label(row["account_id"], store),
            "amount_cny": amount_cny.quantize(Decimal("0.01")),
            "stale_sources": stale_sources,
            "detail": (
                f"检测到 {account_label(row['account_id'], store)} 于 {row['date']} 外部入金 "
                f"{row['currency']} {decimal(row['amount']):,.2f}（约 ¥{amount_cny:,.0f}），"
                f"同期其他账户已登记流出仅 ¥{offset_cny:,.0f}，且以下账户快照仍早于入金日："
                f"{'、'.join(stale_sources[:4])}，请核查是否存在跨户双计或待补录快照"
            ),
        })
    return alerts


def gap_alerts(store, flows, snapshots, market, through: str | date) -> dict:
    """Unified view of manually tracked gaps plus auto-detected cross-account deposit risks."""
    day_str = str(through)
    open_items = list_gaps(store, include_resolved=False, through=day_str, snapshots=snapshots)
    auto_risks = detect_unmatched_large_deposits(store, flows, snapshots, market, day_str)
    total_impact = sum((it["impact_amount"] for it in open_items if it["impact_amount"] is not None), Decimal("0"))
    formatted_open = []
    for it in open_items:
        impact_txt = f"（估算影响 ~¥{it['impact_amount']:,.0f}）" if it["impact_amount"] else ""
        due_txt = f" · 截止 {it['due_date']}" + ("（已到期）" if it["overdue"] else "") if it["due_date"] else ""
        close_hint = f" · 检测到 {it['latest_snapshot_date']} 新快照，确认后可 fin gap resolve {it['id']}" if it["can_verify_close"] else ""
        detail = f"[{it['id']}] {it['account_label']} · {it['target']}{impact_txt}：{it['reason']}{due_txt}{close_hint}"
        formatted_open.append(it | {"detail": detail})
    urgent = [it for it in formatted_open if it["urgent"]] + [
        {"id": r["id"], "account_id": r["account_id"], "kind": "double_count_risk", "urgent": True, "detail": r["detail"]}
        for r in auto_risks
    ]
    return {
        "as_of": day_str,
        "open_items": formatted_open,
        "auto_deposit_risks": auto_risks,
        "total_impact_cny": total_impact.quantize(Decimal("0.01")),
        "urgent_items": urgent,
        "alerts": [it["detail"] for it in formatted_open] + [r["detail"] for r in auto_risks],
    }
