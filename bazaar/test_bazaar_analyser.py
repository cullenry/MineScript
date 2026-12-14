"""Unit tests for the Bazaar maths (offline, synthetic data). Run: python -m unittest -v  (from bazaar/)"""
import io
import json
import unittest
import zipfile

import bazaar_analyser as ba


def raw_product(bid, ask, sold_week=70_000, bought_week=70_000):
    return {
        "sell_summary": [{"amount": 100, "pricePerUnit": bid, "orders": 1}] if bid else [],
        "buy_summary": [{"amount": 100, "pricePerUnit": ask, "orders": 1}] if ask else [],
        "quick_status": {"sellOrders": 3, "buyOrders": 4, "sellMovingWeek": sold_week, "buyMovingWeek": bought_week},
    }


def products(**kw):
    return ba.parse_bazaar({"success": True, "products": {k: raw_product(*v) for k, v in kw.items()}})


class ParseTest(unittest.TestCase):
    def test_sides_are_not_inverted(self):
        p = products(X=(100.0, 110.0))["X"]
        self.assertEqual(p.bid, 100.0)   # sell_summary = buy orders
        self.assertEqual(p.ask, 110.0)   # buy_summary = sell offers
        self.assertEqual((p.bid_orders, p.ask_orders), (3, 4))

    def test_failure_raises(self):
        with self.assertRaises(RuntimeError):
            ba.parse_bazaar({"success": False, "cause": "nope"})


class FlipTest(unittest.TestCase):
    def test_profit_after_tax(self):
        f = ba.compute_flips(products(X=(100.0, 110.0)), {}, tax=0.0125, share=0.05, capital=1e9)[0]
        self.assertAlmostEqual(f.buy_at, 100.1)
        self.assertAlmostEqual(f.sell_at, 109.9)
        self.assertAlmostEqual(f.profit_unit, 109.9 * 0.9875 - 100.1)
        self.assertAlmostEqual(f.daily_units, 10_000)           # 70k/week / 7
        self.assertAlmostEqual(f.est_units_day, 500)             # 5% share
        self.assertAlmostEqual(f.est_profit_day, 500 * f.profit_unit)

    def test_capital_caps_units(self):
        f = ba.compute_flips(products(X=(100.0, 110.0)), {}, tax=0, share=1, capital=1001)[0]
        self.assertAlmostEqual(f.est_units_day, 1001 / 100.1)

    def test_volume_is_slowest_leg(self):
        f = ba.compute_flips(products(X=(100.0, 110.0, 7_000, 700_000)), {}, tax=0, share=1, capital=1e12)[0]
        self.assertAlmostEqual(f.daily_units, 1_000)

    def test_unprofitable_and_one_sided_skipped(self):
        ps = products(TIGHT=(100.0, 101.0), NOBID=(None, 50.0), NOASK=(50.0, None))
        self.assertEqual(ba.compute_flips(ps, {}, tax=0.0125, share=1, capital=1e9), [])

    def test_suspicious_hidden_when_asked(self):
        ps = products(WIDE=(10.0, 100.0))
        self.assertEqual(len(ba.compute_flips(ps, {}, tax=0, share=1, capital=1e9)), 1)
        self.assertEqual(ba.compute_flips(ps, {}, tax=0, share=1, capital=1e9, show_suspicious=False), [])


class CraftTest(unittest.TestCase):
    RECIPE = [{"output": "BLOCK", "count": 1, "ingredients": {"ITEM": 160}}]

    def test_order_offer_profit(self):
        ps = products(ITEM=(10.0, 11.0), BLOCK=(1700.0, 2000.0))
        c = ba.compute_crafts(ps, {}, self.RECIPE, tax=0.0125, share=1, capital=1e12)[0]
        self.assertAlmostEqual(c.cost, 160 * 10.1)
        self.assertAlmostEqual(c.revenue, 1999.9 * 0.9875)
        self.assertAlmostEqual(c.profit_craft, c.revenue - c.cost)
        self.assertAlmostEqual(c.instant_profit_craft, 1700 * 0.9875 - 160 * 11.0)
        # ingredient leg: 10k/day / 160 = 62.5 crafts; output leg: 10k/day / 1 -> ingredient is the bottleneck
        self.assertAlmostEqual(c.crafts_day, 62.5)

    def test_instant_modes(self):
        ps = products(ITEM=(10.0, 11.0), BLOCK=(1900.0, 2000.0))
        c = ba.compute_crafts(ps, {}, self.RECIPE, tax=0, share=1, capital=1e12, buy_mode="instant", sell_mode="instant")[0]
        self.assertAlmostEqual(c.cost, 1760.0)
        self.assertAlmostEqual(c.revenue, 1900.0)

    def test_output_count_multiplies_revenue(self):
        ps = products(ITEM=(10.0, 11.0), NUGGET=(2.0, 3.0))
        r = [{"output": "NUGGET", "count": 9, "ingredients": {"ITEM": 1}}]
        c = ba.compute_crafts(ps, {}, r, tax=0, share=1, capital=1e12)[0]
        self.assertAlmostEqual(c.revenue, 2.9 * 9)

    def test_missing_ingredient_skipped(self):
        ps = products(BLOCK=(1700.0, 2000.0))
        self.assertEqual(ba.compute_crafts(ps, {}, self.RECIPE, tax=0, share=1, capital=1e12), [])


class RecipeParseTest(unittest.TestCase):
    def test_neu_formats(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("repo/items/A.json", json.dumps({"internalname": "A", "recipe": {
                "A1": "", "A2": "X:32", "B1": "X:32", "B2": "X:32", "B3": "X:32", "C2": "X:32"}}))
            z.writestr("repo/items/B.json", json.dumps({"internalname": "B", "recipes": [
                {"type": "crafting", "count": 9, "A1": "Y:1", "B1": "Z"},
                {"type": "forge", "A1": "Q:5"}]}))
            z.writestr("repo/README.md", "x")
        rs = sorted(ba.parse_recipes_from_zip(buf.getvalue()), key=lambda r: r["output"])
        self.assertEqual(rs, [
            {"output": "A", "count": 1, "ingredients": {"X": 160}},
            {"output": "B", "count": 9, "ingredients": {"Y": 1, "Z": 1}},
        ])


class FormatTest(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(ba.parse_amount("300m"), 300e6)
        self.assertEqual(ba.parse_amount("1.5b"), 1.5e9)
        self.assertEqual(ba.parse_amount("250k"), 250e3)
        self.assertEqual(ba.fmt(1_234_567), "1.23m")
        self.assertEqual(ba.fmt_price(1348.85), "1,348.8")

    def test_name_fallback(self):
        names = ba.NameMap({"A": "Apple"})
        self.assertEqual(names.get("A"), "Apple")
        self.assertEqual(names.get("SHARD_POWER_DRAGON"), "Shard Power Dragon")


if __name__ == "__main__":
    unittest.main()
