"""Tests for the Bazaar -> AH craft scan (bz/ahcraft.py). Run from bazaar/:  python -m unittest -v"""
import time
import types
import unittest

from bz import ahcraft as C, ahflip
from test_bazaar_analyser import products


class FakeHist:
    def __init__(self, sales):
        now = time.time()
        # one sale every 10 minutes over the last day -> 144 covered buckets = 1 day
        self.sales = {"BOOTS": [(now - i * 600, p) for i, p in enumerate(sales)]}
        self.sales["OTHER"] = [(now - i * 600, 1.0) for i in range(144)]

    def stats(self, key):
        ps = sorted(p for _, p in self.sales.get(key, ()))
        if not ps:
            return 0, 0.0, None, None
        return len(ps), 0.0, ps[len(ps) // 2], ps[len(ps) // 4]


class FakeMarket:
    def __init__(self, low=None):
        self.by_key = {"BOOTS": [types.SimpleNamespace(price=low)]} if low else {}

    def lowest(self, key):
        v = self.by_key.get(key)
        return v[0] if v else None


PS = products(RED=(200.0, 210.0, 7_000_000, 7_000_000), OVOID=(150_000.0, 160_000.0, 700_000, 700_000))
RECIPES = [{"output": "BOOTS", "count": 1, "ingredients": {"RED": 128, "OVOID": 2}, "requires": []},
           {"output": "RED", "count": 1, "ingredients": {"OVOID": 1}, "requires": []},          # a Bazaar product
           {"output": "PET_X", "count": 1, "ingredients": {"RED": 1}, "requires": []},
           {"output": "MIXED", "count": 1, "ingredients": {"RED": 1, "AH_ONLY": 1}, "requires": []}]


class AhCraftTest(unittest.TestCase):
    def test_candidates_are_ah_products_from_bazaar_ingredients(self):
        self.assertEqual([r["output"] for r in C.candidates(PS, RECIPES)], ["BOOTS"])

    def test_scan_values_and_fees(self):
        hist = FakeHist([1_000_000.0] * 30)
        rows, why = C.scan(PS, {"BOOTS": "Boots"}, RECIPES, {"BOOTS"}, FakeMarket(low=950_000.0), hist, None)
        self.assertEqual(len(rows), 1)
        x = rows[0]
        self.assertAlmostEqual(C.covered_days(hist), 1.0)
        self.assertAlmostEqual(x.per_day, 30.0)
        self.assertAlmostEqual(x.target, 950_000.0 - 950_000.0 * ahflip.UNDERCUT)   # under the cheapest BIN
        self.assertAlmostEqual(x.unit_cost, 128 * 200.1 + 2 * 150_000.1)
        self.assertAlmostEqual(x.proceeds, ahflip.net(x.target, x.hours))
        self.assertAlmostEqual(x.daily_profit, 30 * C.SHARE * x.profit)
        self.assertFalse(x.locked)

    def test_no_sales_or_no_margin_is_dropped(self):
        rows, why = C.scan(PS, {}, RECIPES, set(), FakeMarket(), FakeHist([]), None)
        self.assertEqual(rows, [])
        self.assertEqual(why["no AH sales"], 1)
        rows, why = C.scan(PS, {}, RECIPES, set(), FakeMarket(), FakeHist([330_000.0] * 30), None)
        self.assertEqual((rows, why["unprofitable"]), ([], 1))

    def test_chase_raises_cost_and_check_flag(self):
        hist = FakeHist([10_000_000.0] * 30)
        rows, _ = C.scan(PS, {}, RECIPES, set(), FakeMarket(), hist, None, chase=lambda i: 0.01)
        x = rows[0]
        self.assertAlmostEqual(x.unit_cost, (128 * 200.1 + 2 * 150_000.1) * 1.01)
        self.assertIn("CHECK", x.flags)              # >300% per craft: suspicious
        self.assertIn("NO-LISTING", x.flags)
        self.assertTrue(x.locked)


    def test_results(self):
        self.assertIn("No AH crafts", C.results([{"src": "snipe"}]))
        items = [{"src": "craft", "name": "Boots", "status": "sold", "cost": 500_000.0, "sold_price": 1_000_000.0,
                  "listed_hours": 12, "bought_at": 0.0, "sold_at": 7200.0, "plan_proceeds": 980_000.0},
                 {"src": "craft", "name": "Boots", "status": "listed", "cost": 500_000.0}]
        text = C.results(items)
        self.assertIn("2 crafted: 1 sold, 1 listed", text)
        self.assertIn("median 2.0 h", text)


if __name__ == "__main__":
    unittest.main()
