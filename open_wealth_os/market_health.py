"""Benchmark health. Only refresh writes. Local observations never replace quotes."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
from http.client import HTTPException
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit

from . import market_sources as sources
from .market import BENCHMARKS
from .market_calendar import HOLIDAYS, VENUES, expected_session, session
from .opening import epoch
from .storage import atomic_write, iso_date

WINDOW_DAYS = 45
STATE = "market-health.json"
ERRORS = (OSError, HTTPException, LookupError, TypeError, ValueError, ArithmeticError, AttributeError)


def _read(store):
    try:
        state = json.loads((store.state / STATE).read_text())
        if (state.get("version") == 1 and isinstance(state.get("checks"), dict)
                and all(isinstance(v, dict) for v in state["checks"].values())
                and isinstance(state.get("cooldown"), dict)
                and all(isinstance(v.get("until"), (float, int)) and isinstance(v.get("error"), str)
                        for v in state["cooldown"].values())):
            return state
    except (OSError, ValueError, AttributeError):
        pass
    return {"version": 1, "checks": {}, "cooldown": {}}


def _signature(rows):
    # Do not reuse a successful local check after a pull or manual correction.
    values = sorted((r["date"], r["adj_close"], r["symbol"], r["currency"]) for r in rows.values())
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def available_yahoo_hosts(store, now=None):
    """Share a benchmark HTTP cooldown with subsequent holdings and event requests."""
    stamp = (now or datetime.now().astimezone()).timestamp()
    blocked = _read(store)["cooldown"]
    return tuple(host for host in ("query1", "query2") if blocked.get(host, {}).get("until", 0) <= stamp)


def _cached(store, through):
    result = defaultdict(dict)
    for row in store.read("benchmark_quotes"):
        if not through or row["date"] <= str(through):
            result[row["benchmark_id"]][row["date"]] = row
    return result


def _attempt(source, cooldown, now, reader):
    pause = cooldown.get(source, {})
    if pause.get("until", 0) > now.timestamp():
        return None, pause["error"]
    cooldown.pop(source, None)
    try:
        data = reader()
        if not data[0]:
            return None, "无有效报价"
        return data, ""
    except HTTPError as exc:
        reason = f"HTTP {exc.code}"
        if exc.code in (403, 429, 501) and urlsplit(exc.url).hostname != "fundf10.eastmoney.com":
            delay = 3600
            retry = exc.headers.get("Retry-After", "") if exc.headers else ""
            if retry.isascii() and retry.isdigit() and len(retry) < 9:
                delay = max(delay, int(retry))
            retry_at = now + timedelta(seconds=delay)
            cooldown[source] = dict(error=reason, until=retry_at.timestamp())
        return None, reason
    except sources.SourceError as exc:
        return None, str(exc)
    except ERRORS as exc:
        return None, type(exc).__name__


def _primary(key, first, end, start, anchors, sessions, cooldown, now):
    errors = []
    for host in ("query1", "query2"):
        data, error = _attempt(host, cooldown, now,
                               lambda: sources.primary(key, first, end, host=host, check_since=start))
        if data:
            available = {str(d) for d in data[0]}
            missing = sorted((anchors.keys() | sessions) - available)
            if not missing:
                return data, ""
            error = f"缺 {len(missing)} 日报价（{'、'.join(missing[-3:])}）"
        errors.append(error)
    return None, " / ".join(dict.fromkeys(errors))


def _compare(primary, backup, start, end):
    left = tuple({d: v for d, v in part.items() if d >= start} for part in primary)
    try:
        report = sources.compare(left, backup)
    except ERRORS as exc:
        return {}, str(exc) if isinstance(exc, sources.SourceError) else type(exc).__name__
    if report["最后共同日"] != str(end) or report["仅主源有报价"] or report["仅备源有报价"]:
        return report, "两源报价日期不齐"
    return report, ""


def _secondary_fallback(key, first, end, anchors, sessions, extra, cooldown, now):
    """Automatically switch to the verified backup source when Yahoo fails or drops trading days."""
    if not extra:
        return None, ""
    raw_recent, dist_recent = extra
    if not (sessions <= {str(d) for d in raw_recent}):
        return None, ""
    symbol, ccy, _ = BENCHMARKS[key]
    if ccy == "CNY":
        full_data = extra
        if first < min(raw_recent):
            fetched, err = _attempt("tencent", cooldown, now,
                                    lambda: sources.secondary(key, first, end, recent=False))
            if not fetched or err:
                return None, ""
            full_data = fetched
        try:
            adj = sources.adjusted_series(full_data[0], full_data[1])
        except ERRORS:
            return None, ""
        if not (sessions <= {str(d) for d in adj}):
            return None, ""
        label = "腾讯财经+东方财富前复权"
        rows = {
            str(d): dict(date=str(d), benchmark_id=key, symbol=symbol, currency=ccy,
                         adj_close=str(price), source=label)
            for d, price in adj.items()
        }
        return rows, label

    # Non-CNY benchmarks require >= 2 overlapping cached anchor days aligned within 1 bp.
    try:
        cand = sources.adjusted_series(raw_recent, dist_recent)
    except ERRORS:
        return None, ""
    cached_by_date = {iso_date(d): Decimal(r["adj_close"]) for d, r in anchors.items()}
    common = sorted(cached_by_date.keys() & cand.keys())
    if len(common) < 2:
        return None, ""
    scale = cached_by_date[common[-1]] / cand[common[-1]]
    peak = max(abs(cand[d] * scale / cached_by_date[d] - 1) * 10000 for d in common)
    if peak > 1:
        return None, ""
    label = "腾讯财经备源自动补齐"
    merged = dict(anchors)
    for d, price in cand.items():
        day_str = str(d)
        if day_str not in merged:
            merged[day_str] = dict(date=day_str, benchmark_id=key, symbol=symbol, currency=ccy,
                                   adj_close=str(price * scale), source=label)
    if not (sessions <= merged.keys()):
        return None, ""
    return merged, label


def _check(key, first, anchors, calendar, state, now):
    symbol, ccy, _ = BENCHMARKS[key]
    venue = VENUES[ccy]
    end = expected_session(venue, now.date(), calendar, now)
    start = end - timedelta(days=WINDOW_DAYS - 1)
    first = min(first, start)
    prior = state["checks"].get(key, {})
    sessions = {str(end)}
    for i in range(WINDOW_DAYS):
        day = start + timedelta(days=i)
        if (venue, day.year) in HOLIDAYS and session(venue, day, calendar):
            sessions.add(str(day))
    waiting = state["cooldown"].get("tencent", {}).get("until", 0) > now.timestamp()
    if (prior.get("expected") == str(end) and prior.get("first") == str(first)
            and prior.get("signature") == _signature(anchors) and sessions <= anchors.keys()
            and (prior.get("verified") == str(end) or (waiting and not prior.get("primary_error")))
            and not prior.get("conflict")):
        return None, "复用"
    stamp = now.isoformat(timespec="seconds")
    info = dict(expected=str(end), first=str(first), checked_at=stamp,
                last_success=prior.get("last_success"), last_verified=prior.get("last_verified"),
                conflict=prior.get("conflict", ""), verified=None, start=str(start), fallback="")
    cooldown = state["cooldown"]
    main, failure = _primary(key, first, end, start, anchors, sessions, cooldown, now)
    extra, error = _attempt("tencent", cooldown, now, lambda: sources.secondary(key, start, end, recent=True))
    info.update(primary_error=failure, secondary_error=error,
                backup_date=str(max(extra[0])) if extra else None)
    if main and extra:
        report, error = _compare(main, extra, start, end)
        info.update(comparison=report, secondary_error=error)
        if report.get("分红差异日"):
            info["conflict"] = "分红差异 " + "、".join(report["分红差异日"])
        elif report.get("超过1bp天数"):
            info["conflict"] = f'{report["偏差最大日"]} 复权价偏差 {report["最大相对偏差_bp"]:.3f} bp'
        elif not error:
            info.update(conflict="", verified=str(end), last_verified=stamp)
    if error and "tencent" in cooldown:
        info["retry_at"] = datetime.fromtimestamp(cooldown["tencent"]["until"], now.tzinfo).isoformat(timespec="minutes")
    rows = None
    if main and not info["conflict"]:
        rows = {str(d): dict(date=str(d), benchmark_id=key, symbol=symbol, currency=ccy,
                             adj_close=str(price), source="Yahoo Finance adjclose") for d, price in main[0].items()}
        info["last_success"] = stamp
    elif not main and extra and not info["conflict"]:
        fallback_rows, fallback_label = _secondary_fallback(key, first, end, anchors, sessions, extra, cooldown, now)
        if fallback_rows:
            rows = fallback_rows
            info["fallback"] = fallback_label
            info["last_success"] = stamp
    info["signature"] = _signature(rows or anchors)
    state["checks"][key] = info
    return rows, "更新" if rows else "保留"


def refresh_benchmarks(store, *, now=None):
    now = now or datetime.now().astimezone()
    state = _read(store)
    cached = _cached(store, None)
    initial, starts = epoch(store, now.date())
    dates = [row["date"] for row in initial]
    dates.extend(row["date"] for row in store.read("cashflows")
                 if row["type"] in {"DEPOSIT", "WITHDRAWAL"} and row["date"] > starts.get(row["account_id"], ""))
    dates.extend(row["trade_date"] for row in store.read("trades")
                 if row["side"].startswith("TRANSFER") and row["trade_date"] > starts.get(row["account_id"], ""))
    results = {"更新": [], "保留": [], "复用": []}
    for key in dict.fromkeys(store.settings["benchmarks"]):
        first = iso_date(min(dates + list(cached[key]), default=str(now.date())))
        rows, outcome = _check(key, first, cached[key], store.market_calendar, state, now)
        if rows:
            cached[key] = rows
        results[outcome].append(key)
    if results["更新"]:
        store.write("benchmark_quotes", sorted((row for rows in cached.values() for row in rows.values()),
                                               key=lambda r: (r["date"], r["benchmark_id"])))
    atomic_write(store.state / STATE, json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return {"基准更新": results["更新"], "基准沿用缓存或无可用报价": results["保留"],
            "基准复用本地结果": results["复用"], "宽基行情": benchmark_health(store, now=now)}


def benchmark_health(store, through=None, *, now=None):
    """Pure as-of observation. Never use the current run's diagnostics for a past report."""
    now = now or datetime.now().astimezone()
    day = iso_date(str(through or now.date()))
    cached = _cached(store, day)
    state = _read(store) if day == now.date() else {"checks": {}, "cooldown": {}}
    result = {}
    for key in store.settings["benchmarks"]:
        venue = VENUES[BENCHMARKS[key][1]]
        expected = str(expected_session(venue, day, store.market_calendar, now))
        rows = cached[key]
        latest = max(rows, default=None)
        check = state["checks"].get(key, {})
        if check and check.get("signature") != _signature(rows):
            check = {}
        current = latest is not None and latest >= expected
        status = "缺失" if not latest else "已过期" if not current else "新鲜"
        conflict = check.get("conflict")
        problem = check.get("primary_error")
        reason = []
        if not current:
            reason.append(f"应到 {expected}")
        if problem:
            reason.append("Yahoo " + problem)
        if conflict:
            reason.append(conflict)
        fallback = check.get("fallback")
        if fallback:
            reason.append("已自动切换 " + fallback)
        if check.get("secondary_error"):
            reason.append("备源 " + check["secondary_error"])
        verified = current and check.get("verified") == expected and expected == latest
        if status == "新鲜" and reason:
            status = "待更新"
        label = ("差异待核" if conflict else "双源已核对" if verified else
                 "备源自动接管" if (current and fallback) else
                 "核对未完成" if reason else "未核对")
        summary = f'{key} 报价{"截至 " + latest if latest else "缺失"} · {label}'
        if reason:
            summary += " · " + "，".join(reason)
        result[key] = dict(latest_date=latest, expected=expected, status=status, verification=label,
                           usable=bool(current and not conflict), detail=summary,
                           **{k: v for k, v in check.items() if k not in {"signature", "first", "expected"}
                              and (k != "retry_at" or v > now.isoformat(timespec="minutes"))})
    return result
