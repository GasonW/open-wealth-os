"""Account-level corporate action entitlements and statement reconciliation."""
import hashlib
import json
import subprocess
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from . import market
from .i18n import normalize_account
from .storage import MARKETS, FinanceError, atomic_write, complete, decimal, iso_date, ticker
from .trades import ZERO

PENDING = {"announced", "ex_pending_statement"}
LABELS = {"announced": "已公告待除息", "ex_pending_statement": "已除息待核销", "reconciled": "已核销入账"}
SNAPSHOT = "按快照持仓估算"
LONG = "持股满1年免红利税"
SHORT = "A股红利税按卖出时持股期限阶梯计征"
US = "预估扣10%美股预扣税，待结单核销"
HK = "待结单核销代收股息费/预扣税"
CENT = Decimal("0.01")


class Entitlements:
    def __init__(self, store):
        self.accounts = defaultdict(set)
        self.trades = defaultdict(list)
        self.splits = defaultdict(list)
        self.snapshots = defaultdict(list)
        from .opening import epoch
        initial, self.starts = epoch(store, "9999-12-31")
        self.openings = defaultdict(list)
        for row in initial:
            if row["kind"] == "holding":
                self.accounts[row["market"], row["code"]].add(row["account_id"])
                self.openings[row["market"], row["code"], row["account_id"]].append(row)
        for row in store.read("trades"):
            if row["trade_date"] <= self.starts.get(row["account_id"], ""):
                continue
            key = row["market"], row["code"]
            if row["account_id"] != "UNASSIGNED":
                self.accounts[key].add(row["account_id"])
                self.trades[(*key, row["account_id"])].append(row)
        for row in store.read("corporate_actions"):
            if row["type"] == "SPLIT":
                self.splits[row["market"], row["code"]].append(row)
        markets = {v: k for k, v in reversed(MARKETS.items())}
        for row in store.read("asset_snapshots"):
            if row["date"] < self.starts.get(row["account_id"], "") or row["type"] != "holding" or row["currency"] not in markets:
                continue
            kind = row.get("market") or markets[row["currency"]]
            key = kind, ticker(row["code"], kind)
            self.accounts[key].add(row["account_id"])
            if row["verification_status"].startswith("verified_"):
                self.snapshots[row["account_id"], kind].append(row)

    def shares(self, kind, code, account, through, announced):
        timeline = [(r["date"], 1, r["id"], r["quantity"]) for r in self.openings[kind, code, account]]
        for row in self.trades[kind, code, account]:
            incoming = row["side"] in {"BUY", "TRANSFER_IN"}
            timeline.append((row["trade_date"], 1 if incoming else 2, row["id"], row["quantity"]))
        timeline.extend((r["date"], 0, "", r["ratio"]) for r in self.splits[kind, code] if r["date"] > self.starts.get(account, ""))
        lots = deque()
        last_trade = ""
        for day, operation, _, amount in sorted(timeline):
            if day > through or (day == through and not announced):
                break
            qty = decimal(amount, positive=True)
            if operation == 0:
                for lot in lots:
                    lot[1] *= qty
            elif operation == 1:
                lots.append([day, qty])
            else:
                while qty and lots:
                    used = min(qty, lots[0][1])
                    lots[0][1] -= used
                    qty -= used
                    if not lots[0][1]:
                        lots.popleft()
            if operation:
                last_trade = day
        if lots:
            return sum((lot[1] for lot in lots), ZERO), lots[0][0], ""
        if announced:
            rows = [r for r in self.snapshots[account, kind] if last_trade <= r["date"] <= through]
            latest = max((r["date"] for r in rows), default="")
            for row in sorted(rows, key=lambda r: r["id"], reverse=True):
                if row["date"] == latest and ticker(row["code"], kind) == code:
                    return decimal(row["quantity"]), "", SNAPSHOT
        return ZERO, "", ""


def estimate(row, holdings, as_of):
    ex = row["ex_date"]
    announced = not ex or ex > as_of
    reference = as_of if announced else ex
    shares, first, basis = holdings.shares(row["market"], row["code"], row["account_id"], reference, announced)
    if shares <= 0:
        return None
    notes = [n for n in row["note"].split("；") if n and n not in {SNAPSHOT, LONG, SHORT, US, HK}]
    if basis:
        notes.append(basis)
    gross = net = ""
    if row["event_type"] == "DIVIDEND":
        exact = shares * decimal(row["per_share"], positive=True)
        if exact.quantize(CENT) <= ZERO:
            return None
        gross = net = str(exact.quantize(CENT))
        if row["currency"] == "CNY":
            notes.append(LONG if first and (iso_date(reference) - iso_date(first)).days > 365 else SHORT)
        elif row["currency"] == "USD":
            notes.append(US)
            net = str((exact * Decimal("0.90")).quantize(CENT))
        else:
            notes.append(HK)
    return row | dict(status="announced" if announced else "ex_pending_statement", shares=format(shares, "f"),
                      gross_amount=gross, net_estimate=net, note="；".join(notes))


def matched_rows(rows, flows, actions, through):
    """Assign each dividend receipt once, prioritizing explicit links then nearest payment."""
    pairs = []
    for row in rows:
        prior = row["matched_cashflow_id"]
        row["matched_cashflow_id"] = ""
        if row["status"] == "announced":
            continue
        ex = iso_date(row["ex_date"])
        if row["event_type"] == "SPLIT":
            if any(a["type"] == "SPLIT" and (a["market"], a["code"]) == (row["market"], row["code"])
                   and a["date"] <= through and abs((iso_date(a["date"]) - ex).days) <= 5 for a in actions):
                row["status"] = "reconciled"
            continue
        for flow in flows:
            if (flow["type"] != "DIVIDEND" or flow["account_id"] != row["account_id"]
                    or flow["code"] != row["code"] or flow["currency"] != row["currency"]
                    or (flow.get("market") and flow["market"] != row["market"])
                    or flow["date"] > through or decimal(flow["amount"]) <= 0):
                continue
            explicit = (flow["id"] == "DIV-" + row["id"]
                        or (flow["verification_status"] == "verified_statement"
                            and "分红确认 " + row["id"] in flow["note"].split("；")))
            if flow["source"] == "分红确认" and not explicit:
                continue
            day = iso_date(flow["date"])
            if explicit or -5 <= (day - ex).days <= 45:
                distance = abs((day - iso_date(row["pay_date"] or row["ex_date"])).days)
                pairs.append((not explicit, flow["id"] != prior, distance, row["id"], flow["id"]))
    by_id = {r["id"]: r for r in rows}
    used = set()
    for _, _, _, event_id, flow_id in sorted(pairs):
        row = by_id[event_id]
        if not row["matched_cashflow_id"] and flow_id not in used:
            row.update(status="reconciled", matched_cashflow_id=flow_id)
            used.add(flow_id)
    return sorted(rows, key=lambda r: (r["ex_date"] or r["announce_date"], r["id"]), reverse=True)


def statement_cashflows(store, flows):
    """Replace an event's provisional receipt when a broker statement covers that event."""
    manual = {r["note"]: r for r in flows if r["source"] == "分红确认"
              and r["verification_status"] == "provisional_manual" and r["id"] == "DIV-" + r["note"]}
    if not manual:
        return flows
    official = [r for r in flows if r["verification_status"] == "verified_statement"]
    events = store.read("corporate_events")
    # A user can confirm an unusually late payment. Carry that explicit link forward
    # only if its dated, same-security receipt has a unique exact counterpart.
    replacements = {}
    for event in events:
        receipt = manual.get(event["id"])
        if not receipt or not event["ex_date"]:
            continue
        if -5 <= (iso_date(receipt["date"]) - iso_date(event["ex_date"])).days <= 45:
            continue
        candidates = [r for r in official if r["id"] not in replacements
                      and all(r[k] == receipt[k] for k in ("account_id", "currency", "code", "type", "date"))
                      and decimal(r["amount"]) == decimal(receipt["amount"])]
        if len(candidates) == 1:
            r = candidates[0]
            note = "；".join(filter(None, (r["note"], "分红确认 " + event["id"])))
            replacements[r["id"]] = r | {"note": note}
    official = [replacements.get(r["id"], r) for r in official]
    matched = matched_rows(events, official, store.read("corporate_actions"), str(date.today()))
    superseded = {manual[r["id"]]["id"] for r in matched if r["id"] in manual and r["matched_cashflow_id"]}
    return [replacements.get(r["id"], r) for r in flows if r["id"] not in superseded]


def event_view(store, events, through):
    holdings = Entitlements(store)
    rows = []
    for row in events:
        if (row["announce_date"] or row["ex_date"]) > through:
            continue
        item = estimate(row, holdings, through)
        if item:
            rows.append(item)
    return matched_rows(rows, store.read("cashflows"), store.read("corporate_actions"), through)


def reconcile_events(store, events=None, today=None):
    as_of = (today or date.today()).isoformat()
    events = store.read("corporate_events") if events is None else events
    rows = event_view(store, events, as_of)
    store.write("corporate_events", rows)
    return rows


def merge_event(rows, details):
    day, ex = details["announce_date"], details["ex_date"]
    same = [r for r in rows if all(r[k] == details[k] for k in ("market", "code", "account_id", "event_type"))]
    exact = next((r for r in same if ex and r["ex_date"] == ex), None)
    details = details.copy()
    period = details.pop("report_period", "")
    period_note = f"分配报告期 {period}" if period else ""
    same_period = next((r for r in same if period_note and period_note in r["note"].split("；")), None)
    # An earlier, equal-rate proposal can survive several announcement stages.
    proposals = [r for r in same if not r["ex_date"] and decimal(r["per_share"]) == decimal(details["per_share"])
                 and (not ex or r["announce_date"] <= ex)
                 and (not period or "分配报告期 " not in r["note"] or period_note in r["note"].split("；"))]
    proposal = max(proposals, key=lambda r: r["announce_date"], default=None)
    old = exact or same_period or proposal
    if old is None and not ex:
        old = next((r for r in same if r["announce_date"] == day and day
                    and (not period or "分配报告期 " not in r["note"])), None)
    if period_note:
        notes = (old or {}).get("note", "").split("；") + [period_note]
        details["note"] = "；".join(dict.fromkeys(n for n in notes if n))
    if old:
        if exact and proposal and exact is not proposal:
            rows.remove(proposal)
        if details["source"] == "Yahoo Finance" and old["source"] != details["source"]:
            details = dict(details, per_share=old["per_share"], source=old["source"])
        old.update({k: v for k, v in details.items() if v})
        return old
    signature = [details[k] for k in ("account_id", "market", "code", "event_type")] + [ex or day]
    ident = "EV-" + hashlib.sha256(json.dumps(signature).encode()).hexdigest()[:20]
    if any(r["id"] == ident for r in rows):
        signature += ["ex" if ex else "proposal", period, details["per_share"]]
        ident = "EV-" + hashlib.sha256(json.dumps(signature).encode()).hexdigest()[:20]
    row = complete("corporate_events", **details, id=ident)
    rows.append(row)
    return row


def yahoo_events(kind, code, hosts=("query1", "query2")):
    symbol = quote(market.yahoo_symbol(kind, code))
    failures = []
    if not hosts:
        return [], [f"{kind} {code} Yahoo Finance 冷却中，稍后重查"]
    for host in hosts:
        try:
            url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?range=2y&interval=1d&events=div,split"
            result = json.loads(market.download(url), parse_float=Decimal)["chart"]["result"][0]
            tz = ZoneInfo(result["meta"]["exchangeTimezoneName"])
            rows = []
            for group, key in (("dividends", "DIVIDEND"), ("splits", "SPLIT")):
                for item in result.get("events", {}).get(group, {}).values():
                    ex = datetime.fromtimestamp(item["date"], timezone.utc).astimezone(tz).date().isoformat()
                    rate = (decimal(item["amount"]) if group == "dividends" else
                            decimal(item["numerator"]) / decimal(item["denominator"], positive=True))
                    if rate > 0:
                        rows.append(dict(event_type=key, ex_date=ex, announce_date="", pay_date="",
                                         per_share=format(rate, "f"), source="Yahoo Finance"))
            return rows, []
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
            failures.append(f"{host} {getattr(exc, 'code', type(exc).__name__)}")
    return [], [f"{kind} {code} Yahoo Finance 请求或解析失败（{'，'.join(failures)}）"]


def eastmoney_events(code):
    params = dict(reportName="RPT_SHAREBONUS_DET", columns="ALL", filter=f'(SECURITY_CODE="{code}")',
                  pageNumber=1, pageSize=5, sortTypes=-1, sortColumns="NOTICE_DATE")
    try:
        raw = market.download("https://datacenter-web.eastmoney.com/api/data/v1/get?" + urlencode(params),
                              referer="https://data.eastmoney.com/")
        reply = json.loads(raw, parse_float=Decimal)
        rows = []
        for item in reply["result"]["data"]:
            rate = decimal(item.get("PRETAX_BONUS_RMB") or 0) / 10
            ex = (item.get("EX_DIVIDEND_DATE") or "")[:10]
            progress = item.get("ASSIGN_PROGRESS") or ""
            if rate <= 0 or not ex and not any(p in progress for p in ("预案", "董事会", "股东大会", "实施")):
                continue
            rows.append(dict(event_type="DIVIDEND", per_share=format(rate, "f"), ex_date=ex,
                             announce_date=item["NOTICE_DATE"][:10], pay_date=(item.get("PAY_CASH_DATE") or "")[:10],
                             source="东方财富", report_period=(item.get("REPORT_DATE") or "")[:10]))
        return rows, []
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return [], [f"A股 {code} 东方财富请求或解析失败"]


def discover(key, hosts=("query1", "query2")):
    kind, code = key
    rows, warnings = yahoo_events(kind, code, hosts)
    if kind == "A股":
        bonus, errors = eastmoney_events(code)
        rows += bonus
        warnings += errors
    return key, rows, warnings


def refresh_events(store, today=None):
    as_of_date = today or date.today()
    cutoff = date.fromordinal(as_of_date.toordinal() - 750).isoformat()
    holdings = Entitlements(store)
    active_keys = [
        (kind, code) for (kind, code), accounts in sorted(holdings.accounts.items())
        if any(
            holdings.shares(kind, code, acct, as_of_date.isoformat(), True)[0] > 0
            or holdings.shares(kind, code, acct, cutoff, True)[0] > 0
            or any(t["trade_date"] >= cutoff for t in holdings.trades[kind, code, acct])
            for acct in accounts
        )
    ]
    events = store.read("corporate_events")
    # Provider revisions must not rewrite a rate already matched to a statement.
    settled = {(r["market"], r["code"], r["account_id"], r["event_type"], r["ex_date"]): r
               for r in events if r["status"] == "reconciled" and r["ex_date"]}
    revisions = set()
    warnings = []
    from .market_health import available_yahoo_hosts
    hosts = available_yahoo_hosts(store)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for (kind, code), rows, errors in pool.map(lambda key: discover(key, hosts), active_keys):
            warnings.extend(errors)
            # Process published A-share details before Yahoo's less precise per-share amounts.
            for details in sorted(rows, key=lambda r: (r["source"] == "Yahoo Finance", r["ex_date"] or r["announce_date"])):
                for account in sorted(holdings.accounts[kind, code]):
                    known = settled.get((kind, code, account, details["event_type"], details["ex_date"]))
                    if known:
                        if decimal(known["per_share"]) != decimal(details["per_share"]):
                            revisions.add(f'{kind} {code} {details["ex_date"]} 已核销，保留原每股数值')
                        continue
                    merge_event(events, dict(details, market=kind, code=code, currency=MARKETS[kind], account_id=account))
    items = reconcile_events(store, events, today)
    summary = dict(day=str(as_of_date), checked=len(active_keys), failed=len(warnings), revisions=len(revisions))
    atomic_write(store.state / "event-check.json", json.dumps(summary) + "\n")
    return {s: sum(r["status"] == s for r in items) for s in LABELS} | {
        "items": items, "来源告警": warnings, "已核销差异": sorted(revisions)}


def upsert_event(store, args, today):
    kind = args.market
    code = ticker(args.ticker, kind)
    account = normalize_account(args.account, store)
    store.account_currency(account, MARKETS[kind])
    for day in (args.announce_date, args.ex_date, args.pay_date):
        if day:
            iso_date(day)
    day = args.announce_date or (today.isoformat() if not args.ex_date or args.ex_date > str(today) else "")
    if day > today.isoformat():
        raise FinanceError("公告日期晚于今日")
    details = dict(market=kind, code=code, account_id=account, event_type=args.type, currency=MARKETS[kind],
                   per_share=format(decimal(args.per_share, positive=True), "f"), ex_date=args.ex_date,
                   announce_date=day, pay_date=args.pay_date, source="手工登记", note=args.note)
    rows = store.read("corporate_events")
    item = merge_event(rows, details)
    if not estimate(item, Entitlements(store), today.isoformat()):
        raise FinanceError("该账户在权益计算日无可确认持仓")
    return next(r for r in reconcile_events(store, rows, today) if r["id"] == item["id"])


def confirm_event(store, ident, amount, day, today):
    rows = reconcile_events(store, today=today)
    row = next((r for r in rows if r["id"] == ident), None)
    if not row or row["event_type"] != "DIVIDEND" or row["status"] == "announced":
        raise FinanceError("仅可确认已除息的分红事件")
    if row["status"] == "reconciled":
        return row
    paid = iso_date(day or row["pay_date"] or today.isoformat())
    if paid > today or paid < iso_date(row["ex_date"]):
        raise FinanceError("到账日须在除息日与今日之间")
    net = decimal(row["net_estimate"] if amount is None else amount, positive=True)
    flows = store.read("cashflows")
    flow = complete("cashflows", id="DIV-" + ident, date=str(paid), account_id=row["account_id"],
                    code=row["code"], market=row["market"], currency=row["currency"], type="DIVIDEND", amount=str(net),
                    verification_status="provisional_manual", source="分红确认", note=ident)
    if any(r["id"] == flow["id"] for r in flows):
        raise FinanceError("已存在同编号到账流水，请核对其日期、账户和金额")
    with store.transaction("cashflows", "corporate_events"):
        store.write("cashflows", flows + [flow])
        return next(r for r in reconcile_events(store, rows, today) if r["id"] == ident)
