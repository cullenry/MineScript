"""Offline tests for bz/ah.py (item decoding, Farming Fortune model, planner) and scripts/ahshop.py (the buy flow
against a fake Auction House GUI). Run from bazaar/: python -m unittest -v test_ahshop
"""
import base64
import gzip
import io
import json
import os
import struct
import sys
import tempfile
import time
import types
import unittest

import test_farm_sim  # noqa: F401  (installs the fake minescript/java modules and puts scripts/ on sys.path)
import ahshop          # noqa: E402
import bzgui           # noqa: E402
from bz import ah      # noqa: E402

M = sys.modules["minescript"]


# ---------------------------------------------------------------- NBT writer for test items
def _s(v):
    b = v.encode()
    return struct.pack(">H", len(b)) + b


def _tag(name, v):
    if isinstance(v, dict):
        body = b"".join(_tag(k, x) for k, x in v.items()) + b"\x00"
        return b"\x0a" + _s(name) + body
    if isinstance(v, str):
        return b"\x08" + _s(name) + _s(v)
    if isinstance(v, int):
        return b"\x03" + _s(name) + struct.pack(">i", v)
    if isinstance(v, list):          # list of compounds
        body = b"".join(b"".join(_tag(k, x) for k, x in it.items()) + b"\x00" for it in v)
        return b"\x09" + _s(name) + b"\x0a" + struct.pack(">i", len(v)) + body
    raise TypeError(v)


def item_bytes(extra, count=1):
    root = _tag("", {"i": [{"id": 1, "Count": count, "tag": {"ExtraAttributes": extra}}]})
    return base64.b64encode(gzip.compress(root)).decode()


class DecodeTest(unittest.TestCase):
    def test_decode_roundtrip(self):
        ea = ah.decode_item(item_bytes({"id": "LOTUS_BELT", "modifier": "squeaky", "rarity_upgrades": 1,
                                        "enchantments": {"pesterminator": 3}}))
        self.assertEqual(ea["id"], "LOTUS_BELT")
        self.assertEqual(ea["modifier"], "squeaky")
        self.assertEqual(ea["enchantments"]["pesterminator"], 3)
        self.assertEqual(ah.decode_item("garbage"), {})


def auction(item_id, price, tier="RARE", name=None, **extra):
    ea = {"id": item_id, **extra}
    return ah.Auction("u-" + item_id + str(price), item_id, name or item_id, tier, float(price), True,
                      time.time() + 3600, "s", ea)


NEU = {
    "reforgestones": {"SQUEAKY_TOY": {"reforgeName": "Squeaky", "reforgeStats": {"RARE": {"farming_fortune": 6}},
                                      "reforgeCosts": {"RARE": 10000}},
                      "SKYMART_BROCHURE": {"reforgeName": "Bustling", "reforgeStats": {"UNCOMMON": {"farming_fortune": 2}},
                                           "reforgeCosts": {"UNCOMMON": 5000}}},
    "reforges": {},
    "petnums": {"MOOSHROOM_COW": {"LEGENDARY": {"1": {"statNums": {"FARMING_FORTUNE": 1}, "otherNums": []},
                                                "100": {"statNums": {"FARMING_FORTUNE": 100}, "otherNums": []}}}},
    "pets": {"pet_levels": [100] * 200, "pet_rarity_offset": {"LEGENDARY": 20}},
    "lore_ff": {"MELON_HELMET": [15.0, 20, 0]},
}
STATS = {"LOTUS_BELT": {"ff": 5.0, "farming": 10, "garden": 3}, "PUMPKIN_CHESTPLATE": {"ff": 15.0, "farming": 15, "garden": 0},
         "FARMER_BOOTS": {"ff": 0.0, "farming": 18, "garden": 0}}


class ModelTest(unittest.TestCase):
    def setUp(self):
        prods = {"SQUEAKY_TOY": types.SimpleNamespace(ask=70000.0), "SKYMART_BROCHURE": types.SimpleNamespace(ask=390000.0)}
        self.model = ah.Model(NEU, STATS, prods, farming=17, garden=4)

    def test_reforge_and_level_boots(self):
        self.assertEqual(self.model.ff(auction("LOTUS_BELT", 1, modifier="squeaky")), 11)
        self.assertEqual(self.model.ff(auction("LOTUS_BELT", 1)), 5)
        self.assertEqual(self.model.ff(auction("FARMER_BOOTS", 1, tier="UNCOMMON")), 17)       # +1 per Farming level
        self.assertFalse(self.model.usable(auction("FARMER_BOOTS", 1)))                         # needs Farming 18
        self.assertEqual(self.model.stats["MELON_HELMET"]["ff"], 15)                            # filled from lore

    def test_pesterminator_and_pet(self):
        self.assertEqual(self.model.ff(auction("PUMPKIN_CHESTPLATE", 1, tier="UNCOMMON",
                                               enchantments={"pesterminator": 2})), 19)
        pet = auction("PET", 1, tier="LEGENDARY",
                      petInfo=json.dumps({"type": "MOOSHROOM_COW", "tier": "LEGENDARY", "exp": 100 * 99, "heldItem": "GREEN_BANDANA"}))
        self.assertEqual(self.model.ff(pet), 100 + 16)        # L100 + bandana at Garden 4

    def test_diy_reforge(self):
        sid, extra, ff, _, mod = self.model.diy(auction("LOTUS_BELT", 300000), "equipment")
        self.assertEqual(sid, "SQUEAKY_TOY")
        self.assertEqual(extra, 80000)
        self.assertEqual(ff, 11)
        self.assertIsNone(self.model.diy(auction("LOTUS_BELT", 300000, modifier="squeaky"), "equipment"))


class PlanTest(unittest.TestCase):
    def pick(self, kind, cost, ff, held=""):
        a = auction("PET" if kind == "pet" else "X", cost, petInfo=json.dumps({"heldItem": held}) if held else "{}")
        return ah.Pick(a, kind, ff, cost, True)

    def test_budget_and_one_per_slot(self):
        picks = {"belt": [self.pick("belt", 300e3, 8), self.pick("belt", 400e3, 11)],
                 "pet": [self.pick("pet", 7e6, 97, "GREEN_BANDANA")],
                 "pet item": [self.pick("pet item", 150e3, 16)],
                 "chestplate": [self.pick("chestplate", 600e3, 15)]}
        got = ah.plan(picks, 8.5e6)
        kinds = [p.kind for p in got]
        self.assertEqual(sorted(kinds), ["belt", "chestplate", "pet"])     # the pet already carries a bandana
        self.assertLessEqual(sum(p.cost for p in got), 8.5e6)
        self.assertEqual(next(p for p in got if p.kind == "belt").ff, 11)
        small = ah.plan(picks, 1e6)
        self.assertEqual(sorted(p.kind for p in small), ["belt", "pet item"])


# ---------------------------------------------------------------- fake Auction House for the buy flow
def S(index, name, sb_id="", lore=()):
    return bzgui.Slot(index, name, 1, sb_id, list(lore))


class FakeAH:
    """/viewauction -> BIN Auction View -> Buy Item Right Now -> Confirm Purchase -> Confirm -> chat; then Collect."""

    def __init__(self, eq, price=400000, item_id="LOTUS_BELT", listed_price=None, purse=10e6):
        self.eq, self.price, self.item_id, self.purse = eq, price, item_id, purse
        self.listed = listed_price if listed_price is not None else price
        self.state, self.sold, self.collected, self.clicks = None, False, False, []

    def execute(self, cmd):
        assert cmd.startswith("/viewauction "), cmd
        self.state = "view"

    def screen(self):
        if self.state == "view":
            if self.sold:
                slots = [S(13, "Squeaky Peony Belt", self.item_id), S(31, "Collect Auction", "")]
            elif self.purse < self.listed:
                slots = [S(13, "Squeaky Peony Belt", self.item_id),
                         S(31, "Buy Item Right Now", "", [f"Price: {self.listed:,.0f} coins", "You can't afford this!"])]
            else:
                slots = [S(13, "Squeaky Peony Belt", self.item_id, ["Farming Fortune: +11"]),
                         S(31, "Buy Item Right Now", "", [f"Price: {self.listed:,.0f} coins", "Click to purchase!"])]
            return bzgui.Screen("container", "x", "BIN Auction View", 1, slots)
        if self.state == "confirm":
            return bzgui.Screen("container", "x", "Confirm Purchase", 2,
                                [S(11, "Confirm", "", [f"Cost: {self.listed:,.0f} coins"]), S(13, "Squeaky Peony Belt", self.item_id),
                                 S(15, "Cancel", "")])
        return None

    def click(self, idx, button=0, shift=False):
        self.clicks.append((self.state, idx))
        if self.state == "view" and idx == 31 and not self.sold:
            self.state = "confirm"
        elif self.state == "view" and idx == 31 and self.sold:
            self.collected = True
            self.state = None
        elif self.state == "confirm" and idx == 11:
            self.sold = True
            self.state = None
            self.eq.q.put(types.SimpleNamespace(type="chat", message=f"You purchased Squeaky Peony Belt for {self.listed:,.0f} coins!"))

    def close(self):
        self.state = None

    def key_down(self, code):
        return False


class BuyTest(unittest.TestCase):
    def setUp(self):
        self.eq = test_farm_sim.FakeEQ()
        self._orig = (getattr(M, "execute", None), ahshop.human, ahshop.time.sleep, ahshop.LOG_FILE)
        ahshop.human = lambda lo, hi: 0.0
        ahshop.LOG_FILE = os.path.join(tempfile.mkdtemp(), "ahshop.log")
        ahshop.OPEN_TIMEOUT = 0.5

    def tearDown(self):
        M.execute, ahshop.human, _, ahshop.LOG_FILE = self._orig

    def run_buy(self, ah_, pick, max_over=1.0):
        M.execute = ah_.execute
        shop = ahshop.Shop(ah_, self.eq)
        return shop.buy(pick, max_over)

    PICK = {"uuid": "abc", "item_id": "LOTUS_BELT", "price": 400000, "label": "Squeaky Peony Belt", "name": "x", "diy": ""}

    def test_buys_and_collects(self):
        fake = FakeAH(self.eq)
        self.assertTrue(self.run_buy(fake, self.PICK))
        self.assertTrue(fake.sold)
        self.assertTrue(fake.collected)
        self.assertEqual(fake.clicks, [("view", 31), ("confirm", 11), ("view", 31)])

    def test_buy_without_collecting(self):
        fake = FakeAH(self.eq)
        M.execute = fake.execute
        self.assertTrue(ahshop.Shop(fake, self.eq).buy(self.PICK, 1.0, collect=False))
        self.assertTrue(fake.sold)
        self.assertFalse(fake.collected)
        self.assertEqual(fake.clicks, [("view", 31), ("confirm", 11)])

    def test_chat_from_game_log(self):
        import bzauto
        path = os.path.join(tempfile.mkdtemp(), "latest.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[21:00:00] [Render thread/INFO]: [System] [CHAT] old line\n")
        old, bzauto.GAME_LOG = bzauto.GAME_LOG, path
        try:
            shop = ahshop.Shop(FakeAH(self.eq), self.eq)
            with open(path, "a", encoding="utf-8") as f:
                f.write("[21:11:28] [Render thread/INFO]: [System] [CHAT] \u00a7aYou purchased Rooted Peony Belt for 200,000 coins!\n"
                        "[21:11:28] [Render thread/INFO]: [System] [CHAT] \u00a76[ahshop]\u00a7r buying x\n")
            shop.log_read = 0
            shop.pump()
            self.assertEqual(shop.chat, ["You purchased Rooted Peony Belt for 200,000 coins!"])
        finally:
            bzauto.GAME_LOG = old

    def test_price_went_up(self):
        fake = FakeAH(self.eq, listed_price=500000)
        with self.assertRaisesRegex(RuntimeError, "price is now"):
            self.run_buy(fake, self.PICK)
        self.assertFalse(fake.sold)
        self.assertEqual(fake.clicks, [])

    def test_wrong_item(self):
        fake = FakeAH(self.eq, item_id="LOTUS_NECKLACE")
        with self.assertRaisesRegex(RuntimeError, "doesn't show"):
            self.run_buy(fake, self.PICK)
        self.assertEqual(fake.clicks, [])

    def test_cant_afford(self):
        fake = FakeAH(self.eq, purse=100)
        with self.assertRaisesRegex(RuntimeError, "afford"):
            self.run_buy(fake, self.PICK)
        self.assertEqual(fake.clicks, [])


if __name__ == "__main__":
    unittest.main()
