"""Synthetic market calendars, outages, recovery and report-level safeguards."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from open_wealth_os import events, market_health as health, market_sources, patrol, patrol_rules
from open_wealth_os.dashboard_html import _market_check
from open_wealth_os.freshness import freshness_report
from open_wealth_os.market import MarketData
from open_wealth_os.market_calendar import expected_session, session
from open_wealth_os.performance import performance_report
from open_wealth_os.pulse import pulse
from open_wealth_os.storage import Store, complete
from open_wealth_os.workspace import TEMPLATE

NOW = datetime(2026, 12, 25, 3, tzinfo=timezone.utc)
END = date(2026, 12, 24)


def sample(end=END):
    return {end - timedelta(days=n): Decimal(100) for n in range(45)
            if session("美股", end - timedelta(days=n), {})}, {}


def quote(day, price="100", key="SPY"):
    return complete("benchmark_quotes", benchmark_id=key, symbol=key, currency="USD",
                    date=str(day), adj_close=price, source="Yahoo Finance adjclose")


class Calendars(unittest.TestCase):
    def test_time_zones_dst_grace_and_half_days(self):
        for utc, venue, expected in (
                ("2026-06-22T20:19", "美股", "2026-06-18"),
                ("2026-06-22T20:20", "美股", "2026-06-22"),
                ("2026-12-24T18:20", "美股", "2026-12-24"),
                ("2026-12-25T22:00", "美股", "2026-12-24"),
                ("2026-12-24T04:19", "港股", "2026-12-23"),
                ("2026-12-24T04:20", "港股", "2026-12-24"),
                ("2026-12-25T07:19", "A股", "2026-12-24"),
                ("2026-12-25T07:20", "A股", "2026-12-25"),
                ("2027-02-14T08:00", "A股", "2027-02-04"),
                ("2027-02-09T08:00", "港股", "2027-02-05")):
            now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
            with self.subTest(utc=utc, venue=venue):
                self.assertEqual(str(expected_session(venue, now.date(), {}, now)), expected)

    def test_workspace_closure_and_as_of(self):
        calendar = {"A股": {"2026-12-18": "2026-12-23"}}
        self.assertEqual(str(expected_session("A股", date(2026, 12, 23), calendar, NOW)), "2026-12-18")
        self.assertEqual(expected_session("A股", END, calendar, NOW), END)


class Health(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "demo"
        shutil.copytree(TEMPLATE, root)
        self.store = Store(root, vault=root / "vault")
        self.store.settings["benchmarks"] = ["SPY"]

    def refresh(self, main, extra, now=NOW):
        with patch.object(market_sources, "primary", side_effect=lambda *a, **k: main) as yahoo, \
                patch.object(market_sources, "secondary", side_effect=lambda *a, **k: extra) as second:
            result = health.refresh_benchmarks(self.store, now=now)
        return result, yahoo.call_count, second.call_count

    def test_agreement_reused_until_new_close_and_not_after_external_edits(self):
        r, a, b = self.refresh(sample(), sample())
        self.assertEqual((a, b), (1, 1))
        self.assertEqual(r["宽基行情"]["SPY"]["verification"], "双源已核对")
        r, a, b = self.refresh(sample(), sample(), NOW + timedelta(days=2))
        self.assertEqual((a, b), (0, 0))
        self.assertEqual(r["基准复用本地结果"], ["SPY"])
        rows = self.store.read("benchmark_quotes")
        rows[0]["adj_close"] = "101"
        self.store.write("benchmark_quotes", rows)
        self.assertEqual(health.benchmark_health(self.store, now=NOW)["SPY"]["verification"], "未核对")
        self.assertEqual(self.refresh(sample(), sample())[1:], (1, 1))
        monday = date(2026, 12, 28)
        prices = sample(monday)
        prices[0].update(sample()[0])
        r, a, b = self.refresh(prices, sample(monday), NOW + timedelta(days=4))
        self.assertEqual((a, b), (1, 1))
        self.assertEqual(r["宽基行情"]["SPY"]["latest_date"], str(monday))

    def test_partial_200_retries_other_host_and_requires_both_missing_dates(self):
        self.store.write("benchmark_quotes", [quote(END - timedelta(days=1))])
        broken = sample()
        del broken[0][END - timedelta(days=1)]
        del broken[0][END]
        r, a, _ = self.refresh(broken, sample())
        self.assertEqual(a, 2)
        info = r["宽基行情"]["SPY"]
        self.assertIn("缺 2 日", info["primary_error"])
        self.assertEqual(info["backup_date"], str(END))
        self.assertFalse(info["usable"])
        self.assertEqual(self.store.read("benchmark_quotes"), [quote(END - timedelta(days=1))])
        with patch.object(market_sources, "primary", side_effect=[broken, sample()]), \
                patch.object(market_sources, "secondary", return_value=sample()):
            recovered = health.refresh_benchmarks(self.store, now=NOW)
        self.assertEqual(recovered["宽基行情"]["SPY"]["verification"], "双源已核对")

    def test_conflict_isolated_per_symbol_and_not_cleared_by_outage(self):
        self.store.settings["benchmarks"] = ["SPY", "QQQ"]
        self.store.write("benchmark_quotes", [quote(END)])
        bad = sample()
        bad[0][END] = Decimal(101)
        with patch.object(market_sources, "primary", return_value=sample()), \
                patch.object(market_sources, "secondary", side_effect=[bad, sample()]):
            result = health.refresh_benchmarks(self.store, now=NOW)
        self.assertEqual(result["基准更新"], ["QQQ"])
        self.assertFalse(result["宽基行情"]["SPY"]["usable"])
        self.assertIn("复权价偏差", result["宽基行情"]["SPY"]["detail"])
        self.store.settings["benchmarks"] = ["SPY"]
        with patch.object(market_sources, "primary", return_value=sample()), \
                patch.object(market_sources, "secondary", side_effect=TimeoutError("private")):
            check = health.refresh_benchmarks(self.store, now=NOW)["宽基行情"]["SPY"]
        self.assertNotIn("private", str(check))
        self.assertFalse(check["usable"])
        self.assertEqual(self.refresh(sample(), sample())[0]["基准更新"], ["SPY"])

    def test_dividend_mismatch_even_under_price_threshold(self):
        extra = sample()
        extra[1][END] = Decimal("0.001")
        check = self.refresh(sample(), extra)[0]["宽基行情"]["SPY"]
        self.assertIn("分红差异", check["conflict"])
        self.assertFalse(check["usable"])
        self.assertEqual(self.store.read("benchmark_quotes"), [])

    def test_backup_day_missing_cannot_pass_verification(self):
        extra = sample()
        del extra[0][END]
        check = self.refresh(sample(), extra)[0]["宽基行情"]["SPY"]
        self.assertEqual(check["status"], "待更新")
        self.assertTrue(check["usable"])
        self.assertIsNone(check["verified"])
        self.assertIn("日期不齐", check["secondary_error"])

    def test_per_source_cooldown_and_recovery_after_retry_after(self):
        error = HTTPError("https://web.ifzq.gtimg.cn/", 429, "", {"Retry-After": "7200"}, None)
        self.store.settings["benchmarks"] = ["SPY", "QQQ"]
        with patch.object(market_sources, "primary", return_value=sample()), \
                patch.object(market_sources, "secondary", side_effect=error) as backup:
            check = health.refresh_benchmarks(self.store, now=NOW)
            self.assertEqual(backup.call_count, 1)
            self.assertEqual(check["基准更新"], ["SPY", "QQQ"])
        self.assertEqual(self.refresh(sample(), sample(), NOW + timedelta(minutes=61))[1:], (0, 0))
        self.assertEqual(self.refresh(sample(), sample(), NOW + timedelta(minutes=121))[1:], (2, 2))

    def test_both_offline_no_false_current_returns_or_future_state(self):
        self.store.write("benchmark_quotes", [quote(date(2026, 12, 21))])
        before = (self.store.root / "ledger/benchmark_quotes.csv").read_bytes()
        with patch.object(market_sources, "primary", side_effect=TimeoutError()), \
                patch.object(market_sources, "secondary", side_effect=TimeoutError()):
            info = health.refresh_benchmarks(self.store, now=NOW)["宽基行情"]["SPY"]
        self.assertEqual(info["status"], "已过期")
        self.assertFalse(info["usable"])
        self.assertEqual(before, (self.store.root / "ledger/benchmark_quotes.csv").read_bytes())
        old = health.benchmark_health(self.store, "2026-12-21", now=NOW)["SPY"]
        self.assertNotIn("checked_at", old)
        self.assertTrue(old["usable"])
        raw = dict(benchmarks={"SPY": dict(years=[{"end_date": str(END)}], xirr=1, alpha=0.4)},
                   summaries={"股票": dict(xirr=0.05)})
        with patch("open_wealth_os.performance.annual_performance", return_value=raw), \
                patch.object(health, "benchmark_health", return_value={"SPY": info}):
            report = performance_report(self.store, [], [], [], [], None, str(END))
        self.assertIsNone(report["benchmarks"]["SPY"]["alpha"])
        self.assertEqual(report["summaries"]["股票"]["xirr"], 0.05)
        self.assertIn("暂停对比", _market_check({"freshness": {"benchmarks": {"SPY": info}}}))

    def test_yahoo_denial_pauses_event_queries_but_not_independent_backup(self):
        denied = HTTPError("https://query1.finance.yahoo.com/", 403, "", {}, None)
        with patch.object(market_sources, "primary", side_effect=denied), \
                patch.object(market_sources, "secondary", return_value=sample()):
            result = health.refresh_benchmarks(self.store, now=NOW)
        self.assertEqual(result["宽基行情"]["SPY"]["backup_date"], str(END))
        self.assertFalse(self.store.read("benchmark_quotes"))
        with patch("open_wealth_os.market.download", side_effect=AssertionError("network")):
            hosts = health.available_yahoo_hosts(self.store, NOW)
            self.assertFalse(hosts)
            self.assertTrue(events.yahoo_events("美股", "SPY", hosts)[1])
        self.assertEqual(len(health.available_yahoo_hosts(self.store, NOW + timedelta(hours=2))), 2)

    def test_offline_freshness_patrol_and_ack(self):
        today = date.today()
        self.store.write("benchmark_quotes", [quote(today - timedelta(days=35))])
        cfg = patrol.configuration(self.store)
        cfg["enabled_domains"] = ["data_freshness"]
        with patch("open_wealth_os.market.download", side_effect=AssertionError("network")):
            warnings, _, _ = patrol_rules.evaluate(self.store, cfg, today)
            self.assertIn("data_freshness:宽基行情:SPY", [w["rule_key"] for w in warnings])
            sig = pulse(self.store, today, ack=True)["触发信号"]
            self.assertTrue(any(s.get("目标") == "SPY" for s in sig))
            self.assertFalse(any(s.get("目标") == "SPY" for s in pulse(self.store, today)["触发信号"]))
            self.assertFalse((self.store.state / health.STATE).exists())

    def test_event_outage_visible_and_settled_rate_is_protected(self):
        today = date.today()
        old = complete("corporate_events", market="美股", code="TEST", account_id="broker",
                       event_type="DIVIDEND", ex_date=str(today), status="reconciled", per_share="1")
        self.store.write("corporate_events", [old])
        new = dict(event_type="DIVIDEND", ex_date=str(today), per_share="2", source="Yahoo Finance")
        with patch.object(events, "Entitlements") as holdings, patch.object(events, "discover") as discover, \
                patch.object(events, "reconcile_events", side_effect=lambda s, items, today: items):
            holdings.return_value.accounts = {("美股", "TEST"): {"broker"}}
            holdings.return_value.shares.return_value = (1, "", "")
            discover.return_value = (("美股", "TEST"), [], ["HTTP 403"])
            events.refresh_events(self.store)
            check = lambda: freshness_report(self.store, [], [], {}, MarketData([], []), [], [], today)
            self.assertTrue(any("分红与拆股" in s for s in check()["urgent_alerts"]))
            discover.return_value = (("美股", "TEST"), [new], [])
            result = events.refresh_events(self.store)
            self.assertEqual(result["items"][0]["per_share"], "1")
            self.assertEqual(len(result["已核销差异"]), 1)
            self.assertFalse(check()["urgent_alerts"])

    def test_csi300_auto_fallback_to_domestic_source_when_yahoo_drops_days(self):
        self.store.settings["benchmarks"] = ["CSI300"]
        cn_end = date(2026, 12, 25)
        cn_now = datetime(2026, 12, 25, 8, tzinfo=timezone.utc)
        cn_series = {cn_end - timedelta(days=n): Decimal("4.000") for n in range(45)
                     if session("A股", cn_end - timedelta(days=n), {})}
        broken = dict(cn_series)
        del broken[date(2026, 12, 21)]
        with patch.object(market_sources, "primary", return_value=(broken, {})), \
                patch.object(market_sources, "secondary", return_value=(cn_series, {})):
            result = health.refresh_benchmarks(self.store, now=cn_now)
        info = result["宽基行情"]["CSI300"]
        self.assertEqual(result["基准更新"], ["CSI300"])
        self.assertTrue(info["usable"])
        self.assertEqual(info["latest_date"], "2026-12-25")
        self.assertEqual(info["verification"], "备源自动接管")
        self.assertIn("腾讯财经+东方财富前复权", info["detail"])
        self.assertEqual(_market_check({"freshness": {"benchmarks": {"CSI300": info}}}), "")

    def test_us_benchmark_auto_bridges_with_verified_anchors_when_yahoo_fails(self):
        self.store.settings["benchmarks"] = ["SPY"]
        prior_days = sorted(sample()[0].keys())[-4:-1]
        self.store.write("benchmark_quotes", [quote(d, "100") for d in prior_days])
        denied = HTTPError("https://query1.finance.yahoo.com/", 403, "", {}, None)
        with patch.object(market_sources, "primary", side_effect=denied), \
                patch.object(market_sources, "secondary", return_value=sample()):
            result = health.refresh_benchmarks(self.store, now=NOW)
        info = result["宽基行情"]["SPY"]
        self.assertEqual(result["基准更新"], ["SPY"])
        self.assertTrue(info["usable"])
        self.assertEqual(info["latest_date"], str(END))
        self.assertEqual(info["verification"], "备源自动接管")
