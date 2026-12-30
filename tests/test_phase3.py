"""All remote services, credentials and system scheduling are simulated."""
import contextlib
from datetime import date, datetime, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from open_wealth_os import cli, feishu_sync as fs, notify, patrol, scheduler
from open_wealth_os.feishu_transport import LarkCLI, OpenAPI
from open_wealth_os.storage import FIELDS, FinanceError, Store, complete
from open_wealth_os.workspace import initialize, write_json


def response(data):
    res = MagicMock()
    res.__enter__.return_value = res
    res.status = 200
    res.read.return_value = json.dumps(data).encode()
    return res


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home), WEALTH_OS_VAULT="", WEALTH_OS_NO_PUSH="1",
                         FEISHU_APP_ID="", FEISHU_APP_SECRET="", WEALTH_OS_WEBHOOK_URL="")
        env.start()
        self.addCleanup(env.stop)
        self.root = self.home / "Downloads/sample data"
        initialize(self.root)
        self.store = Store(self.root)
        self.state = self.store.state / patrol.STATE
        self.local = self.root / "config/integrations.local.json"

    def fin(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["fin", "--workspace", str(self.root), *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main()
        self.assertEqual(rc, code, (args, out.getvalue(), err.getvalue()))
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def snapshot(self):
        return {p.relative_to(self.root): (p.stat().st_mtime_ns, p.read_bytes()) if p.is_file() else None
                for p in self.root.rglob("*")}


class Patrol(Sandbox):
    def test_preview_dry_status_no_side_effects(self):
        before = self.snapshot()
        for op in (["preview"], ["run", "--dry-run", "--due"]):
            reports = self.fin("patrol", *op, "--through", "2026-12-23")["reports"]
            self.assertEqual(len(reports), 4)
            self.assertEqual(reports[1]["period_key"], "2026-W52")
            self.assertTrue(reports[1]["review_prompts"])
        check = self.fin("check", "--through", "2026-12-23")
        self.assertNotIn("fin patrol run --cadence due", check["建议下一步"])
        self.assertEqual(check["需立即关注"], [])
        with patch.object(patrol, "clock", return_value=datetime(2026, 12, 24)):
            self.assertNotIn("fin patrol run --cadence due", self.fin("status")["建议下一步"])
        self.assertEqual(self.snapshot(), before)

    def test_readonly_with_recovery_journal(self):
        write_json(self.store.journal, {"status": "prepared", "files": {"expenses": None}})
        before = self.snapshot()
        self.assertIn("恢复", self.fin("patrol", "preview", code=2))
        self.assertEqual(before, self.snapshot())

    def test_catch_up_and_ack(self):
        args = ["patrol", "run", "--due", "--through", "2026-12-23"]
        reports = self.fin(*args)["reports"]
        self.assertEqual([r["status"] for r in reports], ["evaluated"] + ["delivered"] * 3)
        self.assertTrue(all(Path(r["report"]).exists() for r in reports))
        self.assertIn("复盘问题", Path(reports[1]["report"]).read_text())
        self.assertEqual(self.fin(*args)["reports"], [])
        self.assertFalse(self.fin("check", "--through", "2026-12-23")["需立即关注"])
        self.assertEqual(json.loads(self.state.read_text())["acknowledged"], {})
        self.fin("patrol", "ack", "--cadence", "weekly", "--period", "2026-W52")
        self.assertIn("2026-W52", self.fin("patrol", "show")["acknowledged"]["weekly"])

    def test_no_notify_and_external_retry(self):
        self.fin("patrol", "configure", "--channels", "local,webhook,smtp", "--no-daily",
                 "--no-monthly", "--no-annual")
        args = ["patrol", "run", "--through", "2026-12-23"]
        steps = []
        def save(path, data):
            steps.append(data["periods"]["weekly"]["2026-W52"]["status"])
            write_json(path, data)
        with patch.object(patrol, "write_json", side_effect=save), patch.object(notify, "deliver") as deliver:
            r = self.fin(*args, "--no-notify")["reports"][0]
            deliver.assert_not_called()
        self.assertTrue(Path(r["report"]).exists())
        self.assertEqual(steps[:3], ["due", "evaluated", "pending_delivery"])
        with patch.object(notify, "webhook", return_value=False), patch.object(notify, "send_email_alert", return_value={"sent": False}):
            r = self.fin(*args)["reports"][0]
            self.assertEqual(r["status"], "pending_delivery")
            self.assertEqual(r["receipts"]["local"]["digest"], "delivered")
        self.fin("patrol", "ack", "--cadence", "weekly")
        with patch.object(notify, "webhook", return_value=True), patch.object(notify, "send_email_alert", return_value={"sent": False}):
            self.assertEqual(self.fin(*args)["reports"][0]["status"], "delivered")
        with patch.object(notify, "webhook") as hook, patch.object(notify, "send_email_alert", return_value={"sent": True}):
            self.fin(*args)
            hook.assert_not_called()
        self.assertFalse(self.fin(*args)["reports"])

    def test_prior_pending_delivery_and_no_re_evaluation(self):
        self.fin("patrol", "configure", "--no-daily", "--no-monthly", "--no-annual")
        self.fin("patrol", "run", "--no-notify", "--through", "2026-12-23")
        with patch.object(patrol, "evaluate", side_effect=AssertionError):
            with patch.object(patrol, "clock", return_value=datetime(2026, 12, 28, 7, 20)):
                self.assertEqual(self.fin("patrol", "run")["reports"][0]["period_key"], "2026-W52")

    def test_pending_switch_channel(self):
        self.fin("patrol", "configure", "--channels", "webhook", "--no-daily", "--no-monthly", "--no-annual")
        args = ["patrol", "run", "--through", "2026-12-23"]
        self.fin(*args, "--no-notify")
        self.fin("patrol", "configure", "--channels", "local")
        self.assertEqual(self.fin(*args)["reports"][0]["status"], "delivered")
        self.assertFalse(self.fin(*args)["reports"])

    def test_period_summaries_exclude_future_rows(self):
        self.fin("config", "set-modules", "expenses")
        self.store.write("expenses", [
            complete("expenses", id=d, date=d, type="expense", currency="CNY", amount="1")
            for d in ("2026-01-01", "2026-12-01", "2026-12-21", "2026-12-23", "2026-12-24")])
        reports = self.fin("patrol", "preview", "--through", "2026-12-23")["reports"]
        self.assertEqual([r["summary"]["收支笔数"] for r in reports], [1, 2, 3, 4])

    def test_calendar_and_config(self):
        self.fin("patrol", "configure", "--weekly-weekday", "3", "--weekly-time", "10:00",
                 "--monthly-day-of-month", "31", "--annual-month", "2", "--annual-day", "29",
                 "--daily-times", "08:30,12:30", "--clear-prompts", "weekly", "--add-prompt", "weekly", "复盘")
        with patch.object(patrol, "clock", return_value=datetime(2026, 2, 25, 9)):
            info = self.fin("patrol", "show")
        self.assertEqual(info["config"]["review_prompts"]["weekly"], ["复盘"])
        self.assertEqual(info["schedules"]["weekly"]["next_due"], "2026-02-25T10:00:00")
        for name in ("monthly", "annual"):
            self.assertTrue(info["schedules"][name]["next_due"].startswith("2026-02-28"))
        self.assertEqual(info["schedules"]["daily"]["next_due"], "2026-02-25T12:30:00")
        self.assertEqual(patrol.period("weekly", date(2027, 1, 1)), "2026-W53")
        before = self.snapshot()
        for args in (["--weekly-time", "24:01"], ["--weekly-weekday", "0"], ["--channels", "bogus"],
                     ["--single-stock-max-pct", "nan"], ["--domains", "private"]):
            self.fin("patrol", "configure", *args, code=2)
        self.assertEqual(before, self.snapshot())

    def test_daily_silent_and_second_slot(self):
        self.fin("patrol", "configure", "--no-weekly", "--no-monthly", "--no-annual", "--channels", "webhook")
        with patch.object(notify, "webhook", return_value=True) as hook:
            with patch.object(patrol, "clock", return_value=datetime(2026, 12, 23, 10)):
                self.assertEqual(self.fin("patrol", "run")["reports"][0]["status"], "evaluated")
                self.assertFalse(self.fin("patrol", "run")["reports"])
                hook.assert_not_called()
            self.fin("config", "set-modules", "insurance")
            self.fin("patrol", "run", "--through", "2026-12-23")
            self.fin("patrol", "run", "--cadence", "daily", "--through", "2026-12-23")
            self.assertEqual(hook.call_count, 1)

    def test_thresholds_and_disabled_modules(self):
        from open_wealth_os.workspace import seed_demo
        seed_demo(self.store)
        today = date.today()
        self.store.write("price_quotes", self.store.read("price_quotes") + [
            complete("price_quotes", market="A股", currency="CNY", price="20", code="699998",
                     as_of_date=str(today - timedelta(days=1)))])
        write_json(self.root / "config/watchpoints.json", {"holdings": {"699998": {"add_price": "12"}}})
        self.fin("patrol", "configure", "--policy-renewal-advance-days", "90", "14")
        r = self.fin("patrol", "preview", "--cadence", "daily")["reports"][0]
        keys = {row["rule_key"].split(":")[0] for row in r["signals"]}
        self.assertTrue({"single_stock_max_pct", "allocation_drift_pct", "holding_drawdown_alert_pct",
                         "daily_price_move_pct", "add_price", "policy_renewal_advance_days"} <= keys)
        self.fin("config", "set-modules", "plans")
        self.assertFalse(self.fin("patrol", "preview")["reports"][0]["signals"])
        self.fin("config", "set-modules", "insurance")
        self.fin("patrol", "configure", "--enabled-domains", "portfolio_risk,stock_watchpoints")
        self.assertFalse(self.fin("patrol", "preview")["reports"][0]["signals"])

    def test_cash_anomaly_and_audit(self):
        self.fin("config", "set-modules", "networth", "expenses", "portfolio")
        self.fin("patrol", "configure", "--domains", "portfolio_risk,cashflow_budget,reconcile_audit")
        with patch("open_wealth_os.patrol_rules.cashflow_review", return_value={
                "全景家庭财务与资金路由": {"安全垫覆盖月数": 1, "配置对比": {}}, "总支出_CNY": 100}), \
                patch("open_wealth_os.patrol_rules.weekly_household_series", return_value={"latest": {
                    "week": "2026-W52", "netWorthCny": 100, "wowNetWorthPct": -10}}), \
                patch("open_wealth_os.patrol_rules.audit_messages", return_value=["差异"]):
            signals = self.fin("patrol", "preview")["reports"][0]["signals"]
            self.assertEqual({s["rule_key"].split(":")[0] for s in signals},
                             {"min_cash_buffer_months", "weekly_networth_anomaly_pct", "reconcile_audit"})


class Delivery(Sandbox):
    def test_webhook_providers(self):
        for host, key, success in [
                ("open.feishu.cn", "content", {"code": 0}), ("qyapi.weixin.qq.com", "text", {"errcode": 0}),
                ("api.day.app", "body", {"code": 200}), ("api.telegram.org", "chat_id", {"ok": True}),
                ("example.invalid", "title", {"ok": True})]:
            with patch.dict(os.environ, HOOK="https://" + host + "/test"), \
                    patch("urllib.request.urlopen", return_value=response(success)) as post:
                self.assertTrue(notify.webhook({"url_env": "HOOK", "chat_id": "test"}, "title", "hello"))
                self.assertIn(key, json.loads(post.call_args.args[0].data))
                post.return_value = response({"code": 500, "ok": False})
                self.assertFalse(notify.webhook({"url_env": "HOOK"}, "title", "hello"))

    def test_smtp_and_macos(self):
        write_json(self.local, dict(smtp=dict(user="sender@invalid", host="example.invalid",
                                             recipients=["test@invalid"], password_env="TEST_PASSWORD")))
        with patch.dict(os.environ, TEST_PASSWORD="dummy"), patch("smtplib.SMTP_SSL") as smtp:
            client = smtp.return_value.__enter__.return_value
            client.send_message.return_value = {}
            self.assertTrue(self.fin("patrol", "test-notify", "--channel", "smtp")["smtp"]["sent"])
            client.login.assert_called_once_with("sender@invalid", "dummy")
            client.send_message.side_effect = OSError("sensitive")
            res = self.fin("patrol", "test-notify", "--channel", "smtp")
            self.assertFalse(res["smtp"]["sent"])
            self.assertNotIn("sensitive", str(res))
        with patch.object(sys, "platform", "darwin"), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertTrue(self.fin("patrol", "test-notify", "--channel", "macos_notification")["macos_notification"]["sent"])
            self.assertEqual(run.call_args.args[0][0], "osascript")
        self.assertTrue(self.fin("patrol", "test-notify")["local"]["sent"])
        self.assertFalse(self.state.exists())

    def test_install_uninstall_preview(self):
        before = self.snapshot()
        key = hashlib.sha256(str(self.root).encode()).hexdigest()[:8]
        with patch("subprocess.run") as run:
            for action in ("install", "uninstall"):
                with patch.object(sys, "platform", "darwin"):
                    info = self.fin("schedule", action, "--dry-run")
                    data = plistlib.loads(info["content"].encode())
                    self.assertEqual(data["Label"], "com.open-wealth-os.patrol." + key)
                    self.assertIn(str(self.root), data["ProgramArguments"])
                    self.assertIn("TCC", str(info["warnings"]))
                    self.assertFalse(Path(info["path"]).exists())
                with patch.object(sys, "platform", "linux"):
                    cron = self.fin("schedule", action, "--dry-run")
                    self.assertIn("# open-wealth-os:" + key, cron["content"])
                    other = scheduler.dispatch(MagicMock(root=self.home), MagicMock(operation=action, dry_run=True))
                    self.assertNotEqual(cron["label"], other["label"])
            run.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def test_cron_preserves_other_jobs(self):
        existing = "0 1 * * * echo hello\n"
        with patch.object(sys, "platform", "linux"), patch.object(scheduler, "invoke") as invoke:
            invoke.return_value = subprocess.CompletedProcess([], 0, existing)
            self.fin("schedule", "install")
            updated = invoke.call_args.kwargs["content"]
            self.assertTrue(updated.startswith(existing))
            invoke.return_value = subprocess.CompletedProcess([], 0, updated)
            self.assertTrue(self.fin("schedule", "status")["installed"])
            self.fin("schedule", "uninstall")
            self.assertEqual(invoke.call_args.kwargs["content"], existing)


class Feishu(Sandbox):
    def setUp(self):
        super().setUp()
        self.expense = complete("expenses", id="x", date="2026-01-03", type="expense", amount="11", currency="CNY")
        self.store.write("expenses", [self.expense])
        self.dashboard = self.root / "reports/dashboard.html"
        self.dashboard.parent.mkdir(exist_ok=True)
        self.dashboard.write_text("<html>test</html>")

    def test_offline_doctor_privacy_allowlist_and_dry_run(self):
        with patch("shutil.which", return_value=None), patch("subprocess.run") as run, patch("urllib.request.urlopen") as post:
            info = self.fin("feishu", "bind", "--mode", "mirror", "--folder-token", "private")
            self.assertNotIn("private", str(info))
            self.assertIn("个人", str(info["warnings"]))
            self.assertFalse(self.fin("feishu", "status")["installed"])
            before = self.snapshot()
            result = self.fin("feishu", "push", "--dry-run")
            self.assertEqual(set(result["counts"]), set(fs.TABLES))
            self.assertEqual(self.snapshot(), before)
            for name in ("price_quotes", "fx_rates", "benchmark_quotes", "corporate_events", "sources_manifest"):
                self.assertIn("白名单", self.fin("feishu", "push", "--tables", name, code=2))
            self.assertIn("primary", self.fin("feishu", "pull", "--dry-run", code=2))
            self.assertIn("lark-cli", self.fin("feishu", "push", code=2))
            run.assert_not_called()
            post.assert_not_called()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "check-ignore", "-q", "config/integrations.local.json"], cwd=self.root, check=True)

    def test_limits_precede_network(self):
        with patch("subprocess.run") as run, patch("urllib.request.urlopen") as post:
            for count, status in ((1499, "ok"), (1500, "ok"), (2000, "ok"), (2001, "blocked")):
                with patch.object(fs, "local_rows", return_value=[self.expense] * count):
                    args = [] if count > 2000 else ["--dry-run"]
                    info = self.fin("feishu", "push", "--tables", "expenses", *args, code=int(status == "blocked"))
                    self.assertEqual(info["status"], status)
                    self.assertEqual("ROW_LIMIT_WARNING" in str(info["warnings"]), count >= 1500)
                    self.assertEqual("ROW_LIMIT_EXCEEDED" in str(info["errors"]), count > 2000)
            run.assert_not_called()
            post.assert_not_called()
        self.assertFalse(fs.health({"expenses": 20000}, {"space_type": "personal", "feishu_plan": "pro"})["errors"])
        self.assertTrue(fs.health({"expenses": 20001}, {"space_type": "personal", "feishu_plan": "pro"})["errors"])

    def test_lark_roundtrip_upsert_and_dashboard(self):
        rows, calls = {}, []
        def fake(argv, **kwargs):
            calls.append(argv)
            self.assertEqual(kwargs["cwd"], self.root)
            if argv[1] != "auth":
                self.assertEqual(argv[-2:], ["--as", "user"])
            op = argv[2]
            if op == "status":
                data = {"identity": "user", "verified": True}
            elif op == "+url-resolve":
                data = {"base_token": "base"}
            elif op == "+record-list":
                self.assertIn("--table-id", argv)
                data = dict(fields=FIELDS["expenses"], data=[list(r.values()) for r in rows.values()],
                            record_id_list=list(rows), has_more=False)
            elif op == "+record-upsert":
                data = {"created": True}
                path = self.root / argv[argv.index("--json") + 1][1:]
                rows["rec1"] = json.loads(path.read_text())
            elif op == "+upload":
                self.assertEqual(argv[argv.index("--file") + 1], "reports/dashboard.html")
                data = {"file_token": "stable"}
            else:
                self.fail(op)
            return subprocess.CompletedProcess(argv, 0, json.dumps({"ok": True, "data": data}))
        with patch("shutil.which", return_value="lark-cli"), patch("subprocess.run", side_effect=fake):
            info = self.fin("feishu", "bind", "--mode", "primary", "--base-url", "https://sample.feishu.cn/base/demo",
                            "--folder-token", "folder", "--space-type", "personal", "--table", "expenses=tab")
            self.assertTrue(info["ready"])
            self.assertFalse(info["warnings"])
            self.assertTrue(any("+url-resolve" in call for call in calls))
            args = ["feishu", "push", "--tables", "expenses"]
            self.assertEqual(self.fin(*args)["changed"], {"expenses": 1})
            self.assertIn("--folder-token", calls[-1])
            self.assertEqual(json.loads(self.local.read_text())["feishu"]["dashboard_file_token"], "stable")
            self.assertEqual(self.fin(*args)["changed"], {"expenses": 0})
            self.assertIn("--file-token", calls[-1])
            self.assertEqual(calls[-1][calls[-1].index("--file-token") + 1], "stable")
            self.store.write("expenses", [self.expense | {"amount": "22"}])
            self.fin(*args)
            updates = [a for a in calls if "+record-upsert" in a]
            self.assertEqual(len(updates), 2)
            self.assertNotIn("--record-id", updates[0])
            self.assertIn("rec1", updates[1])
            self.store.write("expenses", [])
            before = self.snapshot()
            self.fin("feishu", "pull", "--tables", "expenses", "--dry-run")
            self.assertEqual(before, self.snapshot())
            self.fin("feishu", "pull", "--tables", "expenses")
            self.assertEqual(self.store.read("expenses")[0]["amount"], "22")
            self.assertFalse(self.store.journal.exists())
            self.fin("feishu", "push", "--dashboard-only")
            self.assertIn("+upload", calls[-1])
            self.assertIn("豆包", str(self.fin("connect-card", "--target", "doubao")))
            self.assertNotIn("stable", str(self.fin("connect-card")))

    def test_import_first_csv(self):
        write_json(self.local, {"feishu": {"folder_token": "folder"}})
        data = [{"token": "base", "table_id": "tab"},
                {"fields": FIELDS["expenses"], "records": [{"record_id": "r", "fields": self.expense}]},
                {"file_token": "file"}]
        with patch.object(fs, "logged_in", return_value=True), patch.object(LarkCLI, "call", side_effect=data) as call:
            self.fin("feishu", "push", "--tables", "expenses")
            first = call.call_args_list[0].args
            self.assertEqual(first[:4], ("drive", "+import", "--type", "bitable"))
            self.assertIn("--folder-token", first)
            cfg = fs.config(self.store)
            self.assertEqual(cfg["table_map"]["expenses"], "tab")
            self.assertEqual(cfg["base_token"], "base")

    def test_git_mirror_card(self):
        self.fin("config", "set-profile", "--storage-backend", "git", "--view-adapters", "feishu_mirror")
        info = self.fin("connect-card", "--target", "doubao")
        self.assertIn("connect-git", info["init_command"])
        self.assertIn("lark-cli", str(info))
        self.assertIn("fin feishu push", str(info))

    def test_bad_header_duplicate_and_rollback(self):
        write_json(self.local, {"feishu": dict(mode="primary", base_token="base",
                                             table_map={"accounts": "a", "expenses": "b"})})
        rows = [dict(record_id="r", fields=self.expense)]
        acct = [dict(record_id="a", fields={"id": "sample", "metadata_json": '{"kind":"bank"}'})]
        with patch.object(fs, "logged_in", return_value=True), patch.object(LarkCLI, "records") as read:
            for result in [(["id"], rows), (FIELDS["expenses"], rows * 2), (FIELDS["expenses"], [])]:
                read.return_value = result
                self.fin("feishu", "pull", "--tables", "expenses", code=2)
                self.assertEqual(self.store.read("expenses"), [self.expense])
            read.side_effect = [(fs.HEADERS["accounts"], acct), (FIELDS["expenses"], rows)]
            with patch.object(Store, "write", side_effect=OSError("synthetic failure")):
                self.fin("feishu", "pull", "--tables", "accounts,expenses", code=2)
            self.assertEqual(self.store.config("accounts"), {})
            self.assertFalse(self.store.journal.exists())
            read.side_effect = [(fs.HEADERS["accounts"], acct)]
            self.fin("feishu", "pull", "--tables", "accounts")
            self.assertIn("sample", Store(self.root).accounts)

    def test_lark_paging_revision_and_id_checks(self):
        client = LarkCLI(self.root, {"base_token": "base"})
        first = dict(fields=["id"], data=[["a"]], record_id_list=["r"], has_more=True, rev=1)
        last = first | dict(data=[["b"]], record_id_list=["s"], has_more=False)
        with patch.object(client, "call", side_effect=[first, last]) as call:
            self.assertEqual(len(client.records("tab")[1]), 2)
            argv = call.call_args.args
            self.assertEqual(argv[argv.index("--offset") + 1], "1")
        with patch.object(client, "call", side_effect=[first, last | {"rev": 2}]):
            with self.assertRaises(FinanceError):
                client.records("tab")

    def test_openapi_auth_backoff_and_batches(self):
        error = HTTPError("dummy", 429, "rate", {"x-ogw-ratelimit-reset": "3"}, None)
        results = [response({"tenant_access_token": "test"}), error] + [response({"code": 0}) for _ in range(4)]
        with patch.dict(os.environ, FEISHU_APP_ID="app", FEISHU_APP_SECRET="test"), \
                patch("shutil.which", return_value=None), patch("time.sleep") as wait, \
                patch("urllib.request.urlopen", side_effect=results) as send:
            self.assertIs(fs.transport({"transport": "lark_cli"}), OpenAPI)
            api = OpenAPI(self.root, {"base_token": "test"})
            api.write("table", [{"fields": {"id": str(k)}} for k in range(1001)]
                      + [{"record_id": "r", "fields": {"id": "y"}}])
            wait.assert_called_once_with(3)
            calls = [c.args[0] for c in send.call_args_list]
            self.assertIn("tenant_access_token", calls[0].full_url)
            self.assertEqual([len(json.loads(c.data)["records"]) for c in calls[2:]], [500, 500, 1, 1])
            self.assertTrue(calls[-1].full_url.endswith("batch_update"))
            self.assertEqual(calls[-1].get_header("Authorization"), "Bearer test")

    def test_openapi_paging_and_dashboard(self):
        api = OpenAPI(self.root, {"base_token": "base", "dashboard_file_token": "stable"})
        with patch.object(api, "request", side_effect=[{"items": [1], "has_more": True, "page_token": "more"},
                                                       {"items": [2]}, {"file_token": "stable"}]) as req:
            self.assertEqual(api.items("records"), [1, 2])
            self.assertIn("page_token=more", req.call_args.args[0])
            self.assertEqual(api.upload(self.dashboard), "stable")
            self.assertIn(b"stable", req.call_args.args[1])

    def test_remote_size_preflight_before_first_write(self):
        write_json(self.local, {"feishu": dict(base_token="base", table_map={"expenses": "tab"})})
        rows = [{"record_id": str(i), "fields": self.expense | {"id": str(i)}} for i in range(2000)]
        with patch.object(fs, "logged_in", return_value=True), \
                patch.object(LarkCLI, "records", return_value=(FIELDS["expenses"], rows)), \
                patch.object(LarkCLI, "write") as write, patch.object(LarkCLI, "upload") as upload:
            info = self.fin("feishu", "push", "--tables", "expenses", code=1)
            self.assertIn("ROW_LIMIT_EXCEEDED", str(info))
            write.assert_not_called()
            upload.assert_not_called()
