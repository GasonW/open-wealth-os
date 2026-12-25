"""Read attachments only from configured statement mailboxes."""
import email
import hashlib
import imaplib
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from email.policy import default
from pathlib import Path

from .storage import atomic_write, iso_date


def _imap_password(name, cfg):
    env_keys = [cfg.get("password_env"), f"WEALTH_OS_{name.upper()}_IMAP_PASSWORD", "WEALTH_OS_IMAP_PASSWORD"]
    for key in env_keys:
        if key and (val := os.getenv(key)):
            return "".join(val.split()) if cfg.get("host") == "imap.gmail.com" else val.strip()
    service = cfg.get("keychain_service")
    if sys.platform == "darwin" and service:
        account = cfg.get("keychain_account") or cfg.get("account") or ""
        cmd = ["security", "find-generic-password", "-s", service]
        if account:
            cmd.extend(["-a", account])
        cmd.append("-w")
        keychain = cfg.get("keychain")
        if keychain and Path(keychain).exists():
            cmd.append(str(keychain))
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        if res.returncode == 0 and res.stdout.strip():
            return "".join(res.stdout.split())
    return ""


def _resolve_folder(client, folder):
    if not folder or folder.upper() == "INBOX":
        return "INBOX"
    if folder.upper() in {"ALL", "\\ALL", "ALL_MAIL"}:
        status, boxes = client.list()
        if status == "OK" and boxes:
            for raw in boxes:
                line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
                if "\\All" in line:
                    match = re.search(r'"([^"]+)"\s*$', line)
                    if match:
                        return f'"{match.group(1)}"'
                    return line.rsplit(" ", 1)[-1]
        return "INBOX"
    if " " in folder and not (folder.startswith('"') and folder.endswith('"')):
        escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return folder


def fetch_mail(store, since="", provider="all"):
    start = iso_date(since) if since else date.today() - timedelta(days=30)
    mailboxes = {
        **(store.settings.get("mailboxes") or {}),
        **(store.config("integrations.local").get("mailboxes") or {}),
    }
    results = {}
    for name, cfg in mailboxes.items():
        if provider not in {"all", name}:
            continue
        password = _imap_password(name, cfg)
        if not password:
            results[name] = "未配置 IMAP 密码"
            continue
        senders = list(cfg.get("senders") or ())
        if not senders and cfg.get("sender"):
            senders = [cfg["sender"]]
        query = cfg.get("query") or ""
        if not senders and not query:
            results[name] = "未配置发件人筛选规则"
            continue
        count = 0
        try:
            with imaplib.IMAP4_SSL(cfg["host"], int(cfg.get("port", 993)), timeout=30) as client:
                client.login(cfg["account"], password)
                folder_name = _resolve_folder(client, cfg.get("folder", "INBOX"))
                sel_status, _ = client.select(folder_name, readonly=True)
                if sel_status != "OK":
                    results[name] = "无法打开邮箱目录"
                    continue
                uids = []
                seen_uids = set()
                search_ok = False
                if senders:
                    for sender in senders:
                        status, ids = client.search(None, "SINCE", start.strftime("%d-%b-%Y"), "FROM", sender)
                        if status == "OK" and ids and ids[0]:
                            search_ok = True
                            for uid in ids[0].split():
                                if uid not in seen_uids:
                                    seen_uids.add(uid)
                                    uids.append(uid)
                        elif status == "OK":
                            search_ok = True
                elif query:
                    status, ids = client.search(None, "X-GM-RAW", f'"{query}"')
                    if status == "OK":
                        search_ok = True
                        uids = ids[0].split() if ids and ids[0] else []
                if not search_ok:
                    results[name] = "检索失败"
                    continue
                base_dir = store.root / "raw/statements"
                known_hashes = {
                    row["sha256"]
                    for row in store.read("sources_manifest")
                    if row.get("sha256") and row.get("status") in {"ingested", "legacy_audited", "ignored"}
                }
                for uid in uids:
                    status, content = client.fetch(uid, "(BODY.PEEK[])")
                    if status != "OK" or not content or not isinstance(content[0], tuple):
                        continue
                    message = email.message_from_bytes(content[0][1], policy=default)
                    for part in message.iter_attachments():
                        filename = Path(part.get_filename() or "").name
                        if not filename or Path(filename).suffix.lower() not in {".pdf", ".zip", ".xlsx"}:
                            continue
                        data = part.get_payload(decode=True)
                        if not data:
                            continue
                        sha = hashlib.sha256(data).hexdigest()
                        if sha in known_hashes:
                            continue
                        flat = base_dir / filename
                        if flat.is_file() and hashlib.sha256(flat.read_bytes()).hexdigest() == sha:
                            continue
                        target = base_dir / sha / filename
                        if target.is_file():
                            continue
                        atomic_write(target, data)
                        known_hashes.add(sha)
                        count += 1
            results[name] = {"附件": count}
        except (OSError, imaplib.IMAP4.error) as exc:
            results[name] = type(exc).__name__
    return results or {"状态": "未配置匹配的结单邮箱"}
