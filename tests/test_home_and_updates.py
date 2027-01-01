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
    @staticmethod
    def panel(html, index):
        return html.split(f'<section class="panel panel-{index}">', 1)[1].split("</section>", 1)[0]

    def assert_classic_home(self, html):
        expected = ("投资", "收支", "保险", "资产负债")
        self.assertEqual(home.TABS, expected)
        self.assertRegex(html, r'name="view" id="tab-1" [^>]*checked')
        nav = html.split('<nav aria-label="看板视图">')[1].split("</nav>")[0]
        self.assertEqual([part.split("</label>")[0] for part in nav.split('class="tab-item">')[1:]], list(expected))
        self.assertIn('<div class="toolbar">', html)
        self.assertEqual(html.count('class="kpi-box kpi-clickable"'), 4)
        for index in range(1, 5):
            self.assertIn(f'class="kpi-drawer kpi-drawer-{index}"', html)
        self.assertNotIn("data-copy", html.split("<nav", 1)[0])
        for removed in ("生成于", "找 Agent 帮你做", "home-quick", "home-balance", "家庭财务能力版图"):
            self.assertNotIn(removed, html)
        self.assertIn(f'<footer class="dashboard-footer">数据截至 {date.today()} · Open WealthOS v{__version__}</footer>', html)

    def test_blank_home_navigation_month_links_and_card(self):
        self.latest(self.fin("init", self.root))
        self.assertFalse((self.root / "vault/01_财务看板").exists())
        html = self.path.read_text()
        self.assert_classic_home(html)
        self.assertEqual(html.count('class="kpi-val pending">待点亮'), 4)
        inv = self.panel(html, 1)
        self.assertIn("股票/ETF", inv)
        self.assertIn("出入金", inv)
        self.assertEqual(inv.count("data-copy="), 2)
        for index, label in ((2, "现金安全垫"), (3, "年缴保费")):
            panel = self.panel(html, index)
            self.assertIn(label, panel)
            self.assertIn("待点亮", panel)
            self.assertEqual(panel.count("data-copy="), 1)
            self.assertIn("复制给 Agent", panel)
        balance = self.panel(html, 4)
        self.assertLess(balance.index("家庭资产负债表"), balance.index("可继续完善的家庭资产版图"))
        self.assertEqual(balance.count("data-copy="), 4)
        for label in ("现金/银行卡", "住房公积金", "房产与房贷", "证券/基金投资", "复制指令"):
            self.assertIn(label, balance)
        self.assertNotIn("最近专题分析", html)
        for label in ("已复制", "navigator.clipboard.writeText", "<noscript>", "hashchange", "DOMContentLoaded",
                      "decodeURIComponent", "reports/dashboard.html", "1600"):
            self.assertIn(label, html)
        for index, keys in ((1, ("投资", "持仓", "总览", "holdings", "overview", "流水", "ledger")),
                            (2, ("收支", "cashflow")),
                            (3, ("保险", "保障", "insurance")),
                            (4, ("资产负债", "balance", "assets"))):
            for key in keys:
                self.assertIn(f"['{key}','tab-{index}']", html)
        self.assertEqual(self.fin("open", "--no-browser")["打开链接"], self.path.as_uri() + "#投资")
        for label in home.TABS:
            self.assertEqual(self.fin("open", "--no-browser", "--tab", label)["打开链接"], self.path.as_uri() + "#" + label)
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

    def test_partial_home_with_snapshot_only_holdings_and_bank(self):
        self.fin("init", self.root)
        self.fin("account", "add", "bank", "--kind", "bank")
        self.fin("account", "add", "broker", "--kind", "brokerage")
        self.fin("snapshot", "add", "--account", "bank", "--type", "account_net", "--amount", "1200")
        self.fin("snapshot", "add", "--account", "broker", "--type", "holding", "--amount", "650",
                 "--quantity", "100", "--code", "699998", "--market", "A股")
        html = self.path.read_text()
        self.assert_classic_home(html)
        holdings_main = self.panel(html, 1).split('<div class="invscope invscope-ledger">', 1)[0]
        self.assertIn("699998", holdings_main)
        self.assertNotIn("在持股票 0 只", html)
        self.assertNotIn("data-copy", holdings_main)
        self.assertNotIn("待点亮", holdings_main)
        self.assertRegex(html, r'name="scope" id="sc-account" [^>]*checked')
        for index in (2, 3):
            self.assertIn("待点亮", self.panel(html, index))
        self.assertIn("待点亮", self.panel(html, 1).split('<div class="invscope invscope-ledger">', 1)[1])
        balance = self.panel(html, 4).split("可继续完善的家庭资产版图")[1]
        self.assertEqual(balance.count("data-copy="), 2)
        self.assertIn("住房公积金", balance)
        self.assertIn("房产与房贷", balance)
        self.assertNotIn("现金/银行卡", balance)
        self.assertNotIn("证券/基金投资", balance)

    def test_independent_provident_mortgage_and_money_fund(self):
        self.fin("init", self.root)
        self.fin("account", "add", "fund", "--kind", "bank")
        self.fin("snapshot", "add", "--account", "fund", "--type", "cash", "--amount", "100", "--note", "住房公积金")
        self.fin("snapshot", "add", "--account", "fund", "--type", "liability", "--amount", "80", "--note", "公积金房贷")
        self.fin("snapshot", "add", "--account", "fund", "--type", "mmf", "--amount", "20", "--status", "verified_screenshot")
        html = self.path.read_text()
        inv_main, inv_ledger = self.panel(html, 1).split('<div class="invscope invscope-ledger">', 1)
        self.assertNotIn("data-copy", inv_main)
        self.assertIn("基金理财明细", inv_main)
        self.assertIn("data-copy", inv_ledger)
        balance = self.panel(html, 4).split("可继续完善的家庭资产版图")[1]
        self.assertEqual(balance.count("data-copy="), 1)
        self.assertIn("现金/银行卡", balance)

    def test_complete_home_has_no_onboarding_markup_or_script(self):
        self.fin("init", self.root, "--demo")
        self.fin("account", "add", "provident", "--kind", "bank")
        self.fin("snapshot", "add", "--account", "provident", "--type", "cash", "--amount", "2000")
        self.fin("account", "add", "home", "--kind", "property")
        self.fin("snapshot", "add", "--account", "home", "--type", "property", "--amount", "100000")
        self.fin("snapshot", "add", "--account", "home", "--type", "liability", "--amount", "65000", "--note", "房贷")
        html = self.path.read_text()
        self.assert_classic_home(html)
        for label in ("待点亮", "data-copy", "可继续完善的家庭资产版图", "复制给 Agent", "复制指令", "module-empty"):
            self.assertNotIn(label, html)
        for index, label in ((1, "演示样本甲"), (1, "证券流水台账"), (2, "演示午餐"), (3, "演示保障"), (4, "家庭资产负债表")):
            self.assertIn(label, self.panel(html, index))
        self.assertIn("家庭资产周度曲线", html)

    def test_nocturne_and_daylight_are_shared_by_months_and_home(self):
        self.fin("init", self.root, "--demo")
        pages = [self.path, *list((self.root / home.MONTHS).glob("*.html"))]
        self.assertGreater(len(pages), 1)
        for page in pages:
            markup = page.read_text()
            with self.subTest(page=page.name):
                for fragment in ('--text-3:#5D6B7E', '--text-3:#8796A8', '--a-stock:#224670',
                                 '--a-cash:#C7D2DF', '--a-bond:#6D978A', '--a-gold:#B88835', '--a-sector:#A8624F',
                                 'prefers-color-scheme:dark', ':root[data-theme="dark"]', 'prefers-reduced-motion',
                                 'localStorage.getItem(\'owos-theme\')', "localStorage.setItem('owos-theme'",
                                 "addEventListener('dblclick'", "localStorage.removeItem('owos-theme')",
                                 'container:shell / inline-size', 'max-width:1180px'):
                    self.assertIn(fragment, markup)
                self.assertEqual(markup.count('id="theme-btn"'), 1)
                self.assertNotIn('frame-btn', markup)
                self.assertNotIn('<script src=', markup)
        before = {page: page.read_bytes() for page in pages}
        self.fin("build")
        for page in pages:
            self.assertTrue(before[page] == page.read_bytes(), page.name)

    def test_dense_views_and_waffle_markup(self):
        self.fin("init", self.root, "--demo")
        markup = self.path.read_text()
        for index in range(1, 5):
            panel = self.panel(markup, index)
            self.assertIn('<details class="dx"', panel)
            self.assertEqual(panel.count('class="drow"'), panel.count('<dl class="dkv">'))
        inv_panel = self.panel(markup, 1)
        self.assertIn('class="htable"', inv_panel)
        matrices = inv_panel.split('<div class="waffle"')[1:]
        self.assertTrue(matrices)
        for matrix in matrices:
            self.assertEqual(matrix.split('</div>', 1)[0].count('<i style='), 100)
        for fragment in ('class="filter-bar"', 'class="grp sticky"', 'data-filter="account"',
                         'data-filter="month"', 'data-filter="text"', 'data-kind="trade"', 'data-kind="flow"',
                         'data-sort-cny=', 'data-sort-orig=', 'data-ledger-row', '委托号', '成交额'):
            self.assertIn(fragment, inv_panel)
        for fragment in ('class="bs-eq"', 'class="hatch"', '原始快照明细'):
            self.assertIn(fragment, self.panel(markup, 4))
        self.assertNotIn("history.replaceState", markup)
        self.assertIn("location.hash =", markup)

    def test_allocation_rounding_and_fallback(self):
        from open_wealth_os.dashboard_html import _allocation, _hundred_cells

        self.assertEqual(_hundred_cells([1, 1, 1]), [34, 33, 33])
        self.assertEqual(_hundred_cells([0, 99999, .01, .01]), [0, 98, 1, 1])
        self.assertEqual(_hundred_cells([22, 19, 59]), [22, 19, 59])
        self.assertEqual(_hundred_cells([0, 0]), [])
        self.assertEqual(_hundred_cells([100, -1]), [])
        payload = dict(asOf="2026-12-20", markets=[], allocByOwner={"all": {"items": []}},
                       householdAccounts=[dict(account="零余额", basis="已核验", amount_cny=0)])
        view = _allocation(payload, [("all", "全家庭", "own-all", "all")])
        self.assertNotIn('class="waffle"', view)
        self.assertIn("账户净值汇总", view)
        self.assertIn("零余额", view)
        self.assertIn("¥0.00", view)

    def test_price_sparkline_is_not_invented(self):
        from open_wealth_os.dashboard_html import _sparkline

        for series in ([], [9], [9, None, 8], [10, float("nan")]):
            self.assertEqual(_sparkline(series), "")
        for series, color in (([3, 4], "up"), ([3, 2], "down"), ([3, 3], "chart-line")):
            svg = _sparkline(series)
            self.assertIn('width="44" height="16"', svg)
            self.assertIn(f'stroke="var(--{color})"', svg)
            self.assertIn('<polyline', svg)

    def test_identical_build_bytes_across_minutes(self):
        self.fin("init", self.root, "--demo")
        def build_at(minute):
            with patch("open_wealth_os.reports.datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime.now().replace(hour=9, minute=minute)
                self.latest(self.fin("build"))
                return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*.html")}

        before, after = build_at(5), build_at(47)
        self.assertIn(Path(home.NAME), before)
        self.assertEqual(before.keys(), after.keys())
        for path in before:
            self.assertTrue(before[path] == after[path], f"{path} changed between builds")
        self.assertNotIn("生成于", self.path.read_text())
        self.assertEqual(self.fin("status")["首页"]["生成时间"],
                         datetime.fromtimestamp(self.path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"))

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
        self.assertNotIn("<span>住房公积金<small>", self.panel(self.path.read_text(), 4))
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
        self.assertIn("季度复盘", self.panel(html, 1))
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
        archive = next((external / "01_财务看板/月结单").glob("*.html"))
        for page, prefix in ((self.path, "vault/01_财务看板/"), (self.root / "reports/dashboard.html", "../vault/01_财务看板/"),
                             (external / "01_财务看板/财务看板.html", "")):
            self.assertIn(f'href="{prefix}月结单/{archive.name}"', unquote(page.read_text()))
        self.assertIn('href="../财务看板.html"', unquote(archive.read_text()))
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
