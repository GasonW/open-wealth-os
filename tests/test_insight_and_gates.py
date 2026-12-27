"""Regression tests for insight probes, evidence gates, cross-check enums, and zero-disk ephemeral mode."""
import contextlib
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from open_wealth_os import cli
from open_wealth_os.storage import Store, complete

TODAY = str(date.today())
START = str(date.today() - timedelta(days=60))
EARLY = str(date.today() - timedelta(days=90))
MID = str(date.today() - timedelta(days=30))
VERIFIED = "verified_screenshot"


def snap(account, amount, kind="account_net", day=TODAY, **fields):
    return dict(account_id=account, amount=amount, type=kind, currency="CNY", date=day,
                verification_status=VERIFIED, source="synthetic") | fields


def trade_row(day=TODAY, **fields):
    return dict(account_id="a", trade_date=day, code="600123", market="A股", quantity="10",
                side="BUY", price="10", fee="0.5", currency="CNY", broker_order_id="") | fields


class InsightAndGatesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "local"
        env = patch.dict(os.environ, HOME=str(self.home), WEALTH_OS_HOME="", WEALTH_OS_VAULT="",
                         WEALTH_OS_NO_PUSH="")
        env.start()
        self.addCleanup(env.stop)
        self.run_cli("init", self.root)

    def run_cli(self, *args, data=None, root=None, code=0, with_workspace=True):
        argv = ["fin"]
        if with_workspace:
            argv += ["--workspace", str(root or self.root)]
        argv += list(map(str, args))
        out, err = io.StringIO(), io.StringIO()
        stdin_text = "" if data is None else json.dumps(data)
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(stdin_text)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = cli.main()
        self.assertEqual(result, code, (args, out.getvalue(), err.getvalue()))
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def account(self, key="a", kind="brokerage", *args):
        return self.run_cli("account", "add", key, "--kind", kind, *args)

    def test_01_fee_composition_small_vs_main(self):
        self.account()
        trades = [
            trade_row(EARLY, quantity="10", price="10", fee="1", broker_order_id="o1"),
            trade_row(EARLY, quantity="100", price="10", fee="4", broker_order_id="o2"),
            trade_row(START, quantity="100", price="10", fee="4", broker_order_id="o3"),
            trade_row(MID, quantity="100", price="10", fee="4", broker_order_id="o4"),
            trade_row(TODAY, quantity="100", price="10", fee="4", broker_order_id="o5"),
        ]
        batch = self.run_cli("stage", "create", data={"trades": trades})
        fb = batch["feedback"]
        self.assertEqual(fb["primary"]["fact"]["rule"], "order_cost_share.v1")
        self.assertEqual(fb["primary"]["fact"]["values"]["total_fees"], "17.00")
        self.assertEqual(fb["primary"]["fact"]["values"]["flagged_fees"], "1.00")
        self.assertEqual(fb["primary"]["fact"]["values"]["other_fees"], "16.00")
        self.assertIn("annual_saving", fb["blocked_claims"])
        self.assertEqual(fb["user_request"]["kind"], "confirm_commit")
        self.run_cli("stage", "commit", batch["batch_id"])
        fric = self.run_cli("diagnose")["dimensions"]["friction"]["value"]
        self.assertEqual(fric["total_explicit_fees_cny"], 17.0)
        self.assertEqual(fric["high_fee_cost_cny"], 1.0)
        self.assertEqual(fric["other_fee_cost_cny"], 16.0)

    def test_02_micro_order_disproportionate_share(self):
        trades = [trade_row(START, quantity="5", price="10", fee="1", broker_order_id=f"s{i}") for i in range(11)]
        trades += [trade_row(MID, quantity="100", price="10", fee="4", broker_order_id=f"b{i}") for i in range(4)]
        res = self.run_cli("insight", "--stdin", "--ephemeral", data={"trades": trades}, with_workspace=False)
        fb = res["feedback"]
        vals = fb["primary"]["fact"]["values"]
        self.assertEqual(vals["total_fees"], "27.00")
        self.assertEqual(vals["flagged_count"], 11)
        self.assertEqual(vals["flagged_fees"], "11.00")
        self.assertEqual(vals["flagged_turnover_share"], "12.09%")
        self.assertEqual(vals["flagged_fee_share"], "40.74%")
        self.assertEqual(vals["other_fees"], "16.00")
        self.assertIn("annual_saving", fb["blocked_claims"])
        self.assertIn("automatic_investment_intent", fb["blocked_claims"])

    def test_03_pre_opening_trades_analyzed_without_polluting_balances(self):
        self.account()
        opening = dict(account_id="a", date=TODAY, kind="account_nav", opening_value="1000", currency="CNY")
        b0 = self.run_cli("stage", "create", data={"opening_balances": [opening]})
        self.run_cli("stage", "commit", b0["batch_id"])
        hist = [trade_row(START, quantity="10", price="10", fee="1", broker_order_id=f"h{i}") for i in range(4)]
        b1 = self.run_cli("stage", "create", data={"trades": hist})
        self.assertFalse(b1["valid"])
        self.assertEqual([i["code"] for i in b1["issues"]], ["PRE_OPENING_OVERLAP"] * 4)
        fb = b1["feedback"]
        self.assertEqual(fb["scope"]["pre_opening_historical_rows"], 4)
        self.assertEqual(fb["primary"]["fact"]["values"]["total_fees"], "4.00")
        ins = self.run_cli("insight", "--batch", b1["batch_id"])
        self.assertEqual(ins["feedback"]["primary"]["fact"]["values"]["total_fees"], "4.00")
        self.assertFalse(Store(self.root).read("trades"))

    def test_04_cross_account_rank_reversal(self):
        self.account("a")
        self.account("b")
        snaps = [
            snap("a", 600, "holding", market="A股", code="600111", quantity=60),
            snap("a", 400, "holding", market="A股", code="600222", quantity=40),
            snap("b", 600, "holding", market="A股", code="600333", quantity=60),
            snap("b", 400, "holding", market="A股", code="600222", quantity=40),
        ]
        batch = self.run_cli("stage", "create", data={"asset_snapshots": snaps})
        fb = batch["feedback"]
        self.assertEqual(fb["primary"]["fact"]["rule"], "cross_account_overlap.v1")
        vals = fb["primary"]["fact"]["values"]
        self.assertEqual(vals["security"], "A股:600222")
        self.assertTrue(vals["rank_reversal"])
        self.assertEqual(vals["merged_rank"], 1)
        self.assertEqual(vals["merged_pct_in_scope"], "40.00%")
        self.assertIn("household_limit_breach", fb["blocked_claims"])

    def test_05_unverified_zero_cashflows_and_retract_on_deposit(self):
        self.account()
        b0 = self.run_cli("stage", "create", data={
            "opening_balances": [dict(account_id="a", currency="CNY", kind="account_nav", opening_value=1000, date=START)],
            "asset_snapshots": [snap("a", 1050)],
        })
        self.run_cli("stage", "commit", b0["batch_id"])
        perf_before = self.run_cli("performance")["summaries"]["全家庭合并"]
        self.assertEqual(perf_before["data_status"], "estimated")
        self.assertEqual(perf_before["flow_coverage"], "unverified_zero")
        b1 = self.run_cli("stage", "create", data={
            "cashflows": [dict(account_id="a", currency="CNY", date=MID, type="DEPOSIT", amount=50)],
        })
        committed = self.run_cli("stage", "commit", b1["batch_id"])
        self.assertTrue(committed["feedback"]["delta"]["retracts"])
        perf_after = self.run_cli("performance")["summaries"]["全家庭合并"]
        self.assertEqual(perf_after["flow_coverage"], "observed")
        self.assertAlmostEqual(perf_after["total_pnl_cny"], 0.0, places=2)

    def test_06_pure_cny_residual_not_fx_and_foreign_fx_bridge(self):
        # Pure CNY account with unexplained gap: FX translation must be 0.0
        self.account("a")
        b0 = self.run_cli("stage", "create", data={
            "opening_balances": [dict(account_id="a", currency="CNY", kind="account_nav", opening_value=1000, date=START)],
            "asset_snapshots": [snap("a", 1050)],
        })
        self.run_cli("stage", "commit", b0["batch_id"])
        buckets = self.run_cli("performance")["attribution"]["pnl_buckets"]
        self.assertEqual(buckets["汇率折算影响_CNY"], 0.0)
        self.assertEqual(buckets["未解释残差_CNY"], 50.0)

        # Foreign USD account: 1000 -> 1010, FX 7.0 -> 6.9 => local +69, FX -100, total -31
        res = self.run_cli("insight", "--stdin", "--ephemeral", data={
            "opening_balances": [dict(account_id="u", currency="USD", kind="account_nav", opening_value="1000", date=START)],
            "asset_snapshots": [dict(account_id="u", currency="USD", type="account_net", amount="1010", date=TODAY)],
            "fx_rates": [
                dict(date=START, currency="USD", base_currency="CNY", rate="7.0"),
                dict(date=TODAY, currency="USD", base_currency="CNY", rate="6.9"),
            ],
        }, with_workspace=False)
        vals = res["feedback"]["primary"]["fact"]["values"]
        self.assertEqual(vals["local_pnl_at_end_fx_cny"], "69.00")
        self.assertEqual(vals["fx_translation_cny"], "-100.00")
        self.assertEqual(vals["total_pnl_cny"], "-31.00")
        self.assertIn("realized_fx_loss_claim", res["feedback"]["blocked_claims"])

    def test_07_counterfactual_budget_infeasible_suppressed(self):
        self.account()
        trades = [
            trade_row(EARLY, side="BUY", quantity="100", price="10", fee="0", broker_order_id="c1"),
            trade_row(START, side="SELL", quantity="100", price="11", fee="0", broker_order_id="c2"),
            trade_row(MID, side="BUY", quantity="100", price="10", fee="0", broker_order_id="c3"),
        ]
        b = self.run_cli("stage", "create", data={"trades": trades})
        self.run_cli("stage", "commit", b["batch_id"])
        Store(self.root).write("price_quotes", [complete("price_quotes", market="A股", code="600123",
                                                        currency="CNY", as_of_date=TODAY, price="11")])
        rep = self.run_cli("counterfactual")
        item = rep["逐标的复盘"][0]["反事实_全部买单只买不卖"]
        self.assertFalse(item["budget_feasible"])
        self.assertEqual(item["额外所需本金_CNY"], "1000.00")
        self.assertIsNone(item["卖出行为净影响_CNY"])
        self.assertFalse(rep["汇总对比"]["budget_feasible"])
        self.assertIsNone(rep["汇总对比"]["历史卖出与波段净影响_CNY"])
        self.assertNotIn("恐慌", json.dumps(rep, ensure_ascii=False))

    def test_08_missing_vs_zero_fees_coverage(self):
        trades = [
            trade_row(START, fee="", broker_order_id="m1"),
            trade_row(MID, fee="0", broker_order_id="m2"),
            trade_row(TODAY, quantity="100", price="10", fee="1", broker_order_id="m3"),
        ]
        res = self.run_cli("insight", "--stdin", "--ephemeral", data={"trades": trades}, with_workspace=False)
        cov = res["feedback"]["primary"]["fact"]["coverage"]
        self.assertEqual((cov["known_fees"], cov["zero_fees"], cov["missing_fees"]), (2, 1, 1))
        self.assertIn("all_zero_high_fee_claim", res["feedback"]["blocked_claims"])

    def test_09_compact_context_exposes_reason_and_note_state(self):
        self.account()
        b = self.run_cli("stage", "create", data={"trades": [trade_row(START, reason="估值低于中枢，计划持有三年")]})
        self.run_cli("stage", "commit", b["batch_id"])
        ctx = self.run_cli("context", "--ticker", "600123")
        self.assertIn("reason", ctx["成交字段"])
        self.assertIn("note_state", ctx["成交字段"])
        row = ctx["最近成交"][0]
        self.assertEqual(row[-2], "估值低于中枢，计划持有三年")
        self.assertEqual(row[-1], "recorded_on_trade")

    def test_10_cross_check_enum_statuses(self):
        self.account("a")
        self.account("b")
        # 1. not_checked
        b_nc = self.run_cli("stage", "create", data={"asset_snapshots": [snap("a", 500, "cash")]})
        self.assertEqual(b_nc["check_summary"]["status"], "not_checked")
        # 2. total_only
        b_to = self.run_cli("stage", "create", data={
            "asset_snapshots": [snap("a", 1000, "account_net")],
            "expected_account_totals": [dict(account_id="a", currency="CNY", total_nav="1000")],
        })
        self.assertEqual(b_to["checks"][0]["status"], "total_only")
        self.assertEqual(b_to["check_summary"]["status"], "total_only")
        # 3. incompatible_scope (two different dates summed against one total)
        b_inc = self.run_cli("stage", "create", data={
            "asset_snapshots": [snap("a", 400, "cash", day=START), snap("a", 600, "cash", day=TODAY)],
            "expected_account_totals": [dict(account_id="a", currency="CNY", total_nav="1000")],
        })
        self.assertFalse(b_inc["valid"])
        self.assertEqual(b_inc["checks"][0]["status"], "incompatible_scope")
        self.assertEqual(b_inc["issues"][0]["code"], "INCOMPATIBLE_SCOPE")
        # 4. within_tolerance
        b_tol = self.run_cli("stage", "create", data={
            "asset_snapshots": [snap("a", 400, "cash"), snap("a", 600, "holding", market="A股", code="600123", quantity=60)],
            "expected_account_totals": [dict(account_id="a", currency="CNY", total_nav="1000.01")],
        })
        self.assertTrue(b_tol["valid"])
        self.assertEqual(b_tol["checks"][0]["status"], "within_tolerance")
        # 5. partial
        b_par = self.run_cli("stage", "create", data={
            "asset_snapshots": [snap("a", 500, "cash"), snap("b", 300, "cash")],
            "expected_account_totals": [dict(account_id="a", currency="CNY", total_nav="500")],
        })
        self.assertEqual(b_par["check_summary"]["status"], "partial")

    def test_11_drawdown_recovery_and_basis_conflict(self):
        self.account("f", "fund_platform")
        # Consistent -40% loss -> +66.67% recovery
        b_ok = self.run_cli("stage", "create", data={"wealth_holdings": [dict(
            account_id="f", name="稳健混合基金", valuation_mode="manual_value", as_of=TODAY,
            currency="CNY", cost_amount="1000", value_amount="600", return_pct="-40",
        )]})
        self.assertEqual(b_ok["warnings"], [])
        vals = b_ok["feedback"]["primary"]["fact"]["values"]
        self.assertEqual(vals["required_gain_pct"], "66.67%")
        # Conflicting return_pct (-10 vs implied -40)
        b_bad = self.run_cli("stage", "create", data={"wealth_holdings": [dict(
            account_id="f", name="稳健混合基金", valuation_mode="manual_value", as_of=TODAY,
            currency="CNY", cost_amount="1000", value_amount="600", return_pct="-10",
        )]})
        self.assertEqual(b_bad["warnings"][0]["code"], "COST_RETURN_MISMATCH")
        self.assertIn("breakeven_gain_pct", b_bad["feedback"]["blocked_claims"])

    def test_12_instrument_classification_lead(self):
        res = self.run_cli("insight", "--stdin", "--ephemeral", data={"wealth_holdings": [dict(
            account_id="f", name="示例金银珠宝混合A", valuation_mode="manual_value", as_of=TODAY,
            currency="CNY", value_amount="20000",
        )]}, with_workspace=False)
        fb = res["feedback"]
        self.assertEqual(fb["primary"]["fact"]["rule"], "instrument_classification_lead.v1")
        self.assertIn("underlying_composition_fact", fb["blocked_claims"])

    def test_13_strict_gate_start_date_and_empty_default_allocation(self):
        cfg = self.run_cli("config", "show")
        self.assertEqual(cfg["target_allocation"], {})
        self.account("a")
        self.run_cli("config", "set-profile", "--rigor-level", "strict")
        self.assertEqual(Store(self.root).settings["system_gate_start_date"], TODAY)
        # Historical trade earlier than strict enablement date must NOT trigger gate violation
        b = self.run_cli("stage", "create", data={"trades": [trade_row(START)]})
        self.assertTrue(b["valid"], b)
        self.assertNotEqual(b["records"]["trades"][0]["plan_id"], "UNPLANNED-GATE-VIOLATION")

    def test_14_ephemeral_creates_zero_disk_files(self):
        fresh_home = self.home / "clean_home"
        fresh_home.mkdir()
        with patch.dict(os.environ, HOME=str(fresh_home), WEALTH_OS_HOME="", WEALTH_OS_VAULT=""):
            res = self.run_cli("insight", "--stdin", "--ephemeral", data={
                "trades": [trade_row(START, fee="1")],
            }, with_workspace=False)
        self.assertEqual(res["feedback"]["write_status"], "ephemeral")
        self.assertEqual(list(fresh_home.iterdir()), [])
