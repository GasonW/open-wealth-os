"""Compare current observations with the last acknowledged checkpoint."""
import json
from datetime import datetime
from decimal import Decimal

from .events import PENDING, event_view
from .freshness import FRESHNESS_CATEGORY, freshness_report
from .i18n import normalize_plan_status
from .plans import inventory
from .reconcile_audit import audit_messages, reconcile_audit
from .reconcile_gaps import GAP_CATEGORY, gap_alerts
from .storage import MARKETS, atomic_write
from .trades import load_positions
from .watchpoints import holding_observations, list_radar
from .weekly_curve import weekly_household_series

STATE = "ledger/.pulse_state.json"


def pulse(store, today, ack=False):
    path = store.root / STATE
    state = json.loads(path.read_text()) if path.exists() else {}
    seen = set(state.get("seen_events", []))
    pending = [r for r in event_view(store, store.read("corporate_events"), str(today)) if r["status"] in PENDING]
    daily = [{"类别": "公司行动", "代码": r["code"], "事件": r["id"], "状态": r["status"]}
             for r in pending if r["id"] not in seen]
    weekly = []
    prices = {}
    quote_dates = {}
    bands = set()
    previous = set(state.get("bands", []))
    trades, actions, flows, market, positions = load_positions(store, str(today))
    snapshots = store.read("asset_snapshots")
    audit = reconcile_audit(trades, flows, snapshots, market, str(today), store=store, actions=actions)
    for issue in audit["异常项"]["统一审计"]:
        band = f'audit:{issue["code"]}:{issue["message"]}'
        bands.add(band)
        if band not in previous:
            daily.append({"类别": "统一审计", "优先级": issue["severity"], "审计项": issue["code"],
                          "说明": issue["message"]})
    weekly.extend({"类别": "合规与对账待办", "说明": message} for message in audit_messages(store, audit, trades))
    freshness = freshness_report(
        store, snapshots, store.read("sources_manifest"), positions, market,
        store.read("insurance_policies"), store.read("expenses"), today,
    )
    urgent_details = set()
    for item in freshness.get("urgent_items", ()):
        band = f'freshness:{item["target"]}:{item["status"]}:{item.get("latest_date") or ""}'
        if item["category"] == "宽基行情":
            band += ":" + freshness["benchmarks"][item["target"]]["verification"]
        bands.add(band)
        urgent_details.add(item["detail"])
        if band not in previous:
            daily.append({
                "类别": FRESHNESS_CATEGORY,
                "优先级": "紧急" if item["status"] == "已过期" else "关注",
                "目标": item["target"],
                "状态": item["status"],
                "说明": item["detail"],
            })
    weekly.extend(
        {"类别": FRESHNESS_CATEGORY, "说明": message}
        for message in freshness["alerts"] if message not in urgent_details
    )
    iso_year, iso_week, _ = today.isocalendar()
    week_tag = f"{iso_year}-W{iso_week:02d}"
    gap_info = gap_alerts(store, flows, snapshots, market, str(today))
    urgent_gap_ids = set()
    for item in gap_info["urgent_items"]:
        urgent_gap_ids.add(item["id"])
        # Re-remind weekly for unresolved overdue/double-count gaps so they never silently vanish.
        band = f'gap:{item["id"]}:{week_tag}'
        bands.add(band)
        if band not in previous:
            daily.append({
                "类别": GAP_CATEGORY,
                "优先级": "紧急",
                "目标": item["id"],
                "说明": item["detail"],
            })
        weekly.append({"类别": GAP_CATEGORY, "目标": item["id"], "说明": item["detail"]})
    for item in gap_info["open_items"]:
        if item["id"] not in urgent_gap_ids:
            weekly.append({"类别": GAP_CATEGORY, "目标": item["id"], "说明": item["detail"]})

    curve = weekly_household_series(
        store, str(today), trades=trades, actions=actions, flows=flows, snapshots=snapshots, market=market
    )
    recent_anom = curve.get("recentAnomaly")
    if recent_anom:
        band = f'weekly_anomaly:{recent_anom["week"]}:{recent_anom["date"]}'
        bands.add(band)
        anom_msg = f'{recent_anom["week"]}（{recent_anom["date"]}）{recent_anom["anomalyNote"]}'
        if band not in previous:
            daily.append({"类别": "资产周度异动", "优先级": "紧急", "周次": recent_anom["week"], "说明": anom_msg})
        weekly.append({"类别": "资产周度异动", "周次": recent_anom["week"], "说明": anom_msg})
    holdings = holding_observations(store, positions, market, str(today))
    total = sum(r["value_cny"] or 0 for r in holdings)
    policy = store.config("cashflow_policy")
    points = store.config("watchpoints")["holdings"]
    for row in holdings:
        code, price = row["code"], row["price"]
        if price is None:
            continue
        key = row["market"] + ":" + code
        prices[key] = str(price)
        quote_dates[key] = row["quote_date"]
        point = points.get(code, {})
        baseline = state.get("prices", {}).get(key)
        if baseline:
            change = price / Decimal(baseline) - 1
            if abs(change) >= Decimal("0.08"):
                daily.append({"类别": "价格变动", "代码": code, "较确认价变动": change, "现价": price})
        for field, label in (("stop_price", "止损"), ("trim_price", "减仓"), ("add_price", "加仓")):
            if not point.get(field):
                continue
            threshold = Decimal(point[field])
            if (price >= threshold if field == "trim_price" else price <= threshold):
                band = f"{key}:{field}:{threshold.normalize()}"
                bands.add(band)
                last_ack = state.get("quote_dates", {}).get(key)
                history = market.quotes[(row["market"], code, MARKETS[row["market"]])]
                recovered = last_ack and any(
                    (p < threshold if field == "trim_price" else p > threshold)
                    for day, p, _ in history if last_ack < day < row["quote_date"]
                )
                if band not in previous or recovered:
                    daily.append({"类别": label, "代码": code, "现价": price, "阈值": threshold,
                                  "优先级": "紧急" if field == "stop_price" and point["playbook"] == "trend_momentum" else "关注"})
        if point.get("deadline") and str(today) >= point["deadline"]:
            band = f"{key}:deadline:{point['deadline']}"
            bands.add(band)
            if band not in previous:
                daily.append({"类别": "观察到期", "代码": code, "到期日": point["deadline"], "现价": price, "优先级": "紧急"})
        loss = row["unrealized_pct"]
        if loss is not None and loss <= Decimal("-0.25"):
            band = f"{key}:loss:{int(abs(loss) / Decimal('0.25'))}"
            bands.add(band)
            if band not in previous:
                weekly.append({"类别": "持仓浮亏", "代码": code, "浮动损益率": loss})
        value = row["value_cny"]
        if code not in policy["broad_index_codes"] and total and value and value / total >= Decimal("0.25"):
            weekly.append({"类别": "集中度", "代码": code, "占已估值证券": value / total})
    for ident, (file, fields, _) in sorted(inventory(store).items()):
        if normalize_plan_status(fields.get("status")) == "draft":
            days = (today - datetime.fromtimestamp(file.stat().st_mtime).date()).days
            if days >= 7:
                weekly.append({"类别": "草稿待复核", "决策卡": ident, "未更新天数": days})
    for cand in list_radar(store, str(today))["items"]:
        if cand["状态"] == "触及击球区":
            band = f"radar:{cand['market']}:{cand['code']}:strike:{cand['strike_price']}"
            bands.add(band)
            if band not in previous:
                daily.append({
                    "类别": "高赔率进攻雷达",
                    "优先级": "关注",
                    "代码": cand["code"],
                    "现价": cand["price"],
                    "击球价": Decimal(cand["strike_price"]),
                    "说明": f"{cand['code']} 现价 {cand['price']} 已跌入击球区（≤{cand['strike_price']}），可启动深度研究与红队评估",
                })
        elif cand["状态"].startswith("临近催化"):
            band = f"radar:{cand['market']}:{cand['code']}:catalyst:{cand['catalyst_date']}"
            bands.add(band)
            if band not in previous:
                weekly.append({
                    "类别": "高赔率进攻雷达",
                    "代码": cand["code"],
                    "催化日期": cand["catalyst_date"],
                    "说明": f"{cand['code']} {cand['状态']} · 检验指标：{cand['kpi_checkpoint'][:50]}",
                })
    if ack:
        seen.update(r["id"] for r in pending)
        current = dict(
            prices=prices,
            quote_dates=quote_dates,
            bands=sorted(bands),
            seen_events=sorted(seen),
            last_weekly_digest_week=state.get("last_weekly_digest_week", ""),
        )
        atomic_write(path, json.dumps(current, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return {
        "需要主动提醒": bool(daily),
        "触发信号": daily,
        "周度跟进": weekly,
        "待核销分红与公司行动": pending,
        "口径待补录": gap_info["open_items"],
        "跨户大额入金风险": gap_info["auto_deposit_risks"],
        "周度资产趋势": curve.get("latest"),
    }
