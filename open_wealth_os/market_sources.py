#!/usr/bin/env python3
"""Read-only benchmark comparison. No workspace, account, cache or proxy settings."""
import argparse
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from http.client import HTTPException
import json
import re
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import market
from .storage import decimal, iso_date


SYMBOLS = {"SPY": "usSPY.AM", "QQQ": "usQQQ.OQ", "VT": "usVT.AM",
           "CSI300": "sh510300", "HSI": "hk02800", "HSTECH": "hk03032"}


class SourceError(ValueError):
    """A fixed diagnostic safe to display without including remote payloads."""


def primary(key, start, end, *, host="query1", check_since=None):
    symbol, ccy, _ = market.BENCHMARKS[key]
    begin = int(datetime.combine(start - timedelta(days=1), time(), timezone.utc).timestamp())
    stop = int(datetime.combine(end + timedelta(days=1), time(), timezone.utc).timestamp())
    url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?"
           f"period1={begin}&period2={stop}&interval=1d&events=div,split")
    chart = json.loads(market.download(url), parse_float=Decimal)["chart"]["result"][0]
    meta = chart["meta"]
    if meta["currency"] != ccy or meta["symbol"] != symbol:
        raise SourceError("代码或币种不符")
    zone = ZoneInfo(meta["exchangeTimezoneName"])

    def local(ts):
        return datetime.fromtimestamp(ts, zone).date()

    prices = {}
    session_end = meta.get("currentTradingPeriod", {}).get("regular", {}).get("end")
    if session_end and start <= local(session_end) <= end and meta["regularMarketTime"] < session_end:
        raise SourceError("区间包含尚未收盘的交易日")
    values = chart["indicators"]["adjclose"][0]["adjclose"]
    for stamp, price in zip(chart["timestamp"], values, strict=True):
        day = local(stamp)
        if start <= day <= end and price is not None:
            if day in prices:
                raise SourceError("重复日线")
            prices[day] = decimal(price, positive=True)
    events = chart.get("events", {})
    if any((check_since or start) <= local(r["date"]) <= end for r in events.get("splits", {}).values()):
        raise SourceError("拆并股需单独核对")
    dividends = {}
    for event in events.get("dividends", {}).values():
        day = local(event["date"])
        if start <= day <= end:
            if day in dividends:
                raise SourceError("同日多次派息需单独核对")
            dividends[day] = decimal(event["amount"], positive=True)
    return prices, dividends


def fund_distributions():
    raw = market.download("https://fundf10.eastmoney.com/fhsp_510300.html",
                          referer="https://fundf10.eastmoney.com/").decode("utf-8")
    if "除息日" not in raw or "每10份分红" not in raw:
        raise SourceError("未找到基金分红表")
    data = re.findall(r"<td>(\d{4}-\d\d-\d\d)</td><td>每10份派现金([0-9.]+)元</td>", raw)
    if not data or len(data) != raw.count("每10份派现金") or len(dict(data)) != len(data):
        raise SourceError("基金分红格式异常或除息日重复")
    return {iso_date(day): decimal(cash, positive=True) / 10 for day, cash in data}


def secondary(key, start, end, *, recent=False):
    symbol = SYMBOLS[key]
    prices, dividends = {}, {}
    windows = [(start, end)] if recent else [
        (date(year, 1, 1), date(year, 12, 31)) for year in range(start.year, end.year + 1)
    ]
    for first, last in windows:
        sleep(0.5)
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
               f"{symbol},day,{first},{last},400,")
        data = json.loads(market.download(url), parse_float=Decimal)
        if data.get("code") != 0 or not data["data"][symbol]["day"]:
            raise SourceError("缺少未复权日线")
        for bar in data["data"][symbol]["day"]:
            day = iso_date(bar[0])
            if not start <= day <= end:
                continue
            close, high, low = (decimal(n, positive=True) for n in bar[2:5])
            if day in prices or not low <= close <= high:
                raise SourceError("日线重复或价格越界")
            prices[day] = close
            if len(bar) < 7 or not bar[6]:
                continue
            event = bar[6]
            if event.get("hgcgContent"):
                raise SourceError("股本变动需单独核对")
            text = event.get("FHcontent")
            if not text or key == "CSI300":
                continue
            suffix = "美元" if symbol.startswith("us") else "港元"
            match = re.fullmatch(r"(?:每股分配|中期息|末期息)([0-9.]+)" + suffix, text)
            if not match or iso_date(event["cqr"]) != day:
                raise SourceError("派息格式或除息日需单独核对")
            dividends[day] = decimal(match[1], positive=True)
    if key == "CSI300":
        dividends = {day: amount for day, amount in fund_distributions().items() if start <= day <= end}
    return prices, dividends


def adjusted_series(raw, dist):
    """Build a backward-adjusted close series normalized to the latest raw close."""
    if not raw:
        raise SourceError("区间内无有效报价")
    if dist.keys() - raw.keys():
        raise SourceError("备源缺除息日收盘价")
    days = sorted(raw)
    candidate, factor = {}, Decimal(1)
    for i in reversed(range(len(days))):
        day = days[i]
        candidate[day] = raw[day] * factor
        if i and day in dist:
            previous = raw[days[i - 1]]
            if dist[day] >= previous:
                raise SourceError("派息金额超过或等于前收盘价")
            factor *= 1 - dist[day] / previous
    return candidate


def compare(primary_data, secondary_data):
    adjusted, pay = primary_data
    raw, dist = secondary_data
    common = sorted(adjusted.keys() & raw.keys())
    if len(common) < 2:
        raise SourceError("共同报价日不足两天")
    # Undo the impact of later cash payouts on earlier daily prices. Compare
    # returns at a common endpoint, so post-window adjustments cancel out.
    candidate = adjusted_series(raw, dist)
    scale = adjusted[common[-1]] / candidate[common[-1]]
    diffs = [(abs(candidate[d] * scale / adjusted[d] - 1) * 10000, d) for d in common]
    peak, day = max(diffs)
    events = sorted(d for d in pay.keys() | dist.keys() if pay.get(d) != dist.get(d))
    return {"共同交易日": len(common), "最后共同日": str(common[-1]),
            "最大相对偏差_bp": float(round(peak, 6)), "偏差最大日": str(day),
            "超过1bp天数": sum(e > 1 for e, _ in diffs),
            "分红差异日": list(map(str, events)),
            "仅主源有报价": list(map(str, sorted(adjusted.keys() - raw.keys()))),
            "仅备源有报价": list(map(str, sorted(raw.keys() - adjusted.keys())))}


def inspect(key, start, end, blocked=None):
    result, data = {}, []
    for label, read in (("主源", primary), ("备源", secondary)):
        if blocked and label in blocked:
            result[label] = {"跳过": f"本轮已收到 HTTP {blocked[label]}"}
            continue
        try:
            prices, payouts = read(key, start, end)
            if not prices:
                raise SourceError("区间内无有效报价")
            result[label] = {"报价数": len(prices), "最后报价日": str(max(prices)), "分红数": len(payouts)}
            data.append((prices, payouts))
        except HTTPError as exc:
            result[label] = {"失败": f"HTTP {exc.code}"}
            if (blocked is not None and exc.code in {403, 429, 501}
                    and urlsplit(exc.url).hostname in {"query1.finance.yahoo.com", "web.ifzq.gtimg.cn"}):
                blocked[label] = exc.code
        except SourceError as exc:
            result[label] = {"失败": str(exc)}
        except (OSError, HTTPException, LookupError, TypeError, ValueError, ArithmeticError, AttributeError) as exc:
            result[label] = {"失败": type(exc).__name__}
    if len(data) == 2:
        try:
            result.update(compare(*data))
        except SourceError as exc:
            result["无法比较"] = str(exc)
    return result


def main():
    yesterday = date.today() - timedelta(days=1)
    parser = argparse.ArgumentParser(description="仅对照公开 ETF 历史行情与现金分红，不读取或写入个人工作区")
    parser.add_argument("--start", type=iso_date, default=date(yesterday.year - 4, 1, 1))
    parser.add_argument("--through", type=iso_date, default=yesterday)
    parser.add_argument("--benchmarks", nargs="+", choices=SYMBOLS, default=list(SYMBOLS))
    args = parser.parse_args()
    if not args.start < args.through <= yesterday:
        parser.error("请指定已结束的历史区间")
    blocked = {}
    results = {key: inspect(key, args.start, args.through, blocked) for key in dict.fromkeys(args.benchmarks)}
    print(json.dumps({"起始": str(args.start), "截至": str(args.through), "对照": results},
                     ensure_ascii=False, indent=2))
    return int(any("共同交易日" not in r for r in results.values()))
