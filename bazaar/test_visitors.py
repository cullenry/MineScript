"""Offline tests for scripts/visitors.py: offer and tab-list parsing, plus a whole serve against a fake barn (a visitor
NPC with a CLICK tag, a fake offer menu, fake sacks for /gfs) on a fake clock. Run from bazaar/:
python -m unittest -v test_visitors
"""
import math
import os
import sys
import tempfile
import types
import unittest

import test_farm_sim  # noqa: F401  (fake minescript/java, scripts/ on sys.path)
import bzauto         # noqa: E402
import bzgui          # noqa: E402
import visitors       # noqa: E402

M = sys.modules["minescript"]
visitors.LOG_FILE = os.path.join(tempfile.mkdtemp(), "visitors.log")

LORE = ["Items Required:", " Enchanted Carrot x64", "", "Rewards:", " +5 Garden Experience", " +1,234 Farming XP",
        " +12 Brass", " +5 Bits", " Flowering Bouquet", "", "Click to give!"]


class ParseTest(unittest.TestCase):
    def test_offer(self):
        items, rw = visitors.parse_offer(LORE)
        self.assertEqual(items, [("Enchanted Carrot", 64)])
        self.assertEqual((rw["garden_xp"], rw["farming_xp"], rw["brass"], rw["bits"]), (5, 1234, 12, 5))
        self.assertEqual(rw["other"], ["Flowering Bouquet"])

    def test_two_items_and_copper(self):
        items, rw = visitors.parse_offer(["Items Required:", "Wheat x1,600", "Enchanted Potato x3", "Rewards:", "+20 Copper"])
        self.assertEqual(items, [("Wheat", 1600), ("Enchanted Potato", 3)])
        self.assertEqual(rw["brass"], 20)
        _, rw = visitors.parse_offer(["Rewards:", "+1.2k Farming XP", "+4 Garden Experience"])
        self.assertEqual((rw["farming_xp"], rw["garden_xp"]), (1200, 4))

    def test_tab(self):
        self.assertEqual(visitors.parse_tab(["Area: Garden", "Visitors: (3)", " Jacob"]), 3)
        self.assertIsNone(visitors.parse_tab(["Area: Hub"]))


class Clock:
    def __init__(self, world):
        self.w = world

    def time(self):
        return self.w.t

    def sleep(self, s):
        self.w.advance(max(s, 0.0))

    def strftime(self, *a):
        return "t"


class Barn:
    """The player at (30, 70, 0) on the barn plot; one visitor NPC at (20, 70, 5)."""

    def __init__(self, sacks=200, price=240.0, want=64):
        self.t = 1000.0
        self.pos = [30.0, 70.0, 0.0]
        self.rot = [0.0, 0.0]
        self.keys = {"forward": False, "use": False, "jump": False}
        self.body = types.SimpleNamespace(cls="Villager", name="Villager", custom="", uuid="npc-7f3a",
                                          position=(20.0, 70.0, 5.0))
        self.sacks = {"ENCHANTED_CARROT": sacks}
        self.inv = {}
        self.want, self.open, self.accepted, self.clicks = want, False, False, []
        self.products = {"ENCHANTED_CARROT": types.SimpleNamespace(ask=price, bid=price - 5)}
        self.names = {"ENCHANTED_CARROT": "Enchanted Carrot", "CARROT_ITEM": "Carrot"}
        self.commands = []

    def advance(self, dt):
        while dt > 0:
            step = min(dt, 0.05)
            self.t += step
            dt -= step
            if self.keys["forward"]:
                yaw = math.radians(self.rot[0])
                nx, nz = self.pos[0] - math.sin(yaw) * 4.3 * step, self.pos[2] + math.cos(yaw) * 4.3 * step
                bx, _, bz = self.body.position
                if math.hypot(nx - bx, nz - bz) > 0.6:          # can't walk through the NPC
                    self.pos[0], self.pos[2] = nx, nz

    # the in-game entity scan
    def scan(self, radius):
        def stand(text, pos):
            return types.SimpleNamespace(cls="ArmorStand", custom=text, name="Armor Stand", uuid=f"s-{text}", position=pos)
        sam = types.SimpleNamespace(cls="RemotePlayer", custom="", name="x", uuid="sam", position=(25.0, 70.0, -3.0))
        out = [sam, stand("CLICK", (25.0, 72.3, -3.0)), stand("Sam", (25.0, 72.6, -3.0)),
               stand("Visitor's Logbook", (24.0, 71.0, -6.0))]
        if not self.accepted:
            bx, by, bz = self.body.position
            out += [self.body, stand("CLICK", (bx, by + 2.3, bz)), stand("Leatherworker Liam", (bx, by + 2.6, bz))]
        return out

    def targeted(self, reach=4):
        px, py, pz = self.pos
        ey = py + 1.62
        yaw, pitch = map(math.radians, self.rot)
        d = (-math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch))
        bx, by, bz = self.body.position
        for i in range(1, 41):
            k = i * reach / 40
            x, y, z = px + d[0] * k, ey + d[1] * k, pz + d[2] * k
            if math.hypot(x - bx, z - bz) < 0.4 and by <= y <= by + 1.8:
                return self.body
        return None

    def press_use(self, on):
        if on and not self.keys["use"] and self.targeted() is not None and not self.accepted:
            self.open = True
        self.keys["use"] = on

    def execute(self, cmd):
        self.commands.append(cmd)
        if cmd.startswith("/gfs "):
            _, item, n = cmd.split(" ")
            if item == "ENCHANTED_CARROT":
                take = min(int(n), self.sacks["ENCHANTED_CARROT"])
                self.sacks["ENCHANTED_CARROT"] -= take
                self.inv["ENCHANTED_CARROT"] = self.inv.get("ENCHANTED_CARROT", 0) + take

    # gui
    def screen(self):
        if not self.open:
            return None
        return bzgui.Screen("container", "x", "Jacob", 1,
                            [bzgui.Slot(29, "Accept Offer", 1, "", [l.replace("x64", f"x{self.want}") for l in LORE]),
                             bzgui.Slot(33, "Refuse Offer", 1, "", [])])

    def inventory(self):
        return [bzgui.Slot(i, self.names[k], v, k, []) for i, (k, v) in enumerate(self.inv.items()) if v > 0]

    def click(self, idx, button=0, shift=False):
        self.clicks.append(idx)
        if idx == 29 and self.inv.get("ENCHANTED_CARROT", 0) >= self.want:
            self.inv["ENCHANTED_CARROT"] -= self.want
            self.accepted = True
            self.open = False

    def close(self):
        self.open = False

    def wait_for(self, pred, timeout=5.0, poll=0.1):
        end = self.t + timeout
        while self.t < end:
            s = self.screen()
            if pred(s):
                return s
            self.advance(poll)
        return None


def install(b):
    clock = Clock(b)
    visitors.time = clock
    bzauto.time = clock
    M.player = lambda: types.SimpleNamespace(name="me", position=tuple(b.pos))
    M.player_orientation = lambda: tuple(b.rot)
    M.player_set_orientation = lambda y, p: b.rot.__setitem__(slice(None), [y, p])
    M.player_get_targeted_entity = b.targeted
    M.player_press_forward = lambda on: b.keys.__setitem__("forward", on)
    M.player_press_jump = lambda on: b.keys.__setitem__("jump", on)
    M.player_press_use = b.press_use
    M.execute = b.execute
    M.echo = lambda *a: None
    v = visitors.Visitors(b, clock.sleep, None, buy=False, names=b.names, products=b.products)
    v.scan = b.scan
    return v


class ServeTest(unittest.TestCase):
    def tearDown(self):
        import time as _t
        visitors.time = _t
        bzauto.time = _t

    def test_serves_from_sacks(self):
        b = Barn()
        v = install(b)
        self.assertEqual(v.serve(), 1)
        self.assertTrue(b.accepted)
        self.assertIn("/gfs ENCHANTED_CARROT 64", b.commands)
        self.assertEqual(b.sacks["ENCHANTED_CARROT"], 136)
        self.assertEqual(b.inv["ENCHANTED_CARROT"], 0)
        self.assertEqual(v.got["garden_xp"], 5)
        self.assertFalse(any(b.keys.values()))

    def test_finds_villager_visitor_not_sam(self):
        b = Barn()
        v = install(b)
        found = v.find()
        self.assertEqual([(n, body.uuid) for n, body in found], [("Leatherworker Liam", "npc-7f3a")])

    def test_too_expensive_is_left(self):
        b = Barn(price=2_000_000)
        v = install(b)
        self.assertEqual(v.serve(), 0)
        self.assertFalse(b.accepted)
        self.assertEqual(b.clicks, [])
        self.assertFalse(any(c.startswith("/gfs") for c in b.commands))

    def test_short_without_buying(self):
        b = Barn(sacks=10)
        v = install(b)
        self.assertEqual(v.serve(), 0)
        self.assertFalse(b.accepted)
        self.assertEqual(b.clicks, [])


    def test_carried_items_accept_on_the_spot(self):
        """V5's quick path: 'Click to give!' and the items are on you -> accept in the same menu, no /gfs."""
        b = Barn()
        b.inv["ENCHANTED_CARROT"] = 64
        v = install(b)
        self.assertEqual(v.serve(), 1)
        self.assertTrue(b.accepted)
        self.assertFalse(any(c.startswith("/gfs") for c in b.commands))
        self.assertEqual(b.clicks, [29])

    def test_blacklisted_visitor_is_refused(self):
        b = Barn()
        real = b.scan

        def scan(radius):
            out = real(radius)
            for e in out:
                if getattr(e, "custom", "") == "Leatherworker Liam":
                    e.custom = "Rhys"
            return out
        b.scan = scan
        v = install(b)
        v.scan = scan
        self.assertEqual(v.serve(), 0)
        self.assertFalse(b.accepted)
        self.assertEqual(b.clicks, [33], "Refuse Offer")


if __name__ == "__main__":
    unittest.main()
