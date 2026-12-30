"""Explicit, bounded projection of the business ledger to a private Feishu Base."""
import json
import os
import re
import shutil
from urllib.parse import urlsplit

from .accounts import normalize_accounts
from .feishu_transport import LarkCLI, OpenAPI, logged_in
from .remote_sync import ensure_ignore
from .storage import FIELDS, FinanceError
from .workspace import split, write_json

TABLES = ("accounts", "opening_balances", "asset_snapshots", "wealth_holdings", "trades", "cashflows",
          "fund_cashflows", "expenses", "insurance_policies", "pending_reconciliations")
HEADERS = {name: (["id", "metadata_json"] if name == "accounts" else FIELDS[name]) for name in TABLES}
PRIVACY = "请确认使用个人飞书空间，严禁将私人资产放入公司或组织空间。"


def config(store):
    cfg = dict(mode="mirror", transport="lark_cli", base_url="", base_token="", table_map={},
               folder_token="", dashboard_file_token="", space_type="unknown", feishu_plan="free")
    for source in (store.config("feishu"), store.config("integrations.local").get("feishu", {})):
        cfg.update({key: source[key] for key in cfg if key in source})
    if cfg["mode"] not in ("primary", "mirror") or cfg["transport"] not in ("lark_cli", "openapi"):
        raise FinanceError("飞书模式或传输配置无效")
    if not isinstance(cfg["table_map"], dict) or set(cfg["table_map"]) - set(TABLES):
        raise FinanceError("飞书表映射超出白名单")
    if len(set(cfg["table_map"].values())) != len(cfg["table_map"]):
        raise FinanceError("禁止多张业务表绑定同一远端表")
    return cfg


def save(store, cfg, shared=False):
    if shared:
        write_json(store.root / "config/feishu.json", cfg)
    else:
        ensure_ignore(store.root)
        data = store.config("integrations.local")
        write_json(store.root / "config/integrations.local.json", data | {"feishu": cfg})


def local_rows(store, name):
    if name == "accounts":
        return [dict(id=k, metadata_json=json.dumps(v, ensure_ascii=False, sort_keys=True))
                for k, v in sorted(store.config("accounts").items())]
    return store.read(name)


def health(counts, cfg):
    limit = 20000 if cfg["feishu_plan"] == "pro" else 2000
    warnings = [] if cfg["space_type"] == "personal" else [PRIVACY]
    blocked = []
    for name, n in counts.items():
        if n >= 1500:
            warnings.append(f"ROW_LIMIT_WARNING {name} {n} 行，免费版单表上限 2000 行，建议归档或切换私有 Git")
        if n > limit:
            blocked.append(f"ROW_LIMIT_EXCEEDED {name} {n} > {limit}")
    return dict(counts=counts, limit=limit, warnings=warnings, errors=blocked,
                status="blocked" if blocked else "ok")


def transport(cfg):
    if cfg["transport"] == "openapi" or (not shutil.which("lark-cli") and credentials()):
        return OpenAPI
    return LarkCLI


def credentials():
    return bool(os.getenv("FEISHU_APP_ID") and os.getenv("FEISHU_APP_SECRET"))


def doctor(store, cfg):
    installed = bool(shutil.which("lark-cli"))
    client = transport(cfg)
    login = installed and logged_in(store.root)
    report = health({n: len(local_rows(store, n)) for n in TABLES}, cfg)
    return report | dict(mode=cfg["mode"], transport=cfg["transport"], effective_transport=client.__name__,
                         installed=installed, logged_in=login, openapi_credentials=credentials(),
                         base_bound=bool(cfg["base_token"]), folder_bound=bool(cfg["folder_token"]),
                         dashboard_bound=bool(cfg["dashboard_file_token"]), space_type=cfg["space_type"],
                         unmapped=[n for n in TABLES if n not in cfg["table_map"]],
                         ready=bool(cfg["base_token"] and (login if client is LarkCLI else credentials())))


def resolve(client, url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not (parsed.hostname or "").endswith((".feishu.cn", ".larksuite.com"))
            or parsed.username or parsed.password):
        raise FinanceError("请提供飞书多维表格 HTTPS 链接")
    if isinstance(client, LarkCLI):
        if not shutil.which("lark-cli"):
            return None
        return client.resolve(url)
    match = re.search(r"/(?:base|bitable)/([A-Za-z0-9_-]+)", parsed.path)
    if not match:
        raise FinanceError("OpenAPI 需提供 Base 直链或 --base-token")
    return match[1]


def bind(store, cfg, args):
    if args.shared_config and store.config("integrations.local").get("feishu"):
        raise FinanceError("本机已有优先级更高的飞书配置，请先合并")
    for key in ("mode", "space_type", "transport", "feishu_plan", "folder_token", "dashboard_file_token"):
        if getattr(args, key) is not None:
            cfg[key] = getattr(args, key)
    if args.base_url or args.base_token:
        old = cfg["base_token"]
        cfg["base_url"] = args.base_url or ""
        cfg["base_token"] = args.base_token or resolve(transport(cfg)(store.root, cfg), args.base_url) or ""
        if old != cfg["base_token"]:
            cfg["table_map"] = {}
    for pair in args.table:
        name, sep, tid = pair.partition("=")
        if name not in TABLES or not sep or not tid:
            raise FinanceError("请使用 --table 业务表名=远端表ID")
        cfg["table_map"][name] = tid
    if len(set(cfg["table_map"].values())) != len(cfg["table_map"]):
        raise FinanceError("禁止多张业务表绑定同一远端表")
    save(store, cfg, args.shared_config)
    settings = store.settings.copy()
    adapters = [a for a in settings["view_adapters"] if a != "feishu_mirror"]
    if cfg["mode"] == "primary":
        settings.update(storage_backend="feishu", git_sync=dict(enabled=False, auto_push=False))
    else:
        adapters.append("feishu_mirror")
        if settings["storage_backend"] == "feishu":
            settings["storage_backend"] = "local"
    settings["view_adapters"] = adapters
    write_json(store.root / "config/household.json", settings)
    store.reload_config()
    return doctor(store, cfg)


def index(rows):
    result = {}
    for row in rows:
        key = row.get("id")
        if not isinstance(key, str) or not key.strip() or key in result:
            raise FinanceError("业务 id 缺失或重复，请先核实数据")
        result[key] = row
    return result


def remote_rows(client, name, table):
    header, items = client.records(table)
    expected = HEADERS[name]
    if header is None and items:
        header = list(items[0]["fields"])
    if header is None or len(header) != len(expected) or set(header) != set(expected):
        raise FinanceError(f"{name} 远程表头校验失败")
    rows, ids = [], {}
    for item in items:
        fields = item["fields"]
        if set(fields) - set(expected) or any(isinstance(v, (dict, list, bool)) for v in fields.values()):
            raise FinanceError(f"{name} 远程字段类型或表头错误，请使用文本列")
        row = {k: str(fields[k]) if fields.get(k) is not None else "" for k in expected}
        rows.append(row)
        if not isinstance(item.get("record_id"), str) or not item["record_id"]:
            raise FinanceError("缺少飞书记录 ID")
        ids[row["id"]] = item["record_id"]
    if len(set(ids.values())) != len(ids):
        raise FinanceError("飞书记录 ID 重复，请核对分页结果")
    return index(rows), ids


def pull(store, remote, allow_empty):
    if not allow_empty and any(not rows and local_rows(store, name) for name, rows in remote.items()):
        raise FinanceError("空表将清空本地数据，请核对映射后显式指定 --allow-empty")
    if "accounts" in remote:
        accounts = {k: json.loads(row["metadata_json"]) for k, row in remote["accounts"].items()}
        if not all(isinstance(v, dict) for v in accounts.values()):
            raise FinanceError("账户配置格式无效")
        normalize_accounts(store, accounts)
    with store.transaction(*remote):
        for name, rows in remote.items():
            if name == "accounts":
                write_json(store.root / "config/accounts.json", accounts)
            else:
                store.write(name, list(rows.values()))
    store.reload_config()


def synchronize(store, cfg, args):
    pushing = args.operation == "push"
    if not pushing and cfg["mode"] != "primary":
        raise FinanceError("仅 primary 模式允许 pull")
    dashboard_only = getattr(args, "dashboard_only", False)
    names = list(dict.fromkeys(split(args.tables))) if args.tables else list(TABLES)
    if not names or set(names) - set(TABLES):
        raise FinanceError("仅允许同步白名单业务表，禁止同步行情缓存")
    if dashboard_only:
        names = []
    local = {n: local_rows(store, n) for n in names}
    info = health({n: len(rows) for n, rows in local.items()}, cfg)
    path = getattr(args, "dashboard_path", store.root / "reports/dashboard.html")
    upload = pushing and path.is_file()
    info.update(dry_run=args.dry_run, operation=args.operation, dashboard=upload,
                transport=transport(cfg).__name__, tables=names)
    if info["errors"] or args.dry_run:
        return info
    if dashboard_only and not upload:
        raise FinanceError("请先运行 fin build 生成看板")
    if pushing and not upload:
        info["warnings"].append("本地看板尚未生成，仅同步业务表")
    if not (store.config("feishu") or store.config("integrations.local").get("feishu")):
        raise FinanceError("请先运行 fin feishu bind 选择目标空间")
    client = transport(cfg)(store.root, cfg)
    if isinstance(client, LarkCLI) and not logged_in(store.root):
        raise FinanceError("lark-cli 未安装或登录失效，请执行 lark-cli auth login 或配置 OpenAPI")
    shared = bool(store.config("feishu") and not store.config("integrations.local").get("feishu"))
    if names and not cfg["base_token"] and cfg["base_url"]:
        cfg["base_token"] = resolve(client, cfg["base_url"])
        if not cfg["base_token"]:
            raise FinanceError("无法解析飞书链接")
    if pushing:
        for rows in local.values():
            index(rows)
    if names and not cfg["base_token"]:
        if not pushing or not isinstance(client, LarkCLI) or not cfg["folder_token"]:
            raise FinanceError("请先绑定飞书 Base 或指定 lark-cli 导入目录")
        store.state.mkdir(exist_ok=True)
        first = next((name for name in names if local[name]), names[0])
        token, table = client.import_csv(first, HEADERS[first], local[first])
        if not token:
            raise FinanceError("导入未返回 Base，请检查飞书导入任务")
        cfg["base_token"] = token
        save(store, cfg, shared)
        if not table:
            tables = client.tables()
            table = tables.get(first) or (next(iter(tables.values())) if len(tables) == 1 else None)
        if not table:
            raise FinanceError("请用 --table 绑定导入后的表 ID")
        cfg["table_map"][first] = table
        save(store, cfg, shared)
    mapping = cfg["table_map"]
    if any(n not in mapping for n in names):
        found = client.tables()
        mapping.update({n: found[n] for n in names if n not in mapping and n in found})
    if len(set(mapping.values())) != len(mapping):
        raise FinanceError("重复的远端表映射")
    remote, changes, counts = {}, {}, {}
    for name in names:
        if name not in mapping and not pushing:
            raise FinanceError(f"{name} 尚未绑定远端表")
        rows, ids = remote_rows(client, name, mapping[name]) if name in mapping else ({}, {})
        remote[name] = rows
        if pushing:
            changes[name] = [dict(fields=r, **({"record_id": ids[r["id"]]} if r["id"] in ids else {}))
                             for r in local[name] if rows.get(r["id"]) != r]
            counts[name] = len(rows.keys() | index(local[name]).keys())
        else:
            counts[name] = len(rows)
    warnings = info["warnings"]
    info.update(health(counts, cfg))
    info["warnings"] = list(dict.fromkeys(warnings + info["warnings"]))
    if info["errors"]:
        return info
    if not pushing:
        pull(store, remote, args.allow_empty)
        return info
    store.state.mkdir(exist_ok=True)
    for name in names:
        if name not in mapping:
            table = client.create(name, HEADERS[name])
            if not table or table in mapping.values():
                raise FinanceError("建表未返回唯一 ID")
            mapping[name] = table
            save(store, cfg, shared)
        if changes[name]:
            client.write(mapping[name], changes[name])
    info["changed"] = {n: len(rows) for n, rows in changes.items()}
    if upload:
        previous = cfg["dashboard_file_token"]
        token = client.upload(path)
        if not token or (previous and previous != token):
            raise FinanceError("上传未返回稳定的看板文件标识，请核对云端")
        cfg["dashboard_file_token"] = token
    save(store, cfg, shared)
    return info


def dispatch(store, args):
    try:
        cfg = config(store)
        if args.operation in ("status", "doctor"):
            return doctor(store, cfg)
        if args.operation in ("init", "bind"):
            return bind(store, cfg, args)
        return synchronize(store, cfg, args)
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
        raise FinanceError("飞书配置或远端数据结构无效") from None


def register(sub):
    sub.add_parser("doctor", aliases=["status"])
    p = sub.add_parser("bind", aliases=["init"])
    p.add_argument("--mode", choices=["mirror", "primary"], required=True)
    p.add_argument("--transport", choices=["lark_cli", "openapi"])
    p.add_argument("--space-type", choices=["personal", "unknown"])
    p.add_argument("--feishu-plan", choices=["free", "pro"])
    p.add_argument("--shared-config", action="store_true", help="显式写入私有工作区 config/feishu.json")
    p.add_argument("--table", action="append", default=[], metavar="NAME=ID")
    target = p.add_mutually_exclusive_group()
    target.add_argument("--base-url")
    target.add_argument("--base-token")
    p.add_argument("--folder-token")
    p.add_argument("--dashboard-file-token")
    for op in ("push", "pull"):
        p = sub.add_parser(op)
        p.add_argument("--dry-run", action="store_true")
        group = p.add_mutually_exclusive_group()
        group.add_argument("--tables", nargs="+")
        if op == "push":
            group.add_argument("--dashboard-only", action="store_true")
        else:
            p.add_argument("--allow-empty", action="store_true")
