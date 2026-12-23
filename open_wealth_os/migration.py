"""Convert a private copy of a legacy workspace. Ownership overrides are data, never code."""
from collections import defaultdict
import json
from pathlib import Path

from .storage import FinanceError, Store, atomic_write
from .statements import manifest_index
from .wealth import legacy_holdings


def migrate_legacy_workspace(temp_dir, mapping=None):
    root = Path(temp_dir).resolve()
    local = root / "vault"
    local.mkdir(exist_ok=True)
    store = Store(root, vault=local)
    cfg = mapping if mapping is not None else store.config("migration")
    settings = dict(store.settings, obsidian_root="", git_sync=dict(enabled=False, auto_push=False))
    if cfg.get("members"):
        settings["members"] = cfg["members"]
    snapshots = store.read("asset_snapshots")
    types = defaultdict(set)
    for row in snapshots:
        types[row["account_id"]].add(row["type"])
        owner = cfg.get("snapshot_owners", {}).get(row["id"])
        if owner:
            row["owner"] = owner
    accounts = store.accounts
    default_owner = settings["members"][0]["id"]
    for key, meta in accounts.items():
        if meta["kind"] == "other":
            if "property" in types[key]:
                meta["kind"] = "household"
            elif "cash" in types[key]:
                meta["kind"] = "bank"
        if meta["owner"] == store.settings["members"][0]["id"]:
            meta["owner"] = default_owner
        meta.update(cfg.get("accounts", {}).get(key, {}))
    owners = {m["id"] for m in settings["members"]}
    if any(r.get("owner") and r["owner"] not in owners for r in snapshots):
        raise FinanceError("迁移配置包含未登记的快照成员")
    if any(a["owner"] not in owners for a in accounts.values()):
        raise FinanceError("迁移配置包含未登记的账户成员")

    def save(name, value):
        atomic_write(root / "config" / f"{name}.json", json.dumps(value, indent=2, ensure_ascii=False) + "\n")

    holdings = store.read("wealth_holdings") if (root / "ledger/wealth_holdings.csv").exists() else legacy_holdings(store)
    with store.transaction("wealth_holdings", "asset_snapshots", "sources_manifest", "opening_balances"):
        store.write("wealth_holdings", holdings)
        store.write("asset_snapshots", snapshots)
        store.write("sources_manifest", list(manifest_index(store).values()))
        store.write("opening_balances", store.read("opening_balances"))
    policy = store.config("cashflow_policy")
    policy.pop("fund_portfolios", None)
    save("cashflow_policy", policy)
    save("accounts", accounts)
    save("household", settings)
    atomic_write(root / ".wealth-os.json", '{"version": 1}\n')
    return Store(root, vault=local)
