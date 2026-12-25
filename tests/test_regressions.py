"""Regression tests for full dashboard restoration, import_pdfs dedup/keychain, and IMAP mail."""
from __future__ import annotations

import email.message
import hashlib
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from open_wealth_os import mail, notify, statements
from open_wealth_os.accounts import defaults
from open_wealth_os.reports import build
from open_wealth_os.storage import Store, complete


class Regressions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "ledger").mkdir()
        (self.root / "vault").mkdir()
        (self.root / "raw" / "statements").mkdir(parents=True)
        (self.root / "config" / "household.json").write_text(
            json.dumps(defaults() | {
                "members": [
                    {"id": "self", "name": "成员甲", "role": "self"},
                    {"id": "spouse", "name": "成员乙", "role": "spouse"},
                ],
                "insured_members": ["成员甲", "成员乙"],
                "enabled_modules": {
                    "networth": True, "portfolio": True, "expenses": True, "insurance": True, "plans": True,
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.root / "config" / "accounts.json").write_text(
            json.dumps({
                "BROKER_A": {
                    "name": "券商A", "owner": "self", "kind": "brokerage",
                    "accounting_mode": "full_ledger", "currencies": ["USD", "HKD", "CNY"],
                    "statement_provider": "futu",
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.root / "config" / "categories.yaml").write_text(
            json.dumps({"expense": {"餐饮": ["日常"]}, "income": {"工资": ["薪资"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.root / "config" / "assets.yaml").write_text("{}", encoding="utf-8")
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_dashboard_and_period_statement_sections(self):
        self.store.write("fx_rates", [
            complete("fx_rates", date="2025-01-02", currency="USD", base_currency="CNY", rate="7.2", source="test"),
            complete("fx_rates", date="2026-03-10", currency="USD", base_currency="CNY", rate="7.2", source="test"),
        ])
        self.store.write("price_quotes", [
            complete("price_quotes", as_of_date="2025-12-31", code="AAA", market="美股", currency="USD", price="120", source="test"),
            complete("price_quotes", as_of_date="2026-03-10", code="AAA", market="美股", currency="USD", price="130", source="test"),
        ])
        self.store.write("trades", [
            complete("trades", id="T1", trade_date="2025-01-10", settle_date="2025-01-12", account_id="BROKER_A",
                     market="美股", code="AAA", side="BUY", quantity="10", price="100", fee="1", currency="USD",
                     verification_status="verified_statement", plan_id="HIST-UNPLANNED", source="test"),
        ])
        self.store.write("cashflows", [
            complete("cashflows", id="C1", date="2025-01-05", settle_date="2025-01-05", account_id="BROKER_A",
                     currency="USD", type="DEPOSIT", amount="1200", verification_status="verified_statement", source="test"),
        ])
        self.store.write("asset_snapshots", [
            complete("asset_snapshots", id="S1", date="2025-12-31", account_id="BROKER_A", type="account_net",
                     amount="1399", currency="USD", verification_status="verified_statement", source="test"),
            complete("asset_snapshots", id="S2", date="2026-03-10", account_id="BROKER_A", type="account_net",
                     amount="1499", currency="USD", verification_status="verified_statement", source="test"),
        ])
        self.store.write("expenses", [
            complete("expenses", id="E1", date="2026-03-05", type="expense", category="餐饮", subcategory="日常",
                     amount="88.50", currency="CNY", account_id="BROKER_A", note="午餐", source="CLI"),
        ])
        res = build(self.store, "2026-W11", "2026-03", today=__import__("datetime").date(2026, 3, 10))
        self.assertFalse(res["同步告警"])
        main_html = (self.root / "reports" / "dashboard.html").read_text(encoding="utf-8")
        for expected in (
            "owner-switch",
            "大类资产穿透配置",
            "直接持仓重仓集中度",
            "历年收益率（XIRR）",
            "收益归因",
            "全历史盈利 Top 5 标的",
            "净资产构成明细",
            "月度收支汇总",
            "逐笔收支",
            "家庭资产负债表",
            "家庭资产周度曲线",
            "class=\"perf-svg\"",
        ):
            self.assertIn(expected, main_html)
        month_html = (self.root / "vault" / "01_财务看板" / "月结单" / "2026-03_月度看板.html").read_text(encoding="utf-8")
        for expected in ("2026-03 月度财务结单", "收入来源占比", "支出分类占比", "本期收支明细", "← 全景财务看板"):
            self.assertIn(expected, month_html)

    def test_import_pdfs_skips_done_sha_before_decrypt(self):
        pdf_path = self.root / "raw" / "statements" / "daily_statement_20261208_0001.pdf"
        raw_bytes = b"%PDF-1.4 encrypted-placeholder"
        pdf_path.write_bytes(raw_bytes)
        sha = hashlib.sha256(raw_bytes).hexdigest()
        self.store.write("sources_manifest", [
            complete("sources_manifest", account_id="BROKER_A", sha256=sha,
                     source_alias=f"futu-2026-12-08-{sha[:12]}", type="pdf",
                     provider="futu", period="2026-12", status="legacy_audited"),
        ])
        fake_fitz = types.SimpleNamespace(open=MagicMock(side_effect=AssertionError("should not open ingested pdf")))
        with patch.dict(sys.modules, {"fitz": fake_fitz}), patch.object(statements, "pdf_passwords", return_value=[]):
            report = statements.import_pdfs(self.store, self.root / "raw" / "statements")
        self.assertEqual(report["文件重复"], 1)
        self.assertEqual(report["文件待核验"], [])
        manifest = self.store.read("sources_manifest")
        self.assertEqual(len(manifest), 1)
        self.assertEqual(manifest[0]["status"], "legacy_audited")

    def test_pdf_passwords_env_and_keychain_fallback(self):
        proc = subprocess.CompletedProcess(["security"], 0, stdout="kc-secret\n", stderr="")
        with patch.dict("os.environ", {"WEALTH_OS_FUTU_PDF_PASSWORD": "env-secret"}, clear=False), \
             patch.object(sys, "platform", "darwin"), \
             patch("subprocess.run", return_value=proc):
            pws = statements.pdf_passwords(provider="futu", store=self.store)
        self.assertEqual(pws, ["env-secret", "kc-secret"])

    def test_fetch_mail_keychain_strip_spaces_all_mail_and_dedup(self):
        cfg = json.loads((self.root / "config" / "household.json").read_text(encoding="utf-8"))
        cfg["mailboxes"] = {
            "demo_mail": {
                "host": "imap.example.com",
                "account": "acct-demo",
                "keychain_service": "demo.imap",
                "folder": "ALL",
                "senders": ["broker-a", "broker-b"],
            }
        }
        (self.root / "config" / "household.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        self.store.reload_config()

        msg = email.message.EmailMessage()
        msg["Subject"] = "Statement"
        msg.set_content("body")
        msg.add_attachment(b"%PDF-1.4 sample", maintype="application", subtype="pdf", filename="daily_statement_20261222.pdf")
        raw_eml = msg.as_bytes()

        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.list.return_value = ("OK", [b'(\\HasNoChildren \\All) "/" "[Mail]/All Mail"'])
        fake_client.select.return_value = ("OK", [b"1"])
        fake_client.search.side_effect = [("OK", [b"10"]), ("OK", [b""]), ("OK", [b"10"]), ("OK", [b""])]
        fake_client.fetch.return_value = ("OK", [(b"10 (BODY[] {100})", raw_eml)])

        kc_proc = subprocess.CompletedProcess(["security"], 0, stdout="ab cd ef gh\n", stderr="")
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(sys, "platform", "darwin"), \
             patch("subprocess.run", return_value=kc_proc), \
             patch("imaplib.IMAP4_SSL", return_value=fake_client):
            res1 = mail.fetch_mail(self.store, since="2026-12-01")
            res2 = mail.fetch_mail(self.store, since="2026-12-01")

        self.assertEqual(res1, {"demo_mail": {"附件": 1}})
        self.assertEqual(res2, {"demo_mail": {"附件": 0}})
        fake_client.login.assert_called_with("acct-demo", "abcdefgh")
        fake_client.select.assert_called_with('"[Mail]/All Mail"', readonly=True)

    def test_unpack_statements_aes_bsdtar_fallback(self):
        import zipfile
        zpath = self.root / "raw" / "statements" / "daily_statement_20261222.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("daily_statement_20261222.pdf", b"%PDF-1.4 dummy")
        warnings = []
        bsdtar_out = subprocess.CompletedProcess(["bsdtar"], 0, stdout=b"%PDF-1.4 decrypted", stderr=b"")
        with patch.object(zipfile.ZipFile, "read", side_effect=NotImplementedError("AES")), \
             patch.object(notify, "pdf_passwords", return_value=["pw123"]), \
             patch("subprocess.run", return_value=bsdtar_out) as run_mock:
            notify._unpack_statements(self.root / "raw" / "statements", warnings, store=self.store)
        self.assertEqual(warnings, [])
        self.assertEqual((self.root / "raw" / "statements" / "daily_statement_20261222.pdf").read_bytes(), b"%PDF-1.4 decrypted")
        self.assertIn("--passphrase", run_mock.call_args.args[0])

    def test_ignored_zip_skipped_by_fetch_mail_and_unpack(self):
        import zipfile
        zpath = self.root / "raw" / "statements" / "bank_export.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("bank_export.pdf", b"encrypted-garbage")
        raw_zip = zpath.read_bytes()
        sha = hashlib.sha256(raw_zip).hexdigest()
        self.store.write("sources_manifest", [
            complete("sources_manifest", sha256=sha, source_alias="bank-ignored", type="zip", status="ignored")
        ])

        # 1. _unpack_statements skips ignored zip silently with zero warnings
        warnings = []
        with patch.object(zipfile.ZipFile, "read", side_effect=RuntimeError("bad password")):
            notify._unpack_statements(self.root / "raw" / "statements", warnings, store=self.store)
        self.assertEqual(warnings, [])

        # 2. Even after deleting the local file, fetch_mail skips re-downloading ignored sha256
        zpath.unlink()
        cfg = json.loads((self.root / "config" / "household.json").read_text(encoding="utf-8"))
        cfg["mailboxes"] = {
            "demo_mail": {"host": "imap.example.com", "account": "acct-demo", "folder": "INBOX", "senders": ["bank"]}
        }
        (self.root / "config" / "household.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        self.store.reload_config()

        msg = email.message.EmailMessage()
        msg["Subject"] = "Bank export"
        msg.set_content("body")
        msg.add_attachment(raw_zip, maintype="application", subtype="zip", filename="bank_export.zip")
        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.select.return_value = ("OK", [b"1"])
        fake_client.search.return_value = ("OK", [b"11"])
        fake_client.fetch.return_value = ("OK", [(b"11 (BODY[] {100})", msg.as_bytes())])
        with patch.dict("os.environ", {"WEALTH_OS_IMAP_PASSWORD": "pw"}, clear=True), \
             patch("imaplib.IMAP4_SSL", return_value=fake_client):
            res = mail.fetch_mail(self.store, since="2026-12-01")
        self.assertEqual(res, {"demo_mail": {"附件": 0}})
        self.assertFalse((self.root / "raw" / "statements" / sha / "bank_export.zip").exists())


if __name__ == "__main__":
    unittest.main()
