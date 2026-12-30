"""Validate extracted facts, preview risk, then commit or restore exact CSV bytes."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
from uuid import uuid4

from . import sync, trades
from .opening import epoch
from .storage import (CURRENCIES, FIELDS, MARKETS, TABLES, FinanceError, atomic_write, complete,
                      decimal, iso_date, sync_directory, ticker)
from .workspace import write_json

KEYS = {
    "opening_balances": "account_id date kind market code currency",
    "asset_snapshots": "account_id date type market code currency owner amount quantity",
    "wealth_holdings": "account_id sub_account name fund_code currency",
    "trades": "account_id trade_date market code side quantity price",
    "cashflows": "account_id date type currency code amount",
    "expenses": "account_id date type category subcategory note amount currency",
    "insurance_policies": "member category product",
}
TOLERANCE = Decimal("0.01")
FLOW_TYPES = set("DEPOSIT WITHDRAWAL INTEREST FEE DIVIDEND DIVIDEND_TAX FX FUND_SWEEP INTERNAL_TRANSFER SECURITY_TRANSFER TRADE_SETTLEMENT".split())


def now():
    return datetime.now(timezone.utc).isoformat()


def normalize(store, name, raw, ident, *, existing=False):
    if not isinstance(raw, dict) or raw.keys() - set(FIELDS[name]):
        raise FinanceError("记录必须是对象且字段须与 CSV 表头一致")
    raw = raw.copy()
    if isinstance(raw.get("lookthrough_json"), dict):
        raw["lookthrough_json"] = json.dumps(raw["lookthrough_json"], ensure_ascii=False)
    if any(isinstance(v, (dict, list, bool)) for v in raw.values()):
        raise FinanceError("字段需为标量")
    row = complete(name, **{k: str(v).strip() if v is not None else "" for k, v in raw.items()})
    if not existing:
        row["id"] = row["id"] or ident
        if "source" in row:
            row["source"] = row["source"] or "stage"
        if "verification_status" in row:
            row["verification_status"] = row["verification_status"] or "provisional_manual"
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}", row["id"]):
        raise FinanceError("无效记录 ID")
    if row.get("verification_status") and row["verification_status"] not in trades.UPGRADABLE | {trades.STATEMENT}:
        raise FinanceError("无效核验状态")
    if row["currency"] not in CURRENCIES:
        raise FinanceError("缺少或不支持该币种")
    if "account_id" in row:
        store.account_currency(row["account_id"], row["currency"])
    if name in TABLES:
        if not existing:
            row = sync.normalize_md_row(store, name, row)
        sync.validate(store, name, row)
    if name == "trades":
        return trades.validate(store, row, gate=not existing)
    if name == "opening_balances":
        iso_date(row["date"])
        if row["kind"] not in {"cash", "holding", "account_nav", "mmf"} or row["superseded_by"]:
            raise FinanceError("期初类型无效或已被替代")
        decimal(row["opening_value"])
        for key in ("unit_cost", "total_cost"):
            if row[key]:
                decimal(row[key], nonnegative=True)
    if name == "cashflows":
        day = iso_date(row["date"])
        if row["settle_date"] and iso_date(row["settle_date"]) < day:
            raise FinanceError("交收日期早于流水日期")
        amount = decimal(row["amount"])
        if (row["type"] not in FLOW_TYPES or (row["type"] == "DEPOSIT" and amount <= 0)
                or (row["type"] == "WITHDRAWAL" and amount >= 0)):
            raise FinanceError("无效流水类型或出入金符号")
    if row.get("market") and row["market"] not in MARKETS:
        raise FinanceError("无效证券市场")
    if row.get("kind", row.get("type")) == "holding" or (name == "cashflows" and row["code"]):
        market = row["market"] or next((m for m, c in MARKETS.items() if c == row["currency"]), "")
        if MARKETS.get(market) != row["currency"]:
            raise FinanceError("市场与币种不匹配")
        row.update(code=ticker(row["code"], market), market=market)
        if name != "cashflows":
            decimal(row["quantity"], positive=True)
    if name == "wealth_holdings":
        iso_date(row["as_of"])
        if not row["name"] or row["valuation_mode"] not in {"manual_value", "snapshot_bridged", "unit_quote"}:
            raise FinanceError("产品名称或估值模式无效")
        for k in ("shares", "gold_grams", "cost_amount", "value_amount", "cum_pnl_amount", "return_pct"):
            if row[k]:
                decimal(row[k], positive=k in {"shares", "gold_grams"},
                        nonnegative=k in {"cost_amount", "value_amount"})
        for k in ("fund_code", "quote_code"):
            if row[k]:
                ticker(row[k], "基金")
        if not row["value_amount"] and not (row["valuation_mode"] == "unit_quote" and
                (row["gold_grams"] or row["shares"] and (row["fund_code"] or row["quote_code"]))):
            raise FinanceError("产品缺少市值或可估值份额")
        weights = json.loads(row["lookthrough_json"] or "{}")
        if not isinstance(weights, dict) or sum(decimal(v, nonnegative=True) for k, v in weights.items()
                if k not in {"as_of", "raw_classes", "note", "source"}) > 1:
            raise FinanceError("无效穿透比例")
    return row


def keys(name, row):
    yield ("id", row["id"])
    if row.get("broker_order_id"):
        yield ("order", row["account_id"], row["broker_order_id"])
    fields = []
    for k in KEYS[name].split():
        v = row[k]
        if k in {"amount", "price", "quantity"} and v:
            v = decimal(v)
        if k == "market" and not v and row.get("type") == "holding":
            v = next((m for m, c in MARKETS.items() if c == row["currency"]), "")
        fields.append(v)
    yield ("business", *fields)


def cross_check(store, totals, records, issues):
    details, navs = defaultdict(list), defaultdict(list)
    detail_dates, nav_dates = defaultdict(set), defaultdict(set)
    all_keys = set()
    for name, rows in records.items():
        if name not in {"opening_balances", "asset_snapshots", "wealth_holdings"}:
            continue
        for r in rows:
            key = r["account_id"], r["currency"]
            all_keys.add(key)
            kind = r.get("kind", r.get("type"))
            day = r.get("date", r.get("as_of", ""))
            value = r.get("opening_value", r.get("amount", r.get("value_amount")))
            if kind in {"account_net", "account_display", "account_nav"}:
                navs[key].append(decimal(value) if value else None)
                if day:
                    nav_dates[key].add(day)
            else:
                details[key].append(decimal(value) if value else None)
                if day:
                    detail_dates[key].add(day)
    checks = []
    checked_keys = set()
    for i, item in enumerate(totals, 1):
        try:
            if (not isinstance(item, dict)
                    or not {"account_id", "currency", "total_nav"} <= set(item)
                    or set(item) - {"account_id", "currency", "total_nav", "date"}):
                raise FinanceError("总资产校验字段不完整")
            acct, ccy = str(item["account_id"]), str(item["currency"])
            expected_date = str(item["date"]).strip() if item.get("date") else ""
            if expected_date:
                iso_date(expected_date)
            store.account_currency(acct, ccy)
            expected = decimal(item["total_nav"])
            key = acct, ccy
            checked_keys.add(key)
            has_details = bool(details[key])
            values = details[key] or navs[key]
            dates = sorted(detail_dates[key] if has_details else nav_dates[key])
            incompatible = has_details and (
                len(detail_dates[key]) > 1 or (expected_date and detail_dates[key] != {expected_date})
            )
            actual = None if incompatible else (sum(values) if values and None not in values else None)
            diff = actual - expected if actual is not None else None
            nav_mismatch = any(v is None or abs(v - expected) > TOLERANCE for v in navs[key])
            if incompatible:
                status = "incompatible_scope"
            elif diff is None or abs(diff) > TOLERANCE or nav_mismatch:
                status = "mismatch"
            elif not has_details:
                status = "total_only"
            elif diff == 0:
                status = "matched"
            else:
                status = "within_tolerance"
            check = dict(account_id=acct, currency=ccy, expected=str(expected),
                         actual=str(actual) if actual is not None else None,
                         difference=str(diff) if diff is not None else None,
                         status=status, dates=dates)
            checks.append(check)
            if status == "incompatible_scope":
                issues.append(dict(code="INCOMPATIBLE_SCOPE", **check,
                                   reason="明细跨越多个估值日或与总额日期不一致，不能直接相加核平"))
            elif status == "mismatch":
                issues.append(dict(code="ARITHMETIC_MISMATCH", **check, reason="明细与总额不符或缺少市值"))
        except ValueError as exc:
            issues.append(dict(code="INVALID_FIELD", table="expected_account_totals", row=i, reason=str(exc)))
    statuses = [c["status"] for c in checks]
    if not checks:
        summary_status = "not_checked"
    elif "mismatch" in statuses:
        summary_status = "mismatch"
    elif "incompatible_scope" in statuses:
        summary_status = "incompatible_scope"
    elif all_keys - checked_keys:
        summary_status = "partial"
    elif all(s == "total_only" for s in statuses):
        summary_status = "total_only"
    elif "within_tolerance" in statuses:
        summary_status = "within_tolerance"
    else:
        summary_status = "matched"
    return checks, dict(status=summary_status, checked=len(checked_keys), total_scopes=len(all_keys))


def inspect_batch(store, batch, *, skip_duplicates=False, skip_pre_opening=False):
    payload = batch["payload"]
    issues, skipped, warnings, records, pre_opening_records = [], [], [], {}, {}
    _, starts = epoch(store, "9999-12-31")
    for name in KEYS:
        if not payload.get(name):
            continue
        seen = {key for row in store.read(name) for key in keys(name, row)}
        for i, raw in enumerate(payload[name], 1):
            location = dict(table=name, row=i)
            try:
                row = normalize(store, name, raw, f"S-{batch['batch_id']}-{i}")
                acct = row.get("account_id")
                if name == "opening_balances" and starts.setdefault(acct, row["date"]) != row["date"]:
                    raise FinanceError("同一账户须使用同一个有效期初日期")
                marks = set(keys(name, row))
                alerts = []
                if marks & seen:
                    alerts.append(("DUPLICATE_SUSPECT", skip_duplicates, "ID、订单号或业务键重复"))
                if name in {"trades", "cashflows"} and row.get("trade_date", row.get("date")) <= starts.get(acct, ""):
                    alerts.append(("PRE_OPENING_OVERLAP", skip_pre_opening, f"日期不晚于期初 {starts[acct]}"))
                if alerts:
                    codes_only = {code for code, _, _ in alerts}
                    if codes_only == {"PRE_OPENING_OVERLAP"}:
                        pre_opening_records.setdefault(name, []).append(row)
                    for code, skip, reason in alerts:
                        (skipped if skip else issues).append(dict(code=code, reason=reason, **location))
                    continue
                if name == "wealth_holdings" and row["cost_amount"] and row["value_amount"] and row["return_pct"]:
                    cost_v = decimal(row["cost_amount"])
                    val_v = decimal(row["value_amount"])
                    rep_pct = decimal(row["return_pct"])
                    if cost_v > 0:
                        implied_pct = (val_v - cost_v) / cost_v * Decimal("100")
                        if abs(implied_pct - rep_pct) > Decimal("1.0"):
                            warnings.append(dict(
                                code="COST_RETURN_MISMATCH", **location,
                                reason=f"成本与市值推算收益率 {implied_pct:.2f}% 与填报收益率 {rep_pct:.2f}% 口径不一致",
                            ))
                seen.update(marks)
                records.setdefault(name, []).append(row)
            except (ValueError, ArithmeticError) as exc:
                issues.append(dict(code="INVALID_FIELD", reason=str(exc), **location))
    checks, check_summary = cross_check(store, payload.get("expected_account_totals", []), records, issues)
    return dict(batch_id=batch["batch_id"], status=batch["status"], valid=not issues,
                issues=issues, skipped=skipped, warnings=warnings, checks=checks,
                check_summary=check_summary, records=records,
                pre_opening_records=pre_opening_records,
                counts={k: len(v) for k, v in records.items()})


def create(store, payload):
    if not isinstance(payload, dict) or payload.keys() - (KEYS.keys() | {"expected_account_totals"}):
        raise FinanceError("请按账本表名提供 JSON 对象")
    if any(not isinstance(v, list) for v in payload.values()) or not any(payload.get(k) for k in KEYS):
        raise FinanceError("各表须为数组且至少有一条记录")
    ident = uuid4().hex
    batch = dict(batch_id=ident, status="pending", created_at=now(), payload=payload)
    write_json(store.state / "staging" / (ident + ".json"), batch)
    preview = inspect_batch(store, batch)
    from .insight import build_feedback
    preview["feedback"] = build_feedback(store, preview=preview, write_status="preview")
    return preview


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def read_bytes(store, name):
    path = store.root / "ledger" / (name + ".csv")
    return path.read_bytes() if path.exists() else None


def commit(store, batch, backup, *, build=False, **flags):
    preview = inspect_batch(store, batch, **flags)
    if not preview["valid"]:
        return preview | {"status": "blocked"}
    records = preview["records"]
    if not records:
        raise FinanceError("排除后无可提交记录")
    previous = {k: read_bytes(store, k) for k in records}
    before = {k: digest(v) for k, v in previous.items()}
    write_json(backup, dict(batch_id=batch["batch_id"], before=before,
                           csv={k: v.decode() if v is not None else None for k, v in previous.items()}))
    with store.transaction(*records, batch=batch):
        for name, additions in records.items():
            rows = store.read(name) + additions
            if name in TABLES:
                rows.sort(key=lambda r: (r.get("date", ""), r["id"]))
            store.write(name, rows)
        batch.update(status="committed", committed_at=now(), before=before,
                     after={k: digest(read_bytes(store, k)) for k in records},
                     counts=preview["counts"], skipped=preview["skipped"])
    result = summary(batch)
    if build:
        from .reports import build as rebuild
        try:
            months = {r["date"][:7] for r in records.get("expenses", [])}
            result["build"] = rebuild(store, extra_months=months)
        except (OSError, ValueError) as exc:
            result["build_error"] = f"账本已提交，请勿重复入账。看板生成失败 {exc}"
    from .insight import build_feedback
    retracts = []
    if records.get("cashflows") and any(r["type"] in {"DEPOSIT", "WITHDRAWAL"} for r in records["cashflows"]):
        retracts.append("补入外部资金流后，此前按零出入金估算的期间收益率已失效，须按最新资金流重算。")
    delta = {
        "kind": "committed_evidence",
        "changes": [f"{k}: +{v}" for k, v in preview["counts"].items()],
        "retracts": retracts,
    }
    result["feedback"] = build_feedback(store, write_status="committed", delta=delta)
    return result


def undo(store, batch, backup):
    prior = json.loads(backup.read_text())
    names = batch["after"].keys()
    if (not names or not names <= KEYS.keys() or prior["batch_id"] != batch["batch_id"]
            or prior["csv"].keys() != names or batch["before"].keys() != names):
        raise FinanceError("批次与备份不匹配")
    for name in names:
        data = prior["csv"][name]
        if digest(data.encode() if data is not None else None) != batch["before"][name]:
            raise FinanceError("备份指纹不匹配")
        if digest(read_bytes(store, name)) != batch["after"][name]:
            raise FinanceError(f"UNDO_CONFLICT {name} 已有后续写入，拒绝覆盖")
    with store.transaction(*names, batch=batch):
        for name, data in prior["csv"].items():
            path = store.root / "ledger" / (name + ".csv")
            if data is None:
                path.unlink()
                sync_directory(path.parent)
            else:
                atomic_write(path, data)
        batch.update(status="undone", undone_at=now())
    from .insight import build_feedback
    result = summary(batch)
    result["feedback"] = build_feedback(
        store,
        write_status="undone",
        delta={"kind": "undone_commit", "changes": [f"{k}: restored" for k in names],
               "retracts": [f"已撤销批次 {batch['batch_id']}，其衍生的入账结论已作废。"]},
    )
    return result


def summary(batch):
    return {k: v for k, v in batch.items() if k != "payload"}


def stage(store, operation, batch_id=None, **kwargs):
    with store.lock():
        folder = store.state / "staging"
        if operation == "create":
            return create(store, kwargs["payload"])
        if operation == "list":
            return {"batches": sorted((summary(json.loads(p.read_text())) for p in folder.glob("*.json")),
                                      key=lambda r: r["created_at"], reverse=True)}
        if not re.fullmatch("[0-9a-f]{32}", batch_id or ""):
            raise FinanceError("无效批次编号")
        path = folder / (batch_id + ".json")
        backup = store.state / "batches" / (batch_id + ".backup.json")
        batch = json.loads(path.read_text())
        if batch["batch_id"] != batch_id or batch["status"] != ("committed" if operation == "undo" else "pending"):
            raise FinanceError("批次状态不允许该操作")
        if operation == "preview":
            preview = inspect_batch(store, batch)
            from .insight import build_feedback
            preview["feedback"] = build_feedback(store, preview=preview, write_status="preview")
            return preview
        if operation == "discard":
            batch.update(status="discarded", discarded_at=now())
            batch.pop("payload")
            write_json(path, batch)
            return batch
        if operation == "undo":
            return undo(store, batch, backup)
        return commit(store, batch, backup, **kwargs)
