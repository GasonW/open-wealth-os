"""Safe Git cloud synchronization between local MacBook (Obsidian) and Cloud VMs."""
from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import sys
import subprocess

from .reports import build
from .storage import FinanceError
from .sync import sync as sync_store
from .vault_bridge import MANIFEST, is_generated_file, is_obsolete_markdown, write_sync_notice

AUTO_PATHS = (
    ".gitignore", ".wealth-os.json", "ledger", "vault",
    "家庭财务看板.html", "月度看板", "notes",
    "reports/dashboard.html", "archive_mirror", "config",
)
SENSITIVE_SUFFIXES = (".pdf", ".xlsx", ".xls", ".mp4", ".key", ".pem", ".env")
GENERATED_GIT_PREFIXES = (
    "ledger/.sync_state.json",
    MANIFEST,
    "ledger/.pulse_state.json",
    "家庭财务看板.html",
    "月度看板/",
    "reports/dashboard.html",
    "archive_mirror/",
)


def _git(root, *args, check=True, env=None):
    merged_env = os.environ.copy()
    merged_env["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            env=merged_env,
            check=False,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        if not check:
            return subprocess.CompletedProcess(args=["git", *args], returncode=124, stdout="", stderr=f"git {args[0]} 等待超过 60 秒")
        raise FinanceError(f"git {args[0]} 等待超过 60 秒") from None
    if check and proc.returncode != 0:
        raise FinanceError((proc.stderr or proc.stdout).strip() or f"git {' '.join(args)} 执行失败")
    return proc


def _is_generated_conflict(path: str) -> bool:
    if path.startswith("vault/"):
        rel = path.removeprefix("vault/")
        return is_generated_file(rel) or is_obsolete_markdown(Path(rel))
    return any(
        path == prefix or (prefix.endswith("/") and path.startswith(prefix))
        for prefix in GENERATED_GIT_PREFIXES
    )


def _current_window():
    today = date.today()
    year, week, _ = today.isocalendar()
    return f"{year}-W{week:02d}", today.isoformat()[:7]


def _paths(output):
    return [path for path in output.split("\0") if path]


def _allowed(path):
    return any(path == prefix or path.startswith(prefix + "/") for prefix in AUTO_PATHS)


def _dirty_outside_auto_paths(root) -> list[str]:
    status = _git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=no").stdout
    dirty = []
    for entry in _paths(status):
        path = entry[3:]
        if not _allowed(path):
            dirty.append(path)
    staged = _paths(_git(root, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout)
    for path in staged:
        if not _allowed(path) and path not in dirty:
            dirty.append(path)
    return dirty


def _has_dirty_auto_paths(root) -> bool:
    status = _git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").stdout
    return any(_allowed(entry[3:]) for entry in _paths(status))


def _git_repo_sync_guard(root, expected="main") -> tuple[bool, str, bool]:
    """Return (can_sync, reason, has_remote_repo).

    has_remote_repo is False when root is not itself a git repository with an origin remote
    (e.g. temporary test directories or local-only folders).
    """
    top = _git(root, "rev-parse", "--show-toplevel", check=False)
    if top.returncode != 0:
        return False, "当前目录不是 Git 仓库", False
    try:
        if Path(top.stdout.strip()).resolve() != Path(root).resolve():
            return False, "当前目录不是 Git 仓库根目录", False
    except OSError:
        return False, "无法解析 Git 仓库路径", False
    remote_proc = _git(root, "remote", "get-url", "origin", check=False)
    if remote_proc.returncode != 0:
        return False, "尚未关联远端 origin", False
    branch = _git(root, "branch", "--show-current", check=False).stdout.strip()
    if branch != expected:
        return False, f"当前分支为 {branch or 'detached'}，云同步仅在 {expected} 分支运行", True
    dirty_code = _dirty_outside_auto_paths(root)
    if dirty_code:
        sample = "、".join(dirty_code[:3])
        return False, f"工作区含未提交的非账本文件（{sample}）", True
    return True, "", True


def _rebase_origin(root, branch) -> None:
    rebase = _git(root, "rebase", f"origin/{branch}", check=False)
    while rebase.returncode != 0:
        conflicts = _paths(_git(root, "diff", "--name-only", "-z", "--diff-filter=U").stdout)
        if not conflicts or not all(_is_generated_conflict(p) for p in conflicts):
            detail = "、".join(conflicts) or rebase.stderr.strip()
            raise FinanceError(f"远端与本地合并冲突：{detail}")
        for path in conflicts:
            remote = _git(root, "checkout", "--ours", "--", path, check=False)
            if remote.returncode:
                _git(root, "rm", "--", path)
            else:
                _git(root, "add", "--", path)
        staged = _git(root, "diff", "--cached", "--quiet", check=False)
        action = "--skip" if staged.returncode == 0 else "--continue"
        rebase = _git(root, "rebase", action, check=False, env={"GIT_EDITOR": "true"})


def sync_enabled(store, auto):
    cfg = store.settings.get("git_sync") or {}
    return cfg.get("enabled", False) and (not auto or cfg.get("auto_push", False))


def pre_pull(store, *, push_mode: str = "auto") -> dict | None:
    """Pull latest the configured branch before a ledger write to avoid CSV append conflicts."""
    if push_mode == "off" or not sync_enabled(store, push_mode == "auto"):
        return None
    root = store.root
    branch = store.settings["git_sync"].get("branch", "main")
    ok, reason, has_remote = _git_repo_sync_guard(root, branch)
    if not ok:
        if push_mode == "force":
            raise FinanceError(f"无法执行云端同步：{reason}")
        return None if not has_remote else {"状态": f"跳过写前拉取（{reason}）"}
    if _has_dirty_auto_paths(root):
        return {"状态": "本地已有未提交账本改动，将在写入后统一合并推送"}
    from .remote_sync import guard, check_tree
    guard(root, branch)
    fetch_proc = _git(root, "fetch", "origin", branch, check=False)
    if fetch_proc.returncode != 0:
        if push_mode == "force":
            raise FinanceError(f"写前拉取远端失败：{fetch_proc.stderr.strip()}")
        return {"状态": "离线或远端暂不可达，已跳过写前拉取"}
    rev_remote = _git(root, "rev-parse", "--verify", f"origin/{branch}", check=False)
    if rev_remote.returncode != 0:
        return None
    check_tree(root, "origin/" + branch)
    behind = int(_git(root, "rev-list", "--count", f"HEAD..origin/{branch}").stdout.strip() or "0")
    if behind <= 0:
        return {"状态": "远端已是最新", "拉取云端提交数": 0}
    manifest_path = root / MANIFEST
    baselines = {MANIFEST: json.loads(manifest_path.read_text())} if manifest_path.is_file() else None
    try:
        _rebase_origin(root, branch)
    except FinanceError as exc:
        _git(root, "rebase", "--abort", check=False)
        raise FinanceError(f"写前合并远端更新失败：{exc}") from None
    store.reload_config()
    if baselines is not None and store.mirror_vault is not None:
        sync_store(store, baselines=baselines)
    return {"状态": "写前已拉取最新远端", "拉取云端提交数": behind}


def _build_windows_fresh_subprocess(
    store, week: str, month: str, extra_months: list[str] | None = None, *, baselines=None
) -> list[str]:
    """Run _build_windows in a fresh Python process so newly pulled wealth_os code takes effect."""
    payload = json.dumps({
        "root": str(store.root),
        "vault": str(store.vault),
        "lock": store._lock_fd,
        "week": week,
        "month": month,
        "extra_months": list(extra_months or []),
        "baselines": baselines,
    }, ensure_ascii=False)
    code = (
        "import json, sys; "
        "from pathlib import Path; "
        "from open_wealth_os.storage import Store; "
        "from open_wealth_os.cloud import _build_windows; "
        "cfg = json.loads(sys.stdin.read()); "
        "st = Store(root=Path(cfg['root']), vault=Path(cfg['vault']), _inherited_lock=cfg['lock']); "
        "w = _build_windows(st, cfg['week'], cfg['month'], cfg['extra_months'], baselines=cfg['baselines']); "
        "print(json.dumps(w, ensure_ascii=False))"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-B", "-c", code],
        input=payload,
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).resolve().parents[1]),
        pass_fds=(store._lock_fd,) if store._lock_fd is not None else (),
        env=env,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        raise FinanceError(f"拉取新代码后重算看板失败：{(proc.stderr or proc.stdout).strip()[:200]}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1]) if lines else []


def _build_windows(store, week: str, month: str, extra_months: list[str] | None = None, *, baselines=None) -> list[str]:
    return build(store, week, month, baselines=baselines, extra_months=extra_months)["同步告警"]


def _stage_and_commit(root, message: str, *, auto: bool) -> bool:
    status = _git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").stdout
    changed = [entry[3:] for entry in _paths(status) if entry[1] != " "]
    staged = _paths(_git(root, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout)
    if auto and any(not _allowed(path) for path in staged):
        raise FinanceError("暂存区含自动同步范围外的文件")
    selected = [path for path in changed if not auto or _allowed(path)]
    from .remote_sync import protected
    if any(protected(path) or (root / path).is_symlink() for path in staged + selected):
        raise FinanceError("同步检测到 PDF、视频或凭证文件，请先核对暂存区")
    if selected:
        _git(root, "--literal-pathspecs", "add", "-A", "--", *selected)
    staged = _paths(_git(root, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout)
    if not staged:
        return False
    if any(path.lower().endswith(SENSITIVE_SUFFIXES) for path in staged):
        raise FinanceError("暂存区含 PDF、视频或凭证文件")
    if auto and any(not _allowed(path) for path in staged):
        raise FinanceError("暂存区含自动同步范围外的文件")
    _git(root, "commit", "-m", message)
    return True


def _notify(message):
    if sys.platform == "darwin":
        try:
            subprocess.Popen(
                ["osascript", "-e",
                 'on run argv\ndisplay notification (item 1 of argv) with title "财务同步提醒"\nend run',
                 message], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            pass


def cloud_sync(
    store,
    *,
    auto: bool = False,
    message: str | None = None,
    auto_paths_only: bool = False,
    extra_months: list[str] | None = None,
    rebuild: bool = True,
) -> dict:
    if not sync_enabled(store, auto):
        return {"已推送远端": False, "同步告警": [], "说明": "未启用 Git 同步"}
    warnings = []
    try:
        return _cloud_sync(
            store, auto, message, warnings,
            stage_auto_only=auto or auto_paths_only,
            extra_months=extra_months, rebuild=rebuild,
        )
    except (FinanceError, OSError) as exc:
        if str(exc) not in warnings:
            warnings.insert(0, str(exc))
        write_sync_notice(store, warnings)
        raise
    finally:
        if auto and warnings:
            _notify(warnings[0])


def _cloud_sync(store, auto, message, warnings, *, stage_auto_only: bool = False, extra_months: list[str] | None = None, rebuild=True):
    root = store.root
    week, month = _current_window()

    # Clean checkouts can fast-forward before generating reports. Dirty data needs
    # a local commit before rebase so a conflict never drops uncommitted rows.
    if not _has_dirty_auto_paths(root):
        pre_pull(store, push_mode="auto" if auto else "force")
    if rebuild:
        warnings.extend(_build_windows(store, week, month, extra_months))
    else:
        warnings.extend(sync_store(store).warnings)
    baselines = {MANIFEST: json.loads((root / MANIFEST).read_text())}
    remote_proc = _git(root, "remote", "get-url", "origin", check=False)
    if remote_proc.returncode != 0:
        return {"状态": "仅本地更新（尚未关联远端 origin）", "同步告警": warnings}

    branch = _git(root, "branch", "--show-current").stdout.strip()
    if branch != store.settings["git_sync"].get("branch", "main"):
        raise FinanceError("当前分支与工作区配置不符")
    from .remote_sync import guard, check_tree
    guard(root, branch)
    committed_local = _stage_and_commit(root, message or "chore(sync): 同步本地账本与笔记更新", auto=stage_auto_only)

    # 2. Fetch remote
    fetch_proc = _git(root, "fetch", "origin", check=False)
    if fetch_proc.returncode != 0:
        if auto:
            return {"状态": "离线或远端暂不可达，已保留本地同步结果", "本地提交": committed_local, "同步告警": warnings}
        raise FinanceError(f"拉取远端失败：{fetch_proc.stderr.strip()}")

    # Check if the remote branch exists on remote yet
    rev_remote = _git(root, "rev-parse", "--verify", f"origin/{branch}", check=False)
    pulled_commits = 0
    if rev_remote.returncode == 0:
        check_tree(root, "origin/" + branch)
        behind_out = _git(root, "rev-list", "--count", f"HEAD..origin/{branch}").stdout.strip()
        pulled_commits = int(behind_out or "0")
        if pulled_commits > 0:
            old_head = _git(root, "rev-parse", "HEAD").stdout.strip()
            try:
                _rebase_origin(root, branch)
            except FinanceError as exc:
                _git(root, "rebase", "--abort", check=False)
                warning = str(exc)
                warnings.insert(0, warning)
                write_sync_notice(store, warnings)
                if auto:
                    return {"状态": "合并已中止，已保留本地同步结果", "同步告警": warnings}
                raise FinanceError(warning) from None

            store.reload_config()
            pulled_files = _paths(_git(root, "diff", "--name-only", "-z", old_head, "HEAD").stdout)
            code_updated = any(p.startswith("open_wealth_os/") and p.endswith(".py") for p in pulled_files)
            # Reconcile the newly pulled files against the pre-pull Obsidian contents.
            # If wealth_os Python modules changed on remote, spawn a fresh interpreter so old
            # in-memory code never overwrites newly shipped dashboard HTML.
            if not rebuild:
                updated = sync_store(store, baselines=baselines).warnings
            elif code_updated and (root / "open_wealth_os" / "cloud.py").is_file():
                updated = _build_windows_fresh_subprocess(store, week, month, extra_months, baselines=baselines)
            else:
                updated = _build_windows(store, week, month, extra_months, baselines=baselines)
            warnings[:] = list(dict.fromkeys(warnings + updated))
            write_sync_notice(store, warnings)
            _stage_and_commit(root, "chore(sync): 合并云端更新并重算看板", auto=stage_auto_only)

    # 3. Push if ahead (or initial push)
    ahead = True
    if rev_remote.returncode == 0:
        ahead_out = _git(root, "rev-list", "--count", f"origin/{branch}..HEAD").stdout.strip()
        ahead = int(ahead_out or "0") > 0

    pushed = False
    if ahead:
        from .remote_sync import check_outgoing
        check_tree(root, "HEAD")
        check_outgoing(root, branch)
        push_proc = _git(root, "push", "-u", "origin", f"HEAD:{branch}", check=False)
        if push_proc.returncode != 0:
            if auto:
                return {"状态": "推送暂缓（网络波动），下次自动重试", "拉取云端提交": pulled_commits, "同步告警": warnings}
            raise FinanceError(f"推送到远端失败：{push_proc.stderr.strip()}")
        pushed = True

    return {
        "状态": "云端与本地已同步",
        "同步告警": warnings,
        "本地新增提交": committed_local,
        "拉取云端提交数": pulled_commits,
        "已推送远端": pushed,
        "当前模式": "本地双模（Obsidian + Git）" if store.mirror_vault else "云端独立模式（Git Vault）",
    }


def post_write_sync(
    store,
    *,
    message: str,
    push_mode: str = "auto",
    extra_months: list[str] | None = None,
    rebuild: bool = True,
) -> dict | None:
    """Rebuild dashboards, commit ledger/vault changes, and push to the configured branch after a CLI write."""
    if push_mode == "off" or not sync_enabled(store, push_mode == "auto"):
        return None
    ok, reason, has_remote = _git_repo_sync_guard(store.root, store.settings["git_sync"].get("branch", "main"))
    if not ok:
        if push_mode == "force":
            raise FinanceError(f"账目已写入本地，请勿重复记账；无法推送远端：{reason}")
        if not has_remote:
            return None
        return {
            "状态": f"账目已写入本地，已跳过自动推送（{reason}）",
            "已推送远端": False,
        }
    try:
        return cloud_sync(
            store,
            auto=False,
            message=message,
            auto_paths_only=True,
            extra_months=extra_months, rebuild=rebuild,
        )
    except (FinanceError, OSError) as exc:
        if push_mode == "force":
            raise FinanceError(f"账目已写入本地，请勿重复记账；推送远端失败：{exc}") from None
        print(
            f"警告：账目已写入本地，请勿重复记账；云端同步未完成（{exc}），恢复后请运行 fin cloud-sync",
            file=sys.stderr,
        )
        return {
            "状态": "账目已写入本地，但远端同步未完成（请勿重复记账，恢复后运行 fin cloud-sync）",
            "已推送远端": False,
            "失败原因": str(exc),
        }
