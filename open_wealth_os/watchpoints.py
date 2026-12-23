"""Holding playbooks, priced positions and snapshot-only holdings."""
import json
from collections import defaultdict
from decimal import Decimal

from .events import Entitlements
from .storage import MARKETS, FinanceError, atomic_write, decimal, iso_date, ticker
from .trades import Position, load_positions

PLAYBOOKS = {"value_core": "价值底仓", "odds_swing": "赔率周期仓", "trend_momentum": "趋势波段仓",
             "legacy_cleanup": "历史遗留待清理", "unclassified": "待建档"}


def active_holdings(store, through):
    _, _, _, market, positions = load_positions(store, through)
    return holding_observations(store, positions, market, through)


def holding_observations(store, positions, market, through):
    holdings = Entitlements(store)
    grouped = defaultdict(Position)
    for (kind, code), accounts in holdings.accounts.items():
        for account in accounts:
            item = positions.get((account, kind, code, MARKETS[kind]))
            total = grouped[kind, code]
            if item and item.shares:
                total.shares += item.shares
                total.cost += item.cost
                total.missing_cost |= item.missing_cost
            else:
                shares, _, _ = holdings.shares(kind, code, account, through, True)
                if shares:
                    total.shares += shares
                    total.missing_cost = True
    result = []
    for (kind, code), pos in sorted(grouped.items()):
        if pos.shares <= 0:
            continue
        currency = MARKETS[kind]
        quote = market.price((kind, code, currency), through)
        price = quote[1] if quote else None
        fx = market.fx(currency, through)
        value = price * pos.shares if quote else None
        result.append(dict(market=kind, code=code, shares=pos.shares, price=price,
                           quote_date=quote[0] if quote else None,
                           value_cny=value * fx if value is not None and fx else None,
                           unrealized_pct=value / pos.cost - 1 if value is not None and pos.cost and not pos.missing_cost else None))
    return result


def infer_market(code):
    raw = str(code).strip()
    return ("A股" if len(raw) == 6 else "港股") if raw.isdigit() else "美股"


def watchpoint(store, code):
    try:
        code = ticker(code, infer_market(code))
    except FinanceError:
        return {"playbook": "unclassified"}
    return store.config("watchpoints")["holdings"].get(code, {"playbook": "unclassified"})


def list_watchpoints(store, through):
    saved = store.config("watchpoints")["holdings"]
    items = []
    for row in active_holdings(store, through):
        point = saved.get(row["code"], {"playbook": "unclassified"})
        items.append(row | point | {"策略": PLAYBOOKS[point["playbook"]]})
    return {"items": items, "进攻雷达池": list_radar(store, through)["items"]}


def list_radar(store, through):
    """List pre-buy high-asymmetry radar candidates with latest quotes & strike/catalyst status."""
    data = store.config("watchpoints")
    candidates = data.get("radar_candidates") or {}
    if not candidates:
        return {"items": []}
    _, _, _, market, _ = load_positions(store, through)
    today_dt = iso_date(through)
    items = []
    for raw_code, cfg in sorted(candidates.items()):
        kind = cfg.get("market") or infer_market(raw_code)
        code = ticker(raw_code, kind)
        currency = MARKETS[kind]
        quote = market.price((kind, code, currency), through)
        price = quote[1] if quote else None
        strike = decimal(cfg["strike_price"]) if cfg.get("strike_price") else None
        gap_pct = ((price / strike - Decimal("1")) if (price is not None and strike and strike > 0) else None)
        cat_days = None
        if cfg.get("catalyst_date"):
            cat_days = (iso_date(cfg["catalyst_date"]) - today_dt).days
        status = "观察中"
        if price is not None and strike is not None and price <= strike:
            status = "触及击球区"
        elif cat_days is not None and 0 <= cat_days <= 14:
            status = f"临近催化({cat_days}天)"
        items.append({
            "code": code,
            "market": kind,
            "currency": currency,
            "price": price,
            "quote_date": quote[0] if quote else None,
            "strike_price": cfg.get("strike_price", ""),
            "距击球价": f"{(gap_pct * Decimal('100')):.1f}%" if gap_pct is not None else "-",
            "target_forward_pe": cfg.get("target_forward_pe", ""),
            "catalyst_date": cfg.get("catalyst_date", ""),
            "kpi_checkpoint": cfg.get("kpi_checkpoint", ""),
            **({"employer_correlation": cfg.get("employer_correlation", "unknown")}
               if store.settings.get("employer", {}).get("name") else {}),
            "thesis": cfg.get("thesis", ""),
            "note": cfg.get("note", ""),
            "状态": status,
        })
    return {"items": items}


def set_radar(store, args, today):
    kind = args.market or infer_market(args.ticker)
    code = ticker(args.ticker, kind)
    data = store.config("watchpoints")
    radar = data.setdefault("radar_candidates", {})
    item = dict(
        market=kind,
        strike_price="",
        target_forward_pe="",
        catalyst_date="",
        kpi_checkpoint="",
        employer_correlation="low",
        thesis="",
        note="",
    )
    item.update(radar.get(code, {}))
    item["updated_at"] = str(today)
    if getattr(args, "strike_price", None) is not None:
        item["strike_price"] = format(decimal(args.strike_price, positive=True), "f") if args.strike_price else ""
    if getattr(args, "target_pe", None) is not None:
        item["target_forward_pe"] = str(args.target_pe).strip()
    if getattr(args, "catalyst_date", None) is not None:
        item["catalyst_date"] = str(iso_date(args.catalyst_date)) if args.catalyst_date else ""
    for src, dst in (("kpi", "kpi_checkpoint"), ("thesis", "thesis"), ("employer_corr", "employer_correlation"), ("note", "note")):
        val = getattr(args, src, None)
        if val is not None:
            item[dst] = val
    radar[code] = item
    atomic_write(store.root / "config/watchpoints.json", json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return {"code": code, **item}


def set_watchpoint(store, args, today):
    kind = args.market or infer_market(args.ticker)
    code = ticker(args.ticker, kind)
    data = store.config("watchpoints")
    point = dict(market=kind, role="", pillars=[], falsifiers=[], add_price="", trim_price="", stop_price="",
                 deadline="", valuation_anchor="", note="")
    point.update(data["holdings"].get(code, {}))
    point.update(playbook=args.playbook, updated_at=str(today))
    for key, value in dict(role=args.role, pillars=args.pillar, falsifiers=args.falsifier, valuation_anchor=args.anchor,
                           note=args.note, add_price=args.add_price, trim_price=args.trim_price, stop_price=args.stop_price,
                           deadline=getattr(args, "deadline", None)).items():
        if value is not None:
            if key.endswith("_price"):
                point[key] = format(decimal(value, positive=True), "f")
            elif key == "deadline":
                point[key] = str(iso_date(value)) if value else ""
            else:
                point[key] = value
    if point["trim_price"] and any(point[k] and Decimal(point[k]) >= Decimal(point["trim_price"])
                                   for k in ("add_price", "stop_price")):
        raise FinanceError("减仓价须高于加仓价和止损价")
    data["holdings"][code] = point
    atomic_write(store.root / "config/watchpoints.json", json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return {"code": code, **point}
