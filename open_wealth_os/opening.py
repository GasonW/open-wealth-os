"""One effective opening epoch per account. Never write synthetic transactions."""
from collections import defaultdict
from .storage import decimal, iso_date, FinanceError


def epoch(store, through, rows=None):
    if rows is None:
        rows = store.read("opening_balances") if store else []
    active = [r for r in rows if not r.get("superseded_by")]
    starts = {}
    for row in active:
        iso_date(row["date"])
        if row["kind"] not in {"cash", "mmf", "holding", "account_nav"}:
            raise FinanceError("无效期初类型")
        acct = row["account_id"]
        starts[acct] = min(row["date"], starts.get(acct, row["date"]))
    return [r for r in active if r["date"] == starts[r["account_id"]] <= str(through)], starts


def increments(store, through, trades, flows, snapshots=()):
    initial, starts = epoch(store, through)
    def after(row, key="date"):
        return starts.get(row["account_id"], "") < row[key] <= str(through)
    return (initial, [r for r in trades if after(r, "trade_date")], [r for r in flows if after(r)],
            [r for r in snapshots if starts.get(r["account_id"], "") <= r["date"] <= str(through)])


def opening_nav(rows, market):
    by_account = defaultdict(list)
    for row in rows:
        by_account[row["account_id"]].append(row)
    for acct, group in by_account.items():
        selected = [r for r in group if r["kind"] == "account_nav"] or group
        total = decimal(0)
        for row in selected:
            fx = market.fx(row["currency"], row["date"])
            if fx is None or not row["opening_value"]:
                total = None
                break
            total += decimal(row["opening_value"]) * fx
        yield acct, group[0]["date"], total
