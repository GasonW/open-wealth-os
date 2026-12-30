"""Workspace bootstrap and validated configuration changes."""
import json
import re
import shutil
import site
import sys
from datetime import date, timedelta
from pathlib import Path

from .accounts import defaults, normalize_accounts
from .market import BENCHMARKS, yahoo_symbol
from .storage import (CURRENCIES, MARKETS, ROOT, FinanceError, Store, atomic_write,
                      complete, decimal, ticker)

TEMPLATE = ROOT / "templates/workspace"
if not TEMPLATE.is_dir():
    for prefix in (sys.prefix, site.getuserbase(), ROOT):
        TEMPLATE = Path(prefix) / "share/open-wealth-os/workspace"
        if TEMPLATE.is_dir():
            break


def write_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def set_default(root):
    root = Path(root).expanduser().resolve()
    if not (root / ".wealth-os.json").is_file() or not (root / "ledger").is_dir():
        raise FinanceError("目标不是已初始化的工作区")
    Store(root, vault=root / "vault")
    atomic_write(Path.home() / ".config/open-wealth-os/current", str(root) + "\n")
    return {"workspace": str(root)}


def initialize(directory, demo=False, use=False, obsidian=None):
    from .onboarding import onboard
    from .reports import build

    root = directory.expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise FinanceError("初始化需要一个空目录")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copytree(TEMPLATE, root, dirs_exist_ok=True)
    if obsidian:
        from .storage import REPORTS, INVEST, HOUSEHOLD, SYSTEM
        obsidian = obsidian.expanduser().resolve()
        for folder in (REPORTS, INVEST, HOUSEHOLD, SYSTEM):
            (obsidian / folder).mkdir(parents=True, exist_ok=True)
        landing = obsidian / "00_首页.md"
        if not landing.exists():
            atomic_write(landing, "# 家庭财务\n\n[[01_财务看板/财务看板.html|家庭财务看板]]\n")
        settings = root / "config/household.json"
        write_json(settings, json.loads(settings.read_text()) | {"obsidian_root": str(obsidian)})
    store = Store(root, vault=obsidian)
    result = dict(workspace=str(root), demo=demo)
    with store.lock():
        if demo:
            seed_demo(store)
        onboard(store, "status")
        result["build"] = build(store)
        result["首页"] = result["build"]["首页"]
    if use:
        set_default(root)
    return result


def seed_demo(store):
    today = date.today()
    start = str(today - timedelta(days=90))
    end = str(today)
    settings = store.settings
    settings.update(benchmarks=["CSI300"], insured_members=["self"])
    settings["enabled_modules"].update(expenses=True, insurance=True)
    accounts = normalize_accounts(store, {
        "rain": dict(name="雨滴银行", kind="bank"),
        "star": dict(name="星云证券", kind="brokerage"),
        "leaf": dict(name="绿叶理财", kind="fund_platform"),
    })
    write_json(store.root / "config/household.json", settings)
    write_json(store.root / "config/accounts.json", accounts)
    write_json(store.root / "config/assets.json", {"A股:699998": dict(
        standard_name="演示样本甲", market="A股", code="699998", currency="CNY", yahoo_symbol="")})
    store.reload_config()

    def row(name, **fields):
        return complete(name, currency="CNY", source="synthetic", **fields)

    verified = dict(verification_status="verified_statement")
    rows = {
        "asset_snapshots": [
            row("asset_snapshots", id=f"{acct}-{kind}", account_id=acct, date=end, type=kind, amount=amount, **verified)
            for acct, kind, amount in (("rain", "cash", "40000"), ("star", "account_net", "21490"),
                                       ("star", "cash", "9990"))],
        "cashflows": [row("cashflows", id="d1", account_id="star", date=start, type="DEPOSIT",
                          amount="20000", **verified)],
        "trades": [row("trades", id="t1", trade_date=start, account_id="star", market="A股", code="699998",
                       side="BUY", quantity="1000", price="10", fee="10", **verified)],
        "price_quotes": [row("price_quotes", as_of_date=end, code="699998", market="A股", price="11.5")],
        "benchmark_quotes": [row("benchmark_quotes", date=d, benchmark_id="CSI300", symbol="510300.SS",
                                 adj_close=p) for d, p in ((start, "4"), (end, "4.1"))],
        "wealth_holdings": [complete("wealth_holdings", id="w1", account_id="leaf", name="演示稳健组合",
                                     asset_class="债券固收", valuation_mode="manual_value", value_amount="8100",
                                     cost_amount="8000", currency="CNY", as_of=end)],
        "opening_balances": [row("opening_balances", id="b1", account_id="leaf", kind="account_nav",
                                 opening_value="8000", date=start, **verified)],
        "expenses": [row("expenses", id="e1", date=end, type="expense", category="餐饮", subcategory="三餐",
                         account_id="rain", amount="25", note="演示午餐")],
        "insurance_policies": [row("insurance_policies", id="p1", member="self", category="意外险",
                                   product="演示保障", status="生效", annual_premium="100",
                                   renewal_date=str(today + timedelta(days=80)))],
    }
    with store.transaction(*rows):
        for name, records in rows.items():
            store.write(name, records)


def split(values):
    return [s.strip() for v in values for s in v.split(",") if s.strip()]


def configure(store, args):
    group, op = args.command, args.operation
    settings = store.settings.copy()
    policy = store.config("cashflow_policy")
    if op in {"list", "show"}:
        if group == "config":
            return settings | {k: policy.get(k) for k in ("target_allocation", "target_cash_buffer_months")}
        if group == "member":
            return {k: settings[k] for k in ("members", "insured_members")}
        key = group + "s"
        return {key: getattr(store, key)}

    def save(name, value):
        write_json(store.root / "config" / (name + ".json"), value)

    if group in {"account", "member"}:
        key = args.id or args.key or ""
        if not re.fullmatch(r"[\w-]{1,64}", key) or key == "all" or (args.id and args.key):
            raise FinanceError("请指定一个合法 ID")
        members = {m["id"]: m for m in settings["members"]}
        entries = members if group == "member" else store.accounts.copy()
        if (op == "add") == (key in entries):
            raise FinanceError("ID 已存在或待更新的 ID 未登记")
        if group == "member":
            item = dict(id=key, name=key, role="member") | members.get(key, {})
            item.update({k: getattr(args, k) for k in ("name", "role") if getattr(args, k) is not None})
            members[key] = item
            insured = list(settings["insured_members"])
            if args.insured and key not in insured:
                insured.append(key)
            if args.insured is False and key in insured:
                if any(p["member"] == key for p in store.read("insurance_policies")):
                    raise FinanceError("已有保单引用该成员")
                insured.remove(key)
            settings.update(members=list(members.values()), insured_members=insured)
            save("household", settings)
        else:
            item = entries.get(key, {"kind": "other"}).copy()
            for field in ("name", "owner", "kind", "accounting_mode", "statement_provider", "broker_account_no",
                          "freshness_days", "include_in_networth", "include_in_portfolio"):
                if getattr(args, field) is not None:
                    item[field] = getattr(args, field)
            for field in ("currencies", "aliases", "default_expense_for"):
                if getattr(args, field) is not None:
                    item[field] = split(getattr(args, field))
            entries[key] = item
            entries = normalize_accounts(store, entries)
            item = entries[key]
            currencies = set(item["currencies"])
            if (not currencies or not currencies <= CURRENCIES or not set(item["default_expense_for"]) <= currencies
                    or (item["freshness_days"] is not None and item["freshness_days"] <= 0)):
                raise FinanceError("请核对账户币种、默认记账币种与保鲜天数")
            if args.currencies is not None and op == "update":
                for name in ("trades", "opening_balances", "asset_snapshots", "wealth_holdings", "cashflows", "expenses"):
                    if any(r["account_id"] == key and r["currency"] not in currencies for r in store.read(name)):
                        raise FinanceError("不能删除已有账目使用的币种")
            save("accounts", entries)
    elif group == "asset":
        market = args.market
        code = ticker(args.code or args.key or "", market)
        key = f"{market}:{code}"
        if key in store.assets:
            raise FinanceError("该市场已登记此代码")
        item = dict(market=market, code=code, currency=MARKETS[market], standard_name=args.name or code,
                    yahoo_symbol=args.yahoo_symbol if args.yahoo_symbol is not None else yahoo_symbol(market, code))
        save("assets", store.assets | {key: item})
    else:
        if op == "set-modules":
            selected = set(split(args.values))
            allowed = defaults()["enabled_modules"]
            if not selected or not selected <= allowed.keys():
                raise FinanceError("请指定有效模块")
            settings["enabled_modules"] = {k: k in selected for k in allowed}
        elif op == "set-benchmarks":
            values = list(dict.fromkeys(split(args.values)))
            if not set(values) <= BENCHMARKS.keys():
                raise FinanceError("未知宽基")
            settings["benchmarks"] = values
        else:
            previous_rigor = settings.get("rigor_level")
            for k in ("rigor_level", "storage_backend", "single_stock_max_pct"):
                if getattr(args, k) is not None:
                    settings[k] = getattr(args, k)
            if args.rigor_level == "strict" and (previous_rigor != "strict" or not settings.get("system_gate_start_date")):
                settings["system_gate_start_date"] = str(date.today())
            elif args.rigor_level in {"lite", "standard"}:
                settings.pop("system_gate_start_date", None)
            if settings["storage_backend"] != "git":
                settings["git_sync"] = dict(enabled=False, auto_push=False)
            if args.view_adapters is not None:
                settings["view_adapters"] = split(args.view_adapters)
            if args.employer is not None:
                employer = json.loads(args.employer) if args.employer.startswith("{") else {"name": args.employer}
                if (employer.keys() - {"name", "correlation_guard"}
                        or any(not isinstance(v, str) for v in employer.values())):
                    raise FinanceError("雇主需提供名称或 name、correlation_guard 字段")
                settings["employer"] = settings["employer"] | employer
            if args.correlation_guard is not None:
                settings["employer"] = settings["employer"] | {"correlation_guard": args.correlation_guard}
            if not 0 < decimal(settings["single_stock_max_pct"]) <= 100:
                raise FinanceError("集中度上限需在 (0,100] 内")
            if args.target_cash_buffer_months is not None:
                decimal(args.target_cash_buffer_months, nonnegative=True)
                policy["target_cash_buffer_months"] = args.target_cash_buffer_months
            if args.target_allocation is not None:
                weights = json.loads(args.target_allocation)
                if not isinstance(weights, dict) or sum(decimal(v, nonnegative=True) for v in weights.values()) != 1:
                    raise FinanceError("目标配置须为比例之和等于 1 的 JSON 对象")
                policy["target_allocation"] = weights
            if args.target_allocation is not None or args.target_cash_buffer_months is not None:
                save("cashflow_policy", policy)
        save("household", settings)
    store.reload_config()
    if group == "config":
        return settings | {k: policy.get(k) for k in ("target_allocation", "target_cash_buffer_months")}
    return {"id": key, group: item}
