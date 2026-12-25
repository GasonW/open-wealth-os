"""Text storage, shared validation and atomic file replacement."""
from __future__ import annotations

import csv
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import threading
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = Path("01_财务看板")
INVEST = Path("02_投资与决策")
PLANS = INVEST / "01_决策与复盘"
RESEARCH = INVEST / "02_研究与想法"
PRINCIPLES = INVEST / "03_体系与原则"
EXTERNAL = INVEST / "04_外部资料"
BOOK = INVEST / "00_交易与资金台账"
EXPENSES = Path("20_日常记账")
HOUSEHOLD = Path("03_家庭保单")
SYSTEM = Path("99_系统与配置")

FIELDS = {name: keys.split() for name, keys in {
    "expenses": "id date type category subcategory amount currency account_id note source",
    "trades": "id trade_date settle_date account_id market code side quantity price currency fee net_amount broker_order_id verification_status plan_id source cost_note reason review strategy planned error_type improvement backup_comments",
    "cashflows": "id date settle_date account_id currency type code amount group_id verification_status source note market",
    "fund_cashflows": "id date account_id product type amount_cny source note",
    "corporate_events": "id market code account_id event_type status announce_date ex_date pay_date per_share currency shares gross_amount net_estimate matched_cashflow_id source note",
    "corporate_actions": "date code market type ratio source",
    "fx_rates": "date currency base_currency rate source",
    "price_quotes": "as_of_date code market currency price source",
    "benchmark_quotes": "date benchmark_id symbol currency adj_close source",
    "asset_snapshots": "id date account_id type code quantity amount currency verification_status source note owner market",
    "pending_reconciliations": "id created_at account_id target kind impact_cny reason due_date status resolved_at note",
    "insurance_policies": "id member category product coverage annual_premium currency renewal_date status gap detail source",
    "sources_manifest": "sha256 source_alias type provider period status trades cashflows note account_id",
    "opening_balances": "id date account_id kind market code currency quantity unit_cost total_cost opening_value verification_status superseded_by source note",
    "wealth_holdings": "id account_id sub_account name category asset_class valuation_mode fund_code quote_code shares gold_grams cost_amount value_amount cum_pnl_amount return_pct currency status as_of lookthrough_json note",
}.items()}

TABLES = ("expenses", "insurance_policies", "asset_snapshots")
ACCOUNTS_PENDING = "UNASSIGNED"
CURRENCIES = {"CNY", "HKD", "USD", "CNH", "JPY", "SGD", "EUR", "AUD", "CAD", "GBP"}
MARKETS = {"美股": "USD", "港股": "HKD", "A股": "CNY", "基金": "CNY", "黄金": "CNY"}


class FinanceError(ValueError):
    pass


def iso_date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (ValueError, TypeError):
        raise FinanceError(f"无效日期 {value!r}，需要 YYYY-MM-DD") from None


RELATIVE_DAYS = {
    "today": 0, "今天": 0, "今日": 0,
    "yesterday": 1, "昨天": 1, "昨日": 1,
    "前天": 2, "前日": 2,
    "大前天": 3,
}


def parse_date(value, today=None, date_aliases=None):
    value = str(value).strip()
    today = today or date.today()
    key = value.lower()
    mapping = RELATIVE_DAYS if date_aliases is None else date_aliases
    if key in mapping:
        return (today - timedelta(days=int(mapping[key]))).isoformat()
    if value in mapping:
        return (today - timedelta(days=int(mapping[value]))).isoformat()
    ymd = re.fullmatch(r"(\d{4})(?:[/.]|年)(\d{1,2})(?:[/.]|月)(\d{1,2})[日号]?", value)
    if ymd:
        year, month, day = ymd.groups()
        value = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    else:
        md = re.fullmatch(r"(\d{1,2})月(\d{1,2})[日号]?", value)
        if md:
            month, day = md.groups()
            value = f"{today.year}-{month.zfill(2)}-{day.zfill(2)}"
    return iso_date(value).isoformat()


def icloud_pending(path):
    return not path.exists() and path.with_name(f".{path.name}.icloud").is_file()


def icloud_warning(path):
    return f"iCloud 文件尚未下载到本地：{path}"


def icloud_conflict(path):
    match = re.fullmatch(r"(.+) (\d+)(\.(?:md|base|html))", path.name, re.I)
    if not match:
        return False
    original = path.with_name(match[1] + match[3])
    return original.is_file() or icloud_pending(original)


def icloud_files(base, *, download=False, include=None):
    pending = set()
    conflicts = set()
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if any(part.startswith(".") for part in rel.parts[:-1]):
            continue
        match = re.fullmatch(r"\.(.+\.(?:md|base|html))\.icloud", path.name, re.I)
        if match:
            original = path.with_name(match[1])
            if (include is None or include(original.relative_to(base))) and icloud_pending(original):
                pending.add(original)
        elif icloud_conflict(path):
            conflicts.add(rel)
    brctl = shutil.which("brctl") if download and pending and sys.platform == "darwin" else None
    if brctl:
        deadline = time.monotonic() + 2
        for path in sorted(pending):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                subprocess.run([brctl, "download", str(path)], timeout=remaining,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except (OSError, subprocess.TimeoutExpired):
                break
        while time.monotonic() < deadline and any(map(icloud_pending, pending)):
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
    return {path.relative_to(base) for path in pending if icloud_pending(path)}, conflicts


def decimal(value, *, positive=False, nonnegative=False):
    try:
        number = Decimal(str(value))
        if (not number.is_finite() or (positive and number <= 0)
                or (nonnegative and number < 0)):
            raise InvalidOperation
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise FinanceError(f"无效金额、数量或比例 {value!r}") from None


def ticker(value, market):
    value = str(value).strip().upper()
    if market == "港股" and re.fullmatch(r"\d{1,5}", value):
        return value.zfill(5)
    if market == "A股" and re.fullmatch(r"\d{1,6}", value):
        return value.zfill(6)
    if market == "美股" and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", value):
        return value
    if market in {"基金", "黄金"} and re.fullmatch(r"[A-Z0-9.-]{1,20}", value):
        return value
    raise FinanceError(f"市场与证券代码不匹配 {market} {value}")


def atomic_write(path, content):
    if icloud_pending(path):
        raise FinanceError(icloud_warning(path))
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def resolve_workspace(workspace=None):
    explicit = workspace or os.environ.get("WEALTH_OS_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    cwd = Path.cwd()
    for folder in (cwd, *cwd.parents):
        if (folder / ".wealth-os.json").is_file():
            return folder
    current = Path.home() / ".config/open-wealth-os/current"
    if current.is_dir():
        return current.resolve()
    if current.is_file() and (saved := current.read_text().strip()):
        return Path(saved).expanduser().resolve()
    for folder in dict.fromkeys((cwd, *cwd.parents, ROOT)):
        if (folder / "config").is_dir() and (folder / "ledger").is_dir():
            return folder
    raise FinanceError("未找到工作区，请提供 --workspace 或 WEALTH_OS_HOME")


class Store:
    def __init__(self, root=None, vault=None, *, _inherited_lock=None, readonly=False):
        self.readonly = readonly
        self.root = resolve_workspace(root)
        if not (self.root / "config").is_dir():
            raise FinanceError("工作区缺少 config 目录，请先复制空白模板")
        self._lock_fd = _inherited_lock
        self._owner = threading.get_ident() if _inherited_lock is not None else None
        if _inherited_lock is not None and not os.path.samestat(os.fstat(_inherited_lock), self.root.stat()):
            raise FinanceError("继承锁不属于当前工作区")
        self._transaction = None
        self.state = self.root / "state"
        self.journal = self.state / ".tx-journal.json"
        with self.lock():
            self.reload_config()
        local = self.root / "vault"
        configured = self.settings.get("obsidian_root")
        selected = vault or (configured and (os.environ.get("WEALTH_OS_VAULT") or configured))
        path = Path(selected).expanduser() if selected else local
        if not path.is_absolute():
            path = self.root / path
        self.vault = path.resolve() if path.is_dir() else local
        self.mirror_vault = local if self.vault != local else None
        if not readonly:
            local.mkdir(exist_ok=True)

    def reload_config(self):
        from .accounts import household, normalize_accounts
        self.settings = household(self)
        self.accounts = normalize_accounts(self, self.config("accounts"))
        self.categories = self.config("categories")
        self.assets = self.config("assets")
        self.market_calendar = self.config("market_calendar")
        self.aliases = self.load_aliases()

    def config(self, name):
        for suffix in ("json", "yaml"):
            path = self.root / "config" / f"{name}.{suffix}"
            if path.is_file():
                try:
                    return json.loads(path.read_text(encoding="utf-8-sig"))
                except json.JSONDecodeError as exc:
                    raise FinanceError(f"{path.name} 第 {exc.lineno} 行第 {exc.colno} 列格式错误，旧版 yaml 也需使用 JSON 语法") from None
        return {}

    def load_aliases(self):
        data = self.config("aliases")
        return {
            "category_aliases": dict(data.get("category_aliases") or {}),
            "date_aliases": {str(k): int(v) for k, v in (data.get("date_aliases") or RELATIVE_DAYS).items()},
        }

    @property
    def category_aliases(self):
        return dict(self.aliases.get("category_aliases") or {})

    @property
    def date_aliases(self):
        return dict(self.aliases.get("date_aliases") or RELATIVE_DAYS)

    def save_aliases(self, data):
        cleaned = {
            "category_aliases": dict(sorted((data.get("category_aliases") or {}).items())),
            "date_aliases": {k: int(v) for k, v in sorted((data.get("date_aliases") or {}).items())},
        }
        atomic_write(
            self.root / "config" / "aliases.json",
            json.dumps(cleaned, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        self.aliases = cleaned
        return cleaned

    @contextmanager
    def lock(self, timeout=3):
        if self._owner == threading.get_ident():
            yield
            return
        descriptor = os.open(self.root, os.O_RDONLY)
        try:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise FinanceError("工作区正在使用中") from None
                    time.sleep(0.05)
            self._lock_fd = descriptor
            self._owner = threading.get_ident()
            if self.readonly and self.journal.exists():
                raise FinanceError("有待恢复的事务，请先正常打开工作区")
            if not self.readonly:
                self._recover()
            yield
        finally:
            if self._lock_fd == descriptor:
                self._lock_fd = self._owner = None
            os.close(descriptor)

    def _transaction_file(self, name):
        if name == "accounts":
            return self.root / "config/accounts.json", ".tx-backup/accounts.json"
        if name not in FIELDS:
            raise FinanceError(f"未知账本表 {name}")
        return self.root / "ledger" / f"{name}.csv", f".tx-backup/{name}.csv"

    def _recover(self):
        if not self.journal.exists():
            return
        tx = json.loads(self.journal.read_text())
        if tx["status"] not in {"prepared", "committed"}:
            raise FinanceError("事务日志状态异常")
        for name, backup in tx["files"].items():
            path, expected = self._transaction_file(name)
            if backup not in (None, expected):
                raise FinanceError("事务日志路径异常")
            if tx["status"] == "prepared":
                if backup is None:
                    path.unlink(missing_ok=True)
                    if path.parent.exists():
                        sync_directory(path.parent)
                else:
                    atomic_write(path, (self.state / backup).read_bytes())
        # Publish batch metadata only after every ledger write is durable.
        if tx["status"] == "committed" and tx.get("batch"):
            batch = tx["batch"]
            if not re.fullmatch("[a-f0-9]{32}", batch["batch_id"]):
                raise FinanceError("批次编号异常")
            atomic_write(self.state / "staging" / (batch["batch_id"] + ".json"),
                         json.dumps(batch, ensure_ascii=False, indent=2) + "\n")
        self.journal.unlink()
        sync_directory(self.state)
        self._cleanup()

    def _cleanup(self):
        for name in (*FIELDS, "accounts"):
            (self.state / self._transaction_file(name)[1]).unlink(missing_ok=True)

    @contextmanager
    def transaction(self, *names, batch=None):
        if self.readonly:
            raise FinanceError("只读账本不可启动写事务")
        with self.lock(timeout=20):
            if self._transaction is not None:
                raise FinanceError("不支持嵌套事务")
            files = {}
            self.state.mkdir(exist_ok=True)
            sync_directory(self.root)
            for name in dict.fromkeys(names):
                path, backup = self._transaction_file(name)
                files[name] = backup if path.exists() else None
                if files[name]:
                    atomic_write(self.state / files[name], path.read_bytes())
            atomic_write(self.journal, json.dumps(dict(status="prepared", files=files)))
            self._transaction = files
            try:
                yield
                atomic_write(self.journal, json.dumps(dict(status="committed", files=files, batch=batch)))
            finally:
                self._transaction = None
                self._recover()

    def read(self, name):
        if name not in FIELDS:
            raise FinanceError(f"未知账本表 {name}")
        path = self.root / "ledger" / f"{name}.csv"
        if not path.exists():
            if name == "wealth_holdings":
                from .wealth import legacy_holdings
                return legacy_holdings(self)
            return []
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            optional = {"asset_snapshots": {"owner", "market"}, "cashflows": {"market"},
                        "sources_manifest": {"account_id"}}.get(name, set())
            header = reader.fieldnames or []
            if len(header) != len(set(header)) or set(header) - set(FIELDS[name]) or set(FIELDS[name]) - set(header) - optional:
                raise FinanceError(f"{path.name} 列定义不符")
            rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise FinanceError(f"{path.name} 存在缺列或多列")
        return [complete(name, **r) for r in rows]

    def write(self, name, rows):
        if self.readonly:
            raise FinanceError("只读账本不可写入")
        if name not in FIELDS:
            raise FinanceError(f"未知账本表 {name}")
        if self._transaction is not None and name not in self._transaction:
            raise FinanceError(f"表 {name} 未登记到事务")
        fp = io.StringIO(newline="")
        writer = csv.DictWriter(fp, fieldnames=FIELDS[name], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        with self.lock():
            atomic_write(self.root / "ledger" / f"{name}.csv", fp.getvalue())

    def account_currency(self, account, currency):
        if account not in self.accounts or currency not in self.accounts[account]["currencies"]:
            raise FinanceError(f"账户与币种不匹配 {account} {currency}")


def complete(table_name, **values):
    return dict.fromkeys(FIELDS[table_name], "") | values


def unique(rows, key="id"):
    index = {}
    for row in rows:
        ident = row[key]
        if not ident or ident in index:
            raise FinanceError(f"重复或空白的 {key} {ident!r}")
        index[ident] = row
    return index


def md_cell(value):
    return str(value).replace("&", "&amp;").replace("\\", "&#92;").replace("|", "&#124;").replace("\r", "&#13;").replace("\n", "&#10;")


def table(headers, rows):
    def line(row):
        return "| " + " | ".join(map(md_cell, row)) + " |\n"
    return line(headers) + line(["---"] * len(headers)) + "".join(line(row) for row in rows)
