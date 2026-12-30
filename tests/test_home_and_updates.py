"""Release contracts using disposable workspaces, local Git origins and no personal services."""
import contextlib
from datetime import date, datetime, timedelta, timezone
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
from urllib.parse import unquote

from open_wealth_os import __version__, cli, feishu_sync, home, updater


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "family example"
        self.path = self.root / home.NAME
        env = patch.dict(os.environ, HOME=str(self.base), WEALTH_OS_VAULT="", WEALTH_OS_HOME="",
                         WEALTH_OS_NO_PUSH="1", OPEN_WEALTH_OS_CONFIG_DIR=str(self.base / "prefs"),
                         OPEN_WEALTH_OS_NO_UPDATE_CHECK="1", GIT_CONFIG_GLOBAL=os.devnull,
                         GIT_AUTHOR_NAME="Example", GIT_COMMITTER_NAME="Example",
                         GIT_AUTHOR_EMAIL="test@invalid", GIT_COMMITTER_EMAIL="test@invalid")
        env.start()
        self.addCleanup(env.stop)

    def fin(self, *args, stdin="", code=0):
        out, err = io.StringIO(), io.StringIO()
        argv = ["fin", "--workspace", str(self.root), *map(str, args)]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main()
        self.assertEqual(rc, code, (args, err.getvalue(), out.getvalue()[:300]))
        return json.loads(out.getvalue()) if not code else err.getvalue()

    def latest(self, result, expected=True):
        info = result["首页"]
        self.assertEqual(info["路径"], str(self.path))
        self.assertEqual(info["file_url"], self.path.as_uri())
        self.assertEqual(info["是否最新"], expected)
        datetime.strptime(info["生成时间"], "%Y-%m-%d %H:%M")


class FamilyHome(Sandbox):
    def test_blank_home_navigation_month_links_and_card(self):
        self.latest(self.fin("init", self.root))
        self.assertFalse((self.root / "vault/01_财务看板").exists())
        html = self.path.read_text()
        for label in ("生成于", "数据截至", "Open WealthOS v" + __version__, "现金安全垫", "下次巡检",
                      "家庭财务能力版图", "待补充", "日常收支记账", "住房公积金", "房产与房贷", "家庭保单",
                      "证券/基金持仓", "专题分析存档", "复制发给 Agent", "已复制", "找 Agent 帮你做",
                      "navigator.clipboard.writeText", "hashchange", "DOMContentLoaded", "decodeURIComponent",
                      "overview", "cashflow", "holdings", "insurance", "ledger"):
            self.assertIn(label, html)
        self.assertRegex(html, r'name="view" id="tab-5" [^>]*checked')
        nav = html.split('<nav aria-label="看板视图">')[1].split("</nav>")[0]
        self.assertEqual([part.split("</label>")[0] for part in nav.split('class="tab-item">')[1:]], list(home.TABS))
        month = next((self.root / home.MONTHS).glob("*_月度看板.html"))
        self.assertIn(str(month.relative_to(self.root)), unquote(html))
        self.assertIn("../" + home.NAME, unquote(month.read_text()))
        result = self.fin("status", "--card")
        self.latest(result)
        self.assertEqual(result["需立即关注"], [])
        self.assertNotIn("核心命令速查", result)
        self.assertIn("核心命令速查", self.fin("status", "--verbose"))
        self.assertEqual(result["状态卡"], self.fin("status", "--card")["状态卡"])
        for value in ("净资产", "收入", "结余", "核心持仓", "待处理项", self.path.as_uri(), __version__):
            self.assertIn(value, result["状态卡"])
        self.latest(self.fin("check"))
        self.fin("patrol", "configure", "--no-daily")
        self.assertIn("fin patrol run --cadence due", self.fin("check", "--through", "2026-12-23")["建议下一步"])

    def test_default_rebuild_skip_and_open(self):
        self.fin("init", self.root)
        self.fin("account", "add", "bank", "--kind", "bank")
        expense = ("expense", "add", "--category", "餐饮", "--account", "bank", "--amount", "15", "--note")
        self.latest(self.fin(*expense, "午间套餐"))
        self.assertIn("午间套餐", self.path.read_text())
        before = self.path.read_bytes()
        self.latest(self.fin(*expense, "晚间套餐", "--no-build"), False)
        self.assertEqual(before, self.path.read_bytes())
        self.latest(self.fin("status"), False)
        with patch("webbrowser.open") as browser:
            link = self.fin("open", "--no-browser", "--tab", "收支")
            self.assertEqual(link["打开链接"], self.path.as_uri() + "#收支")
            self.latest(link)
            self.assertIn("晚间套餐", self.path.read_text())
            browser.assert_not_called()
            self.path.unlink()
            browser.side_effect = OSError()
            self.assertFalse(self.fin("open")["已打开"])
            self.assertTrue(self.path.exists())
        batch = [dict(category="餐饮", account="bank", amount="20", note="早餐套餐")]
        self.latest(self.fin("expense", "batch", stdin=json.dumps(batch)))
        self.assertIn("早餐套餐", self.path.read_text())
        self.latest(self.fin(*expense, "午餐套餐", "--build"))
        self.latest(self.fin("build"))
        self.latest(self.fin("workflow", "statements", "--no-mail", "--no-push"))

    def test_other_writes_and_skipped_trade(self):
        self.fin("init", self.root, "--demo")
        self.latest(self.fin("snapshot", "add", "--account", "rain", "--type", "cash",
                             "--note", "住房公积金", "--amount", "4321"))
        self.assertNotIn("<strong>住房公积金<small>", self.path.read_text())
        self.latest(self.fin("policy", "upsert", "--member", "self", "--category", "医疗险", "--product", "合成医疗"))
        self.assertIn("合成医疗", self.path.read_text())
        trade = ("trade", "add", "--date", "today", "--account", "star", "--market", "A股",
                 "--ticker", "699998", "--quantity", "1", "--side", "BUY", "--currency", "CNY", "--price")
        before = self.path.read_bytes()
        self.latest(self.fin(*trade, "10", "--no-build"), False)
        self.assertEqual(self.path.read_bytes(), before)
        self.latest(self.fin(*trade, "11"))
        batch = {"asset_snapshots": [dict(account_id="rain", amount=4500, type="cash", currency="CNY",
                                          date=str(date.today()), verification_status="verified_screenshot",
                                          source="synthetic")]}
        created = self.fin("stage", "create", stdin=json.dumps(batch))
        self.latest(self.fin("stage", "commit", created["batch_id"]))

    def test_batch_builds_multiple_months_once(self):
        self.fin("init", self.root, "--demo")
        rows = [dict(category="餐饮", account="rain", amount="8", note="跨月午餐", date=day)
                for day in ("2024-02-12", "2024-03-10")]
        with patch.object(cli, "build", wraps=cli.build) as rebuild:
            self.latest(self.fin("expense", "batch", stdin=json.dumps(rows)))
            rebuild.assert_called_once()
        for row in rows:
            month = row["date"][:7]
            self.assertIn("跨月午餐", (self.root / home.MONTHS / f"{month}_月度看板.html").read_text())
        self.assertEqual((self.root / "reports/dashboard.html").read_bytes(), self.path.read_bytes())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_no_build_even_with_workspace_sync(self):
        self.fin("init", self.root, "--demo")
        repo = self.base / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", repo], check=True)
        self.fin("remote", "init-git", "--url", repo, "--auto-push")
        os.environ["WEALTH_OS_NO_PUSH"] = ""
        before = self.path.read_bytes()
        result = self.fin("snapshot", "add", "--account", "rain", "--type", "cash",
                          "--amount", "1234", "--no-build")
        self.latest(result, False)
        self.assertTrue(result["云端同步"]["已推送远端"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_analysis_limit_escape_and_icloud(self):
        self.fin("init", self.root)
        for i in range(5):
            self.fin("note", "save", "--title", f"档案第{i}篇", "--summary", "简短结论", "--no-build")
        body = self.base / "analysis.md"
        body.write_text("复盘正文 <script>alert(1)</script>")
        saved = self.fin("note", "save", "--title", "季度复盘", "--category", "复盘", "--file", body)
        self.latest(saved)
        self.assertEqual(Path(saved["路径"]).parent, self.root / "notes")
        self.assertEqual(len(self.fin("note", "list")["items"]), 6)
        html = self.path.read_text()
        self.assertIn("季度复盘", html)
        self.assertIn("复盘正文 &lt;script&gt;", html)
        self.assertNotIn("档案第0篇", html)
        self.assertEqual(html.count('class="home-note"'), 5)
        cloud = self.base / "cloud"
        args = ("home", "publish", "--to", "icloud", "--icloud-dir", cloud)
        self.assertTrue(self.fin(*args, "--dry-run")["dry_run"])
        self.assertFalse(cloud.exists())
        self.fin(*args)
        self.assertEqual((cloud / home.NAME).read_bytes(), self.path.read_bytes())

    def test_obsidian_binding_and_archives(self):
        external = self.base / "external"
        self.latest(self.fin("init", self.root, "--obsidian", external))
        for path in ("00_首页.md", "01_财务看板/财务看板.html", "02_投资与决策", "03_家庭保单", "99_系统与配置"):
            self.assertTrue((external / path).exists())
        self.assertTrue(list((external / "01_财务看板/月结单").glob("*.html")))
        saved = self.fin("note", "save", "--title", "资产复盘", stdin="核对现金与持仓")
        self.assertEqual(Path(saved["路径"]).parent, external / "02_投资与决策/02_研究与想法")
        for page in (self.path, self.root / "reports/dashboard.html", external / "01_财务看板/财务看板.html",
                     self.root / "vault/01_财务看板/财务看板.html"):
            self.assertIn("核对现金与持仓", page.read_text())

    def test_feishu_only_upload_home_and_reuse_token(self):
        self.fin("init", self.root)
        args = ("home", "publish", "--to", "feishu")
        with patch("shutil.which", return_value=None):
            self.fin("feishu", "bind", "--mode", "mirror", "--transport", "openapi",
                     "--space-type", "personal", "--folder-token", "sample")
        with patch.object(feishu_sync, "local_rows", side_effect=AssertionError):
            self.assertEqual(self.fin(*args, "--dry-run")["tables"], [])
            with patch.object(feishu_sync, "OpenAPI", spec=True) as client:
                client.__name__ = "OpenAPI"
                client.return_value.upload.return_value = "stable"
                self.fin(*args)
                self.fin(*args)
                client.return_value.upload.assert_called_with(self.path)
                self.assertEqual(client.call_args.args[1]["dashboard_file_token"], "stable")


@unittest.skipUnless(shutil.which("git"), "requires Git")
class Updates(Sandbox):
    def setUp(self):
        super().setUp()
        self.origin, self.engine = self.base / "origin", self.base / "engine"
        self.origin.mkdir()
        self.git(self.origin, "init", "-q", "-b", "main")
        self.skill = Path("skills/open-wealth-os")
        self.version_file = Path("open_wealth_os/__init__.py")
        (self.origin / self.version_file.parent).mkdir()
        (self.origin / self.skill).mkdir(parents=True)
        for version in ("0.2.0", "0.2.1"):
            (self.origin / self.version_file).write_text(f'__version__ = "{version}"\n')
            (self.origin / self.skill / "SKILL.md").write_text(version)
            self.git(self.origin, "add", ".")
            self.git(self.origin, "commit", "-qm", version)
            if not self.engine.exists():
                self.git(self.base, "clone", "-q", str(self.origin), str(self.engine))
        patcher = patch.object(updater, "ENGINE_ROOT", self.engine)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ["OPEN_WEALTH_OS_NO_UPDATE_CHECK"] = ""
        self.old = updater.commit()
        self.new = self.git(self.origin, "rev-parse", "HEAD")

    @staticmethod
    def git(cwd, *args):
        return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()

    def test_auto_clean_fast_forward_and_skill_copy(self):
        dest = self.base / ".agents" / self.skill
        shutil.copytree(self.engine / self.skill, dest)
        link = self.base / ".codex" / self.skill
        link.parent.mkdir(parents=True)
        link.symlink_to(self.engine / self.skill)
        self.assertIn("已升级", updater.check())
        self.assertEqual(updater.commit(), self.new)
        self.assertTrue(link.is_symlink())
        for location in (link, dest):
            self.assertEqual((location / "SKILL.md").read_text(), "0.2.1")
        self.assertTrue(updater.state()["last_auto_upgraded"])
        with patch.object(updater, "_git", side_effect=AssertionError):
            self.assertEqual(updater.check(), "")

    def test_dirty_branch_and_untracked_protection(self):
        local = self.engine / self.version_file
        local.write_text("work in progress")
        self.assertIn("fin upgrade", updater.check())
        self.assertEqual(local.read_text(), "work in progress")
        self.git(self.engine, "restore", str(self.version_file))
        untracked = self.engine / "draft"
        untracked.touch()
        self.assertIn("fin upgrade", updater.check(manual=True))
        untracked.unlink()
        self.git(self.engine, "switch", "-qc", "development")
        self.assertIn("main", updater.check(manual=True))
        self.assertEqual(updater.commit(), self.old)

    def test_independent_local_commits_cannot_merge(self):
        (self.engine / "local").touch()
        self.git(self.engine, "add", "local")
        self.git(self.engine, "commit", "-qm", "test")
        head = updater.commit()
        self.assertIn("分叉", updater.check())
        self.assertEqual(updater.commit(), head)

    def test_notify_cooldown_and_cached_dashboard_hint(self):
        updater.configure("notify", 12)
        self.fin("init", self.root)
        with patch.object(updater, "automatic", side_effect=updater.check):
            self.assertIn("fin upgrade", self.fin("status")["版本更新"])
            self.assertNotIn("版本更新", self.fin("check"))
            self.fin("build")
            self.assertIn("发现更新 0.2.1", self.path.read_text())
            earlier = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
            updater._save("update_state.json", updater.state() | dict(last_checked_at=earlier, last_notified_at=earlier))
            self.assertIn("fin upgrade", self.fin("check")["版本更新"])
            self.assertEqual(updater.commit(), self.old)

    def test_keep_locally_customized_skill_and_ignore_broken_config(self):
        dest = self.base / ".agents" / self.skill
        dest.mkdir(parents=True)
        file = dest / "SKILL.md"
        file.write_text("personal copy")
        updater.directory().mkdir()
        (updater.directory() / "update.json").write_text("invalid")
        self.assertEqual(updater.check(), "")
        self.assertEqual(updater.commit(), self.old)
        updater.configure("auto")
        self.assertIn("已升级", updater.check())
        self.assertEqual(file.read_text(), "personal copy")

    def test_offline_timeout_and_opt_out(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 3)) as run:
            self.assertEqual(updater.check(), "")
            self.assertLessEqual(run.call_args.kwargs["timeout"], 3)
            self.assertEqual(updater.check(), "")
            run.assert_called_once()
        updater.configure("off")
        with patch.object(updater, "_git", side_effect=AssertionError):
            self.assertEqual(updater.check(), "")
            os.environ["OPEN_WEALTH_OS_NO_UPDATE_CHECK"] = "1"
            self.assertEqual(updater.check(manual=True), "")

    def test_cli_without_workspace_and_check_only(self):
        self.assertEqual(self.fin("version")["版本"], __version__)
        self.assertEqual(self.fin("version")["更新模式"], "auto")
        self.fin("config", "set-update", "--mode", "notify", "--interval-hours", "0", code=2)
        settings = self.fin("config", "set-update", "--mode", "notify", "--interval-hours", "6")
        self.assertEqual(settings, dict(mode="notify", check_interval_hours=6))
        for command in ("version", "upgrade"):
            result = self.fin(command, "--check")
            self.assertEqual(result["commit"], self.old)
            self.assertEqual(result["最近检查"]["latest_commit"], self.new)
            self.assertEqual(result["更新模式"], "notify")
            self.assertEqual(result["安装路径"], str(self.engine))
        self.assertEqual(self.fin("upgrade", "--force-notify")["commit"], self.new)
        self.assertIsNone(updater.state()["last_auto_upgraded"])
