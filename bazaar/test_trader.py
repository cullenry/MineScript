"""Unit tests for the auto-trader brain (bz/trader.py). Run from bazaar/:  python -m unittest -v"""
import os
import tempfile
import unittest

from bz import data, trader as T


def product(bid, ask):
    return data.parse_bazaar({"success": True, "products": {"X": {
        "sell_summary": [{"amount": 100, "pricePerUnit": bid, "orders": 1}],
        "buy_summary": [{"amount": 100, "pricePerUnit": ask, "orders": 1}],
        "quick_status": {"sellOrders": 1, "buyOrders": 1, "sellMovingWeek": 1000, "buyMovingWeek": 1000}}}})["X"]


class ParseTest(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(T.parse_num("1,234.5 coins"), 1234.5)
        self.assertEqual(T.parse_num("64x"), 64)
        self.assertEqual(T.parse_num("12.3k"), 12300)
        self.assertIsNone(T.parse_num("none"))

    def test_order(self):
        o = T.parse_order(10, "BUY Enchanted Coal", ["Worth 12k coins", "Order amount: 64x", "Filled: 32/64 50%",
                                                    "Price per unit: 186.1 coins", "You have 32 items to claim!"])
        self.assertEqual((o.side, o.name, o.amount, o.filled, o.price, o.to_claim), ("BUY", "Enchanted Coal", 64, 32, 186.1, True))
        self.assertEqual(o.remaining, 32)
        self.assertIsNone(T.parse_order(1, "Go Back", []))
        self.assertIsNone(T.parse_order(47, "Sell Inventory Now", []))

    def test_chat(self):
        e = T.parse_chat("§6[Bazaar] §7Claimed §a64x Enchanted Coal §7worth §611,910.4 coins §7bought for 186.1 each!")
        self.assertEqual((e.kind, e.qty, e.name, e.coins), ("claimed_items", 64, "Enchanted Coal", 11910.4))
        e = T.parse_chat("[Bazaar] Claimed 12,345.6 coins from selling 64x Enchanted Coal at 200 each!")
        self.assertEqual((e.kind, e.qty, e.coins), ("claimed_coins", 64, 12345.6))
        self.assertEqual(T.parse_chat("[Bazaar] Sell Offer Setup! 64x Enchanted Coal for 12,800 coins.").kind, "sell_setup")
        self.assertEqual(T.parse_chat("[Bazaar] Cancelled! Refunded 5,000 coins from cancelling Buy Order!").kind, "refund_coins")
        self.assertIsNone(T.parse_chat("hello"))

    def test_purse(self):
        self.assertEqual(T.parse_purse(["Bank: 76m", "Purse: 91,234 (+5)"]), 91234)
        self.assertIsNone(T.parse_purse(["nothing"]))


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "state.json")

    def test_cost_basis_and_profit_persist(self):
        led = T.Ledger(self.path)
        led.bought("X", 10, 100.0, now=1)
        led.bought("X", 10, 120.0, now=2)
        self.assertAlmostEqual(led.get("X").lot.cost, 110.0)
        self.assertEqual(led.get("X").lot.since, 1)
        led.sold("X", 20, 2400.0)
        self.assertAlmostEqual(led.realised, 200.0)
        self.assertEqual(led.get("X").lot.qty, 0)
        led.save()
        self.assertAlmostEqual(T.Ledger(self.path).realised, 200.0)

    def test_relist_limits(self):
        ts = T.TraderSettings(relist_cooldown_s=60, max_relists_per_hour=2)
        led = T.Ledger(self.path)
        self.assertTrue(led.can_relist("X", ts, now=1000))
        led.note_relist("X", now=1000)
        self.assertFalse(led.can_relist("X", ts, now=1030))   # cooldown
        led.note_relist("X", now=1100)
        self.assertFalse(led.can_relist("X", ts, now=1300))   # 2 per hour used
        self.assertTrue(led.can_relist("X", ts, now=5000))


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.led = T.Ledger(os.path.join(tempfile.mkdtemp(), "s.json"))
        self.ts = T.TraderSettings()

    def buy(self, price, filled=0):
        return T.OrderInfo(0, "BUY", "X", 100, filled, price, False)

    def sell(self, price):
        return T.OrderInfo(0, "SELL", "X", 100, 0, price, False)

    def test_buy_top_keeps(self):
        self.assertEqual(T.decide_buy(self.buy(100.0), product(100.0, 120.0), 0.0125, self.led, "X", self.ts).action, "keep")

    def test_buy_outbid_relists_when_still_profitable(self):
        self.assertEqual(T.decide_buy(self.buy(100.0), product(101.0, 120.0), 0.0125, self.led, "X", self.ts).action, "relist")

    def test_buy_outbid_cancels_when_spread_too_thin(self):
        self.assertEqual(T.decide_buy(self.buy(100.0), product(105.0, 106.0), 0.0125, self.led, "X", self.ts).action, "cancel")

    def test_sell_undercut_respects_floor(self):
        self.led.bought("X", 100, 100.0)
        # best offer 101 -> relist at 100.9 is below cost/(1-tax)*1.01 ~ 102.3 -> wait
        self.assertEqual(T.decide_sell(self.sell(110.0), product(90.0, 101.0), 0.0125, self.led, "X", self.ts).action, "keep")
        self.assertEqual(T.decide_sell(self.sell(110.0), product(90.0, 108.0), 0.0125, self.led, "X", self.ts).action, "relist")

    def test_sell_not_ours_is_left_alone(self):
        self.assertEqual(T.decide_sell(self.sell(110.0), product(90.0, 108.0), 0.0125, self.led, "X", self.ts).action, "keep")

    def test_stop_loss_drops_margin(self):
        lot = T.Lot(10, 100.0, since=1)
        self.assertGreater(T.sell_floor(lot, 0.0, self.ts, now=3600), T.sell_floor(lot, 0.0, self.ts, now=10 * 86400))

    def test_floor_steps_margin_then_break_even_then_a_capped_loss(self):
        lot, h = T.Lot(10, 100.0, since=1), 3600
        even = 100.0 / (1 - 0.0125)
        self.assertAlmostEqual(T.sell_floor(lot, 0.0125, self.ts, now=1 + 1 * h), even * 1.01)
        self.assertAlmostEqual(T.sell_floor(lot, 0.0125, self.ts, now=1 + 6.5 * h), even * (1 - 0.20 * 0.5 / 24))
        mid = T.sell_floor(lot, 0.0125, self.ts, now=1 + 18 * h)                  # half way down the ramp
        self.assertAlmostEqual(mid, even * 0.90)
        self.assertAlmostEqual(T.sell_floor(lot, 0.0125, self.ts, now=1 + 100 * h), even * 0.80)   # never past 20%
        self.assertAlmostEqual(T.sell_floor(lot, 0.0125, self.ts, now=1 + 100 * h, dip=True), even)   # a dip: wait

    def test_old_glass_is_cut_but_a_crash_is_held_and_reported(self):
        # Enchanted Glass 2026-12-16: 6 bought at 366,846, listed 400k, market 324k, 25.5 h old -> sell at the market
        now = 1_000_000.0
        self.led.bought("X", 6, 366_846.0, now=now - 25.5 * 3600)
        o = T.OrderInfo(0, "SELL", "X", 6, 0, 399_997.6, False)
        d = T.decide_sell(o, product(300_000.0, 324_089.0), 0.0125, self.led, "X", self.ts, now=now)
        self.assertEqual(d.action, "relist")
        d = T.decide_sell(o, product(300_000.0, 324_089.0), 0.0125, self.led, "X", self.ts, now=now, dip=True)
        self.assertEqual(d.action, "keep")
        d = T.decide_sell(o, product(200_000.0, 250_000.0), 0.0125, self.led, "X", self.ts, now=now)
        self.assertEqual(d.action, "keep")                                         # 33% under: held, reported
        self.assertIn("under cost; holding", d.reason)

    def test_price_ok(self):
        self.assertTrue(T.price_ok(100.1, 100.0, self.ts))
        self.assertFalse(T.price_ok(110.0, 100.0, self.ts))


if __name__ == "__main__":
    unittest.main()
