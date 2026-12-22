import json
import os
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from decimal import Decimal as D
from paper_desk.desk import Candidate, Desk, Journal, Policy, cost, fee, SEATS
from paper_desk.exits import tiered_plan

T = "2030-01-01T12:00:00+00:00"
Q = "2030-01-01T12:00:02+00:00"
END = "2030-01-01T14:00:00+00:00"

def candidate(**overrides):
    x = dict(idea_id="example-1", ticker="KXEXAMPLE-1", side="yes", timestamp=T,
             quote_timestamp=T, resolution=END, expiry="2030-01-01T13:00:00+00:00",
             bid=30, ask=31, ask_depth=10, limit=30, count=2,
             probability=".75", model_error_cents="2", source="synthetic fixture",
             settlement_rule="synthetic resolution", model="synthetic test forecast",
             post_only=True, base_rate="synthetic", trade_plan="simulation")
    x.update(overrides)
    return Candidate.load(x)

def quote(c, ts=Q, **overrides):
    d = dict(timestamp=ts, ticker=c.ticker, side=c.side, bid=29, ask=30, ask_depth=10)
    d.update(overrides)
    return d

class DeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "journal.jsonl"
        self.d = Desk(Journal(self.path), Policy.load({}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_seat_order_and_no_instant_fill(self):
        a = self.d.evaluate(candidate())
        self.assertTrue(a["approved"])
        self.assertEqual([v["seat"] for v in a["seat_trail"]], ["SCOUT","FILTER","MEMORY","RISK"])
        self.assertEqual("3/3", a["tally"])
        self.assertEqual(self.d.orders["example-1"]["status"], "resting")
        self.d.quote(quote(candidate(), ts=T))
        self.assertEqual(self.d.orders["example-1"]["status"], "resting")
        self.d.quote(quote(candidate()))
        self.assertEqual(self.d.orders["example-1"]["status"], "filled")

    def test_duplicate_and_no_averaging_down(self):
        self.d.evaluate(candidate())
        self.assertEqual(self.d.evaluate(candidate())["event"], "DUPLICATE")
        self.assertFalse(self.d.evaluate(candidate(idea_id="different", side="no"))["approved"])

    def test_stale_quote(self):
        self.assertFalse(self.d.evaluate(candidate(quote_timestamp="2030-01-01T11:50:00+00:00"))["approved"])

    def test_future_quote(self):
        self.assertFalse(self.d.evaluate(candidate(quote_timestamp=Q))["approved"])

    def test_cost_hurdle(self):
        self.assertFalse(self.d.evaluate(candidate(probability=".31"))["approved"])

    def test_market_mid_rejected(self):
        self.assertFalse(self.d.evaluate(candidate(model="market_mid"))["approved"])

    def test_risk_cuts_not_increases(self):
        a = self.d.evaluate(candidate(count=10))
        self.assertTrue(a["approved"])
        o = self.d.orders["example-1"]
        self.assertLess(o["count"], 10)
        self.assertLessEqual(D(str(o["reserved"])), self.d.policy.per_idea)

    def test_no_headroom(self):
        self.d.policy = Policy.load({"per_idea":".1"})
        self.assertFalse(self.d.evaluate(candidate())["approved"])

    def test_weather_bucket(self):
        self.d.policy = Policy.load({"weather":".7"})
        a = self.d.evaluate(candidate(ticker="KXHIGH-TEST1"))
        self.assertTrue(a["approved"])
        self.assertFalse(self.d.evaluate(candidate(ticker="KXHIGH-TEST2",idea_id="other"))["approved"])
        self.assertTrue(self.d.evaluate(candidate(ticker="KXEXAMPLE-2",idea_id="nonweather"))["approved"])

    def test_memory_block(self):
        self.d.lessons = [{"status":"ACTIVE","ticker_prefix":"KXEXAMPLE","max_entry_cents":40}]
        self.assertFalse(self.d.evaluate(candidate())["approved"])

    def test_unparsed_lesson_fails_closed(self):
        self.d.lessons = [{"status":"ACTIVE"}]
        self.assertFalse(self.d.evaluate(candidate())["approved"])

    def test_borderline_requires_approval_and_half_cut(self):
        a = self.d.evaluate(candidate(filter_review="BORDERLINE"))
        self.assertFalse(a["approved"])
        a = self.d.evaluate(candidate(idea_id="second",filter_review="BORDERLINE",approve_borderline_cut=True))
        self.assertTrue(a["approved"])
        self.assertEqual(a["tally"], "2/3-cut")
        self.assertEqual(self.d.orders["second"]["count"], 1)

    def test_two_borderline_blocks(self):
        a = self.d.evaluate(candidate(filter_review="BORDERLINE",memory_review="BORDERLINE",approve_borderline_cut=True))
        self.assertFalse(a["approved"])

    def test_hard_block_cannot_be_overridden(self):
        a = self.d.evaluate(candidate(filter_review="HARD_BLOCK",approve_borderline_cut=True))
        self.assertFalse(a["approved"])

    def test_expiry_releases_exposure(self):
        self.d.evaluate(candidate())
        self.d.quote(quote(candidate(),ts="2030-01-01T13:01:00+00:00"))
        self.assertEqual(self.d.orders["example-1"]["status"], "expired")
        self.assertEqual(self.d.exposure(),D(0))

    def test_settlement_and_restore(self):
        c = candidate()
        self.d.evaluate(c)
        self.d.quote(quote(c))
        self.d.settle(dict(timestamp=END,ticker=c.ticker,winning_side="yes"))
        self.assertEqual(self.d.report()["closed"],1)
        self.assertEqual(D(self.d.report()["net_pnl"]),D(2)-cost(30,2))
        r = Desk(Journal(self.path),Policy.load({}))
        self.assertEqual(r.report(),self.d.report())

    def test_loss_stop(self):
        self.d.policy = Policy.load({"daily_loss":".25"})
        c = candidate()
        self.d.evaluate(c)
        self.d.quote(quote(c))
        self.d.settle(dict(timestamp=END,ticker=c.ticker,winning_side="no"))
        later = candidate(idea_id="later",ticker="KXOTHER", timestamp=END, quote_timestamp=END,
                           expiry="2030-01-01T15:00:00+00:00",resolution="2030-01-01T16:00:00+00:00")
        self.assertFalse(self.d.evaluate(later)["approved"])

    def test_post_only_cross_blocked(self):
        self.assertFalse(self.d.evaluate(candidate(limit=31))["approved"])

    def test_no_negative_count_or_probability(self):
        with self.assertRaises(ValueError): candidate(count=0)
        with self.assertRaises(ValueError): candidate(probability="nan")

    def test_tiered_plan(self):
        p = tiered_plan(40,4,70)
        self.assertEqual((p["tier1_count"],p["tier1_target_cents"],p["runner_count"],p["runner_floor_cents"]),(2,70,2,55))

if __name__ == "__main__":
    unittest.main()
