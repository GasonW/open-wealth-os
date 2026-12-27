"""Account capabilities are independent of labels, providers and family roles."""
from .storage import FinanceError, PLANS

KINDS = {"brokerage", "fund_platform", "wealth", "bank", "wallet", "property", "liability", "household", "other"}
MODES = {"full_ledger", "snapshot_plus_flows", "snapshot_only"}


def defaults():
    return dict(base_currency="CNY", members=[dict(id="self", name="本人", role="self")],
                insured_members=[], enabled_modules=dict(networth=True, portfolio=True, expenses=False,
                                                        insurance=False, plans=False),
                storage_backend="local", view_adapters=[], single_stock_max_pct=20,
                rigor_level="standard", employer=dict(name="", correlation_guard=""),
                benchmarks=["SPY", "QQQ", "CSI300"], obsidian_root="",
                git_sync=dict(enabled=False, auto_push=False))


def household(store):
    cfg = store.config("household") or store.config("settings")
    data = defaults() | cfg
    if "enabled_modules" not in cfg:
        data["enabled_modules"].update(expenses=bool(store.read("expenses")),
                                       insurance=bool(store.read("insurance_policies")),
                                       plans=any((store.root / "vault" / PLANS).glob("*.md")))
    from .market import BENCHMARKS
    if not set(data["benchmarks"]) <= set(BENCHMARKS):
        raise FinanceError("配置了不支持的宽基代码")
    members = [m["id"] for m in data["members"]]
    if not members or len(set(members)) != len(members) or {"all", ""}.intersection(members):
        raise FinanceError("请提供有效且唯一的成员 ID")
    if data["base_currency"] != "CNY" or data["rigor_level"] not in {"lite", "standard", "strict"}:
        raise FinanceError("基准币种应为 CNY，核验级别应为 lite、standard 或 strict")
    return data


def normalize_accounts(store, accounts):
    owners = [m["id"] for m in store.settings["members"]]
    legacy = any("kind" not in a for a in accounts.values())
    brokers, funds, providers = set(), set(), {}
    if legacy:
        trades = store.read("trades")
        brokers.update(r["account_id"] for r in trades)
        funds.update(r["account_id"] for r in store.read("fund_cashflows"))
        funds.update(store.config("cashflow_policy").get("fund_lookthrough", {}))
        for row in trades + store.read("cashflows"):
            for provider in ("futu", "cmb", "zhangle"):
                if provider + "-" in row["source"].lower():
                    providers[row["account_id"]] = provider
    output = {}
    for key, meta in accounts.items():
        kind = meta.get("kind") or ("brokerage" if key in brokers else "fund_platform" if key in funds else "other")
        mode = {"brokerage": "full_ledger", "fund_platform": "snapshot_plus_flows"}.get(kind, "snapshot_only")
        item = dict(name=key, owner=owners[0], kind=kind, accounting_mode=mode,
                    currencies=["CNY"], aliases=[], statement_provider=providers.get(key, ""),
                    broker_account_no="", freshness_days=None, include_in_networth=True,
                    include_in_portfolio=kind in {"brokerage", "fund_platform", "wealth"},
                    default_expense_for=[], securities_only_snapshots={}, mmf_labels={}) | meta
        if (item["owner"] not in owners or kind not in KINDS or item["accounting_mode"] not in MODES
                or item["statement_provider"] not in {"", "futu", "cmb", "zhangle"}):
            raise FinanceError(f"账户 {key} 的成员、类型、核算模式或结单来源无效")
        output[key] = item
    for field, label in (("aliases", "别名"), ("default_expense_for", "默认记账币种")):
        values = [v for a in output.values() for v in a[field]]
        if len(set(values)) != len(values):
            raise FinanceError(f"账户{label}重复")
    return output


def brokerage_accounts(store):
    return {k for k, v in store.accounts.items() if v["kind"] == "brokerage"}


def fund_accounts(store):
    return {k for k, v in store.accounts.items() if v["kind"] == "fund_platform"}


def unledgered_accounts(store):
    return {k for k, v in store.accounts.items() if v["accounting_mode"] != "full_ledger"}


def statement_feeds(store):
    return {k: v["statement_provider"] for k, v in store.accounts.items() if v["statement_provider"]}


def account_owner(store, acct_id):
    return store.accounts.get(acct_id, {}).get("owner", store.settings["members"][0]["id"])


def default_expense_accounts(store):
    return {c: k for k, v in store.accounts.items() for c in v["default_expense_for"]} if store else {}


def included(store, account):
    return store.accounts.get(account, {}).get("include_in_networth", True)


def gate_active(store, day):
    if store.settings["rigor_level"] != "strict":
        return False
    start = store.settings.get("system_gate_start_date")
    return str(day) >= start if start else True
