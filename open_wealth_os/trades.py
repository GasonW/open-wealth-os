"""Trade input, broker deduplication and provisional record upgrades."""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .accounts import gate_active
from .opening import epoch
from .market import MarketData
from .plans import check, inventory
from .storage import FinanceError, MARKETS, complete, decimal, iso_date, ticker, unique

SIDES = {"BUY", "SELL", "TRANSFER_IN", "TRANSFER_OUT"}
STATEMENT = "verified_statement"
GATE_VIOLATION = "UNPLANNED-GATE-VIOLATION"
UPGRADABLE = {"provisional_oral", "provisional_manual", "provisional_workbook", "verified_screenshot"}
ZERO = Decimal(0)


def validate(store, row, *, gate=True, inherited_plan=""):
    day = iso_date(row["trade_date"])
    if row["settle_date"] and iso_date(row["settle_date"]) < day:
        raise FinanceError("交收日期早于交易日期")
    if row["side"] not in SIDES:
        raise FinanceError("无效交易方向")
    if not row["id"] or not row["source"] or row["verification_status"] not in UPGRADABLE | {STATEMENT}:
        raise FinanceError("交易需要 ID、来源及核验状态")
    if MARKETS.get(row["market"]) != row["currency"]:
        raise FinanceError("市场与报价币种不符")
    row["code"] = ticker(row["code"], row["market"])
    store.account_currency(row["account_id"], row["currency"])
    decimal(row["quantity"], positive=True)
    decimal(row["price"], nonnegative=True)
    if row["fee"]:
        decimal(row["fee"], nonnegative=True)
    if row["net_amount"]:
        decimal(row["net_amount"])
    if gate and gate_active(store, day):
        args = row["code"], day, row["side"], row["market"]
        if row["verification_status"] != STATEMENT:
            row["plan_id"] = check(store, row["plan_id"], *args)["plan_id"]
        elif row["plan_id"] != GATE_VIOLATION:
            cards = inventory(store, strict=False)
            if inherited_plan and inherited_plan not in {"HIST-UNPLANNED", GATE_VIOLATION}:
                try:
                    row["plan_id"] = check(store, inherited_plan, *args, entries=cards)["plan_id"]
                    return row
                except FinanceError:
                    pass
            target = row["plan_id"]
            candidates = [target] if target not in {"", "HIST-UNPLANNED"} else cards
            matched = []
            for ident in candidates:
                try:
                    matched.append(check(store, ident, *args, entries=cards)["plan_id"])
                except FinanceError:
                    continue
            row["plan_id"] = matched[0] if len(matched) == 1 else GATE_VIOLATION
    return row


def signature(row):
    return (
        row["trade_date"], row["account_id"], row["market"], row["code"], row["side"],
        decimal(row["quantity"]), decimal(row["price"]),
        decimal(row["fee"]) if row["fee"] else None,
    )


def reconcile(store, existing, incoming, *, gate=True):
    """Create a new ledger before publishing. Ambiguous matches leave both input files intact."""
    result = {key: row.copy() for key, row in unique(existing).items()}
    orders = {}
    for row in result.values():
        if row["broker_order_id"]:
            key = row["account_id"], row["broker_order_id"]
            if key in orders:
                raise FinanceError("交易账本存在重复账户与券商订单号")
            orders[key] = row
    pending = defaultdict(list)
    incoming = list(incoming)
    consumed = set()
    reserved = {row["id"] for row in incoming}
    skipped = 0
    for row in incoming:
        row = validate(store, complete("trades", **row), gate=False)
        if row["verification_status"] != STATEMENT and gate:
            validate(store, row)
        key = row["account_id"], row["broker_order_id"]
        same_order = orders.get(key) if key[1] else None
        if same_order and (same_order["verification_status"] == STATEMENT
                           or row["verification_status"] != STATEMENT):
            if signature(same_order) != signature(row):
                raise FinanceError("相同券商订单号的事实字段冲突")
            skipped += 1
            continue
        if not key[1] and row["verification_status"] == STATEMENT:
            same_id = result.get(row["id"])
            if same_id:
                candidates = [same_id]
            else:
                candidates = (old for ident, old in result.items() if ident not in reserved)
            match = next((old for old in candidates if old["id"] not in consumed
                          and old["verification_status"] == STATEMENT
                          and signature(old) == signature(row)), None)
            if match:
                consumed.add(match["id"])
                skipped += 1
                continue
        pending[(row["account_id"], row["market"], row["code"], row["side"], row["trade_date"])].append(row)

    upgrades = additions = 0
    for (account, market, code, side, day), rows in sorted(pending.items()):
        if all(row["verification_status"] == STATEMENT for row in rows):
            candidates = [
                row for row in result.values()
                if row["verification_status"] in UPGRADABLE
                and row["account_id"] in {account, "UNASSIGNED"} and row["market"] == market
                and row["code"] == code and row["side"] == side
                and abs((iso_date(row["trade_date"]) - iso_date(day)).days) <= 2
            ]
        else:
            candidates = []
        matches = []
        remaining = []
        for row in rows:
            numbered = [
                old for old in candidates if row["broker_order_id"] and old["broker_order_id"] == row["broker_order_id"]
            ]
            exact = numbered or [old for old in candidates if decimal(old["quantity"]) == decimal(row["quantity"])]
            if len(exact) > 1 or (exact and sum(decimal(item["quantity"]) == decimal(row["quantity"]) for item in rows) > 1 and not numbered):
                raise FinanceError(f"{day} {code} 对账匹配不唯一，请核对原记录")
            if exact:
                matches.append((exact[0], [row]))
                candidates.remove(exact[0])
            else:
                remaining.append(row)
        if len(remaining) > 1:
            total = sum(decimal(row["quantity"]) for row in remaining)
            split = [old for old in candidates if decimal(old["quantity"]) == total]
            if len(split) > 1:
                raise FinanceError(f"{day} {code} 拆单对账匹配不唯一")
            if split:
                matches.append((split[0], remaining))
                remaining = []
        for old, fills in matches:
            del result[old["id"]]
            for i, row in enumerate(fills):
                row["id"] = old["id"] if i == 0 else f"{old['id']}-F{i+1}"
                for field in ("cost_note", "reason", "review", "strategy", "planned", "error_type", "improvement", "backup_comments"):
                    row[field] = old[field] or row[field]
                row["source"] = "；".join(dict.fromkeys(filter(None, (old["source"], row["source"]))))
                if row["id"] in result:
                    raise FinanceError("拆单生成的记录 ID 已存在")
                if not gate or not gate_active(store, day):
                    row["plan_id"] = old["plan_id"] or row["plan_id"]
                result[row["id"]] = validate(store, row, gate=gate, inherited_plan=old["plan_id"])
            upgrades += 1
        for row in remaining:
            validate(store, row, gate=gate)
            previous = result.get(row["id"])
            if previous == row:
                skipped += 1
                continue
            if previous:
                raise FinanceError(f"交易 ID 冲突 {row['id']}")
            result[row["id"]] = row
            additions += 1
    final = sorted(result.values(), key=lambda row: (row["trade_date"], row["id"]))
    seen = set()
    for row in final:
        key = row["account_id"], row["broker_order_id"]
        if key[1] and key in seen:
            raise FinanceError("导入批次存在重复券商订单号")
        seen.add(key)
    return final, {"新增": additions, "升级": upgrades, "重复": skipped}


@dataclass
class Position:
    shares: Decimal = ZERO
    ex_fee: Decimal = ZERO
    cost: Decimal = ZERO
    cost_cny: Decimal = ZERO
    realized: Decimal = ZERO
    realized_cny: Decimal = ZERO
    realized_ex_fee_cny: Decimal = ZERO
    missing_cost: bool = False
    missing_fx: bool = False
    missing_fee: bool = False
    oversold: Decimal = ZERO
    dividends: Decimal = ZERO
    dividends_cny: Decimal = ZERO
    bound_plans: set[str] = field(default_factory=set)


def trade_cash_amount(row):
    if row["net_amount"]:
        return decimal(row["net_amount"])
    gross = decimal(row["quantity"]) * decimal(row["price"])
    fee = decimal(row["fee"]) if row["fee"] else ZERO
    return (-gross if row["side"] == "BUY" else gross) - fee


def portfolio(trades, actions, flows, market_data, through, opening_balances=None, *, store=None):
    positions = defaultdict(Position)
    balances = defaultdict(Decimal)
    through = str(through)
    initial, starts = epoch(store, through, opening_balances)
    for row in initial:
        acct, ccy = row["account_id"], row["currency"]
        if row["kind"] == "cash":
            balances[acct, ccy] += decimal(row["opening_value"])
        if row["kind"] != "holding":
            continue
        pos = positions[acct, row["market"], row["code"], ccy]
        qty = decimal(row["quantity"], positive=True)
        pos.shares += qty
        if not row["total_cost"] and not row["unit_cost"]:
            pos.missing_cost = True
            continue
        cost = decimal(row["total_cost"]) if row["total_cost"] else qty * decimal(row["unit_cost"])
        pos.cost += cost
        pos.ex_fee += cost
        fx = market_data.fx(ccy, row["date"])
        if fx is None:
            pos.missing_fx = True
        else:
            pos.cost_cny += cost * fx
    events = []
    for row in trades:
        if row["trade_date"] <= starts.get(row["account_id"], ""):
            continue
        if row["side"] not in SIDES:
            raise FinanceError(f"无效交易方向 {row['side']}")
        priority = 0 if row["side"] in {"BUY", "TRANSFER_IN"} else 1
        events.append((row["trade_date"], 1, priority, row["id"], row))
    events.extend((r["date"], 0, 0, r["code"], r) for r in actions)
    for day, event, _, _, row in sorted(events, key=lambda item: item[:4]):
        if day > through:
            break
        if event == 0:
            if row["type"] != "SPLIT":
                raise FinanceError(f"不支持的公司行动 {row['type']}")
            for (acct, market, code, _), position in positions.items():
                if day > starts.get(acct, "") and (market, code) == (row["market"], row["code"]):
                    position.shares *= decimal(row["ratio"], positive=True)
            continue
        account, currency = row["account_id"], row["currency"]
        if account == "UNASSIGNED":
            continue
        position = positions[account, row["market"], row["code"], currency]
        quantity = decimal(row["quantity"])
        gross = quantity * decimal(row["price"])
        fee = decimal(row["fee"]) if row["fee"] else ZERO
        position.missing_fee |= row["fee"] == "" and not row["side"].startswith("TRANSFER")
        fx = market_data.fx(currency, day)
        position.missing_fx |= fx is None
        if row["side"] in {"BUY", "TRANSFER_IN"}:
            position.shares += quantity
            if row.get("plan_id", "").startswith("PLAN-"):
                position.bound_plans.add(row["plan_id"])
            position.ex_fee += gross
            position.cost += gross + fee
            if fx:
                position.cost_cny += (gross + fee) * fx
        else:
            matched = min(quantity, position.shares)
            if matched < quantity:
                position.missing_cost = True
                position.oversold += quantity - matched
            if matched:
                fraction = matched / position.shares
                used = position.cost * fraction
                used_cny = position.cost_cny * fraction
                used_ex_fee = position.ex_fee * fraction
                position.shares -= matched
                if not position.shares:
                    position.bound_plans.clear()
                position.ex_fee -= used_ex_fee
                position.cost -= used
                position.cost_cny -= used_cny
                if row["side"] == "SELL":
                    proceeds = (gross - fee) * matched / quantity
                    position.realized += proceeds - used
                    if fx:
                        position.realized_cny += proceeds * fx - used_cny
                if fx and row["side"] in {"SELL", "TRANSFER_OUT"}:
                    position.realized_ex_fee_cny += (gross * matched / quantity - used_ex_fee) * fx
        if row["side"] in {"BUY", "SELL"} and (row["settle_date"] or day) <= through:
            balances[account, currency] += trade_cash_amount(row)
    for row in flows:
        day = row["settle_date"] or row["date"]
        if row["date"] <= starts.get(row["account_id"], "") or day > through or row["type"] in {"AMBIGUOUS", "SECURITY_TRANSFER", "TRADE_SETTLEMENT", "INTERNAL_TRANSFER"}:
            continue
        if row["account_id"] == "UNASSIGNED":
            continue
        amount = decimal(row["amount"])
        balances[row["account_id"], row["currency"]] += amount
        if row["code"] and row["type"] in {"DIVIDEND", "DIVIDEND_TAX"}:
            market = row.get("market") or next((m for m, c in MARKETS.items() if c == row["currency"]), None)
            position = positions[row["account_id"], market, row["code"], row["currency"]]
            position.dividends += amount
            fx = market_data.fx(row["currency"], day)
            position.missing_fx |= fx is None
            if fx:
                position.dividends_cny += amount * fx
    return positions, balances


def load_positions(store, through):
    trades, actions, flows = (store.read(name) for name in ("trades", "corporate_actions", "cashflows"))
    market = MarketData(store.read("fx_rates"), store.read("price_quotes"))
    positions, _ = portfolio(trades, actions, flows, market, through, store=store)
    return trades, actions, flows, market, positions


def merged_positions(positions):
    grouped = defaultdict(Position)
    for (_, market, code, currency), item in positions.items():
        total = grouped[market, code, currency]
        for field in vars(item):
            left, right = getattr(total, field), getattr(item, field)
            if isinstance(left, set):
                left.update(right)
            else:
                setattr(total, field, left or right if isinstance(left, bool) else left + right)
    return grouped
