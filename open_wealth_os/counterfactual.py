"""Historical counterfactual trade replay and pre-sell hold-review gate."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .i18n import asset_display, normalize_plan_status
from .market import MarketData
from .plans import find_plan, inventory
from .reports import household_assets, position_rows
from .storage import MARKETS, FinanceError, decimal, iso_date, ticker
from .trades import ZERO, load_positions, merged_positions
from .watchpoints import PLAYBOOKS, infer_market, watchpoint

from .opening import increments


def _q2(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _shares(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _pct(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{(value * Decimal('100')).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"


def _split_multiplier(actions, kind: str, code: str, start_day: str, end_day: str) -> Decimal:
    mult = Decimal("1")
    for act in actions:
        if (act.get("type") == "SPLIT" and act.get("code") == code and act.get("market") == kind
                and start_day < act.get("date", "") <= end_day):
            ratio = decimal(act["ratio"])
            if ratio > 0:
                mult *= ratio
    return mult


def _benchmark_lookup(rows):
    by_id: dict[str, list[tuple[str, Decimal, str]]] = defaultdict(list)
    for row in rows:
        if row.get("adj_close"):
            by_id[row["benchmark_id"]].append((row["date"], decimal(row["adj_close"]), row["currency"]))
    for key in by_id:
        by_id[key].sort(key=lambda item: item[0])
    return by_id


def _bench_price(series, day: str) -> tuple[str, Decimal, str] | None:
    found = None
    for item in series:
        if item[0] <= day:
            found = item
        else:
            break
    return found


def _benchmark_same_cashflow(trades_list, bench_series, market: MarketData, through: str) -> dict | None:
    if not bench_series or not trades_list:
        return None
    end_quote = _bench_price(bench_series, through)
    if not end_quote:
        return None
    end_fx = market.fx(end_quote[2], through)
    if end_fx is None:
        return {"data_status": "insufficient_data", "reason": "缺基准汇率"}

    shares = ZERO
    total_buy_cny = ZERO
    total_sell_cny = ZERO
    for tr in trades_list:
        day = tr["trade_date"]
        q = _bench_price(bench_series, day)
        t_fx = market.fx(tr["currency"], day)
        b_fx = market.fx(q[2], day) if q else None
        if not q or t_fx is None or b_fx is None:
            return {"data_status": "insufficient_data", "reason": "缺汇率" if q else "缺基准报价"}
        gross_orig = decimal(tr["quantity"]) * decimal(tr["price"])
        fee_orig = decimal(tr["fee"]) if tr.get("fee") else ZERO
        if tr["side"] == "BUY":
            cash_cny = (gross_orig + fee_orig) * t_fx
            total_buy_cny += cash_cny
            shares += cash_cny / (q[1] * b_fx)
        elif tr["side"] == "SELL":
            cash_cny = max(ZERO, gross_orig - fee_orig) * t_fx
            sell_shares = min(shares, cash_cny / (q[1] * b_fx))
            shares -= sell_shares
            total_sell_cny += sell_shares * q[1] * b_fx
    end_val_cny = shares * end_quote[1] * end_fx
    pnl_cny = end_val_cny + total_sell_cny - total_buy_cny
    return {
        "期末市值_CNY": _q2(end_val_cny),
        "累计盈亏_CNY": _q2(pnl_cny),
        "收益率": _pct(pnl_cny / total_buy_cny) if total_buy_cny > 0 else None,
    }


def _detect_behaviors(trades_list, actions, through: str) -> list[str]:
    flags: list[str] = []
    running_shares = ZERO
    running_cost = ZERO
    prev_day = ""
    last_sell_price: Decimal | None = None
    last_sell_day = ""
    high_fees = 0

    for tr in trades_list:
        day = tr["trade_date"]
        if prev_day:
            mult = _split_multiplier(actions, tr["market"], tr["code"], prev_day, day)
            if mult != Decimal("1"):
                running_shares *= mult
                if last_sell_price is not None:
                    last_sell_price /= mult
        prev_day = day
        qty = decimal(tr["quantity"])
        px = decimal(tr["price"])
        fee = decimal(tr["fee"]) if tr.get("fee") else ZERO
        if qty * px > 0 and fee / (qty * px) >= Decimal("0.005"):
            high_fees += 1
        if tr["side"] == "BUY":
            if last_sell_price is not None and px >= last_sell_price * Decimal("1.20"):
                flags.append(
                    f"高于上次卖价买回：{last_sell_day} 按 {last_sell_price:.2f} 卖出后，{day} 按 {px:.2f} (+{((px/last_sell_price - 1)*100):.0f}%) 买回"
                )
                last_sell_price = None
            running_shares += qty
            running_cost += qty * px + fee
        elif tr["side"] == "SELL":
            avg_cost = (running_cost / running_shares) if running_shares > 0 else None
            if avg_cost and px <= avg_cost * Decimal("0.82"):
                flags.append(
                    f"低于均价卖出：{day} 按 {px:.2f} 卖出（较当时均价 {avg_cost:.2f} 折价 {((1 - px/avg_cost)*100):.0f}%）"
                )
            if running_shares > 0:
                sold = min(qty, running_shares)
                running_cost *= (running_shares - sold) / running_shares
                running_shares -= sold
            last_sell_price = px
            last_sell_day = day

    if high_fees:
        flags.append(f"显性费率摩擦：{high_fees} 笔费用达到成交额的 0.5% 或更高")
    return flags


def replay_ticker(store, raw_code: str, through: str, *, market_filter: str | None = None,
                  trades=None, actions=None, flows=None, market: MarketData | None = None,
                  positions=None, bench_map=None) -> dict:
    if trades is None or actions is None or flows is None or market is None or positions is None:
        trades, actions, flows, market, positions = load_positions(store, through)
    _, trades, flows, _ = increments(store, through, trades, flows)
    if bench_map is None:
        bench_map = _benchmark_lookup(store.read("benchmark_quotes"))

    venue = next((r["market"] for r in trades if r["code"] == raw_code), None)
    kind = market_filter or venue or infer_market(raw_code)
    code = ticker(raw_code, kind)
    currency = MARKETS[kind]
    related = sorted(
        (r for r in trades if r["code"] == code and r["market"] == kind and r["trade_date"] <= through and r["side"] in {"BUY", "SELL"}),
        key=lambda r: (r["trade_date"], r["id"]),
    )
    if not related:
        return {"代码": code, "市场": kind, "名称": asset_display(store, code, kind), "状态": "无历史成交记录"}

    quote = market.price((kind, code, currency), through)
    ref_price = quote[1] if quote else decimal(related[-1]["price"])
    ref_date = quote[0] if quote else related[-1]["trade_date"]
    ref_fx = market.fx(currency, through)
    required = {(currency, through)} | {(currency, t["trade_date"]) for t in related}
    required.update((f["currency"], f["date"]) for f in flows if f["code"] == code and f["date"] <= through
                    and f["type"] in {"DIVIDEND", "DIVIDEND_TAX"})
    missing = sorted(f"{ccy}/CNY {day}" for ccy, day in required if market.fx(ccy, day) is None)
    if missing:
        return {"代码": code, "市场": kind, "data_status": "insufficient_data", "reason": "缺汇率", "缺汇率": missing}

    # 1. Actual performance across all accounts
    merged = merged_positions(positions)
    pos = merged.get((kind, code, currency))
    end_shares = pos.shares if pos else ZERO
    buy_orig = sell_orig = fees_orig = ZERO
    buy_cny = sell_cny = ZERO
    div_orig = div_cny = ZERO
    for tr in related:
        qty = decimal(tr["quantity"])
        px = decimal(tr["price"])
        fee = decimal(tr["fee"]) if tr.get("fee") else ZERO
        fx = market.fx(currency, tr["trade_date"])
        fees_orig += fee
        if tr["side"] == "BUY":
            amt = qty * px + fee
            buy_orig += amt
            buy_cny += amt * fx
        else:
            amt = max(ZERO, qty * px - fee)
            sell_orig += amt
            sell_cny += amt * fx
    for fl in flows:
        if fl["code"] == code and fl["date"] <= through and fl["type"] in {"DIVIDEND", "DIVIDEND_TAX"}:
            amt = decimal(fl["amount"])
            fx = market.fx(fl["currency"], fl["date"])
            if fl["currency"] == currency:
                div_orig += amt
            div_cny += amt * fx

    end_val_orig = end_shares * ref_price
    end_val_cny = end_val_orig * ref_fx
    actual_pnl_orig = end_val_orig + sell_orig + div_orig - buy_orig
    actual_pnl_cny = end_val_cny + sell_cny + div_cny - buy_cny

    # 2. Counterfactual A: Hold first buy untouched through ref_date
    first_buy = next((tr for tr in related if tr["side"] == "BUY"), None)
    hold_first = None
    if first_buy:
        fb_qty = decimal(first_buy["quantity"])
        fb_px = decimal(first_buy["price"])
        fb_fee = decimal(first_buy["fee"]) if first_buy.get("fee") else ZERO
        fb_mult = _split_multiplier(actions, kind, code, first_buy["trade_date"], ref_date)
        fb_cost_orig = fb_qty * fb_px + fb_fee
        fb_cost_cny = fb_cost_orig * (market.fx(currency, first_buy["trade_date"]))
        fb_end_shares = fb_qty * fb_mult
        fb_end_orig = fb_end_shares * ref_price
        fb_end_cny = fb_end_orig * ref_fx
        fb_pnl_orig = fb_end_orig - fb_cost_orig
        fb_pnl_cny = fb_end_cny - fb_cost_cny
        hold_first = {
            "首买日期": first_buy["trade_date"],
            "首买拆股后均价": _q2(fb_px / fb_mult),
            "首买投入_原币": _q2(fb_cost_orig),
            "持有至今股数": _shares(fb_end_shares),
            "持有至今盈亏_原币": _q2(fb_pnl_orig),
            "持有至今盈亏_CNY": _q2(fb_pnl_cny),
            "持有至今收益率": _pct(fb_pnl_orig / fb_cost_orig) if fb_cost_orig > 0 else None,
            "相对实际盈亏差额_CNY": _q2(fb_pnl_cny - actual_pnl_cny),
        }

    # 3. Counterfactual B: Never sell (execute every BUY, skip all SELLs)
    # Check daily cash feasibility: skipping a SELL before a later BUY requires extra capital.
    ns_shares = ZERO
    running_cash_actual = ZERO
    peak_capital_actual = ZERO
    running_cash_ns = ZERO
    peak_capital_ns = ZERO
    for tr in related:
        qty = decimal(tr["quantity"])
        px = decimal(tr["price"])
        fee = decimal(tr["fee"]) if tr.get("fee") else ZERO
        fx = market.fx(currency, tr["trade_date"])
        if tr["side"] == "BUY":
            outflow = (qty * px + fee) * fx
            running_cash_actual -= outflow
            peak_capital_actual = max(peak_capital_actual, -running_cash_actual)
            running_cash_ns -= outflow
            peak_capital_ns = max(peak_capital_ns, -running_cash_ns)
            mult = _split_multiplier(actions, kind, code, tr["trade_date"], ref_date)
            ns_shares += qty * mult
        elif tr["side"] == "SELL":
            inflow = max(ZERO, qty * px - fee) * fx
            running_cash_actual += inflow
    extra_capital_cny = max(ZERO, peak_capital_ns - peak_capital_actual)
    budget_feasible = extra_capital_cny <= Decimal("0.01")
    ns_end_orig = ns_shares * ref_price
    ns_end_cny = ns_end_orig * ref_fx
    ns_pnl_orig = ns_end_orig + div_orig - buy_orig
    ns_pnl_cny = ns_end_cny + div_cny - buy_cny
    never_sell = {
        "budget_feasible": budget_feasible,
        "额外所需本金_CNY": _q2(extra_capital_cny),
        "累计买单股数（含拆股）": _shares(ns_shares),
        "总买入投入_CNY": _q2(buy_cny),
        "只买不卖盈亏_原币": _q2(ns_pnl_orig) if budget_feasible else None,
        "只买不卖盈亏_CNY": _q2(ns_pnl_cny) if budget_feasible else None,
        "只买不卖收益率": _pct(ns_pnl_cny / buy_cny) if (budget_feasible and buy_cny > 0) else None,
        "卖出行为净影响_CNY": _q2(actual_pnl_cny - ns_pnl_cny) if budget_feasible else None,
        "卖出行为评价": (
            "跳过卖出需追加额外本金，与实际资金预算不可比，暂不评估卖出净影响" if not budget_feasible
            else ("历史卖出优于只买不卖" if actual_pnl_cny > ns_pnl_cny + Decimal("100")
                  else ("历史卖出后标的涨幅高于实际保留收益" if actual_pnl_cny < ns_pnl_cny - Decimal("100") else "基本持平"))
        ),
    }

    # 4. Counterfactual C: Same cashflows into configured benchmarks
    benchmarks = {}
    for bid in store.settings["benchmarks"]:
        res = _benchmark_same_cashflow(related, bench_map.get(bid, []), market, through)
        if res and "累计盈亏_CNY" in res:
            res["跑赢或落后基准_CNY"] = _q2(actual_pnl_cny - decimal(res["累计盈亏_CNY"]))
        if res:
            benchmarks[bid] = res

    return {
        "代码": code,
        "市场": kind,
        "名称": asset_display(store, code, kind),
        "币种": currency,
        "评估基准价": f"{ref_price} ({ref_date})",
        "成交笔数": {"买": sum(1 for r in related if r["side"] == "BUY"),
                   "卖": sum(1 for r in related if r["side"] == "SELL")},
        "实际交易表现": {
            "总买入_原币": _q2(buy_orig),
            "总卖出_原币": _q2(sell_orig),
            "已收净分红_原币": _q2(div_orig),
            "当前持股": _shares(end_shares) if end_shares else "0",
            "当前市值_CNY": _q2(end_val_cny),
            "累计净盈亏_原币": _q2(actual_pnl_orig),
            "累计净盈亏_CNY": _q2(actual_pnl_cny),
            "资金累计收益率": _pct(actual_pnl_cny / buy_cny) if buy_cny > 0 else None,
            "累计手续费_原币": _q2(fees_orig),
        },
        "反事实_首买拿到今天": hold_first,
        "反事实_全部买单只买不卖": never_sell,
        "反事实_同现金流投宽基": benchmarks,
        "历史行为诊断": _detect_behaviors(related, actions, through) or ["暂无高于上次卖价买回或低于均价卖出的成交序列"],
    }


def counterfactual_report(store, tickers: list[str] | None = None, through: str | None = None) -> dict:
    through = through or str(date.today())
    trades, actions, flows, market, positions = load_positions(store, through)
    _, trades, flows, _ = increments(store, through, trades, flows)
    targets = [t.strip() for t in (tickers or []) if t.strip()]
    if not targets:
        ranks = defaultdict(lambda: [ZERO, 0])
        for r in trades:
            if r["side"] in {"BUY", "SELL"}:
                rank = ranks[r["code"]]
                fx = market.fx(r["currency"], r["trade_date"])
                if fx is not None:
                    rank[0] += decimal(r["quantity"]) * decimal(r["price"]) * fx
                rank[1] += 1
        targets = sorted(ranks, key=lambda k: (-ranks[k][0], -ranks[k][1], k))[:5]
    bench_map = _benchmark_lookup(store.read("benchmark_quotes"))
    items = [
        replay_ticker(store, raw, through, trades=trades, actions=actions, flows=flows,
                      market=market, positions=positions, bench_map=bench_map)
        for raw in targets
    ]
    total_actual = sum((decimal(x["实际交易表现"]["累计净盈亏_CNY"]) for x in items if "实际交易表现" in x), ZERO)
    infeasible = [x["代码"] for x in items if "反事实_全部买单只买不卖" in x and not x["反事实_全部买单只买不卖"].get("budget_feasible", True)]
    all_feasible = not infeasible
    total_never_sell = (
        sum((decimal(x["反事实_全部买单只买不卖"]["只买不卖盈亏_CNY"]) for x in items
             if "反事实_全部买单只买不卖" in x and x["反事实_全部买单只买不卖"].get("只买不卖盈亏_CNY") is not None), ZERO)
        if all_feasible else None
    )
    return {
        "截至": through,
        "复盘标的": [x["代码"] for x in items],
        "汇总对比": (
            {"data_status": "insufficient_data", "reason": "缺汇率"} if any(x.get("缺汇率") for x in items)
            else {
                "budget_feasible": all_feasible,
                "预算不可比标的": infeasible,
                "实际累计净盈亏_CNY": _q2(total_actual),
                "只买不卖累计盈亏_CNY": _q2(total_never_sell) if all_feasible else None,
                "历史卖出与波段净影响_CNY": _q2(total_actual - total_never_sell) if all_feasible else None,
                "口径说明": (
                    "存在卖出后再用同笔资金买回的序列，跳过卖出需追加本金，暂不汇总只买不卖净影响。"
                    if not all_feasible
                    else "严格计入历史拆股、手续费、实际汇率与已收分红；仅在相同资金预算可行时比较只买不卖。"
                ),
            }
        ),
        "逐标的复盘": items,
    }


def hold_review(store, target: str, through: str | None = None, *, market_filter: str | None = None,
                reason: str = "", replacement: str = "") -> dict:
    """Pre-sell brake: verify thesis falsification, valuation, drawdown emotion, and replacement odds."""
    through = through or str(date.today())
    today_dt = iso_date(through)
    trades, actions, flows, market, positions = load_positions(store, through)
    cards = inventory(store)
    entry = find_plan(store, target, cards) if target in cards else None
    if entry:
        fields = entry[1]
        market_filter = market_filter or fields.get("market")
        codes = fields.get("tickers", [])
        if not codes:
            raise FinanceError("决策卡缺少标的")
        raw_code = codes[0]
    else:
        raw_code = target

    kind = market_filter or infer_market(raw_code)
    code = ticker(raw_code, kind)
    currency = MARKETS[kind]
    all_rows = position_rows(merged_positions(positions), market, through)
    matched = next((r for r in all_rows if r["代码"] == code and r["市场"] == kind), None)
    hh = household_assets(store, store.read("asset_snapshots"), positions, market, through)
    fin_total = sum((r["amount_cny"] or ZERO for r in hh["accounts"] if r["basis"] not in {"房产", "负债"}), ZERO)

    wp = watchpoint(store, code)
    quote = market.price((kind, code, currency), through)
    cur_price = quote[1] if quote else None
    trim_px = decimal(wp["trim_price"]) if wp.get("trim_price") else None
    stop_px = decimal(wp["stop_price"]) if wp.get("stop_price") else None

    val_cny = Decimal(matched["当前市值_CNY"]) if matched and matched["当前市值_CNY"] != "-" else ZERO
    avg_cost = Decimal(matched["含费均价"]) if matched and matched["含费均价"] != "-" else None
    unrealized_pct = (cur_price / avg_cost - Decimal("1")) if (cur_price and avg_cost and avg_cost > 0) else None

    warnings: list[str] = []
    if not matched or matched["持股数"] == "0":
        warnings.append("当前账本无该标的在持仓位（可仅作历史退出复盘参考）")
    if cur_price and trim_px and cur_price < trim_px:
        warnings.append(f"现价 {cur_price} 仍低于过热减配线 {trim_px}：若非核心支点证伪，谨防半山腰卖飞")
    if unrealized_pct is not None and unrealized_pct <= Decimal("-0.15"):
        warnings.append(
            f"当前浮亏 {_pct(unrealized_pct)}，请核验持有依据是否仍成立"
        )
    if not reason.strip():
        warnings.append("未填写卖出理由（--reason）：禁止无明确证伪/估值/资金理由的冲动减仓")
    if not replacement.strip():
        warnings.append("未明确卖出后资金去向（--replacement）：须对比替代标的（如宽基或现金安全垫）的预期赔率")

    replay = replay_ticker(store, code, through, market_filter=kind, trades=trades, actions=actions,
                           flows=flows, market=market, positions=positions)
    active_plans = [
        {"plan_id": e[1]["plan_id"], "title": e[1].get("title", ""), "status": e[1].get("status", "")}
        for e in cards.values()
        if normalize_plan_status(e[1].get("status", "")) in {"frozen", "executing", "draft"}
        and (not e[1].get("market") or e[1].get("market") == kind)
        and code in (e[1].get("tickers") or [])
    ]

    return {
        "截至": through,
        "标的": f"{asset_display(store, code, kind)} ({code})",
        "市场": kind,
        "当前持仓概况": {
            "持股数": matched["持股数"] if matched else "0",
            "含费均价": matched["含费均价"] if matched else "-",
            "最新价": str(cur_price) if cur_price else "-",
            "浮动损益率": _pct(unrealized_pct),
            "当前市值_CNY": _q2(val_cny),
            "占家庭金融总资产": _pct(val_cny / fin_total) if fin_total > 0 else None,
            "策略角色": PLAYBOOKS.get(wp.get("playbook", "unclassified"), "待建档"),
        },
        "既有承重墙与证伪线": {
            "核心支点": wp.get("pillars") or ["尚未在 watchpoints.json 登记核心支点"],
            "硬证伪条件": wp.get("falsifiers") or ["尚未登记硬证伪条件"],
            "估值标尺": wp.get("valuation_anchor") or "未登记",
            "加仓线": wp.get("add_price") or "-",
            "减仓线": wp.get("trim_price") or "-",
            "止损线": wp.get("stop_price") or "-",
        },
        "本次拟卖出核查": {
            "拟卖出理由": reason or "待填",
            "资金去向与替代品": replacement or "待填",
            "风控刹车警示": warnings or ["已满足基础核查项，请逐条对照硬证伪线后决策"],
            "历史行为提醒": replay.get("历史行为诊断", []),
            "关联活跃决策卡": active_plans,
        },
        "强制四问（卖出前逐条书面确认）": [
            "1. 当初买入的核心承重支点是否已被一手公开事实证伪？",
            "2. 未来 2–3 年盈利/自由现金流预期是否结构性恶化，还是仅仅股价/市场情绪下跌？",
            "3. 按最新盈利重算的估值与赔率，是否明显劣于卖出后的替代去向？",
            "4. 若今天卖出，未来在什么明确条件下允许重新买回（防止高价追回反 T）？",
        ],
        "卖出后自动复盘锚点": {
            "90天回看日": str(today_dt + timedelta(days=90)),
            "180天回看日": str(today_dt + timedelta(days=180)),
            "365天回看日": str(today_dt + timedelta(days=365)),
            "复盘命令": f"fin counterfactual --tickers {code}",
        },
    }
