"""Offline diagnostics. A missing observation is never a zero return."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .accounts import included
from .counterfactual import counterfactual_report
from .dashboard_html import investment_metrics
from .freshness import freshness_report
from .onboarding import readiness
from .opening import increments
from .performance import performance_report
from .reconcile_gaps import list_gaps
from .reports import household_assets
from .signals import holding_values
from .storage import decimal, iso_date
from .trades import ZERO, load_positions


def dimension(value, status, reason, action, findings=()):
    return dict(value=value, status=status, findings=list(findings), reason=reason, next_action=action)


def liquidity(policy, metrics, expenses, market, through):
    view = metrics["ownerViews"]["all"]
    cash = next((r["valueCny"] for r in metrics["householdAllocation"] if r["label"] == "现金货币"), None)
    start = iso_date(through).replace(day=1)
    months = {}
    for _ in range(3):
        start = (start - timedelta(days=1)).replace(day=1)
        rows = [r for r in expenses if r["type"] == "expense" and r["date"][:7] == str(start)[:7]]
        if rows and all(market.fx(r["currency"], r["date"]) for r in rows):
            months[str(start)[:7]] = sum(decimal(r["amount"]) * market.fx(r["currency"], r["date"]) for r in rows)
    burn = sum(months.values()) / len(months) if months else None
    coverage = round(float(decimal(cash) / burn), 2) if burn and cash is not None else None
    target = policy.get("target_cash_buffer_months", 6)
    value = dict(cash_cny=cash, debt_ratio_pct=view["debtRatioPct"] if view["grossCny"] > 0 else None,
                 monthly_spend_cny=float(burn) if burn else None, observed_months=list(months),
                 coverage_months=coverage, target_months=target)
    if coverage is None:
        return dimension(value, "insufficient_data", "缺现金明细或完整月份支出基线", "补录现金货基和前三个月支出")
    return dimension(value, "estimated", "采用前三个自然月有记录月份的平均支出", "核对现金余额和支出覆盖范围",
                     ["现金覆盖月数低于目标"] if coverage < target else [])


def allocation(store, policy, metrics, holdings):
    total = metrics["ownerViews"]["all"]["financialCny"]
    weights = {r["label"]: r["valueCny"] for r in metrics["householdAllocation"]}
    labels = {"现金与货基": "现金货币", "个股": "个股权益"}
    targets = {labels.get(k, k): float(v) * 100 for k, v in policy.get("target_allocation", {}).items()}
    limit = store.settings["single_stock_max_pct"]
    def pct(amount):
        return round(float(amount) * 100 / total, 2) if total > 0 else None

    classes = {}
    for label in sorted(targets.keys() | weights.keys()):
        actual = pct(weights.get(label, 0))
        target = targets.get(label)
        classes[label] = dict(actual_pct=actual, target_pct=target,
                              deviation_pp=round(actual-target, 2) if actual is not None and target is not None else None)
    groups = {key: defaultdict(Decimal) for key in ("security", "market", "currency")}
    findings = []
    for r in holdings:
        amount = r["valueCny"]
        key = r["market"] + ":" + r["code"]
        if amount is None:
            findings.append(f"{key} 缺报价或汇率")
            continue
        groups["security"][key] += amount
        groups["market"][r["market"]] += amount
        groups["currency"][r["currency"]] += amount
    exposure = {k: {s: dict(value_cny=float(a), pct=pct(a)) for s, a in sorted(v.items())} for k, v in groups.items()}
    for key, amount in groups["security"].items():
        if (total > 0 and key.split(":")[1] not in policy.get("broad_index_codes", [])
                and pct(amount) > limit):
            findings.append(f"{key} 占金融资产 {pct(amount)}%，超过单票上限 {limit}%")
    incomplete = (metrics["missingFx"] or any(k.startswith("未") for k in weights)
                  or any(h["valueCny"] is None for h in holdings) or abs(total-sum(weights.values())) > .01)
    status = "insufficient_data" if total <= 0 else "estimated" if incomplete else "complete"
    return dimension(dict(classes=classes, securities_exposure=exposure, financial_cny=total,
                          single_stock_max_pct=limit), status,
                     "按金融资产计算，缺少部分穿透明细或估值" if incomplete or total <= 0 else "按金融资产计算证券和产品权重",
                     "补齐明细、报价和产品穿透比例" if status != "complete" else "复核超限标的与目标偏离", findings)


def returns(perf):
    summary = perf["summaries"]["全家庭合并"]
    rating = perf["portfolio"]
    available = summary["xirr"] is not None
    benchmarks = {k: {f: v[f] for f in ("xirr", "alpha", "excess_pnl_cny", "reason", "data_status",
                                         "quote_date", "expected_date", "verification", "quote_note")}
                  for k, v in rating["benchmarks"].items()} if available else {}
    missing = [k for k, b in benchmarks.items() if b["alpha"] is None]
    value = dict(xirr=summary["xirr"], twr_annualized=rating["twr"] if available else None,
                 method=rating["method"], benchmarks=benchmarks)
    alpha = dimension(value, "estimated" if available else "insufficient_data",
                      rating["method"] if available else summary["reason"] or "现金流无法求解 XIRR",
                      "核对同现金流基准的行情和汇率" if available else "补齐期初与资金流水，观测满 30 天后更新期末估值",
                      [benchmarks[k]["reason"] or f"{k} 缺基准行情或汇率" for k in missing])
    attr = perf["attribution"]
    gap = attr["timing_gap"]
    selection = dimension({k: attr[k] for k in ("timing_gap", "top_winners", "top_losers")},
                          "estimated" if gap is not None else "insufficient_data",
                          "股票 XIRR 减年化时间加权收益估算" if gap is not None else
                          perf["summaries"]["股票"]["reason"] or "缺年度收益或有效现金流",
                          "核对成交成本、分红及年末报价", attr["component_gaps"])
    return alpha, selection


def friction(store, through, trades, market, initial):
    samples = [r for r in trades if r["side"] in {"BUY", "SELL"}]
    if not samples:
        return dimension(None, "insufficient_data", "无有效期内买卖成交", "导入期后成交和手续费")
    high_cost, total_cost, high, known, zero_fees, missing_fx = ZERO, ZERO, [], 0, 0, False
    for row in samples:
        gross = decimal(row["quantity"]) * decimal(row["price"])
        if row["fee"] == "" or row["fee"] is None or not gross:
            continue
        known += 1
        fee = decimal(row["fee"])
        if fee == 0:
            zero_fees += 1
        fx = market.fx(row["currency"], row["trade_date"])
        if fx is None:
            missing_fx = True
        else:
            total_cost += fee * fx
        if fee / gross >= Decimal("0.005"):
            high.append(row["id"])
            if fx is not None:
                high_cost += fee * fx
    replay = counterfactual_report(store, through=through)
    invalid = {r["code"] for r in initial if r["kind"] == "holding"}
    invalid.update(r["code"] for r in trades if r["side"].startswith("TRANSFER"))
    targets = replay["复盘标的"]
    budget_ok = replay["汇总对比"].get("budget_feasible", True)
    usable = (not invalid.intersection(targets) and budget_ok and all(
        market.price((r["market"], r["code"], r["currency"]), through) for r in samples if r["code"] in targets))
    other_cost = total_cost - high_cost
    result = dict(
        total_explicit_fees_cny=float(total_cost) if known and not missing_fx else None,
        high_fee_count=len(high) if known else None,
        high_fee_cost_cny=float(high_cost) if known and not missing_fx else None,
        other_fee_cost_cny=float(other_cost) if known and not missing_fx else None,
        known_fees=known,
        zero_fees=zero_fees,
        missing_fees=len(samples) - known,
        trades=len(samples),
        top_tickers=targets,
        counterfactual_budget_feasible=budget_ok,
        counterfactual=replay["汇总对比"] if usable else None,
    )
    partial = missing_fx or known < len(samples) or not usable or replay["汇总对比"].get("data_status") == "insufficient_data"
    return dimension(result, "estimated" if partial else "complete",
                     "缺费用、报价、汇率或完整建仓历史（或反事实资金预算不可比）" if partial else "按成交额排名前五回放，同时统计全量交易税费与 >=0.5% 子集",
                     "核对主要费用构成与高费率成交", high)


def diagnose(store, through=None):
    through = str(through or date.today())
    trades, actions, flows, market, positions = load_positions(store, through)
    snapshots, expenses, policies = (store.read(k) for k in ("asset_snapshots", "expenses", "insurance_policies"))
    perf = performance_report(store, trades, actions, flows, snapshots, market, through, diagnostics=True)
    household = household_assets(store, snapshots, positions, market, through)
    holdings = [dict(accountId=a, market=m, code=c, currency=ccy, valueCny=value)
                for (a, m, c, ccy), value in holding_values(positions, market, through) if included(store, a)]
    metrics = investment_metrics(store, through, household, holdings, ZERO, ZERO, market, snapshots, flows)
    holdings.extend(household["observed_holdings"])
    policy = store.config("cashflow_policy")
    initial, trades, _, _ = increments(store, through, trades, flows)
    alpha, selection = returns(perf)
    items = freshness_report(store, snapshots, store.read("sources_manifest"), positions, market, policies, expenses, through)["items"]
    alerts = [r for r in items if r["status"] != "新鲜"]
    stale = [r["target"] for r in alerts if r["category"] == "账户快照"]
    gaps = [r for r in list_gaps(store, through=through) if r["created_at"] <= through]
    insurance = None
    if store.settings["enabled_modules"].get("insurance"):
        insurance = dict(renewals=[r for r in alerts if r["category"] == "保险保障"],
                         gaps=[dict(id=p["id"], gap=p["gap"]) for p in policies if p["gap"] and p["status"] != "终止"])
    total = household["total_cny"]
    verified = round(float(household["verified_cny"] / total * 100), 2) if total > 0 else None
    health = dimension(dict(verified_networth_pct=verified, stale_accounts=stale, gaps=gaps, insurance=insurance),
                       "insufficient_data" if verified is None else "estimated" if alerts or gaps or
                       household["provisional_cny"] else "complete", "按已核验净额占净资产计算" if verified is not None
                       else "缺少正净资产基数", "运行 fin check 并核实临期记录", [r["detail"] for r in alerts])
    return dict(through=through, **readiness(store, through, perf), dimensions=dict(
        liquidity=liquidity(policy, metrics, expenses, market, through),
        allocation=allocation(store, policy, metrics, holdings), alpha_vs_beta=alpha, selection_vs_timing=selection,
        friction=friction(store, through, trades, market, initial), health=health))
