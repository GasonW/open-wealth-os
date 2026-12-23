"""Broker layout adapters derived from the legacy statement audit parser."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


CURRENCIES = {"HKD", "USD", "CNH", "CNY", "JPY", "SGD"}



SKIP_TRADE_HEADINGS = {
    "交易",
    "交易明細",
    "股票订单",
    "股票和股票期權",
    "交易-股票和股票期權",
    "買賣方向",
    "买卖方向",
    "代碼名稱",
    "代码名称",
    "交易所/市場",
    "交易所/市场",
    "貨幣種類",
    "货币种类",
    "日期/時間",
    "日期/时间",
    "交收日期",
    "數量",
    "数量",
    "價格",
    "价格",
    "成交金額",
    "成交金额",
    "變動金額",
    "变动金额",
    "方向",
    "單號",
    "单号",
    "名稱代碼",
    "名称代码",
    "成交日期/時間",
    "成交时间",
    "交易所",
    "所",
    "数",
    "量",
    "訂單合計",
    "订单合计",
}



@dataclass
class TradeRecord:
    source: str
    source_file: str
    account: str
    account_no: str
    trade_date: str
    settle_date: str
    market: str
    currency: str
    side: str
    code: str
    name: str
    quantity: Decimal
    price: Decimal
    gross_amount: Decimal
    fee: Decimal
    net_cashflow: Decimal
    order_id: str = ""
    confidence: str = "high"
    note: str = ""



@dataclass
class CashflowRecord:
    source: str
    source_file: str
    account: str
    account_no: str
    date: str
    settle_date: str
    currency: str
    direction: str
    flow_type: str
    amount: Decimal
    note: str = ""



@dataclass
class ClassifiedCashflowRecord:
    source: str
    source_file: str
    account: str
    account_no: str
    date: str
    settle_date: str
    currency: str
    direction: str
    flow_type: str
    amount: Decimal
    cash_category: str
    external_capital: str
    review_required: str
    note: str = ""



def number(value: str | int | Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, (int, Decimal)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "")
    text = text.replace("\u202a", "").replace("\u202c", "").replace("\r", "")
    if text in {"", "-", "N/A"}:
        return None
    sign = -1 if text.startswith("(") and text.endswith(")") else 1
    text = text.strip("()+")
    try:
        return sign * Decimal(text)
    except InvalidOperation:
        return None



def lines_from_text(text: str) -> list[str]:
    normalized = text.replace("\u202a", "").replace("\u202c", "").replace("\r", "\n")
    return [line.strip() for line in normalized.splitlines() if line.strip()]



def find_first_date(text: str) -> str:
    match = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", text)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    match = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", text)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    return ""



def date_from_filename(name: str) -> tuple[str, str]:
    match = re.search(r"(?:^|[_-])(20\d{2})(\d{2})(\d{2})(?:[_\-.]|$)", name)
    if match:
        return f"{match.group(1)}-{match.group(2)}", f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    match = re.search(r"(?:^|[_-])(20\d{2})(\d{2})(?:[_\-.]|$)", name)
    if match:
        return f"{match.group(1)}-{match.group(2)}", ""
    match = re.search(r"(20\d{2})年(\d{2})月", name)
    if match:
        return f"{match.group(1)}-{match.group(2)}", ""
    return "", ""



def parse_futu_ending_summary(text: str) -> dict | None:
    """Extract ending NAV, MMF (基金), and trade-date cash balances from Futu 期末資產淨值總覽."""
    lines = lines_from_text(text)
    start = next(
        (i for i, ln in enumerate(lines) if "期末資產淨值總覽" in ln or "期末资产净值总览" in ln),
        None,
    )
    if start is None:
        return None
    col_map = {
        "合計(HKD)": "TOTAL_HKD",
        "合计(HKD)": "TOTAL_HKD",
        "港幣資產": "HKD",
        "港币资产": "HKD",
        "美元資產": "USD",
        "美元资产": "USD",
        "人民幣資產": "CNH",
        "人民币资产": "CNH",
        "日元資產": "JPY",
        "日元资产": "JPY",
        "新加坡元資產": "SGD",
        "新加坡元资产": "SGD",
        "韓元資產": "KRW",
        "韩元资产": "KRW",
    }
    cols: list[str] = []
    idx = start + 1
    while idx < min(len(lines), start + 15):
        key = col_map.get(lines[idx])
        if key:
            cols.append(key)
            idx += 1
            continue
        if cols:
            break
        idx += 1
    if not cols or "TOTAL_HKD" not in cols:
        return None

    row_labels = {
        "基金": "mmf",
        "現金結餘": "trade_date_cash",
        "现金结余": "trade_date_cash",
        "資產淨值": "account_net",
        "资产净值": "account_net",
    }
    parsed: dict[str, dict[str, Decimal]] = {}
    end = min(len(lines), idx + 80)
    j = idx
    while j < end:
        line = lines[j]
        if j > idx + 3 and (line.startswith("期末概覽-") or line.startswith("期末概览-") or line == "初始保證金要求" or line == "初始保证金要求"):
            break
        bucket = row_labels.get(line)
        if bucket and j + len(cols) < len(lines):
            vals = [number(lines[j + 1 + k]) for k in range(len(cols))]
            if all(v is not None for v in vals):
                parsed[bucket] = {col: val for col, val in zip(cols, vals) if val is not None}
                j += 1 + len(cols)
                continue
        j += 1
    if "account_net" not in parsed:
        return None
    return {
        "account_net": {"HKD": parsed["account_net"]["TOTAL_HKD"]},
        "mmf": {ccy: val for ccy, val in parsed.get("mmf", {}).items() if ccy in {"HKD", "USD"}},
        "trade_date_cash": {ccy: val for ccy, val in parsed.get("trade_date_cash", {}).items() if ccy in {"HKD", "USD"}},
    }


def market_from_symbol(code: str, currency: str, exchange: str = "") -> str:
    if exchange.upper() in {"SEHK", "HKEX"}:
        return "港股"
    if exchange.upper() in {"US", "XNYS", "XNAS", "EDGX", "CDED", "FRAC", "OCEA", "ARCA", "ARCX", "G1XX", "JNST", "KNLI"}:
        return "美股"
    if currency == "HKD" and re.fullmatch(r"\d{4,5}", code):
        return "港股"
    if currency == "USD":
        return "美股"
    if currency in {"CNY", "CNH"}:
        return "A 股"
    return ""



def parse_symbol_line(value: str) -> tuple[str, str]:
    text = re.sub(r"\s+", " ", value).strip()
    match = re.match(r"([A-Za-z0-9.]+)\((.*)\)$", text)
    if match:
        return normalize_code(match.group(1)), match.group(2).strip()
    parts = text.split(" ", 1)
    if parts:
        return normalize_code(parts[0]), parts[1].strip() if len(parts) > 1 else ""
    return "", ""



def normalize_code(code: str) -> str:
    code = str(code).strip()
    if re.fullmatch(r"\d{1,5}", code):
        return code.zfill(5)
    return code.upper()



def normalize_side(raw: str) -> str:
    return "卖出" if any(word in raw for word in ("賣", "卖", "SELL")) else "买入"



def signed_quantity(side: str, quantity: Decimal) -> Decimal:
    return -abs(quantity) if side == "卖出" else abs(quantity)



def fee_from_amounts(side: str, gross: Decimal, net: Decimal) -> Decimal:
    if side == "买入":
        return abs(net) - abs(gross)
    return abs(gross) - abs(net)



def parse_cmb_security_trades(text: str, source_file: str) -> list[TradeRecord]:
    if "成交單據 Contract Notes" not in text:
        return []
    section_match = re.search(r"成交單據 Contract Notes(.*?)(?:賬戶交易變動|現金摘要|现金摘要)", text, re.S)
    section = section_match.group(1) if section_match else text
    lines = lines_from_text(section)
    trades: list[TradeRecord] = []
    account_no = ""
    i = 0
    while i < len(lines):
        if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", lines[i]):
            i += 1
            continue
        if i + 8 >= len(lines):
            break
        trade_date = lines[i]
        settle_date = lines[i + 1] if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", lines[i + 1]) else ""
        currency = lines[i + 2] if i + 2 < len(lines) else ""
        order_id = lines[i + 3] if i + 3 < len(lines) else ""
        side_raw = lines[i + 4] if i + 4 < len(lines) else ""
        if side_raw not in {"BUY", "SELL"}:
            i += 1
            continue
        symbol_line = lines[i + 5] if i + 5 < len(lines) else ""
        qty = number(lines[i + 6] if i + 6 < len(lines) else "")
        price = number(lines[i + 7] if i + 7 < len(lines) else "")
        net = number(lines[i + 8] if i + 8 < len(lines) else "")
        if qty is None or price is None or net is None:
            i += 1
            continue
        code, name = parse_symbol_line(symbol_line)
        side = "买入" if side_raw == "BUY" else "卖出"
        gross = abs(qty) * price
        fee = fee_from_amounts(side, gross, net)
        trades.append(TradeRecord(
            source="statement",
            source_file=source_file,
            account="招商",
            account_no=account_no,
            trade_date=trade_date,
            settle_date=settle_date,
            market=market_from_symbol(code, currency),
            currency=currency,
            side=side,
            code=code,
            name=name,
            quantity=signed_quantity(side, abs(qty)),
            price=price,
            gross_amount=gross,
            fee=max(fee, Decimal(0)),
            net_cashflow=net,
            order_id=order_id,
        ))
        i += 9
    return trades



def parse_futu_old_trades(text: str, source_file: str, statement_date: str, account_hint: str) -> list[TradeRecord]:
    if "交易明細" not in text:
        return []
    section_match = re.search(r"交易明細(.*?)(?:資金進出|期末總覽)", text, re.S)
    section = section_match.group(1) if section_match else text
    lines = lines_from_text(section)
    trades: list[TradeRecord] = []
    account_no = account_hint
    i = 0
    while i < len(lines):
        if lines[i] not in {"買入", "賣出", "买入", "卖出"}:
            i += 1
            continue
        side = normalize_side(lines[i])
        j = i + 1
        if j < len(lines) and lines[j] in {"訂單合計", "订单合计"}:
            j += 1
        order_id = lines[j] if j < len(lines) and re.fullmatch(r"\d+", lines[j]) else ""
        if order_id:
            j += 1
        if j >= len(lines):
            break
        symbol_parts: list[str] = []
        while j < len(lines):
            if re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[j]):
                break
            if number(lines[j]) is not None:
                if not symbol_parts and re.fullmatch(r"\d{4,5}", lines[j]):
                    symbol_parts.append(lines[j])
                    j += 1
                    continue
                break
            if lines[j] not in SKIP_TRADE_HEADINGS:
                symbol_parts.append(lines[j])
            j += 1
        code, name = parse_symbol_line(" ".join(symbol_parts))
        trade_date = statement_date
        if j < len(lines) and re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[j]):
            trade_date = lines[j].replace("/", "-")
            j += 1
        if j < len(lines) and re.fullmatch(r"\d{2}:\d{2}:\d{2}", lines[j]):
            j += 1
        qty = number(lines[j] if j < len(lines) else "")
        price = number(lines[j + 1] if j + 1 < len(lines) else "")
        gross = number(lines[j + 2] if j + 2 < len(lines) else "")
        net = number(lines[j + 3] if j + 3 < len(lines) else "")
        if qty is None or price is None or gross is None or net is None:
            i += 1
            continue
        settle_date = ""
        exchange = ""
        for k in range(j + 4, min(j + 24, len(lines))):
            if "市場" in lines[k] or "市场" in lines[k]:
                if "SEHK" in lines[k]:
                    exchange = "SEHK"
            if "交收日期" in lines[k]:
                match = re.search(r"20\d{2}/\d{2}/\d{2}", lines[k])
                if match:
                    settle_date = match.group(0).replace("/", "-")
                elif k + 1 < len(lines) and re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[k + 1]):
                    settle_date = lines[k + 1].replace("/", "-")
                break
            if lines[k].startswith("日：") or lines[k].startswith("日:"):
                match = re.search(r"20\d{2}/\d{2}/\d{2}", lines[k])
                if match:
                    settle_date = match.group(0).replace("/", "-")
                    break
        fee = fee_from_amounts(side, gross, net)
        currency = "HKD" if exchange == "SEHK" or re.fullmatch(r"\d{5}", code) else "USD"
        trades.append(TradeRecord(
            source="statement",
            source_file=source_file,
            account="富途",
            account_no=account_no,
            trade_date=trade_date,
            settle_date=settle_date,
            market=market_from_symbol(code, currency, exchange),
            currency=currency,
            side=side,
            code=code,
            name=name,
            quantity=signed_quantity(side, abs(qty)),
            price=price,
            gross_amount=abs(gross),
            fee=max(fee, Decimal(0)),
            net_cashflow=net,
            order_id=order_id,
        ))
        i = j + 4
    return trades



def collect_symbol(lines: list[str], start: int) -> tuple[str, str, int]:
    parts: list[str] = []
    j = start
    while j < len(lines):
        if lines[j] in CURRENCIES:
            break
        if lines[j] in SKIP_TRADE_HEADINGS:
            j += 1
            continue
        parts.append(lines[j])
        j += 1
    code, name = parse_symbol_line("".join(parts))
    return code, name, j



def parse_futu_new_trades(text: str, source_file: str, account_hint: str) -> list[TradeRecord]:
    sections = re.findall(
        r"(?m)^交易[ \t]*(?:[-－–][ \t]*|\n[ \t]*)股票(?:和股票期[權权]|及股票期[權权])\s*(.*?)(?=成交金[額额]合[計计]|資金進出|资金进出|\Z)",
        text, re.S,
    )
    if not sections:
        sections = re.findall(
            r"股票和股票期[權权]\s+[買买][賣卖]方向(.*?)(?=成交金[額额]合[計计]|\Z)",
            text, re.S,
        )
    section = "\n".join(sections)
    lines = lines_from_text(section)
    trades: list[TradeRecord] = []
    account_no = account_hint
    i = 0
    EXCHANGES = {"SEHK", "US", "XNYS", "XNAS", "EDGX", "CDED", "FRAC", "OCEA", "ARCA", "ARCX", "BATS", "IEXG", "MEMX", "G1XX", "JNST", "KNLI"}
    while i < len(lines):
        if lines[i] not in {"買入開倉", "买入开仓", "賣出平倉", "卖出平仓", "買入", "买入", "賣出", "卖出"}:
            i += 1
            continue
        side = normalize_side(lines[i])
        code, name, j = collect_symbol(lines, i + 1)
        post_symbol_start = None
        if not code and i + 1 < len(lines) and lines[i + 1] in CURRENCIES:
            j = i + 1
            post_symbol_start = j + 5
        elif not code or j >= len(lines) or lines[j] not in CURRENCIES:
            i += 1
            continue
        currency = lines[j]
        qty = number(lines[j + 1] if j + 1 < len(lines) else "")
        price = number(lines[j + 2] if j + 2 < len(lines) else "")
        gross = number(lines[j + 3] if j + 3 < len(lines) else "")
        net = number(lines[j + 4] if j + 4 < len(lines) else "")
        if qty is None or price is None or gross is None or net is None:
            i += 1
            continue
        scan_from = j + 5
        if post_symbol_start is not None:
            sym_parts: list[str] = []
            s = post_symbol_start
            while s < min(post_symbol_start + 32, len(lines)):
                if lines[s] in EXCHANGES or (
                    s + 1 < len(lines) and lines[s + 1] in CURRENCIES and not re.search(r"20\d{2}/\d{2}/\d{2}", lines[s])
                ):
                    break
                if lines[s] in {"買入開倉", "买入开仓", "賣出平倉", "卖出平仓", "買入", "买入", "賣出", "卖出"}:
                    break
                is_footer = (
                    any(tok in lines[s] for tok in ("製備日期", "制备日期", "保證金綜合帳戶", "保证金综合账户", "客戶姓名", "客户姓名", "賬戶號碼", "账户号码"))
                    or bool(re.fullmatch(r"20\d{2}/\d{2}(?:/\d{2})?|\d+/\d+", lines[s]))
                )
                if lines[s] not in SKIP_TRADE_HEADINGS and not is_footer:
                    sym_parts.append(lines[s])
                s += 1
            code, name = parse_symbol_line("".join(sym_parts))
            scan_from = s
        if not code:
            i += 1
            continue
        trade_date = ""
        settle_date = ""
        exchange = ""
        seen_exchange_or_route = False
        for k in range(scan_from, min(scan_from + 36, len(lines))):
            if lines[k] in EXCHANGES:
                exchange = lines[k]
                seen_exchange_or_route = True
                continue
            if k + 1 < len(lines) and lines[k + 1] in CURRENCIES and not re.search(r"20\d{2}/\d{2}/\d{2}", lines[k]):
                exchange = lines[k]
                seen_exchange_or_route = True
                continue
            if lines[k] in {"買入開倉", "买入开仓", "賣出平倉", "卖出平仓", "買入", "买入", "賣出", "卖出"}:
                break
            if "製備日期" in lines[k] or "制备日期" in lines[k]:
                continue
            follows_route_currency = k > j + 5 and lines[k - 1] in CURRENCIES
            if not seen_exchange_or_route and not follows_route_currency and k != j + 5:
                continue
            match = re.search(r"20\d{2}/\d{2}/\d{2}", lines[k])
            if match and not trade_date:
                trade_date = match.group(0).replace("/", "-")
                if " " not in lines[k] and k + 1 < len(lines) and re.fullmatch(r"\d{2}:\d{2}:\d{2}", lines[k + 1]):
                    pass
            elif match and trade_date and not settle_date:
                settle_date = match.group(0).replace("/", "-")
                break
        if not trade_date:
            i += 1
            continue
        fee = fee_from_amounts(side, gross, net)
        trades.append(TradeRecord(
            source="statement",
            source_file=source_file,
            account="富途",
            account_no=account_no,
            trade_date=trade_date,
            settle_date=settle_date,
            market=market_from_symbol(code, currency, exchange),
            currency=currency,
            side=side,
            code=code,
            name=name,
            quantity=signed_quantity(side, abs(qty)),
            price=price,
            gross_amount=abs(gross),
            fee=max(fee, Decimal(0)),
            net_cashflow=net,
            order_id="",
        ))
        i = j + 5
    return trades



def parse_futu_cashflows(text: str, source_file: str, statement_date: str, account_hint: str) -> list[CashflowRecord]:
    text = text.replace("资金进出", "資金進出").replace("减少", "減少")
    if "資金進出" not in text:
        return []
    account_no = account_hint
    flows: list[CashflowRecord] = []
    for section in re.findall(r"資金進出(.*?)(?:期末|期末總覽|期末概覽|重要提示|$)", text, re.S):
        lines = lines_from_text(section)
        i = 0
        while i < len(lines):
            if re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[i]):
                date = lines[i].replace("/", "-")
                if i + 4 < len(lines):
                    direction = lines[i + 1]
                    flow_type = lines[i + 2]
                    currency = lines[i + 3]
                    amount = number(lines[i + 4])
                    if direction in {"增加", "減少"} and currency in CURRENCIES and amount is not None:
                        note_parts: list[str] = []
                        j = i + 5
                        while j < len(lines) and not re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[j]):
                            if lines[j] in {"日期", "方向", "類型", "貨幣種類", "金額", "備註"}:
                                j += 1
                                continue
                            note_parts.append(lines[j])
                            j += 1
                        flows.append(CashflowRecord(
                            source="statement",
                            source_file=source_file,
                            account="富途",
                            account_no=account_no,
                            date=date,
                            settle_date=date,
                            currency=currency,
                            direction=direction,
                            flow_type=flow_type,
                            amount=amount,
                            note=" ".join(note_parts).strip(),
                        ))
                        i = j
                        continue
            if lines[i] in {"In", "Out"}:
                direction = lines[i]
                j = i + 1
                date = statement_date
                if j < len(lines) and re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[j]):
                    date = lines[j].replace("/", "-")
                    j += 1
                amount = number(lines[j] if j < len(lines) else "")
                settle = lines[j + 1].replace("/", "-") if j + 1 < len(lines) and re.fullmatch(r"20\d{2}/\d{2}/\d{2}", lines[j + 1]) else date
                if amount is not None:
                    flows.append(CashflowRecord(
                        source="statement",
                        source_file=source_file,
                        account="富途",
                        account_no=account_no,
                        date=date,
                        settle_date=settle,
                        currency="USD",
                        direction=direction,
                        flow_type="external_or_coupon",
                        amount=amount,
                        note="",
                    ))
                    i = j + 2
                    continue
            i += 1
    return flows



def parse_cmb_bank_cashflows(text: str, source_file: str) -> list[CashflowRecord]:
    if "Current Account Activities" not in text and "Securities Settlement Account Activities" not in text:
        return []
    lines = lines_from_text(text)
    account_no = ""
    flows: list[CashflowRecord] = []
    i = 0
    current_section = ""
    while i < len(lines):
        if "Current Account Activities" in lines[i]:
            current_section = "活期"
            i += 1
            continue
        if "Securities Settlement Account Activities" in lines[i]:
            current_section = "投资结算户"
            i += 1
            continue
        if current_section and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", lines[i]):
            date = lines[i]
            sub_account = lines[i + 1] if i + 1 < len(lines) else ""
            detail = lines[i + 2] if i + 2 < len(lines) else ""
            # The PDF line order is date, sub-account, detail, optional counterparty, deposit/withdrawal, balance.
            numeric_values: list[Decimal] = []
            j = i + 3
            while j < min(i + 9, len(lines)) and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", lines[j]):
                val = number(lines[j])
                if val is not None:
                    numeric_values.append(val)
                j += 1
            if numeric_values:
                amount = numeric_values[0]
                direction = "增加" if "賣出" in detail or "汇入" in detail or "匯入" in detail or "Deposit" in detail else "减少"
                currency = "HKD" if "HKD" in sub_account or "港幣" in sub_account else "CNY" if "RMB" in sub_account or "人民幣" in sub_account else ""
                flows.append(CashflowRecord(
                    source="statement",
                    source_file=source_file,
                    account="招商",
                    account_no=account_no,
                    date=date,
                    settle_date=date,
                    currency=currency,
                    direction=direction,
                    flow_type=f"{current_section}:{detail}",
                    amount=amount,
                    note=sub_account,
                ))
            i = max(j, i + 1)
            continue
        i += 1
    return flows



def classify_cashflow(flow: CashflowRecord) -> ClassifiedCashflowRecord:
    text = f"{flow.flow_type} {flow.note}".casefold()
    category = "manual_review"
    external = "unknown"
    review = "yes"

    if any(term in text for term in ["基金申購", "基金申购", "基金贖回", "基金赎回"]):
        category, external, review = "fund_sweep", "no", "no"
    elif any(term in text for term in ["貨幣兌換", "货币兑换", "currency", "usd ->", "hkd ->", "cnh ->"]):
        category, external, review = "fx_conversion", "no", "no"
    elif any(term in text for term in ["transfer to hk stocks account", "transfer from hk stocks account", "transfer to us stocks account", "transfer from us stocks account", "universal securities account"]):
        category, external, review = "internal_account_transfer", "no", "no"
    elif any(term in text for term in ["買入證券", "买入证券", "賣出證券", "卖出证券", "佣金退款", "傭金退款", "港股ipo公開發售", "港股ipo公开发售", "ipo application", "ipo refund"]):
        category, external, review = "trade_settlement", "no", "no"
    elif any(term in text for term in ["dividends", "股息", "股權活動入款", "股权活动入款"]):
        category, external, review = "dividend_or_corporate_action", "no", "no"
    elif any(term in text for term in ["withholding tax", "adr", "費用", "费用", "月度利息扣除", "轉帳匯款費用", "转账汇款费用", "網銀異地普匯費"]):
        category, external, review = "tax_fee_or_interest", "no", "no"
    elif any(term in text for term in ["結息", "結轉存款利息", "结息", "interest"]):
        category, external, review = "interest", "no", "no"
    elif any(term in text for term in ["出入金", "銀證轉賬", "银证转账", "內地一卡通匯入", "内地一卡通汇入", "futu securities intl", "快速支付匯款", "異地匯款"]):
        category, external, review = "external_deposit_withdrawal", "yes", "yes"
    elif flow.flow_type == "external_or_coupon":
        category, external, review = "legacy_futu_cashflow", "unknown", "yes"
    elif any(term in text for term in ["公司行動", "公司行动"]):
        category, external, review = "corporate_action", "no", "yes"

    return ClassifiedCashflowRecord(
        source=flow.source,
        source_file=flow.source_file,
        account=flow.account,
        account_no=flow.account_no,
        date=flow.date,
        settle_date=flow.settle_date,
        currency=flow.currency,
        direction=flow.direction,
        flow_type=flow.flow_type,
        amount=flow.amount,
        cash_category=category,
        external_capital=external,
        review_required=review,
        note=flow.note,
    )
