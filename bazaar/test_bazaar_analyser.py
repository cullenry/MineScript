"""Unit tests for the Bazaar maths (offline, synthetic data). Run from bazaar/:  python -m unittest -v"""
import io
import json
import unittest
import zipfile

from bz import book, data, engine, fmt, history, planner, scan, unlocks


def raw_product(bid, ask, sold_week=70_000, bought_week=70_000):
    return {
        "sell_summary": [{"amount": 100, "pricePerUnit": bid, "orders": 1}] if bid else [],
        "buy_summary": [{"amount": 100, "pricePerUnit": ask, "orders": 1}] if ask else [],
        "quick_status": {"sellOrders": 3, "buyOrders": 4, "sellMovingWeek": sold_week, "buyMovingWeek": bought_week},
    }


def products(**kw):
    return data.parse_bazaar({"success": True, "products": {k: raw_product(*v) for k, v in kw.items()}})


class ParseTest(unittest.TestCase):
    def test_sides_are_not_inverted(self):
        p = products(X=(100.0, 110.0))["X"]
        self.assertEqual(p.bid, 100.0)   # sell_summary = buy orders
        self.assertEqual(p.ask, 110.0)   # buy_summary = sell offers
        self.assertEqual((p.bid_orders, p.ask_orders), (3, 4))

    def test_failure_raises(self):
        with self.assertRaises(RuntimeError):
            data.parse_bazaar({"success": False, "cause": "nope"})


class FlipTest(unittest.TestCase):
    def test_profit_after_tax(self):
        f = scan.compute_flips(products(X=(100.0, 110.0)), {}, tax=0.0125, share=0.05, capital=1e9)[0]
        self.assertAlmostEqual(f.buy_at, 100.1)
        self.assertAlmostEqual(f.sell_at, 109.9)
        self.assertAlmostEqual(f.profit_unit, 109.9 * 0.9875 - 100.1)
        self.assertAlmostEqual(f.daily_units, 10_000)           # 70k/week / 7
        self.assertAlmostEqual(f.est_units_day, 500)             # 5% share
        self.assertAlmostEqual(f.est_profit_day, 500 * f.profit_unit)

    def test_capital_caps_units(self):
        f = scan.compute_flips(products(X=(100.0, 110.0)), {}, tax=0, share=1, capital=1001)[0]
        self.assertAlmostEqual(f.est_units_day, 1001 / 100.1)

    def test_volume_is_slowest_leg(self):
        f = scan.compute_flips(products(X=(100.0, 110.0, 7_000, 700_000)), {}, tax=0, share=1, capital=1e12)[0]
        self.assertAlmostEqual(f.daily_units, 1_000)

    def test_unprofitable_and_one_sided_skipped(self):
        ps = products(TIGHT=(100.0, 101.0), NOBID=(None, 50.0), NOASK=(50.0, None))
        self.assertEqual(scan.compute_flips(ps, {}, tax=0.0125, share=1, capital=1e9), [])

    def test_suspicious_hidden_when_asked(self):
        ps = products(WIDE=(10.0, 100.0))
        self.assertEqual(len(scan.compute_flips(ps, {}, tax=0, share=1, capital=1e9)), 1)
        self.assertEqual(scan.compute_flips(ps, {}, tax=0, share=1, capital=1e9, show_suspicious=False), [])


class CraftTest(unittest.TestCase):
    RECIPE = [{"output": "BLOCK", "count": 1, "ingredients": {"ITEM": 160}}]

    def test_order_offer_profit(self):
        ps = products(ITEM=(10.0, 11.0), BLOCK=(1700.0, 2000.0))
        c = scan.compute_crafts(ps, {}, self.RECIPE, tax=0.0125, share=1, capital=1e12)[0]
        self.assertAlmostEqual(c.cost, 160 * 10.1)
        self.assertAlmostEqual(c.revenue, 1999.9 * 0.9875)
        self.assertAlmostEqual(c.profit_craft, c.revenue - c.cost)
        self.assertAlmostEqual(c.instant_profit_craft, 1700 * 0.9875 - 160 * 11.0)
        # ingredient leg: 10k/day / 160 = 62.5 crafts; output leg: 10k/day / 1 -> ingredient is the bottleneck
        self.assertAlmostEqual(c.crafts_day, 62.5)

    def test_instant_modes(self):
        ps = products(ITEM=(10.0, 11.0), BLOCK=(1900.0, 2000.0))
        c = scan.compute_crafts(ps, {}, self.RECIPE, tax=0, share=1, capital=1e12, buy_mode="instant", sell_mode="instant")[0]
        self.assertAlmostEqual(c.cost, 1760.0)
        self.assertAlmostEqual(c.revenue, 1900.0)

    def test_output_count_multiplies_revenue(self):
        ps = products(ITEM=(10.0, 11.0), NUGGET=(2.0, 3.0))
        r = [{"output": "NUGGET", "count": 9, "ingredients": {"ITEM": 1}}]
        c = scan.compute_crafts(ps, {}, r, tax=0, share=1, capital=1e12)[0]
        self.assertAlmostEqual(c.revenue, 2.9 * 9)

    def test_missing_ingredient_skipped(self):
        ps = products(BLOCK=(1700.0, 2000.0))
        self.assertEqual(scan.compute_crafts(ps, {}, self.RECIPE, tax=0, share=1, capital=1e12), [])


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
        rs = sorted(data.parse_recipes_from_zip(buf.getvalue()), key=lambda r: r["output"])
        self.assertEqual(rs, [
            {"output": "A", "count": 1, "ingredients": {"X": 160}, "requires": []},
            {"output": "B", "count": 9, "ingredients": {"Y": 1, "Z": 1}, "requires": []},
        ])


class FormatTest(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(fmt.parse_amount("300m"), 300e6)
        self.assertEqual(fmt.parse_amount("1.5b"), 1.5e9)
        self.assertEqual(fmt.parse_amount("250k"), 250e3)
        self.assertEqual(fmt.fmt(1_234_567), "1.23m")
        self.assertEqual(fmt.fmt_price(1348.85), "1,348.8")

    def test_name_fallback(self):
        names = data.NameMap({"A": "Apple"})
        self.assertEqual(names.get("A"), "Apple")
        self.assertEqual(names.get("SHARD_POWER_DRAGON"), "Shard Power Dragon")


# ---------------------------------------------------------------- order book

class BookTest(unittest.TestCase):
    LEVELS = [{"amount": 10, "pricePerUnit": 100.0, "orders": 1}, {"amount": 5, "pricePerUnit": 110.0, "orders": 1}]

    def test_walk_spills_into_worse_levels(self):
        self.assertEqual(book.walk(self.LEVELS, 12), 10 * 100 + 2 * 110)
        self.assertIsNone(book.walk(self.LEVELS, 20))      # deeper than the visible book

    def test_near_top_orders_counts_only_close_rivals(self):
        levels = [{"amount": 5, "pricePerUnit": 100.0, "orders": 3}, {"amount": 5, "pricePerUnit": 100.5, "orders": 2},
                  {"amount": 5, "pricePerUnit": 150.0, "orders": 40}]
        self.assertEqual(book.near_top_orders(levels), 5)

    def test_true_top_skips_ghost_orders(self):
        ghost = [{"amount": 1, "pricePerUnit": 500.0, "orders": 1}] + self.LEVELS
        self.assertEqual(book.true_top(ghost, 1), 500.0)
        self.assertEqual(book.true_top(ghost, 5), 100.0)   # the 1-item bait isn't the real top


# ---------------------------------------------------------------- trends

class TrendTest(unittest.TestCase):
    def test_linfit_exact(self):
        b, a, r2 = history.linfit([0, 1, 2, 3], [1, 3, 5, 7])
        self.assertAlmostEqual(b, 2)
        self.assertAlmostEqual(a, 1)
        self.assertAlmostEqual(r2, 1)

    def test_rising_series(self):
        pts = [{"timestamp": f"2026-12-{1 + d:02d}T00:00:00", "buy": 100 * 1.02 ** d, "sell": 95 * 1.02 ** d,
                "buyMovingWeek": 1000 + 100 * d, "sellMovingWeek": 1000} for d in range(7)]
        tr = history.compute_trend(list(reversed(pts)))      # Coflnet sends newest first
        self.assertAlmostEqual(tr.ask.slope_pct_day, 2.0, places=6)
        self.assertGreater(tr.ask.r2, 0.999)
        self.assertGreater(tr.ask.z, 1)                       # latest is above the window mean
        self.assertAlmostEqual(tr.demand_change_pct, 60.0)
        self.assertIsNone(history.compute_trend(pts[:3]))     # too few points


# ---------------------------------------------------------------- engine

def ctx_for(products_, recipes=(), **settings):
    s = engine.Settings(use_trends=False, **settings)
    return engine.Context(products_, data.NameMap(), {}, {}, s)


class EngineTest(unittest.TestCase):
    def test_flip_sizing_and_pricing(self):
        # bid 1000 / ask 1100; 700k units/week each way -> 4,166/h; 5% share, no rivals (crowd huge)
        ps = products(X=(1000.0, 1100.0, 700_000, 700_000))
        c = ctx_for(ps, crowd=1e12, max_week_frac=1.0)
        o = engine.Opportunity("flip", "X", 1, (("X", 1),), "order", "offer")
        p = engine.size(o, c, capital_cap=1_000_000)
        self.assertEqual(p.n, 999)                            # capital-bound: 1e6 / 1000.1
        self.assertAlmostEqual(p.buy_prices["X"], 1000.1)
        self.assertAlmostEqual(p.sell_price, 1099.9)
        self.assertAlmostEqual(p.profit, 999 * (1099.9 * 0.9875 - 1000.1))
        self.assertEqual(p.slots, 2)

    def test_lowball_bait_market_rejected(self):
        # buy orders at 5 coins on an item selling for 1m: almost no real coin flow at our buy price
        ps = products(BAIT=(5.0, 1_000_000.0, 700, 700))
        o = engine.Opportunity("flip", "BAIT", 1, (("BAIT", 1),), "order", "offer")
        self.assertIsNone(engine.size(o, ctx_for(ps), capital_cap=1e9))

    def test_competition_slows_fills(self):
        fast = engine._rate_per_hour(168_000, 0.05, competitors=0, crowd=30)
        slow = engine._rate_per_hour(168_000, 0.05, competitors=30, crowd=30)
        self.assertAlmostEqual(fast, 50.0)
        self.assertAlmostEqual(slow, 25.0)

    def test_craft_routes_enumerated(self):
        ps = products(ITEM=(10.0, 11.0), BLOCK=(1700.0, 2000.0))
        opps = engine.enumerate_opportunities(ps, [{"output": "BLOCK", "count": 1, "ingredients": {"ITEM": 160}}])
        routes = sorted(o.route for o in opps if o.kind == "craft")
        self.assertEqual(routes, ["Insta->Insta", "Insta->Offer", "Order->Insta", "Order->Offer"])

    def test_suspicious_roi_not_viable(self):
        ps = products(X=(100.0, 200.0, 7_000_000, 7_000_000))
        c = ctx_for(ps, crowd=1e12)
        o = engine.Opportunity("flip", "X", 1, (("X", 1),), "order", "offer")
        p = engine.size(o, c, capital_cap=1e6)
        self.assertGreater(p.profit / p.cost, 0.30)
        self.assertFalse(engine.viable(p, c.settings))
        c.settings.allow_suspicious = True
        self.assertTrue(engine.viable(p, c.settings))
        self.assertIn("SUSPICIOUS", p.flags)


class PlannerTest(unittest.TestCase):
    def test_plan_respects_capital_and_slots(self):
        ps = products(**{f"I{k}": (1000.0, 1100.0, 7_000_000, 7_000_000) for k in range(10)})
        c = ctx_for(ps, crowd=1e12, slots=6)
        opps = engine.enumerate_opportunities(ps, [])
        plan, _ = planner.build_plan(c, opps, capital=4_000_000)
        self.assertLessEqual(sum(p.cost for p in plan), 4_000_000)
        self.assertLessEqual(sum(p.slots for p in plan), 6)          # 2 slots per flip -> max 3 positions
        self.assertEqual(len({p.opp.output for p in plan}), len(plan))


class CraftSlotTest(unittest.TestCase):
    def test_k_ingredient_craft_uses_k_plus_1_slots(self):
        flow = 7_000_000
        ps = products(A=(10.0, 11.0, flow, flow), B=(20.0, 21.0, flow, flow), C=(30.0, 31.0, flow, flow),
                      OUT=(70.0, 75.0, flow, flow))
        o = engine.Opportunity("craft", "OUT", 1, (("A", 1), ("B", 1), ("C", 1)), "order", "offer")
        c = ctx_for(ps, crowd=1e12)
        p = engine.size(o, c, capital_cap=1_000_000)
        self.assertEqual(p.slots, 4)                                 # 3 buy orders + 1 sell offer
        c.settings.slots = 3
        self.assertEqual(planner.build_plan(c, [o], capital=1_000_000)[0], [])
        c.settings.slots = 4
        self.assertEqual(len(planner.build_plan(c, [o], capital=1_000_000)[0]), 1)


class ChainTest(unittest.TestCase):
    """Multi-step crafts: an ingredient is crafted when that's cheaper than buying it (or it isn't sold)."""
    R = [{"output": "BLOCK", "count": 1, "ingredients": {"ENCH": 160}, "requires": []},
         {"output": "ENCH", "count": 1, "ingredients": {"RAW": 160}, "requires": []}]

    def test_crafts_the_cheaper_intermediate(self):
        ps = products(BLOCK=(28_000.0, 30_000.0), ENCH=(170.0, 175.0), RAW=(0.9, 1.0))   # 160 x 1.0 < 170.1
        opps = engine.enumerate_chains(ps, self.R)
        self.assertEqual(len(opps), 1)
        o = opps[0]
        self.assertEqual((o.output, o.inputs, o.buy, o.sell), ("BLOCK", (("RAW", 25_600),), "order", "offer"))
        self.assertEqual(o.steps, (("ENCH", 160, 1, (("RAW", 160),)),))
        self.assertEqual(o.final, (("ENCH", 160),))
        self.assertIn("+1 step", o.route)

    def test_buying_is_cheaper_so_no_chain(self):
        ps = products(BLOCK=(28_000.0, 30_000.0), ENCH=(170.0, 175.0), RAW=(5.0, 6.0))   # 160 x 5.1 > 170.1
        self.assertEqual(engine.enumerate_chains(ps, self.R), [])

    def test_intermediate_not_on_bazaar(self):
        ps = products(BLOCK=(28_000.0, 30_000.0), RAW=(1.0, 1.1))
        o = engine.enumerate_chains(ps, self.R)[0]
        self.assertEqual(o.inputs, (("RAW", 25_600),))

    def test_depth_limit_and_whole_crafts(self):
        ps = products(BLOCK=(28_000.0, 30_000.0), RAW=(1.0, 1.1))
        self.assertEqual(engine.enumerate_chains(ps, self.R, depth=1), [])
        odd = [{"output": "BLOCK", "count": 1, "ingredients": {"ENCH": 3}, "requires": []},
               {"output": "ENCH", "count": 2, "ingredients": {"RAW": 1}, "requires": []}]   # 3 isn't whole crafts of 2
        self.assertEqual(engine.enumerate_chains(ps, odd), [])

    def test_footprint_compresses_one_ingredient_steps(self):
        steps = (("ENCH", 4, 1, (("RAW", 10),)),)
        self.assertEqual(engine.chain_footprint((("RAW", 40),), steps, (("ENCH", 4),)), ({}, {"RAW"}))
        resting, comp = engine.chain_footprint((("IRON", 1), ("RAW", 20)), (("ENCH", 2, 1, (("RAW", 10),)),),
                                               (("ENCH", 2), ("IRON", 1)))
        self.assertEqual((resting, comp), ({"IRON": 1, "ENCH": 2}, {"RAW"}))

    def test_shared_leaf_is_summed_and_sized_on_leaves(self):
        r = [{"output": "OUT", "count": 1, "ingredients": {"MID": 2, "RAW": 10}, "requires": []},
             {"output": "MID", "count": 1, "ingredients": {"RAW": 5, "DUST": 1}, "requires": []}]
        ps = products(OUT=(900.0, 1000.0), RAW=(10.0, 11.0), DUST=(5.0, 6.0))
        o = engine.enumerate_chains(ps, r)[0]
        self.assertEqual(o.inputs, (("DUST", 2), ("RAW", 20)))
        s = engine.Settings(use_trends=False, min_leg_coins_day=0, max_hours=1e9)
        pos = engine.size(o, engine.Context(ps, data.NameMap(), {}, {}, s), 1e6)
        self.assertEqual(pos.slots, 3)                          # 2 bought items + the sell offer
        self.assertAlmostEqual(pos.cost / pos.n, 2 * 5.1 + 20 * 10.1)


class MayorTest(unittest.TestCase):
    def test_derpy_quadruples_tax(self):
        self.assertEqual(data.mayor_from_election({"mayor": {"name": "Derpy", "perks": []}}).tax_multiplier, 4.0)
        e = {"mayor": {"name": "Marina", "perks": [{"name": "Fishing Festival"}], "minister": {"perk": {"name": "QUAD TAXES!!!"}}}}
        self.assertEqual(data.mayor_from_election(e).tax_multiplier, 4.0)
        self.assertEqual(data.mayor_from_election({"mayor": {"name": "Marina", "perks": []}}).tax_multiplier, 1.0)



# ---------------------------------------------------------------- craft requirements / unlocks

class RequirementTest(unittest.TestCase):
    def test_roman(self):
        self.assertEqual([data.roman_to_int(x) for x in ("I", "IV", "VII", "IX", "XI", "5", "")], [1, 4, 7, 9, 11, 5, None])

    def test_parse_requirements(self):
        self.assertEqual(data.parse_requirements({"crafttext": "Requires: Sand VII"}), [["collection", "Sand", 7]])
        self.assertEqual(data.parse_requirements({"crafttext": "Requires: Wolf Slayer 5"}), [["slayer", "Wolf", 5]])
        self.assertEqual(data.parse_requirements({"crafttext": "", "slayer_req": "EMAN_2"}), [["slayer", "Enderman", 2]])
        # slayer_req that repeats the crafttext isn't added twice
        self.assertEqual(data.parse_requirements({"crafttext": "Requires: Enderman Slayer 3", "slayer_req": "EMAN_3"}),
                         [["slayer", "Enderman", 3]])
        self.assertEqual(data.parse_requirements({"reputation_req": "MAGE:500"}), [["reputation", "Mage", 500]])
        self.assertEqual(data.parse_requirements({"crafttext": "Talk to Elle"}), [["other", "Talk to Elle", 0]])
        self.assertEqual(data.parse_requirements({}), [])

    def test_unlocks_rules(self):
        glass = {"output": "ENCHANTED_GLASS", "requires": [["collection", "Sand", 7]]}
        ovoid = {"output": "NULL_OVOID", "requires": [["slayer", "Enderman", 2]]}
        free = {"output": "X", "requires": []}
        u = unlocks.Unlocks(collections={"sand": 9}, slayers={"enderman": 1})
        self.assertTrue(u.allows(glass))
        self.assertTrue(u.allows(free))
        self.assertEqual(u.missing(ovoid), [["slayer", "Enderman", 2]])
        self.assertTrue(unlocks.Unlocks(default_slayer=2).allows(ovoid))
        self.assertTrue(unlocks.Unlocks(all_unlocked=True).allows(ovoid))
        self.assertFalse(unlocks.Unlocks().allows({"requires": [["other", "Talk to Elle", 0]]}))
        allowed, locked = unlocks.split_recipes([glass, ovoid, free], u)
        self.assertEqual([r["output"] for r in allowed], ["ENCHANTED_GLASS", "X"])
        self.assertEqual(unlocks.fmt_reqs(u.missing(ovoid)), "Enderman Slayer 2")
        self.assertEqual(unlocks.fmt_req(["collection", "Sand", 7]), "Sand VII")

    def test_import_from_profile(self):
        coll = {"collections": {"MINING": {"items": {
            "SAND": {"name": "Sand", "tiers": [{"tier": t, "amountRequired": 100 * t} for t in range(1, 10)]},
            "RAW_FISH:2": {"name": "Raw Salmon", "tiers": [{"tier": 1, "amountRequired": 20}]}}}}}
        skills = {"skills": {"ENCHANTING": {"name": "Enchanting",
                                            "levels": [{"level": l, "totalExpRequired": 50 * l} for l in range(1, 61)]}}}
        profile = {"banking": {"balance": 1_000_000},
                   "community_upgrades": {"upgrade_states": [{"upgrade": "minion_slots", "tier": 3}]},
                   "members": {
            "me": {"collection": {"SAND": 450}, "currencies": {"coin_purse": 50_000},
                   "profile": {"bank_account": 2_000_000, "cookie_buff_active": True}, "leveling": {"experience": 8913},
                   "player_data": {"unlocked_coll_tiers": ["RAW_FISH:2_1", "SAND_-1"],
                                   "experience": {"SKILL_ENCHANTING": 520}},
                   "slayer": {"slayer_bosses": {"enderman": {"xp": 1600, "claimed_levels": {"level_1": True}},
                                                "zombie": {"xp": 0, "claimed_levels": {"level_7_special": True}}}},
                   "nether_island_player_data": {"mages_reputation": 3000.5}},
            "coop": {"collection": {"SAND": 300}}}}          # co-op counts add up: 750 -> Sand VII
        fields, warnings = unlocks.unlocks_from_profile(profile, "me", coll, skills)
        self.assertEqual(warnings, [])
        self.assertEqual(fields["collections"]["Sand"], 7)
        self.assertEqual(fields["collections"]["Raw Salmon"], 1)
        self.assertEqual(fields["collections"]["Enchanting"], 10)
        self.assertEqual(fields["slayers"]["Enderman"], 4)        # 1,600 xp passes the 1,500 threshold
        self.assertEqual(fields["slayers"]["Zombie"], 7)          # from claimed levels
        self.assertEqual(fields["reputation"]["Mage"], 3000)
        self.assertEqual(fields["account"]["coins"], 3_050_000)    # purse + personal bank + co-op bank
        self.assertEqual(fields["account"]["bazaar_flipper"], 0)
        self.assertTrue(fields["account"]["cookie_buff"])
        self.assertEqual(fields["account"]["skyblock_level"], 89)
        u = unlocks.Unlocks(collections=unlocks._lower_keys(fields["collections"]),
                            slayers=unlocks._lower_keys(fields["slayers"]))
        self.assertTrue(u.allows({"requires": [["collection", "Sand", 7], ["collection", "Salmon", 1]]}))
        self.assertFalse(u.allows({"requires": [["collection", "Sand", 8]]}))

    def test_unlocks_file_is_valid(self):
        u = unlocks.load_unlocks()          # the shipped bazaar/unlocks.json must parse
        self.assertFalse(u.all_unlocked)
        self.assertIn("enderman", u.slayers)


if __name__ == "__main__":
    unittest.main()
