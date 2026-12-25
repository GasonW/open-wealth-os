"""Automated daily market/statement watch and dual-channel (macOS + Email) notifications."""
from __future__ import annotations

from datetime import date, timedelta
from email.message import EmailMessage
import hashlib
import json
import os
from pathlib import Path
import smtplib
import ssl
import subprocess
import sys
import zipfile
import urllib.parse
import urllib.request
from http.client import HTTPException

from .events import refresh_events
from .i18n import asset_display
from .market import refresh
from .pulse import STATE as PULSE_STATE, pulse
from .reports import build
from .statements import import_pdfs, local_statement, pdf_passwords
from .storage import atomic_write

from .mail import fetch_mail


def send_macos_notification(title: str, message: str, *, subtitle: str = "") -> bool:
    if sys.platform != "darwin":
        return False
    script = (
        "on run argv\n"
        "  if (count of argv) >= 3 and (item 3 of argv) is not \"\" then\n"
        "    display notification (item 2 of argv) with title (item 1 of argv) subtitle (item 3 of argv) sound name \"Glass\"\n"
        "  else\n"
        "    display notification (item 2 of argv) with title (item 1 of argv) sound name \"Glass\"\n"
        "  end if\n"
        "end run"
    )
    try:
        proc = subprocess.run(
            ["osascript", "-e", script, title, message, subtitle],
            capture_output=True, text=True, check=False, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def setting(cfg, field, default=""):
    if cfg.get(field + "_env"):
        return os.getenv(cfg[field + "_env"], "")
    return cfg.get(field, default)


def send_email_alert(subject, body, *, recipients=None, config=None):
    cfg = config or {}
    sender = setting(cfg, "user", os.getenv("WEALTH_OS_SMTP_USER"))
    host = setting(cfg, "host", os.getenv("WEALTH_OS_SMTP_HOST"))
    secret = setting(cfg, "password", os.getenv("WEALTH_OS_SMTP_PASSWORD"))
    recipients = recipients or setting(cfg, "recipients", os.getenv("WEALTH_OS_RECIPIENTS", ""))
    if isinstance(recipients, str):
        recipients = [s.strip() for s in recipients.split(",") if s.strip()]
    if not all((sender, host, secret, recipients)):
        return {"sent": False, "errors": ["未配置邮件通知"]}
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, sender, ", ".join(recipients)
    msg.set_content(body)
    try:
        with smtplib.SMTP_SSL(host, int(setting(cfg, "port", os.getenv("WEALTH_OS_SMTP_PORT", "465"))),
                              context=ssl.create_default_context(), timeout=20) as smtp:
            smtp.login(sender, secret)
            failures = smtp.send_message(msg)
        return {"sent": len(failures) < len(recipients)}
    except (OSError, smtplib.SMTPException) as exc:
        return {"sent": False, "errors": [type(exc).__name__]}


def format_alert_lines(store, pulse_result: dict, statement_summary: dict | None = None) -> list[str]:
    lines = []
    if statement_summary:
        imported = statement_summary.get("文件导入", 0)
        new_trades = statement_summary.get("新增交易", 0) + statement_summary.get("升级交易", 0)
        new_flows = statement_summary.get("新增资金流水", 0)
        if imported and (new_trades or new_flows):
            lines.append(
                f"【新结单自动核销】导入 {imported} 份官方结单（新增/核销成交 {new_trades} 笔，资金流水 {new_flows} 笔）"
            )
    for sig in pulse_result.get("触发信号", []):
        kind = sig.get("类别", "")
        code = sig.get("代码", "")
        label = asset_display(store, code) if code else ""
        if kind in {"加仓", "减仓", "止损"}:
            lines.append(
                f"【{kind}阈值触发 · {sig.get('优先级', '关注')}】{label} ({code}) 现价 {sig.get('现价')} 触及预设{kind}线 {sig.get('阈值')}"
            )
        elif kind == "统一审计":
            lines.append(f"【{sig['优先级']} {sig['审计项']}】{sig['说明']}")
        elif kind == "数据新鲜度":
            lines.append(f"【数据新鲜度 · {sig.get('状态', '待更新')}】{sig['说明']}")
        elif kind == "口径待补录":
            lines.append(f"【口径待补录 · 紧急】{sig['说明']}")
        elif kind == "资产周度异动":
            lines.append(f"【家庭资产周度异动 · 紧急】{sig['说明']}")
        elif kind == "观察到期":
            lines.append(
                f"【观察窗口到期 · 紧急】{label} ({code}) 已达预设退出截止日 {sig.get('到期日')}（现价 {sig.get('现价')}），请按冻结决策卡执行退出"
            )
        elif kind == "价格变动":
            pct = float(sig.get("较确认价变动", 0)) * 100
            lines.append(f"【大幅波动】{label} ({code}) 较上次确认价变动 {pct:+.2f}%（现价 {sig.get('现价')}）")
        elif kind == "公司行动":
            lines.append(f"【分红/公司行动】{label} ({code}) 新增待跟进事件 {sig.get('事件')}（{sig.get('状态')}）")
        else:
            lines.append(f"【{kind}】{label or code} {sig}")
    return lines


def _unpack_statements(folder, warnings, store=None):
    passwords = None
    ignored_hashes = (
        {
            row["sha256"]
            for row in store.read("sources_manifest")
            if row.get("sha256") and row.get("status") == "ignored"
        }
        if store is not None
        else set()
    )
    for archive in folder.rglob("*"):
        if archive.suffix.lower() != ".zip" or archive.with_suffix(".pdf").exists():
            continue
        try:
            if not local_statement(archive):
                continue
            if ignored_hashes and hashlib.sha256(archive.read_bytes()).hexdigest() in ignored_hashes:
                continue
            with zipfile.ZipFile(archive) as bundle:
                members = [name for name in bundle.namelist() if name.lower().endswith(".pdf")
                           and not name.startswith("__MACOSX/") and not Path(name).name.startswith(".")]
            for member in members:
                # Stream only the PDF to memory. Never let the archive choose a destination directory.
                target = archive.parent / Path(member).name
                if target.exists():
                    continue
                if passwords is None:
                    passwords = pdf_passwords(store=store)
                data = None
                with zipfile.ZipFile(archive) as bundle:
                    for pwd in [pw.encode() for pw in passwords] + [None]:
                        try:
                            data = bundle.read(member, pwd=pwd)
                            break
                        except (RuntimeError, NotImplementedError):
                            continue
                if not data or not data.startswith(b"%PDF-"):
                    # Fallback to bsdtar for WinZip AES-256 encrypted archives (compress_type=99).
                    for pw in [*passwords, ""]:
                        cmd = ["bsdtar", "-xf", str(archive)]
                        if pw:
                            cmd.extend(["--passphrase", pw])
                        cmd.extend(["-O", "--", member])
                        try:
                            proc = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
                        except (OSError, subprocess.TimeoutExpired):
                            break
                        if proc.returncode == 0 and proc.stdout.startswith(b"%PDF-"):
                            data = proc.stdout
                            break
                if not data or not data.startswith(b"%PDF-"):
                    warnings.append(f"{archive.name} 结单解压失败")
                    continue
                with target.open("xb") as file:
                    file.write(data)
        except (OSError, RuntimeError, zipfile.BadZipFile, subprocess.TimeoutExpired):
            # Never echo exception details because TimeoutExpired argv can contain the passphrase.
            warnings.append(f"{archive.name} 结单解压异常")


def run_watch(
    store,
    *,
    today: date | None = None,
    sync_mail: bool = True,
    refresh_market: bool = True,
    notify: bool = True,
    test_notify: bool = False,
) -> dict:
    today = today or date.today()
    warnings = []
    mail_status = {}
    statement_summary = {"文件导入": 0, "新增交易": 0, "升级交易": 0, "新增资金流水": 0}

    if sync_mail:
        mail_status = fetch_mail(store, (today - timedelta(days=20)).isoformat())
        folder = store.root / "raw" / "statements"
        if folder.is_dir():
            try:
                _unpack_statements(folder, warnings, store=store)
                if any(p.suffix.lower() == ".pdf" and local_statement(p) for p in folder.rglob("*")):
                    result = import_pdfs(store, folder)
                    for label, key in (("文件导入", "文件导入"), ("新增交易", "新增"),
                                       ("升级交易", "升级"), ("新增资金流水", "新增资金流水")):
                        statement_summary[label] = int(result.get(key, 0))
            except Exception as exc:
                warnings.append(f"PDF 核销异常：{type(exc).__name__}")

    market_status = {}
    if refresh_market:
        try:
            market_status["行情"] = refresh(store)
        except Exception as exc:
            warnings.append(f"行情刷新异常：{exc}")
        try:
            ev = refresh_events(store)
            market_status["已核销差异"] = ev.get("已核销差异", [])
            if ev.get("来源告警"):
                warnings.extend(ev["来源告警"])
        except Exception as exc:
            warnings.append(f"分红事件刷新异常：{exc}")

    year, week, _ = today.isocalendar()
    week_tag = f"{year}-W{week:02d}"
    build_res = build(store, week_tag, today.isoformat()[:7], today)
    pulse_res = pulse(store, today, ack=False)
    alerts = format_alert_lines(store, pulse_res, statement_summary)

    # Weekly Monday patrol digest: summarize net-worth progression, open data gaps, and weekly follow-ups.
    state_path = store.root / PULSE_STATE
    pulse_state = json.loads(state_path.read_text()) if state_path.exists() else {}
    weekly_digest_due = (
        today.weekday() == 0
        and pulse_state.get("last_weekly_digest_week") != week_tag
        and not test_notify
    )
    weekly_lines = []
    if weekly_digest_due:
        latest_pt = pulse_res.get("周度资产趋势")
        if latest_pt:
            nw = latest_pt.get("netWorthCny") or 0
            fin = latest_pt.get("financialCny") or 0
            wow = latest_pt.get("wowFinancialCny")
            wow_pct = latest_pt.get("wowFinancialPct")
            wow_txt = f"（金融周环比 {wow:+,.0f} / {wow_pct:+.1f}%）" if wow is not None and wow_pct is not None else ""
            weekly_lines.append(f"【每周资产巡检 · {week_tag}】家庭净资产 ¥{nw:,.0f} · 金融资产 ¥{fin:,.0f}{wow_txt}")
        for gap in pulse_res.get("口径待补录") or ():
            weekly_lines.append(f"【待补录提醒】{gap['detail']}")
        for item in pulse_res.get("周度跟进") or ():
            if item.get("类别") != "口径待补录" and item.get("说明"):
                weekly_lines.append(f"【周度跟进 · {item['类别']}】{item['说明']}")

    if test_notify and not alerts:
        points = store.config("watchpoints").get("holdings", {})
        alerts = [f"自动盯盘自检（{today}），已挂载 {len(points)} 只标的锚点"]
        for code, point in sorted(points.items()):
            rules = [f"{label}{point[key]}" for key, label in (
                ("add_price", "加仓≤"), ("trim_price", "减仓≥"), ("stop_price", "止损≤"), ("deadline", "到期 ")
            ) if point.get(key)]
            if rules:
                alerts.append(f"{asset_display(store, code)} ({code}) " + " / ".join(rules))

    delivery = {"macos": False, "email": {"sent": False}}
    combined_alerts = alerts + [ln for ln in weekly_lines if ln not in alerts]
    if notify and combined_alerts:
        if test_notify and not pulse_res.get("触发信号"):
            title = "wealth-os 盯盘自检通过"
        elif weekly_digest_due and not alerts:
            title = f"wealth-os 每周巡检周报（{week_tag}）"
        else:
            title = f"wealth-os 盯盘提醒（{len(combined_alerts)} 条）"
        short_msg = "；".join(combined_alerts)[:180]
        delivery["macos"] = send_macos_notification(title, short_msg, subtitle=today.isoformat())
        body = (
            f"wealth-os 自动巡检通知（{today.isoformat()} · {week_tag}）\n"
            + "=" * 44 + "\n\n"
            + "\n".join(f"• {line}" for line in combined_alerts)
            + "\n\n"
            + (f"其余周度跟进：{len(pulse_res.get('周度跟进', []))} 项\n" if pulse_res.get("周度跟进") else "")
            + f"本地看板：{store.vault / '01_财务看板/财务看板.html'}\n"
        )
        delivery["email"] = send_email_alert(f"[wealth-os] {title} · {today.isoformat()}", body)

    if pulse_res and not test_notify and notify and combined_alerts and (delivery["macos"] or delivery["email"].get("sent")):
        pulse(store, today, ack=True)
        if weekly_digest_due:
            cur = json.loads(state_path.read_text()) if state_path.exists() else {}
            cur["last_weekly_digest_week"] = week_tag
            atomic_write(state_path, json.dumps(cur, indent=2, sort_keys=True, ensure_ascii=False) + "\n")

    return {
        "日期": today.isoformat(),
        "邮箱同步": mail_status,
        "结单核销": statement_summary,
        "行情刷新": market_status,
        "触发提醒": combined_alerts,
        "周报巡检": bool(weekly_digest_due),
        "通知投递": delivery,
        "看板告警": build_res.get("同步告警", []) + warnings,
    }


def webhook(cfg, title, body):
    url = setting(cfg, "url", os.getenv("WEALTH_OS_WEBHOOK_URL", ""))
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host:
        return False
    provider = cfg.get("provider", cfg.get("type", "auto"))
    if provider == "auto":
        provider = {"open.feishu.cn": "feishu", "open.larksuite.com": "feishu",
                    "qyapi.weixin.qq.com": "wecom", "api.day.app": "bark",
                    "api.telegram.org": "telegram"}.get(host, "generic")
    message = f"{title}\n{body}"
    payload = {
        "feishu": {"msg_type": "text", "content": {"text": message}},
        "wecom": {"msgtype": "text", "text": {"content": message}},
        "telegram": {"chat_id": setting(cfg, "chat_id"), "text": message},
        "bark": {"title": title, "body": body},
        "generic": {"title": title, "text": body},
    }[provider]
    req = urllib.request.Request(url, json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as res:
        if not 200 <= res.status < 300:
            return False
        raw = res.read()
    try:
        data = json.loads(raw)
    except ValueError:
        return provider == "generic"
    if provider == "generic":
        return not isinstance(data, dict) or (data.get("ok") is not False and data.get("success") is not False
                                              and data.get("code", 0) in (0, 200))
    if not isinstance(data, dict):
        return False
    return {"feishu": data.get("code", data.get("StatusCode")) == 0,
            "wecom": data.get("errcode") == 0, "bark": data.get("code") == 200,
            "telegram": data.get("ok") is True}[provider]


def local_report(path, body):
    atomic_write(path, body)
    return path.is_file()


CHANNELS = {
    "local": lambda cfg, title, body, path: local_report(path, body),
    "macos_notification": lambda cfg, title, body, path: send_macos_notification(title, body[:180]),
    "webhook": lambda cfg, title, body, path: webhook(cfg, title, body),
    "smtp": lambda cfg, title, body, path: send_email_alert(title, body, config=cfg)["sent"],
}


def deliver(store, channel, title, body, path):
    try:
        cfg = store.config("integrations.local").get(channel, {}) if channel in ("smtp", "webhook") else {}
        if CHANNELS[channel](cfg, title, body, path):
            return {"sent": True}
        return {"sent": False, "error": "未配置或通道未确认投递"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, HTTPException, smtplib.SMTPException) as exc:
        # Exception text may contain webhook secrets, message contents or credentials.
        return {"sent": False, "error": type(exc).__name__}
