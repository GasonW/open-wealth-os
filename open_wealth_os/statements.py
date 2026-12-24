"""Local statement ingestion. Decrypted text and credentials stay in memory."""
import hashlib
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from calendar import monthrange
from collections import Counter, defaultdict, deque
from pathlib import Path

from . import broker_layouts as layouts
from .accounts import statement_feeds
from .events import reconcile_events, statement_cashflows
from .storage import FinanceError, complete, decimal, iso_date, ticker
from .trades import STATEMENT, ZERO, reconcile, trade_cash_amount

CASH_CATEGORIES = {
    "fund_sweep": "FUND_SWEEP", "fx_conversion": "FX",
    "internal_account_transfer": "INTERNAL_TRANSFER",
    "trade_settlement": "TRADE_SETTLEMENT", "interest": "INTEREST",
}


def local_statement(path):
    """Stat only. Reading a macOS SF_DATALESS placeholder can block indefinitely."""
    return (not path.is_symlink() and path.is_file()
            and not getattr(path.stat(), "st_flags", 0) & 0x40000000)


def digest(path):
    checksum = hashlib.sha256()
    with Path(path).open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def fingerprint(*values):
    return hashlib.sha256(repr(values).encode()).hexdigest()


def identity(path):
    name = path.name
    period, date = layouts.date_from_filename(name)
    if name.startswith(("daily_statement_", "monthly_statement_")) or re.fullmatch(
        r"\d{16}-\d{6}(?:\d{2})?\.pdf", name
    ):
        return "futu", period, date
    if re.fullmatch(r"20\d{2}年\d{2}月结单\.pdf", name):
        return "cmb", period, date
    return "", period, date


def pdf_passwords(keychain=None, provider="", store=None):
    found = []
    names = ([f"WEALTH_OS_{provider.upper()}_PDF_PASSWORD"] if provider else []) + ["WEALTH_OS_PDF_PASSWORD"]
    for key in names:
        val = os.environ.get(key)
        if val and val not in found:
            found.append(val)
    if sys.platform == "darwin":
        cfg = {}
        if store is not None:
            cfg = {**(store.settings.get("pdf_keychain") or {}),
                   **(store.config("integrations.local").get("pdf_keychain") or {})}
        service = cfg.get("service") or "invest-broker-statement-pdf"
        accounts = list(cfg.get("accounts") or ())
        if not accounts:
            accounts = [f"{provider}-pdf-password", "pdf-password"] if provider else ["pdf-password"]
        candidates = [keychain] if keychain else [None, *(cfg.get("keychain_paths") or ())]
        for account in accounts:
            for item in candidates:
                cmd = [
                    "security", "find-generic-password",
                    "-s", service,
                    "-a", account, "-w",
                ]
                if item and Path(item).exists():
                    cmd.append(str(item))
                elif item:
                    continue
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if result.returncode == 0 and result.stdout.strip():
                    pw = result.stdout.rstrip("\r\n")
                    if pw not in found:
                        found.append(pw)
                    break
    return found


def route_account(store, provider, account=None, evidence=""):
    feeds = statement_feeds(store)
    if account:
        if account not in store.accounts or feeds.get(account, provider) != provider:
            raise FinanceError("账户与结单来源不匹配")
        return account
    candidates = [key for key, feed in feeds.items() if feed == provider]
    matches = [key for key in candidates if (number := str(store.accounts[key].get("broker_account_no") or ""))
               and re.search(r"(?<![A-Za-z0-9])" + re.escape(number) + r"(?![A-Za-z0-9])", evidence)]
    if len(matches) == 1:
        return matches[0]
    if len(candidates) == 1:
        return candidates[0]
    raise FinanceError("无法唯一确定结单账户，请提供 --account")


def manifest_index(store):
    index = {}
    for row in store.read("sources_manifest"):
        if not row["account_id"]:
            try:
                row["account_id"] = route_account(store, row["provider"], evidence=row["source_alias"])
            except FinanceError:
                pass
        index[row["account_id"], row["sha256"]] = row
    return index


def statement_key(row):
    day = re.search(r"-(\d{4}-\d{2}-\d{2})-", row["source_alias"])
    kind = row.get("statement_type") or ("daily" if day and row["type"] == "pdf" else "monthly")
    return row["account_id"], row["provider"], day[1] if day and kind == "daily" else row["period"], kind


def pdf_password(keychain=None, provider="", store=None):
    passwords = pdf_passwords(keychain, provider, store=store)
    return passwords[0] if passwords else ""


def flow_fields(provider, flow_type, note, currency, amount, category):
    clean_note = re.split(r"保證金綜合帳戶|保证金综合账户|製備日期|制备日期|客戶姓名|客户姓名", note or "", maxsplit=1)[0]
    text = f"{flow_type} {clean_note}"
    kind = CASH_CATEGORIES.get(category, "AMBIGUOUS")
    if category == "external_deposit_withdrawal" and provider == "futu":
        kind = "DEPOSIT" if amount > 0 else "WITHDRAWAL"
    sehk = re.search(r"<SEHK\s+(\d{1,5})\b", clean_note, re.I)
    if provider == "futu" and currency == "HKD" and sehk:
        code = sehk[1].zfill(5)
        if re.search(r"\b(?:scrip|handling)\s+charge\b", text, re.I):
            return "DIVIDEND_TAX", code
        if re.search(r"\bF/D\s*-|\bdividends?\b|股息", text, re.I):
            return "DIVIDEND", code
    if re.search(r"withholding tax|預扣稅|预扣税", text, re.I):
        kind = "DIVIDEND_TAX"
    elif re.search(r"dividends?|股息", text, re.I):
        kind = "DIVIDEND"
    elif re.search(r"adr fee|月度利息扣除|轉帳匯款費用|转账汇款费用", text, re.I):
        kind = "FEE"
    code = ""
    if kind in {"DIVIDEND", "DIVIDEND_TAX"}:
        if not code:
            shares_match = re.search(r"\b([A-Z][A-Z0-9.]{0,9}|\d{4,5})\s+\d+(?:\.\d+)?\s+SHARES\b", clean_note, re.I)
            paren_match = re.search(r"(?<![帳账][戶户])\(([A-Z][A-Z0-9.]{0,9}|\d{4,5})\)|\b([A-Z][A-Z0-9.]{0,9})\s*\(", clean_note)
            candidate = ""
            if shares_match:
                candidate = shares_match.group(1).upper()
            elif paren_match:
                candidate = (paren_match.group(1) or paren_match.group(2) or "").upper()
            if candidate not in {"A", "COM", "UNIT", "SHARES", "CLASS", "ORD", "INC", "LTD", "ETF", "TRUST"}:
                code = candidate
    if code.isdigit() and currency == "HKD":
        code = code.zfill(5)
    return kind, code


def parse_ipo(text, period, cash=()):
    """Recognize explicit IPO allocation rows from either synthetic blocks or Futu 資產進出 tables."""
    lines = layouts.lines_from_text(text)
    events = []
    for index, line in enumerate(lines):
        if not re.fullmatch(r"(?:新股|IPO)\s*(?:配售|中[籤签]|分配|Allotment)", line, re.I):
            continue
        block = lines[max(index - 2, 0):index + 15]
        match = re.search(r"(?:日期)[:：\s]+(20\d{2}[/-]\d{2}[/-]\d{2})", "\n".join(block))
        fields = {}
        for label, value in zip(block, block[1:]):
            fields[label.rstrip(":：")] = value
        code = fields.get("证券代码") or fields.get("證券代碼") or fields.get("股票代碼")
        qty = layouts.number(fields.get("數量") or fields.get("数量") or fields.get("獲配股數"))
        price = layouts.number(fields.get("價格") or fields.get("价格") or fields.get("發行價"))
        fee = layouts.number(fields.get("費用") or fields.get("费用") or fields.get("手續費"))
        if not match or not code or qty is None or price is None:
            continue
        day = match[1].replace("/", "-")
        if day[:7] != period:
            continue
        code, name = layouts.parse_symbol_line(code)
        events.append(layouts.TradeRecord(
            "statement", "", "富途", "", day, "", "港股", "HKD", "买入", code,
            name, abs(qty), price, qty * price, fee, None, note="IPO 配售"
        ))

    for sec in re.findall(r"(?:資產進出|资产进出)(.*?)(?:融資總覽|融资总览|期末|重要提示|\Z)", text, re.S):
        slines = layouts.lines_from_text(sec)
        i = 0
        while i < len(slines):
            if not re.fullmatch(r"20\d{2}/\d{2}/\d{2}", slines[i]):
                i += 1
                continue
            day = slines[i].replace("/", "-")
            if day[:7] != period or i + 5 >= len(slines) or slines[i + 1] not in {"增加", "存入"}:
                i += 1
                continue
            c_idx = next((k for k in range(i + 3, min(i + 10, len(slines))) if slines[k] in layouts.CURRENCIES), None)
            if c_idx is None or c_idx + 2 >= len(slines):
                i += 1
                continue
            mid_lines = slines[i + 2:c_idx]
            mid_joined = "".join(mid_lines)
            if not re.search(r"IPO|新股|配售|公開發售|公开发售", mid_joined, re.I):
                i += 1
                continue
            sym_idx = next((idx for idx, val in enumerate(mid_lines) if re.match(r"^[A-Za-z0-9.]+\(", val)), None)
            if sym_idx is None:
                i += 1
                continue
            code, name = layouts.parse_symbol_line("".join(mid_lines[sym_idx:]))
            currency = slines[c_idx]
            qty = layouts.number(slines[c_idx + 1])
            gross = layouts.number(slines[c_idx + 2])
            if not code or qty is None or gross is None or qty <= 0 or gross <= 0:
                i += 1
                continue
            qty, gross = abs(qty), abs(gross)
            price = gross / qty
            # Derive exact IPO net & fee if matching IPO cashflows are in the same period
            ipo_net_outflow = sum(
                (abs(c.amount) if c.direction in {"Out", "減少", "减少"} else -abs(c.amount))
                for c in cash
                if c.currency == currency and c.date[:7] == period
                and re.search(rf"#0*{re.escape(code.lstrip('0') or code)}\b", f"{c.flow_type} {c.note}", re.I)
            )
            fee = max(layouts.Decimal(0), ipo_net_outflow - gross) if ipo_net_outflow > 0 else layouts.Decimal(0)
            net_cf = -(gross + fee)
            events.append(layouts.TradeRecord(
                "statement", "", "富途", "", day, day,
                layouts.market_from_symbol(code, currency), currency, "买入", code,
                name, qty, price, gross, fee, net_cf, note="IPO 配售"
            ))
            i = c_idx + 3
    return events


def is_valid_empty_statement(text, provider):
    if provider == "futu":
        return any(k in text for k in ("保證金綜合帳戶", "保证金综合账户", "證券月結單", "证券月结单", "證券日結單", "证券日结单", "富途證券", "富途证券"))
    if provider == "cmb":
        return any(k in text for k in ("招商銀行", "招商银行", "月結單", "Account Summary", "Consolidated Statement"))
    return False


def extract(text, provider, period, day, source, account):
    cash, trades = [], []
    if provider == "futu":
        cash = layouts.parse_futu_cashflows(text, source, day, "")
        modern = layouts.parse_futu_new_trades(text, source, "")
        legacy = layouts.parse_futu_old_trades(text, source, day, "")
        trades = modern or legacy
        trades.extend(parse_ipo(text, period, cash))
    elif provider == "cmb":
        trades = layouts.parse_cmb_security_trades(text, source)
        cash = layouts.parse_cmb_bank_cashflows(text, source)
    else:
        raise FinanceError("无法识别结单券商")
    normalized, flows = [], []
    occurrences = Counter()
    for item in trades:
        if item.trade_date[:7] != period or (day and item.trade_date != day):
            continue
        market = item.market.replace(" ", "")
        key = fingerprint(account, market, item.code, item.side, item.trade_date,
                          item.order_id or "", str(abs(item.quantity).normalize()),
                          str(item.price.normalize()))
        occurrences[key] += 1
        normalized.append(complete(
            "trades", id=f"ST-{key[:20]}-{occurrences[key]}", trade_date=item.trade_date,
            settle_date=item.settle_date, account_id=account, market=market, code=item.code,
            side="BUY" if item.side == "买入" else "SELL", quantity=str(abs(item.quantity)),
            price=str(item.price), fee="" if item.fee is None else str(item.fee),
            net_amount="" if item.net_cashflow is None else str(item.net_cashflow),
            currency=item.currency, broker_order_id=item.order_id,
            verification_status=STATEMENT, plan_id="HIST-UNPLANNED", source=source, cost_note=item.note,
        ))
    for item in cash:
        if not item.date or item.date[:7] != period or not item.currency:
            continue
        classified = layouts.classify_cashflow(item)
        amount = -abs(item.amount) if item.direction in {"Out", "減少", "减少"} else abs(item.amount)
        kind, code = flow_fields(provider, item.flow_type, item.note, item.currency, amount, classified.cash_category)
        key_kind, key_code = kind, code
        if kind in {"DIVIDEND", "DIVIDEND_TAX"} and re.search(
            r"<SEHK\s+\d{1,5}\b", item.note or "", re.I
        ):
            key_kind, key_code = flow_fields(provider, item.flow_type, re.sub(
                r"<SEHK\s+[^>]*>", "", item.note, flags=re.I
            ), item.currency, amount, classified.cash_category)
        key = fingerprint(account, item.date, item.currency, key_kind, key_code,
                          str(amount.normalize()), item.flow_type)
        occurrences[key] += 1
        flows.append(complete(
            "cashflows", id=f"SC-{key[:20]}-{occurrences[key]}", date=item.date,
            settle_date=item.settle_date, account_id=account, currency=item.currency,
            type=kind, code=code, amount=str(amount), source=source,
            verification_status=STATEMENT, note=f"{classified.cash_category} / {item.direction}",
        ))
    if not normalized and not flows and not is_valid_empty_statement(text, provider):
        raise FinanceError("未提取到结构化项目，需检查空结单或版式")
    return normalized, flows


def flow_key(row):
    return row["date"], row["account_id"], row["currency"], decimal(row["amount"]).normalize()


def merge_cashflows(existing, incoming):
    index = {row["id"]: row for row in existing}
    upgradable = defaultdict(deque)
    provisional_fuzzy = defaultdict(list)
    for row in existing:
        if row["id"].startswith("LEG-") or row.get("verification_status", "").startswith("provisional_"):
            kind = row["type"] if row["type"] != "AMBIGUOUS" else ""
            upgradable[flow_key(row), kind].append(row["id"])
        if not row["id"].startswith("LEG-") and row.get("verification_status", "").startswith("provisional_"):
            kind = row["type"] if row["type"] != "AMBIGUOUS" else ""
            fuzzy_key = (row["account_id"], row["currency"], decimal(row["amount"]).normalize(), kind)
            provisional_fuzzy[fuzzy_key].append(row["id"])
    for row in incoming:
        if row["id"] in index:
            old = index[row["id"]]
            if (row["type"] in {"DIVIDEND", "DIVIDEND_TAX"} and row["code"] and not old["code"]
                    and old["type"] in {"", "AMBIGUOUS", row["type"]}):
                index[row["id"]] = old | {"type": row["type"], "code": row["code"]}
            continue
        key = flow_key(row)
        candidates = upgradable[key, row["type"]] or upgradable[key, ""]
        old_id = None
        if row["id"].startswith("SC-"):
            while candidates:
                cand = candidates.popleft()
                if cand in index:
                    old_id = cand
                    break
            if old_id is None:
                # Match weekend/settlement-shifted provisional_* entries within +/- 3 calendar days
                in_day = iso_date(row["date"])
                for kind_try in (row["type"], ""):
                    fkey = (row["account_id"], row["currency"], decimal(row["amount"]).normalize(), kind_try)
                    for cand in list(provisional_fuzzy.get(fkey, ())):
                        if cand not in index:
                            continue
                        if abs((in_day - iso_date(index[cand]["date"])).days) <= 3:
                            old_id = cand
                            provisional_fuzzy[fkey].remove(cand)
                            break
                    if old_id is not None:
                        break
        if old_id is not None:
            old_note = index[old_id].get("note", "")
            del index[old_id]
            if old_note and not old_id.startswith("LEG-") and old_note not in row["note"]:
                row = row | {"note": f"{row['note']}；{old_note}"}
        index[row["id"]] = row
    return sorted(index.values(), key=lambda row: (row["date"], row["id"]))



def futu_statement_snapshots(text, period, day, source, all_trades, account):
    """Extract verified ending NAV, MMF, and settled cash snapshots from a Futu statement."""
    summary = layouts.parse_futu_ending_summary(text)
    if not summary:
        return []
    snap_date = day
    if not snap_date and period and re.fullmatch(r"\d{4}-\d{2}", period):
        year, month = int(period[:4]), int(period[5:7])
        snap_date = f"{year:04d}-{month:02d}-{monthrange(year, month)[1]:02d}"
    if not snap_date:
        return []
    compact_day = snap_date.replace("-", "")
    unsettled = defaultdict(lambda: ZERO)
    for trade in all_trades:
        if trade["account_id"] != account or trade["side"] not in {"BUY", "SELL"}:
            continue
        settle = trade.get("settle_date") or trade["trade_date"]
        if trade["trade_date"] <= snap_date < settle:
            unsettled[trade["currency"]] += trade_cash_amount(trade)

    rows = []
    for ccy, nav in summary["account_net"].items():
        rows.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-PDF-{compact_day}-NET-{ccy}",
            date=snap_date, account_id=account, type="account_net",
            amount=f"{nav:.2f}", currency=ccy,
            verification_status=STATEMENT, source=source,
            note=f"结单自动提取期末资产净值（{snap_date}）",
        ))
    for ccy, mmf_amt in sorted(summary["mmf"].items()):
        if mmf_amt <= ZERO:
            continue
        rows.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-PDF-{compact_day}-MMF-{ccy}",
            date=snap_date, account_id=account, type="mmf",
            amount=f"{mmf_amt:.2f}", currency=ccy,
            verification_status=STATEMENT, source=source,
            note=f"结单自动提取期末货基余额（{snap_date}）",
        ))
    for ccy, raw_cash in sorted(summary["trade_date_cash"].items()):
        pending = unsettled.get(ccy, ZERO)
        settled_cash = raw_cash - pending
        note = (
            f"结单自动提取已交收现金（结单交易日余额 {raw_cash:.2f}，扣除未交收 {pending:+.2f}）"
            if pending != ZERO else f"结单自动提取期末现金结余（{snap_date}）"
        )
        rows.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-PDF-{compact_day}-CASH-{ccy}",
            date=snap_date, account_id=account, type="cash",
            amount=f"{settled_cash:.2f}", currency=ccy,
            verification_status=STATEMENT, source=source,
            note=note,
        ))
    return rows


def merge_statement_snapshots(existing, incoming):
    """Add official statement snapshots without duplicating existing verified_statement entries."""
    by_id = {row["id"]: row for row in existing}
    verified_keys = {
        (row["account_id"], row["date"], row["type"], row["currency"]): row["id"]
        for row in existing
        if row["verification_status"] == STATEMENT and row["type"] in {"account_net", "cash", "mmf"}
    }
    upgradable_keys = {
        (row["account_id"], row["date"], row["type"], row["currency"]): row["id"]
        for row in existing
        if row["verification_status"] != STATEMENT and row["type"] in {"account_net", "cash", "mmf"}
    }
    added = 0
    for row in incoming:
        key = (row["account_id"], row["date"], row["type"], row["currency"])
        if key in verified_keys or row["id"] in by_id:
            continue
        if key in upgradable_keys:
            del by_id[upgradable_keys.pop(key)]
        by_id[row["id"]] = row
        verified_keys[key] = row["id"]
        added += 1
    merged = sorted(by_id.values(), key=lambda r: (r["date"], r["account_id"], r["type"], r["id"]))
    return merged, added


def import_pdfs(store, path, plan_id=None, keychain=None, account=None):
    try:
        import fitz
    except ImportError:
        raise FinanceError("PDF 导入需要 PyMuPDF") from None
    path = Path(path)
    files = path.rglob("*") if path.is_dir() else [path]
    pdfs = [file for file in files if file.suffix.lower() == ".pdf" and local_statement(file)]
    if not pdfs:
        raise FinanceError("目录内没有 PDF")
    manifest = manifest_index(store)
    old_trades, old_flows = store.read("trades"), store.read("cashflows")
    old_snapshots = store.read("asset_snapshots")
    report = {
        "文件重复": 0, "文件导入": 0, "文件待核验": [],
        "新增": 0, "升级": 0, "重复": 0, "新增资金流水": 0, "新增快照": 0,
    }
    passwords_by_provider = {}
    done_statuses = {"ingested", "legacy_audited", "ignored"}
    done_shas = {row["sha256"] for row in manifest.values() if row["status"] in done_statuses}
    keys = {statement_key(row) for row in manifest.values() if row["status"] in {"ingested", "legacy_audited"}}
    extracted_snapshots = []
    for file in sorted(pdfs, key=lambda p: (bool(identity(p)[2]), identity(p)[1], p.name)):
        if not file.is_file() or file.suffix.lower() != ".pdf":
            raise FinanceError("PDF 文件不存在")
        sha = digest(file)
        provider, period, day = identity(file)
        alias = f"{provider or 'unknown'}-{day or period or 'undated'}-{sha[:12]}"
        if account:
            cur_for_acct = manifest.get((account, sha))
            pre_prov = provider or statement_feeds(store).get(account, "")
            pre_key = (account, pre_prov, day or period, "daily" if day else "monthly")
            if ((cur_for_acct and cur_for_acct["status"] in done_statuses)
                    or (period and (pre_key in keys or (account, pre_prov, period, "monthly") in keys))):
                report["文件重复"] += 1
                continue
        else:
            if sha in done_shas:
                report["文件重复"] += 1
                continue
            if provider and period:
                try:
                    pre_target = route_account(store, provider, None, file.name)
                except FinanceError:
                    pre_target = None
                if pre_target:
                    pre_key = (pre_target, provider, day or period, "daily" if day else "monthly")
                    if pre_key in keys or (pre_target, provider, period, "monthly") in keys:
                        report["文件重复"] += 1
                        continue
        target = None
        try:
            with fitz.open(file) as doc:
                if doc.needs_pass:
                    if provider not in passwords_by_provider:
                        passwords_by_provider[provider] = pdf_passwords(keychain, provider, store=store)
                    if not any(doc.authenticate(pw) for pw in passwords_by_provider[provider]):
                        raise FinanceError("PDF 解密凭证不可用或验证失败")
                content = "\n".join(page.get_text("text") for page in doc)
            if not provider and account:
                provider = statement_feeds(store).get(account, "")
            if not period:
                raise FinanceError("文件名缺少结单期间")
            target = route_account(store, provider, account, file.name + " " + content)
            key = (target, provider, day or period, "daily" if day else "monthly")
            current = manifest.get((target, sha))
            if ((current and current["status"] in done_statuses)
                    or key in keys or (target, provider, period, "monthly") in keys):
                report["文件重复"] += 1
                continue
            manifest.pop(("", sha), None)
            trades, flows = extract(content, provider, period, day, alias, target)
            if plan_id:
                for trade in trades:
                    trade["plan_id"] = plan_id
            combined, counts = reconcile(store, old_trades, trades)
        except (FinanceError, OSError, RuntimeError) as exc:
            reason = str(exc) if isinstance(exc, FinanceError) else "PDF 无法读取"
            report["文件待核验"].append({"文件": alias, "原因": reason})
            manifest[target or "", sha] = complete(
                "sources_manifest", account_id=target or "", sha256=sha, source_alias=alias, type="pdf",
                provider=provider, period=period, status="pending", note=reason,
            )
            continue
        old_trades = combined
        previous_count = len(old_flows)
        old_flows = merge_cashflows(old_flows, flows)
        report["新增资金流水"] += len(old_flows) - previous_count
        if provider == "futu":
            extracted_snapshots.extend(futu_statement_snapshots(content, period, day, alias, old_trades, target))
        manifest[target or "", sha] = complete(
            "sources_manifest", account_id=target or "", sha256=sha, source_alias=alias, type="pdf",
            provider=provider, period=period, status="ingested", trades=len(trades), cashflows=len(flows)
        )
        done_shas.add(sha)
        keys.add(key)
        report["文件导入"] += 1
        for key, count in counts.items():
            report[key] += count

    if report["文件导入"] or report["文件待核验"]:
        with store.transaction("trades", "cashflows", "asset_snapshots", "sources_manifest", "corporate_events"):
            if report["文件导入"]:
                store.write("trades", old_trades)
                store.write("cashflows", statement_cashflows(store, old_flows))
                if extracted_snapshots:
                    merged_snaps, added_snaps = merge_statement_snapshots(old_snapshots, extracted_snapshots)
                    if added_snaps:
                        store.write("asset_snapshots", merged_snaps)
                        report["新增快照"] = added_snaps
            store.write("sources_manifest", sorted(manifest.values(), key=lambda row: (row["period"], row["sha256"])))
            reconcile_events(store)
    else:
        reconcile_events(store)
    return report


ZHANGLE_CURRENCIES = {"人民币": "CNY", "美元": "USD", "港币": "HKD", "港元": "HKD"}


def _compact(value):
    return re.sub(r"\s+", "", str(value or ""))


def _ymd_cn(raw):
    text = _compact(raw)
    if re.fullmatch(r"\d{8}", text):
        return iso_date(f"{text[:4]}-{text[4:6]}-{text[6:8]}").isoformat()
    m = re.fullmatch(r"(\d{4})年(\d{2})月(\d{2})日", text)
    if m:
        return iso_date(f"{m[1]}-{m[2]}-{m[3]}").isoformat()
    return iso_date(text).isoformat()


def _xlsx_rows(file_path):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(file_path) as zf:
        strings = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.findall("m:si", ns):
                strings.append("".join(t.text or "" for t in si.findall(".//m:t", ns)))
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row in sheet.findall(".//m:sheetData/m:row", ns):
            cells = {}
            for c in row.findall("m:c", ns):
                ref = re.match(r"([A-Z]+)", c.attrib.get("r", ""))
                col = 0
                for ch in (ref.group(1) if ref else "A"):
                    col = col * 26 + (ord(ch) - 64)
                kind = c.attrib.get("t")
                v_el = c.find("m:v", ns)
                if kind == "inlineStr":
                    val = "".join(x.text or "" for x in c.findall(".//m:t", ns))
                elif v_el is None or v_el.text is None:
                    val = ""
                elif kind == "s":
                    val = strings[int(v_el.text)]
                else:
                    val = v_el.text
                if val.strip():
                    cells[col] = val.strip()
            rows.append(cells)
        return rows


def parse_zhangle_xlsx(file_path, source_alias, account):
    rows = _xlsx_rows(file_path)
    title_found = any("普通账户电子对账单" in _compact(v) for r in rows[:6] for v in r.values())
    if not title_found:
        raise FinanceError("非华泰涨乐普通账户电子对账单格式")
    period_start = period_end = ""
    for r in rows[:10]:
        joined = " ".join(r.values())
        m = re.search(r"(\d{4}年\d{2}月\d{2}日)\s*-\s*(\d{4}年\d{2}月\d{2}日)", joined)
        if m:
            period_start, period_end = _ymd_cn(m[1]), _ymd_cn(m[2])
            break
    if not period_end:
        raise FinanceError("对账单缺少账单周期")

    section = ""
    headers = {}
    cash_balance = total_assets = mmf_total = stock_total = ZERO
    flow_rows, stock_rows, fund_rows = [], [], []

    for r in rows:
        if not r:
            continue
        first = _compact(r.get(1, ""))
        if first in {"总资产", "流水明细", "股票持仓", "基金持仓", "配号信息"} or first.startswith("声明："):
            section = first
            headers = {}
            continue
        if section == "总资产":
            if first == "资产":
                headers = {_compact(v): k for k, v in r.items()}
            elif first == "资金余额" and "人民币" in headers:
                cash_balance = decimal(_compact(r.get(headers["人民币"], "0")))
            elif first == "资产总值" and "人民币" in headers:
                total_assets = decimal(_compact(r.get(headers["人民币"], "0")))
        elif section == "流水明细":
            if first == "日期":
                headers = {_compact(v): k for k, v in r.items()}
            elif first == "合计" or not first:
                if first == "合计":
                    section = ""
            elif headers and re.fullmatch(r"\d{8}", first):
                flow_rows.append({name: r.get(col, "") for name, col in headers.items()})
        elif section == "股票持仓":
            if first == "日期":
                headers = {_compact(v): k for k, v in r.items()}
            elif first == "合计":
                section = ""
            elif headers and re.fullmatch(r"\d{8}", first):
                stock_rows.append({name: r.get(col, "") for name, col in headers.items()})
        elif section == "基金持仓":
            if first == "基金代码":
                headers = {_compact(v): k for k, v in r.items()}
            elif first == "合计":
                section = ""
            elif headers and first:
                fund_rows.append({name: r.get(col, "") for name, col in headers.items()})

    mmf_codes = set()
    for fr in fund_rows:
        fcode = _compact(fr.get("基金代码"))
        fname = _compact(fr.get("基金名称"))
        fval = decimal(_compact(fr.get("参考市值") or "0"))
        if "货币" in fname:
            mmf_codes.add(fcode)
            mmf_total += fval

    trades, flows = [], []
    trade_occ, flow_occ = Counter(), Counter()
    dividend_codes = set()
    last_sold_div_code = ""

    for item in flow_rows:
        day = _ymd_cn(item["日期"])
        curr = ZHANGLE_CURRENCIES.get(_compact(item.get("币种")), "")
        if curr != "CNY":
            raise FinanceError(f"暂不支持的涨乐对账单币种 {item.get('币种')!r}")
        raw_code = _compact(item.get("证券代码"))
        name = _compact(item.get("证券名称"))
        summary = _compact(item.get("摘要"))
        qty = decimal(_compact(item.get("成交数量") or "0"))
        price = decimal(_compact(item.get("成交均价") or "0"))
        fee = (
            decimal(_compact(item.get("佣金") or "0"))
            + decimal(_compact(item.get("印花税") or "0"))
            + decimal(_compact(item.get("其他费") or "0"))
        )
        net = decimal(_compact(item.get("发生金额") or "0"))

        if summary in {"转存管转出", "转存管转入"} and net == ZERO:
            continue
        if summary in {"申购确认", "赎回确认"} and (raw_code in mmf_codes or "货币" in name):
            continue
        if summary in {"证券买入", "证券卖出"}:
            side = "BUY" if summary == "证券买入" else "SELL"
            code = ticker(raw_code, "A股")
            if side == "SELL" and code in dividend_codes:
                last_sold_div_code = code
            tkey = fingerprint(account, day, "A股", code, side, str(qty.normalize()), str(price.normalize()), str(net.normalize()))
            trade_occ[tkey] += 1
            trades.append(complete(
                "trades",
                id=f"ST-{tkey[:20]}-{trade_occ[tkey]}",
                trade_date=day,
                settle_date=day,
                account_id=account,
                market="A股",
                code=code,
                side=side,
                quantity=format(qty.normalize(), "f"),
                price=format(price.normalize(), "f"),
                currency="CNY",
                fee=format(fee.normalize(), "f"),
                net_amount=str(net),
                verification_status=STATEMENT,
                plan_id="HIST-UNPLANNED",
                source=source_alias,
            ))
            continue

        fkind = fcode = ""
        famount = net
        fnote = summary
        if summary == "银行转存":
            fkind, fnote = "DEPOSIT", "external_deposit_withdrawal / 银行转存"
        elif summary == "银行转取":
            fkind, fnote = "WITHDRAWAL", "external_deposit_withdrawal / 银行转取"
        elif summary == "股息入帐":
            fkind = "DIVIDEND"
            fcode = ticker(raw_code, "A股")
            dividend_codes.add(fcode)
            fnote = f"dividend_or_corporate_action / {name}股息入帐"
        elif summary == "股息红利税补缴":
            fkind = "DIVIDEND_TAX"
            fcode = ticker(raw_code, "A股") if raw_code else last_sold_div_code
            fnote = "tax_fee_or_interest / 股息红利税补缴"
        elif summary == "利息归本":
            fkind, fnote = "INTEREST", "interest / 利息归本"
        elif summary == "红利发放" and net == ZERO and qty > ZERO and (raw_code in mmf_codes or "货币" in name):
            fkind, famount, fnote = "INTEREST", qty, f"interest / {name}收益结转"
        else:
            raise FinanceError(f"未识别的涨乐流水摘要 {summary!r} ({day})")

        fkey = fingerprint(account, day, "CNY", fkind, fcode, str(famount.normalize()), summary)
        flow_occ[fkey] += 1
        flows.append(complete(
            "cashflows",
            id=f"SC-{fkey[:20]}-{flow_occ[fkey]}",
            date=day,
            settle_date=day,
            account_id=account,
            currency="CNY",
            type=fkind,
            code=fcode,
            amount=str(famount),
            verification_status=STATEMENT,
            source=source_alias,
            note=fnote,
        ))

    ymd = period_end.replace("-", "")
    snapshots = []
    for sr in stock_rows:
        code = ticker(_compact(sr["股票代码"]), "A股")
        qty = decimal(_compact(sr["持仓数"]), positive=True)
        mkt_val = decimal(_compact(sr["市值"]))
        cost_p = _compact(sr.get("成本价"))
        sday = _ymd_cn(sr["日期"])
        stock_total += mkt_val
        snapshots.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-{sday.replace('-', '')}-{code}",
            date=sday,
            account_id=account,
            type="holding",
            code=code,
            quantity=format(qty.normalize(), "f"),
            amount=str(mkt_val),
            currency="CNY",
            verification_status=STATEMENT,
            source=source_alias,
            note=f"电子对账单成本价 {cost_p}" if cost_p else "电子对账单持仓",
        ))
    for kind, amount, label in (("cash", cash_balance, "资金余额"), ("mmf", mmf_total, "货币基金")):
        snapshots.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-{ymd}-{kind.upper()}",
            date=period_end,
            account_id=account,
            type=kind,
            amount=str(amount),
            currency="CNY",
            verification_status=STATEMENT,
            source=source_alias,
            note=f"{label}，已包含于账户净值",
        ))
    if total_assets > ZERO:
        snapshots.append(complete(
            "asset_snapshots",
            id=f"SNAP-{account}-{ymd}-NET",
            date=period_end,
            account_id=account,
            type="account_net",
            amount=str(total_assets),
            currency="CNY",
            verification_status=STATEMENT,
            source=source_alias,
            note=f"电子对账单资产总值（股票 {stock_total:.2f} + 货币基金 {mmf_total:.2f} + 资金余额 {cash_balance:.2f}）",
        ))
    return f"{period_start}..{period_end}", period_end, trades, flows, snapshots


def import_zhangle_xlsx(store, path, plan_id=None, account=None):
    path = Path(path)
    files = sorted(path.rglob("*.xlsx")) if path.is_dir() else [path]
    if not files:
        raise FinanceError("未找到对账单 xlsx 文件")
    manifest = manifest_index(store)
    old_trades, old_flows = store.read("trades"), store.read("cashflows")
    report = {"文件重复": 0, "文件导入": 0, "文件待核验": [], "新增": 0, "升级": 0, "重复": 0, "快照更新": 0}
    pending_snapshots = []
    for file in files:
        if not file.is_file() or file.suffix.lower() != ".xlsx":
            raise FinanceError("xlsx 对账单文件不存在")
        sha = digest(file)
        evidence = file.name
        if not account and list(statement_feeds(store).values()).count("zhangle") > 1:
            evidence += " " + " ".join(str(v) for row in _xlsx_rows(file)[:10] for v in row.values())
        target = route_account(store, "zhangle", account, evidence)
        current = manifest.get((target, sha))
        if current and current["status"] in {"ingested", "legacy_audited", "ignored"}:
            report["文件重复"] += 1
            continue
        prelim_alias = f"zhangle-{sha[:12]}"
        try:
            period, period_end, trades, flows, snapshots = parse_zhangle_xlsx(file, prelim_alias, target)
            if any(statement_key(r) == (target, "zhangle", period, "monthly")
                   and r["status"] in {"ingested", "legacy_audited"} for r in manifest.values()):
                report["文件重复"] += 1
                continue
            alias = f"zhangle-{period_end}-{sha[:12]}"
            trades = [t | {"source": alias, "plan_id": plan_id or t["plan_id"]} for t in trades]
            flows = [f | {"source": alias} for f in flows]
            snapshots = [s | {"source": alias} for s in snapshots]
            combined, counts = reconcile(store, old_trades, trades)
        except (FinanceError, OSError, zipfile.BadZipFile, ET.ParseError) as exc:
            reason = str(exc) if isinstance(exc, FinanceError) else "xlsx 对账单无法解析"
            report["文件待核验"].append({"文件": prelim_alias, "原因": reason})
            manifest[target or "", sha] = complete(
                "sources_manifest", account_id=target or "", sha256=sha, source_alias=prelim_alias, type="xlsx",
                provider="zhangle", period="", status="pending", note=reason,
            )
            continue
        old_trades = combined
        old_flows = merge_cashflows(old_flows, flows)
        pending_snapshots.extend(snapshots)
        manifest[target or "", sha] = complete(
            "sources_manifest", account_id=target or "", sha256=sha, source_alias=alias, type="xlsx",
            provider="zhangle", period=period, status="ingested", trades=len(trades), cashflows=len(flows),
        )
        report["文件导入"] += 1
        for key, count in counts.items():
            report[key] += count
    if report["文件导入"] or report["文件待核验"]:
        with store.transaction("trades", "cashflows", "sources_manifest", "asset_snapshots", "corporate_events"):
            if report["文件导入"]:
                store.write("trades", old_trades)
                store.write("cashflows", statement_cashflows(store, old_flows))
                snapshots = {r["id"]: r for r in store.read("asset_snapshots")}
                snapshots.update({r["id"]: r for r in pending_snapshots})
                store.write("asset_snapshots", list(snapshots.values()))
                report["快照更新"] = len(pending_snapshots)
            store.write("sources_manifest", sorted(manifest.values(), key=statement_key))
            reconcile_events(store)
    return report
