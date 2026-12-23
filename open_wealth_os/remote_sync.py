"""Git transport for private data workspaces. Credentials stay in Git's credential helper."""
import re
import shlex
from pathlib import Path
from urllib.parse import urlsplit

from .cloud import _git, _paths, _git_repo_sync_guard, _rebase_origin, cloud_sync
from .reports import build
from .storage import FinanceError, Store, atomic_write
from .workspace import TEMPLATE, set_default, write_json

PLACEHOLDER = "<PRIVATE_REPO_URL>"


def safe_url(url):
    if (not url or url.startswith("-") or any(ord(c) < 32 for c in url)
            or re.search(r"[?#%]|::|gh[pousr]_|github_pat_|glpat-|bearer|password|token[=:]", url, re.I)):
        raise FinanceError("请使用无凭据的私有仓库地址")
    if re.fullmatch(r"git@[\w.-]+:[\w./-]+", url):
        return url
    parsed = urlsplit(url)
    if parsed.scheme in {"https", "ssh"} and parsed.hostname:
        if parsed.password is not None or parsed.username not in ({"git", None} if parsed.scheme == "ssh" else {None}):
            raise FinanceError("仓库地址禁止内嵌凭据")
        if re.fullmatch(r"/[\w./-]+", parsed.path):
            return url
    if not parsed.scheme and "@" not in url:
        return str(Path(url).expanduser().resolve())
    if parsed.scheme == "file" and not parsed.netloc and parsed.path.startswith("/"):
        return url
    raise FinanceError("仅支持 HTTPS、Git SSH 与本地仓库")


def remote_url(root):
    if not (root / ".git").exists():
        return None
    proc = _git(root, "remote", "get-url", "origin", check=False)
    return proc.stdout.strip() if not proc.returncode else None


def public_address(root):
    try:
        url = safe_url(remote_url(root))
        return url if url.startswith(("https://", "ssh://", "git@")) else PLACEHOLDER
    except ValueError:
        return PLACEHOLDER


def ensure_ignore(root):
    path = root / ".gitignore"
    required = (TEMPLATE / ".gitignore").read_text()
    existing = path.read_text() if path.exists() else ""
    if not existing.endswith(required):
        atomic_write(path, existing + ("\n" if existing else "") + required)


def protected(path):
    parts = Path(path.lower()).parts
    return (parts[0] in {"state", "raw"} or path.lower().startswith(("config/local.", "config/auth.", "config/private."))
            or parts[-1].startswith(("id_rsa", "id_ed25519")) or
            any(re.search(r"credential|secret|password|token|^\.env|^\.netrc|\.local(\.|$)", p) for p in parts)
            or path.lower().endswith((".keystore", ".p12", ".pfx", ".key", ".pem", ".pdf", ".xlsx", ".xls", ".mp4", ".mov", ".zip")))


def check_tree(root, ref=None):
    args = ("ls-tree", "-rz", ref) if ref else ("ls-files", "--stage", "-z")
    for item in _paths(_git(root, *args).stdout):
        meta, path = item.split("\t", 1)
        if protected(path) or meta.startswith(("120000", "160000")):
            raise FinanceError("仓库含敏感文件、符号链接或子模块，已阻断同步")


def check_outgoing(root, branch):
    """Reject even deleted secrets in unpublished commits."""
    args = ["log", "--format=", "--name-only", "--no-renames", "-z", "HEAD"]
    ref = "origin/" + branch
    if not _git(root, "rev-parse", "--verify", ref, check=False).returncode:
        args.append("^" + ref)
    if any(protected(p) for p in _paths(_git(root, *args).stdout)):
        raise FinanceError("待推送历史中含敏感文件，已阻断推送")


def guard(root, branch):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]*", branch) or _git(
            root, "check-ref-format", "--branch", branch, check=False).returncode:
        raise FinanceError("无效分支名")
    safe_url(remote_url(root))
    if _git(root, "remote", "get-url", "--push", "--all", "origin").stdout.splitlines() != [remote_url(root)]:
        raise FinanceError("推送地址与拉取地址不一致")
    check_tree(root)


def status(store):
    root = store.root
    bound = bool(remote_url(root))
    return dict(storage_backend=store.settings["storage_backend"], url=public_address(root),
                bound=bound, branch=_git(root, "branch", "--show-current").stdout.strip() if bound else None,
                auto_push=store.settings.get("git_sync", {}).get("auto_push", False),
                dirty=bool(_git(root, "status", "--porcelain").stdout) if bound else None)


def init_git(store, url, branch="main", auto_push=False):
    root = store.root
    url = safe_url(url)
    if not (root / ".wealth-os.json").is_file():
        raise FinanceError("需要独立数据工作区")
    if not (root / ".git").exists():
        _git(root, "init", "-b", branch)
    if _git(root, "branch", "--show-current").stdout.strip() != branch:
        raise FinanceError("当前分支与指定分支不符")
    current = remote_url(root)
    if current and current != url:
        raise FinanceError("已绑定其他 origin，请先核对远端")
    if not current:
        _git(root, "remote", "add", "origin", url)
    guard(root, branch)
    ensure_ignore(root)
    settings = store.settings | dict(storage_backend="git", git_sync=dict(enabled=True, branch=branch, auto_push=auto_push))
    write_json(root / "config/household.json", settings)
    store.reload_config()
    return status(store)


def connect_git(url, directory, use=False, branch=None):
    url = safe_url(url)
    root = directory.expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise FinanceError("接入目标目录须为空")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    branches = [line.split("refs/heads/", 1)[1] for line in _git(root, "ls-remote", "--heads", url).stdout.splitlines()]
    branch = branch or ("main" if "main" in branches else branches[0] if len(branches) == 1 else None)
    if branch not in branches:
        raise FinanceError("未找到目标分支，请先推送或指定 --branch")
    _git(root, "clone", "--no-checkout", "--single-branch", "--branch", branch, "--", url, ".")
    check_tree(root, "HEAD")
    _git(root, "checkout", branch)
    if not (root / ".wealth-os.json").is_file() or not (root / "ledger").is_dir():
        raise FinanceError("远端不是数据工作区")
    store = Store(root, vault=root / "vault")
    with store.lock():
        guard(root, branch)
        ensure_ignore(root)
        if store.settings["storage_backend"] != "git" or store.settings["git_sync"].get("branch") != branch:
            raise FinanceError("远端未按指定分支初始化")
        build(store)
    if use:
        set_default(root)
    return status(store) | dict(workspace=str(root))


def synchronize(store, operation):
    if operation == "status":
        return status(store)
    root = store.root
    cfg = store.settings["git_sync"]
    branch = cfg.get("branch", "main")
    if not cfg.get("enabled"):
        raise FinanceError("请先运行 fin remote init-git")
    guard(root, branch)
    ok, reason, _ = _git_repo_sync_guard(root, branch)
    if not ok:
        raise FinanceError(reason)
    if operation == "push":
        ensure_ignore(root)
        return cloud_sync(store, auto_paths_only=True)
    if _git(root, "status", "--porcelain", "--untracked-files=no").stdout:
        raise FinanceError("存在本地变更，请先提交或执行 fin remote push")
    _git(root, "fetch", "origin", branch)
    check_tree(root, "origin/" + branch)
    try:
        _rebase_origin(root, branch)
    except FinanceError:
        _git(root, "rebase", "--abort", check=False)
        raise
    store.reload_config()
    build(store)
    return status(store) | dict(pulled=True)


def connect_card(store, target):
    backend = store.settings["storage_backend"]
    url = public_address(store.root) if backend == "git" else PLACEHOLDER
    command = f"fin remote connect-git --url {shlex.quote(url)} --dir ./wealth-data --set-default"
    branch = store.settings["git_sync"].get("branch", "main")
    if (branch != "main" and re.fullmatch(r"[A-Za-z0-9._/-]+", branch)
            and not re.search("token|password|secret|gh[pousr]_|github_pat_|glpat-", branch, re.I)):
        command += " --branch " + shlex.quote(branch)
    card = dict(target=target, storage_backend=backend, repo_url=url, init_command=command,
                instructions=["安装 Open WealthOS 并用 Git 凭据管理器授权私有仓库",
                              "仅在 Git 后端执行接入命令，其他后端须先绑定私有仓库",
                              "进入工作区运行 fin check 和 fin onboard status",
                              "写前 fin remote pull，核对 fin stage preview 后提交，最后 fin remote push"],
                local_init="fin init ./wealth-data --set-default")
    if backend == "feishu" or "feishu_mirror" in store.settings["view_adapters"]:
        from .feishu_sync import config
        cfg = config(store)
        primary = backend == "feishu"
        mode = "primary" if primary else "mirror"
        card.update(feishu_mode=mode, transport=cfg["transport"])
        if primary or backend != "git":
            card.update(repo_url=None, init_command=card["local_init"], instructions=[])
        card["instructions"].extend([
            "手机豆包等 Agent 仅访问本人授权的个人飞书空间，勿将凭据粘贴到聊天。",
            "在执行端安装 lark-cli 并运行 lark-cli auth login，使用 --as user。" if cfg["transport"] == "lark_cli"
            else "在执行端设置 FEISHU_APP_ID、FEISHU_APP_SECRET 并授权个人空间。",
            f'fin feishu bind --mode {mode} --transport {cfg["transport"]} --space-type personal --base-url <PRIVATE_BASE_URL>',
            "运行 fin feishu doctor，确认成员、账户、列名和表映射。",
            "写前 fin feishu pull，运行 fin check，写后 fin build 和 fin feishu push。" if primary
            else "飞书为只读投影，主账本更新后执行 fin build 和 fin feishu push，禁止从镜像回写。",
        ])
    return card
