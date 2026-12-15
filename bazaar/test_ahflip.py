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

    def execute(self, cmd):
        if cmd == "/ah":
            self.state = "home"
        elif cmd.startswith("/viewauction "):
            self.state = ("view", cmd.split()[1])

    def screen(self):
        st = self.state
        if st == "home":
            return bzgui.Screen("container", "x", "Auction House", 1, [S(11, "Auctions Browser"), S(15, "Create Auction")], 54)
        if st == "create":
            slots = [S(31, "Item Price", "", [f"Price: {self.price:,} coins"]), S(33, "Duration", "", [f"Duration: {self.dur}"]),
                     S(29, "Create BIN Auction", "", ["Click to create!"])]
            if self.placed:
                sb, u, name = self.placed
                slots.append(S(13, name, sb, [], u))
            return bzgui.Screen("container", "x", "Create BIN Auction", 2, slots, 54)
        if st == "sign":
            return bzgui.Screen("sign", "Sign", "")
        if st == "duration":
            return bzgui.Screen("container", "x", "Auction Duration", 3,
                                [S(10, "1 Hour"), S(11, "6 Hours"), S(12, "12 Hours"), S(13, "24 Hours"), S(14, "2 Days")], 54)
        if st == "confirm":
            return bzgui.Screen("container", "x", "Confirm BIN Auction", 4, [S(11, "Confirm"), S(15, "Cancel")], 54)
        if isinstance(st, tuple):
            return bzgui.Screen("container", "x", "BIN Auction View", 5, [S(13, "x", "PET"), S(31, "Collect Auction")], 54)
        return None

    def inventory(self):
        return [S(i, n, sb, [], u) for i, (sb, u, n) in self.inv.items()]

    def click(self, idx, button=0, shift=False):
        st = self.state
        if st == "home" and idx == 15:
            self.state = "create"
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
            self.state = None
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

    def test_floor(self):
        self.it["cost"] = 1.9e6                                 # the market fell under what we paid
        price = self.fl.target_for(self.it)
        self.assertGreaterEqual(ahflip.net(price), 1.9e6 * 1.02 - 1)

    def test_claim_sold_and_expired(self):
        self.it.update(status="listed", listed_auction="A1", listed_price=1.8e6)
        self.fake.inv.clear()                                   # it's on the AH, not in the inventory
        self.assertEqual(self.fl.claim_all(), 1)                # A1 isn't live any more and the item didn't come back
        self.assertEqual(self.it["status"], "sold")
        self.assertAlmostEqual(self.fl.led.realised, ahflip.net(1.8e6) - 1.35e6)
        # an expired one: collecting brings the item back
        it2 = {"item_uuid": "u-pet", "item_id": "PET", "key": "K", "name": "Megalodon", "cost": 1e6,
               "status": "listed", "listed_auction": "A2", "listed_price": 2e6}
        self.fl.led.items.append(it2)
        orig = self.fake.click

        def click(idx, button=0, shift=False):
            if isinstance(self.fake.state, tuple) and self.fake.state[1] == "A2" and idx == 31:
                self.fake.inv[5] = ("PET", "u-pet", "[Lvl 64] Megalodon")
            orig(idx, button, shift)
        self.fake.click = click
        self.fl.claim_all()
        self.assertEqual(it2["status"], "bought")
        self.assertEqual(it2["expired"], 1)


class _Deal:
    def __init__(self, name, price, profit, roi, per_day):
        self.listing = types.SimpleNamespace(name=name, price=price)
        self.profit, self.roi, self.per_day = profit, roi, per_day

    def to_json(self):
        return {"name": self.listing.name}


class _FakeFlipper:
    def __init__(self, gui, events):
        self.gui = types.SimpleNamespace(screen=lambda: None, close=lambda: None)
        self.led = types.SimpleNamespace(tied_up=lambda: 0.0, realised=0.0, items=[], save=lambda: None)
        self.bought, self.calls, self.fail = [], [], None
        self.deals = []

    def refresh(self):
        self.calls.append("refresh")
        if self.fail:
            raise self.fail

    def claim_all(self):
        self.calls.append("claim")

    def sell_all(self):
        self.calls.append("sell")

    def flips(self, budget, auto=False):
        return self.deals

    def buy_flip(self, pick):
        self.bought.append(pick["name"])
        return True


class SniperTest(unittest.TestCase):
    def setUp(self):
        self._fl, self._purse = ahflip_script.Flipper, ahflip_script.purse
        ahflip_script.Flipper = _FakeFlipper
        ahflip_script.purse = lambda: 50_000_000

    def tearDown(self):
        ahflip_script.Flipper, ahflip_script.purse = self._fl, self._purse

    def test_only_really_good_deals(self):
        sn = ahflip_script.Sniper(None, None, 20_000_000)
        sn.fl.deals = [_Deal("ok deal", 2_000_000, 300_000, 0.15, 5),      # profit under 500k
                       _Deal("great", 5_000_000, 1_500_000, 0.30, 4),
                       _Deal("too dear", 30_000_000, 6_000_000, 0.2, 4)]   # over the cap
        sn.step()
        self.assertEqual(sn.fl.bought, ["great"])
        self.assertEqual(sn.fl.calls, ["refresh", "claim", "sell", "sell"])
        self.assertFalse(sn.due())                                         # next look minutes away

    def test_an_error_turns_it_off_not_the_trader(self):
        sn = ahflip_script.Sniper(None, None, 20_000_000)
        sn.fl.fail = ValueError("menu changed")
        sn.step()
        self.assertTrue(sn.off)
        self.assertFalse(sn.due())

    def test_end_stops_the_trader(self):
        sn = ahflip_script.Sniper(None, None, 20_000_000)
        sn.fl.fail = ahshop.Stop()
        import bzauto
        with self.assertRaises(bzauto.Stop):
            sn.step()


if __name__ == "__main__":
    unittest.main()
