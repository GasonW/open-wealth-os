"""Historical exchange rates and dated offline market cache."""
import csv
import io
import json
import re
from bisect import bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .storage import MARKETS, FinanceError, decimal, iso_date, ticker

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXCHUS,DEXHKUS"
STOCK_SOURCE = "腾讯财经日收盘（不复权）"
BENCHMARKS = {
    "VT": ("VT", "USD", "全球股票"),
    "HSI": ("2800.HK", "HKD", "恒生指数"),
    "HSTECH": ("3032.HK", "HKD", "恒生科技"),
    "QQQ": ("QQQ", "USD", "纳指 100 (QQQ)"),
    "SPY": ("SPY", "USD", "标普 500 (SPY)"),
    "CSI300": ("510300.SS", "CNY", "沪深 300"),
}


def download(url, *, referer=None):
    headers = {"User-Agent": "Mozilla/5.0"}
    if referer:
        headers["Referer"] = referer
    with urlopen(Request(url, headers=headers), timeout=5) as response:
        return response.read()


def fred_rates(content, start=""):
    result = []
    for row in csv.DictReader(io.StringIO(content)):
        day = row.get("observation_date") or row["DATE"]
        usd, hkd = row["DEXCHUS"], row["DEXHKUS"]
        if day < start or usd in {"", "."}:
            continue
        result.append(dict(date=day, currency="USD", base_currency="CNY", rate=usd, source="FRED DEXCHUS"))
        if hkd not in {"", "."}:
            rate = decimal(usd) / decimal(hkd, positive=True)
            result.append(dict(date=day, currency="HKD", base_currency="CNY",
                               rate=str(rate.quantize(Decimal("0.0000000001"))),
                               source="FRED DEXCHUS / DEXHKUS"))
    return result


class MarketData:
    def __init__(self, rates, quotes):
        self.rates = defaultdict(list)
        self.quotes = defaultdict(list)
        for row in rates:
            iso_date(row["date"])
            if row["base_currency"] != "CNY":
                raise FinanceError("历史汇率的目标币种须为 CNY")
            self.rates[row["currency"]].append((row["date"], decimal(row["rate"], positive=True)))
        for row in quotes:
            iso_date(row["as_of_date"])
            self.quotes[row["market"], row["code"], row["currency"]].append(
                (row["as_of_date"], decimal(row["price"], positive=True), row["source"])
            )
        for series in (*self.rates.values(), *self.quotes.values()):
            series.sort()

    def fx(self, currency, day, target="CNY"):
        day = str(day)
        if currency == target:
            return Decimal(1)
        if target != "CNY":
            left, right = self.fx(currency, day), self.fx(target, day)
            return left / right if left is not None and right else None
        observed = self.fx_observation(currency, day)
        return observed[1] if observed else None

    def fx_observation(self, currency, day):
        if currency == "CNY":
            return day, Decimal(1)
        series = self.rates[currency]
        i = bisect_right(series, day, key=lambda row: row[0])
        return series[i-1] if i else None

    def price(self, key, day):
        series = self.quotes[key]
        i = bisect_right(series, day, key=lambda row: row[0])
        # A rounded workbook mark on Saturday/Sunday is not a new session.
        # Prefer the actual nearby close, without modifying the source rows.
        if i >= 2 and series[i-1][2] == "旧工作簿价格快照" and series[i-2][2] == STOCK_SOURCE:
            snapshot = date.fromisoformat(series[i-1][0])
            if snapshot.weekday() >= 5 and (snapshot - date.fromisoformat(series[i-2][0])).days <= 3:
                return series[i-2]
        return series[i-1] if i else None


def yahoo(asset):
    symbol = asset.get("yahoo_symbol")
    if not symbol:
        return None
    for host in ("query1", "query2"):
        try:
            raw = download(f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?range=5d&interval=1d")
            meta = json.loads(raw, parse_float=Decimal)["chart"]["result"][0]["meta"]
            if meta["currency"] != asset["currency"]:
                return None
            local = datetime.fromtimestamp(meta["regularMarketTime"], timezone.utc).astimezone(
                ZoneInfo(meta["exchangeTimezoneName"])
            )
            return dict(as_of_date=local.date().isoformat(), code=asset["code"], market=asset["market"],
                        currency=asset["currency"], price=str(decimal(meta["regularMarketPrice"], positive=True)),
                        source="Yahoo Finance")
        except (URLError, TimeoutError, OSError, KeyError, TypeError, IndexError, ValueError):
            continue
    return None


def yahoo_benchmark(benchmark_id, start=None, through=None):
    symbol, currency, _ = BENCHMARKS[benchmark_id]
    if start:
        through = through or date.today()
        begin = int(datetime.combine(start, time(), timezone.utc).timestamp()) - 86400
        end = int(datetime.combine(through + timedelta(days=1), time(), timezone.utc).timestamp())
        window = f"period1={begin}&period2={end}"
    else:
        window = "range=5d"
    for host in ("query1", "query2"):
        try:
            url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?{window}&interval=1d"
            result = json.loads(download(url), parse_float=Decimal)["chart"]["result"][0]
            meta = result["meta"]
            if meta["currency"] != currency:
                continue
            zone = ZoneInfo(meta["exchangeTimezoneName"])
            session_end = meta.get("currentTradingPeriod", {}).get("regular", {}).get("end")
            partial_day = (datetime.fromtimestamp(session_end, zone).date()
                           if session_end and meta["regularMarketTime"] < session_end else None)
            adjusted = result["indicators"]["adjclose"][0]["adjclose"]
            rows = []
            for stamp, price in zip(result["timestamp"], adjusted, strict=True):
                if price is None:
                    continue
                day = datetime.fromtimestamp(stamp, zone).date()
                if day == partial_day or (start and day < start) or (through and day > through):
                    continue
                rows.append(dict(date=day.isoformat(), benchmark_id=benchmark_id, symbol=symbol,
                                 currency=currency, adj_close=str(decimal(price, positive=True)),
                                 source="Yahoo Finance adjclose"))
            if rows:
                return sorted(rows, key=lambda row: row["date"])
        except (OSError, KeyError, TypeError, IndexError, ValueError):
            continue
    return []


def refresh_benchmarks(store):
    cached = defaultdict(dict)
    for row in store.read("benchmark_quotes"):
        cached[row["benchmark_id"]][row["date"]] = row

    from .opening import epoch
    initial, starts = epoch(store, date.today())
    first_days = [row["date"] for row in initial]
    first_days.extend(row["date"] for row in store.read("cashflows")
                      if row["type"] in {"DEPOSIT", "WITHDRAWAL"} and row["date"] > starts.get(row["account_id"], ""))
    first_days.extend(row["trade_date"] for row in store.read("trades")
                      if row["side"].startswith("TRANSFER") and row["trade_date"] > starts.get(row["account_id"], ""))

    def fetch(benchmark_id):
        anchors = cached.get(benchmark_id, {})
        dates = first_days + list(anchors)
        first = date.fromisoformat(min(dates)) if dates else None
        return benchmark_id, yahoo_benchmark(benchmark_id, first)

    updated, unavailable = [], []
    with ThreadPoolExecutor(max_workers=len(BENCHMARKS)) as pool:
        for benchmark_id, rows in pool.map(fetch, store.settings["benchmarks"]):
            anchors = cached[benchmark_id]
            fresh = {row["date"]: row for row in rows}
            # Yahoo can revise the whole adjusted series after a distribution.
            # Refresh the old anchors on the same basis before appending the latest close.
            if not fresh or not anchors.keys() <= fresh.keys():
                unavailable.append(benchmark_id)
                continue
            latest = max(fresh)
            cached[benchmark_id] = fresh
            updated.append(benchmark_id)
    if updated:
        store.write("benchmark_quotes", [
            row for day, benchmark_id, row in sorted(
                (day, benchmark_id, row)
                for benchmark_id, anchors in cached.items() for day, row in anchors.items()
            )
        ])
    return {"基准更新": updated, "基准沿用缓存或无可用报价": unavailable}


def sina_symbol(asset):
    code, market = asset["code"], asset["market"]
    if market == "港股":
        return "rt_hk" + code
    if market == "A股":
        return ("sh" if code.startswith(("5", "6", "9")) else "sz") + code
    return "gb_" + code.lower().replace(".", "$")


def sina_data(assets, raw):
    payload = dict(re.findall(r'var hq_str_([\w$]+)="([^"]*)"', raw.decode("gb18030")))
    quotes, rates = [], []
    for asset in assets:
        fields = payload.get(sina_symbol(asset), "").split(",")
        try:
            market = asset["market"]
            if market == "美股":
                price = fields[1]
                parts = fields[25].split()
                day = datetime.strptime(f"{parts[0]} {parts[1]} {fields[29]}", "%b %d %Y").date().isoformat()
            elif market == "港股":
                price, day = fields[6], fields[17].replace("/", "-")
            else:
                price, day = fields[3], fields[30]
            iso_date(day)
            positive = decimal(price, positive=True)
        except (ValueError, IndexError):
            continue
        quotes.append(dict(as_of_date=day, code=asset["code"], market=market, currency=asset["currency"],
                           price=str(positive), source="新浪财经"))
    for symbol,currency in (("fx_susdcny","USD"),("fx_shkdcny","HKD")):
        fields = payload.get(symbol, "").split(",")
        try:
            day = fields[17]
            iso_date(day)
            rate = decimal(fields[1], positive=True)
        except (ValueError, IndexError):
            continue
        rates.append(dict(date=day, currency=currency, base_currency="CNY", rate=str(rate), source="新浪财经"))
    return quotes,rates


def sina(assets):
    symbols = [sina_symbol(asset) for asset in assets] + ["fx_susdcny","fx_shkdcny"]
    try:
        return sina_data(assets, download("https://hq.sinajs.cn/list=" + quote(",".join(symbols), safe=",$"),
                                          referer="https://finance.sina.com.cn/"))
    except (URLError, TimeoutError, OSError, UnicodeError):
        return [],[]


def eastmoney_fund_nav(code):
    """Fetch latest confirmed NAV for a China public mutual fund from EastMoney."""
    fund_code = str(code).strip()
    if not fund_code:
        return None
    url = f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={quote(fund_code)}&pageIndex=1&pageSize=1"
    try:
        raw = download(url, referer="https://fundf10.eastmoney.com/")
        payload = json.loads(raw.decode("utf-8"))
        rows = (payload.get("Data") or {}).get("LSJZList") or []
        if not rows:
            return None
        row = rows[0]
        day = str(row.get("FSRQ") or "").strip()
        nav = str(row.get("DWJZ") or "").strip()
        iso_date(day)
        positive = decimal(nav, positive=True)
        return dict(
            as_of_date=day,
            code=fund_code,
            market="基金",
            currency="CNY",
            price=str(positive),
            source="东方财富基金净值",
        )
    except (URLError, TimeoutError, OSError, UnicodeError, KeyError, TypeError, IndexError, ValueError):
        return None


def sina_gold_spot(code="AU9999"):
    """Fetch Shanghai Gold Exchange spot price (CNY/gram) from Sina."""
    sym = "gds_" + str(code).strip().upper()
    try:
        raw = download(f"https://hq.sinajs.cn/list={quote(sym)}", referer="https://finance.sina.com.cn/")
        payload = dict(re.findall(r'var hq_str_([\w$]+)="([^"]*)"', raw.decode("gb18030", errors="replace")))
        fields = payload.get(sym, "").split(",")
        if len(fields) < 13:
            return None
        day = fields[12].strip()
        iso_date(day)
        price = decimal(fields[0].strip(), positive=True)
        return dict(
            as_of_date=day,
            code=str(code).strip().upper(),
            market="黄金",
            currency="CNY",
            price=str(price),
            source="新浪财经沪金99",
        )
    except (URLError, TimeoutError, OSError, UnicodeError, ValueError, IndexError):
        return None


def resolve_fund_portfolio_valuation(pf, market, through):
    """Resolve live NAV / gold spot valuation for a fund_portfolios entry, falling back to static snapshot."""
    cost_cny = decimal(pf.get("cost_cny", 0))
    val_cny = decimal(pf.get("value_cny", 0))
    pnl_cny = decimal(pf.get("cum_pnl_cny", 0))
    ret_pct = float(pf["return_pct"]) if pf.get("return_pct") not in (None, "") else None
    as_of = pf.get("as_of") or through
    note = pf.get("note", "")
    auto_mode = None
    latest_quote = None
    latest_quote_date = None

    if market is not None and pf.get("status") != "已清仓" and pf.get("valuation_mode", "unit_quote") == "unit_quote":
        fund_code = str(pf.get("fund_code") or "").strip()
        shares_raw = pf.get("shares")
        gold_grams_raw = pf.get("gold_grams")
        quote_code = str(pf.get("quote_code") or "AU9999").strip().upper()

        if gold_grams_raw not in (None, ""):
            q = market.price(("黄金", quote_code, pf.get("currency") or "CNY"), through)
            if q is not None:
                latest_quote_date, latest_quote, source = q
                if latest_quote_date >= (pf.get("as_of") or ""):
                    grams = decimal(gold_grams_raw, positive=True)
                    val_cny = (grams * latest_quote).quantize(Decimal("0.01"))
                    pnl_cny = (val_cny - cost_cny).quantize(Decimal("0.01"))
                    ret_pct = float((pnl_cny / cost_cny * 100).quantize(Decimal("0.01"))) if cost_cny > 0 else None
                    as_of = latest_quote_date
                    auto_mode = "auto_gold"
                    suffix = f"自动按 {latest_quote_date} {source} ¥{latest_quote}/克 重算"
                    note = f"{note}；{suffix}" if note else suffix
        elif fund_code:
            q = market.price(("基金", fund_code, pf.get("currency") or "CNY"), through)
            if q is not None:
                latest_quote_date, latest_quote, source = q
                if shares_raw not in (None, "") and latest_quote_date >= (pf.get("as_of") or ""):
                    units = decimal(shares_raw, positive=True)
                    val_cny = (units * latest_quote).quantize(Decimal("0.01"))
                    pnl_cny = (val_cny - cost_cny).quantize(Decimal("0.01"))
                    ret_pct = float((pnl_cny / cost_cny * 100).quantize(Decimal("0.01"))) if cost_cny > 0 else None
                    as_of = latest_quote_date
                    auto_mode = "auto_nav"
                    suffix = f"自动按 {latest_quote_date} 净值 {latest_quote} 重算"
                    note = f"{note}；{suffix}" if note else suffix
                elif latest_quote_date >= (pf.get("as_of") or ""):
                    suffix = f"最新净值 {latest_quote} ({latest_quote_date})"
                    note = f"{note}；{suffix}" if note else suffix

    return {
        "cost_cny": cost_cny,
        "value_cny": val_cny,
        "cum_pnl_cny": pnl_cny,
        "return_pct": ret_pct,
        "as_of": as_of,
        "note": note,
        "auto_mode": auto_mode,
        "latest_quote": latest_quote,
        "latest_quote_date": latest_quote_date,
    }


def refresh(store):
    rates = store.read("fx_rates")
    quotes = store.read("price_quotes")
    rate_index = {(r["date"], r["currency"]): r for r in rates}
    quote_index = {(r["as_of_date"], r["market"], r["code"]): r for r in quotes}
    try:
        fresh_rates = fred_rates(download(FRED).decode())
    except (URLError, TimeoutError, OSError, KeyError, ValueError):
        fresh_rates = []
    for row in fresh_rates:
        rate_index[row["date"], row["currency"]] = row
    assets = [asset.copy() for asset in store.assets.values() if asset.get("yahoo_symbol")]
    known = {(r["market"], r["code"]) for r in assets}
    securities = [(r["market"], r["code"]) for r in store.read("trades")]
    securities.extend((r["market"], r["code"]) for r in store.read("opening_balances")
                      if r["kind"] == "holding" and not r["superseded_by"])
    markets = {currency: market for market, currency in reversed(MARKETS.items())}
    for row in store.read("asset_snapshots"):
        if row["type"] == "holding" and row["currency"] in markets:
            market = row.get("market") or markets[row["currency"]]
            securities.append((market, ticker(row["code"], market)))
    for market, code in securities:
        if market in {"黄金", "基金"}:
            continue
        if (market, code) not in known:
            assets.append(dict(market=market, code=code, currency=MARKETS[market],
                               yahoo_symbol=yahoo_symbol(market, code)))
            known.add((market, code))
    sina_quotes, latest_fx = sina(assets)
    for row in latest_fx:
        rate_index.setdefault((row["date"],row["currency"]),row)
    sina_keys = {(row["market"],row["code"]) for row in sina_quotes}
    missing = [asset for asset in assets if (asset["market"],asset["code"]) not in sina_keys]
    with ThreadPoolExecutor(max_workers=10) as pool:
        fallback = list(filter(None,pool.map(yahoo,missing)))

    # Fetch public mutual fund NAVs and SGE gold spot price declared in the product ledger
    fund_codes = sorted({
        str(pf.get("fund_code") or "").strip()
        for pf in store.read("wealth_holdings")
        if pf.get("status") != "已清仓" and str(pf.get("fund_code") or "").strip()
    })
    fund_codes = sorted(set(fund_codes) | {c for m,c in securities if m == "基金"})
    gold_codes = sorted({
        str(pf.get("quote_code") or "AU9999").strip().upper()
        for pf in store.read("wealth_holdings")
        if pf.get("status") != "已清仓" and pf.get("gold_grams") not in (None, "")
    })
    gold_codes = sorted(set(gold_codes) | {c for m,c in securities if m == "黄金"})
    fund_quotes = []
    if fund_codes:
        with ThreadPoolExecutor(max_workers=min(8, len(fund_codes))) as pool:
            fund_quotes = list(filter(None, pool.map(eastmoney_fund_nav, fund_codes)))
    gold_quotes = [q for q in (sina_gold_spot(c) for c in gold_codes) if q]

    quotes = sina_quotes + fallback + fund_quotes + gold_quotes
    for row in quotes:
        quote_index[row["as_of_date"], row["market"], row["code"]] = row
    store.write("fx_rates", [rate_index[k] for k in sorted(rate_index)])
    store.write("price_quotes", [quote_index[k] for k in sorted(quote_index)])
    fetched_keys = {(row["market"],row["code"]) for row in quotes}
    return {"FRED观测数": len(fresh_rates), "新浪汇率": len(latest_fx), "成功报价": len(quotes),
            "基金净值更新": len(fund_quotes), "黄金现货更新": len(gold_quotes),
            "沿用缓存或无可用报价": [asset["code"] for asset in assets
                                  if (asset["market"],asset["code"]) not in fetched_keys]} | refresh_benchmarks(store)


def yahoo_symbol(market, code):
    if market == "港股":
        return (code[1:] if len(code) == 5 and code.startswith("0") else code) + ".HK"
    if market == "A股":
        return code + (".SS" if code.startswith(("6", "9")) else ".SZ")
    return code
