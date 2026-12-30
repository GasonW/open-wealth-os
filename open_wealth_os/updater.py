"""Opt-out checks for the engine checkout, independent of the data workspace."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import __version__
from .storage import FinanceError, atomic_write

ENGINE_ROOT = Path(__file__).resolve().parents[1]
MODES = ("auto", "notify", "off")
DEFAULTS = dict(mode="auto", check_interval_hours=24)
EMPTY = dict.fromkeys(("last_checked_at", "latest_version", "latest_commit",
                       "last_notified_at", "last_auto_upgraded"))


def directory():
    return Path(os.environ.get("OPEN_WEALTH_OS_CONFIG_DIR") or "~/.config/open-wealth-os").expanduser()


def _read(name):
    try:
        data = json.loads((directory() / name).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    # A damaged preferences file must not re-enable automatic installs.
    return {"mode": "off"} if name == "update.json" else {}


def _save(name, data):
    atomic_write(directory() / name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def config():
    cfg = DEFAULTS | _read("update.json")
    if cfg["mode"] not in MODES or type(cfg["check_interval_hours"]) is not int or cfg["check_interval_hours"] < 1:
        return DEFAULTS | {"mode": "off"}
    return cfg


def configure(mode, hours=None):
    hours = config()["check_interval_hours"] if hours is None else hours
    if mode not in MODES or hours < 1:
        raise FinanceError("请选择 auto、notify 或 off，检查间隔至少为 1 小时")
    cfg = dict(mode=mode, check_interval_hours=hours)
    _save("update.json", cfg)
    return cfg


def _git(*args, timeout=3, raw=False):
    # Never follow a repository override inherited from e.g. a workspace Git hook.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    connect_timeout = max(2, min(8, int(timeout) - 1))
    env.update(GIT_TERMINAL_PROMPT="0", GIT_SSH_COMMAND=f"ssh -o BatchMode=yes -o ConnectTimeout={connect_timeout}")
    output = subprocess.run(
        ["git", *args], cwd=ENGINE_ROOT, env=env, check=True, timeout=timeout,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=not raw,
    ).stdout
    return output if raw else output.strip()


def commit():
    if (ENGINE_ROOT / ".git").exists():
        try:
            return _git("rev-parse", "HEAD")
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def _version(ref):
    source = _git("show", ref + ":open_wealth_os/__init__.py")
    match = re.search(r"""^__version__\s*=\s*["']([\w.+-]+)["']""", source, re.M)
    return match[1] if match else None


def _refresh_skill(previous):
    relative = Path("skills/open-wealth-os")
    source = ENGINE_ROOT / relative
    for base in (".agents", ".codex", ".claude", ".gemini/config"):
        dest = Path.home() / base / relative
        # Linked installs follow the checkout already. Preserve local edits in copies.
        if not dest.is_dir() or dest.is_symlink() or dest.resolve() == source.resolve():
            continue
        for path in source.rglob("*"):
            target = dest / path.relative_to(source)
            if (not path.is_file() or path.is_symlink() or target.is_symlink()
                    or not target.resolve().is_relative_to(dest.resolve())):
                continue
            if target.exists():
                try:
                    old = _git("show", previous + ":" + path.relative_to(ENGINE_ROOT).as_posix(), raw=True)
                except subprocess.CalledProcessError:
                    continue
                if target.read_bytes() != old:
                    continue
            atomic_write(target, path.read_bytes())


def _due(timestamp, now, hours):
    try:
        age = (now - datetime.fromisoformat(timestamp)).total_seconds()
        return age < 0 or age >= hours * 3600
    except (ValueError, TypeError):
        return True


def state():
    return EMPTY | _read("update_state.json")


def hint():
    cached = state()
    if config()["mode"] != "off" and cached.get("available") and isinstance(cached.get("latest_commit"), str):
        return f'发现更新 {cached.get("latest_version") or (cached.get("latest_commit") or "")[:8]}，运行 fin upgrade'
    return ""


def _upgrade(head, cached, deadline, message):
    remote = cached["latest_commit"]
    if _git("branch", "--show-current") != "main" or _git("status", "--porcelain", "--untracked-files=all"):
        return message + "（请先切回 main 并清理本地改动）"
    if int(_git("rev-list", "--count", f"{remote}..{head}")):
        return message + "（本地分支已分叉，无法快进）"
    remaining = deadline - time.monotonic()
    if remaining < 0.25:
        return message
    _git("pull", "--ff-only", "origin", "main", timeout=remaining)
    new = _git("rev-parse", "HEAD")
    if head == new:
        return message
    cached.update(available=False, latest_commit=new, latest_version=_version(new))
    summary = f'已升级至 {cached["latest_version"] or new[:8]}，下次运行生效'
    try:
        _refresh_skill(head)
    except (OSError, ValueError, subprocess.SubprocessError):
        summary += "（请核对本地 Skill 副本）"
    return summary


def check(*, manual=False, check_only=False, force_notify=False):
    """Run outside the ledger lock. A failed attempt also starts a cooldown."""
    cfg = config()
    if (os.environ.get("OPEN_WEALTH_OS_NO_UPDATE_CHECK") == "1"
            or not (ENGINE_ROOT / ".git").exists()
            or (not manual and cfg["mode"] == "off")):
        return ""
    now = datetime.now(timezone.utc)
    stamp, hours = now.isoformat(), cfg["check_interval_hours"]
    try:
        directory().mkdir(mode=0o700, parents=True, exist_ok=True)
        with (directory() / "update.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cached = state()
            if not manual and not _due(cached["last_checked_at"], now, hours):
                if hint() and _due(cached["last_notified_at"], now, hours):
                    cached["last_notified_at"] = stamp
                    _save("update_state.json", cached)
                    return hint()
                return ""
            cached.update(last_checked_at=stamp, checked_ok=False)
            _save("update_state.json", cached)
            head = _git("rev-parse", "HEAD")
            budget = 15 if manual else 3
            deadline = time.monotonic() + budget
            _git("fetch", "origin", "main", "--quiet", timeout=budget)
            remote = _git("rev-parse", "FETCH_HEAD")
            available = bool(int(_git("rev-list", "--count", f"{head}..{remote}")))
            cached.update(latest_commit=remote, latest_version=_version(remote),
                          available=available, checked_ok=True)
            message = "远端 main 暂无新提交" if force_notify else ""
            if available:
                message = f'发现更新 {cached["latest_version"] or remote[:8]}，运行 fin upgrade'
                if not check_only and (manual or cfg["mode"] == "auto"):
                    message = _upgrade(head, cached, deadline, message)
                    if not manual and not cached["available"]:
                        cached["last_auto_upgraded"] = stamp
                if cached["available"] and not check_only:
                    if not (manual or _due(cached["last_notified_at"], now, hours)):
                        message = ""
                    else:
                        cached["last_notified_at"] = stamp
            _save("update_state.json", cached)
            return message
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def automatic():
    if "unittest" in sys.modules or "pytest" in sys.modules:
        return ""
    return check()


def version(*, refresh=False, upgrade=False, force_notify=False):
    message = check(manual=True, check_only=not upgrade, force_notify=force_notify) if refresh else ""
    result = {"版本": __version__, "commit": commit(), "安装路径": str(ENGINE_ROOT),
              "更新模式": config()["mode"], "最近检查": state()}
    if message:
        result["版本更新"] = message
    return result
