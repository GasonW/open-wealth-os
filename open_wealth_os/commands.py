"""Agent-facing commands, including operations which require no active workspace."""
import argparse
import json
from pathlib import Path
import sys

from . import remote_sync, workspace, patrol, feishu_sync, scheduler, home, notes, updater
from .accounts import KINDS, MODES
from .cloud import pre_pull, post_write_sync
from .diagnose import diagnose
from .insight import insight_command
from .onboarding import STEPS, onboard
from .staging import stage
from .storage import MARKETS, iso_date, resolve_workspace

EXTENSIONS = {"patrol": patrol, "schedule": scheduler, "feishu": feishu_sync}
COMMANDS = {*EXTENSIONS, "member", "account", "asset", "config", "onboard", "stage", "diagnose", "insight", "remote", "connect-card"}


def build_flags(parser):
    parser.add_argument("--build", action=argparse.BooleanOptionalAction, default=True,
                        help="写入后刷新看板，批量脚本可用 --no-build")


def register(cmd):
    def group(key):
        return cmd.add_parser(key).add_subparsers(dest="operation", required=True)

    for name, module in EXTENSIONS.items():
        module.register(group(name))
    init = cmd.add_parser("init")
    init.add_argument("dir", type=Path)
    init.add_argument("--set-default", action="store_true")
    init.add_argument("--demo", action="store_true")
    init.add_argument("--obsidian", type=Path)
    cmd.add_parser("version").add_argument("--check", action="store_true")
    upgrade = cmd.add_parser("upgrade")
    upgrade.add_argument("--check", action="store_true", help="只检查，不更新")
    upgrade.add_argument("--force-notify", action="store_true", help="忽略提醒间隔")
    launch = cmd.add_parser("open")
    launch.add_argument("--tab", choices=home.TABS, default=home.TABS[0])
    launch.add_argument("--no-browser", action="store_true")
    publish = group("home").add_parser("publish")
    publish.add_argument("--to", required=True, choices=("icloud", "feishu"))
    publish.add_argument("--icloud-dir", type=Path)
    publish.add_argument("--dry-run", action="store_true")
    archive = group("note")
    archive.add_parser("list")
    save = archive.add_parser("save")
    save.add_argument("--title", required=True)
    save.add_argument("--category", choices=notes.CATEGORIES, default="研究")
    save.add_argument("--summary", default="")
    save.add_argument("--file", type=Path)
    build_flags(save)
    ws = group("workspace")
    ws.add_parser("current")
    ws.add_parser("use").add_argument("dir", type=Path)
    for name in ("member", "account", "asset"):
        sub = group(name)
        sub.add_parser("list")
        for op in (["add"] if name == "asset" else ["add", "update"]):
            p = sub.add_parser(op)
            p.add_argument("key", nargs="?")
            p.add_argument("--name")
            if name == "asset":
                p.add_argument("--code")
                p.add_argument("--market", choices=sorted(MARKETS), required=True)
                p.add_argument("--yahoo-symbol")
                continue
            p.add_argument("--id")
            if name == "member":
                p.add_argument("--role")
                p.add_argument("--insured", action=argparse.BooleanOptionalAction)
            else:
                p.add_argument("--kind", choices=sorted(KINDS))
                p.add_argument("--accounting-mode", choices=sorted(MODES))
                p.add_argument("--owner")
                p.add_argument("--statement-provider")
                p.add_argument("--broker-account-no")
                p.add_argument("--freshness-days", type=int)
                for field in ("currencies", "aliases", "default-expense-for"):
                    p.add_argument("--" + field, nargs="+")
                for field in ("include-in-networth", "include-in-portfolio"):
                    p.add_argument("--" + field, action=argparse.BooleanOptionalAction)
    cfg = group("config")
    cfg.add_parser("show")
    update = cfg.add_parser("set-update")
    update.add_argument("--mode", choices=updater.MODES, required=True)
    update.add_argument("--interval-hours", type=int)
    for key in ("set-modules", "set-benchmarks"):
        cfg.add_parser(key).add_argument("values", nargs="+")
    profile = cfg.add_parser("set-profile")
    profile.add_argument("--rigor-level", choices=["lite", "standard", "strict"])
    profile.add_argument("--storage-backend", choices=["local", "git", "feishu"])
    profile.add_argument("--employer")
    profile.add_argument("--correlation-guard")
    profile.add_argument("--target-allocation")
    profile.add_argument("--target-cash-buffer-months", type=int)
    profile.add_argument("--single-stock-max-pct", type=float)
    profile.add_argument("--view-adapters", nargs="+")
    ob = group("onboard")
    ob.add_parser("status")
    ob.add_parser("reset")
    ob.add_parser("skip").add_argument("step", choices=STEPS)
    done = ob.add_parser("complete")
    done.add_argument("step", choices=STEPS)
    done.add_argument("--patrol", choices=["daily", "weekly", "monthly", "annual", "off"])
    done.add_argument("--connect-via", choices=["local", "git", "feishu", "generic", "doubao", "claude", "codex", "t3"])
    batch = group("stage")
    batch.add_parser("create").add_argument("--file", type=Path)
    batch.add_parser("list")
    for operation in ("preview", "undo", "discard", "commit"):
        p = batch.add_parser(operation)
        p.add_argument("batch_id")
        if operation == "commit":
            build_flags(p)
            for option in ("skip-pre-opening", "skip-duplicates"):
                p.add_argument("--" + option, action="store_true")
    cmd.add_parser("diagnose").add_argument("--through", type=iso_date)
    ins = cmd.add_parser("insight")
    ins.add_argument("--batch", dest="batch_id")
    ins.add_argument("--file", type=Path)
    ins.add_argument("--stdin", action="store_true")
    ins.add_argument("--ephemeral", action="store_true")
    ins.add_argument("--through", type=iso_date)
    remote = group("remote")
    for op in ("status", "pull", "push"):
        remote.add_parser(op)
    for op in ("init-git", "connect-git"):
        p = remote.add_parser(op)
        p.add_argument("--url", required=True)
        p.add_argument("--branch", default="main" if op == "init-git" else None)
        if op == "init-git":
            p.add_argument("--auto-push", action="store_true")
        else:
            p.add_argument("--dir", required=True, type=Path)
            p.add_argument("--set-default", action="store_true")
    cmd.add_parser("connect-card").add_argument("--target", default="generic",
                                                choices=["doubao", "claude", "codex", "t3", "generic"])


def bootstrap(args):
    if args.command == "init":
        return workspace.initialize(args.dir, args.demo, args.set_default, args.obsidian)
    if args.command == "version":
        return updater.version(refresh=args.check)
    if args.command == "upgrade":
        return updater.version(refresh=True, upgrade=not args.check, force_notify=args.force_notify)
    if args.command == "config" and args.operation == "set-update":
        return updater.configure(args.mode, args.interval_hours)
    if args.command == "workspace":
        if args.operation == "use":
            return workspace.set_default(args.dir)
        return {"workspace": str(resolve_workspace(args.workspace))}
    if args.command == "remote" and args.operation == "connect-git":
        return remote_sync.connect_git(args.url, args.dir, args.set_default, args.branch)
    if args.command == "insight" and getattr(args, "ephemeral", False):
        raw = args.file.read_text(encoding="utf-8-sig") if args.file else sys.stdin.read()
        payload = json.loads(raw, parse_float=str) if raw.strip() else {}
        return insight_command(payload=payload, through=args.through, ephemeral=True)


def dispatch(store, args, mode):
    key, op = args.command, getattr(args, "operation", None)
    if key in EXTENSIONS:
        return EXTENSIONS[key].dispatch(store, args)
    if key == "diagnose":
        return diagnose(store, args.through)
    if key == "insight":
        payload = None
        if getattr(args, "file", None):
            payload = json.loads(args.file.read_text(encoding="utf-8-sig"), parse_float=str)
        elif getattr(args, "stdin", False):
            raw = sys.stdin.read()
            payload = json.loads(raw, parse_float=str) if raw.strip() else {}
        return insight_command(store, batch_id=args.batch_id, payload=payload, through=args.through,
                               ephemeral=bool(payload is not None and not args.batch_id))
    if key == "connect-card":
        return remote_sync.connect_card(store, args.target)
    if key == "remote":
        if op == "init-git":
            return remote_sync.init_git(store, args.url, args.branch, args.auto_push)
        return remote_sync.synchronize(store, op)
    if key == "onboard":
        return onboard(store, op, getattr(args, "step", None), patrol=getattr(args, "patrol", None),
                       connect_via=getattr(args, "connect_via", None))
    write = op in {"add", "update", "commit", "undo"} or op.startswith("set-")
    if write:
        pre_pull(store, push_mode=mode)
    if key == "stage":
        options = {}
        if op == "create":
            raw = args.file.read_text(encoding="utf-8-sig") if args.file else sys.stdin.read()
            options["payload"] = json.loads(raw, parse_float=str)
        if op == "commit":
            options.update(skip_duplicates=args.skip_duplicates, skip_pre_opening=args.skip_pre_opening,
                           build=args.build)
        result = stage(store, op, getattr(args, "batch_id", None), **options)
    else:
        result = workspace.configure(store, args)
    if write and result.get("status") != "blocked":
        synced = post_write_sync(store, message=f"chore: {key} {op}", push_mode=mode,
                                 rebuild=getattr(args, "build", True))
        if synced is not None:
            result["云端同步"] = synced
    return result
