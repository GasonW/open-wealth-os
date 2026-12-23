"""Read attachments only from configured statement mailboxes."""
import email
import hashlib
import imaplib
import os
from datetime import date, timedelta
from email.policy import default
from pathlib import Path
from .storage import atomic_write, iso_date


def fetch_mail(store, since="", provider="all"):
    start = iso_date(since) if since else date.today() - timedelta(days=30)
    results = {}
    for name, cfg in store.settings.get("mailboxes", {}).items():
        if provider not in {"all", name}:
            continue
        password = os.getenv("WEALTH_OS_IMAP_PASSWORD")
        if not password:
            results[name] = "未配置 IMAP 密码"
            continue
        count = 0
        try:
            with imaplib.IMAP4_SSL(cfg["host"], timeout=30) as client:
                client.login(cfg["account"], password)
                client.select(cfg.get("folder", "INBOX"), readonly=True)
                status, ids = client.search(None, "SINCE", start.strftime("%d-%b-%Y"), "FROM", cfg["sender"])
                if status != "OK":
                    results[name] = "检索失败"
                    continue
                for uid in ids[0].split():
                    status, content = client.fetch(uid, "(BODY.PEEK[])")
                    if status != "OK":
                        continue
                    message = email.message_from_bytes(content[0][1], policy=default)
                    for part in message.iter_attachments():
                        filename = Path(part.get_filename() or "").name
                        if Path(filename).suffix.lower() not in {".pdf", ".zip", ".xlsx"}:
                            continue
                        data = part.get_payload(decode=True)
                        if data:
                            folder = store.root / "raw/statements" / hashlib.sha256(data).hexdigest()
                            atomic_write(folder / filename, data)
                            count += 1
            results[name] = {"附件": count}
        except (OSError, imaplib.IMAP4.error) as exc:
            results[name] = type(exc).__name__
    return results or {"状态": "未配置匹配的结单邮箱"}
