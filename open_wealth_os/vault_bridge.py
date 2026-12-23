"""Bidirectional bridge between local Obsidian folder and Git-tracked `vault/`."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .plans import verify_vault_plans
from .storage import (
    BOOK, EXPENSES, HOUSEHOLD, REPORTS, atomic_write, icloud_conflict,
    icloud_files, icloud_pending, icloud_warning,
)

ALLOWED_SUFFIXES = {".md", ".html", ".base", ".png", ".jpg", ".jpeg", ".svg", ".webp"}
EXCLUDED_DIR_PARTS = {"assets"}
EXCLUDED_FILENAMES = {"00_上手引导_Checklist.md", "未命名.base", ".DS_Store"}
MANIFEST = "ledger/.vault_manifest.json"
CONFLICTS = Path("90_同步冲突待处理")
SYNC_NOTICE = REPORTS / "99_同步与异常提醒.md"

GENERATED_PREFIXES = (
    str(SYNC_NOTICE),
    str(REPORTS / "财务看板.html"),
)
PERIOD_REPORTS = (
    ("月结单", "月度看板", "月度财务结单", r"\d{4}-(?:0[1-9]|1[0-2])"),
)
OBSOLETE_PERIOD_REPORTS = (
    ("周结单", "周度看板", "周度看板", r"\d{4}-W\d{2}"),
)
OBSOLETE_MARKDOWN = (
    REPORTS / "00_全局财务与持仓总览.md",
    EXPENSES / "00_月度收支汇总.md",
    BOOK / "当前持仓与成本收益.md",
    BOOK / "股票交易流水.md",
    BOOK / "出入金与换汇流水.md",
    HOUSEHOLD / "00_家庭资产负债与储蓄快照.md",
    HOUSEHOLD / "10_家庭保单总表.md",
)
EXPENSE_FILE = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])_收支明细\.md")


def is_obsolete_markdown(rel: Path) -> bool:
    return (
        rel in OBSOLETE_MARKDOWN
        or (rel.parent == EXPENSES and EXPENSE_FILE.fullmatch(rel.name) is not None)
        or any(rel.parent == REPORTS / folder and rel.name.endswith(f"_{legacy}.md")
               for folder, _, legacy, _ in (*PERIOD_REPORTS, *OBSOLETE_PERIOD_REPORTS))
        or any(rel.parent == REPORTS / folder and re.fullmatch(rf"{window}_{title}\.html", rel.name)
               for folder, title, _, window in OBSOLETE_PERIOD_REPORTS)
    )


def is_generated_file(rel_posix: str) -> bool:
    rel = Path(rel_posix)
    return rel_posix in GENERATED_PREFIXES or any(
        rel.parent == REPORTS / folder and re.fullmatch(rf"{window}_{title}\.html", rel.name)
        for folder, title, _, window in PERIOD_REPORTS
    )


def should_bridge_file(rel_path: Path, *, allow_generated: bool = False) -> bool:
    if rel_path.name in EXCLUDED_FILENAMES or rel_path.name.startswith("."):
        return False
    if rel_path.suffix.lower() not in ALLOWED_SUFFIXES:
        return False
    for part in rel_path.parts[:-1]:
        if part.startswith(".") or part in EXCLUDED_DIR_PARTS or part.endswith("_附件"):
            return False
    rel_posix = rel_path.as_posix()
    if (is_obsolete_markdown(rel_path)
            or (rel_path.parent == BOOK and rel_path.suffix.lower() == ".md")
            or (rel_path.parent == EXPENSES and rel_path.name.endswith("_收支明细.md"))):
        return False
    if not allow_generated and is_generated_file(rel_posix):
        return False
    return True


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_files(base: Path, *, allow_generated: bool = False) -> dict[str, Path]:
    if not base.is_dir():
        return {}
    found = {}
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if should_bridge_file(rel, allow_generated=allow_generated) and not icloud_conflict(path):
            found[rel.as_posix()] = path
    return found


def bridge_notes(store, *, baselines=None, pending=None, warnings=None) -> dict[str, int]:
    """Two-way sync free-form notes and retain the common content hashes."""
    state_path = store.root / MANIFEST
    vaults = tuple(filter(None, (store.vault, store.mirror_vault)))
    if pending is None:
        pending = set()
        for vault in vaults:
            pending.update(icloud_files(vault, download=True, include=should_bridge_file)[0])
    verify_vault_plans(store)
    obs_files = collect_files(store.vault)
    stats = {"copied_to_repo": 0, "copied_to_obsidian": 0, "conflicts": 0}
    if baselines is not None:
        baseline = baselines.get(MANIFEST, {})
    else:
        baseline = json.loads(state_path.read_text()) if state_path.exists() else {}

    protected = {rel.as_posix() for rel in pending if should_bridge_file(rel)}
    new_baseline = {rel: baseline[rel] for rel in protected & baseline.keys()}
    repo_files = collect_files(store.mirror_vault) if store.mirror_vault else {}
    for rel in sorted(obs_files.keys() | repo_files.keys()):
        if any(icloud_conflict(vault / rel) for vault in vaults):
            if rel in baseline:
                new_baseline[rel] = baseline[rel]
            continue
        obs_path, repo_path = obs_files.get(rel), repo_files.get(rel)
        blocked = rel in protected or any(icloud_pending(vault / rel) for vault in vaults)
        if not blocked:
            try:
                obs_bytes = obs_path.read_bytes() if obs_path else None
                repo_bytes = repo_path.read_bytes() if repo_path else None
            except FileNotFoundError:
                blocked = any(icloud_pending(vault / rel) for vault in vaults)
                if not blocked:
                    raise
        if blocked:
            if rel in baseline:
                new_baseline[rel] = baseline[rel]
            warning = icloud_warning(rel)
            if warnings is not None and warning not in warnings:
                warnings.append(warning)
            continue
        if not store.mirror_vault:
            new_baseline[rel] = sha256_bytes(obs_bytes)
        else:
            obs_hash = sha256_bytes(obs_bytes) if obs_bytes is not None else None
            repo_hash = sha256_bytes(repo_bytes) if repo_bytes is not None else None
            base_hash = baseline.get(rel)

            if obs_hash == repo_hash:
                new_baseline[rel] = obs_hash
                continue
            if base_hash == obs_hash or (obs_path is None and base_hash != repo_hash):
                target, content, counter = store.vault / rel, repo_bytes, "copied_to_obsidian"
            else:
                target, content, counter = store.mirror_vault / rel, obs_bytes, "copied_to_repo"
                if obs_bytes is not None and repo_bytes is not None and base_hash != repo_hash:
                    path = Path(rel)
                    conflict = CONFLICTS / path.with_name(f"{path.stem} (云端冲突副本 {repo_hash[:12]}){path.suffix}")
                    for vault in (store.vault, store.mirror_vault):
                        atomic_write(vault / conflict, repo_bytes)
                    new_baseline[conflict.as_posix()] = repo_hash
                    stats["conflicts"] += 1
            if content is None:
                target.unlink(missing_ok=True)
            else:
                atomic_write(target, content)
                new_baseline[rel] = sha256_bytes(content)
                stats[counter] += 1

    atomic_write(state_path, json.dumps(dict(sorted(new_baseline.items())), ensure_ascii=False, indent=2) + "\n")
    return stats



def write_sync_notice(store, warnings):
    for vault in filter(None, (store.vault, store.mirror_vault)):
        path = vault / SYNC_NOTICE
        if icloud_pending(path):
            continue
        if warnings:
            atomic_write(path, "# 同步与异常提醒\n\n" + "".join(f"- {warning}\n" for warning in warnings))
        else:
            path.unlink(missing_ok=True)



def mirror_generated_views(store) -> int:
    """Copy deterministic generated views from primary `store.vault` into `store.mirror_vault`."""
    if not store.mirror_vault:
        return 0
    count = 0
    for path in sorted(store.vault.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(store.vault)
        if (is_generated_file(rel.as_posix()) and rel.suffix.lower() in ALLOWED_SUFFIXES
                and not icloud_conflict(path) and not icloud_pending(store.mirror_vault / rel)):
            atomic_write(store.mirror_vault / rel, path.read_bytes().decode("utf-8"))
            count += 1
    return count


def write_generated(path, text):
    if not icloud_pending(path):
        atomic_write(path, text)
