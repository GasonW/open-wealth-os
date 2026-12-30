#!/usr/bin/env python3
"""Compare two independent engines against disposable, network-free workspace copies."""
import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from open_wealth_os.migration import migrate_legacy_workspace


def git_status(path):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(path), "status", "--porcelain"])


def measure(package, store, day, **report_options):
    def module(name):
        return importlib.import_module(f"{package}.{name}")

    market = module("market").MarketData(store.read("fx_rates"), store.read("price_quotes"))
    trades, actions, flows, snaps = (store.read(k) for k in ("trades", "corporate_actions", "cashflows", "asset_snapshots"))
    positions = module("trades").load_positions(store, day)[-1]
    args = (store, trades, actions, flows, snaps, market, day)
    navs = module("valuation").account_valuations(*args)
    reports = module("reports")
    hh = reports.household_assets(store, snaps, positions, market, day, valuations=navs)
    perf = module("performance").annual_performance(*args, **report_options)
    audit = module("reconcile_audit").reconcile_audit(trades, flows, snaps, market, day, store=store, actions=actions, performance=perf)
    series = module("weekly_curve").weekly_household_series(store, day, **report_options)
    payload = module("dashboard_html").build_dashboard_payload(
        store, day, hh, [], module("trades").merged_positions(positions), positions, [],
        reports.expense_summary([], market, day[:7] + "-01", day), trades, flows, [], {}, [], market,
        snapshots=snaps, performance=perf, audit=audit, weekly_curve=series)
    def money(x):
        return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if x is not None else None

    accounts = defaultdict(Decimal)
    for row in hh["accounts"]:
        accounts[row["account_id"]] += row["amount_cny"] or Decimal(0)
    fields = ("cum_net_inflow_cny", "end_nav_cny", "total_pnl_cny", "xirr")
    views = ("financialCny", "propertyCny", "debtCny", "mortgageCny", "otherDebtCny", "homeEquityCny",
             "grossCny", "netWorthCny", "stocksCny", "investTotalCny", "fundBondActiveCny",
             "assetCount", "debtCount", "debtRatioPct", "otherCashCny", "stocksPnlCny", "investPnlCny", "goldCny", "mmfCny", "wmpCny", "otherFundCny")
    result = {
        "household": {k: money(hh[k]) for k in ("total_cny", "verified_cny", "provisional_cny")},
        "account_totals": {k: money(v) for k,v in accounts.items()},
        "account_nav": {k: money(v.effective_nav_cny) for k,v in navs.items()},
        "positions": {}, "ownerViews": {}, "allocation": {},
        "annual_performance": {}, "benchmarks": {}, "annual_series": perf["years"],
        "reconcile_audit": audit, "weekly_household_series": series["latest"],
    }
    for (acct, venue, code, ccy), p in positions.items():
        q, fx = market.price((venue, code, ccy), day), market.fx(ccy, day)
        val = p.shares * q[1] * fx if q and fx else (None if p.shares else 0)
        result["positions"][acct, venue, code, ccy] = (p.shares, p.cost, p.cost_cny, money(val), p.missing_cost)
    for owner, view in payload["ownerViews"].items():
        result["ownerViews"][owner] = {k: view[k] for k in views}
        # The legacy dashboard names this subtotal after its platform.
        groups = ("fundCny", "wmpCny", "goldCny", "otherFundCny", "mmfCny")
        fund_value = view.get("fundCny")
        if fund_value is None:
            fund_value = money(view["fundBondActiveCny"]) - sum(money(view[k]) for k in groups[1:])
        result["ownerViews"][owner]["fundCny"] = money(fund_value)
    for owner, group in payload["allocByOwner"].items():
        result["allocation"][owner] = {i["label"]: (i["valueCny"], i["pct"]) for i in group["items"]} | {"total": group["totalCny"]}
    for key, data in zip(("stocks", "funds", "combined"), perf["summaries"].values(), strict=True):
        result["annual_performance"][key] = {k: data[k] for k in fields}
    for key, data in perf["benchmarks"].items():
        result["benchmarks"][key] = {k: data[k] for k in (*fields, "alpha", "excess_pnl_cny", "units", "years")}
    return result, payload


def legacy_mapping(store, payload):
    """Export old owner classifications as a separate, editable ID mapping."""
    members = [dict(id=k, name=k, role=k) for k in payload["ownerViews"] if k != "all"]
    accounts, snapshots = {}, {}
    by_account = defaultdict(set)
    for r in payload["householdAccounts"]:
        by_account[r["account_id"]].add(r["owner"])
    for key, owners in by_account.items():
        if len(owners) == 1:
            accounts[key] = dict(owner=next(iter(owners)))
    for row in store.read("asset_snapshots"):
        if row["type"] not in {"property", "liability"} or not row["note"]:
            continue
        for tagged in payload["householdAccounts"]:
            if tagged["account_id"] == row["account_id"] and tagged["note"].startswith(row["note"]):
                snapshots[row["id"]] = tagged["owner"]
    return dict(members=members, accounts=accounts, snapshot_owners=snapshots)


def diffs(left, right, loc=""):
    if isinstance(left, dict) and isinstance(right, dict):
        for i, key in enumerate(sorted(left.keys() | right.keys(), key=str)):
            label = key if isinstance(key, str) and key in SAFE_FIELDS else str(i)
            if key not in left or key not in right:
                yield loc + "/" + label, "missing key"
            else:
                yield from diffs(left[key], right[key], loc + "/" + label)
    elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            yield loc, "length mismatch"
        for i, (a, b) in enumerate(zip(left, right)):
            yield from diffs(a, b, loc + "/" + str(i))
    elif left != right:
        numbers = (int, float, Decimal)
        yield loc, str(Decimal(str(right))-Decimal(str(left))) if type(left) in numbers and type(right) in numbers else "value mismatch"


SAFE_FIELDS = set("all self spouse stocks funds combined cum_net_inflow_cny end_nav_cny total_pnl_cny xirr total_cny verified_cny provisional_cny".split())


def copy_source(source, legacy):
    folders = ("config", "ledger", "wealth_os")
    if (source / "wealth_os/storage.py").is_file():
        for name in folders:
            folder = source / name
            if folder.is_symlink() or any(p.is_symlink() for p in folder.rglob("*")):
                raise RuntimeError("回归输入含符号链接")
            shutil.copytree(folder, legacy / name, ignore=shutil.ignore_patterns("__pycache__", ".*"))
        return
    # A migrated data-only instance no longer contains the independent baseline.
    # Export all three trees from the same pre-migration commit, without a checkout.
    git = ["git", "--no-optional-locks", "-C", str(source)]
    deleted = subprocess.check_output(git + ["log", "-1", "--diff-filter=D", "--format=%H",
                                             "--", "wealth_os/storage.py"], text=True).strip()
    if not deleted:
        raise RuntimeError("未找到迁移前的独立引擎，请提供包含旧引擎的只读仓库")
    ref = subprocess.check_output(git + ["rev-parse", deleted + "^"], text=True).strip()
    print("Pre-migration baseline", ref[:12])
    export(source, ref, legacy, *folders)


def export(repo, ref, legacy, *folders):
    git = ["git", "--no-optional-locks", "-C", str(repo)]
    raw = subprocess.check_output(git + ["archive", "--format=zip", ref, "--", *folders])
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            target = legacy / entry.filename
            if (entry.external_attr >> 16 & 0o170000) == 0o120000 or not target.resolve().is_relative_to(legacy):
                raise RuntimeError("回归输入包含不安全路径")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(entry))


def compare(baseline, candidate, day):
    failed = False
    if not baseline["account_totals"] or not baseline["positions"] or not baseline["weekly_household_series"]:
        raise RuntimeError("回归来源缺少账户、持仓或周度记录")
    print("Frozen", day)
    for key, expected in baseline.items():
        differences = list(diffs(expected, candidate[key]))
        failed |= bool(differences)
        print(key, len(expected or []), "FAIL" if differences else "PASS Δ=0.00", len(differences))
        for item in differences:
            print("  ", *item)
    return failed


def compare_production(source, root, day):
    # Pin the last pre-0.2 engine. Compare the full current schema and default
    # mark-to-market policy on two separate copies of the migrated ledger.
    ref = "f13e3a3f7f996b3f721325262567ad0cb48a1568"
    print("Production baseline", ref[:12])
    export(ROOT, ref, root, "open_wealth_os")
    (root / "open_wealth_os").rename(root / "prior_engine")
    sys.path.insert(0, str(root))
    outputs = []
    for package in ("prior_engine", "open_wealth_os"):
        data = root / (package + "_data")
        export(source, "HEAD", data, "config", "ledger")
        vault = data / "vault"
        vault.mkdir()
        path = data / "config/household.json"
        cfg = json.loads(path.read_text())
        cfg.update(obsidian_root="", git_sync=dict(enabled=False, auto_push=False))
        path.write_text(json.dumps(cfg))
        os.environ.update(WEALTH_OS_HOME=str(data), WEALTH_OS_VAULT=str(vault))
        storage = importlib.import_module(package + ".storage")
        store = storage.Store(data, vault=vault)
        assert store.vault == vault and store.mirror_vault is None
        outputs.append(measure(package, store, day)[0])
    return compare(*outputs, day)


def verify(source, day, mapping=None):
    source = source.resolve()
    before = git_status(source)
    if before:
        raise RuntimeError("旧仓库非干净状态，请使用干净的只读来源")
    failed = False
    try:
        with tempfile.TemporaryDirectory(prefix="parity-") as temp:
            root = Path(temp).resolve()
            legacy, migrated = root / "legacy", root / "migrated"
            copy_source(source, legacy)
            local = legacy / "vault"
            local.mkdir()
            for name in ("settings.yaml", "settings.json", "household.json"):
                path = legacy / "config" / name
                if path.is_file():
                    cfg = json.loads(path.read_text())
                    cfg.update(obsidian_root="", git_sync=dict(enabled=False, auto_push=False))
                    path.write_text(json.dumps(cfg))
            os.environ.update(WEALTH_OS_VAULT=str(local), WEALTH_OS_HOME=str(legacy), WEALTH_OS_NO_PUSH="1")
            sys.dont_write_bytecode = True
            sys.path.insert(0, str(legacy))
            old = importlib.import_module("wealth_os.storage").Store(legacy, vault=local)
            if not Path(sys.modules["wealth_os.storage"].__file__).resolve().is_relative_to(legacy):
                raise RuntimeError("未加载副本引擎")
            baseline, payload = measure("wealth_os", old, day)
            for name in ("config", "ledger"):
                shutil.copytree(legacy / name, migrated / name)
            os.environ.update(WEALTH_OS_HOME=str(migrated), WEALTH_OS_VAULT=str(migrated / "vault"))
            rules = mapping if mapping is not None else legacy_mapping(old, payload)
            (migrated / "config/migration.json").write_text(json.dumps(rules))
            new = migrate_legacy_workspace(migrated)
            assert new.vault == migrated / "vault" and new.mirror_vault is None
            new.settings["valuation_basis"] = "last_verified"
            candidate, _ = measure("open_wealth_os", new, day, legacy_schema=True)
            failed = compare(baseline, candidate, day)
            if (source / ".wealth-os.json").is_file() and not (source / "wealth_os/storage.py").exists():
                failed |= compare_production(source, root, day)
    finally:
        if git_status(source) != before:
            raise RuntimeError("旧仓库状态发生变化")
        print("Source git status clean")
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT.parent / "wealth-os")
    parser.add_argument("--through", default=date.today().isoformat(), type=lambda s: date.fromisoformat(s).isoformat())
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    raise SystemExit(verify(args.source, args.through, json.loads(args.mapping.read_text()) if args.mapping else None))
