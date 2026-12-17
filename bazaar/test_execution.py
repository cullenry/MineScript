"""Tests for execution quality (bz/execution.py), its use in the engine, and the trader's queue / keep rules.
Run from bazaar/:  python -m unittest -v"""
import os
import tempfile
import unittest

from bz import data, engine, execution as X, trader as T
from test_bazaar_analyser import ctx_for, products

# A flip as the trader logs it: bid placed, outbid once (re-bid higher), claimed, listed, undercut (relisted lower),
# sold. Then a Flip Order flip (no "Claimed ... bought" line: the buy goes straight into an offer).
LOG = """\
2026-12-17 10:00:00 PLAN WIDGET n=100 cost=10,000 q=120.0; CRAFT GADGET n=1 cost=5 q=9.0
2026-12-17 10:00:05 Buy order: 100 Widget @ 100.0
2026-12-17 10:03:00 Cancelled BUY Widget @ 100.0
2026-12-17 10:03:10 Buy order: 100 Widget @ 101.0
2026-12-17 10:13:10 CHAT [Bazaar] Claimed 100x Widget worth 10,100 coins bought for 101.0 each!
2026-12-17 10:13:30 Sell offer: Widget @ 114.0
2026-12-17 10:20:00 Sell offer: Widget @ 112.0
2026-12-17 10:40:00 CHAT [Bazaar] Claimed 11,060 coins from selling 100x Widget at 112.0 each!
2026-12-17 11:00:00 Buy order: 10 Gizmo @ 50.0
2026-12-17 11:05:00 CHAT [Bazaar] Order Flipped! 10x Gizmo for 50 coins of total expected profit.
2026-12-17 11:05:00 Flipped 10 Gizmo @ 60.0
2026-12-17 11:30:00 CHAT [Bazaar] Claimed 592 coins from selling 10x Gizmo at 60.0 each!
"""
NAMES = {"WIDGET": "Widget", "GIZMO": "Gizmo", "GADGET": "Gadget"}


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.fills = X.parse(LOG.splitlines(), NAMES)
        self.w = next(f for f in self.fills if f.name == "Widget")
        self.g = next(f for f in self.fills if f.name == "Gizmo")

    def test_flip_lifecycle(self):
        w = self.w
        self.assertEqual((w.qty, w.buy, w.first_bid, w.first_list, w.sell), (100, 101.0, 100.0, 114.0, 112.0))
        self.assertAlmostEqual(w.chase, 0.01)                 # paid 101 after starting at 100
        self.assertAlmostEqual(w.slip, 112 / 114 - 1)         # sold 2 under the first list
        self.assertAlmostEqual(w.markout, 114 / 120 - 1)      # the plan counted on 120: the ask fell meanwhile
        self.assertAlmostEqual(w.rest_hours, 10 / 60)         # the bid rested 10 min before it filled
        self.assertAlmostEqual(w.hours, (26 + 50 / 60) / 60, places=4)     # claimed 10:13:10, sold 10:40:00
        self.assertEqual(w.relists, 2)

    def test_flip_order_path(self):
        g = self.g
        self.assertEqual((g.qty, g.buy, g.first_list, g.sell), (10, 50.0, 60.0, 60.0))
        self.assertIsNone(g.markout)                          # never planned with q=
        self.assertAlmostEqual(g.slip, 0.0)

    def test_unmatched_sales_are_ignored(self):
        fills = X.parse(["2026-12-17 10:00:00 CHAT [Bazaar] Claimed 100 coins from selling 1x Thing at 100.0 each!"])
        self.assertEqual(fills, [])                           # a crafted product: no buy lot of the same item


class ModelTest(unittest.TestCase):
    def fill(self, name, coins_m, chase=0.0, slip=0.0, markout=None):
        qty = coins_m * 1e6 / 100
        planned = None if markout is None else 100 / (1 + markout)
        return X.Fill(name, qty, 100 * (1 + chase), 100.0, 100.0, 100 * (1 + slip), planned, 0.1, 0.0, 1)

    def test_shrinks_toward_the_population(self):
        fills = [self.fill("Big", 200, chase=0.01), self.fill("Small", 1, chase=0.05)] + \
                [self.fill(f"Other{i}", 20, chase=0.0) for i in range(5)]
        m = X.ExecModel.from_fills(fills)
        pop = m.pop.chase
        self.assertAlmostEqual(m.buy_adj("Big"), (0.01 * 200 + pop * 20) / 220, places=3)   # lots of data: own
        self.assertLess(m.buy_adj("Small"), 0.01)             # 1m of fills at 5% is mostly noise
        self.assertAlmostEqual(m.buy_adj("Never"), pop)        # never traded: the population

    def test_only_costs_are_applied(self):
        m = X.ExecModel.from_fills([self.fill("A", 50, chase=-0.02, slip=0.03, markout=0.05)])
        self.assertEqual(m.buy_adj("A"), 0.0)                 # a lucky cheaper buy is not planned on
        self.assertEqual(m.sell_adj("A"), 0.0)                # nor a price that happened to rise
        m = X.ExecModel.from_fills([self.fill("A", 50, slip=-0.5, markout=-0.5)])
        self.assertEqual(m.sell_adj("A"), -X.MAX_ADJ)         # capped: a broken line can't wreck the plan

    def test_adjustments_by_product_id(self):
        m = X.ExecModel.from_fills(X.parse(LOG.splitlines(), NAMES))
        adj = m.adjustments(NAMES)
        self.assertIn("WIDGET", adj)
        self.assertIn("*", adj)
        self.assertNotIn("GADGET", adj)                       # never filled: uses "*"
        self.assertGreater(adj["WIDGET"][0], 0)
        self.assertLess(adj["WIDGET"][1], 0)

    def test_load_and_report(self):
        path = os.path.join(tempfile.mkdtemp(), "trader.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write(LOG)
        m = X.load(NAMES, path=path, max_age_s=0)
        self.assertEqual(len(m.fills), 2)
        text = X.report(m)
        self.assertIn("Widget", text)
        self.assertIn("Adverse selection", text)
        self.assertEqual(X.load(path=os.path.join(tempfile.mkdtemp(), "none.log")).fills, [])


class EngineCostTest(unittest.TestCase):
    def test_costs_lower_profit_but_not_the_order_prices(self):
        ps = products(X=(1000.0, 1100.0, 700_000, 700_000))
        o = engine.Opportunity("flip", "X", 1, (("X", 1),), "order", "offer")
        plain = engine.size(o, ctx_for(ps, crowd=1e12, max_week_frac=1.0), capital_cap=1_000_000)
        c = ctx_for(ps, crowd=1e12, max_week_frac=1.0)
        c.settings.execution = {"X": (0.01, -0.02)}
        p = engine.size(o, c, capital_cap=1_000_000)
        self.assertAlmostEqual(p.buy_prices["X"], 1000.1)     # still where the order goes
        self.assertAlmostEqual(p.sell_price, 1099.9)
        self.assertAlmostEqual(p.exp_sell, 1099.9 * 0.98)
        self.assertAlmostEqual(p.cost / p.n, 1000.1 * 1.01)
        self.assertAlmostEqual(p.profit, p.n * (1099.9 * 0.98 * 0.9875 - 1000.1 * 1.01))
        self.assertLess(p.profit / p.cost, plain.profit / plain.cost)

    def test_population_default_applies_to_unseen_items(self):
        ps = products(X=(1000.0, 1100.0, 700_000, 700_000))
        o = engine.Opportunity("flip", "X", 1, (("X", 1),), "order", "offer")
        c = ctx_for(ps, crowd=1e12, max_week_frac=1.0)
        c.settings.execution = {"*": (0.0, -0.05)}
        self.assertAlmostEqual(engine.size(o, c, capital_cap=1e6).exp_sell, 1099.9 * 0.95)

    def test_costs_can_kill_a_thin_flip(self):
        ps = products(X=(1000.0, 1016.0, 700_000, 700_000))  # ~0.3% after tax
        o = engine.Opportunity("flip", "X", 1, (("X", 1),), "order", "offer")
        c = ctx_for(ps, crowd=1e12, max_week_frac=1.0)
        self.assertGreater(engine.size(o, c, capital_cap=1e6).profit, 0)
        c.settings.execution = {"X": (0.003, -0.003)}
        p = engine.size(o, c, capital_cap=1e6)
        self.assertTrue(p is None or p.profit < 0)


def book(bids=(), asks=(), sold_week=10_080, bought_week=10_080):
    """bids/asks: ((price, amount), ...) best first. Flow 10,080/week = 1 unit a minute."""
    lv = lambda xs: [{"amount": a, "pricePerUnit": p, "orders": 1} for p, a in xs]
    return data.parse_bazaar({"success": True, "products": {"X": {
        "sell_summary": lv(bids), "buy_summary": lv(asks),
        "quick_status": {"sellOrders": 1, "buyOrders": 1, "sellMovingWeek": sold_week,
                         "buyMovingWeek": bought_week}}}})["X"]


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.led = T.Ledger(os.path.join(tempfile.mkdtemp(), "s.json"))
        self.ts = T.TraderSettings()

    def test_queue_minutes(self):
        p = book(bids=((101.0, 3), (100.5, 2), (100.0, 50)), asks=((110.0, 5), (111.0, 7), (112.0, 1)))
        self.assertAlmostEqual(T.queue_minutes(p.bids, 100.0, "BUY", p.sold_week), 5.0)    # 5 units at 1/min
        self.assertAlmostEqual(T.queue_minutes(p.asks, 112.0, "SELL", p.bought_week), 12.0)
        self.assertEqual(T.queue_minutes(p.bids, 101.0, "BUY", p.sold_week), 0.0)          # we're on top
        self.assertIsNone(T.queue_minutes([], 1.0, "BUY", 100))
        self.assertIsNone(T.queue_minutes(p.bids, 1.0, "BUY", 0))

    def test_small_queue_ahead_waits_instead_of_relisting(self):
        p = book(bids=((101.0, 3), (100.0, 50)), asks=((120.0, 100),))
        o = T.OrderInfo(0, "BUY", "X", 50, 0, 100.0, False)
        wait = T.queue_minutes(p.bids, 100.0, "BUY", p.sold_week)
        d = T.decide_buy(o, p, 0.0125, self.led, "X", self.ts, wait_min=wait)
        self.assertEqual(d.action, "keep")
        self.assertIn("fill in ~3.0 min", d.reason)
        d = T.decide_buy(o, p, 0.0125, self.led, "X", self.ts, wait_min=30.0)              # a big order ahead
        self.assertEqual(d.action, "relist")

    def test_sell_queue(self):
        self.led.bought("X", 100, 100.0)
        p = book(bids=((90.0, 10),), asks=((110.0, 2), (115.0, 100)))
        o = T.OrderInfo(0, "SELL", "X", 100, 0, 115.0, False)
        d = T.decide_sell(o, p, 0.0125, self.led, "X", self.ts,
                          wait_min=T.queue_minutes(p.asks, 115.0, "SELL", p.bought_week))
        self.assertEqual(d.action, "keep")                    # 2 units ahead: ~2 min
        d = T.decide_sell(o, p, 0.0125, self.led, "X", self.ts, wait_min=60.0)
        self.assertEqual(d.action, "relist")

    def test_top_bid_is_dropped_before_the_margin_hits_zero(self):
        o = T.OrderInfo(0, "BUY", "X", 100, 0, 100.0, False)
        # top bid 100, best offer 102: (101.9 * 0.9875 - 100) / 100 = 0.63% < 1% (half of min_margin)
        d = T.decide_buy(o, book(bids=((100.0, 100),), asks=((102.0, 100),)), 0.0125, self.led, "X", self.ts)
        self.assertEqual(d.action, "cancel")
        d = T.decide_buy(o, book(bids=((100.0, 100),), asks=((103.0, 100),)), 0.0125, self.led, "X", self.ts)
        self.assertEqual(d.action, "keep")                    # 1.6%: still worth holding

    def test_outbid_with_no_margin_left_cancels_even_with_a_short_queue(self):
        o = T.OrderInfo(0, "BUY", "X", 100, 0, 100.0, False)
        p = book(bids=((100.5, 1), (100.0, 100)), asks=((101.0, 100),))
        self.assertEqual(T.decide_buy(o, p, 0.0125, self.led, "X", self.ts, wait_min=1.0).action, "cancel")


if __name__ == "__main__":
    unittest.main()
