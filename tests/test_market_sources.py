"""Offline checks for the read-only comparison and the existing cache boundary."""
from datetime import date, datetime, time, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from open_wealth_os import market, market_health
from open_wealth_os import market_sources as probe

DAYS = [date(2024, 1, n) for n in (2, 3, 4)]
START, EX, END = DAYS
STAMPS = [int(datetime.combine(day, time(15), timezone.utc).timestamp()) for day in DAYS]


def yahoo_chart():
    return {"meta": {"symbol": "SPY", "currency": "USD", "exchangeTimezoneName": "America/New_York"},
            "timestamp": STAMPS,
            "indicators": {"adjclose": [{"adjclose": [49, 49, 50]}]},
            "events": {"dividends": {"1": {"date": STAMPS[1], "amount": 2}}}}


def yahoo_payload(chart):
    return json.dumps({"chart": {"result": [chart]}}).encode()


def tencent_payload(event):
    bars = [[str(day), price, price, price, price, 1, event if day == EX else {}]
            for day, price in zip(DAYS, (100, 98, 100))]
    return json.dumps({"code": 0, "data": {"usSPY.AM": {"day": bars}}}).encode()


class MarketSourceTests(unittest.TestCase):
    @patch.object(probe, "sleep")
    def test_dividend_reconstruction_rebases_at_last_common_day(self, _sleep):
        dist = {"FHcontent": "每股分配2美元", "cqr": str(EX)}
        with patch.object(market, "download", side_effect=[yahoo_payload(yahoo_chart()), tencent_payload(dist)]):
            report = probe.inspect("SPY", START, END)
        self.assertEqual(report["共同交易日"], 3)
        self.assertEqual(report["最大相对偏差_bp"], 0)
        self.assertEqual(report["分红差异日"], [])

    def test_missing_dates_and_distributions_are_visible(self):
        report = probe.compare(({START: 49, END: 50}, {EX: 2}), ({START: 100, EX: 98, END: 100}, {}))
        self.assertEqual(report["仅备源有报价"], [str(EX)])
        self.assertEqual(report["分红差异日"], [str(EX)])
        self.assertEqual(report["超过1bp天数"], 1)
        with self.assertRaises(probe.SourceError):
            probe.compare(({START: 49, END: 50}, {}), ({START: 100, END: 100}, {EX: 2}))

    @patch.object(probe, "sleep")
    def test_network_denial_still_checks_second_source(self, _sleep):
        error = HTTPError("https://example.invalid", 403, "", {}, None)
        with patch.object(market, "download", side_effect=[error, tencent_payload({})]):
            report = probe.inspect("SPY", START, END)
        self.assertEqual(report["主源"], {"失败": "HTTP 403"})
        self.assertEqual(report["备源"]["报价数"], 3)
        self.assertNotIn("共同交易日", report)

    def test_no_substitution_for_missing_adjusted_close_or_incomplete_session(self):
        chart = yahoo_chart()
        chart["indicators"] = {"quote": [{"close": [100, 98, 100]}]}
        partial = yahoo_chart()
        partial["meta"].update(currentTradingPeriod={"regular": {"end": STAMPS[-1] + 60}},
                               regularMarketTime=STAMPS[-1])
        split = yahoo_chart()
        split["events"]["splits"] = {"1": {"date": STAMPS[-1]}}
        for data in (chart, partial, split):
            with patch.object(market, "download", return_value=yahoo_payload(data)), \
                    patch.object(probe, "secondary", return_value=({START: 100, END: 100}, {})):
                report = probe.inspect("SPY", START, END)
            self.assertIn("失败", report["主源"])
            self.assertNotIn("共同交易日", report)

    def test_denial_pauses_only_the_affected_source_for_this_run(self):
        error = HTTPError("https://web.ifzq.gtimg.cn/", 501, "", {}, None)
        blocked = {}
        with patch.object(probe, "primary", return_value=({START: 100, END: 100}, {})) as main, \
                patch.object(probe, "secondary", side_effect=error) as backup:
            probe.inspect("SPY", START, END, blocked)
            report = probe.inspect("QQQ", START, END, blocked)
        self.assertIn("跳过", report["备源"])
        self.assertEqual(main.call_count, 2)
        backup.assert_called_once()

    @patch.object(probe, "sleep")
    def test_rejects_unsupported_corporate_actions(self, _sleep):
        for event in ({"hgcgContent": "拆股"}, {"FHcontent": "其他派息"},
                      {"FHcontent": "每股分配2美元", "cqr": str(START)}):
            with patch.object(market, "download", return_value=tencent_payload(event)):
                with self.assertRaises(probe.SourceError):
                    probe.secondary("SPY", START, END)

    def test_fund_distribution_is_per_ten_units(self):
        raw = "除息日 每10份分红 <td>2024-01-03</td><td>每10份派现金0.25元</td>"
        with patch.object(market, "download", return_value=raw.encode()):
            self.assertEqual(probe.fund_distributions(), {EX: Decimal("0.025")})
        with patch.object(market, "download", return_value=(raw * 2).encode()):
            with self.assertRaises(probe.SourceError):
                probe.fund_distributions()

    def test_benchmark_cache_survives_403_and_partial_http_200(self):
        anchor = {"date": str(EX), "benchmark_id": "SPY", "adj_close": "49", "symbol": "SPY", "currency": "USD"}
        chart = yahoo_chart()
        chart["indicators"]["adjclose"][0]["adjclose"][1] = None
        denied = HTTPError("https://example.invalid", 403, "", {}, None)
        for responses in ([denied, denied], [yahoo_payload(chart)] * 2):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            store = Mock(state=Path(tmp.name), market_calendar={}, settings={"benchmarks": ["SPY"]})
            store.read.side_effect = lambda key: [anchor] if key == "benchmark_quotes" else []
            with patch.object(market, "download", side_effect=responses), patch.object(probe, "secondary", side_effect=denied):
                result = market_health.refresh_benchmarks(store, now=datetime(2024, 1, 4, 23, tzinfo=timezone.utc))
            self.assertEqual(result["基准沿用缓存或无可用报价"], ["SPY"])
            store.write.assert_not_called()
