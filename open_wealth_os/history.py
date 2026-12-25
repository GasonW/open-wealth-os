"""Append-only historical closing prices for positions with recorded quantities."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
import json
import re
import time
from urllib.parse import urlencode

from .accounts import included
from .market import STOCK_SOURCE, download
from .opening import epoch
from .storage import FinanceError, MARKETS, atomic_write, decimal, iso_date, ticker
from .trades import load_positions, merged_positions


def _symbol(market, code):
    if market == "港股":
        return "hk" + code
    if market == "A股":
        if code.startswith(("5", "6", "900")):
            return "sh" + code
        if code.startswith(("0", "1", "2", "3")):
            return "sz" + code
        raise FinanceError("暂不支持此交易所")
    if market != "美股":
        raise FinanceError("暂不支持此市场")
    # US exchange suffixes are part of the history key. Verify the returned
    # ticker instead of guessing a venue or falling back to a different listing.
    raw = download("https://qt.gtimg.cn/q=us" + code)
    symbol = raw.split(b"~")[2].decode("ascii")
    if not re.fullmatch(re.escape(code) + r"\.[A-Z]+", symbol):
        raise FinanceError("证券代码不匹配")
    return "us" + symbol


def _stock_closes(symbol, start, end, cache):
    for year in range(start.year, end.year+1):
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
               f"{symbol},day,{year}-01-01,{year}-12-31,400,")
        path = cache / f"{symbol}-{year}.json"
        # Reuse closed years and today's in-progress year across preview/apply.
        saved = date.fromtimestamp(path.stat().st_mtime) if path.is_file() else None
        cached = saved and (saved.year > year or saved == date.today())
        if not cached:
            time.sleep(0.5)
        raw = path.read_bytes() if cached else download(url)
        obj = json.loads(raw)
        if not isinstance(obj, dict) or obj.get("code") != 0:
            raise FinanceError("日行情不可用")
        # Never substitute qfqday/hfqday. Splits and dividends are in the ledger.
        bars = obj["data"][symbol]["day"]
        if not bars:
            raise FinanceError(f"{year} 无日线")
        for bar in bars:
            day = iso_date(bar[0])
            if not start <= day <= end:
                continue
            close, high, low = (decimal(v, positive=True) for v in bar[2:5])
            if day.year != year or not low <= close <= high:
                raise FinanceError("日期或收盘价超出范围")
            yield day, close, STOCK_SOURCE
        if not cached:
            atomic_write(path, raw)


def _fund_closes(code, start, end):
    if not re.fullmatch(r"\d{6}", code):
        raise FinanceError("不支持的基金代码")
    page = 1
    while True:
        query = urlencode(dict(fundCode=code, pageIndex=page, pageSize=30,
                               startDate=start.isoformat(), endDate=end.isoformat()))
        raw = download("https://api.fund.eastmoney.com/f10/lsjz?" + query, referer="https://fundf10.eastmoney.com/")
        obj = json.loads(raw)
        rows = obj["Data"]["LSJZList"]
        for row in rows:
            yield iso_date(row["FSRQ"]), decimal(row["DWJZ"], positive=True), "东方财富基金单位净值"
        if not rows or page * 30 >= int(obj["TotalCount"]):
            return
        page += 1


def _gold_closes(code, start, end):
    if code != "AU9999":
        raise FinanceError("未配置黄金历史合约")
    obj = json.loads(download("https://www.sge.com.cn/graph/Dailyhq?instid=Au99.99"), parse_float=str)
    for day, _, close, low, high in obj["time"]:
        if not start <= iso_date(day) <= end:
            continue
        value = decimal(close, positive=True)
        if not decimal(low) <= value <= decimal(high):
            raise FinanceError("黄金行情异常")
        yield iso_date(day), value, "上海黄金交易所 Au99.99 收盘"


def _windows(store, start, end):
    days = defaultdict(list)
    initial, epochs = epoch(store, end.isoformat())
    trades, _, _, _, positions = load_positions(store, end.isoformat())
    for row in initial:
        if row["kind"] == "holding" and included(store, row["account_id"]):
            days[row["market"], row["code"], row["currency"]].append(iso_date(row["date"]))
    for row in trades:
        acct = row["account_id"]
        if (acct != "UNASSIGNED" and included(store, acct)
                and epochs.get(acct, "") < row["trade_date"] <= end.isoformat()):
            days[row["market"], row["code"], row["currency"]].append(iso_date(row["trade_date"]))
    active = {k: p for k, p in positions.items() if included(store, k[0])}
    for key, pos in merged_positions(active).items():
        if pos.shares > 0:
            days[key].append(end)
    for row in store.read("wealth_holdings"):
        if (row["valuation_mode"] != "unit_quote" or not row["as_of"] or row["status"] == "已清仓"
                or not included(store, row["account_id"]) or row["as_of"] > end.isoformat()):
            continue
        if row["gold_grams"]:
            key = "黄金", row["quote_code"] or "AU9999", row["currency"] or "CNY"
        elif row["shares"]:
            key = "基金", row["fund_code"] or row["quote_code"], row["currency"] or "CNY"
        else:
            continue
        days[key].extend([iso_date(row["as_of"]), end])
    return [(k, max(start, min(ds)), max(ds)) for k, ds in sorted(days.items()) if max(ds) >= start]


def _get_window(job, cache):
    (market, code, currency), start, end = job
    out = {}
    try:
        if ticker(code, market) != code or MARKETS[market] != currency:
            raise FinanceError("市场或币种不匹配")
        if market == "黄金":
            prices = _gold_closes(code, start, end)
        elif market == "基金":
            prices = _fund_closes(code, start, end)
        else:
            prices = _stock_closes(_symbol(market, code), start, end, cache)
        for day, value, source in prices:
            if not start <= day <= end:
                continue
            key = day.isoformat(), market, code
            if key in out and decimal(out[key]["price"]) != value:
                raise FinanceError("行情源同日冲突")
            out[key] = dict(as_of_date=key[0], code=code, market=market, currency=currency,
                            price=str(value), source=source)
        if not out:
            raise FinanceError("区间无行情")
        return out, None
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return {}, f"{market} {code} · {exc if isinstance(exc, FinanceError) else type(exc).__name__}"


def backfill(store, *, start=None, through=None, apply=False):
    """Download only public symbol data. Never mutate existing rows or invent missing days."""
    today = date.today()
    end = through or today - timedelta(days=today.weekday()+1)
    start = start or date.min
    if start > end or end >= today:
        raise FinanceError("请选择已结束的历史区间")
    jobs = _windows(store, start, end)
    pending, errors = {}, []
    for job in jobs:
        entries, error = _get_window(job, store.state / "market-history")
        if error:
            errors.append(error)
        pending.update(entries)
    existing = store.read("price_quotes")
    retained = differences = 0
    for row in existing:
        key = row["as_of_date"], row["market"], row["code"]
        new = pending.pop(key, None)
        if new:
            retained += 1
            if decimal(row["price"]) != decimal(new["price"]):
                differences += 1
    if apply and pending and not errors:
        with store.transaction("price_quotes"):
            if store.read("price_quotes") != existing:
                raise FinanceError("行情已变化，请重新预览")
            store.write("price_quotes", existing + [pending[k] for k in sorted(pending)])
    return {"模式": "写入" if apply else "预览", "截至": end.isoformat(), "标的数": len(jobs),
            "新增行情": dict(Counter(k[1] for k in pending)), "待新增": len(pending),
            "已保留同日行情": retained, "其中价格不同": differences, "失败": errors,
            "实际写入": len(pending) if apply and not errors else 0,
            "status": "blocked" if errors else "ok"}
