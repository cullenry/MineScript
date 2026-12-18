"""Offline tests for bz/ahflip.py (keys, fees, valuation, flip finder) and scripts/ahflip.py (listing through a fake
Create BIN Auction menu, claiming). Run from bazaar/: python -m unittest -v test_ahflip
"""
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

import test_farm_sim  # noqa: F401  (fake minescript/java, scripts/ on sys.path)
import ahshop         # noqa: E402
import ahflip as ahflip_script  # noqa: E402
import bzgui          # noqa: E402
from bz import ahflip  # noqa: E402

M = sys.modules["minescript"]
NEU = {"pets": {"pet_levels": [100] * 200, "pet_rarity_offset": {"LEGENDARY": 20, "EPIC": 16}}}


class KeyTest(unittest.TestCase):
    def test_keys(self):
        k = ahflip.item_key
        self.assertEqual(k({"id": "HYPERION", "upgrade_level": 5, "rarity_upgrades": 1}), ("HYPERION*5+R", True))
        self.assertEqual(k({"id": "HYPERION", "gems": {"x": 1}})[1], False)
        self.assertEqual(k({"id": "ENCHANTED_BOOK", "enchantments": {"ultimate_legion": 5}}), ("BOOK_ULTIMATE_LEGION_5", True))
        self.assertFalse(k({"id": "ENCHANTED_BOOK", "enchantments": {"a": 1, "b": 2}})[1])
        self.assertFalse(k({"id": "ENCHANTED_DIAMOND", "_count": 64})[1])
        self.assertFalse(k({"id": "DIVAN_DRILL", "enchantments": {"ultimate_wise": 1}})[1])
        pet = {"id": "PET", "petInfo": json.dumps({"type": "MEGALODON", "tier": "EPIC", "exp": 100 * 70})}
        self.assertEqual(k(pet, "EPIC", NEU), ("PET_MEGALODON;EPIC;50-79", True))
        skin = {"id": "PET", "petInfo": json.dumps({"type": "MEGALODON", "tier": "EPIC", "exp": 0, "skin": "X"})}
        self.assertFalse(k(skin, "EPIC", NEU)[1])

    def test_fees(self):
        self.assertAlmostEqual(ahflip.seller_fees(500_000), 5_000 + 1_200)
        self.assertAlmostEqual(ahflip.seller_fees(5e6), 50_000 + 1_200 + 50_000)
        self.assertAlmostEqual(ahflip.seller_fees(1.005e6), 10_050 + 1_200 + 5_000)    # tax capped: keeps 1m
        self.assertAlmostEqual(ahflip.seller_fees(50e6), 1e6 + 1_200 + 0.5e6)


def listing(key, price, uuid=None, seller="s", start=0.0):
    return ahflip.Listing(uuid or f"{key}-{price}", key, True, key.split("*")[0], key, "RARE", float(price), start,
                          time.time() + 86400, seller)


class FakeHist:
    def __init__(self, stats=None):
        self.st = stats or {}
        self.mine = {}

    def stats(self, key):
        return self.st.get(key, (0, 0.0, None, None))


def market(*ls):
    mk = ahflip.Market({})
    for li in ls:
        mk.cache[li.uuid] = li
        mk.by_key[li.key].append(li)
    for v in mk.by_key.values():
        v.sort(key=lambda x: x.price)
    return mk


class FindTest(unittest.TestCase):
    def test_backed_flip(self):
        mk = market(listing("TREASURE_TALISMAN", 600e3), listing("TREASURE_TALISMAN", 1e6), listing("TREASURE_TALISMAN", 1.1e6))
        h = FakeHist({"TREASURE_TALISMAN": (40, 400.0, 900e3, 850e3)})
        fs = ahflip.find_flips(mk, h)
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f.target, 900e3)                         # capped by the median, not the 998k listing
        self.assertAlmostEqual(f.profit, ahflip.net(900e3) - 600e3)
        self.assertEqual(f.status, "ok")

    def test_thin_hidden_and_median_guard(self):
        mk = market(listing("X_ITEM", 1e6), listing("X_ITEM", 1.4e6))
        self.assertEqual(ahflip.find_flips(mk, FakeHist()), [])              # nothing backs it
        self.assertEqual(len(ahflip.find_flips(mk, FakeHist(), allow_thin=True)), 1)
        h = FakeHist({"X_ITEM": (20, 10.0, 1.05e6, 1e6)})                     # it really sells at ~1.05m
        self.assertEqual(ahflip.find_flips(mk, h), [])

    def test_own_listings_ignored(self):
        mk = market(listing("Y", 1e6, seller="me"), listing("Y", 2e6))
        h = FakeHist({"Y": (20, 10.0, 2e6, 1.9e6)})
        self.assertEqual(ahflip.find_flips(mk, h, me="me"), [])

    def test_ledger_roundtrip(self):
        p = Path(tempfile.mkdtemp()) / "l.json"
        led = ahflip.Ledger(p)
        led.items.append({"item_uuid": "u1", "cost": 5.0, "status": "bought", "name": "x"})
        led.save()
        self.assertEqual(ahflip.Ledger(p).tied_up(), 5.0)


# ---------------------------------------------------------------- fake Create BIN Auction menus
def S(i, name, sb="", lore=(), uuid=""):
    return bzgui.Slot(i, name, 1, sb, list(lore), 0, uuid)


class FakeAH:
    SIZE = 54

    def __init__(self, eq):
        self.eq = eq
        self.state = None
        self.inv = {5: ("PET", "u-pet", "[Lvl 64] Megalodon")}       # inventory slot -> (sb id, uuid, name)
        self.placed = None
        self.price = 0
        self.dur = "6 Hours"
        self.listed = []
        self.collected = []
        self.auctions = []          # Manage Auctions: [sb, uuid, name, status] with status "active"/"sold"/"expired"
        self.claimed = []
        self.cancelled = []

    def execute(self, cmd):
        if cmd == "/ah":
            self.state = "home"
        elif cmd.startswith("/viewauction "):
            self.state = ("view", cmd.split()[1])

    def screen(self):
        st = self.state
        if st == "home":                       # as recorded: co-op AH, auctions already up -> Manage Auctions
            return bzgui.Screen("container", "x", "Co-op Auction House", 1,
                                [S(11, "Auctions Browser"), S(13, "Manage Bids"), S(15, "Manage Auctions")], 54)
        if st == "manage":
            lore = {"active": ["Buy it now: 1,800,000 coins", "Ends in: 1d"], "sold": ["Status: Sold!"],
                    "expired": ["Status: Expired!"]}
            mine = [S(11 + i, n, sb, ["Seller: [VIP] me"] + lore[st], u) for i, (sb, u, n, st) in enumerate(self.auctions)]
            return bzgui.Screen("container", "x", "Manage Auctions", 6,
                                [S(10, "Fabled Atomsplit Katana", "ATOMSPLIT_KATANA", ["Status: Sold!"])] + mine +
                                [S(20, "Claim Your Listings Only"), S(21, "Claim All"), S(22, "Go Back"),
                                 S(23, "Sort"), S(24, "Create Auction")], 54)
        if st == "create":
            slots = [S(31, f"Item price: {self.price:,} coins", "", ["Click to edit!"]),
                     S(33, f"Duration: {self.dur}", "", ["Click to edit!"]),
                     S(29, "Create BIN Auction", "", ["Click to submit!"]), S(48, "Switch to Auction"), S(49, "Go Back")]
            if self.placed:
                sb, u, name = self.placed
                slots.append(S(13, "AUCTION FOR ITEM:", sb, ["", name, "Click to pickup!"], u))
            return bzgui.Screen("container", "x", "Create BIN Auction", 2, slots, 54)
        if st == "sign":
            return bzgui.Screen("sign", "Sign", "")
        if st == "duration":
            return bzgui.Screen("container", "x", "Auction Duration", 3,
                                [S(10, "1 Hour"), S(11, "6 Hours"), S(12, "12 Hours"), S(13, "24 Hours"), S(14, "2 Days")], 54)
        if st == "confirm":
            return bzgui.Screen("container", "x", "Confirm BIN Auction", 4,
                                [S(11, "Confirm BIN Auction", "", ["Selling: x", "Cost: 16,200 coins"]), S(15, "Cancel")], 54)
        if isinstance(st, tuple) and st[0] == "own":     # our own running auction, opened from Manage Auctions
            sb, u, n, _ = self.auctions[st[1]]
            return bzgui.Screen("container", "x", "BIN Auction View", 5, [S(13, n, sb, [], u), S(33, "Cancel Auction")], 54)
        if isinstance(st, tuple):
            return bzgui.Screen("container", "x", "BIN Auction View", 5, [S(13, "x", "PET"), S(31, "Collect Auction")], 54)
        return None

    def inventory(self):
        return [S(i, n, sb, [], u) for i, (sb, u, n) in self.inv.items()]

    def click(self, idx, button=0, shift=False):
        st = self.state
        if st == "home" and idx == 15:
            self.state = "manage"
        elif st == "manage" and idx == 24:
            self.state = "create"
        elif st == "manage" and 11 <= idx < 11 + len(self.auctions):
            self.state = ("own", idx - 11)
        elif isinstance(st, tuple) and st[0] == "own" and idx == 33:     # Cancel Auction: the item comes back
            sb, u, n, _ = self.auctions.pop(st[1])
            self.inv[next(i for i in range(9, 36) if i not in self.inv)] = (sb, u, n)
            self.cancelled.append(u)
            self.state = None
        elif st == "manage" and idx == 20:              # Claim Your Listings Only
            for a in [a for a in self.auctions if a[3] != "active"]:
                self.auctions.remove(a)
                self.claimed.append(a[1])
                if a[3] == "expired":
                    self.inv[5] = (a[0], a[1], a[2])
        elif st == "create":
            if idx >= self.SIZE:
                inv_i = idx - self.SIZE + 9 if idx - self.SIZE < 27 else idx - self.SIZE - 27
                if inv_i in self.inv:
                    self.placed = self.inv.pop(inv_i)
            elif idx == 31:
                self.state = "sign"
            elif idx == 33:
                self.state = "duration"
            elif idx == 29 and self.placed and self.price:
                self.state = "confirm"
        elif st == "duration":
            self.dur = {10: "1 Hour", 11: "6 Hours", 12: "12 Hours", 13: "24 Hours", 14: "2 Days"}[idx]
            self.state = "create"
        elif st == "confirm" and idx == 11:
            self.listed.append((self.placed, self.price, self.dur))
            self.placed = None
            self.state = ("view", "new-auction")          # (as recorded: it shows the new auction's view)
            self.eq.q.put(types.SimpleNamespace(type="chat", message="BIN Auction started for [Lvl 64] Megalodon!"))
        elif isinstance(st, tuple) and idx == 31:
            self.collected.append(st[1])
            self.state = None

    def fill_sign(self, text):
        self.price = int(text)
        self.state = "create"

    def close(self):
        if self.state == "create" and self.placed:
            self.inv[5] = self.placed
            self.placed = None
        self.state = None

    def key_down(self, code):
        return False


def make_flipper(fake, eq, tmp):
    fl = ahflip_script.Flipper.__new__(ahflip_script.Flipper)
    ahshop.Shop.__init__(fl, fake, eq)
    fl.F = ahflip
    fl.hist = FakeHist({"PET_MEGALODON;EPIC;50-79": (30, 6.0, 1.8e6, 1.7e6)})
    fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.95e6))
    fl.cofl = None
    fl.led = ahflip.Ledger(Path(tmp) / "ledger.json")
    fl.me = "me"
    return fl


class SellTest(unittest.TestCase):
    def setUp(self):
        self.eq = test_farm_sim.FakeEQ()
        self.tmp = tempfile.mkdtemp()
        self._h = ahshop.human
        ahshop.human = ahflip_script.human = lambda lo, hi: 0.0
        ahflip_script.LOG_FILE = ahshop.LOG_FILE = os.path.join(self.tmp, "log")
        ahshop.OPEN_TIMEOUT = 0.5
        self.fake = FakeAH(self.eq)
        M.execute = self.fake.execute
        self.fl = make_flipper(self.fake, self.eq, self.tmp)
        self.it = {"item_uuid": "u-pet", "item_id": "PET", "key": "PET_MEGALODON;EPIC;50-79", "name": "Megalodon",
                   "cost": 1.35e6, "target": 1.8e6, "status": "bought"}
        self.fl.led.items.append(self.it)

    def tearDown(self):
        ahshop.human = ahflip_script.human = self._h

    def test_target_and_listing(self):
        price = self.fl.target_for(self.it)
        self.assertEqual(price, 1.8e6)                         # median caps the 1.95m listing
        self.assertTrue(self.fl.list_item(self.it, price))
        (placed, p, dur), = self.fake.listed
        self.assertEqual((placed[1], p, dur), ("u-pet", 1_800_000, "2 Days"))
        self.assertEqual(self.it["status"], "listed")

    def test_never_priced_against_the_listing_it_bought(self):
        # seen 2026-12-16: the bought listing stays in the market until the next API update; pricing against it
        # listed a 2.89m belt at 2.09m (the floor)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.35e6, uuid="bought-1"),
                                listing("PET_MEGALODON;EPIC;50-79", 1.95e6))
        self.it["bought_auction"] = "bought-1"
        self.assertEqual(self.fl.target_for(self.it), 1.8e6)

    def test_lists_at_the_buy_time_target(self):
        self.it["target"] = 2.0e6                               # judged at buy time: cost + the flip's profit
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 2.5e6))
        self.assertEqual(self.fl.target_for(self.it), 2.0e6)    # not dragged up or down by the market now

    def test_follows_a_close_competitor_but_not_a_one_off(self):
        self.it["target"] = 2.0e6
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.9e6))
        self.assertAlmostEqual(self.fl.target_for(self.it), 1.9e6 * (1 - ahflip.UNDERCUT), delta=1)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.4e6))   # 30% under: sells first, then ours
        self.assertEqual(self.fl.target_for(self.it), 2.0e6)

    def test_floor(self):
        self.it["cost"] = 1.9e6                                 # the market fell under what we paid
        price = self.fl.target_for(self.it)
        self.assertGreaterEqual(ahflip.net(price), 1.9e6 * 1.02 - 1)

    def test_listing_length_follows_how_fast_it_sells(self):
        self.assertEqual([ahflip.pick_duration(d) for d in (6, 2, 0.5, 0, None)], [12, 24, 48, 48, 48])

    def test_floor_relaxes_as_the_item_ages(self):
        for held, goal in ((10, 1.02e6), (60, 1.0e6), (200, 0.9e6)):
            p = ahflip.list_floor(1e6, held, 12, 0.02)
            self.assertGreaterEqual(ahflip.net(p, 12), goal)
            self.assertLess(ahflip.net(p / 1.003, 12), goal)          # the lowest such price, not just any

    def test_an_expired_item_is_relisted_at_what_it_resells_for_now(self):
        self.it.update(target=2.0e6, expired=1)                    # didn't sell at 2.0m; the market says 1.8m
        self.assertEqual(self.fl.target_for(self.it), 1.8e6)

    def _listed(self, hours, price=2.0e6):
        self.fake.inv.clear()
        self.fake.auctions = [["PET", "u-pet", "[Lvl 64] Megalodon", "active"]]
        self.it.update(status="listed", listed_price=price, listed_at=time.time() - hours * 3600,
                       bought_at=time.time() - hours * 3600, listed_auction="A1", listed_hours=48)

    def test_a_stale_listing_is_cancelled_and_relisted_under_the_cheaper_one(self):
        self._listed(7)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.7e6))
        self.assertEqual(self.fl.reprice_stale(), 1)
        self.assertEqual(self.fake.cancelled, ["u-pet"])
        (placed, p, _), = self.fake.listed
        self.assertEqual((placed[1], p), ("u-pet", round(1.7e6 * (1 - ahflip.UNDERCUT))))
        self.assertEqual((self.it["status"], self.it["target"], self.it["repriced"]), ("listed", p, 1))
        self.assertEqual(self.it["first_target"], 1.8e6)
        self.assertIsNone(self.fl.stale_price(self.it), "fresh listing: not stale again yet")

    def test_not_stale_yet_or_nothing_cheaper(self):
        self._listed(5)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.7e6))
        self.assertIsNone(self.fl.stale_price(self.it))         # under AH_STALE_HOURS
        self._listed(7)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 2.1e6))
        self.assertIsNone(self.fl.stale_price(self.it))         # ours is the cheapest
        self.assertEqual(self.fl.reprice_stale(), 0)
        self.assertEqual(self.fake.cancelled, [])

    def test_never_repriced_under_the_floor(self):
        self._listed(7)
        self.it["cost"] = 1.9e6                                 # floor ~1.98m: within 2% of the 2.0m listing
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.2e6))
        self.assertIsNone(self.fl.stale_price(self.it))
        self._listed(7, price=2.5e6)                            # far enough above the floor: down to it, no lower
        p = self.fl.stale_price(self.it)
        self.assertEqual(p, round(ahflip.list_floor(1.9e6, 7, self.fl.duration_for(self.it), ahflip_script.FLOOR_ROI)))

    def test_a_bad_buy_held_past_the_dump_age_goes_to_market(self):
        self._listed(ahflip.AH_DUMP_HOURS + 4)
        self.it["cost"] = 2.4e6                                 # bought too dear: the market is 1.75m
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.75e6))
        self.assertEqual(self.fl.stale_price(self.it), round(1.75e6 * (1 - ahflip.UNDERCUT)))   # a loss, but it sells
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 0.5e6))     # a one-off mislisted cheap one
        self.assertEqual(self.fl.stale_price(self.it), round(1.7e6 * ahflip.AH_DUMP_SALE_GUARD))  # sales' p25 guard
        self.it["bought_at"] = time.time() - 50 * 3600          # younger: the cost floor still holds
        self.assertIsNone(self.fl.stale_price(self.it))

    def _full_slots(self, slow_hours=20, slow_per_day=0.5, slow_cost=5.0e6, slow_price=5.2e6):
        """13 fresh listings + one slow one (u-slow, up slow_hours); the Megalodon (self.it) waits in the inventory."""
        self.it.update(cost=0.9e6)                              # ~860k profit, sells 6/day
        self.fl.hist.st["PET_SLOW"] = (5, slow_per_day, slow_price, slow_price)
        now = time.time()
        for i in range(ahflip_script.MAX_AUCTIONS - 1):
            self.fl.led.items.append({"item_uuid": f"f{i}", "item_id": "X", "key": "X", "name": f"Filler {i}",
                                      "cost": 1e6, "status": "listed", "listed_price": 1.2e6, "listed_at": now})
        self.slow = {"item_uuid": "u-slow", "item_id": "PET", "key": "PET_SLOW", "name": "Slowpet", "cost": slow_cost,
                     "target": slow_price, "status": "listed", "listed_price": slow_price, "bought_at": now - 30 * 3600,
                     "listed_at": now - slow_hours * 3600, "listed_auction": "A9", "listed_hours": 48}
        self.fl.led.items.append(self.slow)
        self.fake.auctions = [["PET", "u-slow", "[Lvl 1] Slowpet", "active"]]

    def test_a_slow_listing_is_swapped_for_a_better_waiting_item(self):
        self._full_slots()
        a, b, gain = self.fl.swap_plan()
        self.assertIs(a, self.slow)
        self.assertIs(b, self.it)
        fee = ahflip.listing_fee(5.2e6, 48)
        self.assertLess(gain, ahflip.net(1.8e6, 12) - 0.9e6 - fee + 1)    # the relist fee is counted against it
        self.assertEqual(self.fl.swap_slow(), 1)
        self.assertEqual(self.fake.cancelled, ["u-slow"])
        (placed, p, _), = self.fake.listed
        self.assertEqual((placed[1], p), ("u-pet", 1_800_000))
        self.assertEqual((self.slow["status"], self.slow["swapped_out"]), ("bought", 1))
        self.assertEqual(self.it["status"], "listed")
        self.assertIsNone(self.fl.swap_plan(), "slots no longer full")

    def test_no_swap_for_a_fresh_or_a_good_listing_or_a_small_gain(self):
        self._full_slots(slow_hours=5)                          # not up long enough
        self.assertIsNone(self.fl.swap_plan())
        self._full_slots(slow_per_day=10, slow_cost=1e6, slow_price=3e6, slow_hours=13)   # earning well: keep it
        self.assertIsNone(self.fl.swap_plan())
        self._full_slots()
        self.it.update(cost=1.5e6)                              # waiting item makes too little to pay for the swap
        self.assertIsNone(self.fl.swap_plan())
        self.assertEqual(self.fl.swap_slow(), 0)
        self.assertEqual(self.fake.cancelled, [])

    def test_free_slots_go_to_the_best_waiting_item_first(self):
        self.fl.led.items.insert(0, {"item_uuid": "u-meh", "item_id": "PET", "key": "PET_SLOW", "name": "Meh",
                                     "cost": 5.1e6, "target": 5.2e6, "status": "bought"})
        self.fl.hist.st["PET_SLOW"] = (5, 0.5, 5.2e6, 5.2e6)
        for i in range(ahflip_script.MAX_AUCTIONS - 1):
            self.fl.led.items.append({"item_id": "X", "key": "X", "name": f"F{i}", "cost": 1, "status": "listed"})
        self.fl.sell_all()
        (placed, _, _), = self.fake.listed
        self.assertEqual(placed[1], "u-pet")                    # the Megalodon, though "Meh" was bought first

    def test_no_reprice_with_a_full_inventory(self):
        self._listed(7)
        self.fake.inv = {i: ("DIRT", f"d{i}", "Dirt") for i in range(36)}
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.7e6))
        self.assertEqual(self.fl.reprice_stale(), 0)
        self.assertEqual(self.fake.cancelled, [])

    def test_a_listing_the_api_never_matched_is_settled_from_the_menu(self):
        # seen 2026-12-17: a minion skin (no item uuid) and an upgrade never showed up as ours in the API; both
        # sold, but stayed "listed" for a day and held 2 of the 14 auction slots
        self.fake.inv.clear()
        self.it.update(item_uuid="", status="listed", listed_auction="", listed_price=1.8e6,
                       listed_at=time.time() - 3600)
        self.fake.auctions = [["PET", "", "[Lvl 64] Megalodon", "active"]]
        self.assertEqual(self.fl.claim_all(), 0)                # still up in Manage Auctions
        self.assertEqual(self.it["status"], "listed")
        self.fake.auctions = []                                 # sold (and claimed)
        self.assertEqual(self.fl.claim_all(), 0, "menu not reopened within UNMATCHED_RECHECK_SECS")
        self.it["menu_checked"] = 0
        self.assertEqual(self.fl.claim_all(), 1)
        self.assertEqual(self.it["status"], "sold")

    def test_claim_sold_and_expired(self):
        self.fake.inv.clear()                                   # everything is on the AH
        self.it.update(status="listed", listed_auction="A1", listed_price=1.8e6)
        it2 = {"item_uuid": "u-2", "item_id": "PET", "key": "K", "name": "Megalodon", "cost": 1e6,
               "status": "listed", "listed_auction": "A2", "listed_price": 2e6}
        it3 = {"item_uuid": "u-3", "item_id": "PET", "key": "K", "name": "Megalodon", "cost": 1e6,
               "status": "listed", "listed_auction": "A3", "listed_price": 2e6}
        it4 = {"item_uuid": "u-4", "item_id": "PET", "key": "K", "name": "Megalodon", "cost": 1e6,
               "status": "listed", "listed_auction": "A4", "listed_price": 2e6}
        self.fl.led.items += [it2, it3, it4]
        self.fake.auctions = [["PET", "u-pet", "[Lvl 64] Megalodon", "sold"], ["PET", "u-2", "[Lvl 64] Megalodon", "expired"],
                              ["PET", "u-3", "[Lvl 64] Megalodon", "active"]]    # (u-4: claimed by hand already)
        self.assertEqual(self.fl.claim_all(), 2)                # none of A1-A4 is live in the API
        self.assertEqual(sorted(self.fake.claimed), ["u-2", "u-pet"])
        self.assertEqual(self.it["status"], "sold")
        self.assertAlmostEqual(self.fl.led.realised, ahflip.net(1.8e6) - 1.35e6 + ahflip.net(2e6) - 1e6)
        self.assertEqual((it2["status"], it2["expired"]), ("bought", 1))   # came back: relist it
        self.assertEqual(it3["status"], "listed")               # still running (the API is behind)
        self.assertEqual(it4["status"], "sold")                 # gone from the menu: claimed elsewhere
        self.assertEqual(self.fake.collected, [], "one claim click, no per-auction views")

    def test_a_sale_in_chat_is_claimed_before_the_api_shows_it(self):
        self.fake.inv.clear()
        self.it.update(status="listed", listed_auction="A1", listed_price=1.8e6, name=" Megalodon")
        other = {"item_uuid": "u-9", "item_id": "PET", "key": "K", "name": "Squash Boots", "cost": 1e6,
                 "status": "listed", "listed_auction": "A9", "listed_price": 2e6}
        self.fl.led.items.append(other)
        self.fl.market = market(listing("PET_MEGALODON;EPIC;50-79", 1.8e6, uuid="A1", seller="me"),
                                listing("K", 2e6, uuid="A9", seller="me"))           # the API: both still up
        self.fake.auctions = [["PET", "u-pet", "[Lvl 64] Megalodon", "sold"]]          # (Squash Boots: not found)
        self.assertEqual(self.fl.claim_all(), 0)                # without the chat: waits for the API
        self.assertEqual(self.fl.claim_all({"megalodon", "squash boots"}), 1)
        self.assertEqual(self.it["status"], "sold")
        self.assertEqual(other["status"], "listed", "chat named it but the menu didn't show it: not settled")

class StuckAndSoldTest(SellTest):
    """Seen in game 2026-12-15: a listing that stopped half way left the item in the auction slot; and a sold
    auction's view has a Collect button that must not be taken as ours."""

    def test_item_left_in_the_auction_slot_is_listed_from_there(self):
        self.fake.placed = self.fake.inv.pop(5)                 # in the Create Auction slot, not the inventory
        self.fake.close = lambda: setattr(self.fake, "state", None)   # (the server keeps it there)
        self.assertTrue(self.fl.list_item(self.it, 1.8e6))
        self.assertEqual(len(self.fake.listed), 1)
        self.assertEqual(self.it["status"], "listed")

    def test_never_lists_your_own_item_of_the_same_kind(self):
        self.it["item_uuid"] = ""                               # a ledger entry with no uuid...
        self.fake.inv = {5: ("PET", "your-own-uuid", "[Lvl 100] Megalodon")}   # ...and your own one, with a uuid
        self.assertIsNone(self.fl.find_held(self.it))
        with self.assertRaises(RuntimeError):
            self.fl.list_item(self.it, 1.8e6)
        self.assertEqual(self.fake.listed, [])

    def test_not_held_anywhere(self):
        self.fake.inv.clear()
        with self.assertRaises(RuntimeError):
            self.fl.list_item(self.it, 1.8e6)

    def test_a_snipe_someone_else_got_is_not_booked(self):
        n = len(self.fl.led.items)
        pick = {"uuid": "gone", "item_id": "PET", "key": "K", "name": "x", "price": 1e6, "target": 2e6,
                "label": "x", "item_uuid": ""}
        with self.assertRaises(RuntimeError) as cm:
            self.fl.buy_flip(pick)
        self.assertIn("someone else", str(cm.exception))
        self.assertEqual(len(self.fl.led.items), n)
        self.assertEqual(self.fake.collected, [], "never clicks Collect on someone else's auction")


class ValueTest(unittest.TestCase):
    def test_mixed_sales_trust_the_low_end(self):
        # the Adaptive Belt*5: sold at 1.5m and 4m (different variants under one key); median 4m is not a value
        self.assertAlmostEqual(ahflip.sale_value(4.0e6, 1.5e6), 1.5e6 * ahflip.SPREAD_P25)
        self.assertEqual(ahflip.sale_value(2.28e6, 2.0e6), 2.28e6)     # a tight market: the median

    def test_recent_prices_win(self):
        h = FakeHist({})
        hist = ahflip.History.__new__(ahflip.History)
        hist.days, now = 3, time.time()
        old = [(now - 2 * 86400, 5e6)] * 20
        new = [(now - 3600, 3e6)] * ahflip.MIN_SALES
        hist.sales = {"K": old + new}
        hist.coverage_days = lambda: 3.0
        n, per_day, med, p25 = hist.stats("K")
        self.assertEqual((n, med), (20 + ahflip.MIN_SALES, 3e6))


class JudgeSnipeTest(unittest.TestCase):
    """What counts as a snipe: under its worth by enough for how slowly it sells."""

    def judge(self, price, nxt, stats, key="ITEM"):
        mk = market(listing(key, price, uuid="deal"), listing(key, nxt))
        return ahflip.judge_snipe(mk.cache["deal"], mk, FakeHist({key: stats}))

    def test_fast_seller_needs_little(self):
        # sells 100x a day at ~5m: needs ~9.5% -> 4m is plenty under
        f = self.judge(4.0e6, 5.1e6, (300, 100.0, 5e6, 4.9e6))
        self.assertIsNotNone(f)
        self.assertEqual(f.target, 5e6)                              # capped by the median

    def test_same_margin_on_a_slow_seller_is_not_enough(self):
        self.assertIsNone(self.judge(4.5e6, 5.1e6, (6, 2.0, 5e6, 4.9e6)))       # 7% ROI, sells twice a day

    def test_cheap_things_must_sell_fast(self):
        self.assertIsNone(self.judge(1.0e6, 3e6, (6, 1.0, 2.5e6, 2.4e6)))       # 1m item that sells once a day

    def test_dear_slow_item_with_a_big_return(self):
        # 80m item selling every other day, worth ~105m: +21m (26%) clears the lowered bar for big profits
        f = self.judge(80e6, 110e6, (6, 0.5, 105e6, 100e6))
        self.assertIsNotNone(f)
        self.assertGreater(f.profit, 20e6)

    def test_dear_slow_item_with_a_thin_margin(self):
        self.assertIsNone(self.judge(80e6, 110e6, (6, 0.5, 92e6, 90e6)))        # 11% on a slow seller

    def test_unbacked_is_never_a_snipe(self):
        self.assertIsNone(self.judge(1e6, 5e6, (2, 0.0, None, None)))           # only listings say it's cheap

    def test_roi_bar(self):
        self.assertAlmostEqual(ahflip.snipe_roi_needed(100, 1e6), 0.095)
        self.assertEqual(ahflip.snipe_roi_needed(0.1, 1e6), 0.25)
        self.assertGreaterEqual(ahflip.snipe_roi_needed(100, 10e6), 0.10)


def raw(uuid, key, price, seller="s"):
    return {"uuid": uuid, "bin": True, "starting_bid": price, "tier": "RARE", "item_name": key, "auctioneer": seller,
            "start": time.time() * 1000, "end": (time.time() + 86400) * 1000, "item_bytes": key}


class FeedTest(unittest.TestCase):
    """SnipeFeed against a fake API: learns the market on the first update, judges only new listings after."""

    def setUp(self):
        self.pages = {}
        self.upd = 1
        self._listing = ahflip.Market.listing
        ahflip.Market.listing = lambda mk, a: listing(a["item_bytes"], a["starting_bid"], uuid=a["uuid"],
                                                      seller=a["auctioneer"])
        self.hist = FakeHist({"HYPERION": (300, 20.0, 600e6, 590e6), "JUNK": (300, 50.0, 1e6, 1e6)})
        self.hist.update = lambda *a, **k: 0
        self.t = [1000.0]
        self.feed = ahflip.SnipeFeed({}, hist=self.hist, cofl=False, fetch_page=self.page,
                                     now=lambda: self.t[0], sleep=lambda s: self.t.__setitem__(0, self.t[0] + s))

    def tearDown(self):
        ahflip.Market.listing = self._listing

    def page(self, p):
        return {"lastUpdated": self.upd, "totalPages": 2, "auctions": self.pages.get(p, [])}

    def test_first_read_learns_then_new_deals_are_queued(self):
        self.pages = {0: [raw("a1", "HYPERION", 610e6), raw("old-deal", "HYPERION", 560e6)],
                      1: [raw("a2", "HYPERION", 620e6), raw("j", "JUNK", 1e6)]}
        self.feed.poll()
        self.assertTrue(self.feed.primed)
        self.assertTrue(self.feed.deals.empty(), "listings already there aren't snipes")
        self.feed.poll()                                   # no new update yet: just waits
        self.assertEqual(self.feed.updates, 1)
        self.t[0] += 60
        self.upd = 2
        self.pages[1] = self.pages[1] + [raw("new", "HYPERION", 480e6), raw("j2", "JUNK", 0.9e6)]
        self.feed.poll()
        self.assertEqual(self.feed.updates, 2)
        found, f = self.feed.deals.get_nowait()
        self.assertEqual(f.listing.uuid, "new")
        self.assertTrue(self.feed.deals.empty(), "the 0.9m junk isn't worth sniping")
        self.assertIn("new", self.feed.market.cache)

    def test_budget_and_own_listings(self):
        self.feed.me = "me"
        self.feed.budget = lambda: 100e6
        self.pages = {0: [raw("a1", "HYPERION", 610e6)]}
        self.feed.poll()
        self.t[0] += 60
        self.upd = 2
        self.pages[0] = self.pages[0] + [raw("dear", "HYPERION", 480e6), raw("mine", "HYPERION", 50e6, seller="me")]
        self.feed.poll()
        self.assertTrue(self.feed.deals.empty())


class _Deal:
    def __init__(self, name, price, profit, roi, per_day, key=None):
        self.listing = types.SimpleNamespace(name=name, price=price, key=key or name, uuid=name)
        self.profit, self.roi, self.per_day = profit, roi, per_day
        self.target = price + profit
        self.hold_h = 24 / per_day

    def to_json(self):
        return {"name": self.listing.name}


class _FakeFeed:
    def __init__(self):
        import queue
        self.deals = queue.Queue()
        self.market, self.cofl = None, None
        self.primed, self.updates, self.stopped = True, 1, False

    def is_alive(self):
        return True

    def stop(self):
        self.stopped = True


class _FakeFlipper:
    def __init__(self, gui, events):
        self.gui = types.SimpleNamespace(screen=lambda: None, close=lambda: None)
        self.led = types.SimpleNamespace(tied_up=lambda: 0.0, realised=0.0, items=[], save=lambda: None,
                                         open_items=lambda: [])
        self.F, self.neu, self.hist, self.me = ahflip, {}, None, "me"
        self.bought, self.calls, self.fail = [], [], None

    def sync_listings(self):
        self.calls.append("sync")

    def claim_all(self, names=()):
        self.calls.append(("claim", sorted(names)) if names else "claim")

    def reprice_stale(self):
        self.calls.append("reprice")

    def swap_slow(self):
        self.calls.append("swap")

    def sell_all(self):
        self.calls.append("sell")

    def buy_flip(self, pick):
        if self.fail:
            raise self.fail
        self.bought.append(pick["name"])
        return True


class SnipeSuperTest(unittest.TestCase):
    def test_super_deal_bar(self):
        ok = ahflip.snipe_super
        self.assertTrue(ok(_Deal("Goldor's Boots", 3.1e6, 3.66e6, 1.18, 38.5)))
        self.assertTrue(ok(_Deal("Necron's Leggings", 14.3e6, 8.0e6, 0.56, 193.5)))
        self.assertFalse(ok(_Deal("Megalodon", 26e6, 3.1e6, 0.12, 46)))        # ROI too low
        self.assertFalse(ok(_Deal("Monkey", 18.8e6, 9e6, 0.48, 3.0)))          # too slow for its price
        self.assertFalse(ok(_Deal("cheap", 1e6, 1.5e6, 1.5, 50)))              # profit under 2m
        self.assertFalse(ok(_Deal("Katana", 52e6, 30e6, 0.58, 78)))            # 50m+: never while full


class SniperTest(unittest.TestCase):
    def setUp(self):
        self._fl, self._purse = ahflip_script.Flipper, ahflip_script.purse
        ahflip_script.Flipper = _FakeFlipper
        ahflip_script.purse = lambda: 50_000_000
        self.feed = _FakeFeed()
        self.sn = ahflip_script.Sniper(None, None, 20_000_000, feed=self.feed)
        self.sn.fl.F = types.SimpleNamespace(snipe_rate=lambda f: f.profit / (f.hold_h / 24 + 0.25),
                                             snipe_super=lambda f: f.roi >= 1.0)

    def tearDown(self):
        ahflip_script.Flipper, ahflip_script.purse = self._fl, self._purse

    def test_buys_the_best_deals_first_and_lists_them(self):
        now = time.time()
        for d in (_Deal("ok", 2e6, 1e6, 0.5, 2), _Deal("best", 5e6, 3e6, 0.6, 10), _Deal("good", 3e6, 1e6, 0.33, 20),
                  _Deal("stale", 1e6, 9e6, 9.0, 50), _Deal("too dear", 30e6, 9e6, 0.3, 50)):
            self.feed.deals.put((now - (200 if d.listing.name == "stale" else 1), d))
        self.assertTrue(self.sn.hot())
        self.sn.snipe_now()
        self.assertEqual(self.sn.fl.bought, ["best", "good"])         # 2 per interrupt, best profit per day first
        self.assertEqual(self.sn.fl.calls, ["sell"])
        self.assertFalse(self.sn.hot())
        self.assertEqual(ahshop.CLICK_WAIT, (0.35, 0.9), "normal click pace restored")

    def test_housekeeping(self):
        self.sn.step()
        self.assertEqual(self.sn.fl.calls, ["sync", "claim", "reprice", "sell", "swap"])
        self.assertFalse(self.sn.due())

    def test_an_error_turns_sniping_off_not_the_trader(self):
        self.sn.fl.fail = ValueError("menu changed")
        self.feed.deals.put((time.time(), _Deal("x", 1e6, 2e6, 2.0, 10)))
        self.sn.snipe_now()
        self.assertTrue(self.sn.off)
        self.assertTrue(self.feed.stopped)
        self.feed.deals.put((time.time(), _Deal("y", 1e6, 2e6, 2.0, 10)))
        self.assertFalse(self.sn.hot())

    def test_end_stops_the_trader(self):
        self.sn.fl.fail = ahshop.Stop()
        self.feed.deals.put((time.time(), _Deal("x", 1e6, 2e6, 2.0, 10)))
        import bzauto
        with self.assertRaises(bzauto.Stop):
            self.sn.snipe_now()

    def test_pauses_while_bought_items_pile_up(self):
        self.sn.fl.led.items = [{"status": "bought"}] * ahflip_script.SNIPE_MAX_WAITING + [{"status": "listed"}]
        self.sn.step()
        self.assertIn("waiting", self.sn.paused)
        self.assertEqual(self.sn.budget(), 0.0)                       # the feed queues nothing
        self.feed.deals.put((time.time(), _Deal("x", 1e6, 2e6, 2.0, 10)))
        self.sn.snipe_now()
        self.assertEqual(self.sn.fl.bought, [])
        self.sn.fl.led.items = [{"status": "bought"}, {"status": "sold"}]   # listed / sold: resumes
        self.sn.step()
        self.assertIsNone(self.sn.paused)
        self.assertGreater(self.sn.budget(), 0)

    def test_slots_full_only_super_deals(self):
        self.sn.fl.led.items = [{"status": "listed"}] * (ahflip_script.MAX_AUCTIONS - 1) + [{"status": "bought"}]
        self.sn.step()
        self.assertTrue(self.sn.strict)
        self.assertIsNone(self.sn.paused)
        now = time.time()
        self.feed.deals.put((now, _Deal("meh", 2e6, 1e6, 0.5, 20)))
        self.feed.deals.put((now, _Deal("super", 2e6, 3e6, 1.5, 20)))
        self.sn.snipe_now()
        self.assertEqual(self.sn.fl.bought, ["super"])
        self.sn.fl.led.items = [{"status": "listed"}] * 5
        self.sn.step()
        self.assertFalse(self.sn.strict)

    def test_pauses_when_the_inventory_is_nearly_full(self):
        self.sn.fl.gui.inventory = lambda: [None] * (37 - ahflip_script.SNIPE_MIN_FREE_SLOTS)
        self.sn.step()
        self.assertIn("inventory", self.sn.paused)
        self.sn.fl.gui.inventory = lambda: [None] * 10
        self.sn.step()
        self.assertIsNone(self.sn.paused)

    def test_a_sale_in_chat_is_claimed_a_few_seconds_later(self):
        self.sn.on_auction_chat("[Auction] Someone bought Gold Claws for 3,000,000 coins CLICK")   # (no rank)
        self.sn.on_auction_chat("[Auction] [VIP+] Fallen bought Ancient Shadow Assassin Chestplate ✪✪✪✪ "
                                "for 11,000,000 coins CLICK")
        self.sn.on_auction_chat("[Auction] Someone is outbidding you")                         # not a sale
        self.assertEqual(self.sn.sales, {"gold claws", "ancient shadow assassin chestplate"})
        self.assertFalse(self.sn.hot(), "not instantly")
        self.sn.sale_at = time.time() - 1
        self.assertTrue(self.sn.hot())
        self.sn.snipe_now()
        self.assertEqual(self.sn.fl.calls, [("claim", ["ancient shadow assassin chestplate", "gold claws"]), "sell"])
        self.assertFalse(self.sn.hot())

    def test_bzauto_passes_auction_chat_to_the_sniper(self):
        import bzauto
        got = []
        t = types.SimpleNamespace(ah=types.SimpleNamespace(on_auction_chat=got.append), stash_at=0,
                                  on_chat=lambda x: None, check_chat=lambda x: None)
        bzauto.Trader.route_chat(t, "[Auction] X bought Y for 1,000,000 coins CLICK")
        self.assertEqual(got, ["[Auction] X bought Y for 1,000,000 coins CLICK"])

    def test_bzauto_leaves_its_cycle_only_at_a_safe_point(self):
        import bzauto
        t = types.SimpleNamespace(snipe_check=lambda: True, pausing=False)
        with self.assertRaises(bzauto.SnipeNow):
            bzauto.Trader.safe_point(t)
        t.pausing = True                                              # you're using the game: never
        bzauto.Trader.safe_point(t)


if __name__ == "__main__":
    unittest.main()
