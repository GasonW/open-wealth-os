"""Calendar-month spending review and routing against the household's saved policy."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .dashboard_html import investment_metrics
from .reconcile_audit import LIQUID_SNAPSHOT_TYPES
from .reports import household_assets
from .storage import FinanceError, decimal, iso_date
from .trades import ZERO, load_positions
from .watchpoints import holding_observations


RECURRING_RIGID_SUBCATEGORIES = {"房贷", "房租", "赡养"}


def money(value):
    return value.quantize(Decimal("0.01"))


def month_stats(entries, key, end, policy, market):
    income = expense = rigid = flexible = ZERO
    categories, subs = defaultdict(Decimal), defaultdict(Decimal)
    large, missing = [], []
    count = 0
    recurring_rigid = set(policy.get("recurring_rigid_subcategories", RECURRING_RIGID_SUBCATEGORIES))
    for r in sorted(entries, key=lambda r: (r["date"], r["id"])):
        if r["date"][:7] != key or r["date"] > end:
            continue
        count += 1
        fx = market.fx(r["currency"], r["date"])
        if fx is None:
            missing.append(r["id"])
            continue
        amount = decimal(r["amount"]) * fx
        if r["type"] == "income":
            income += amount
            continue
        expense += amount
        categories[r["category"]] += amount
        subs[(r["category"], r["subcategory"])] += amount
        if r["subcategory"] in recurring_rigid:
            rigid += amount
        elif amount >= policy["large_item_threshold_cny"]:
            large.append(r | {"折合_CNY": money(amount)})
        elif r["subcategory"] in policy["rigid_subcategories"]:
            rigid += amount
        else:
            flexible += amount
    return {"月份": key, "笔数": count, "总收入_CNY": money(income), "总支出_CNY": money(expense),
            "净结余_CNY": money(income - expense), "储蓄率": (income-expense)/income if income and not missing else None,
            "刚性底座_CNY": money(rigid), "弹性消费_CNY": money(flexible), "大额专项支出": large,
            "缺汇率记录": missing}, categories, subs


def cashflow_review(store, month=None, today=None):
    today = today or date.today()
    first = iso_date((month or str(today)[:7]) + "-01")
    if first > today:
        raise FinanceError("复盘月份不能晚于当前月")
    through = str(min(today, first.replace(day=monthrange(first.year, first.month)[1])))
    _, _, _, market, positions = load_positions(store, through)
    entries = store.read("expenses")
    policy = store.config("cashflow_policy")
    snapshot = store.read("asset_snapshots")
    household = household_assets(store, snapshot, positions, market, through)
    summary, cats, subs = month_stats(entries, str(first)[:7], through, policy, market)
    previous = first
    baseline = []
    changes = []
    for i in range(3):
        previous = (previous - timedelta(days=1)).replace(day=1)
        stats, old, old_subs = month_stats(entries, str(previous)[:7], through, policy, market)
        baseline.append(stats)
        if i == 0 and stats["笔数"] and not stats["缺汇率记录"] and not summary["缺汇率记录"]:
            for current, prior in ((cats, old), (subs, old_subs)):
                for key in sorted(set(current) | set(prior)):
                    before, after = prior.get(key, ZERO), current.get(key, ZERO)
                    diff = after - before
                    if abs(diff) >= 100 and (not before or abs(diff/before) >= Decimal(".2")):
                        label = " / ".join(key) if isinstance(key, tuple) else key
                        changes.append({"分类": label, "差额_CNY": money(diff),
                                        "变化率": diff/before if before else None})
    valid = [m for m in baseline if m["笔数"] and not m["缺汇率记录"]]
    burn = (sum(m["刚性底座_CNY"] + m["弹性消费_CNY"] for m in valid) / len(valid)) if valid else None
    cash_rows = {}
    for r in sorted(snapshot, key=lambda r: (r["date"], r["id"])):
        if r["type"] in LIQUID_SNAPSHOT_TYPES and r["date"] <= through:
            cash_rows[r["account_id"], r["currency"], r["type"]] = r
    cash = ZERO
    cny_emergency_cash = ZERO
    missing_cash = []
    for r in cash_rows.values():
        fx = market.fx(r["currency"], through)
        if fx is None:
            missing_cash.append(r["id"])
        else:
            amt_cny = decimal(r["amount"]) * fx
            cash += amt_cny
            if r["currency"] == "CNY":
                cny_emergency_cash += amt_cny
    assets = {"现金与货基": cash, "宽基指数": ZERO, "个股": ZERO}
    missing_securities = []
    for row in holding_observations(store, positions, market, through):
        bucket = "宽基指数" if row["code"] in policy["broad_index_codes"] else "个股"
        if row["value_cny"] is None:
            missing_securities.append(row["code"])
        else:
            assets[bucket] += row["value_cny"]
    securities = assets["宽基指数"] + assets["个股"]
    total = cash + securities
    targets = {k: decimal(v) for k, v in policy["target_allocation"].items()}
    targets.setdefault("现金与货基", targets.get("现金货币", ZERO))
    targets.setdefault("个股", targets.get("个股权益", ZERO))
    targets.setdefault("宽基指数", ZERO)
    known_allocation = bool(total and cash_rows and not missing_cash and not missing_securities)
    weights = {k: v / total if known_allocation else None for k, v in assets.items()}
    allocation = {k: {"金额_CNY": money(v), "占可配置资产": weights[k], "目标": targets[k],
                      "偏离": weights[k] - targets[k] if known_allocation else None} for k, v in assets.items()}
    security_targets = targets["宽基指数"] + targets["个股"]
    security_mix = {}
    for k in ("宽基指数", "个股"):
        actual = assets[k] / securities if securities else None
        target = targets[k] / security_targets if security_targets else None
        security_mix[k] = {"实际": actual, "目标": target,
                           "偏离": actual - target if actual is not None and target is not None else None}
    months = policy["target_cash_buffer_months"]
    buffer = months * burn if burn is not None else None
    surplus = max(ZERO, summary["净结余_CNY"])
    route = {}
    if not surplus:
        reason = "本月暂无已登记正结余"
    elif missing_securities or missing_cash or summary["缺汇率记录"] or not cash_rows or not burn:
        reason = "需补齐现金快照、可估值持仓和常规月支出基线后测算"
    else:
        reserved = min(surplus, max(ZERO, buffer - cash))
        route = dict.fromkeys(assets, ZERO)
        route["现金与货基"] = reserved
        deficits = {k: max(ZERO, targets[k]*(total+surplus) - v - route[k]) for k, v in assets.items()}
        remaining = surplus - reserved
        deficit = sum(deficits.values())
        if remaining and deficit:
            for k in assets:
                route[k] += remaining * deficits[k] / deficit
        route = {k: money(v) for k, v in route.items()}
        route[max(route, key=route.get)] += surplus - sum(route.values())
        reason = "先补足安全垫，再按低于目标配置的金额比例分配"
    policies = store.read("insurance_policies")
    covers = {member: [r["product"] for r in policies if r["member"] == member and r["status"] == "生效"]
              for member in store.settings["insured_members"]}
    metrics = investment_metrics(store, through, household, [], ZERO, ZERO, market, snapshot, [])
    missing = sorted({r["currency"] for r in snapshot if r["date"] <= through
                      and market.fx(r["currency"], through) is None} | set(metrics["missingFx"]))
    buckets = {item["label"]: decimal(item["valueCny"]) for item in metrics["householdAllocation"]}
    for source, label in (("宽基指数", "宽基指数"), ("个股", "个股权益")):
        buckets[label] = buckets.get(label, ZERO) + assets[source]
    total = sum(buckets.values(), ZERO)
    lookthrough = {}
    if missing:
        route = {}
        reason = "缺汇率，无法测算：" + "、".join(missing)
        lookthrough = {"data_status": "insufficient_data", "reason": reason}
    elif total:
        lookthrough = {k: {"金额_CNY": money(v), "占比": str((v / total).quantize(Decimal("0.0001")))}
                       for k,v in buckets.items()} | {"可配置资产合计_CNY": money(total)}
    return summary | {
        "截至": through, "口径": "刚性与弹性按常规支出统计，大额专项单列；排行含全部支出。金额为已折算的登记额。",
        "一级分类排行": [{"分类": k, "支出_CNY": money(v)} for k,v in sorted(cats.items(), key=lambda p: (-p[1], p[0]))],
        "二级分类排行": [{"一级": k[0], "二级": k[1], "支出_CNY": money(v)}
                       for k,v in sorted(subs.items(), key=lambda p: (-p[1], p[0]))],
        "较前月显著变化": sorted(changes, key=lambda r: -abs(r["差额_CNY"])),
        "环比口径": "截至报告日累计额对前一整月；绝对变化至少100元且变化率至少20%，新增分类按金额判断",
        "近三月基线": {"月份": baseline[::-1], "有登记且汇率齐全月数": len(valid),
                   "月均常规支出_CNY": money(burn) if burn is not None else None},
        "全景家庭财务与资金路由": {
            "已核验净资产_CNY": money(household["verified_cny"]), "待核净资产_CNY": money(household["provisional_cny"]),
            "待核账户": [r for r in household["accounts"] if not r["verified"]], "净资产口径": household["coverage"],
            "已登记可用现金_CNY": money(cash) if cash_rows else None,
            "境内人民币可用现金_CNY": money(cny_emergency_cash) if cash_rows else None,
            "现金快照": list(cash_rows.values()),
            "现金缺汇率": missing_cash, "安全垫覆盖月数": cash/burn if burn and cash_rows and not missing_cash else None,
            "境内人民币安全垫覆盖月数": cny_emergency_cash/burn if burn and cash_rows and not missing_cash else None,
            "目标安全垫月数": months, "当前已登记生效保单": covers, "尚无有效保单记录": [k for k,v in covers.items() if not v],
            "证券市值内占比": security_mix, "证券占比口径": "以已取得报价和汇率的登记证券市值为分母",
            "配置对比": allocation, "含场外基金穿透配置": lookthrough,
            "进行中定投计划": policy.get("active_sip_plans", []),
            "缺估值证券": missing_securities, "净结余路由参考_CNY": route, "路由依据": reason,
        }}
