"""Offline tests for scripts/mine.py (\\mine) and the mouse-step snapping in bzauto.curve_turn. A fake player mines a
fake vein on a fake clock: blocks break only while the (ray-cast) crosshair stays on them for the wiki's tick count.
Run from bazaar/:  python -m unittest -v test_mine
"""
import math
import os
import queue
import random
import sys
import tempfile
import time as _time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

fake_m = types.ModuleType("minescript")
fake_m.EventType = types.SimpleNamespace(KEY="key", CHAT="chat", MOUSE="mouse")
fake_m.echo = lambda *a: None
fake_m.player_name = lambda: "me"
fake_m.players = lambda **kw: []
fake_m.entities = lambda **kw: []


class FakeEQ:
    def __init__(self):
        self.q = queue.Queue()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def register_key_listener(self):
        pass

    def register_chat_listener(self):
        pass

    def register_mouse_listener(self):
        pass

    def get(self, block=True):
        return self.q.get(block=False)


fake_m.EventQueue = FakeEQ
sys.modules.setdefault("minescript", fake_m)
sys.modules.setdefault("java", types.ModuleType("java"))
sys.path.insert(0, SCRIPTS)
import bzauto  # noqa: E402
import bzgui   # noqa: E402
import mine    # noqa: E402

M = sys.modules["minescript"]
if not hasattr(M.EventType, "MOUSE"):
    M.EventType.MOUSE = "mouse"
_TMP = tempfile.mkdtemp()
bzauto.LOG_FILE = os.path.join(_TMP, "trader.log")
mine.MINE_DIR = _TMP
mine.LOG_FILE = os.path.join(_TMP, "mine.log")
mine.LEARN_FILE = os.path.join(_TMP, "mine.json")
mine.LOCK_FILE = os.path.join(_TMP, "mine.lock")
mine.tab_lines = lambda: []
mine.BREAK_EVERY_MIN = None


# ============================================================ pure functions

class BreakTimeTest(unittest.TestCase):
    def test_wiki_examples(self):
        self.assertEqual(mine.break_ticks(3000, 8348), 11)     # Jade: "8348 speed (11 tick)"
        self.assertEqual(mine.break_ticks(1500, 6924), 6)      # blue mithril: 6923 shown = 6 ticks
        self.assertEqual(mine.break_ticks(2300, 9200), 8)      # Ruby: 7.5 ticks rounds up...
        self.assertEqual(mine.break_ticks(2300, 9201), 7)      # ...9201 is the 7-tick threshold ("7/8 tick")

    def test_instant_and_four_tick_floor(self):
        self.assertEqual(mine.break_ticks(500, 30001), 1)      # gray mithril instamine above 30,000
        self.assertEqual(mine.break_ticks(800, 48001), 1)      # prismarine with Bal: 48,000
        self.assertEqual(mine.break_ticks(500, 5000), 4)       # 3 ticks -> the 4-tick floor
        self.assertEqual(mine.break_ticks(500, 20000), 4)      # 0.75 tick: not instant, so 4

    def test_speed_from_a_break(self):
        self.assertAlmostEqual(mine.speed_from(500, 1.5), 500.0)    # 30 ticks
        self.assertIsNone(mine.speed_from(500, 0.2))                # 4-tick floor tells nothing


class MouseStepTest(unittest.TestCase):
    def test_step_from_sensitivity(self):
        self.assertAlmostEqual(bzauto.mouse_step(0.5), 0.15)        # default 100%
        self.assertAlmostEqual(bzauto.mouse_step(1.0), 0.6144)      # 200%
        self.assertAlmostEqual(bzauto.mouse_step(0.0), 0.0096)
        self.assertAlmostEqual(bzauto.snap(1.0, 0.15), 1.05)
        self.assertEqual(bzauto.snap(1.234, None), 1.234)

    def test_curve_turn_moves_in_whole_mouse_counts(self):
        saved = (bzauto._GCD.copy(), getattr(M, "player_orientation", None), getattr(M, "player_set_orientation", None))
        rot = [10.0, 20.0]
        seen = []
        M.player_orientation = lambda: tuple(rot)

        def set_rot(y, p):
            rot[:] = [y, p]
            seen.append((y, p))
        M.player_set_orientation = set_rot
        bzauto._GCD.update(read=True, v=0.15)
        try:
            random.seed(3)
            bzauto.curve_turn(57.3, -12.9, wait=lambda s: None)
        finally:
            bzauto._GCD.clear()
            bzauto._GCD.update(saved[0])
            if saved[1]:
                M.player_orientation, M.player_set_orientation = saved[1], saved[2]
        self.assertGreater(len(seen), 3)
        y0, p0 = 10.0, 20.0
        for y, p in seen:                       # every step a whole number of 0.15-degree counts from the start
            # (an overshoot's second leg starts where the first ended, so it stays on the same lattice)
            self.assertAlmostEqual((y - y0) / 0.15, round((y - y0) / 0.15), places=6)
            self.assertAlmostEqual((p - p0) / 0.15, round((p - p0) / 0.15), places=6)
        self.assertLess(abs(seen[-1][0] - 57.3), 0.1)
        self.assertLess(abs(seen[-1][1] + 12.9), 0.1)


def box_world(blocks=None):
    """A 2-high corridor along z, stone all round; you stand at (0.5, 100, 0.5)."""
    d = {}
    for x in range(-6, 7):
        for y in range(95, 108):
            for z in range(-6, 7):
                d[(x, y, z)] = "minecraft:stone"
    for z in range(-1, 6):
        d[(0, 100, z)] = "minecraft:air"
        d[(0, 101, z)] = "minecraft:air"
    d.update(blocks or {})
    return d


class SightTest(unittest.TestCase):
    EYE = (0.5, 101.62, 0.5)

    def test_wall_block_in_front_is_visible_hidden_one_isnt(self):
        w = box_world({(0, 101, 3): "minecraft:gray_wool",        # in the corridor wall's way? no: in the corridor
                       (1, 101, 2): "minecraft:light_blue_wool",  # in the side wall, its face on the corridor
                       (2, 101, 2): "minecraft:gray_wool"})       # behind it: no open face
        g = mine.Grid(blocks=w)
        self.assertTrue(mine.visible_points(g, self.EYE, (0, 101, 3)))
        self.assertTrue(mine.visible_points(g, self.EYE, (1, 101, 2)))
        self.assertFalse(mine.visible_points(g, self.EYE, (2, 101, 2)))

    def test_block_behind_another_in_line_of_sight(self):
        w = box_world({(0, 101, 2): "minecraft:stone", (0, 101, 3): "minecraft:gray_wool"})
        g = mine.Grid(blocks=w)
        self.assertFalse(mine.visible_points(g, self.EYE, (0, 101, 3)))

    def test_reach(self):
        w = box_world({(0, 101, 5): "minecraft:gray_wool"})    # face at z=5, 4.5 away
        g = mine.Grid(blocks=w)
        self.assertFalse(mine.visible_points(g, self.EYE, (0, 101, 5)))
        self.assertTrue(mine.visible_points(g, self.EYE, (0, 101, 5), reach=6))

    def test_candidates_rank_titanium_and_cheap_turns(self):
        w = box_world({(1, 101, 1): "minecraft:gray_wool", (-1, 101, 1): "minecraft:gray_wool",
                       (1, 100, 3): "minecraft:polished_diorite"})
        g = mine.Grid(blocks=w)
        cands = mine.candidates(g, self.EYE, (-30.0, 10.0), mine.PRESETS["mithril"], 600)
        self.assertEqual({c["pos"] for c in cands}, {(1, 101, 1), (-1, 101, 1), (1, 100, 3)})
        only_mithril = mine.candidates(g, self.EYE, (-30.0, 10.0), {"gray_mithril": 1}, 600)
        # looking to the left-ish (yaw -30 = toward +x): the +x block is the cheaper turn
        self.assertEqual(only_mithril[0]["pos"], (1, 101, 1))

    def test_never_the_block_under_your_feet(self):
        self.assertEqual(mine.under_feet((0.5, 100.0, 0.5)), {(0, 99, 0)})
        self.assertEqual(mine.under_feet((0.9, 100.0, 0.5)), {(0, 99, 0), (1, 99, 0)})
        self.assertEqual(mine.under_feet((0.5, 100.5, 0.5)), {(0, 100, 0)})


class LockTest(unittest.TestCase):
    def test_only_one_miner(self):
        with open(mine.LOCK_FILE, "w") as f:
            f.write(str(os.getppid()))         # another live process holds it
        self.assertFalse(mine.take_lock())
        with open(mine.LOCK_FILE, "w") as f:
            f.write("999999")                  # a dead one: taken over
        self.assertTrue(mine.take_lock())
        mine.drop_lock()
        self.assertFalse(os.path.exists(mine.LOCK_FILE))


class CommissionTest(unittest.TestCase):
    TAB = ["Area: Dwarven Mines", "", "Commissions:", " Titanium Miner: 20%", " Goblin Slayer: 75%",
           " Upper Mines Mithril: 3.5%", " Lava Springs Titanium: DONE", "", "Skills:"]

    def test_parse(self):
        c = mine.parse_commissions(self.TAB)
        self.assertEqual([x["name"] for x in c], ["Titanium Miner", "Goblin Slayer", "Upper Mines Mithril",
                                                  "Lava Springs Titanium"])
        self.assertAlmostEqual(c[0]["progress"], 0.2)
        self.assertTrue(c[3]["done"])

    def test_empty_widget_off_the_mines(self):
        """2026-12-19 on the Private Island: the widget was empty and "Pet:" (the next widget) came out as a commission."""
        tab = ["Area: Private Island", "Commissions:", "Pet:", " [Lvl 100] Golden Dragon", "Skills: Mining 35"]
        self.assertEqual(mine.parse_commissions(tab), [])
        tab = ["Commissions:", " Mithril Miner: 10%", "Pet:", " [Lvl 100] Golden Dragon"]
        self.assertEqual([c["name"] for c in mine.parse_commissions(tab)], ["Mithril Miner"])

    def test_real_scrambled_tab_from_the_dwarven_mines(self):
        """2026-12-19 10:26: the game's entries arrive unordered (this is the real dump, trimmed): the heading and its
        line were far apart. The fallback still finds the commission and ignores the Goblin Raid event."""
        tab = ["[381] Inhaere", "1) EMPTY", "Players (18)", "Mithril: 2,903", "Powders:", "Area: Dwarven Mines",
               "Goblin Raid: 0%", "Breeze: in 8m", "Gemstone: 0", "Royal Mines Mithril: 2%", "2) EMPTY",
               "[Lvl 97] Guardian", "3) LOCKED", "Commissions:", "6) LOCKED", "Fairy Souls: 0/15", "Pickaxe Ability:"]
        self.assertEqual(mine.parse_commissions(tab), [])
        c = mine.find_commissions(tab)
        self.assertEqual([x["name"] for x in c], ["Royal Mines Mithril"])
        self.assertAlmostEqual(c[0]["progress"], 0.02)

    def test_sort_tab_like_the_screen(self):
        """Higher list order first, then team, then profile name ignoring case (Hypixel's "!A-a"... names)."""
        fs = "~f~"
        recs = [f"0{fs}{fs}!B-a{fs}Pet:", f"0{fs}{fs}!A-c{fs} Royal Mines Mithril: 2%",
                f"0{fs}{fs}!a-A{fs}Area: Dwarven Mines", f"0{fs}{fs}!A-B{fs}Commissions:", f"5{fs}{fs}~zz{fs}first"]
        self.assertEqual(mine.sort_tab(recs), ["first", "Area: Dwarven Mines", "Commissions:",
                                               " Royal Mines Mithril: 2%", "Pet:"])
        self.assertEqual([c["name"] for c in mine.parse_commissions(mine.sort_tab(recs))], ["Royal Mines Mithril"])

    def test_pick_done_first_then_titanium(self):
        c = mine.parse_commissions(self.TAB)
        self.assertEqual(mine.pick_commission(c)["name"], "Lava Springs Titanium")
        c = [x for x in c if not x["done"]]
        self.assertEqual(mine.pick_commission(c)["name"], "Titanium Miner")
        self.assertIsNone(mine.comm_targets("Goblin Slayer"))
        self.assertIn("titanium", mine.comm_targets("Royal Mines Titanium"))

    def test_mining_speed_in_tab(self):
        self.assertEqual(mine.parse_mining_speed(["Stats:", " Mining Speed: \u23251,234"]), 1234.0)
        self.assertIsNone(mine.parse_mining_speed(["Stats:", " Speed: 300"]))

    def test_targets(self):
        self.assertEqual(mine.targets_from([])["titanium"], 3.0)
        self.assertEqual(set(mine.targets_from(["ruby", "jade"])), {"ruby", "jade"})
        self.assertEqual(mine.targets_from(["minecraft:gold_block"]), {"gold_block": 1.0})
        self.assertEqual(mine.kind_of("red_stained_glass_pane"), "ruby")


# ============================================================ the sim

class MineWorld:
    def __init__(self, blocks, speed=600, breakable=None, respawn=None):
        self.blocks = dict(blocks)
        self.t = 2_000_000.0
        self.pos = [0.5, 100.0, 0.5]
        self.rot = [0.0, 10.0]
        self.attack = False
        self.use = False
        self.speed = speed
        self.breakable = breakable            # None = all; else a set of names that break
        self.respawn = respawn                # seconds until a mined block comes back (None = never)
        self.dmg_pos, self.dmg = None, 0.0
        self.mined = []
        self.uses = 0
        self.events = []
        self.slot = 0
        self.boost_until = 0.0
        self.eq = FakeEQ()

    def eye(self):
        return (self.pos[0], self.pos[1] + 1.62, self.pos[2])

    def targeted(self):
        y, p = math.radians(self.rot[0]), math.radians(self.rot[1])
        d = (-math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p))
        e = self.eye()
        hit = mine.first_wall(mine.Grid(blocks=self.blocks), e, tuple(e[i] + d[i] * 6 for i in range(3)))
        return hit

    def step(self, dt):
        while dt > 1e-9:
            d = min(dt, 0.01)
            dt -= d
            self.t += d
            for ev in list(self.events):
                if self.t >= ev[0]:
                    self.events.remove(ev)
                    ev[1]()
            tgt = self.targeted() if self.attack else None
            if tgt != self.dmg_pos:
                self.dmg_pos, self.dmg = tgt, 0.0
            if tgt is None:
                continue
            name = mine.bid(self.blocks.get(tgt, "air"))
            if name in ("stone", "bedrock") or (self.breakable is not None and name not in self.breakable):
                continue
            self.dmg += d
            spd = self.speed * (3 if self.t < self.boost_until else 1)
            if self.dmg >= mine.break_ticks(mine.strength_of(name), spd) * 0.05:
                self.mined.append((name, tgt))
                self.blocks[tgt] = "minecraft:bedrock"
                if self.respawn:
                    self.events.append((self.t + self.respawn, lambda p=tgt, n=name: self.blocks.__setitem__(p, "minecraft:" + n)))
                self.dmg_pos, self.dmg = None, 0.0


class Region:
    def __init__(self, w, lo, hi):
        self.w, self.min_pos, self.max_pos = w, lo, hi

    def get_block(self, x, y, z):
        # like the real BlockRegionReader: air isn't written, the entry stays None
        b = self.w.blocks.get((x, y, z), "minecraft:air")
        return None if mine.bid(b) in ("air", "cave_air", "void_air") else b


class Clock:
    def __init__(self, w):
        self.w = w

    def time(self):
        return self.w.t

    def sleep(self, s):
        self.w.step(max(s, 0.001))

    strftime = staticmethod(_time.strftime)


class Gui:
    def __init__(self):
        self.scr = None

    def screen(self):
        return self.scr

    def mouse_pos(self):
        return (100.0, 100.0)

    def key_down(self, code):
        return False


def install(w):
    clock = Clock(w)
    mine.time = clock
    bzauto.time = clock
    M.player = lambda: types.SimpleNamespace(position=tuple(w.pos))
    M.player_orientation = lambda: tuple(w.rot)
    M.player_set_orientation = lambda y, p: w.rot.__setitem__(slice(None), [y, p])
    M.player_get_targeted_block = lambda d=6: (types.SimpleNamespace(position=list(w.targeted()))
                                               if w.targeted() else None)
    M.getblock = lambda x, y, z: w.blocks.get((x, y, z), "minecraft:air")
    M.get_block_region = lambda lo, hi: Region(w, lo, hi)
    M.player_press_attack = lambda on: setattr(w, "attack", on)

    def use(on):
        if on and not w.use:
            w.uses += 1
        w.use = on
    M.player_press_use = use
    for k in ("forward", "backward", "left", "right", "jump", "sprint", "sneak"):
        setattr(M, f"player_press_{k}", lambda on: None)
    M.player_inventory = lambda: [types.SimpleNamespace(slot=w.slot, selected=True)]


def restore():
    mine.time = _time
    bzauto.time = _time


def chat(w, text):
    w.eq.q.put(types.SimpleNamespace(type="chat", message=text))


def vein():
    """Mithril and titanium in the corridor walls, plus one hidden behind the wall."""
    return box_world({(1, 101, 1): "minecraft:gray_wool", (1, 100, 2): "minecraft:prismarine",
                      (-1, 101, 2): "minecraft:light_blue_wool", (-1, 100, 1): "minecraft:polished_diorite",
                      (0, 102, 2): "minecraft:gray_wool", (2, 101, 1): "minecraft:gray_wool"})


class MinerSimTest(unittest.TestCase):
    def setUp(self):
        random.seed(7)
        bzauto._GCD.update(read=True, v=0.15)
        if os.path.exists(mine.LEARN_FILE):
            os.remove(mine.LEARN_FILE)

    def tearDown(self):
        restore()

    def run_miner(self, w, targets=None, speed=None, secs=60, ability=False, idle_stop=8.0):
        install(w)
        old = (mine.ABILITY, mine.NO_BLOCKS_STOP)
        mine.ABILITY = ability
        mine.NO_BLOCKS_STOP = idle_stop
        miner = mine.Miner(Gui(), w.eq, targets or mine.PRESETS["mithril"], speed=speed, minutes=secs / 60)
        try:
            miner.run()
        finally:
            mine.ABILITY, mine.NO_BLOCKS_STOP = old
        return miner

    def test_mines_every_visible_target_then_stops(self):
        w = MineWorld(vein(), speed=600)
        miner = self.run_miner(w, speed=600)
        got = {p for _, p in w.mined}
        self.assertEqual(got, {(1, 101, 1), (1, 100, 2), (-1, 101, 2), (-1, 100, 1), (0, 102, 2)})
        self.assertNotIn((2, 101, 1), got)                      # behind the wall
        self.assertFalse(w.attack)
        self.assertEqual(sum(miner.ok.values()), 5)
        self.assertEqual(w.pos, [0.5, 100.0, 0.5])              # never moved

    def test_titanium_first_when_it_is_worth_more(self):
        w = MineWorld(vein(), speed=600)
        self.run_miner(w, targets=mine.PRESETS["titanium"], speed=600)
        self.assertEqual(w.mined[0][0], "polished_diorite")

    def test_learns_mining_speed_from_breaks(self):
        blocks = box_world({(1, 101, z): "minecraft:light_blue_wool" for z in range(0, 4)})
        blocks.update({(-1, 101, z): "minecraft:light_blue_wool" for z in range(0, 4)})
        w = MineWorld(blocks, speed=900)
        miner = self.run_miner(w, speed=None)                    # starts from DEFAULT_SPEED 450
        self.assertGreaterEqual(len(w.mined), 6)
        self.assertLess(abs(miner.speed - 900) / 900, 0.15, miner.speed)
        miner.summary()
        self.assertTrue(abs(mine.load_learned()["speed"] - 900) < 140)

    def test_unbreakable_kind_is_dropped(self):
        w = MineWorld(vein(), speed=600, breakable={"gray_wool", "prismarine", "light_blue_wool"})
        miner = self.run_miner(w, speed=600, secs=120, idle_stop=30.0)   # (waits out the 10 s skips)
        self.assertNotIn("polished_diorite", [n for n, _ in w.mined])
        self.assertIn("titanium", miner.dropped)

    def test_waits_for_respawns(self):
        w = MineWorld(box_world({(1, 101, 1): "minecraft:gray_wool"}), speed=600, respawn=4.0)
        self.run_miner(w, speed=600, secs=20)
        self.assertGreaterEqual(len(w.mined), 3)

    def test_camera_moved_by_someone_else_alarms(self):
        w = MineWorld(vein(), speed=300)
        w.events.append((w.t + 3.0, lambda: w.rot.__setitem__(0, w.rot[0] + 40)))
        with self.assertRaises(bzauto.Interrupt):
            self.run_miner(w, speed=300)

    def test_camera_moved_in_the_middle_of_a_turn_alarms(self):
        """curve_turn sets the camera every frame: without the watch it would overwrite a macro check's turn."""
        w = MineWorld(vein(), speed=300)
        install(w)
        base = M.player_set_orientation
        n = [0]

        def set_rot(y, p):
            base(y, p)
            n[0] += 1
            if n[0] == 4:                      # mid-way through the first turn, someone turns the camera
                w.rot[0] += 30
        M.player_set_orientation = set_rot
        miner = mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=300, minutes=1)
        with self.assertRaises(bzauto.Interrupt) as cm:
            miner.run()
        self.assertIn("during a turn", cm.exception.reason)

    def test_your_mouse_during_a_turn_is_a_pause(self):
        w = MineWorld(vein(), speed=300)
        install(w)
        gui = Gui()
        pos = [100.0, 100.0]
        gui.mouse_pos = lambda: tuple(pos)
        base = M.player_set_orientation
        n = [0]

        def set_rot(y, p):
            base(y, p)
            n[0] += 1
            if n[0] == 4:
                w.rot[0] += 30
                pos[0] += 50                   # ...and the cursor moved: that was you
        M.player_set_orientation = set_rot
        miner = mine.Miner(gui, w.eq, mine.PRESETS["mithril"], speed=300, minutes=1)
        miner.check()                          # (remember where the cursor is)
        with self.assertRaises(bzauto.UserActive):
            miner.mine_one(mine.candidates(mine.scan_grid(), mine.eye_pos(), tuple(w.rot), miner.targets, 300)[0])

    def test_teleport_alarms(self):
        w = MineWorld(vein(), speed=300)
        w.events.append((w.t + 2.0, lambda: w.pos.__setitem__(0, 6.0)))
        with self.assertRaises(bzauto.Interrupt):
            self.run_miner(w, speed=300)

    def test_end_key_stops(self):
        w = MineWorld(vein(), speed=300)
        w.events.append((w.t + 2.0, lambda: w.eq.q.put(types.SimpleNamespace(type="key", key=269, action=1))))
        with self.assertRaises(bzauto.Stop):
            self.run_miner(w, speed=300)
        mine.release_all()
        self.assertFalse(w.attack)

    def test_ability_right_clicks_once_and_follows_chat(self):
        w = MineWorld(vein(), speed=300)

        def answer():                           # Hypixel's reply to the first right click
            if w.uses == 1:
                chat(w, "You used your Mining Speed Boost Pickaxe Ability!")
                w.boost_until = w.t + mine.BOOST_SECS
        install(w)
        base_use = M.player_press_use

        def use(on):
            base_use(on)
            if on:
                w.events.append((w.t + 0.3, answer))
        M.player_press_use = use
        old = (mine.ABILITY, mine.NO_BLOCKS_STOP)
        mine.ABILITY, mine.NO_BLOCKS_STOP = True, 8.0
        try:
            miner = mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=300, minutes=1)
            miner.run()
        finally:
            mine.ABILITY, mine.NO_BLOCKS_STOP = old
        self.assertEqual(w.uses, 1)                 # cooldown 120 s: never pressed again this minute
        self.assertEqual(miner.ability, "cooldown")
        self.assertEqual(len(w.mined), 5)

    def test_no_chat_answer_turns_the_ability_off(self):
        w = MineWorld(vein(), speed=150, respawn=3.0)
        miner = self.run_miner(w, speed=150, secs=200, ability=True)
        self.assertEqual(miner.ability, "off")
        self.assertEqual(w.uses, 3)

    def test_turns_are_mouse_counts(self):
        w = MineWorld(vein(), speed=600)
        seen = []
        install(w)
        base = M.player_set_orientation

        def rec(y, p):
            seen.append((y - w.rot[0], p - w.rot[1]))
            base(y, p)
        M.player_set_orientation = rec
        mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=600, minutes=0.5).run()
        self.assertGreater(len(seen), 20)
        for dy, dp in seen:
            self.assertAlmostEqual(dy / 0.15, round(dy / 0.15), places=5)
            self.assertAlmostEqual(dp / 0.15, round(dp / 0.15), places=5)



# ============================================================ V5 ports (2026-12-19 night)

class V5DataTest(unittest.TestCase):
    def test_blocks(self):
        self.assertEqual(mine.kind_of("pink_stained_glass"), "jasper")        # V5: Jasper is pink, not magenta
        self.assertEqual(mine.kind_of("magenta_stained_glass"), "magenta_stained_glass")
        self.assertEqual(mine.strength_of("packed_ice"), 6000)
        self.assertEqual(mine.kind_of("infested_cobblestone"), "tungsten")
        self.assertEqual(set(mine.targets_from(["tunnel"])), {"glacite", "umber", "tungsten", "aquamarine", "onyx",
                                                               "citrine", "peridot"})
        self.assertIn("gold_block", mine.targets_from(["ores"]))

    def test_v5_commission_choice(self):
        comms = [{"name": "Upper Mines Titanium", "progress": 0.5, "done": False},
                 {"name": "Mithril Miner", "progress": 0.1, "done": False},
                 {"name": "Royal Mines Mithril", "progress": 0.0, "done": False},
                 {"name": "Goblin Slayer", "progress": 0.9, "done": False}]
        self.assertEqual(mine.pick_commission(comms)["name"], "Royal Mines Mithril")
        self.assertEqual(len(mine.comm_data("Mithril Miner")["waypoints"]), 14)    # every mining area's veins
        tasks = mine.mining_tasks(comms)
        self.assertEqual([t[0]["name"] for t in tasks], ["Royal Mines Mithril", "Mithril Miner",
                                                          "Upper Mines Titanium"])
        # a player at every Royal Mines vein: that area is taken, Mithril Miner keeps its other veins
        players = [(141.5, 152, 24.5), (173, 150, 70), (166, 149, 90)]
        tasks = mine.mining_tasks(comms, players)
        self.assertEqual(tasks[0][0]["name"], "Mithril Miner")
        self.assertEqual(len(tasks[0][2]), 11)
        self.assertEqual(mine.comm_targets("Royal Mines Mithril")["titanium"], 0.6)

    def test_tab_widgets(self):
        self.assertEqual(mine.parse_ability(["Pickaxe Ability:", " Mining Speed Boost: Available"]), "ready")
        self.assertEqual(mine.parse_ability(["Pickaxe Ability:", " Mining Speed Boost: 1m 20s"]), "cooldown")
        self.assertIsNone(mine.parse_ability(["Skills:", " Mining 30"]))
        self.assertEqual(mine.parse_area(["Area: Dwarven Mines", "Server: mini12"]), "Dwarven Mines")
        self.assertEqual(mine.parse_cold(["Cold: -40\u2744"]), 40)
        self.assertAlmostEqual(mine.cold_factor(40), 0.8)
        self.assertAlmostEqual(mine.cold_factor(40, resistance=50), 1.0)


class LearnWithPingTest(unittest.TestCase):
    def test_ping_is_taken_out(self):
        install(MineWorld(box_world()))
        try:
            miner = mine.Miner(Gui(), FakeEQ(), mine.PRESETS["mithril"], speed=500)
            miner.ping = 0.1
            for _ in range(3):
                miner.learn("light_blue_wool", 1.5)          # 1.4 s at the server = 28 ticks
            self.assertAlmostEqual(miner.speed, 1500 * 30 / 28, delta=1)
            miner.boost_until = mine.time.time() + 10
            for _ in range(3):
                miner.learn("light_blue_wool", 0.5)          # 0.4 s = 8 ticks boosted: 5625 = x3.5
            self.assertAlmostEqual(miner.boost_mult, 1500 * 30 / 8 / miner.speed, places=2)
        finally:
            restore()


class LagWorld(MineWorld):
    """The client sees a break `lag` seconds after the server does it (the block-update packet's trip)."""
    def __init__(self, blocks, lag=0.15, **kw):
        super().__init__(blocks, **kw)
        self.view = dict(self.blocks)
        self.lag = lag
        self.server_breaks = 0

    def step(self, dt):
        before = len(self.mined)
        super().step(dt)
        for name, p in self.mined[before:]:
            self.server_breaks += 1
            self.events.append((self.t + self.lag, lambda p=p: self.view.__setitem__(p, "minecraft:bedrock")))

    def targeted(self):
        saved = self.blocks
        self.blocks = self.view
        try:
            return super().targeted()
        finally:
            self.blocks = saved


def install_lag(w):
    install(w)
    M.getblock = lambda x, y, z: w.view.get((x, y, z), "minecraft:air")

    class R(Region):
        def get_block(self, x, y, z):
            b = self.w.view.get((x, y, z), "minecraft:air")
            return None if mine.bid(b) in ("air", "cave_air", "void_air") else b
    M.get_block_region = lambda lo, hi: R(w, lo, hi)


def wall_vein():
    b = box_world({(1, 101, z): "minecraft:light_blue_wool" for z in range(0, 4)})
    b.update({(-1, 101, z): "minecraft:light_blue_wool" for z in range(0, 4)})
    b.update({(1, 100, z): "minecraft:gray_wool" for z in range(0, 4)})
    return b


class TickGlideTest(unittest.TestCase):
    def setUp(self):
        random.seed(11)
        bzauto._GCD.update(read=True, v=0.15)

    def tearDown(self):
        restore()
        mine.GLIDE = True

    def run_lag(self, glide):
        mine.GLIDE = glide
        w = LagWorld(wall_vein(), lag=0.15, speed=700)
        install_lag(w)
        old = mine.NO_BLOCKS_STOP
        mine.NO_BLOCKS_STOP = 3.0
        try:
            miner = mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=700, minutes=2)
            t0 = w.t
            miner.run()
        finally:
            mine.NO_BLOCKS_STOP = old
        busy = (w.t - t0) - 3.0                              # minus the idle wait at the end
        return miner, w, busy

    def test_glide_is_faster_and_loses_nothing(self):
        slow_m, slow_w, slow_t = self.run_lag(False)
        fast_m, fast_w, fast_t = self.run_lag(True)
        self.assertEqual(len(fast_w.mined), 12)
        self.assertEqual(len(slow_w.mined), 12)
        self.assertEqual(sum(fast_m.ok.values()), 12)        # every glided block counted once it showed
        self.assertGreater(fast_m.glide_log.count(True), 5)
        self.assertNotIn(False, fast_m.glide_log)
        self.assertLess(fast_t, slow_t - 0.8, (fast_t, slow_t))

    def test_a_speed_guess_too_high_turns_glide_off(self):
        mine.GLIDE = True
        w = LagWorld(wall_vein(), lag=0.1, speed=350)
        install_lag(w)
        old = mine.NO_BLOCKS_STOP
        mine.NO_BLOCKS_STOP = 3.0
        try:
            miner = mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=900, minutes=3)   # told 900, really 350
            miner.run()
        finally:
            mine.NO_BLOCKS_STOP = old
        self.assertIn(False, miner.glide_log)
        self.assertGreaterEqual(len(w.mined), 10)            # it still mines (slower estimate / glide off)


class V5FailsafeTest(unittest.TestCase):
    def setUp(self):
        random.seed(5)
        bzauto._GCD.update(read=True, v=0.15)

    def tearDown(self):
        restore()
        M.players = lambda **kw: []

    def miner(self, w):
        install(w)
        return mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=300, minutes=1)

    def test_player_inside_you_alarms(self):
        w = MineWorld(vein(), speed=300)
        miner = self.miner(w)
        M.players = lambda **kw: [types.SimpleNamespace(name="Staffer", uuid="12345678-1234-4234-8234-123456789abc",
                                                        position=tuple(w.pos), local=False)]
        with self.assertRaises(bzauto.Interrupt) as cm:
            miner.run()
        self.assertIn("inside you", cm.exception.reason)

    def test_player_inside_you_at_a_warp_spawn_is_not_an_alarm(self):
        w = MineWorld(vein(), speed=300)
        miner = self.miner(w)
        miner.expect_teleport()                           # we just warped: players stack on the spawn point
        M.players = lambda **kw: [types.SimpleNamespace(name="Havos", uuid="12345678-1234-4234-8234-123456789abc",
                                                        position=tuple(w.pos), local=False)]
        miner.last_player_check = miner.last_check = 0.0
        miner.check()                                     # no alarm inside the warp grace
        self.assertEqual(miner.inside_since, {})

    def test_player_passing_through_you_is_not_an_alarm(self):
        w = MineWorld(vein(), speed=300)
        miner = self.miner(w)
        here = [True]
        M.players = lambda **kw: ([types.SimpleNamespace(name="Walker", uuid="12345678-1234-4234-8234-123456789abc",
                                                         position=tuple(w.pos), local=False)] if here[0] else [])
        miner.last_player_check = miner.last_check = 0.0
        miner.check()                                     # inside you for a moment...
        self.assertIn("Walker", miner.inside_since)
        here[0] = False
        miner.last_player_check = miner.last_check = 0.0
        miner.check()                                     # ...then gone: forgotten, no alarm
        self.assertEqual(miner.inside_since, {})

    def test_npcs_are_not_players(self):
        M.players = lambda **kw: [types.SimpleNamespace(name="Emissary", uuid="12345678-1234-2234-8234-123456789abc",
                                                        position=(0.5, 100, 0.5), local=False)]
        self.assertEqual(mine.other_players(), [])

    def test_push_without_a_hit_alarms_but_a_hit_doesnt(self):
        w = MineWorld(vein(), speed=300)
        w.events.append((w.t + 2.0, lambda: w.pos.__setitem__(0, 1.9)))     # 1.4 blocks, slower than a teleport
        with self.assertRaises(bzauto.Interrupt) as cm:
            self.miner(w).run()
        self.assertIn("velocity", cm.exception.reason)
        w = MineWorld(vein(), speed=300)
        miner = self.miner(w)

        def hit_then_push():
            miner.hurt_at = w.t
            w.pos[0] = 1.9
        w.events.append((w.t + 2.0, hit_then_push))
        miner.run()                                           # no alarm: the knockback came with a hit

    def test_null_teleport(self):
        w = MineWorld(vein(), speed=300)
        w.events.append((w.t + 2.0, lambda: w.pos.__setitem__(slice(None), [0.0, 0.0, 0.0])))
        with self.assertRaises(bzauto.Interrupt) as cm:
            self.miner(w).run()
        self.assertIn("0,0,0", cm.exception.reason)

    def test_own_warp_teleport_is_fine(self):
        w = MineWorld(vein(), speed=300)
        miner = self.miner(w)
        miner.pump()
        chat(w, "Warping...")
        miner.pump()
        miner.last_pos = tuple(w.pos)
        w.pos[0] = 40.0
        miner.check()                                         # no Interrupt inside the grace window


class TabAbilityTest(unittest.TestCase):
    def tearDown(self):
        restore()
        mine.tab_lines = lambda: []

    def test_widget_drives_the_ability(self):
        w = MineWorld(vein(), speed=300)
        install(w)
        mine.tab_lines = lambda: ["Pickaxe Ability:", " Mining Speed Boost: 1m 12s"]
        miner = mine.Miner(Gui(), w.eq, mine.PRESETS["mithril"], speed=300)
        miner.refresh_tab()
        miner.maybe_ability()
        self.assertEqual(w.uses, 0)
        mine.tab_lines = lambda: ["Pickaxe Ability:", " Mining Speed Boost: Available"]
        miner.tab_ability_at = 0
        miner.attack(True)
        miner.refresh_tab()
        miner.maybe_ability()
        self.assertEqual(w.uses, 1)
        self.assertFalse(w.attack)                            # let go of left click first (V5)


class ClaimTest(unittest.TestCase):
    def test_claims_only_completed(self):
        clicks = []
        slots = [bzgui.Slot(index=11, name="Royal Mines Mithril", count=1, sb_id="", lore=["Progress", "COMPLETED"]),
                 bzgui.Slot(index=12, name="Goblin Slayer", count=1, sb_id="", lore=["Progress: 40%"]),
                 bzgui.Slot(index=40, name="Close", count=1, sb_id="", lore=["COMPLETED"])]
        state = {"open": True}

        class G(Gui):
            def screen(self):
                if not state["open"]:
                    return None
                return bzgui.Screen(kind="container", cls="Container", title="Commissions",
                                    slots=[s for s in slots if s.index not in clicks])

            def click(self, i, button=0, shift=False):
                clicks.append(i)

            def close(self):
                state["open"] = False
        w = MineWorld(box_world())
        install(w)
        try:
            mac = mine.CommissionMacro(G(), w.eq)
            self.assertTrue(mac.claim_in_menu(mac.gui.screen()))
        finally:
            restore()
        self.assertEqual(clicks, [11])
        self.assertIn("Royal Mines Mithril", mac.just_claimed)

    def test_commission_chat_stops_mining_here(self):
        w = MineWorld(box_world())
        install(w)
        try:
            mac = mine.CommissionMacro(Gui(), w.eq)
            mac.current = "Royal Mines Mithril"
            mac._comm_check = mine.time.time()
            self.assertIsNone(mac.stop_here())
            chat(w, "ROYAL MINES MITHRIL Commission Complete! Visit the King to claim your rewards!")
            mac.pump()
            self.assertEqual(mac.stop_here(), "commission complete")
            chat(w, "Inventory full? Don't forget to check out your Storage inside the SkyBlock Menu!")
            mac.pump()
            self.assertEqual(mac.chat_stop(), "inventory full")
        finally:
            restore()



class CommissionLoopTest(unittest.TestCase):
    """Choose -> travel -> mine -> 'Commission Complete' -> claim -> the next one, with walking and claiming stubbed."""
    def setUp(self):
        random.seed(2)
        bzauto._GCD.update(read=True, v=0.15)
        self.saved = (mine.COMMISSION_DATA, mine.tab_lines, mine.BREAK_EVERY_MIN)
        mine.COMMISSION_DATA = [
            {"names": ("Royal Mines Mithril",), "type": "MINING", "cost": 5, "waypoints": [(0, 99, 0)]},
            {"names": ("Upper Mines Titanium",), "type": "MINING", "cost": 15, "waypoints": [(50, 99, 50)]},
            {"names": ("Goblin Slayer",), "type": "SLAYER", "cost": 30, "waypoints": [(9, 9, 9)]}]

    def tearDown(self):
        mine.COMMISSION_DATA, mine.tab_lines, mine.BREAK_EVERY_MIN = self.saved
        restore()

    def test_one_full_cycle(self):
        w = MineWorld(vein(), speed=600, respawn=2.0)
        w.pos = [30.5, 100.0, 30.5]                           # somewhere else in the mines
        install(w)
        M.execute = lambda cmd: None
        state = {"progress": 0.0, "done": False, "claims": 0, "walks": []}

        def tab():
            p = "DONE" if state["done"] else f"{state['progress'] * 100:.0f}%"
            return ["Area: Dwarven Mines", "Commissions:", f" Royal Mines Mithril: {p}", " Goblin Slayer: 10%", "",
                    "Pickaxe Ability:", ""]
        mine.tab_lines = tab
        mac = mine.CommissionMacro(Gui(), w.eq, hours=60 / 3600)

        def travel(wps, radius=2.0):
            state["walks"].append(wps[0])
            x, y, z = wps[0]
            w.pos = [x + 0.5, y + 1.0, z + 0.5]
            mac.last_pos = None
            return True
        mac.travel = travel
        mined_before = [0]

        def watch_mining():                                   # 4 blocks = the commission is done
            if not state["done"] and len(w.mined) - mined_before[0] >= 4:
                state["done"] = True
                chat(w, "ROYAL MINES MITHRIL Commission Complete! Visit the King to claim your rewards!")
            w.events.append((w.t + 0.2, watch_mining))
        w.events.append((w.t + 0.2, watch_mining))

        def claim():
            state["claims"] += 1
            state["done"] = False
            mac.just_claimed["Royal Mines Mithril"] = mine.time.time()
            mined_before[0] = len(w.mined)
            return True
        mac.claim = claim
        mac.run_comms()
        self.assertGreaterEqual(state["claims"], 2)
        self.assertEqual(state["walks"][0], (0, 99, 0))       # the cheapest area's vein
        self.assertNotIn((9, 9, 9), state["walks"])           # never the slayer one
        self.assertFalse(w.attack)

    def test_only_slayer_left_stops(self):
        w = MineWorld(box_world())
        install(w)
        mine.tab_lines = lambda: ["Area: Dwarven Mines", "Commissions:", " Goblin Slayer: 10%", ""]
        mac = mine.CommissionMacro(Gui(), w.eq)
        mac.travel = lambda *a, **k: self.fail("shouldn't walk")
        mac.run_comms()                                       # returns (says to do them by hand)

    def test_not_in_the_mines_warps(self):
        w = MineWorld(box_world())
        install(w)
        sent = []
        where = {"area": "Hub"}
        M.execute = lambda cmd: (sent.append(cmd), where.update(area="Dwarven Mines"))
        mine.tab_lines = lambda: [f"Area: {where['area']}"]
        mac = mine.CommissionMacro(Gui(), w.eq)
        self.assertTrue(mac.warp_to_mines())
        self.assertEqual(sent, ["/warpforge"])


    def test_walking_to_the_next_vein_isnt_leaving(self):
        w = MineWorld(box_world())
        install(w)
        mac = mine.CommissionMacro(Gui(), w.eq)
        mac.start_pos = tuple(w.pos)                          # mined at the last vein

        def walk(goals, radius=2.0, max_secs=None):
            w.pos = [60.5, 100.0, 60.5]
            return True
        mac.walker.go = walk
        self.assertTrue(mac.travel([(60, 99, 60)]))           # no "blocks from where it started" alarm
        mac.sleep(0.5)



class LoadingScreenTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def test_world_loading_screen_after_a_warp_is_not_a_menu(self):
        w = MineWorld(box_world())
        install(w)
        loading = bzgui.Screen(kind="other", cls="net.minecraft.client.gui.screens.LevelLoadingScreen", title="")

        class G(Gui):
            def screen(self):
                return loading
        mac = mine.CommissionMacro(G(), w.eq)
        mac.check()                                           # no Interrupt
        self.assertGreater(mac.tp_ok_until, mine.time.time())



class WalkingWatchTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def test_sprinting_through_a_turn_isnt_a_teleport(self):
        w = MineWorld(box_world())
        install(w)
        mac = mine.CommissionMacro(Gui(), w.eq)
        mac.travelling = True
        mac.check()
        w.t += 0.45                                           # a camera turn while running at ~20 blocks/s
        w.pos[0] += 8.8
        mac.last_check = 0
        mac.check()                                           # fine while walking
        mac.travelling = False
        w.t += 0.45
        w.pos[0] += 8.8
        mac.last_check = 0
        with self.assertRaises(bzauto.Interrupt):
            mac.check()                                       # standing still: that's a teleport

    def test_aotv_click_teleports_and_counts(self):
        w = MineWorld(box_world())
        install(w)
        inv = [types.SimpleNamespace(index=2, name="Aspect of the Void", sb_id="ASPECT_OF_THE_VOID", count=1, lore=[])]

        class G(Gui):
            def inventory(self):
                return inv
        mac = mine.CommissionMacro(G(), w.eq)
        sel = {"slot": 0}
        M.player_inventory_select_slot = lambda n: sel.update(slot=n)
        mine.selected_slot = lambda: sel["slot"]

        def use(on):
            if on and sel["slot"] == 2:
                w.events.append((w.t + 0.06, lambda: w.pos.__setitem__(0, w.pos[0] + 8.0)))
        M.player_press_use = use
        try:
            d = mac.aotv((w.pos[0] + 30, w.pos[1], w.pos[2]))
        finally:
            del mine.selected_slot
        self.assertAlmostEqual(d, 8.0, delta=0.2)
        self.assertEqual(mac.slot, 2, "the watchdog knows it switched")
        self.assertLess(M.player_orientation()[1], 0, "looks a little up to teleport")



class HostileMobsTest(unittest.TestCase):
    def tearDown(self):
        M.entities = lambda **kw: []

    def test_health_tags_and_hostile_types_only(self):
        E = types.SimpleNamespace
        M.entities = lambda **kw: [
            E(type="minecraft:armor_stand", name="\u00a78[\u00a77Lv10\u00a78] \u00a7cGoblin \u00a7a250\u00a7f/\u00a7a250\u00a7c\u2764",
              position=(10.0, 102.0, 5.0)),
            E(type="minecraft:armor_stand", name="Emissary Ceanna", position=(0.0, 102.0, 0.0)),     # an NPC's tag
            E(type="minecraft:armor_stand", name="[Lv100] me's Pet", position=(1.0, 101.0, 0.0)),
            E(type="minecraft:player", name="Emissary Ceanna", position=(0.0, 100.0, 0.0)),
            E(type="minecraft:zombie", name="Zombie", position=(20.0, 100.0, 3.0)),
            E(type="minecraft:item", name="Mithril", position=(2.0, 100.0, 2.0))]
        self.assertEqual(mine.hostile_mobs(), [(10.0, 100.0, 5.0), (20.0, 100.0, 3.0)])


if __name__ == "__main__":
    unittest.main()
