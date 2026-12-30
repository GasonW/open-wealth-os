"""Validate structured CSV ledgers and bridge free-form notes."""
import re
import unicodedata
from urllib.parse import quote, unquote

from .i18n import (
    default_expense_accounts, normalize_account, normalize_expense_type,
    normalize_snapshot_type, normalize_verification, resolve_expense_category,
)
from .storage import (
    HOUSEHOLD, MARKETS, TABLES, FinanceError, atomic_write, decimal,
    icloud_files, icloud_pending, icloud_warning, iso_date, md_cell, parse_date, ticker, unique,
)
from .vault_bridge import bridge_notes, should_bridge_file

AMOUNT_CURRENCIES = {"¥": "CNY", "元": "CNY", "人民币": "CNY", "$": "USD", "US$": "USD",
                     "美元": "USD", "HK$": "HKD", "港元": "HKD", "港币": "HKD"}
INTERNAL_CATEGORIES = {"转账", "换汇", "还款", "信用卡还款", "提现"}
INTERNAL_NOTES = re.compile(r"^(?:账户间转账|内部转账|本人转账|换汇|信用卡还款|提现到银行卡)$")
INTERNAL_ERROR = "账户间转账、换汇或信用卡还款不计入日常收支；请记入资金流水或使用 fin snapshot add 更新余额"
POLICY_DETAILS = HOUSEHOLD


class SyncResult(dict):
    def __init__(self):
        super().__init__()
        self.warnings = []
        self.upserted = None


def handwritten_amount(raw, currency):
    value = unicodedata.normalize("NFKC", raw).strip()
    match = re.fullmatch(r"([+-]?)\s*(HK\$|US\$|¥|\$)?\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\s*(人民币|美元|港元|港币|元)?",
                         value, flags=re.I)
    if not match:
        decimal(value)
        return value
    sign, prefix, amount, suffix = match.groups()
    if any(AMOUNT_CURRENCIES[unit.upper()] != currency for unit in (prefix, suffix) if unit):
        raise FinanceError(f"金额符号与币种不匹配 {raw!r} / {currency}")
    value = sign + amount.replace(",", "")
    decimal(value)
    return value


def normalize_md_row(store, name, row, *, today=None):
    normalized = dict(row)
    if name == "expenses":
        normalized["type"] = normalize_expense_type(normalized["type"])
        normalized["account_id"] = normalize_account(
            normalized["account_id"] or default_expense_accounts(store).get(normalized["currency"], ""), store)
        if store is not None and normalized["category"].strip() not in INTERNAL_CATEGORIES:
            normalized["type"], normalized["category"], normalized["subcategory"] = resolve_expense_category(
                store, normalized["type"], normalized["category"], normalized["subcategory"])
    elif name == "asset_snapshots":
        normalized["account_id"] = normalize_account(normalized["account_id"], store)
        normalized["type"] = normalize_snapshot_type(normalized["type"])
        normalized["verification_status"] = normalize_verification(normalized["verification_status"])
    date_aliases = store.date_aliases if store is not None and hasattr(store, "date_aliases") else None
    if "date" in normalized:
        normalized["date"] = parse_date(normalized["date"], today, date_aliases=date_aliases)
    elif normalized["renewal_date"]:
        normalized["renewal_date"] = parse_date(normalized["renewal_date"], today, date_aliases=date_aliases)
    amount_key = "annual_premium" if name == "insurance_policies" else "amount"
    if normalized[amount_key]:
        normalized[amount_key] = handwritten_amount(normalized[amount_key], normalized["currency"])
    if name == "asset_snapshots" and normalized["type"] == "liability" and normalized["amount"].startswith("-"):
        normalized["amount"] = normalized["amount"][1:]
    if name == "asset_snapshots" and normalized["type"] == "holding":
        market = normalized.get("market") or next((m for m, c in MARKETS.items() if c == normalized["currency"]), "")
        normalized["code"] = ticker(normalized["code"], market)
    return normalized


def validate(store, name, row):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", row["id"]):
        raise FinanceError("ID 须由字母、数字、短横线或下划线组成")
    if name == "expenses":
        if row["category"].strip() in INTERNAL_CATEGORIES or INTERNAL_NOTES.fullmatch(row["note"].strip()):
            raise FinanceError(INTERNAL_ERROR)
        iso_date(row["date"])
        store.account_currency(row["account_id"], row["currency"])
        decimal(row["amount"], positive=True)
        categories = store.categories.get(row["type"], {})
        if row["category"] not in categories or (
            row["subcategory"] and row["subcategory"] not in categories[row["category"]]
        ):
            raise FinanceError(f"{row['id']} 的收支类别不在字典")
        if not row["source"] or not row["note"]:
            raise FinanceError("收支需注明事项及来源")
    elif name == "insurance_policies":
        if row["member"] not in store.settings["insured_members"] or not row["category"] or not row["product"]:
            raise FinanceError("保单需要已登记的家庭成员、险种及产品")
        if row["currency"] not in {"CNY", "HKD", "USD"} or row["status"] not in {"待核验", "生效", "待续保", "终止"}:
            raise FinanceError("保单币种或状态不在字典")
        if row["annual_premium"]:
            decimal(row["annual_premium"], nonnegative=True)
        if row["renewal_date"]:
            iso_date(row["renewal_date"])
    else:
        iso_date(row["date"])
        store.account_currency(row["account_id"], row["currency"])
        if row.get("owner") and row["owner"] not in {m["id"] for m in store.settings["members"]}:
            raise FinanceError("快照成员未登记")
        if row["type"] not in {"holding", "account_net", "account_display", "cash", "mmf", "property", "liability"}:
            raise FinanceError("资产快照类型无效")
        decimal(row["amount"], nonnegative=row["type"] == "liability")
        if row["type"] == "holding":
            decimal(row["quantity"], positive=True)
            if not row["code"]:
                raise FinanceError("持仓快照缺证券代码")
        if row["verification_status"] not in {"verified_screenshot", "verified_statement", "provisional_oral", "provisional_manual"} or not row["source"]:
            raise FinanceError("资产快照需要核验状态与来源")


def policy_detail_path(value):
    detail = re.fullmatch(r"\[[^\]]*\]\(([^)]+)\)|\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", value)
    target = unquote(next(value for value in detail.groups() if value)) if detail else value
    if target:
        relative = HOUSEHOLD / target
        if not relative.suffix:
            relative = relative.with_suffix(".md")
        if relative.is_relative_to(POLICY_DETAILS) and relative.suffix == ".md" and ".." not in relative.parts:
            return relative
    return None


def policy_detail(row, vaults, pending, outputs):
    relative = policy_detail_path(row["detail"])
    if relative:
        if relative in pending:
            return row
        available = [vault / relative for vault in vaults if (vault / relative).is_file()]
        if available:
            if len(available) < len(vaults):
                for vault in vaults:
                    outputs[vault / relative] = available[0].read_text()
            return row
    names = [re.sub(r"[/\\\x00-\x1f]", "_", row[key]) for key in ("member", "product")]
    relative = POLICY_DETAILS / f"{row['id']}_{'_'.join(names)}.md"
    if relative in pending or any(icloud_pending(vault / relative) for vault in vaults):
        raise FinanceError(icloud_warning(relative))
    if not any((vault / relative).is_file() for vault in vaults):
        template = POLICY_DETAILS / "_保单记录模板.md"
        path = next((vault / template for vault in vaults if (vault / template).is_file()), None)
        values = {
            "保单 ID": row["id"], "被保人及投保人": row["member"],
            "险种、产品、保险公司": f"{row['category']} / {row['product']}",
            "生效与续保日期": row["renewal_date"], "保障项目与保额": row["coverage"],
            "年保费及币种": f"{row['annual_premium']} {row['currency']}" if row["annual_premium"] else "",
            "状态与保障缺口": " / ".join(filter(None, (row["status"], row["gap"]))),
        }
        form = path.read_text() if path else (
            "# 保单详情\n\n| 项目 | 内容 |\n| --- | --- |\n" + "".join(f"| {key} | |\n" for key in values))
        content = re.sub(r"^\| ([^|]+?) \| \|$", lambda m: f"| {m[1]} | {md_cell(values.get(m[1], ''))} |",
                         form, flags=re.M)
        for vault in vaults:
            outputs[vault / relative] = content
    link = quote(relative.relative_to(HOUSEHOLD).as_posix(), safe="/", encoding="utf-8")
    return row | {"detail": f"[详情]({link})"}


def count_bad_rows(store):
    return 0


def sync(store, extra_expense=None, *, upsert=None, quarantine_bad_rows=False, baselines=None):
    result, outputs = SyncResult(), {}
    vaults = tuple(filter(None, (store.vault, store.mirror_vault)))
    pending = {rel for vault in vaults
               for rel in icloud_files(vault, download=True, include=should_bridge_file)[0]}
    result.warnings.extend(icloud_warning(rel) for rel in sorted(pending))

    for name in TABLES:
        original = store.read(name)
        rows = unique(original)
        is_batch = name == "expenses" and isinstance(extra_expense, (list, tuple))
        if upsert and upsert[0] == name:
            incoming = (upsert[1],)
        elif name == "expenses" and extra_expense:
            incoming = extra_expense if is_batch else (extra_expense,)
        else:
            incoming = ()

        seen = set()
        for index, candidate in enumerate(incoming, 1):
            try:
                row = normalize_md_row(store, name, candidate)
                validate(store, name, row)
                if row["id"] in seen:
                    raise FinanceError(f"批次内重复 ID {row['id']}")
            except FinanceError as exc:
                if is_batch:
                    raise FinanceError(f"第 {index} 条记录无效：{exc}") from None
                raise
            seen.add(row["id"])
            if name == "insurance_policies":
                existing = rows.get(row["id"])
                if existing is None and row["id"].startswith("POL-AUTO-"):
                    matches = [prior for prior in rows.values() if all(
                        prior[key] == row[key] for key in ("member", "category", "product")
                    )]
                    if len(matches) > 1:
                        raise FinanceError("同一成员与产品有多份保单，请指定 --id")
                    existing = matches[0] if matches else None
                if existing:
                    row.update(id=existing["id"], detail=existing["detail"])
                row = policy_detail(row, vaults, pending, outputs)
            if upsert:
                result.upserted = row
            rows[row["id"]] = row

        for row in rows.values():
            validate(store, name, row)
        result[name] = sorted(rows.values(), key=lambda row: (row.get("date", ""), row["id"]))

    notes = bridge_notes(store, baselines=baselines, pending=pending, warnings=result.warnings)
    if notes["conflicts"]:
        result.warnings.append(f"{notes['conflicts']} 份笔记已保留云端冲突副本，见 90_同步冲突待处理")
    with store.transaction(*result):
        for name, rows in result.items():
            store.write(name, rows)
    for path, content in outputs.items():
        atomic_write(path, content)
    return result
