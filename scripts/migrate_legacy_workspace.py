#!/usr/bin/env python3
"""Migrate only finance data, always to a new private directory."""
import argparse
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from open_wealth_os.migration import migrate_legacy_workspace
from open_wealth_os.storage import FIELDS


def copy_workspace(source, destination, mapping=None):
    source, destination = source.resolve(), destination.resolve()
    if destination.is_relative_to(source) or destination.is_relative_to(ROOT):
        raise ValueError("请在源工作区和发行仓库之外选择新的目标目录")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for subdir, names, suffixes in (
        ("config", ("household", "settings", "accounts", "assets", "categories", "aliases", "investor_profile",
                    "cashflow_policy", "patrol", "watchpoints", "migration"), ("json", "yaml")),
        ("ledger", FIELDS, ("csv",)),
    ):
        (destination / subdir).mkdir()
        for name in names:
            for suffix in suffixes:
                file = source / subdir / f"{name}.{suffix}"
                if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(source):
                    shutil.copyfile(file, destination / subdir / file.name)
    if not any((destination / "config").glob("accounts.*")):
        raise ValueError("旧工作区缺少账户配置")
    return migrate_legacy_workspace(destination, mapping)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    workspace = copy_workspace(args.source, args.destination, json.loads(args.mapping.read_text()) if args.mapping else None)
    print("迁移完成，账户数", len(workspace.accounts), "非股票产品数", len(workspace.read("wealth_holdings")))
