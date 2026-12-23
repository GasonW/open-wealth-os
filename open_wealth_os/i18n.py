"""Chinese display labels and bidirectional alias normalization for human-facing views."""
from __future__ import annotations

import re

from .storage import FinanceError

from .accounts import default_expense_accounts
CORE_DATE_ALIASES = {"today", "yesterday", "今天", "昨天", "前天"}
RESERVED_TRANSFER_WORDS = {"转账", "换汇", "还款", "信用卡还款", "提现"}
EXPENSE_CATEGORY_ALIASES = {
    "早饭": "三餐", "午饭": "三餐", "晚饭": "三餐", "咖啡": "咖啡茶饮",
    "奶茶": "咖啡茶饮", "茶饮": "咖啡茶饮", "滴滴": "打车", "网约车": "打车",
    "出租车": "打车", "专车": "打车", "地铁": "公共交通", "公交": "公共交通",
    "火车": "公共交通", "火车票": "公共交通", "高铁": "公共交通",
    "停车费": "停车", "加油": "自驾", "羽毛球": "运动", "健身": "运动",
    "电影": "文娱", "演出": "文娱", "话剧": "文娱",
    "水电": "水电网络", "宽带": "水电网络", "挂号": "门诊", "看病": "门诊",
    "医院": "门诊", "买药": "药品", "学费": "教育", "幼儿园": "托育",
    "送礼": "礼品", "礼金": "红包", "发薪": "工资", "年终奖": "奖金",
}


def effective_category_aliases(store):
    configured = store.category_aliases if store is not None and hasattr(store, "category_aliases") else {}
    return configured or dict(EXPENSE_CATEGORY_ALIASES)


def _canonical_subcategories(store):
    pairs = []
    for kind, parents in store.categories.items():
        for parent, children in parents.items():
            for child in children:
                pairs.append((kind, parent, child))
    return pairs


def resolve_expense_category(store, exp_type, category, subcategory):
    exp_type = normalize_expense_type(exp_type or "expense")
    if exp_type not in store.categories:
        raise FinanceError("收支类型须为 支出/expense 或 收入/income")
    if category in store.categories[exp_type] and not subcategory:
        return exp_type, category, ""
    aliases = effective_category_aliases(store)
    value = (subcategory or category).strip()
    mapped = aliases.get(value, value)
    for kind in (exp_type, *(kind for kind in store.categories if kind != exp_type)):
        for parent, children in store.categories[kind].items():
            if subcategory and category and category != parent:
                continue
            if not subcategory and "/" in mapped:
                target_parent, target_child = mapped.split("/", 1)
                if parent == target_parent and target_child in children:
                    return kind, parent, target_child
            child = value if subcategory and value in children else mapped
            if child in children:
                return kind, parent, child
        if category in store.categories[kind] and not subcategory:
            return kind, category, ""
    return exp_type, category, subcategory


def upsert_category_alias(store, alias, target, *, force=False):
    key = str(alias).strip()
    dest = str(target).strip()
    if not key or len(key) > 12 or re.search(r"[\s/|\\]", key) or key.isdigit():
        raise FinanceError("分类别名须为 1-12 个非空白字符，不能含斜杠/竖线或纯数字")
    if key in RESERVED_TRANSFER_WORDS:
        raise FinanceError(f"禁止将内部资金划转词 {key!r} 映射为收支分类")
    pairs = _canonical_subcategories(store)
    canonical_names = {parent for _, parent, _ in pairs} | {child for _, _, child in pairs}
    if key in canonical_names:
        raise FinanceError(f"{key!r} 已是标准分类名，不可作为别名覆写")
    if "/" in dest:
        t_parent, t_child = [part.strip() for part in dest.split("/", 1)]
        matches = [(k, p, c) for k, p, c in pairs if p == t_parent and c == t_child]
    else:
        matches = [(k, p, c) for k, p, c in pairs if c == dest]
    if not matches:
        raise FinanceError(f"目标 {dest!r} 不是 config/categories.json 中已有的标准二级分类，禁止私自造新分类")
    if len(matches) > 1:
        options = "、".join(f"{p}/{c}" for _, p, c in matches)
        raise FinanceError(f"目标 {dest!r} 存在重名二级分类（{options}），请用「一级/二级」指定")
    _, parent, child = matches[0]
    stored_target = child if sum(1 for _, _, c in pairs if c == child) == 1 else f"{parent}/{child}"
    data = {"category_aliases": effective_category_aliases(store), "date_aliases": store.date_aliases}
    existing = data["category_aliases"].get(key)
    if existing == stored_target:
        return {"状态": "已存在", "别名": key, "映射到": f"{parent}/{child}"}
    if existing is not None and not force:
        raise FinanceError(f"别名 {key!r} 已映射到 {existing!r}，禁止静默改写；确需调整请加 --force")
    data["category_aliases"][key] = stored_target
    store.save_aliases(data)
    return {"状态": "已更新" if existing is not None else "已新增", "别名": key, "映射到": f"{parent}/{child}"}


def upsert_date_alias(store, alias, offset, *, force=False):
    raw = str(alias).strip()
    key = raw.lower() if raw.isascii() else raw
    if not key or len(key) > 8 or re.search(r"[\s0-9/.\-|\\]", key):
        raise FinanceError("日期别名须为 1-8 个非数字、非空白字符（如 前天、大前天、前日）")
    try:
        days = int(offset)
    except (TypeError, ValueError):
        raise FinanceError("日期别名偏移量必须为 0 到 7 的整数天") from None
    if not (0 <= days <= 7):
        raise FinanceError("日期别名偏移量必须为 0 到 7 的整数天（0=今天，1=昨天，2=前天）")
    data = {"category_aliases": effective_category_aliases(store), "date_aliases": store.date_aliases}
    existing = data["date_aliases"].get(key)
    if existing == days:
        return {"状态": "已存在", "别名": key, "天数偏移": days}
    if existing is not None and not force:
        raise FinanceError(f"日期别名 {key!r} 已映射为今天减 {existing} 天，禁止静默改写；确需调整请加 --force")
    data["date_aliases"][key] = days
    store.save_aliases(data)
    return {"状态": "已更新" if existing is not None else "已新增", "别名": key, "天数偏移": days}


def remove_alias(store, kind, alias, *, force=False):
    if kind not in {"category", "date"}:
        raise FinanceError("类型须为 category 或 date")
    raw = str(alias).strip()
    key = raw.lower() if (kind == "date" and raw.isascii()) else raw
    data = {"category_aliases": effective_category_aliases(store), "date_aliases": store.date_aliases}
    bucket = data["category_aliases"] if kind == "category" else data["date_aliases"]
    if key not in bucket:
        raise FinanceError(f"未找到 {kind} 别名 {key!r}")
    if kind == "date" and key in CORE_DATE_ALIASES and not force:
        raise FinanceError(f"{key!r} 为内置基础日期词，不可删除（强删需加 --force）")
    removed = bucket.pop(key)
    store.save_aliases(data)
    return {"状态": "已删除", "类型": kind, "别名": key, "原映射": removed}

EXPENSE_TYPE_LABELS = {
    "expense": "支出",
    "income": "收入",
}
EXPENSE_TYPE_ALIASES = {
    "支出": "expense",
    "开销": "expense",
    "消费": "expense",
    "收入": "income",
    "入账": "income",
}

TRADE_SIDE_LABELS = {
    "BUY": "买入",
    "SELL": "卖出",
    "TRANSFER_IN": "转仓转入",
    "TRANSFER_OUT": "转仓转出",
}
TRADE_SIDE_ALIASES = {
    "买入": "BUY",
    "加仓": "BUY",
    "建仓": "BUY",
    "卖出": "SELL",
    "减仓": "SELL",
    "清仓": "SELL",
    "转仓转入": "TRANSFER_IN",
    "转入": "TRANSFER_IN",
    "转仓转出": "TRANSFER_OUT",
    "转出": "TRANSFER_OUT",
}

VERIFICATION_LABELS = {
    "verified_statement": "结单已核验",
    "verified_screenshot": "截图已核验",
    "provisional_oral": "口述待核",
    "provisional_manual": "手工补录",
    "provisional_workbook": "旧表迁移",
}
VERIFICATION_ALIASES = {label: code for code, label in VERIFICATION_LABELS.items()} | {
    "已核验结单": "verified_statement",
    "结单核验": "verified_statement",
    "已核验截图": "verified_screenshot",
    "截图核验": "verified_screenshot",
    "口述": "provisional_oral",
    "手工": "provisional_manual",
    "手工待核": "provisional_manual",
    "旧工作簿": "provisional_workbook",
}

SNAPSHOT_TYPE_LABELS = {
    "account_net": "账户净资产",
    "account_display": "栏目显示资产",
    "cash": "可用现金",
    "mmf": "货币基金",
    "holding": "证券持仓",
    "property": "房产",
    "liability": "负债",
}
SNAPSHOT_TYPE_ALIASES = {label: code for code, label in SNAPSHOT_TYPE_LABELS.items()} | {
    "净资产": "account_net",
    "账户净值": "account_net",
    "显示资产": "account_display",
    "现金": "cash",
    "持仓": "holding",
    "持仓市值": "holding",
    "不动产": "property",
    "贷款": "liability",
}

CASHFLOW_TYPE_LABELS = {
    "DEPOSIT": "入金",
    "WITHDRAWAL": "出金",
    "DIVIDEND": "股息分红",
    "DIVIDEND_TAX": "股息税",
    "FX": "换汇",
    "FEE": "账户费用",
    "INTEREST": "利息与返现",
    "INTERNAL_TRANSFER": "券商子账户划转",
    "FUND_SWEEP": "货币基金申赎",
    "SECURITY_TRANSFER": "证券转仓",
    "TRADE_SETTLEMENT": "证券交收",
    "AMBIGUOUS": "待归类流水",
}

PLAN_ID_LABELS = {
    "UNPLANNED-GATE-VIOLATION": "门禁违规待补卡",
    "HIST-UNPLANNED": "历史无预案",
    "HIST-DCA": "历史定投",
}

PLAN_TYPE_ALIASES = {
    "trade_plan": "trade_plan",
    "交易决策": "trade_plan",
    "交易计划": "trade_plan",
    "research": "research",
    "投研": "research",
    "投研笔记": "research",
    "研究": "research",
    "idea": "idea",
    "想法": "idea",
    "投资想法": "idea",
}

PLAN_STATUS_LABELS = {
    "draft": "草稿讨论中",
    "frozen": "已冻结待执行",
    "active": "持仓跟踪中",
    "closed": "已结案复盘",
    "cancelled": "已放弃",
}
PLAN_STATUS_ALIASES = {
    "draft": "draft",
    "草稿": "draft",
    "讨论中": "draft",
    "草稿讨论中": "draft",
    "未冻结": "draft",
    "frozen": "frozen",
    "已冻结": "frozen",
    "已冻结待执行": "frozen",
    "active": "active",
    "执行中": "active",
    "持仓中": "active",
    "持仓跟踪中": "active",
    "closed": "closed",
    "已结案": "closed",
    "已复盘": "closed",
    "已结案复盘": "closed",
    "cancelled": "cancelled",
    "已放弃": "cancelled",
    "已取消": "cancelled",
}

CURRENCY_SYMBOLS = {
    "CNY": "¥",
    "CNH": "¥",
    "USD": "$",
    "HKD": "HK$",
}


def account_label(value: str, store=None) -> str:
    if store and value in store.accounts:
        return store.accounts[value]["name"]
    return value


def normalize_account(value: str, store=None) -> str:
    text = value.strip()
    if store:
        if text in store.accounts:
            return text
        for code, meta in store.accounts.items():
            if text == meta.get("name") or text in meta.get("aliases", []):
                return code
    return text


def expense_type_label(value: str) -> str:
    return EXPENSE_TYPE_LABELS.get(value, value)


def normalize_expense_type(value: str) -> str:
    text = value.strip()
    return EXPENSE_TYPE_ALIASES.get(text, text)


def side_label(value: str) -> str:
    return TRADE_SIDE_LABELS.get(value, value)


def normalize_side(value: str) -> str:
    text = value.strip().upper()
    if text in TRADE_SIDE_LABELS:
        return text
    return TRADE_SIDE_ALIASES.get(value.strip(), value.strip())


def verification_label(value: str) -> str:
    return VERIFICATION_LABELS.get(value, value)


def normalize_verification(value: str) -> str:
    text = value.strip()
    return VERIFICATION_ALIASES.get(text, text)


def snapshot_type_label(value: str) -> str:
    return SNAPSHOT_TYPE_LABELS.get(value, value)


def normalize_snapshot_type(value: str) -> str:
    text = value.strip()
    return SNAPSHOT_TYPE_ALIASES.get(text, text)


def cashflow_type_label(value: str) -> str:
    return CASHFLOW_TYPE_LABELS.get(value, value)


def normalize_plan_type(value: str) -> str:
    if not isinstance(value, str):
        return ""
    return PLAN_TYPE_ALIASES.get(value.strip(), value.strip())


def normalize_plan_status(value: str) -> str:
    if not isinstance(value, str):
        return ""
    return PLAN_STATUS_ALIASES.get(value.strip(), value.strip())


def plan_status_label(value: str) -> str:
    canonical = normalize_plan_status(value)
    return PLAN_STATUS_LABELS.get(canonical, value)


def normalize_plan_directions(value: str) -> set[str]:
    if not isinstance(value, str):
        return set()
    parts = [p.strip() for p in value.replace("、", "/").replace(",", "/").split("/") if p.strip()]
    result = set()
    for part in parts:
        mapped = normalize_side(part)
        result.add(mapped)
    return result


def asset_name(store, code: str, market: str = "") -> str:
    if not code or code == "TOTAL":
        return ""
    if market and f"{market}:{code}" in store.assets:
        return store.assets[f"{market}:{code}"].get("standard_name", "")
    for key, meta in store.assets.items():
        if meta.get("code") == code:
            return meta.get("standard_name", "")
    return ""


def asset_display(store, code: str, market: str = "") -> str:
    if not code:
        return "—"
    name = asset_name(store, code, market)
    if name and name.upper() != code.upper():
        return f"{name} ({code})"
    return code


def plan_display(plan_id: str, cards: dict | None = None, relative_prefix: str = "") -> str:
    if not plan_id:
        return "—"
    if plan_id in PLAN_ID_LABELS:
        return PLAN_ID_LABELS[plan_id]
    if cards and plan_id in cards:
        path, _, _ = cards[plan_id]
        stem = path.stem
        short = stem.split(" - ", 1)[1] if " - " in stem else stem
        if relative_prefix:
            encoded = f"{relative_prefix}{path.name}".replace(" ", "%20")
            return f"[{short}]({encoded})"
        return short
    return plan_id
