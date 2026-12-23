"""Decision cards use a small portable frontmatter convention."""
import hashlib
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .i18n import normalize_plan_directions, normalize_plan_status, normalize_plan_type, normalize_side, side_label
from .storage import PLANS, PRINCIPLES, FinanceError, atomic_write, icloud_conflict, icloud_pending, icloud_warning, ticker

SECTIONS = (
    "交易意图与动念溯源",
    "核心支点与预期差",
    "一手证据与未知盲区",
    "估值锚与赔率框算",
    "仓位角色与机会成本",
    "可观察反证与退出矩阵",
    "极端波动压力预演",
    "红队质询闭环与下单确认",
)
SECTIONS_V2 = (
    "决策概览",
    "核心假设",
    "证据底稿",
    "情景与赔率",
    "事前验尸",
    "硬退出与加仓规则",
)
V2_ALIASES = {
    "退出与加仓规则": "硬退出与加仓规则",
    "硬退出线": "硬退出与加仓规则",
}
POSTTRADE_HEADING = re.compile(r"^##\s+(?:\d+[\.、)）]\s*)?(?:成交与复盘|成交与事后复盘卡|事后复盘|Agent\s*红队讨论记录)[^\n]*$", flags=re.M)
V2_START = re.compile(r"^##\s+(?:1[\.、)）]\s*)?决策概览[^\n]*$", flags=re.M)
INVALID = re.compile(r"待填|研究中|待补|待定|待澄清|待核查|TODO|TBD|____|^[-—…\s]+$", re.I)
FROZEN_ERROR = "已冻结决策卡的【交易前必填卡】禁止事后修改，请在【成交与事后复盘卡】追加复盘"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def frontmatter(text):
    if not text.startswith("---\n"):
        return {}, text
    head, footer, body = text[4:].partition("\n---\n")
    if not footer:
        raise FinanceError("YAML frontmatter 缺少结束标记")
    fields, previous = {}, None
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("- ") and previous and isinstance(fields[previous], list):
            fields[previous].append(line.lstrip()[2:].strip("'\""))
            continue
        key, separator, raw = line.partition(":")
        if not separator or not re.fullmatch(r"\w+", key) or key in fields:
            raise FinanceError("frontmatter 需使用标准字段和单层列表")
        raw = raw.strip()
        if raw.startswith("[") and raw.endswith("]"):
            try:
                value = json.loads(raw)
            except ValueError:
                value = [part.strip().strip("'\"") for part in raw[1:-1].split(",") if part.strip()]
        elif raw.startswith('"') and raw.endswith('"'):
            try:
                value = json.loads(raw)
            except ValueError:
                value = raw.strip('"')
        elif raw:
            value = raw.strip("'\"")
        else:
            value = []
        fields[key] = value
        previous = key
    return fields, body


def inventory(store, *, strict=True, vault=None):
    cards, duplicates = {}, set()
    for path in sorted(((vault or store.vault) / PLANS).glob("*.md")):
        if path.name.startswith("_") or "冲突副本" in path.name or icloud_conflict(path):
            continue
        try:
            fields, body = frontmatter(path.read_text())
            ident = fields.get("plan_id")
            if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", ident):
                raise FinanceError(f"{path.name} 缺少有效 plan_id")
        except FileNotFoundError:
            if icloud_pending(path):
                continue
            raise
        except FinanceError:
            if strict:
                raise
            continue
        if ident in cards or ident in duplicates:
            if strict:
                raise FinanceError(f"重复的 plan_id {ident}")
            duplicates.add(ident)
            cards.pop(ident, None)
            continue
        cards[ident] = (path, fields, body)
    return cards


def find_plan(store, target, entries):
    target = str(target)
    entry = entries.get(target)
    if not entry:
        entry = next((entry for entry in entries.values() if target in {
            str(entry[0]), entry[0].name, str(PLANS / entry[0].name),
        }), None)
    if not entry:
        raise FinanceError("找不到交易决策卡，请先在决策目录建卡")
    return entry


def is_v2_card(body):
    return not re.search(r"^## 交易前必填卡[^\n]*$", body, flags=re.M) and bool(V2_START.search(body))


def pretrade(body):
    v1 = re.search(r"^## 交易前必填卡[^\n]*\n(.*?)(?=^#{1,2}\s|\Z)", body, flags=re.M | re.S)
    if v1:
        return v1
    start = V2_START.search(body)
    if not start:
        return None
    rest = body[start.start():]
    end = POSTTRADE_HEADING.search(rest)
    block = rest[:end.start()] if end else rest
    return re.match(r"([\s\S]*)", block)


def card_hash(body):
    card = pretrade(body)
    if not card:
        return hashlib.sha256(b"").hexdigest()
    raw = card[1]
    normalized = "\n".join(line.rstrip() for line in raw.splitlines()).strip("\n")
    return hashlib.sha256(normalized.encode()).hexdigest()


def assert_frozen_integrity(store, fields, body):
    digest = card_hash(body)
    repeated = (
        len(re.findall(r"^## 交易前必填卡[^\n]*$", body, flags=re.M)) > 1
        or len(V2_START.findall(body)) > 1
    )
    if "frozen_card_sha256" in fields and (repeated or fields["frozen_card_sha256"] != digest):
        raise FinanceError(FROZEN_ERROR)
    ident = fields.get("plan_id", "")
    if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", ident):
        return
    for path in sorted((store.root / "archive_mirror" / "冻结版本" / ident).glob("*.md")):
        original, archived = frontmatter(path.read_text())
        expected = original.get("frozen_card_sha256") or card_hash(archived)
        if repeated or digest != expected:
            raise FinanceError(FROZEN_ERROR)


def _lint_v2(fields, body, *, quantitative=False):
    card = pretrade(body)
    sections = {}
    if card:
        parts = re.split(r"^##\s+(?:\d+[\.、)）]\s*)?([^\n]+)\n", card[1], flags=re.M)
        for k, v in zip(parts[1::2], parts[2::2]):
            clean_k = re.sub(r"（[^）]*）", "", k).strip()
            clean_k = V2_ALIASES.get(clean_k, clean_k)
            sections[clean_k] = v
    missing = [key for key in SECTIONS_V2
               if not sections.get(key, "").strip() or INVALID.search(sections[key].strip())]
    issues = []
    if len(V2_START.findall(body)) > 1:
        issues.append("决策概览只能出现一次")
    if missing:
        issues.append("交易前决策缺失或仍有占位内容：" + "、".join(missing))
    if not quantitative:
        return issues
    assumptions = sections.get("核心假设", "")
    if len(re.findall(r"^\s*\d+[.、)）]\s+", assumptions, re.M)) > 3:
        issues.append("核心假设最多 3 条")
    odds = sections.get("情景与赔率", "")
    if not re.search(r"\d", odds):
        issues.append("情景与赔率需要量化数字")
    if "BUY" in normalize_plan_directions(fields.get("direction", "")):
        if not re.search(r"\d[\d,.]*\s*(?:[万亿千百]\s*)?(?:美元|港元|港币|人民币|元|CNY|HKD|USD)|[¥￥$]\s*\d", odds, re.I):
            issues.append("情景与赔率需要写明具体下行亏损金额")
    exit_rules = sections.get("硬退出与加仓规则", "")
    if len(re.findall(r"^\s*(?:[-*]|\d+[.、)）])\s+\S+", exit_rules, re.M)) < 2:
        issues.append("硬退出与加仓规则至少写 2 条可执行规则")
    return issues


def lint_plan(fields, body, *, quantitative=False):
    if is_v2_card(body):
        return _lint_v2(fields, body, quantitative=quantitative)
    card = pretrade(body)
    sections = {}
    if card:
        parts = re.split(r"^###\s+(?:\d+[\.、)）]\s*)?([^\n]+)\n", card[1], flags=re.M)
        sections = {k.strip(): v for k, v in zip(parts[1::2], parts[2::2])}
    if "承重墙支点" in sections:
        sections.setdefault(SECTIONS[1], sections["承重墙支点"])

    def strip_hint(match):
        return re.sub(r"（[^）]*）", "", match[1]) + match[2]

    sections = {key: re.sub(r"^((?:（[^）]*）|[^（：:\n])*)([：:].*)$", strip_hint, value, flags=re.M)
                for key, value in sections.items()}
    missing = [key for key in SECTIONS
               if not sections.get(key, "").strip() or INVALID.search(sections[key].strip())]
    issues = []
    if len(re.findall(r"^## 交易前必填卡[^\n]*$", body, flags=re.M)) > 1:
        issues.append("交易前必填卡只能出现一次")
    if missing:
        issues.append("交易前必填卡缺失或仍有占位内容：" + "、".join(missing))
    support = sections.get(SECTIONS[1], "")
    detailed = bool(re.search(r"^\s*-\s*\*\*|^\s*\d+[.、)）]", "\n".join(sections.values()), re.M)
                    or "承重墙支点" in sections)
    if not (quantitative or detailed):
        return issues

    if len(re.findall(r"^\s*\d+[.、)）]\s+", support, re.M)) > 2:
        issues.append("第 2 节承重墙支点最多 2 条")

    def answers(value):
        value = re.sub(r"^\s*-\s*\*\*[^\n]+?\*\*\s*[：:]\s*", "", value, flags=re.M)
        return re.sub(r"^\s*\d+[.、)）]\s+", "", value, flags=re.M).strip()

    if not re.search(r"\d", answers(sections.get(SECTIONS[3], ""))):
        issues.append("第 4 节需要数字估值锚")
    refutation = re.split(r"^\s*-\s*\*\*四维退出预案", sections.get(SECTIONS[5], ""), flags=re.M)[0]
    events = [item.strip(" -`。") for item in re.split(r"[；;\n①②③④⑤]", answers(refutation))]
    objective = {event for event in events if event and not INVALID.search(event)
                 and (not re.match(r"(?:股价)?(?:跌了|下跌|破位|跌破|回撤|止损)", event)
                      or re.search(r"(?:且|同时).*(?:订单|指引|公告|财报|收入|利润|现金流|份额|监管|客户)", event))}
    if len(objective) < 2:
        issues.append("第 6 节至少写 2 条可核对的客观反证")
    if "BUY" in normalize_plan_directions(fields.get("direction", "")):
        stress = re.split(r"^\s*-\s*\*\*卖飞", sections.get(SECTIONS[6], ""), flags=re.M)[0]
        stress = answers(stress)
        if not re.search(r"\d[\d,.]*\s*(?:[万亿千百]\s*)?(?:美元|港元|港币|人民币|元|CNY|HKD|USD)|[¥￥$]\s*\d", stress, re.I) and not re.fullmatch(r"[-+]?\d[\d,.]*", stress):
            issues.append("第 7 节买入压力预演需要具体亏损金额")
    return issues


def check(store, target, code=None, when=None, side=None, market=None, *, entries=None):
    path, fields, body = find_plan(store, target, inventory(store) if entries is None else entries)
    assert_frozen_integrity(store, fields, body)
    plan_type = normalize_plan_type(fields.get("type", ""))
    plan_status = normalize_plan_status(fields.get("status", ""))
    if plan_type != "trade_plan" or plan_status not in {"frozen", "active"}:
        raise FinanceError(f"{path.stem} 必须为已冻结或执行中的交易决策卡")
    if market and fields.get("market") != market:
        raise FinanceError("冻结卡市场与成交不一致")
    try:
        frozen = datetime.fromisoformat(fields["frozen_at"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError):
        raise FinanceError("冻结卡需要有效的 frozen_at 时间") from None
    if not frozen.tzinfo or frozen.date() > (when or datetime.now(SHANGHAI).date()):
        raise FinanceError("冻结时间必须包含时区，且日期须早于或等于交易日期")
    if not all(isinstance(fields.get(key), str) and fields[key] and not INVALID.search(fields[key])
               for key in ("basis", "direction", "entry_side", "market")):
        raise FinanceError("冻结卡缺少投资依据、市场、方向或成交方向")
    allowed = normalize_plan_directions(fields["direction"])
    if side and normalize_side(side) not in allowed:
        raise FinanceError("冻结卡未覆盖该交易方向")
    tickers = fields.get("tickers")
    if not isinstance(tickers, list) or not tickers:
        raise FinanceError("冻结卡缺少标的列表")
    normalized = {ticker(value, fields["market"]) for value in tickers}
    if code and ticker(code, fields["market"]) not in normalized:
        raise FinanceError("冻结卡未覆盖该证券代码")
    issues = lint_plan(fields, body)
    if issues:
        raise FinanceError("；".join(issues))
    return fields


def render_plan(fields, body):
    header = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items())
    return f"---\n{header}\n---\n{body}"


def archive_frozen(store, ident, content):
    digest = hashlib.sha256(content.encode()).hexdigest()
    path = store.root / "archive_mirror" / "冻结版本" / ident / f"{digest}.md"
    atomic_write(path, content)
    return path


def freeze_candidate(store, entry, *, now=None):
    path, fields, body = entry
    assert_frozen_integrity(store, fields, body)
    status = normalize_plan_status(fields.get("status", ""))
    if status not in {"draft", "frozen"}:
        raise FinanceError("仅草稿或已冻结待执行的交易决策卡可运行 freeze")
    issues = lint_plan(fields, body, quantitative=True)
    if issues:
        raise FinanceError("；".join(issues))
    now = now or datetime.now(SHANGHAI)
    fields = fields | {
        "status": "已冻结待执行",
        "frozen_at": fields.get("frozen_at") if status == "frozen" else now.astimezone(SHANGHAI).isoformat(),
        "frozen_card_sha256": card_hash(body),
    }
    ident = fields["plan_id"]
    check(store, ident, when=now.astimezone(SHANGHAI).date(), entries={ident: (path, fields, body)})
    return fields


def freeze(store, target, *, now=None):
    entry = find_plan(store, target, inventory(store))
    path, _, body = entry
    fields = freeze_candidate(store, entry, now=now)
    content = render_plan(fields, body)
    if store.mirror_vault:
        target_path = store.mirror_vault / PLANS / path.name
        if icloud_pending(target_path):
            raise FinanceError(icloud_warning(target_path))
        other = inventory(store, vault=store.mirror_vault).get(fields["plan_id"])
        if ((other and other[0] != target_path) or
                (target_path.is_file() and target_path.read_text() not in {path.read_text(), content})):
            raise FinanceError("两端决策卡内容不同，请先运行 fin sync")
    archive = archive_frozen(store, fields["plan_id"], content)
    atomic_write(path, content)
    if store.mirror_vault:
        atomic_write(target_path, content)
    return {key: fields[key] for key in ("plan_id", "status", "frozen_at", "frozen_card_sha256")} | {"归档": str(archive)}


def verify_vault_plans(store):
    for vault in filter(None, (store.vault, store.mirror_vault)):
        cards = inventory(store, vault=vault)
        for ident, (_, fields, body) in cards.items():
            assert_frozen_integrity(store, fields, body)
            if normalize_plan_status(fields.get("status", "")) in {"frozen", "active"}:
                check(store, ident, entries=cards)


def new_plan(store, code, market, side, title, *, now=None):
    code = ticker(code, market)
    side = normalize_side(side)
    title = title.strip()
    if side not in {"BUY", "SELL"} or not title or re.search(r"[\x00-\x1f/\\]", title):
        raise FinanceError("决策卡需要有效标题和买入或卖出方向")
    now = now or datetime.now().astimezone()
    folder = store.vault / PLANS
    fields, body = frontmatter((folder / "_股票交易决策记录模板.md").read_text())
    if not fields:
        raise FinanceError("决策卡模板缺少 frontmatter")
    base = f"PLAN-{now:%Y%m%d}-{code}"
    ident = base
    cards = set(inventory(store))
    if store.mirror_vault:
        cards.update(inventory(store, vault=store.mirror_vault))
    index = 2
    while ident in cards:
        ident = f"{base}-{index}"
        index += 1
    path = folder / f"{now:%Y%m%d} - {title}.md"
    rel = path.relative_to(store.vault)
    target = store.mirror_vault / rel if store.mirror_vault else None
    if path.exists() or icloud_pending(path) or (target and (target.exists() or icloud_pending(target))):
        raise FinanceError(f"决策卡文件已存在 {path.name}")
    fields.update(plan_id=ident, tickers=[code], market=market, direction=side_label(side),
                  status="草稿讨论中", frozen_at="", created=now.isoformat())
    body = re.sub(r"^# .*$", lambda _: f"# {title}", body, count=1, flags=re.M)
    content = render_plan(fields, body)
    atomic_write(path, content)
    if target:
        atomic_write(target, content)
    return {"plan_id": ident, "路径": str(path)}



def promote_plan(store, target, *, evidence, forward_pe="", thesis_beat=False, now=None):
    """L1 -> L2 right-side Bayesian promotion gate for Alpha Sleeve positions.

    Blocks blind averaging-down when unrealized drawdown exceeds threshold without
    explicit new fundamental beat evidence, and appends audit trail to the
    post-trade review section without mutating the frozen pre-trade card hash.
    """
    from decimal import Decimal
    from .trades import load_positions, merged_positions
    from .storage import MARKETS

    evidence = (evidence or "").strip()
    if len(evidence) < 8:
        raise FinanceError("L1→L2 晋升必须提供一手硬数据证据（--evidence 至少 8 个字符）")
    entry = find_plan(store, target, inventory(store))
    path, fields, body = entry
    assert_frozen_integrity(store, fields, body)
    codes = fields.get("tickers") or []
    kind = fields.get("market", "")
    if not codes or kind not in MARKETS:
        raise FinanceError("决策卡缺少有效标的或市场，无法执行 L1→L2 晋升")

    now = now or datetime.now(SHANGHAI)
    through = now.astimezone(SHANGHAI).date().isoformat()
    _, _, _, market, positions = load_positions(store, through)
    merged = merged_positions(positions)
    alpha_cfg = store.config("investor_profile").get("alpha_sleeve") or {}
    drawdown_limit = Decimal(str(alpha_cfg.get("block_averaging_down_drawdown_pct", -0.10)))
    l2_cap = Decimal(str(alpha_cfg.get("l2_confirmed_cap_pct", 0.08)))

    code = ticker(codes[0], kind)
    currency = MARKETS[kind]
    pos = merged.get((kind, code, currency))
    quote = market.price((kind, code, currency), through)
    unrealized_pct = None
    if pos and pos.shares > 0 and pos.cost > 0 and quote:
        unrealized_pct = (quote[1] * pos.shares) / pos.cost - Decimal("1")
        if unrealized_pct <= drawdown_limit and not thesis_beat:
            raise FinanceError(
                f"拦截盲目摊平：{code} 当前浮亏 {unrealized_pct*100:.1f}%（超过 {drawdown_limit*100:.0f}% 阈值），"
                "严禁无新基本面超预期证据补仓；若确有硬数据证伪反转，请显式传 --thesis-beat 并详述证据"
            )

    stamp = now.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    block = (
        f"\n### L1 → L2 右侧晋升审查记录（{stamp}）\n"
        f"- **晋升标的**：{code}（{kind}）｜目标档位：进攻 L2 主仓（上限占金融资产 {l2_cap*100:.0f}%）\n"
        f"- **当前浮动损益**：{f'{unrealized_pct*100:+.1f}%' if unrealized_pct is not None else '暂无在持记录'}\n"
        f"- **最新 Forward PE / 估值重算**：{forward_pe or '待补充'}\n"
        f"- **已兑现一手因变量证据**：{evidence}\n"
        f"- **浮亏反转确认（--thesis-beat）**：{'是' if thesis_beat else '否（未触发浮亏拦截）'}\n"
    )
    if POSTTRADE_HEADING.search(body):
        new_body = body.rstrip() + "\n" + block
    else:
        new_body = body.rstrip() + "\n\n## 成交与事后复盘卡\n" + block

    # Verify frozen card hash is 100% untouched before writing
    assert_frozen_integrity(store, fields, new_body)
    content = render_plan(fields, new_body)
    atomic_write(path, content)
    if store.mirror_vault:
        mirror_path = store.mirror_vault / PLANS / path.name
        atomic_write(mirror_path, content)
    return {
        "plan_id": fields["plan_id"],
        "代码": code,
        "晋升结果": "通过 L1→L2 门禁（已追加至复盘区，冻结哈希未改动）",
        "允许L2单票上限": f"{l2_cap*100:.0f}%",
        "当前浮动损益": f"{unrealized_pct*100:+.1f}%" if unrealized_pct is not None else "无在持",
        "路径": str(path),
    }


def mirror(store):
    verify_vault_plans(store)
    destination = store.root / "archive_mirror"
    for relative in (PLANS, PRINCIPLES):
        for path in sorted((store.vault / relative).glob("*.md")):
            if "冲突副本" in path.name or icloud_conflict(path):
                continue
            try:
                text = path.read_bytes().decode("utf-8")
            except FileNotFoundError:
                if icloud_pending(path):
                    continue
                raise
            atomic_write(destination / relative.name / path.name, text)
            if relative == PLANS and not path.name.startswith("_"):
                fields, _ = frontmatter(text)
                if normalize_plan_status(fields.get("status", "")) in {"frozen", "active"}:
                    archive_frozen(store, fields["plan_id"], text)
