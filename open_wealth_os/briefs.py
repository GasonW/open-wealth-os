"""Compact read models for the CLI."""
import json
import re
from datetime import date
from decimal import Decimal

from .i18n import (
    default_expense_accounts, SNAPSHOT_TYPE_LABELS, VERIFICATION_LABELS, effective_category_aliases,
    normalize_plan_status, normalize_side, side_label,
)
from .plans import find_plan, freeze_candidate, inventory, lint_plan
from .reports import expense_summary, gap_rows, household_assets, plain_number, position_rows
from .reconcile_audit import reconcile_audit
from .signals import collect_signals, holding_values
from .storage import MARKETS, PRINCIPLES, FinanceError, decimal, icloud_conflict, ticker
from .watchpoints import watchpoint
from .trades import ZERO, load_positions, merged_positions

COMMANDS = [
    "fin status / fin check",
    "fin workflow statements [--no-mail] [--push]",
    "fin dict / fin alias category|date|list",
    "fin context --ticker CODE [--full]",
    "fin expense add|batch --build",
    "fin snapshot add --account 账户 --type 口径 --amount 金额",
    "fin policy upsert --member 被保人 --category 险种 --product 产品",
    "fin plan new --ticker CODE --market 市场 --side 买入 --title 标题",
    "fin redteam CODE|PLAN-ID [--amount-cny 金额]",
    "fin hold-review CODE|PLAN-ID [--reason 理由] [--replacement 替代去向]",
    "fin counterfactual [--tickers CODE,...]",
    "fin plan freeze|promote PLAN-ID",
    "fin trade add / fin audit / fin signals / fin build / fin reconcile-pdf",
    "fin gap list|add|resolve / fin networth-weekly",
    "fin event / fin watchpoint list|set|radar-list|radar-set / fin pulse / fin cashflow-review",
]


def plan_meta(store, entry):
    path, fields, body = entry
    heading = re.search(r"^# (.+)$", body, re.M)
    return {"plan_id": fields["plan_id"], "title": heading[1] if heading else path.stem,
            "status": fields.get("status", ""), "direction": fields.get("direction", ""),
            "file": path.relative_to(store.vault).as_posix()}


def matches(code, market, wanted):
    try:
        return ticker(wanted, market) == code
    except FinanceError:
        return False


def card_matches(fields, wanted, market=None):
    code = str(wanted).upper()
    kind = fields.get("market")
    if market and kind in MARKETS and market != kind:
        return False
    return any(str(value).upper() == code or (
        str(value).isdigit() and code.isdigit() and int(value) == int(code))
        for value in fields.get("tickers", []))


def context(store, code, *, full=False, today=None):
    through = (today or date.today()).isoformat()
    trades, _, _, market, positions = load_positions(store, through)
    related = [row for row in trades if not code or matches(row["code"], row["market"], code)]
    cards = [entry for entry in inventory(store).values() if not code or card_matches(entry[1], code)]
    anchor = {"持仓锚点": watchpoint(store, code)} if code else {}
    if full:
        positions = {key: value for key, value in positions.items() if not code or matches(key[2], key[1], code)}
        return {
            "基准币种": store.settings["base_currency"], "查询标的": code,
            **anchor,
            "已登记标的": sorted({r["code"] for r in trades}),
            "流水持仓": position_rows(positions, market, through),
            "截图及家庭快照": [r for r in store.read("asset_snapshots") if not code or any(
                matches(r["code"], kind, code) for kind, currency in MARKETS.items() if currency == r["currency"])],
            "交易": related,
            "决策": [dict(fields, file=str(path.relative_to(store.vault)), 正文=body)
                   for path, fields, body in cards],
            "投资原则": [{"文件": path.name, "正文": path.read_text()}
                     for path in sorted((store.vault / PRINCIPLES).glob("*.md")) if not icloud_conflict(path)],
        }

    positions = {key: value for key, value in merged_positions(positions).items()
                 if not code or matches(key[1], key[0], code)}
    metrics = ("市场", "代码", "币种", "持股数", "含费均价", "最新价", "报价日期", "当前市值_CNY", "浮动损益_CNY", "累计损益_CNY", "提示")
    trade_fields = ("trade_date", "account_id", "code", "side", "quantity", "price", "currency", "plan_id", "reason")
    profile = store.config("investor_profile")
    recent = sorted((row for row in related if row["trade_date"] <= through),
                    key=lambda row: (row["trade_date"], row["id"]), reverse=True)[:8]
    plan_ids = set(cards)
    def _note_state(row):
        pid = row.get("plan_id", "")
        if pid and pid in plan_ids and normalize_plan_status(cards[pid][1].get("status", "")) in {"frozen", "executing", "closed"}:
            return "pre_frozen"
        if (row.get("reason") or "").strip():
            return "recorded_on_trade"
        return "not_found"
    result = {
        "基准币种": store.settings["base_currency"], "查询标的": code,
        **anchor,
        "持仓字段": metrics,
        "流水持仓": [[row[key] for key in metrics] for row in position_rows(positions, market, through)],
        "成交字段": (*trade_fields, "note_state"),
        "最近成交": [[*(row[key] for key in trade_fields), _note_state(row)] for row in recent],
        "决策卡数": len(cards), "决策": [plan_meta(store, entry) for entry in cards],
        "核心原则": profile["principles"], "历史病灶": profile["bias_checks"],
    }
    # Keep recent fills intact. Trim lower priority portfolio-wide rows and decision metadata.
    while len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) >= 3000:
        if result["决策"]:
            result["决策"].pop()
        elif result["流水持仓"]:
            result["流水持仓"].pop()
        else:
            break
    return result


def dictionary(store):
    return {
        "基准币种": store.settings["base_currency"],
        "账户": {code: [meta["name"], meta["currencies"]] for code, meta in store.accounts.items()},
        "记账默认账户": default_expense_accounts(store),
        "支出": store.categories["expense"], "收入": store.categories["income"],
        "分类别名": effective_category_aliases(store),
        "日期别名": store.date_aliases,
        "资产快照口径": SNAPSHOT_TYPE_LABELS, "核验状态": VERIFICATION_LABELS,
        "被保人": store.settings["insured_members"],
    }


def active_summary(rows):
    open_rows = [r for r in rows if decimal(r["持股数"].replace(",", "")) > 0]
    priced = [r for r in open_rows if r["当前市值_CNY"] != "-"]
    total = sum((Decimal(r["当前市值_CNY"]) for r in priced), ZERO)
    ranked = sorted(priced, key=lambda r: Decimal(r["当前市值_CNY"]), reverse=True)
    return open_rows, ranked, total


def status(store, through, *, verbose=False):
    from .weekly_curve import weekly_household_series
    from .workflows import health_gate

    trades, actions, flows, market, positions = load_positions(store, through)
    snapshots, manifest, policies = (store.read(name) for name in
                                    ("asset_snapshots", "sources_manifest", "insurance_policies"))
    household = household_assets(store, snapshots, positions, market, through)
    gaps = gap_rows(snapshots, trades, actions, flows, market, through, store)
    cards = inventory(store)
    audit = reconcile_audit(trades, flows, snapshots, market, through, store=store, actions=actions)
    weekly = weekly_household_series(store, through, trades=trades, actions=actions, flows=flows, snapshots=snapshots, market=market)
    signals = collect_signals(store, through, positions, market, household, gaps, cards, trades,
                              manifest, policies, audit=audit, flows=flows, snapshots=snapshots, weekly_curve=weekly)
    gate = health_gate(store, through)
    open_rows, ranked, _ = active_summary(position_rows(merged_positions(positions), market, through))
    total = sum((value or ZERO for _, value in holding_values(positions, market, through)), ZERO)
    pnl = [Decimal(r["累计损益_CNY"]) for r in open_rows if r["累计损益_CNY"] != "-"]
    totals, _, count, missing = expense_summary(store.read("expenses"), market, through[:7] + "-01", through)
    active = [plan_meta(store, entry) for entry in cards.values()
              if normalize_plan_status(entry[1].get("status", "")) in {"draft", "frozen", "active"}]
    return {
        "截至": through, "运行模式": "Obsidian 与仓库双目录" if store.mirror_vault else "单目录",
        "基准币种": store.settings["base_currency"],
        "系统健康": gate["健康状态"],
        "宽基行情": gate["宽基行情"],
        "阻断项": [item["说明"] for item in gate["阻断项"]],
        "需立即关注": [f'{item["类别"]} · {item["说明"]}' for item in gate["需关注项"]],
        "建议下一步": [cmd for i, cmd in enumerate(gate["建议下一步"]) if i < 4 or cmd.startswith("fin patrol ")],
        "家庭参考净资产": {
            **{k: plain_number(household[field]) for k, field in
               (("净资产", "total_cny"), ("已核验", "verified_cny"), ("待核", "provisional_cny"))},
            **{label: (
                f'{weekly["latest"][key+"Cny"]:+,.2f} ({weekly["latest"][key+"Pct"]:+.2f}%)'
                + (f'（暂估，含 {len(weekly["latest"].get("pendingGaps") or [])} 项待核缺口）'
                   if label == "周环比" and weekly["latest"].get("pendingGaps") else "")
            )
               for label, key in (("周环比", "wowNetWorth"), ("金融资产周环比", "wowFinancial"))
               if weekly.get("latest") and not weekly["latest"].get("scopeChanged")
               and weekly["latest"].get(key+"Cny") is not None and weekly["latest"].get(key+"Pct") is not None},
        },
        "在持证券汇总": {"总市值": plain_number(total), "累计损益": plain_number(sum(pnl, ZERO)),
                   "缺估值": len(open_rows) - len(ranked), "缺损益": len(open_rows) - len(pnl),
                   "前5重仓": [[r["代码"], r["当前市值_CNY"], ratio(Decimal(r["当前市值_CNY"]), total)]
                              for r in ranked[:5]]},
        "当月收支汇总": {"收入": plain_number(totals["income"]), "支出": plain_number(totals["expense"]),
                   "结余": plain_number(totals["income"] - totals["expense"]), "笔数": count, "缺汇率": len(missing)},
        "进行中决策卡": {"总数": len(active), "摘要": [[p["plan_id"], p["title"][:44], p["status"]] for p in active[:2]]},
        "主动信号": {"总数": len(signals), "摘要": [f'{s["类别"]} · {s["说明"]}'[:75] for s in signals[:3]]},
        **({"核心命令速查": COMMANDS} if verbose else {}),
    }


def ratio(value, total):
    return f"{value / total:.2%}" if value is not None and total > 0 else None


def redteam(store, target, through, *, market_filter=None, side="BUY", amount=None):
    side = normalize_side(side)
    if side not in {"BUY", "SELL"} or (market_filter and market_filter not in MARKETS):
        raise FinanceError("红队质询需要有效市场和买入或卖出方向")
    trades, _, _, market, positions = load_positions(store, through)
    cards = inventory(store)
    entry = find_plan(store, target, cards) if target in cards else None
    if entry:
        fields = entry[1]
        market_filter = market_filter or fields.get("market")
        codes = fields.get("tickers", [])
        if not codes:
            raise FinanceError("决策卡缺少标的")
    else:
        codes = [target]
    all_rows = position_rows(merged_positions(positions), market, through)
    _, ranked, total = active_summary(all_rows)
    net = household_assets(store, store.read("asset_snapshots"), positions, market, through)["total_cny"]

    candidates = set()
    for kind in MARKETS:
        if market_filter and kind != market_filter:
            continue
        for code in codes:
            try:
                candidates.add((kind, ticker(code, kind)))
            except FinanceError:
                continue

    def related(code, kind):
        return (kind, code) in candidates

    rows = []
    if not candidates:
        raise FinanceError("标的格式与市场不匹配")
    matched_rows = [r for r in all_rows if related(r["代码"], r["市场"])]
    if not entry and not market_filter and len({r["市场"] for r in matched_rows}) > 1:
        raise FinanceError("标的匹配多个市场，请指定 --market")
    intended = decimal(amount, positive=True) if amount is not None else None
    if intended is not None and len(codes) > 1:
        raise FinanceError("多标的决策卡请按单一标的输入拟交易金额")
    for row in matched_rows:
        kind, code = row["市场"], row["代码"]
        value = Decimal(row["当前市值_CNY"]) if row["当前市值_CNY"] != "-" else None
        accounts = {key[0]: format(p.shares, "f")
                    for key, p in positions.items() if key[1:3] == (kind, code) and p.shares > 0}
        rows.append([code, kind, accounts, row["持股数"], row["含费均价"], row["最新价"], row["币种"],
                     row["浮动损益_CNY"], row["累计损益_CNY"], ratio(value, total), ratio(value, net), row["提示"]])
    if not entry:
        draft_cards = [e for e in cards.values() if normalize_plan_status(e[1].get("status", "")) == "draft"
                       and card_matches(e[1], target, market_filter)]
        if len(draft_cards) == 1:
            entry = draft_cards[0]
    prompts = ["单独估值并与核心仓和宽基比较", "明确独立证据、反证与极端波动动作"]
    ready = False
    if entry:
        issues = lint_plan(entry[1], entry[2], quantitative=True)
        if not issues:
            try:
                freeze_candidate(store, entry)
            except FinanceError as exc:
                issues.append(str(exc))
        ready = not issues
        prompts = issues + prompts
    else:
        prompts.insert(0, "先建立决策草稿；有多个草稿时用 plan_id 指定")
    evidence = [[r["trade_date"], r["code"], "；".join(r[k] for k in ("reason", "review", "error_type") if r[k])[:80]]
                for r in sorted(trades, key=lambda r: (r["trade_date"], r["id"]), reverse=True)
                if r["trade_date"] <= through and related(r["code"], r["market"])
                and any(r[k] for k in ("reason", "review", "error_type"))][:3]
    benchmark = {r["代码"]: [ratio(Decimal(r["当前市值_CNY"]), total), r["累计损益_CNY"]] for r in ranked[:3]}
    for symbol in store.settings["benchmarks"]:
        item = next((r for r in all_rows if r["代码"] == symbol), None)
        if item:
            benchmark.setdefault(symbol, [ratio(Decimal(item["当前市值_CNY"]), total)
                                 if item["当前市值_CNY"] != "-" else None, item["累计损益_CNY"]])
    retrospectives = [plan_meta(store, e)["title"][:48] for e in cards.values()
                      if normalize_plan_status(e[1].get("status", "")) == "closed" and
                      any(card_matches(e[1], code, market_filter) for code in codes)][-3:]
    profile = store.config("investor_profile")
    alpha_cfg = profile.get("alpha_sleeve") or {}
    est_exposure = intended if intended is not None else (
        Decimal(matched_rows[0]["当前市值_CNY"]) if matched_rows and matched_rows[0]["当前市值_CNY"] != "-" else ZERO
    )
    crash_loss_35 = (est_exposure * Decimal("0.35")).quantize(Decimal("0.01")) if est_exposure > 0 else None
    alpha_audit = {
        "进攻池试运行上限": f"{Decimal(str(alpha_cfg.get('initial_trial_cap_pct', 0.05)))*100:.0f}%（跑通后上限 {Decimal(str(alpha_cfg.get('target_cap_pct', 0.12)))*100:.0f}%）",
        "单票L1→L2阶梯": f"L1 侦察 ≤{Decimal(str(alpha_cfg.get('l1_scout_cap_pct', 0.03)))*100:.0f}% → 硬数据证实右侧晋升 L2 ≤{Decimal(str(alpha_cfg.get('l2_confirmed_cap_pct', 0.08)))*100:.0f}%",
        "四项定量压力质询": [
            f"1. 赔率不对称度：3年基准/乐观上行 vs 硬退出线下行是否 ≥ {alpha_cfg.get('min_asymmetry_ratio', 2.5)}:1？",
            *([store.settings["employer"]["correlation_guard"]] if store.settings.get("employer", {}).get("correlation_guard") else []),
            "3. 右侧恐高校准：若股价已涨 20%+，按最新 Forward PE / FCF Yield 重算赔率是否依然便宜？",
            f"4. 极端回撤沙盘：若重演 -35% 恐慌暴跌，当前/拟投入敞口浮亏约 ¥{crash_loss_35:,.2f}（占家庭净资产 {ratio(crash_loss_35, net) if crash_loss_35 else '0%'}），是否能拿住不割肉？" if crash_loss_35 else "4. 极端回撤沙盘：传 --amount-cny 自动测算 -35% 极端暴跌折合人民币亏损额",
        ],
    }
    result = {
        "标的": codes, "方向": side_label(side),
        "持仓字段": "代码/市场/账户/股数/含费均价/现价/币种/浮盈亏CNY/累计盈亏CNY/占证券/占净资产/提示",
        "跨账户持仓": rows, "机会成本基准（证券权重/累计损益CNY）": benchmark,
        "历史成交摘录": evidence, "历史复盘卡": retrospectives,
        "历史病灶": profile["bias_checks"], "决策卡": entry[1]["plan_id"] if entry else None,
        "可否冻结": ready, "建议优先追问点": prompts, "高赔率进攻池审查": alpha_audit,
    }
    if intended is not None:
        raw = matched_rows[0]["当前市值_CNY"] if matched_rows else "0"
        value = None if raw == "-" else Decimal(raw)
        change = intended if side == "BUY" else -intended
        if value is not None and value + change < 0:
            raise FinanceError("拟卖出金额超过当前持仓市值")
        result["模拟（现金结算，净资产总额不变）"] = {
            "交易金额CNY": plain_number(intended),
            "占证券": ratio(value + change, total + change) if value is not None else None,
            "占净资产": ratio(value + change, net) if value is not None else None,
        }
    return result
