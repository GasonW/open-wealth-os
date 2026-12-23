"""Install one local wake-up per workspace. Business times live only in patrol.json."""
import hashlib
import os
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys

from .storage import FinanceError, ROOT, atomic_write


def register(sub):
    for action in ("install", "uninstall", "status"):
        sub.add_parser(action).add_argument("--dry-run", action="store_true")


def command(root):
    script = ROOT / "scripts/fin.py"
    prefix = [str(script)] if script.is_file() else ["-m", "open_wealth_os"]
    return [sys.executable, "-B", *prefix, "--workspace", str(root), "patrol", "run", "--cadence", "due"]


def invoke(*argv, content=None, check=True):
    try:
        res = subprocess.run(argv, input=content, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise FinanceError(f"{argv[0]} 不可用，请检查安装和权限") from None
    if check and res.returncode:
        raise FinanceError(f"{argv[0]} 调度操作失败，请检查权限和系统服务")
    return res


def launch_agent(root, label, action, dry):
    home = Path.home()
    path = home / "Library/LaunchAgents" / (label + ".plist")
    target = f"gui/{os.getuid()}"
    controlled = [home / name for name in ("Desktop", "Documents", "Downloads", "Library/Mobile Documents")]
    warnings = []
    if any(root.is_relative_to(d.resolve()) for d in controlled) or "Mobile Documents" in root.parts:
        warnings.append("TCC 受控目录可能拒绝后台读取。建议迁移至 ~/WealthData，或在隐私与安全性中授权运行程序。")
    content = plistlib.dumps(dict(Label=label, ProgramArguments=command(root),
                                 RunAtLoad=True, StartInterval=60)).decode()
    info = dict(path=str(path), content=content, warnings=warnings, installed=path.exists())
    if dry:
        return info
    if action == "install" and warnings:
        print(warnings[0], file=sys.stderr)
    loaded = invoke("launchctl", "print", f"{target}/{label}", check=False).returncode == 0
    if action == "status":
        return info | dict(loaded=loaded)
    if loaded:
        invoke("launchctl", "bootout", f"{target}/{label}")
    if action == "install":
        atomic_write(path, content)
        invoke("launchctl", "bootstrap", target, str(path))
    else:
        path.unlink(missing_ok=True)
    return info | dict(installed=path.exists())


def cron(root, key, action, dry):
    start = "# open-wealth-os:" + key
    end = start + " end"
    line = shlex.join(command(root)).replace("%", r"\%")
    if "\n" in line or "\r" in line:
        raise FinanceError("工作区路径不可包含换行")
    block = f"{start}\n* * * * * {line} >/dev/null 2>&1\n{end}\n"
    info = dict(marker=start, content=block)
    if dry:
        return info
    res = invoke("crontab", "-l", check=False)
    if res.returncode and not (res.returncode == 1 and "no crontab" in res.stderr.lower()):
        raise FinanceError("无法读取现有 crontab，已中止")
    lines = res.stdout.splitlines(keepends=True)
    markers = [s.rstrip("\r\n") for s in lines]
    installed = start in markers
    if action == "status":
        return info | dict(installed=installed)
    if installed:
        i = markers.index(start)
        if markers[i + 2:i + 3] != [end] or markers.count(start) != 1:
            raise FinanceError("调度标记块异常，已中止")
        del lines[i:i + 3]
    updated = "".join(lines)
    if action == "install":
        updated += ("\n" if updated and not updated.endswith("\n") else "") + block
    if updated != res.stdout:
        invoke("crontab", "-", content=updated)
    return info | dict(installed=action == "install")


def dispatch(store, args):
    root = store.root.resolve()
    key = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    label = "com.open-wealth-os.patrol." + key
    if sys.platform == "darwin":
        info = launch_agent(root, label, args.operation, args.dry_run)
    elif sys.platform.startswith("linux"):
        info = cron(root, key, args.operation, args.dry_run)
    else:
        raise FinanceError("仅支持 macOS LaunchAgent 与 Linux crontab")
    return dict(label=label, action=args.operation, dry_run=args.dry_run, **info)
