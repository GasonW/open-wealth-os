"""Synthetic workspaces only. No network, installed PDF package, git remote or personal vault."""
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

from open_wealth_os import cloud, history, notify, statements
from open_wealth_os.accounts import defaults
from open_wealth_os.cashflow_review import cashflow_review
from open_wealth_os.counterfactual import counterfactual_report, _detect_behaviors
from open_wealth_os.dashboard_html import _attention_banner, _onboarding_banner, _stock_history, _week_drivers, _weekly_trend
from open_wealth_os.briefs import status
from open_wealth_os.events import Entitlements
from open_wealth_os.market import MarketData
from open_wealth_os.migration import migrate_legacy_workspace
from open_wealth_os.performance import annual_performance
from open_wealth_os.reconcile_audit import cash_conservation, dashboard_differences
from open_wealth_os.reports import dashboard_data, household_assets, position_rows
from open_wealth_os.storage import FinanceError, Store, complete, resolve_workspace
from open_wealth_os.sync import normalize_md_row
from open_wealth_os.trades import GATE_VIOLATION, portfolio, reconcile
from open_wealth_os.valuation import account_valuations
from open_wealth_os.wealth import products
from open_wealth_os.weekly_curve import weekly_household_series, weekly_stock_series
from scripts.check_pii import matches, public_install_line

ROOT = Path(__file__).resolve().parents[1]
T0, END = "2024-01-10", "2024-03-10"
MEMBERS = [dict(id="north", name="甲", role="self"), dict(id="south", name="乙", role="partner")]
BROKER = dict(kind="brokerage", currencies=["CNY", "USD"], statement_provider="futu")


def opening(kind, value, **kw):
    row = dict(id=kind, kind=kind, date=T0, account_id="A", currency="CNY", opening_value=value)
    return complete("opening_balances", **(row | kw))


def trade(**kw):
    row = dict(id="order", trade_date="2024-01-11", account_id="A", market="A股", code="123456", price="10",
               quantity="2", fee="0", currency="CNY", side="BUY", broker_order_id="ref",
               verification_status="verified_statement", source="sample")
    return complete("trades", **(row | kw))


def snap(**kw):
    row = dict(id="s", date=END, account_id="A", type="account_net", currency="CNY", amount="10000",
               verification_status="verified_statement", source="sample")
    return complete("asset_snapshots", **(row | kw))


def flow(**kw):
    return complete("cashflows", **(dict(id="f", date="2024-02-10", account_id="A", currency="CNY",
                                         amount="100", type="DEPOSIT") | kw))


def quote(**kw):
    return complete("price_quotes", **(dict(as_of_date=END, market="A股", code="123456",
                                            currency="CNY", price="12") | kw))


class Engine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "test"
        shutil.copytree(ROOT / "templates/workspace", self.root)
        env = patch.dict(os.environ, {"WEALTH_OS_VAULT": "", "WEALTH_OS_HOME": ""})
        env.start()
        self.addCleanup(env.stop)
        self.s = Store(self.root)

    def config(self, key, data):
        (self.root / "config" / f"{key}.json").write_text(json.dumps(data))
        self.s.reload_config()

    def broker(self):
        self.config("accounts", {"A": BROKER})

    def two(self):
        self.config("household", defaults() | dict(members=MEMBERS))
        self.config("accounts", {k: BROKER | dict(owner=m["id"], broker_account_no="acct"+k)
                                 for k,m in zip("AB", MEMBERS)})

    def cli(self, *cmd):
        out = subprocess.check_output([sys.executable, "-B", ROOT / "scripts/fin.py", *cmd,
                                       "--workspace", self.root], cwd=self.root)
        return json.loads(out)

    def args(self, day=END):
        s = self.s
        return (s, s.read("trades"), s.read("corporate_actions"), s.read("cashflows"), s.read("asset_snapshots"),
                MarketData(s.read("fx_rates"), s.read("price_quotes")), day)

    def payload(self):
        s, t, a, f, snaps, market, day = self.args()
        pos, cash = portfolio(t, a, f, market, day, store=s)
        return dashboard_data(s, dict(asset_snapshots=snaps, expenses=[], insurance_policies=[]),
                              market, day, pos, [], {}, t, f, cash)

    def test_empty_commands(self):
        self.assertEqual(self.cli("status")["系统健康"], "OK")
        self.assertFalse(self.cli("check")["阻断项"])
        self.assertFalse(self.cli("freshness")["items"])
        self.assertFalse(any(self.cli("audit")["异常项"].values()))
        self.assertFalse(self.cli("build")["同步告警"])
        self.assertNotIn("owner-switch", (self.root / "reports/dashboard.html").read_text())
        self.assertFalse(self.cli("cloud-sync")["已推送远端"])

    def test_raw_closes_append_once_and_keep_existing_marks(self):
        self.broker()
        self.s.write("trades", [trade()])
        prior = quote(as_of_date="2024-01-11", price="10")
        self.s.write("price_quotes", [prior])
        bars = [[day, "10", "11", "12", "9"] for day in (T0, "2024-01-11", "2024-01-12", "2024-01-15")]
        raw = json.dumps(dict(code=0, data=dict(sz123456=dict(day=bars, qfqday=[])))).encode()
        with patch.object(history, "download", return_value=raw) as get, patch.object(history.time, "sleep"):
            end = date(2024, 1, 14)
            preview = history.backfill(self.s, through=end)
            self.assertEqual((preview["待新增"], preview["其中价格不同"]), (1, 1))
            self.assertEqual(self.s.read("price_quotes"), [prior])
            self.assertEqual(history.backfill(self.s, through=end, apply=True)["实际写入"], 1)
            self.assertEqual(history.backfill(self.s, through=end, apply=True)["实际写入"], 0)
            self.assertEqual(get.call_count, 1)
        rows = self.s.read("price_quotes")
        self.assertEqual(rows[0], prior)
        self.assertEqual((rows[1]["as_of_date"], rows[1]["price"]), ("2024-01-12", "11"))

    def test_adjusted_or_invalid_data_blocks_entire_backfill(self):
        self.broker()
        self.s.write("trades", [trade(), trade(id="order2", code="234567", broker_order_id="ref2")])
        bar = ["2024-01-12", "10", "11", "12", "9"]
        data = dict(sz123456=dict(day=[bar]), sz234567=dict(qfqday=[bar]))
        with patch.object(history, "download", return_value=json.dumps(dict(code=0, data=data)).encode()), \
             patch.object(history.time, "sleep"):
            result = history.backfill(self.s, through=date(2024, 1, 14), apply=True)
        self.assertEqual((result["status"], result["实际写入"], result["待新增"]), ("blocked", 0, 1))
        self.assertEqual(self.s.read("price_quotes"), [])

    def test_stock_history_no_lookahead_break_on_estimated_transfer_and_missing_price(self):
        self.broker()
        self.s.write("trades", [trade(), trade(id="in", side="TRANSFER_IN", trade_date="2024-01-18",
                                              verification_status="provisional_workbook")])
        self.s.write("price_quotes", [quote(as_of_date="2024-01-12", price="11"),
                                      quote(as_of_date="2024-01-19", price="13"),
                                      quote(as_of_date="2024-02-02", price="15"),
                                      quote(as_of_date="2024-02-09", price="16")])
        result = self.cli("networth-weekly", "--stocks-only", "--through", "2024-02-11")
        pts = result["points"]
        self.assertEqual([p["stocksPnlCny"] for p in pts], [2, 12, None, 20, 24])
        self.assertEqual([p["wowPnlCny"] for p in pts], [None, None, None, None, 4])
        self.assertEqual(result["missingWeeks"], 1)
        html = _stock_history(result)
        self.assertIn("成本暂按 10 CNY/股", html)
        self.assertIn("CNY 报价 15 → 16", html)
        self.assertIn('for="wk-stocks-r0-4"', html)
        self.assertNotIn("wk-compare", html)
        self.assertNotIn("None", html)

    def test_split_and_net_dividend_count_once_and_price_basis_is_explicit(self):
        self.broker()
        self.s.write("trades", [trade()])
        self.s.write("corporate_actions", [complete("corporate_actions", date="2024-01-16", market="A股",
                                                   code="123456", type="SPLIT", ratio="2")])
        self.s.write("cashflows", [flow(date="2024-01-19", type="DIVIDEND", code="123456", amount="2"),
                                    flow(id="tax", date="2024-01-19", type="DIVIDEND_TAX", code="123456", amount="-1")])
        self.s.write("price_quotes", [quote(as_of_date="2024-01-12", price="12", source=history.STOCK_SOURCE),
                                      quote(as_of_date="2024-01-14", price="11.9", source="旧工作簿价格快照"),
                                      quote(as_of_date="2024-01-19", price="6", source=history.STOCK_SOURCE)])
        pts = weekly_stock_series(self.s, "2024-01-21")["points"]
        self.assertEqual(pts[0]["priceDates"], ["2024-01-12"])
        self.assertEqual((pts[0]["stocksPnlCny"], pts[1]["stocksPnlCny"], pts[1]["wowPnlCny"]), (4, 5, 1))
        self.assertTrue(weekly_stock_series(self.s, "2024-01-17")["points"][-1]["warnings"])

    def test_closure_exempts_only_the_last_session_during_known_holiday(self):
        self.broker()
        self.config("market_calendar", {"A股": {"2024-01-12": "2024-01-22"}})
        self.s.write("trades", [trade()])
        self.s.write("price_quotes", [quote(as_of_date="2024-01-12")])
        points = weekly_stock_series(self.s, "2024-01-23")["points"]
        self.assertEqual([p["stocksPnlCny"] for p in points], [4, 4, None])
        self.assertEqual(points[1]["insight"]["stale"], 0)
        self.s.write("price_quotes", [quote(as_of_date="2024-01-11")])
        self.assertEqual(weekly_stock_series(self.s, "2024-01-21")["missingWeeks"], 1)

    def test_weekly_coverage_and_signed_debt(self):
        self.config("accounts", {"A": dict(kind="bank", name="A <test>"), "H": dict(kind="household")})
        self.s.write("asset_snapshots", [
            snap(date="2024-01-07", amount="100000", type="cash"),
            snap(id="h", date="2024-02-25", account_id="H", type="property", amount="800000"),
            snap(id="m", date="2024-02-25", account_id="H", type="liability", amount="300000"),
            snap(id="m2", account_id="H", type="liability", amount="299000"),
            snap(id="a", type="cash", amount="101000"),
        ])
        result = self.cli("networth-weekly", "--through", END)
        clean = weekly_household_series(self.s, END)
        pts = result["points"]
        self.assertEqual([{k: v for k, v in p.items() if k != "insight"} for p in pts], clean["points"])
        self.assertTrue(pts[-3]["scopeChanged"])
        self.assertFalse(pts[-3]["anomaly"])
        self.assertEqual(pts[-3]["wowNetWorthCny"], 500000)
        self.assertEqual(pts[-1]["wowNetWorthCny"], 2000)
        self.assertEqual(pts[-1]["wowFinancialCny"], 1000)
        self.assertEqual(sum(r["delta"] for r in pts[-1]["insight"]["accounts"]), 2000)
        summary = status(self.s, END)["家庭参考净资产"]
        self.assertIn("+2,000.00", summary["周环比"])
        self.assertIn("+1,000.00", summary["金融资产周环比"])
        html = _weekly_trend(pts, 1)
        self.assertIn("近期 3 周", html)
        self.assertIn("本周纳入房产、负债", html)
        self.assertIn("账面差额 <b class=\"\">+¥500,000.00", html)
        self.assertIn("A &lt;test&gt;", html)
        self.assertNotIn("A <test>", html)
        # A single new-scope observation on the latest point should never create a 1-point tab;
        # it falls back to the full timeline and bridges the scope change with a dashed connector.
        first = _weekly_trend(pts[:-2], 1)
        self.assertNotIn("近期 1 周", first)
        self.assertIn("全部 8 周", first)
        self.assertIn('stroke-dasharray="4 3"', first)
        self.assertIn('stroke="var(--warn)"', first)
        self.assertIn("家庭净资产 100,000.00", first)
        self.assertIn("家庭净资产 600,000.00", first)

        # networth_baseline_date clamps the household weekly curve to the inventory baseline.
        cfg = dict(self.s.config("household"), networth_baseline_date="2024-02-25")
        (self.root / "config/household.json").write_text(json.dumps(cfg))
        clamped = weekly_household_series(Store(self.root), END, explain=True)["points"]
        self.assertEqual([p["date"] for p in clamped], ["2024-02-25", "2024-03-03", "2024-03-10"])
        self.assertFalse(any(p["scopeChanged"] for p in clamped))
        # Open snapshot gaps mark weeks after the account's latest verified snapshot week as provisional.
        self.s.write("pending_reconciliations", [{
            "id": "REC-TEST-1", "created_at": "2024-03-05", "account_id": "A",
            "target": "测试活期", "kind": "snapshot_gap", "impact_cny": "5000.00",
            "reason": "待补录", "due_date": "2024-03-15", "status": "open", "resolved_at": "", "note": "",
        }])
        prov_pts = weekly_household_series(Store(self.root), END, explain=True)["points"]
        self.assertFalse(prov_pts[-1]["pendingGaps"])  # A has a verified snapshot on END (2024-03-10)
        self.s.write("pending_reconciliations", [{
            "id": "REC-TEST-2", "created_at": "2024-03-05", "account_id": "A",
            "target": "在途资金", "kind": "in_transit", "impact_cny": "5000.00",
            "reason": "在途", "due_date": "2024-03-15", "status": "open", "resolved_at": "", "note": "",
        }])
        prov_pts = weekly_household_series(Store(self.root), END, explain=True)["points"]
        self.assertEqual(len(prov_pts[-1]["pendingGaps"]), 1)
        prov_html = _weekly_trend(prov_pts, 1)
        self.assertIn("1 项余额待核对", prov_html)
        self.assertIn("暂估 <b class=\"\">+¥2,000.00</b>", prov_html)
        self.assertIn('stroke-dasharray="5 4"', prov_html)
        # Account breakdown surfaces pending gaps inline and appends zero-delta accounts as 未更新.
        self.assertIn("待核对</span>", prov_html)
        drv = _week_drivers({
            "pendingGaps": [
                {"account": "招商香港", "target": "香港一卡通活期（HKD/USD）", "kind": "snapshot_gap"},
                {"account": "境内银行", "target": "内地招行 0708 活期余额", "kind": "snapshot_gap"},
            ],
            "insight": {"accounts": [
                {"name": "招商香港", "delta": -848.12, "event": ""},
                {"name": "境内基金", "delta": -1000.0, "event": "已核验账户净值 → 账本估值"},
                {"name": "境内银行", "delta": 0.0, "event": ""},
            ]},
        }, 1, collapsed=True)
        self.assertIn("按账户明细（3 项）", drv)
        self.assertIn('招商香港<span class="wk-gap-tag">待核对</span>', drv)
        self.assertIn('境内银行<span class="wk-gap-tag">待核对</span>', drv)
        self.assertIn('<b class="wk-unverified">未更新</b>', drv)
        self.assertNotIn("已核验账户净值 → 账本估值", drv)

    def test_attention_banner_action_checklist(self):
        html = _attention_banner({
            "accountLabels": {"ZHANGLE_CN": "涨乐 A 股"},
            "audit": {"异常项": {"统一审计": [
                {"severity": "P0", "code": "A01", "message": "ZHANGLE_CN 最近变动 2026-12-25 未被净值快照覆盖（2026-12-22）"},
            ]}},
            "signals": [
                {"类别": "合规与对账待办", "说明": "P0 A01 · ZHANGLE_CN 最近变动 2026-12-25 未被净值快照覆盖（2026-12-22）"},
                {"类别": "口径待补录", "说明": "[REC-20261222-BANKCNY] 境内银行 · 内地招行 0708 活期余额（估算影响 ~¥7,000）：快照停在 12-08（¥2,036.60），最新活期尚未补录 · 截止 2026-12-31"},
                {"类别": "分红提醒", "说明": "2 笔已除息公司行动待核销"},
                {"类别": "数据新鲜度", "说明": "母亲 · 某养老年金险(分红型)（某寿险） · 养老年金险缺续保日期，请补录"},
            ],
            "freshness": {"items": [], "benchmarks": {}},
        })
        self.assertIn("需处理 3 项 · 更新 2 个账户余额、补 1 份保单日期", html)
        self.assertNotIn('id="signals-overview" open', html)
        self.assertIn("拍一张涨乐 A 股最新资产截图", html)
        self.assertIn("更新内地招行 0708 活期余额", html)
        self.assertIn("补录母亲保单续保日期", html)
        self.assertIn("12-31 前", html)
        self.assertIn("有空补", html)
        self.assertNotIn("REC-20261222-BANKCNY", html)
        self.assertNotIn("已除息公司行动待核销", html)
        self.assertEqual(html.count("涨乐 A 股"), 1)

    def test_onboarding_banner_hides_operational_blockers_and_uses_human_copy(self):
        # Routine audit blockers (only first_dashboard blocked) must not resurrect onboarding on mature dashboards.
        mature = _onboarding_banner({
            "onboarding": {
                "completed": 5,
                "next_step": "first_dashboard",
                "next_action": "运行 fin build 和 fin check，处理阻断项",
                "steps": {
                    "profile_and_sync": {"status": "completed"},
                    "accounts": {"status": "completed"},
                    "initial_assets": {"status": "completed"},
                    "first_dashboard": {"status": "blocked"},
                    "preferences": {"status": "completed"},
                    "patrol_and_connect": {"status": "skipped"},
                },
            }
        })
        self.assertEqual(mature, "")
        # Genuine cold-start setup speaks human language (action + benefit) without leaking CLI commands.
        cold = _onboarding_banner({
            "onboarding": {
                "completed": 3,
                "next_step": "preferences",
                "next_action": "确认基准与风险偏好，运行 fin onboard complete preferences",
                "steps": {
                    "profile_and_sync": {"status": "completed"},
                    "accounts": {"status": "completed"},
                    "initial_assets": {"status": "completed"},
                    "first_dashboard": {"status": "completed"},
                    "preferences": {"status": "partial"},
                    "patrol_and_connect": {"status": "pending"},
                },
            }
        })
        self.assertIn("初始配置", cold)
        self.assertIn("解锁配置偏离提醒", cold)
        self.assertNotIn("fin ", cold)

    def test_weekly_stale_and_first_quotes_do_not_become_weekly_returns(self):
        self.broker()
        self.s.write("asset_snapshots", [snap(date=T0, type="cash", amount="100")])
        self.s.write("trades", [trade(), trade(id="order2", code="234567", broker_order_id="ref2")])
        self.s.write("price_quotes", [
            quote(as_of_date=T0, price="50"), quote(as_of_date="2024-03-01", price="15"),
            quote(as_of_date="2024-03-01", code="234567", price="12"),
            quote(price="14"), quote(code="234567", price="13"),
        ])
        pts = weekly_household_series(self.s, END, explain=True)["points"]
        self.assertEqual(pts[-3]["insight"]["stale"], 1)
        self.assertEqual(pts[-3]["insight"]["missing"], 1)
        reset = pts[-2]["insight"]
        self.assertEqual((reset["refreshed"], reset["firstPrice"]), (1, 1))
        self.assertEqual(reset["repricedPnlDelta"], -66)
        self.assertEqual(reset["realizedDelta"], 0)
        self.assertEqual(pts[-1]["wowPnlCny"], 0)
        self.assertEqual(pts[-1]["insight"]["refreshed"], 0)
        html = _weekly_trend(pts, 3)
        self.assertIn("近期 2 周", html)
        self.assertIn("报价 2024-01-10 → 2024-03-01", html)
        self.assertIn("首次报价 2024-03-01", html)
        self.assertIn("不能按单周盈亏解读", html)
        # Missing-quote weeks return None instead of fabricating a zero value or fake PnL jump.
        self.assertIsNone(pts[-3]["investPnlCny"])
        self.assertIsNone(pts[-3]["investTotalCny"])
        self.assertIsNone(pts[-2]["wowPnlCny"])

    def test_invariants_same_day_nav_append_only_holdings_and_no_zero_on_missing(self):
        self.broker()
        self.s.write("trades", [trade(quantity="100", price="10")])
        self.s.write("cashflows", [{"id": "CF-1", "date": T0, "settle_date": T0, "account_id": "A",
                                    "currency": "CNY", "type": "DEPOSIT", "code": "", "amount": "1500",
                                    "group_id": "", "verification_status": "verified_statement", "source": "s", "note": ""}])
        self.s.write("price_quotes", [
            quote(as_of_date=T0, price="10"),
            quote(as_of_date="2024-03-01", price="12"),
            quote(as_of_date="2024-03-08", price="15"),
        ])
        self.s.write("asset_snapshots", [
            snap(id="net1", date="2024-03-01", type="account_net", amount="1700"),
        ])
        # P0-1: Advancing `through` from 2024-03-10 to 2024-03-17 must NOT change 2024-03-10's net worth.
        p_t1 = weekly_household_series(self.s, "2024-03-10")["points"][-1]
        p_t2 = [p for p in weekly_household_series(self.s, "2024-03-17")["points"] if p["date"] == "2024-03-10"][0]
        self.assertEqual(p_t1["netWorthCny"], p_t2["netWorthCny"])
        self.assertEqual(p_t1["netWorthCny"], 2000.0)  # 500 cash + 100 * 15 MTM

        # P0-2: Append-only (id, as_of) wealth_holdings rows prevent future clear-outs from leaking into history.
        self.s.write("wealth_holdings", [
            {"id": "W-1", "account_id": "B", "sub_account": "基金", "name": "测试基", "category": "基金",
             "asset_class": "行业主题权益", "valuation_mode": "manual_value", "fund_code": "", "quote_code": "",
             "shares": "", "gold_grams": "", "cost_amount": "1000", "value_amount": "1200", "cum_pnl_amount": "200",
             "return_pct": "20", "currency": "CNY", "status": "在持", "as_of": "2024-03-01", "lookthrough_json": "{}", "note": ""},
            {"id": "W-1", "account_id": "B", "sub_account": "基金", "name": "测试基", "category": "基金",
             "asset_class": "行业主题权益", "valuation_mode": "manual_value", "fund_code": "", "quote_code": "",
             "shares": "", "gold_grams": "", "cost_amount": "1000", "value_amount": "0", "cum_pnl_amount": "200",
             "return_pct": "20", "currency": "CNY", "status": "已清仓", "as_of": "2024-03-10", "lookthrough_json": "{}", "note": ""},
        ])
        from open_wealth_os.wealth import products
        from open_wealth_os.market import MarketData
        mkt = MarketData(self.s.read("fx_rates"), self.s.read("price_quotes"))
        early = list(products(self.s, mkt, "2024-03-05"))
        late = list(products(self.s, mkt, "2024-03-10"))
        self.assertEqual(len(early), 1)
        self.assertEqual(float(early[0][1]["value_cny"]), 1200.0)
        self.assertEqual(len(late), 1)
        self.assertEqual(float(late[0][1]["value_cny"]), 0.0)

        # P1-1: list_gaps ignores future-created gaps (no negative age).
        from open_wealth_os.reconcile_gaps import list_gaps
        self.s.write("pending_reconciliations", [{
            "id": "REC-FUT", "created_at": "2024-03-20", "account_id": "A",
            "target": "未来缺口", "kind": "in_transit", "impact_cny": "100.00",
            "reason": "未来", "due_date": "2024-03-25", "status": "open", "resolved_at": "", "note": "",
        }])
        self.assertEqual(list_gaps(self.s, through="2024-03-10"), [])

        # P0-3: Annual chart renders "缺报价" instead of 0.0万 / -本金 when end_nav_cny is None.
        from open_wealth_os.dashboard_html import _performance_block
        fake_perf = {
            "years": [
                {"year": 2024, "period_label": "2024", "end_date": "2024-12-31",
                 "stock_net_inflow_cny": 100000.0, "fund_net_inflow_cny": 0.0,
                 "cum_stock_inflow_cny": 100000.0, "end_nav_cny": None, "dietz_return": None, "pnl_cny": None},
            ],
            "summaries": {"股票": {"data_status": "insufficient_data"}, "基金": {}, "全家庭合并": {"data_status": "insufficient_data"}},
            "benchmarks": {}, "attribution": {},
        }
        perf_html = _performance_block({"performance": fake_perf})
        self.assertIn("缺报价", perf_html)
        self.assertNotIn("-10.0万", perf_html)

    def test_weekly_sale_and_anomaly_remain_traceable(self):
        self.broker()
        self.s.write("asset_snapshots", [snap(date=T0, account_id="B", type="cash", amount="1")])
        self.s.write("trades", [
            trade(quantity="10000"), trade(id="sale", trade_date="2024-03-06", side="SELL",
                                            quantity="6000", price="9", broker_order_id="sale"),
        ])
        self.s.write("price_quotes", [quote(as_of_date="2024-03-01", price="10"), quote(price="10")])
        curve = weekly_household_series(self.s, END, explain=True)
        last = curve["latest"]
        self.assertTrue(last["anomaly"])
        self.assertEqual(last["wowNetWorthCny"], -60000)
        self.assertEqual(last["insight"]["realizedDelta"], -6000)
        self.assertTrue(last["insight"]["holdingsOnly"])
        markup = _weekly_trend(curve["points"], 1)
        self.assertIn("持仓 10,000 → 4,000", markup)
        self.assertIn("卖出后的现金可能未计入", markup)
        self.assertIn("异常波动", markup)
        self.assertIn('stroke="#ef4444"', markup)

    def test_workspace_precedence(self):
        with patch("pathlib.Path.cwd", return_value=self.root / "ledger"), patch("pathlib.Path.home", return_value=self.root):
            cfg = self.root / ".config/open-wealth-os/current"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(str(self.root.parent))
            self.assertEqual(resolve_workspace(), self.root)
            (self.root / ".wealth-os.json").unlink()
            self.assertEqual(resolve_workspace(), self.root.parent)
            cfg.unlink()
            self.assertEqual(resolve_workspace(), self.root)
            os.environ["WEALTH_OS_HOME"] = str(self.root.parent)
            self.assertEqual(resolve_workspace(), self.root.parent)
            self.assertEqual(resolve_workspace(self.root), self.root)

    def test_config_vault_and_legacy_headers(self):
        other = self.root.parent / "external"
        other.mkdir()
        os.environ["WEALTH_OS_VAULT"] = str(other)
        self.assertIsNone(Store(self.root).mirror_vault)
        self.assertEqual(Store(self.root, vault=other).mirror_vault, self.root / "vault")
        self.assertEqual(Store(self.root, vault=other / "missing").vault, self.root / "vault")
        self.config("household", defaults() | dict(obsidian_root="configured"))
        self.assertEqual(Store(self.root).vault, other)
        for table, extra in (("sources_manifest", ",account_id"), ("asset_snapshots", ",owner,market"), ("cashflows", ",market")):
            path = self.root / "ledger" / (table + ".csv")
            path.write_text(path.read_text().replace(extra, ""))
            self.assertEqual(self.s.read(table), [])
        old = self.root / "config/accounts.yaml"
        old.write_text("invalid")
        self.assertFalse(Store(self.root).accounts)
        old.with_suffix(".json").unlink()
        with self.assertRaisesRegex(FinanceError, "JSON"):
            Store(self.root)

    def test_journal_recovers_after_process_exit(self):
        self.s.write("cashflows", [flow()])
        (self.root / "ledger/trades.csv").unlink()
        program = """
from open_wealth_os.storage import Store
import os, sys
s = Store(sys.argv[1])
with s.transaction("cashflows","trades"):
    s.write("cashflows", [])
    s.write("trades", [])
    os._exit(33)
"""
        proc = subprocess.run([sys.executable, "-B", "-c", program, self.root], cwd=ROOT)
        self.assertEqual(proc.returncode, 33)
        self.assertTrue(self.s.journal.exists())
        recovered = Store(self.root)
        self.assertFalse(recovered.journal.exists())
        self.assertEqual(recovered.read("cashflows"), [flow()])
        self.assertFalse((self.root / "ledger/trades.csv").exists())

    def test_lock_and_exception_rollback(self):
        other = Store(self.root)
        with self.s.lock():
            with self.assertRaises(FinanceError), other.lock(timeout=0):
                pass
            with self.assertRaises(RuntimeError), self.s.transaction("cashflows", "trades"):
                self.s.write("cashflows", [flow()])
                raise RuntimeError()
            self.assertFalse(self.s.read("cashflows"))

    def test_two_accounts_reused_order(self):
        self.two()
        rows = [trade(id=k, account_id=k) for k in "AB"]
        combined, counts = reconcile(self.s, [], rows)
        self.assertEqual(counts["新增"], 2)
        self.assertEqual(reconcile(self.s, combined, rows)[1]["重复"], 2)
        self.s.write("trades", combined)
        self.s.write("price_quotes", [quote()])
        self.s.write("asset_snapshots", [snap(account_id=k, id=k, amount=n) for k,n in zip("AB", ["100","200"])])
        payload = self.payload()
        self.assertFalse(list(dashboard_differences(payload)))
        self.assertEqual(payload["ownerViews"]["all"]["netWorthCny"], 300)
        self.assertEqual(payload["ownerViews"]["south"]["stocksCny"], 24)
        self.assertEqual(payload["ownerViews"]["north"]["financialCny"], 100)
        self.cli("build")
        self.assertIn("owner-switch", (self.root / "reports/dashboard.html").read_text())

    def test_snapshot_override_three_members(self):
        self.config("household", defaults() | dict(members=MEMBERS + [dict(id="third", name="丙", role="child")]))
        self.config("accounts", {"A": dict(kind="household"), "B": dict(kind="bank", include_in_networth=False)})
        self.s.write("asset_snapshots", [snap(type="property", owner="third"), snap(account_id="B", id="b")])
        data = self.payload()
        self.assertEqual(data["ownerViews"]["third"]["netWorthCny"], 10000)
        self.assertEqual(data["ownerViews"]["all"]["netWorthCny"], 10000)
        self.assertFalse(list(dashboard_differences(data)))

    def test_same_broker_monthly_pdf(self):
        self.two()
        with self.assertRaises(FinanceError):
            statements.route_account(self.s, "futu")
        self.assertEqual(statements.route_account(self.s, "futu", evidence="acctB"), "B")
        file = self.root / "monthly_statement_202401_sample.pdf"
        doc = MagicMock(needs_pass=False)
        doc.__iter__.return_value = [MagicMock(get_text=lambda _: "证券月结单")]
        fake = types.SimpleNamespace(open=MagicMock())
        fake.open.return_value.__enter__.return_value = doc
        with patch.dict(sys.modules, {"fitz": fake}):
            file.write_bytes(b"sample")
            for k in "AB":
                self.assertEqual(statements.import_pdfs(self.s, file, account=k)["文件导入"], 1)
            file.write_bytes(b"new bytes, same month")
            self.assertEqual(statements.import_pdfs(self.s, file, account="A")["文件重复"], 1)
        self.assertEqual({r["account_id"] for r in self.s.read("sources_manifest")}, {"A", "B"})

    def test_snapshot_only(self):
        self.broker()
        self.s.write("asset_snapshots", [snap()])
        perf = annual_performance(*self.args())
        for key in ("股票", "全家庭合并"):
            data = perf["summaries"][key]
            self.assertEqual(data["end_nav_cny"], 10000)
            self.assertEqual(data["data_status"], "insufficient_data")
            self.assertTrue(data["reason"])
            self.assertIsNone(data["total_pnl_cny"])
            self.assertIsNone(data["xirr"])
        self.assertFalse(perf["benchmarks"])

    def test_missing_cost(self):
        self.broker()
        self.s.write("opening_balances", [opening("holding", "120", market="A股", code="123456", quantity="10")])
        self.s.write("price_quotes", [quote()])
        market = self.args()[-2]
        pos, _ = portfolio([], [], [], market, END, store=self.s)
        self.assertTrue(next(iter(pos.values())).missing_cost)
        self.assertEqual(position_rows(pos, market, END)[0]["浮动损益_CNY"], "-")
        self.assertIsNone(self.payload()["activeHoldings"][0]["unrealPct"])
        perf = annual_performance(*self.args())
        self.assertEqual(perf["summaries"]["股票"]["end_nav_cny"], 120)
        self.assertIsNone(perf["summaries"]["股票"]["xirr"])
        self.assertTrue(all(r["dietz_return"] is None for r in perf["years"]))

    def test_independent_epochs_and_pre_epoch_settlements(self):
        self.two()
        openings = [opening("cash", "999", date="2023-01-01", superseded_by="cash"),
                    opening("cash", "100"), opening("holding", "50", market="A股", code="123456",
                                                  quantity="5", total_cost="40"),
                    opening("cash", "130", id="other", account_id="B", date="2024-01-05")]
        trades = [trade(trade_date=T0, settle_date="2024-01-12"), trade(id="after"), trade(account_id="B", trade_date=T0)]
        flows = [flow(date=T0, settle_date="2024-01-12"), flow(id="valid")]
        splits = [dict(date=T0, type="SPLIT", ratio="10", market="A股", code="123456")]
        pos, cash = portfolio(trades, splits, flows, MarketData([], []), END, openings)
        p = pos["A", "A股", "123456", "CNY"]
        self.assertEqual((p.shares, p.cost, cash["A","CNY"], cash["B","CNY"]), (7,60,180,110))
        check = cash_conservation(trades, flows, [snap(type="cash", amount="180")], END, openings)
        self.assertEqual(check[0]["diff"], 0)

    def test_opening_flows_and_benchmark(self):
        self.broker()
        self.config("household", defaults() | dict(benchmarks=["CSI300"]))
        self.s.write("opening_balances", [opening("account_nav","10000"), opening("cash","10000")])
        self.s.write("cashflows", [flow(), flow(date=T0, id="historical")])
        self.s.write("asset_snapshots", [snap(amount="10200")])
        self.s.write("benchmark_quotes", [complete("benchmark_quotes", benchmark_id="CSI300", date=d, adj_close=p,
                                                      currency="CNY") for d,p in ((T0,"100"), (END,"110"))])
        perf = annual_performance(*self.args())
        data = perf["summaries"]["股票"]
        self.assertEqual(data["total_pnl_cny"], 100)
        self.assertEqual(data["cum_net_inflow_cny"], 10100)
        self.assertGreater(data["xirr"], 0)
        self.assertEqual(perf["benchmarks"]["CSI300"]["end_nav_cny"], 11110)
        self.assertEqual(len(self.s.read("cashflows")), 2)
        self.assertFalse(self.s.read("trades"))

    def test_short_history(self):
        self.broker()
        self.s.write("opening_balances", [opening("account_nav","10000")])
        self.s.write("cashflows", [flow(date="2024-01-15")])
        data = annual_performance(*self.args("2024-01-20"))["summaries"]["股票"]
        self.assertEqual(data["end_nav_cny"], 10100)
        self.assertIn("30", data["reason"])
        self.assertIsNone(data["xirr"])

    def test_modes_and_lookthrough(self):
        self.config("accounts", {"A": dict(kind="wealth")})
        rows = [dict(valuation_mode="unit_quote", gold_grams="2", quote_code="METAL"),
                dict(valuation_mode="snapshot_bridged", value_amount="200", lookthrough_json='{"现金货币":0.5,"宽基指数":0.5}'),
                dict(valuation_mode="manual_value", value_amount="300")]
        self.s.write("wealth_holdings", [complete("wealth_holdings", account_id="A", as_of=T0, name=str(i),
                                                   id=str(i), currency="CNY", **r) for i,r in enumerate(rows)])
        self.s.write("price_quotes", [quote(market="黄金", code="METAL", price="400")])
        self.s.write("fund_cashflows", [complete("fund_cashflows", id="f", date=END, account_id="A", product="1", amount_cny="20")])
        self.assertEqual(account_valuations(*self.args())["A"].effective_nav_cny, 1320)
        self.assertEqual(self.payload()["householdAllocTotalCny"], 1320)

    def test_legacy_read_and_migration(self):
        self.config("accounts", {"A": dict(kind="wealth")})
        self.config("cashflow_policy", dict(fund_portfolios=[dict(name="单元", account_id="A", value_cny="50")]))
        (self.root / "ledger/wealth_holdings.csv").unlink()
        self.assertEqual(self.s.read("wealth_holdings")[0]["value_amount"], "50")
        migrated = migrate_legacy_workspace(self.root)
        self.assertEqual(migrated.read("wealth_holdings")[0]["value_amount"], "50")
        self.assertNotIn("fund_portfolios", migrated.config("cashflow_policy"))

    def test_fx_never_defaults_to_one(self):
        self.broker()
        self.s.write("trades", [trade(currency="USD", market="美股", code="TEST")])
        self.s.write("asset_snapshots", [snap(currency="USD")])
        data = counterfactual_report(self.s, through=END)
        self.assertEqual(data["逐标的复盘"][0]["reason"], "缺汇率")
        review = cashflow_review(self.s, today=date.fromisoformat(END))
        self.assertIn("缺汇率", review["全景家庭财务与资金路由"]["路由依据"])
        self.assertIsNone(MarketData([], []).fx("USD", END))
        self.assertIsNone(MarketData([], []).fx("CNY", END, "EUR"))

    def test_fees_and_top_five(self):
        self.broker()
        self.assertTrue(_detect_behaviors([trade(fee="0.1")], [], END))
        self.assertFalse(_detect_behaviors([trade(fee="0.09")], [], END))
        self.s.write("trades", [trade(code=str(123450+i), quantity=str(i), id=str(i)) for i in range(1,8)])
        self.assertEqual(counterfactual_report(self.s, through=END)["复盘标的"], [str(123450+i) for i in range(7,2,-1)])

    def test_market_and_gate(self):
        self.broker()
        row = snap(type="holding", market="黄金", code="METAL", quantity="1")
        self.assertEqual(normalize_md_row(self.s, "asset_snapshots", row)["code"], "METAL")
        self.s.write("asset_snapshots", [row])
        self.assertIn(("黄金","METAL"), Entitlements(self.s).accounts)
        self.assertNotEqual(reconcile(self.s, [], [trade()])[0][0]["plan_id"], GATE_VIOLATION)
        self.s.settings["rigor_level"] = "strict"
        self.assertEqual(reconcile(self.s, [], [trade()])[0][0]["plan_id"], GATE_VIOLATION)

    def test_delivery_ack(self):
        for enabled, delivered in ((False,False),(True,False),(True,True)):
            with patch.object(notify, "build", return_value={}), patch.object(notify, "pulse", return_value={"触发信号":[{}]}) as pulse, \
                 patch.object(notify, "send_macos_notification", return_value=delivered), \
                 patch.object(notify, "send_email_alert", return_value={"sent":False}):
                notify.run_watch(self.s, today=date.fromisoformat(END), sync_mail=False, refresh_market=False, notify=enabled)
                self.assertEqual([c.kwargs["ack"] for c in pulse.call_args_list], [False,True] if delivered else [False])

    def test_cross_epoch_statement_replay(self):
        self.broker()
        self.s.write("opening_balances", [opening("cash","100"), opening("holding","50", market="A股",
                                                 quantity="5", unit_cost="10", code="123456")])
        file = self.root / "monthly_statement_202401_demo.pdf"
        file.write_bytes(b"monthly")
        doc = MagicMock(needs_pass=False)
        doc.__iter__.return_value = [MagicMock(get_text=lambda _: "证券月结单")]
        fake = types.SimpleNamespace(open=MagicMock())
        fake.open.return_value.__enter__.return_value = doc
        rows = [statements.layouts.TradeRecord("sample", "", "", "", d, d, "A股", "CNY", "买入", "123456",
                                                "样本", Decimal(1), Decimal(10), Decimal(10), Decimal(0), Decimal(-10),
                                                order_id=str(i)) for i,d in enumerate(("2024-01-05", T0, "2024-01-15"))]
        with patch.dict(sys.modules, {"fitz": fake}), patch.object(statements.layouts, "parse_futu_new_trades", return_value=rows):
            self.assertEqual(statements.import_pdfs(self.s, file)["新增"], 3)
        self.assertEqual(len(self.s.read("trades")), 3)
        positions, balances = portfolio(self.s.read("trades"), [], [], self.args()[-2], END, store=self.s)
        p = next(iter(positions.values()))
        self.assertEqual((p.shares, p.cost, balances["A","CNY"]), (6, 60, 90))
        self.assertEqual(Entitlements(self.s).shares("A股","123456","A",END,True)[0], 6)

    def test_snapshot_only_variants(self):
        self.broker()
        for row in (snap(type="cash"), snap(type="account_display"), snap(verification_status="provisional_manual")):
            self.s.write("asset_snapshots", [row])
            perf = annual_performance(*self.args())
            self.assertEqual(perf["summaries"]["股票"]["end_nav_cny"], 10000)
            self.assertIsNone(perf["summaries"]["股票"]["total_pnl_cny"])

    def test_two_fund_platforms(self):
        self.config("accounts", {k: dict(kind="fund_platform") for k in "AB"})
        self.s.write("asset_snapshots", [snap(account_id=k, id=k, date=T0) for k in "AB"])
        self.s.write("fund_cashflows", [complete("fund_cashflows", id="x", account_id="A", date=END, amount_cny="10")])
        values = account_valuations(*self.args())
        self.assertEqual(values["A"].effective_nav_cny, 10010)
        self.assertEqual(values["B"].effective_nav_cny, 10000)
        perf = annual_performance(*self.args())
        self.assertEqual(perf["summaries"]["基金"]["end_nav_cny"], 20010)
        self.assertIsNone(perf["summaries"]["基金"]["total_pnl_cny"])

    def test_unregistered_and_disabled_freshness(self):
        self.broker()
        self.config("household", defaults() | dict(enabled_modules={"portfolio":False, "networth":False}))
        self.s.write("asset_snapshots", [snap(account_id="X"), snap(id="a")])
        self.assertFalse(self.cli("freshness")["items"])

    def test_fresh_interpreter_with_parent_lock(self):
        with self.s.lock():
            self.assertFalse(cloud._build_windows_fresh_subprocess(self.s, "2024-W10", "2024-03"))
        self.assertTrue((self.root / "reports/dashboard.html").is_file())

    def test_legacy_settings_only(self):
        config = self.root / "config"
        (config / "household.json").unlink()
        (config / "settings.yaml").write_text('{"base_currency":"CNY"}')
        self.s.write("expenses", [complete("expenses", id="sample")])
        legacy = Store(self.root)
        self.assertTrue(legacy.settings["enabled_modules"]["expenses"])
        self.assertFalse(legacy.settings["git_sync"]["enabled"])

    def test_snapshot_owner_validation(self):
        self.broker()
        from open_wealth_os.sync import validate
        with self.assertRaises(FinanceError):
            validate(self.s, "asset_snapshots", snap(owner="unknown"))

    def test_opening_mmf(self):
        self.broker()
        rows = [opening("cash", "100"), opening("mmf", "800")]
        self.s.write("opening_balances", rows)
        self.assertEqual(account_valuations(*self.args())["A"].effective_nav_cny, 900)
        checks = cash_conservation([], [], [snap(type="cash",amount="100"), snap(id="m",type="mmf",amount="800")],
                                   END, store=self.s)
        self.assertEqual(checks[0]["diff"], 0)

    def test_pii_positive_control(self):
        self.assertTrue(list(matches("synthetic" + chr(64) + "example.invalid")))
        self.assertTrue(list(matches("/" + "home" + "/sample/file")))
        self.assertFalse(list(matches("ordinary ledger row")))

    def test_install_guides_use_only_the_exact_public_clone_command(self):
        for name, count in (("README.md", 1), ("skills/open-wealth-os/references/connect-cards.md", 2)):
            lines = [line for line in (ROOT / name).read_text().splitlines() if "git clone " in line]
            self.assertEqual(len(lines), count)
            for line in lines:
                self.assertTrue(public_install_line(Path(name), line))
                self.assertFalse(public_install_line(Path("other.md"), line))
                self.assertFalse(public_install_line(Path(name), line + " # extra"))
                self.assertFalse(public_install_line(Path(name), line.replace("github.com/", "github.com/x")))
                self.assertFalse(public_install_line(Path(name), line.replace("open-wealth-os.git", "private.git")))


if __name__ == "__main__":
    unittest.main()
