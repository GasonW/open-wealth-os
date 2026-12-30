"""One local entry point, with explicit opt-in publishing of the self-contained view."""
from argparse import Namespace
from datetime import date, datetime
import os
from pathlib import Path
from uuid import uuid4
import webbrowser

from . import notes
from .storage import FinanceError, atomic_write

NAME = "家庭财务看板.html"
MONTHS = "月度看板"
TABS = ("持仓", "收支", "保险", "流水", "资产负债")


def compatibility_link(store):
    """Keep one physical page while old clients still read reports/dashboard.html."""
    source = store.root / NAME
    alias = store.root / "reports/dashboard.html"
    if not alias.is_symlink() and alias.exists() and alias.samefile(source):
        return
    alias.parent.mkdir(exist_ok=True)
    tmp = alias.with_name("." + uuid4().hex)
    try:
        os.link(source, tmp)
        os.replace(tmp, alias)
    except OSError:
        # Some cloud and removable filesystems do not implement hard links.
        atomic_write(alias, source.read_bytes())
    finally:
        tmp.unlink(missing_ok=True)


def metadata(store):
    path = store.root / NAME
    result = {"路径": str(path), "file_url": path.as_uri(), "生成时间": None, "是否最新": False}
    if path.is_file() and path.stat().st_size:
        stat = path.stat()
        stamp = datetime.fromtimestamp(stat.st_mtime)
        result["生成时间"] = stamp.strftime("%Y-%m-%d %H:%M")
        inputs = ((store.root / "ledger", "*.csv"), (store.root / "config", "*.json"),
                  (store.root / "config", "*.yaml"),
                  (notes.folder(store), "analysis-*.md"), (notes.folder(store), ".analysis-index.json"),
                  (store.state, "patrol_state.json"))
        result["是否最新"] = stamp.date() == date.today() and all(
            p.stat().st_mtime_ns <= stat.st_mtime_ns for root, pattern in inputs for p in root.glob(pattern)
            if p.is_file() and p.name not in {"integrations.local.json", "feishu.json"})
    return result


def ensure(store):
    info = metadata(store)
    if not info["是否最新"]:
        from .reports import build
        info = build(store)["首页"]
    return info


def open_home(store, tab, no_browser):
    info = ensure(store)
    url = info["file_url"] + "#" + tab
    opened = False
    if not no_browser:
        try:
            opened = webbrowser.open(url)
        except (webbrowser.Error, OSError, ValueError):
            pass
    return {"首页": info, "打开链接": url, "已打开": opened}


def publish(store, args):
    info = metadata(store) if args.dry_run else ensure(store)
    source = store.root / NAME
    result = {"首页": info, "目标": args.to, "dry_run": args.dry_run}
    if args.to == "feishu":
        from . import feishu_sync
        options = Namespace(operation="push", dashboard_only=True, tables=None, dry_run=args.dry_run,
                            dashboard_path=source)
        return result | feishu_sync.dispatch(store, options)
    drive = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs"
    target = (args.icloud_dir or drive / "OpenWealthOS").expanduser().resolve() / NAME
    if not args.dry_run:
        if not args.icloud_dir and not drive.is_dir():
            raise FinanceError("未检测到 iCloud Drive，请指定 --icloud-dir")
        atomic_write(target, source.read_bytes())
    return result | {"发布路径": str(target)}


def card(data):
    from . import __version__, updater
    assets, month = data["家庭参考净资产"], data["当月收支汇总"]
    positions = " · ".join(f"{code} ¥{value}" for code, value, _ in data["在持证券汇总"]["前5重仓"])
    todo = data["阻断项"] + data["需立即关注"]
    info = data["首页"]
    mode = updater.config()["mode"]
    version = data.get("版本更新") or {"auto": "自动更新", "notify": "定期提醒", "off": "已关闭检查"}[mode]
    return "\n".join([
        f'### 家庭财务 · {data["截至"]}',
        f'- **净资产** ¥{assets["净资产"]} · 周变化 {assets.get("周环比", "待积累")}',
        f'- **本月收支** 收入 ¥{month["收入"]} · 支出 ¥{month["支出"]} · 结余 ¥{month["结余"]}',
        f'- **核心持仓** {positions or "暂无已估值证券"}',
        f'- **待处理项** {len(todo)} 项' + (" · " + " / ".join(todo[:3]) if todo else ""),
        f'- [家庭财务首页]({info["file_url"]}) · {"最新" if info["是否最新"] else "待重建"}',
        f'- **版本** Open WealthOS v{__version__} · {version}',
    ])
