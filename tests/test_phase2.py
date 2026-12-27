"""Exercise CLI contracts with disposable synthetic workspaces and local Git only."""
import contextlib
from datetime import date, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from open_wealth_os import cli, remote_sync, staging, storage
from open_wealth_os.storage import FinanceError, Store, complete

TODAY = str(date.today())
START = str(date.today() - timedelta(days=60))
VERIFIED = "verified_screenshot"


def snap(account, amount, kind="account_net", **fields):
    return dict(account_id=account, amount=amount, type=kind, currency="CNY", date=TODAY,
                verification_status=VERIFIED, source="synthetic") | fields


def order(day=TODAY, **fields):
    return dict(account_id="a", trade_date=day, code="600123", market="A股", quantity="10",
                side="BUY", price="10", fee="0.5", currency="CNY", broker_order_id="sample") | fields


class PhaseTwo(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "local"
        env = patch.dict(os.environ, HOME=str(self.home), WEALTH_OS_HOME="", WEALTH_OS_VAULT="",
                         WEALTH_OS_NO_PUSH="", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                         GIT_AUTHOR_NAME="Example", GIT_COMMITTER_NAME="Example",
                         GIT_AUTHOR_EMAIL="test@invalid", GIT_COMMITTER_EMAIL="test@invalid")
        env.start()
        self.addCleanup(env.stop)
        self.run_cli("init", self.root)

    def run_cli(self, *args, data=None, root=None, code=0):
        argv = ["fin", "--workspace", str(root or self.root), *map(str, args)]
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = cli.main()
        self.assertEqual(result, code, (args, out.getvalue(), err.getvalue()))
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def account(self, key="a", kind="brokerage", *args):
        return self.run_cli("account", "add", key, "--kind", kind, *args)

    def create(self, **payload):
        return self.run_cli("stage", "create", data=payload)

    def commit(self, batch, *args, code=0):
        return self.run_cli("stage", "commit", batch["batch_id"], *args, code=code)

    def test_bootstrap_and_switch(self):
        self.assertFalse(Store(self.root).accounts)
        self.run_cli("init", self.root, code=2)
        demo = self.home / "demo"
        self.run_cli("init", demo, "--demo", "--set-default")
        self.assertTrue((demo / "reports/dashboard.html").exists())
        self.assertEqual(self.run_cli("diagnose", root=demo)["tier"], "tier4")
        current = self.home / ".config/open-wealth-os/current"
        self.assertEqual(current.read_text().strip(), str(demo))
        self.run_cli("workspace", "use", self.root)
        self.assertEqual(current.read_text().strip(), str(self.root))
        self.assertEqual(self.run_cli("workspace", "current")["workspace"], str(self.root))
        self.run_cli("workspace", "use", self.home, code=2)

    def test_members_and_accounts(self):
        self.run_cli("member", "add", "--id", "p", "--name", "成员乙", "--insured")
        self.run_cli("member", "update", "p", "--role", "partner")
        self.assertIn("p", self.run_cli("member", "list")["insured_members"])
        self.account("a", "bank", "--owner", "p", "--name", "样本", "--currencies", "CNY,USD",
                     "--statement-provider", "cmb", "--broker-account-no", "synthetic",
                     "--accounting-mode", "snapshot_plus_flows", "--aliases", "alias", "--freshness-days", "15",
                     "--default-expense-for", "USD", "--no-include-in-networth", "--include-in-portfolio")
        self.run_cli("account", "update", "a", "--include-in-networth", "--no-include-in-portfolio")
        self.run_cli("account", "update", "a", "--owner", "x", code=2)
        self.run_cli("account", "add", "b", "--aliases", "alias", code=2)
        self.run_cli("account", "update", "a", "--currencies", "INVALID", code=2)
        row = self.run_cli("account", "list")["accounts"]["a"]
        self.assertEqual((row["owner"], row["currencies"], row["default_expense_for"]), ("p", ["CNY", "USD"], ["USD"]))
        self.assertTrue(row["include_in_networth"])
        self.assertFalse(row["include_in_portfolio"])
        self.run_cli("member", "update", "p", "--no-insured")
        self.assertFalse(Store(self.root).settings["insured_members"])

    def test_config_and_symbols(self):
        for market, code, expected in [("港股", "00700", "0700.HK"), ("港股", "12345", "12345.HK"),
                                      ("A股", "900123", "900123.SS"), ("A股", "500123", "500123.SZ"),
                                      ("美股", "DEMO", "DEMO"), ("A股", "600123", "600123.SS")]:
            item = self.run_cli("asset", "add", "--market", market, "--code", code)["asset"]
            self.assertEqual(item["yahoo_symbol"], expected)
        self.run_cli("asset", "add", "1234", "--market", "港股", "--yahoo-symbol", "CUSTOM")
        self.assertEqual(self.run_cli("asset", "list")["assets"]["港股:01234"]["yahoo_symbol"], "CUSTOM")
        self.run_cli("config", "set-modules", "networth", "insurance")
        self.run_cli("config", "set-benchmarks", "VT,HSI")
        self.run_cli("config", "set-benchmarks", "UNKNOWN", code=2)
        self.run_cli("config", "set-profile", "--rigor-level", "lite", "--storage-backend", "feishu",
                     "--view-adapters", "feishu_mirror,obsidian", "--employer", "演示机构",
                     "--single-stock-max-pct", "12.5", "--target-cash-buffer-months", "9",
                     "--target-allocation", '{"现金货币":1}')
        self.run_cli("config", "set-profile", "--target-allocation", '{"现金货币":2}', code=2)
        cfg = self.run_cli("config", "show")
        self.assertEqual(cfg["benchmarks"], ["VT", "HSI"])
        self.assertFalse(cfg["enabled_modules"]["portfolio"])
        self.assertEqual(cfg["target_allocation"], {"现金货币": 1})
        self.assertEqual(cfg["view_adapters"], ["feishu_mirror", "obsidian"])
        self.assertEqual(cfg["target_cash_buffer_months"], 9)
        self.assertEqual(cfg["employer"]["name"], "演示机构")

    def test_onboarding_real_evidence_and_reset(self):
        for step in ("accounts", "initial_assets", "first_dashboard", "patrol_and_connect"):
            res = self.run_cli("onboard", "complete", step, code=1)
            self.assertEqual(res["status"], "blocked")
            self.assertTrue(res["reason"])
        self.run_cli("onboard", "skip", "accounts", code=2)
        self.run_cli("onboard", "complete", "profile_and_sync")
        self.account()
        self.run_cli("onboard", "skip", "preferences")
        self.run_cli("onboard", "complete", "patrol_and_connect", "--patrol", "weekly", "--connect-via", "local")
        batch = self.create(asset_snapshots=[snap("a", "500")])
        self.commit(batch, "--build")
        res = self.run_cli("onboard", "status")
        self.assertEqual(res["completed"], 6)
        self.assertNotIn("上手引导", (self.root / "reports/dashboard.html").read_text())
        self.assertTrue((self.root / "vault/00_上手引导_Checklist.md").exists())
        self.run_cli("stage", "undo", batch["batch_id"])
        self.assertEqual(self.run_cli("onboard", "status")["steps"]["initial_assets"]["status"], "blocked")
        self.assertEqual(self.run_cli("onboard", "reset")["completed"], 1)

    def test_invalid_rows_and_health_blocker(self):
        self.account()
        store = Store(self.root)
        store.write("asset_snapshots", [complete("asset_snapshots", id="bad", **snap("missing", "1"))])
        self.run_cli("onboard", "complete", "initial_assets", code=1)
        store.write("asset_snapshots", [])
        store.write("sources_manifest", [complete("sources_manifest", source_alias="demo", type="pdf", status="pending")])
        self.commit(self.create(asset_snapshots=[snap("a", "25")]), "--build")
        res = self.run_cli("onboard", "complete", "first_dashboard", code=1)
        self.assertIn("PDF", res["reason"])

    def test_persona_cold_start_three_screens(self):
        for name in ("a", "b", "c"):
            self.account(name, "bank" if name != "c" else "brokerage")
        snapshots = [snap("a", 500, "cash"), snap("b", 200, "mmf"), snap("c", 1000),
                     snap("c", 200, "cash"), snap("c", 800, "holding", quantity=100, market="A股", code="600123")]
        totals = [dict(account_id=k, currency="CNY", total_nav=v) for k, v in zip("abc", [500, 200, 1000])]
        batch = self.create(asset_snapshots=snapshots, expected_account_totals=totals)
        self.assertTrue(batch["valid"], batch)
        self.assertEqual(len(batch["checks"]), 3)
        self.commit(batch, "--build")
        report = self.run_cli("diagnose")
        self.assertEqual(report["tier"], "tier1")
        exposure = report["dimensions"]["allocation"]["value"]["securities_exposure"]
        self.assertEqual(exposure["security"]["A股:600123"]["value_cny"], 800)
        self.assertEqual(self.run_cli("onboard", "status")["steps"]["first_dashboard"]["status"], "completed")
        self.assertEqual(len(report["dimensions"]), 6)
        for d in report["dimensions"].values():
            self.assertEqual(set(d), {"status", "findings", "value", "reason", "next_action"})
        for key in ("alpha_vs_beta", "selection_vs_timing", "friction"):
            self.assertEqual(report["dimensions"][key]["status"], "insufficient_data")
        self.assertIsNone(report["dimensions"]["alpha_vs_beta"]["value"]["xirr"])
        html = (self.root / "reports/dashboard.html").read_text()
        for text in ("XIRR", "尚未解锁", "30 天", "1,700.00"):
            self.assertIn(text, html)
        self.assertNotIn("onboarding-banner", html)
        self.assertNotIn("上手引导", html)
        self.assertNotIn("0.00%", html)
        self.assertEqual(self.run_cli("diagnose", "--through", START)["unlocked"], [])

    def test_persona_opening_overlaps_and_undo(self):
        self.account()
        opening = dict(date=START, account_id="a", kind="holding", code="600123", quantity=10,
                       opening_value=100, currency="CNY", market="A股")
        self.commit(self.create(opening_balances=[opening]))
        cash = dict(account_id="a", currency="CNY", type="DEPOSIT", amount=500)
        batch = self.create(trades=[order(START), order(broker_order_id="after")],
                            cashflows=[dict(cash, date=START), dict(cash, date=TODAY)])
        self.assertEqual([r["code"] for r in batch["issues"]], ["PRE_OPENING_OVERLAP"] * 2)
        paths = [self.root / "ledger" / (k + ".csv") for k in ("cashflows", "trades")]
        previous = [p.read_bytes() for p in paths]
        self.commit(batch, code=1)
        self.assertEqual(self.commit(batch, "--skip-pre-opening")["counts"], {"cashflows": 1, "trades": 1})
        backup = self.root / "state/batches" / (batch["batch_id"] + ".backup.json")
        self.assertEqual(json.loads(backup.read_text())["before"]["trades"], hashlib.sha256(previous[1]).hexdigest())
        self.run_cli("stage", "undo", batch["batch_id"])
        self.assertEqual([p.read_bytes() for p in paths], previous)
        self.assertEqual(self.run_cli("diagnose")["tier"], "tier2")

    def test_mismatch_and_invalid_fields(self):
        self.account()
        for invalid in (snap("a", "NaN"), snap("a", 2, date="bad"), snap("a", 2, currency="USD"),
                        snap("unknown", 2), snap("a", 2, "holding", code="BAD", quantity=1), snap("a", 1, typo=4)):
            self.assertEqual(self.create(asset_snapshots=[invalid])["issues"][0]["code"], "INVALID_FIELD")
        batch = self.create(asset_snapshots=[snap("a", 10000), snap("a", 1, "cash")],
                            expected_account_totals=[dict(account_id="a", currency="CNY", total_nav="10000")])
        self.assertEqual(batch["issues"][0]["code"], "ARITHMETIC_MISMATCH")
        self.commit(batch, "--skip-pre-opening", "--skip-duplicates", code=1)
        self.assertFalse(Store(self.root).read("asset_snapshots"))
        self.run_cli("stage", "discard", batch["batch_id"])
        self.run_cli("stage", "preview", "../oops", code=2)
        self.assertEqual(self.run_cli("stage", "list")["batches"][0]["status"], "discarded")

    def test_duplicate_recheck_and_undo_conflict(self):
        self.account()
        self.account("b")
        first = self.create(trades=[order()])
        other = self.create(trades=[order(price=11), order(broker_order_id="", price="10.00"), order(account_id="b")])
        self.commit(first)
        self.assertEqual([r["code"] for r in self.run_cli("stage", "preview", other["batch_id"])["issues"]],
                         ["DUPLICATE_SUSPECT"] * 2)
        self.commit(other, code=1)
        self.commit(other, "--skip-duplicates")
        self.assertIn("UNDO_CONFLICT", self.run_cli("stage", "undo", first["batch_id"], code=2))
        self.assertEqual(len(Store(self.root).read("trades")), 2)
        self.commit(first, code=2)

    def test_mixed_batch_and_recovery(self):
        self.account()
        self.run_cli("member", "update", "self", "--insured")
        self.run_cli("config", "set-modules", "insurance", "expenses", "portfolio", "networth")
        payload = dict(expenses=[dict(account_id="a", type="expense", date=START, amount=10, currency="CNY",
                                      category="餐饮", subcategory="三餐", note="演示")],
                       insurance_policies=[dict(member="self", product="样本", category="寿险", status="待续保",
                                                gap="待确认", currency="CNY", renewal_date=TODAY)],
                       asset_snapshots=[snap("a", 200, "cash")])
        source = self.home / "sample.json"
        source.write_text(json.dumps(payload))
        batch = self.run_cli("stage", "create", "--file", source)
        self.assertTrue(batch["valid"], batch)
        store = Store(self.root)
        original = storage.atomic_write
        def fail_metadata(path, content):
            if path.parent.name == "staging":
                raise OSError("simulated crash")
            return original(path, content)
        with patch.object(storage, "atomic_write", fail_metadata), self.assertRaises(OSError):
            staging.stage(store, "commit", batch["batch_id"])
        recovered = Store(self.root)
        self.assertEqual(len(recovered.read("insurance_policies")), 1)
        self.assertEqual(self.run_cli("stage", "list")["batches"][0]["status"], "committed")
        d = self.run_cli("diagnose")["dimensions"]
        self.assertTrue(d["health"]["value"]["insurance"]["renewals"])
        self.assertTrue(d["health"]["value"]["insurance"]["gaps"])
        self.assertEqual(d["liquidity"]["value"]["coverage_months"], 20)
        self.run_cli("stage", "undo", batch["batch_id"])
        self.assertFalse(recovered.read("insurance_policies"))

    def test_concentration_and_friction(self):
        self.account()
        self.account("b")
        batch = self.create(trades=[order(), order(account_id="b", fee=".4")],
                            asset_snapshots=[snap("a", 150), snap("b", 250)])
        self.commit(batch)
        Store(self.root).write("price_quotes", [complete("price_quotes", market="A股", code="600123",
                                                        currency="CNY", as_of_date=TODAY, price="11")])
        d = self.run_cli("diagnose")["dimensions"]
        exposure = d["allocation"]["value"]["securities_exposure"]
        self.assertEqual(exposure["security"]["A股:600123"]["pct"], 55)
        self.assertTrue(d["allocation"]["findings"])
        self.assertEqual(d["friction"]["value"]["high_fee_count"], 1)
        self.assertEqual(d["friction"]["value"]["high_fee_cost_cny"], .5)
        self.assertTrue(d["friction"]["value"]["counterfactual"])

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_persona_family_and_two_git_devices(self):
        self.run_cli("member", "add", "p", "--name", "成员乙")
        self.account("home", "property")
        self.account("loan", "liability")
        self.account("fund", "fund_platform", "--owner", "p")
        self.run_cli("config", "set-benchmarks", "CSI300")
        holding = dict(account_id="fund", name="样本基金", valuation_mode="manual_value", as_of=TODAY,
                       currency="CNY", value_amount=2000, lookthrough_json={"债券固收": .4, "宽基指数": .6})
        self.commit(self.create(wealth_holdings=[holding], asset_snapshots=[
            snap("home", 100000, "property"), snap("loan", 50000, "liability", note="房贷")]), "--build")
        d = self.run_cli("diagnose")["dimensions"]
        self.assertEqual(d["liquidity"]["value"]["debt_ratio_pct"], 49.0)
        self.assertEqual(d["allocation"]["value"]["classes"]["宽基指数"]["actual_pct"], 60)
        repo = self.home / "data.git"
        subprocess.run(["git", "init", "--bare", "-q", repo], check=True)
        self.run_cli("remote", "init-git", "--url", repo)
        for name in ("raw/file", "state/secret.json", ".env.test", "config/credentials.json", "config/a.local.json"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("synthetic")
        self.assertTrue(self.run_cli("remote", "push")["已推送远端"])
        clone = self.home / "other"
        self.run_cli("remote", "connect-git", "--dir", clone, "--url", repo, "--set-default")
        self.assertFalse((clone / "config/credentials.json").exists())
        self.assertFalse((clone / "state/onboarding.json").exists())
        self.assertIn("52,000.00", (clone / "reports/dashboard.html").read_text())
        self.run_cli("config", "set-benchmarks", "VT", root=clone)
        self.run_cli("remote", "push", root=clone)
        self.run_cli("remote", "pull")
        self.assertEqual(Store(self.root).settings["benchmarks"], ["VT"])
        self.run_cli("member", "update", "p", "--role", "partner")
        self.run_cli("remote", "push")
        self.run_cli("remote", "pull", root=clone)
        self.assertEqual(Store(clone).settings["members"][1]["role"], "partner")
        self.assertFalse(self.run_cli("remote", "status")["dirty"])

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_custom_branch_auto_push_and_connect_card(self):
        repo = self.home / "data.git"
        subprocess.run(["git", "init", "--bare", "-q", repo], check=True)
        self.run_cli("remote", "init-git", "--url", repo, "--branch", "books", "--auto-push")
        self.assertTrue(self.account()["云端同步"]["已推送远端"])
        clone = self.home / "other"
        self.run_cli("remote", "connect-git", "--dir", clone, "--url", repo)
        self.assertIn("a", Store(clone).accounts)
        secret = "fake-only"
        url = "https://user:" + secret + "@example.invalid/org/repo"
        subprocess.run(["git", "-C", self.root, "remote", "set-url", "origin", url], check=True)
        for target in ("doubao", "claude", "codex", "t3", "generic"):
            card = self.run_cli("connect-card", "--target", target)
            self.assertNotIn(secret, json.dumps(card))
            self.assertIn("--branch books", card["init_command"])
        with self.assertRaises(FinanceError):
            remote_sync.safe_url(url)
        self.assertNotIn(secret, self.run_cli("remote", "push", code=2))

    def test_snapshot_components_without_total(self):
        self.account()
        self.commit(self.create(asset_snapshots=[
            snap("a", 400, "holding", code="600123", quantity=40), snap("a", 200, "cash")],
            expected_account_totals=[dict(account_id="a", currency="CNY", total_nav="600.01")]), "--build")
        metrics = self.run_cli("diagnose")["dimensions"]
        self.assertEqual(metrics["allocation"]["value"]["financial_cny"], 600)
        self.assertEqual(metrics["liquidity"]["value"]["cash_cny"], 200)
        self.assertIn("600.00", (self.root / "reports/dashboard.html").read_text())

    def test_performance_without_trade_history(self):
        self.account()
        self.commit(self.create(opening_balances=[dict(account_id="a", currency="CNY", kind="account_nav",
                                                      opening_value=1000, date=START)],
                                asset_snapshots=[snap("a", 1050)]))
        report = self.run_cli("diagnose")
        self.assertEqual(report["tier"], "tier3")
        self.assertGreater(report["dimensions"]["alpha_vs_beta"]["value"]["xirr"], 0)
        self.assertIsNone(report["dimensions"]["friction"]["value"])
        self.assertEqual(self.run_cli("diagnose", "--through", START)["tier"], "tier2")

    def test_failed_transaction_and_backup_integrity(self):
        self.account()
        batch = self.create(asset_snapshots=[snap("a", 100)], trades=[order()])
        store = Store(self.root)
        original = store.write
        def fail_second(name, rows):
            if name == "trades":
                raise OSError("simulated interruption")
            return original(name, rows)
        with patch.object(store, "write", fail_second), self.assertRaises(OSError):
            staging.stage(store, "commit", batch["batch_id"])
        self.assertFalse(store.read("asset_snapshots"))
        self.assertTrue(self.run_cli("stage", "preview", batch["batch_id"])["valid"])
        self.commit(batch)
        backup = self.root / "state/batches" / (batch["batch_id"] + ".backup.json")
        data = json.loads(backup.read_text())
        data["csv"]["trades"] = ""
        backup.write_text(json.dumps(data))
        self.run_cli("stage", "undo", batch["batch_id"], code=2)
        self.assertEqual(len(store.read("asset_snapshots")), 1)

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_git_refuses_secrets_and_preserves_conflicts(self):
        repo = self.home / "data.git"
        subprocess.run(["git", "init", "--bare", "-q", repo], check=True)
        self.run_cli("remote", "init-git", "--url", repo)
        self.run_cli("remote", "push")
        clone = self.home / "other"
        self.run_cli("remote", "connect-git", "--dir", clone, "--url", repo)
        self.run_cli("member", "update", "self", "--name", "乙", root=clone)
        self.run_cli("member", "update", "self", "--name", "甲")
        self.run_cli("remote", "push")
        self.run_cli("remote", "push", root=clone, code=2)
        self.assertEqual(Store(clone).settings["members"][0]["name"], "乙")
        self.assertFalse((clone / ".git/rebase-merge").exists())
        file = self.root / "config/credentials.json"
        file.write_text("synthetic")
        subprocess.run(["git", "-C", self.root, "add", "-f", file], check=True)
        self.run_cli("remote", "push", code=2)
        subprocess.run(["git", "-C", self.root, "commit", "-qm", "local"], check=True)
        subprocess.run(["git", "-C", self.root, "rm", "-q", file], check=True)
        subprocess.run(["git", "-C", self.root, "commit", "-qm", "remove"], check=True)
        self.assertIn("历史", self.run_cli("remote", "push", code=2))

    def test_no_progress_for_legacy_workspace(self):
        (self.root / "state/onboarding.json").unlink()
        self.run_cli("build")
        self.assertNotIn("上手引导", (self.root / "reports/dashboard.html").read_text())
