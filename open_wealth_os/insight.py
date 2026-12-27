"""Deterministic insight & feedback generator shared by preview, commit, undo, and fin insight.

Separates verified facts from diagnostic leads, isolates read-only historical
event analysis from balance recursion, and supports zero-disk ephemeral mode.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import re

from .market import MarketData
from .opening import epoch
from .plans import inventory
from .i18n import normalize_plan_status
from .storage import CURRENCIES, FIELDS, MARKETS, FinanceError, complete, decimal, iso_date, ticker
from .trades import ZERO, load_positions

COMMODITY_THEME_RE = re.compile(r"(金银珠宝|稀有金属|黄金|石油|原油|油气|有色|煤炭|资源|商品)")
HIGH_FEE_RATE = Decimal("0.005")


def _q2(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _pct(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{(value * Decimal('100')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"


def _safe_decimal(value) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return decimal(value)
    except (ValueError, ArithmeticError):
        return None


def _row_date(table: str, row: dict) -> str:
    if table == "trades":
        return row.get("trade_date", "")
    if table == "wealth_holdings":
        return row.get("as_of", "")
    return row.get("date", "")


def _fee_composition_probe(trades: list[dict], market: MarketData | None, *, source_status: str) -> dict | None:
    samples = [r for r in trades if r.get("side") in {"BUY", "SELL"}]
    if not samples:
        return None

    currencies = sorted({r.get("currency", "CNY") for r in samples})
    single_ccy = currencies[0] if len(currencies) == 1 else None
    use_cny = single_ccy is None or single_ccy == "CNY"
    unit_label = "CNY" if use_cny else single_ccy

    known_rows = []
    zero_fees = 0
    missing_fees = 0
    missing_fx = False
    order_ids = defaultdict(int)
    trade_days = set()

    for row in samples:
        if row.get("trade_date"):
            trade_days.add(row["trade_date"])
        if row.get("broker_order_id"):
            order_ids[(row.get("account_id", ""), row["broker_order_id"])] += 1
        qty = _safe_decimal(row.get("quantity"))
        px = _safe_decimal(row.get("price"))
        fee = _safe_decimal(row.get("fee"))
        if qty is None or px is None or qty * px <= 0:
            continue
        gross = qty * px
        if fee is None:
            missing_fees += 1
            continue
        if fee == 0:
            zero_fees += 1
        ccy = row.get("currency", "CNY")
        fx = Decimal("1")
        if use_cny and ccy != "CNY":
            fx = market.fx(ccy, row.get("trade_date", "")) if market else None
            if fx is None:
                missing_fx = True
                continue
        rate = fee / gross
        known_rows.append(dict(
            row=row,
            gross=gross * fx,
            fee=fee * fx,
            rate=rate,
            is_high_rate=rate >= HIGH_FEE_RATE,
        ))

    if not known_rows:
        return None

    total_fee = sum((x["fee"] for x in known_rows), ZERO)
    total_turnover = sum((x["gross"] for x in known_rows), ZERO)
    high_rows = [x for x in known_rows if x["is_high_rate"]]
    other_rows = [x for x in known_rows if not x["is_high_rate"]]
    high_fee = sum((x["fee"] for x in high_rows), ZERO)
    high_turnover = sum((x["gross"] for x in high_rows), ZERO)
    other_fee = total_fee - high_fee

    # Also detect disproportionate small-order group when >= 3 high-rate orders exist
    # or when small orders (< 50% of mean gross) absorb disproportionate fees.
    group_rows = high_rows
    group_label = "高费率（≥0.5%）订单"
    if not group_rows and len(known_rows) >= 5 and total_fee > 0 and total_turnover > 0:
        avg_gross = total_turnover / Decimal(len(known_rows))
        small = [x for x in known_rows if x["gross"] < avg_gross * Decimal("0.5")]
        if len(small) >= 3:
            s_fee = sum((x["fee"] for x in small), ZERO)
            s_turn = sum((x["gross"] for x in small), ZERO)
            if (s_fee / total_fee) >= (s_turn / total_turnover) * Decimal("1.5"):
                group_rows = small
                other_rows = [x for x in known_rows if x not in small]
                high_fee = s_fee
                high_turnover = s_turn
                other_fee = total_fee - high_fee
                group_label = "小额订单"

    fee_share = (high_fee / total_fee) if total_fee > 0 else ZERO
    turnover_share = (high_turnover / total_turnover) if total_turnover > 0 else ZERO
    other_fee_share = (other_fee / total_fee) if total_fee > 0 else ZERO
    split_orders = [f"{a}:{oid}" for (a, oid), cnt in order_ids.items() if cnt > 1]

    cov_note = f"（共 {len(samples)} 笔，已知费用 {len(known_rows)} 笔，缺费用 {missing_fees} 笔）" if missing_fees else ""
    if group_rows and other_rows and total_fee > 0:
        if len(group_rows) >= 3 and fee_share >= turnover_share * Decimal("1.5"):
            text = (
                f"这批已知费用的 {len(known_rows)} 笔交易共付税费 {_q2(total_fee)} {unit_label}{cov_note}，"
                f"其中 {len(group_rows)} 笔{group_label}占成交额 {_pct(turnover_share)}，却承担了 {_pct(fee_share)}"
                f"（{_q2(high_fee)} {unit_label}）的税费；其余 {len(other_rows)} 笔仍贡献 {_q2(other_fee)} {unit_label}（{_pct(other_fee_share)}）。"
            )
            lead = {
                "kind": "diagnostic_lead",
                "id": "L-FEE-MICRO",
                "hypothesis": "小额或高费率订单可能受到单笔最低收费条款影响，但其余大额订单仍贡献主要成本，仅改小单不能解决全部费用",
                "alternative": "不同渠道、市场费率或法定比例印花税/征费也会造成费率差异",
                "next_check": "对照同渠道当期收费条款，区分固定最低收费与按金额比例征收的税费",
                "dismiss_if": "同渠道无最低收费且费用随成交额等比例变化",
                "text": "这批小额订单的收费占比明显高于成交额占比，值得核查最低收费条款；但仅优化小单无法覆盖其余大额订单的费用，且在缺少费率拆分前不能估算可节省金额。",
            }
        else:
            text = (
                f"这批已知费用的 {len(known_rows)} 笔交易共付税费 {_q2(total_fee)} {unit_label}{cov_note}，"
                f"其中费率达到 0.5% 的 {len(group_rows)} 笔付了 {_q2(high_fee)} {unit_label}（{_pct(fee_share)}），"
                f"其余 {len(other_rows)} 笔合计 {_q2(other_fee)} {unit_label}（{_pct(other_fee_share)}）。"
            )
            lead = {
                "kind": "diagnostic_lead",
                "id": "L-FEE-MAIN",
                "hypothesis": "主要费用来自常规订单而非单笔高费率小单，仅消除小单改变不了主体交易成本",
                "alternative": "若常规订单费用主要是法定比例印花税，则优化空间有限",
                "next_check": "核对账单是否拆分佣金、平台费与比例税费，确认哪部分可调整",
                "dismiss_if": "主要成本全部来自不可减免的法定比例税费",
                "text": "当前账单未拆分佣金与税费，暂不能判断可节省金额；排查费用应优先看占大头的常规订单构成。",
            }
    elif group_rows and not other_rows and total_fee > 0:
        text = (
            f"这批已知费用的 {len(known_rows)} 笔交易共付税费 {_q2(total_fee)} {unit_label}{cov_note}，"
            f"全部 {len(group_rows)} 笔费率均达到或超过 0.5%（综合费率 {_pct(total_fee / total_turnover)}）。"
        )
        lead = {
            "kind": "diagnostic_lead",
            "id": "L-FEE-ALL-HIGH",
            "hypothesis": "全部样本单笔费率偏高，可能触及最低固定收费或高佣金方案",
            "alternative": "特殊市场税费或小额测试单也会呈现较高表观费率",
            "next_check": "核对当期渠道费表与是否触及单笔最低收费",
            "dismiss_if": "费用构成均属必要税费或已知的一次性小额测试",
            "text": "建议先核对渠道收费条款与最低收费门槛，缺少费表前不推算年化节省金额。",
        }
    else:
        text = (
            f"这批已知费用的 {len(known_rows)} 笔交易共付税费 {_q2(total_fee)} {unit_label}{cov_note}，"
            f"综合费率 {_pct(total_fee / total_turnover) if total_turnover > 0 else '0.00%'}，无单笔费率达到 0.5% 的订单。"
        )
        lead = None

    if split_orders:
        split_note = f"存在同一委托号对应多行成交记录（{', '.join(split_orders[:3])}），在确认收费依据前不应假定为多次独立下单或重复收费。"
        if lead is None:
            lead = {
                "kind": "diagnostic_lead",
                "id": "L-FEE-SPLIT",
                "hypothesis": "相同委托号的多行记录可能属于同一笔委托拆单成交",
                "alternative": "若各行分别计费，则仍对应多笔收费事件",
                "next_check": "核对成交 ID 与逐笔扣费记录",
                "dismiss_if": "确认各行分别对应独立委托与独立扣费",
                "text": split_note,
            }
        else:
            lead["text"] += " " + split_note

    blocked = ["annual_saving", "automatic_investment_intent"]
    if missing_fees:
        blocked.append("all_zero_high_fee_claim")
    if missing_fx:
        blocked.append("cross_currency_total_cny")

    fact = {
        "kind": "verified_fact",
        "id": "F-FEE",
        "rule": "order_cost_share.v1",
        "source_status": source_status,
        "calculation_status": "partial" if (missing_fees or missing_fx) else "ready",
        "coverage": {
            "known_fees": len(known_rows),
            "zero_fees": zero_fees,
            "missing_fees": missing_fees,
            "eligible_orders": len(samples),
            "trade_days": len(trade_days),
            "split_broker_orders": split_orders,
        },
        "values": {
            "currency": unit_label,
            "total_fees": _q2(total_fee),
            "total_turnover": _q2(total_turnover),
            "flagged_count": len(group_rows),
            "flagged_fees": _q2(high_fee),
            "flagged_turnover": _q2(high_turnover),
            "flagged_fee_share": _pct(fee_share) if total_fee > 0 else None,
            "flagged_turnover_share": _pct(turnover_share) if total_turnover > 0 else None,
            "other_count": len(other_rows),
            "other_fees": _q2(other_fee),
        },
        "text": text,
    }
    priority = 100 if (group_rows and total_fee > 0) else 60
    return dict(priority=priority, fact=fact, lead=lead, blocked_claims=blocked)


def _cross_account_overlap_probe(holdings_rows: list[dict], *, source_status: str) -> dict | None:
    """Detect holdings held across >= 2 accounts and rank reversals after merging."""
    per_acct: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    merged: dict[str, Decimal] = defaultdict(Decimal)
    acct_totals: dict[str, Decimal] = defaultdict(Decimal)
    sec_accounts: dict[str, set[str]] = defaultdict(set)

    for h in holdings_rows:
        val = h.get("value_cny")
        if val is None or val <= 0:
            continue
        acct = h["account_id"]
        sec = f"{h['market']}:{h['code']}"
        per_acct[acct][sec] += val
        merged[sec] += val
        acct_totals[acct] += val
        sec_accounts[sec].add(acct)

    if len(per_acct) < 2 or not merged:
        return None

    overlaps = [sec for sec, accts in sec_accounts.items() if len(accts) >= 2]
    if not overlaps:
        return None

    total_scope = sum(acct_totals.values(), ZERO)
    if total_scope <= 0:
        return None

    merged_ranked = sorted(merged.items(), key=lambda item: (-item[1], item[0]))
    merged_rank_of = {sec: idx + 1 for idx, (sec, _) in enumerate(merged_ranked)}
    acct_rank_of: dict[str, dict[str, int]] = {}
    for acct, sec_map in per_acct.items():
        ranked = sorted(sec_map.items(), key=lambda item: (-item[1], item[0]))
        acct_rank_of[acct] = {sec: idx + 1 for idx, (sec, _) in enumerate(ranked)}

    # Prefer a security whose merged rank strictly beats its rank in every single account (rank reversal)
    best_sec = None
    is_reversal = False
    for sec in sorted(overlaps, key=lambda s: (-merged[s], s)):
        ranks = [acct_rank_of[a][sec] for a in sorted(sec_accounts[sec])]
        if merged_rank_of[sec] < min(ranks):
            best_sec = sec
            is_reversal = True
            break
    if best_sec is None:
        best_sec = sorted(overlaps, key=lambda s: (-merged[s], s))[0]

    accts_sorted = sorted(sec_accounts[best_sec])
    per_acct_detail = {
        a: {
            "rank": acct_rank_of[a][best_sec],
            "value_cny": _q2(per_acct[a][best_sec]),
            "pct_in_account": _pct(per_acct[a][best_sec] / acct_totals[a]) if acct_totals[a] > 0 else None,
        }
        for a in accts_sorted
    }
    merged_pct = merged[best_sec] / total_scope
    m_rank = merged_rank_of[best_sec]
    if is_reversal and m_rank == 1:
        rank_desc = "、".join(f"账户 {a} 排第 {per_acct_detail[a]['rank']}" for a in accts_sorted)
        text = (
            f"{best_sec} 在单一账户里均非第一（{rank_desc}），但跨 {len(per_acct)} 个账户合并后升至第 1 大持仓，"
            f"合计 {_q2(merged[best_sec])} 元，占这 {len(per_acct)} 个账户合并持仓的 {_pct(merged_pct)}（未计入其他未录入账户）。"
        )
    else:
        text = (
            f"{best_sec} 同时出现在 {len(accts_sorted)} 个账户中（{', '.join(accts_sorted)}），"
            f"合并市值 {_q2(merged[best_sec])} 元，排第 {m_rank}，占当前已纳入 {len(per_acct)} 个账户持仓的 {_pct(merged_pct)}。"
        )

    fact = {
        "kind": "verified_fact",
        "id": "F-OVERLAP",
        "rule": "cross_account_overlap.v1",
        "source_status": source_status,
        "calculation_status": "ready",
        "values": {
            "security": best_sec,
            "merged_rank": m_rank,
            "rank_reversal": is_reversal,
            "merged_value_cny": _q2(merged[best_sec]),
            "scope_total_cny": _q2(total_scope),
            "merged_pct_in_scope": _pct(merged_pct),
            "scope_accounts": sorted(per_acct),
            "per_account": per_acct_detail,
        },
        "text": text,
    }
    lead = {
        "kind": "diagnostic_lead",
        "id": "L-OVERLAP",
        "hypothesis": "跨账户分散持有同一标的会掩盖组合真实的第一风险来源",
        "alternative": "若两个账户分属不同币种、税务或独立持有目的，重复持有可能是有意安排",
        "next_check": "确认这笔跨账户合并权重是否符合你的组合目标，以及是否还有其他未接入账户改变分母",
        "dismiss_if": "跨户重复配置属于明确规划且合并占比在可接受范围内",
        "text": "评估组合主要风险驱动项时应以合并权重为准；该比例仅基于当前已纳入账户，不能直接当作全家庭超限结论。",
    }
    priority = 95 if is_reversal else 75
    return dict(priority=priority, fact=fact, lead=lead, blocked_claims=["household_limit_breach"])


def _fx_bridge_probe(openings: list[dict], snapshots: list[dict], flows: list[dict],
                     market: MarketData | None, through: str, *, source_status: str) -> dict | None:
    if market is None:
        return None
    open_by_acct = {}
    for row in openings:
        if row.get("kind") == "account_nav" and row.get("currency") and row["currency"] != "CNY" and row.get("opening_value"):
            open_by_acct[(row["account_id"], row["currency"])] = row
    if not open_by_acct:
        return None
    end_by_acct = {}
    for row in snapshots:
        if row.get("type") == "account_net" and row.get("date", "") <= through and row.get("amount"):
            key = (row["account_id"], row["currency"])
            prev = end_by_acct.get(key)
            if prev is None or row["date"] >= prev["date"]:
                end_by_acct[key] = row

    for (acct, ccy), op in sorted(open_by_acct.items()):
        end = end_by_acct.get((acct, ccy))
        if not end or end["date"] <= op["date"]:
            continue
        r0 = market.fx(ccy, op["date"])
        r1 = market.fx(ccy, end["date"])
        if r0 is None or r1 is None:
            continue
        v0 = decimal(op["opening_value"])
        v1 = decimal(end["amount"])
        acct_flows = [
            f for f in flows
            if f.get("account_id") == acct and f.get("currency") == ccy
            and f.get("type") in {"DEPOSIT", "WITHDRAWAL"}
            and op["date"] < f.get("date", "") <= end["date"]
        ]
        flow_orig = ZERO
        flow_cny = ZERO
        flow_fx = ZERO
        fx_ok = True
        for f in acct_flows:
            rf = market.fx(ccy, f["date"])
            if rf is None:
                fx_ok = False
                break
            amt = decimal(f["amount"])
            flow_orig += amt
            flow_cny += amt * rf
            flow_fx += amt * (r1 - rf)
        if not fx_ok:
            continue
        total_cny = v1 * r1 - v0 * r0 - flow_cny
        local_pnl_end_fx = (v1 - v0 - flow_orig) * r1
        fx_translation = v0 * (r1 - r0) + flow_fx
        flow_verified = bool(acct_flows)
        text = (
            f"账户 {acct}（{ccy}，{op['date']} 至 {end['date']}）折合人民币总变动 {_q2(total_cny)} 元，"
            f"拆解为原币投资损益（按期末汇率折算）{_q2(local_pnl_end_fx)} 元，以及本金与资金流的汇率折算影响 {_q2(fx_translation)} 元"
            + ("" if flow_verified else "（尚未核实期间外部出入金，暂按零外部流量计算）") + "。"
        )
        fact = {
            "kind": "verified_fact",
            "id": "F-FX-BRIDGE",
            "rule": "fx_translation_bridge.v1",
            "source_status": source_status,
            "calculation_status": "ready" if flow_verified else "estimated",
            "values": {
                "account_id": acct,
                "currency": ccy,
                "period": [op["date"], end["date"]],
                "total_pnl_cny": _q2(total_cny),
                "local_pnl_at_end_fx_cny": _q2(local_pnl_end_fx),
                "fx_translation_cny": _q2(fx_translation),
                "entry_fx": str(r0),
                "end_fx": str(r1),
                "flow_coverage": "observed" if flow_verified else "unverified_zero",
            },
            "text": text,
        }
        lead = {
            "kind": "diagnostic_lead",
            "id": "L-FX-BRIDGE",
            "hypothesis": "原币涨跌与人民币口径表现存在方向或幅度分化，汇率折算显著影响了本币结果",
            "alternative": "若资金长期留在该外币体系内消费或再投资，短期本币折算波动并非已实现换汇亏损",
            "next_check": "确认这笔外币资金的最终消费币种，以及期间是否有未录入的外部出入金或换汇记录",
            "dismiss_if": "资金无换回本币需求，或补入外部资金流后原币与折算结果变化",
            "text": "该汇率项属于按期末汇率计算的账面折算影响，不等同于已实际发生的换汇亏损。",
        }
        return dict(priority=90, fact=fact, lead=lead, blocked_claims=["realized_fx_loss_claim"])
    return None


def _wealth_probes(wealth_holdings: list[dict], *, source_status: str) -> list[dict]:
    out = []
    for row in wealth_holdings:
        name = row.get("name", "")
        cost = _safe_decimal(row.get("cost_amount"))
        val = _safe_decimal(row.get("value_amount"))
        rep_pct = _safe_decimal(row.get("return_pct"))
        # 1. Cost / return basis conflict or comparable drawdown recovery math
        if cost is not None and cost > 0 and val is not None and val >= 0:
            implied_pct = (val - cost) / cost * Decimal("100")
            if rep_pct is not None and abs(implied_pct - rep_pct) > Decimal("1.0"):
                out.append(dict(
                    priority=88,
                    fact={
                        "kind": "verified_fact",
                        "id": f"F-BASIS-{row.get('id', name)}",
                        "rule": "cost_return_consistency.v1",
                        "source_status": source_status,
                        "calculation_status": "conflict",
                        "values": {
                            "name": name,
                            "cost_amount": _q2(cost),
                            "value_amount": _q2(val),
                            "implied_return_pct": f"{implied_pct:.2f}%",
                            "reported_return_pct": f"{rep_pct:.2f}%",
                        },
                        "text": f"{name} 的成本与市值推算收益率为 {implied_pct:.2f}%，但同时填报的收益率为 {rep_pct:.2f}%，两者口径冲突，暂不按该数据计算回本所需涨幅。",
                    },
                    lead={
                        "kind": "diagnostic_lead",
                        "id": f"L-BASIS-{row.get('id', name)}",
                        "hypothesis": "页面展示的收益率可能是累计含分红/已实现口径，而非当前剩余份额的持仓成本口径",
                        "alternative": "也可能是录入成本或市值时存在数字误差",
                        "next_check": "核对原产品页面中“持仓成本”与“持有收益率”分别对应的口径",
                        "dismiss_if": "确认两者采用同一剩余份额口径并重新核算",
                        "text": "核清成本口径前，暂停计算恢复原成本所需涨幅。",
                    },
                    blocked_claims=["breakeven_gain_pct"],
                ))
            elif val > 0 and val < cost and (cost - val) / cost >= Decimal("0.20"):
                loss_ratio = (cost - val) / cost
                req_gain = (cost / val) - Decimal("1")
                out.append(dict(
                    priority=82,
                    fact={
                        "kind": "verified_fact",
                        "id": f"F-RECOVERY-{row.get('id', name)}",
                        "rule": "drawdown_recovery.v1",
                        "source_status": source_status,
                        "calculation_status": "ready",
                        "values": {
                            "name": name,
                            "cost_amount": _q2(cost),
                            "value_amount": _q2(val),
                            "loss_pct": _pct(loss_ratio),
                            "required_gain_pct": _pct(req_gain),
                        },
                        "text": f"按剩余持仓成本与当前市值计算，{name} 当前浮亏 {_pct(loss_ratio)}；在份额不变、仅看市值恢复原成本的条件下，需要上涨 {_pct(req_gain)}。",
                    },
                    lead={
                        "kind": "diagnostic_lead",
                        "id": f"L-RECOVERY-{row.get('id', name)}",
                        "hypothesis": "若继续持有仅因等待回本，容易受历史买入成本锚定",
                        "alternative": "若存在独立基本面依据、分红摊薄或较高赎回转换成本，继续持有可能合理",
                        "next_check": "检验纯现金重置问题：若今天手握等额现金并扣除转换成本，还会配置多少",
                        "dismiss_if": "继续持有的核心依据不依赖历史买入成本",
                        "text": "回本幅度是可复算算术，不直接推出卖出动作；关键是确认今天拿等额现金是否还会主动买入。",
                    },
                    blocked_claims=["return_forecast", "forced_sell_action"],
                ))

        # 2. Instrument classification lead (commodity/resource name without verified lookthrough)
        lt_raw = (row.get("lookthrough_json") or "").strip()
        has_lt = bool(lt_raw and lt_raw != "{}")
        if not has_lt and COMMODITY_THEME_RE.search(name):
            out.append(dict(
                priority=78,
                fact={
                    "kind": "verified_fact",
                    "id": f"F-INST-{row.get('id', name)}",
                    "rule": "instrument_classification_lead.v1",
                    "source_status": source_status,
                    "calculation_status": "partial",
                    "values": {"name": name, "fund_code": row.get("fund_code", ""), "lookthrough_present": False},
                    "text": f"{name} 未登记底层穿透信息，仅凭产品名称无法区分其跟踪的是商品现货、期货合约还是相关行业股票。",
                },
                lead={
                    "kind": "diagnostic_lead",
                    "id": f"L-INST-{row.get('id', name)}",
                    "hypothesis": "带商品或资源主题词的产品底层可能是高波动行业股票基金或受展期影响的期货跟踪产品，与避险/商品预期存在偏差",
                    "alternative": "若你本来就计划配置相关周期行业股票，则不存在工具与目的错配",
                    "next_check": "按产品代码核查官方基金合同中的投资范围与业绩比较基准，再看最新定期持仓披露",
                    "dismiss_if": "官方投资范围与你原本想持有的风险敞口完全一致",
                    "text": "如你是出于避险或配置商品目的买入该产品，建议先按代码核对官方跟踪标的与投资范围。",
                },
                blocked_claims=["underlying_composition_fact"],
            ))
    return out


def _decision_evidence_probe(trades: list[dict], plans_map: dict, *, source_status: str) -> dict | None:
    samples = [r for r in trades if r.get("side") in {"BUY", "SELL"}]
    if not samples:
        return None
    states = {"pre_frozen": 0, "recorded_on_trade": 0, "not_found": 0}
    missing_rows = []
    for row in samples:
        pid = row.get("plan_id", "")
        if pid and pid in plans_map and normalize_plan_status(plans_map[pid][1].get("status", "")) in {"frozen", "executing", "closed"}:
            states["pre_frozen"] += 1
        elif (row.get("reason") or "").strip():
            states["recorded_on_trade"] += 1
        else:
            states["not_found"] += 1
            missing_rows.append(row)
    if states["not_found"] == 0:
        return None
    latest = sorted(missing_rows, key=lambda r: (r.get("trade_date", ""), r.get("id", "")), reverse=True)[0]
    text = (
        f"这批 {len(samples)} 笔成交中，有 {states['not_found']} 笔在系统内未关联到事前决策依据"
        f"（事前冻结 {states['pre_frozen']} 笔，成交附注 {states['recorded_on_trade']} 笔）。"
    )
    lead = {
        "kind": "diagnostic_lead",
        "id": "L-DECISION-NOTE",
        "hypothesis": "缺少事前记录会使事后复盘无法区分当时判断、临时加码与事后解释",
        "alternative": "若用户已在外部笔记记录或属于既定机械定投计划，则并非无依据交易",
        "next_check": f"核对最近一笔未关联依据的成交（{latest.get('trade_date', '')} {latest.get('side', '')} {latest.get('code', '')}）当时的操作理由或计划",
        "dismiss_if": "确认存在事前笔记或属于已预设的机械执行计划",
        "text": "未找到关联依据不代表交易情绪化，仅说明这部分判断目前无法事后复验。",
    }
    return dict(
        priority=50,
        fact={
            "kind": "verified_fact",
            "id": "F-DECISION-NOTE",
            "rule": "decision_evidence.v1",
            "source_status": source_status,
            "calculation_status": "ready",
            "values": states | {"latest_unlinked": {"date": latest.get("trade_date", ""), "code": latest.get("code", ""), "side": latest.get("side", "")}},
            "text": text,
        },
        lead=lead,
        blocked_claims=["emotional_trading_diagnosis", "pre_trade_intent_assumption"],
        suggested_question=f"最近一笔 {latest.get('trade_date', '')} {latest.get('side', '')} {latest.get('code', '')} 在系统里没有关联记录，当时采取这笔操作的依据是什么？",
    )


def _normalize_ephemeral_payload(payload: dict) -> tuple[dict, list[dict], dict]:
    """Validate and normalize a zero-disk payload without requiring an initialized workspace."""
    if not isinstance(payload, dict):
        raise FinanceError("请提供 JSON 对象")
    records: dict[str, list[dict]] = {}
    for table in ("opening_balances", "asset_snapshots", "wealth_holdings", "trades", "cashflows"):
        raw_rows = payload.get(table) or []
        if not isinstance(raw_rows, list):
            raise FinanceError(f"{table} 须为数组")
        norm = []
        for idx, raw in enumerate(raw_rows, 1):
            if not isinstance(raw, dict):
                raise FinanceError(f"{table} 第 {idx} 行须为对象")
            row = complete(table, **{k: str(v).strip() if v is not None else "" for k, v in raw.items() if k in FIELDS[table]})
            row["id"] = row["id"] or f"EPH-{table}-{idx}"
            if "currency" in row and not row["currency"]:
                row["currency"] = "CNY"
            if "account_id" in row and not row["account_id"]:
                row["account_id"] = "A"
            if table == "trades" and row.get("market") in MARKETS and row.get("code"):
                row["code"] = ticker(row["code"], row["market"])
            if table == "asset_snapshots" and row.get("type") == "holding" and row.get("code"):
                mkt = row.get("market") or next((m for m, c in MARKETS.items() if c == row["currency"]), "")
                if mkt in MARKETS:
                    row["market"] = mkt
                    row["code"] = ticker(row["code"], mkt)
            norm.append(row)
        if norm:
            records[table] = norm
    fx_rows = [complete("fx_rates", **{k: str(v).strip() for k, v in r.items() if k in FIELDS["fx_rates"]})
               for r in (payload.get("fx_rates") or []) if isinstance(r, dict)]
    quote_rows = [complete("price_quotes", **{k: str(v).strip() for k, v in r.items() if k in FIELDS["price_quotes"]})
                  for r in (payload.get("price_quotes") or []) if isinstance(r, dict)]
    return records, fx_rows, {"price_quotes": quote_rows}


def _collect_holdings(snapshots: list[dict], openings: list[dict], market: MarketData | None, through: str) -> list[dict]:
    """Collect comparable per-account holding values for cross-account overlap checks."""
    latest: dict[tuple[str, str, str], tuple[str, Decimal]] = {}
    for row in snapshots:
        if row.get("type") != "holding" or row.get("date", "") > through:
            continue
        amt = _safe_decimal(row.get("amount"))
        if amt is None or amt <= 0:
            continue
        ccy = row.get("currency", "CNY")
        fx = Decimal("1") if ccy == "CNY" else (market.fx(ccy, row["date"]) if market else None)
        if fx is None:
            continue
        key = (row["account_id"], row.get("market", ""), row.get("code", ""))
        prev = latest.get(key)
        if prev is None or row["date"] >= prev[0]:
            latest[key] = (row["date"], amt * fx)
    for row in openings:
        if row.get("kind") != "holding" or row.get("date", "") > through or row.get("superseded_by"):
            continue
        amt = _safe_decimal(row.get("opening_value"))
        if amt is None or amt <= 0:
            continue
        ccy = row.get("currency", "CNY")
        fx = Decimal("1") if ccy == "CNY" else (market.fx(ccy, row["date"]) if market else None)
        if fx is None:
            continue
        key = (row["account_id"], row.get("market", ""), row.get("code", ""))
        if key not in latest:
            latest[key] = (row["date"], amt * fx)
    return [
        dict(account_id=acct, market=mkt, code=code, value_cny=val)
        for (acct, mkt, code), (_, val) in sorted(latest.items())
        if code
    ]


def build_feedback(
    store=None,
    *,
    payload: dict | None = None,
    preview: dict | None = None,
    write_status: str = "workspace",
    through: str | None = None,
    ephemeral: bool = False,
    delta: dict | None = None,
) -> dict:
    """Build the unified feedback payload for preview, commit, undo, ephemeral, and workspace insight."""
    through = str(through or date.today())
    checks: list[dict] = []
    check_summary = {"status": "not_checked", "checked": 0, "total_scopes": 0}
    pre_opening_count = 0

    if ephemeral:
        records, fx_rows, extra = _normalize_ephemeral_payload(payload or {})
        trades = records.get("trades", [])
        snapshots = records.get("asset_snapshots", [])
        openings = records.get("opening_balances", [])
        wealth = records.get("wealth_holdings", [])
        flows = records.get("cashflows", [])
        market = MarketData(fx_rows, extra["price_quotes"])
        plans_map = {}
        source_status = "ephemeral_input"
    elif preview is not None:
        # Isolated preview: merge existing workspace with staged records + pre-opening historical records
        # so pre-opening trades remain analyzable for fees & decision evidence without polluting balances.
        recs = preview.get("records", {})
        pre_recs = preview.get("pre_opening_records", {})
        pre_opening_count = sum(len(v) for v in pre_recs.values())
        trades = (store.read("trades") if store else []) + recs.get("trades", []) + pre_recs.get("trades", [])
        snapshots = (store.read("asset_snapshots") if store else []) + recs.get("asset_snapshots", [])
        openings = (store.read("opening_balances") if store else []) + recs.get("opening_balances", [])
        wealth = (store.read("wealth_holdings") if store else []) + recs.get("wealth_holdings", [])
        flows = (store.read("cashflows") if store else []) + recs.get("cashflows", []) + pre_recs.get("cashflows", [])
        market = MarketData(store.read("fx_rates"), store.read("price_quotes")) if store else MarketData([], [])
        plans_map = inventory(store, strict=False) if store else {}
        checks = preview.get("checks", [])
        check_summary = preview.get("check_summary", check_summary)
        source_status = "staged_preview"
    else:
        trades = store.read("trades")
        snapshots = store.read("asset_snapshots")
        openings = store.read("opening_balances")
        wealth = store.read("wealth_holdings")
        flows = store.read("cashflows")
        market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
        plans_map = inventory(store, strict=False)
        source_status = "workspace_ledger"

    # Compute scope metadata
    all_rows = [(t, r) for t, rows in (
        ("trades", trades), ("asset_snapshots", snapshots), ("opening_balances", openings),
        ("wealth_holdings", wealth), ("cashflows", flows),
    ) for r in rows]
    accounts = sorted({r.get("account_id", "") for _, r in all_rows if r.get("account_id")})
    currencies = sorted({r.get("currency", "") for _, r in all_rows if r.get("currency")})
    dates = sorted({d for t, r in all_rows if (d := _row_date(t, r))})
    period = [dates[0], dates[-1]] if dates else []

    # Run deterministic probes
    candidates: list[dict] = []
    fee_cand = _fee_composition_probe(trades, market, source_status=source_status)
    if fee_cand:
        candidates.append(fee_cand)

    holdings_rows = _collect_holdings(snapshots, openings, market, through)
    # Also include live ledger positions if in workspace/preview with trades
    if store is not None and not ephemeral and trades:
        try:
            _, _, _, mkt_pos, positions = load_positions(store, through)
            for (acct, mkt, code, ccy), pos in positions.items():
                if pos.shares <= 0:
                    continue
                q = mkt_pos.price((mkt, code, ccy), through)
                fx = mkt_pos.fx(ccy, through)
                if q and fx:
                    holdings_rows.append(dict(account_id=acct, market=mkt, code=code, value_cny=pos.shares * q[1] * fx))
        except (ValueError, ArithmeticError):
            pass

    overlap_cand = _cross_account_overlap_probe(holdings_rows, source_status=source_status)
    if overlap_cand:
        candidates.append(overlap_cand)

    fx_cand = _fx_bridge_probe(openings, snapshots, flows, market, through, source_status=source_status)
    if fx_cand:
        candidates.append(fx_cand)

    candidates.extend(_wealth_probes(wealth, source_status=source_status))

    note_cand = _decision_evidence_probe(trades, plans_map, source_status=source_status)
    if note_cand:
        candidates.append(note_cand)

    candidates.sort(key=lambda item: -item["priority"])
    primary = None
    blocked_claims: list[str] = []
    if candidates:
        top = candidates[0]
        primary = {"fact": top["fact"], "lead": top["lead"]}
        blocked_claims = list(dict.fromkeys(top.get("blocked_claims", [])))

    # Enforce single-request invariant: confirmation occupies the entire request budget in preview mode.
    if write_status == "preview":
        user_request = {
            "kind": "confirm_commit",
            "text": "请核对以上范围与核验状态；确认无误后回复“确认”即可原子写入本机账本。",
        }
    elif candidates and candidates[0].get("suggested_question"):
        user_request = {
            "kind": "clarify_decision",
            "text": candidates[0]["suggested_question"],
        }
    else:
        user_request = None

    return {
        "version": 1,
        "write_status": write_status,
        "scope": {
            "accounts": accounts,
            "currencies": currencies,
            "period": period,
            "pre_opening_historical_rows": pre_opening_count,
            "complete_household": False,
        },
        "checks": checks,
        "check_summary": check_summary,
        "delta": delta or {"kind": "initial_analysis", "changes": [], "retracts": []},
        "primary": primary,
        "candidates": [{"fact": c["fact"], "lead": c["lead"]} for c in candidates[:3]],
        "user_request": user_request,
        "blocked_claims": blocked_claims,
    }


def insight_command(store=None, *, batch_id: str | None = None, payload: dict | None = None,
                    through: str | None = None, ephemeral: bool = False) -> dict:
    if ephemeral:
        return {"feedback": build_feedback(None, payload=payload, write_status="ephemeral", through=through, ephemeral=True)}
    if batch_id:
        from .staging import inspect_batch
        path = store.state / "staging" / (batch_id + ".json")
        if not path.is_file():
            raise FinanceError("未找到指定暂存批次")
        batch = json.loads(path.read_text())
        preview = inspect_batch(store, batch)
        return {
            "batch_id": batch_id,
            "status": batch["status"],
            "valid": preview["valid"],
            "issues": preview["issues"],
            "warnings": preview.get("warnings", []),
            "feedback": build_feedback(store, preview=preview, write_status="preview", through=through),
        }
    return {"feedback": build_feedback(store, write_status="workspace", through=through)}
