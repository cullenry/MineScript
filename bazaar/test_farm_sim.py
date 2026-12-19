"""Offline simulation of scripts/farm.py: a fake player walks a fake lane farm on a fake clock (no game needed).
Checks lane changes (drop and step farms), the rewarp after a lap, and the watchdog. Run from bazaar/:
python -m unittest -v test_farm_sim
"""
import os
import queue
import random
import sys
import math
import tempfile
import time as _time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

# ---- fake minescript / java (same shape as test_bzauto_sim; setdefault so both can run in one process)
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
import farm    # noqa: E402

M = sys.modules["minescript"]
if not hasattr(M.EventType, "MOUSE"):
    M.EventType.MOUSE = "mouse"
_TMP = tempfile.mkdtemp()
bzauto.LOG_FILE = os.path.join(_TMP, "trader.log")
farm.FARM_DIR = _TMP
farm.LOG_FILE = os.path.join(_TMP, "farm.log")
farm.CONFIG_FILE = os.path.join(_TMP, "farm.json")
farm.VISITORS = False          # visitors have their own tests (test_visitors)
farm.tab_lines = lambda: []       # (tests that need the tab list set their own)


class World:
    """Lanes along x from 0 to L. drop: lane k at y = 100 - 3k, a hole at each lane's end drops you into the next.
    step: every lane at y = 100, lane k at z = 3k; walls at both x ends; W walks to the next lane."""
    SPEED = 5.0          # blocks/s sideways
    FALL = 12.0

    def __init__(self, mode="drop", lanes=4, length=20.0):
        self.mode, self.n, self.L = mode, lanes, length
        self.t = 1_000_000.0
        self.keys = {k: False for k in ("left", "right", "forward", "backward", "attack", "jump", "sneak", "use")}
        self.flying = False
        self.mayfly = True
        self.slot = 0
        self.vac_slot = 1
        self.pests = []             # [x, y, z] of each pest's armour stand
        self.dmg = {}
        self.jump_taps = []
        self.ground_y = 100.0
        self.rot = [0.0, 30.0]
        self.start = (self.L, 100.0, 0.0)
        self.pos = list(self.start)
        self.fall_to = None
        self.warps = 0
        self.events = []            # (time, fn) to inject
        last = self.n - 1
        x_end = 0.0 if last % 2 == 0 else self.L
        self.end = (x_end, 100.0 - 3 * last, 0.0) if mode == "drop" else (x_end, 100.0, 3.0 * last)

    def lane(self):
        return round((100.0 - self.pos[1]) / 3) if self.mode == "drop" else round(self.pos[2] / 3)

    def step(self, dt):
        while dt > 1e-9:
            d = min(dt, 0.01)
            dt -= d
            self.t += d
            for ev in list(self.events):
                if self.t >= ev[0]:
                    self.events.remove(ev)
                    ev[1]()
            if self.flying:
                self.move_keys(8.0, d)
                self.pos[1] += (5.0 if self.keys["jump"] else 0) * d - (5.0 if self.keys["sneak"] else 0) * d
                self.vacuum(d)
                continue
            if self.fall_to is not None:
                self.pos[1] = max(self.fall_to, self.pos[1] - self.FALL * d)
                if self.pos[1] <= self.fall_to:
                    self.fall_to = None
                continue
            if self.mode == "rows":                  # a /desk preset: see RowsWorld
                self.rows_step(d)
                continue
            if self.mode == "free":                  # WASD relative to where you face (sneaking: slower)
                self.move_keys(self.SPEED * (0.3 if self.keys["sneak"] else 1.0), d)
                continue
            dx = (-1 if self.keys["left"] else 0) + (1 if self.keys["right"] else 0)
            self.pos[0] = min(self.L, max(0.0, self.pos[0] + dx * self.SPEED * d))
            if self.mode == "step" and self.keys["forward"]:
                self.pos[2] = min(3.0 * (self.n - 1), self.pos[2] + self.SPEED * d)
            if self.mode == "drop" and dx:
                k = self.lane()
                at_end = (k % 2 == 0 and self.pos[0] <= 0.0 and dx < 0) or (k % 2 == 1 and self.pos[0] >= self.L and dx > 0)
                if at_end and k < self.n - 1:
                    self.fall_to = 100.0 - 3 * (k + 1)


def _move_keys(self, v, d):
    yaw = math.radians(self.rot[0])
    f = (-math.sin(yaw), math.cos(yaw))
    r = (-math.cos(yaw), -math.sin(yaw))
    kf = (1 if self.keys["forward"] else 0) - (1 if self.keys.get("backward") else 0)
    kr = (1 if self.keys["right"] else 0) - (1 if self.keys["left"] else 0)
    self.pos[0] += (f[0] * kf + r[0] * kr) * v * d
    self.pos[2] += (f[1] * kf + r[1] * kr) * v * d


def _vacuum(self, d):
    if not (self.keys["use"] and self.slot == self.vac_slot):
        return
    eye = (self.pos[0], self.pos[1] + 1.62, self.pos[2])
    for p in list(self.pests):
        if math.dist(eye, (p[0], p[1] + 1.4, p[2])) <= 5.0:
            k = id(p)
            self.dmg[k] = self.dmg.get(k, 0) + d
            if self.dmg[k] >= 0.6:
                self.pests.remove(p)


def _press_jump(self, on):
    if on and not self.keys["jump"]:
        self.jump_taps = [t for t in self.jump_taps if self.t - t < 0.4] + [self.t]
        if len(self.jump_taps) >= 2 and self.mayfly:
            self.flying = not self.flying
            self.jump_taps = []
            if not self.flying and self.pos[1] > self.ground_y:
                self.fall_to = self.ground_y
    self.keys["jump"] = on


World.vacuum = _vacuum
World.move_keys = _move_keys
World.press_jump = _press_jump


class FakeProbe:
    def __init__(self, world):
        self.w = world

    def player_state(self):
        w = self.w
        return {"flying": w.flying, "mayfly": w.mayfly,
                "ground": not w.flying and w.fall_to is None and w.pos[1] <= w.ground_y + 0.01}

    def stands(self, radius):
        out = [{"pos": (5.0, 100.0, -3.0), "head_id": "", "head": "", "name": "Bazaar", "invisible": False}]
        for p in self.w.pests:
            out.append({"pos": tuple(p), "head_id": "BEETLE_CREATURE", "head": "Beetle", "name": "", "invisible": True})
            out.append({"pos": (p[0], p[1] + 2.0, p[2]), "head_id": "", "head": "", "name": "\u0d60 Beetle 5\u2764",
                        "invisible": True})
        return out


class FakeClock:
    def __init__(self, world):
        self.w = world

    def time(self):
        return self.w.t

    def sleep(self, s):
        self.w.step(max(s, 0.001))

    strftime = staticmethod(_time.strftime)


class FakeGui:
    def screen(self):
        return None

    vacuum = False

    def inventory(self):
        if self.vacuum:
            return [types.SimpleNamespace(index=1, sb_id="SKYMART_VACUUM", count=1, name="SkyMart Vacuum")]
        return []

    def mouse_pos(self):
        return (100.0, 100.0)

    def key_down(self, code):
        return False

    def close(self):
        pass


def install(world):
    clock = FakeClock(world)
    farm.time = clock
    bzauto.time = clock
    M.player = lambda: types.SimpleNamespace(position=tuple(world.pos))
    M.player_orientation = lambda: tuple(world.rot)

    def set_rot(y, p):
        world.rot[:] = [y, p]
    M.player_set_orientation = set_rot
    for k in ("left", "right", "forward", "backward", "attack", "sneak", "use"):
        setattr(M, f"player_press_{k}", lambda on, k=k: world.keys.__setitem__(k, on))
    M.player_press_jump = world.press_jump
    M.player_press_sprint = lambda on: None
    if hasattr(world, "targeted"):
        M.player_get_targeted_block = world.targeted
    elif hasattr(M, "player_get_targeted_block"):
        del M.player_get_targeted_block
    M.player_inventory = lambda: [types.SimpleNamespace(slot=world.slot, selected=True)]

    def select(n):
        prev, world.slot = world.slot, n
        return prev
    M.player_inventory_select_slot = select

    def execute(cmd):
        if cmd.startswith("/warp garden"):
            world.warps += 1
            world.pos[:] = list(world.start)
            world.fall_to = None
    M.execute = execute
    bzauto.scoreboard_lines = lambda: (["The Garden", f"Plot - 1 \u0d60 x{len(world.pests)}"] if world.pests
                                       else ["The Garden", "Plot - 1"])


def restore():
    farm.time = _time
    bzauto.time = _time


def make_farmer(world, step=0.0, vacuum=False):
    cfg = {"crop": "carrot", "start": list(world.start), "end": list(world.end), "yaw": 0.0, "pitch": 30.0,
           "slot": 0, "dir": "left", "step": step}
    gui = FakeGui()
    gui.vacuum = vacuum
    return farm.Farmer(gui, FakeEQ(), cfg, None, probe=FakeProbe(world))


class FarmSimTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def test_drop_farm_laps_and_rewarps(self):
        w = World("drop", lanes=4)
        install(w)
        f = make_farmer(w)
        why = f.segment(1.5)                     # a lap = 4 lanes x 4 s; 90 s = several laps
        self.assertEqual(why, "time")
        self.assertGreaterEqual(f.rewarps - 1, 4, "should finish several laps (the first rewarp is the start)")
        self.assertGreaterEqual(w.warps, 4)
        self.assertEqual(f.lost_in_row, 0)
        self.assertFalse(any(w.keys.values()), "every key released after the segment")

    def test_step_farm_walks_forward_between_lanes(self):
        w = World("step", lanes=3)
        install(w)
        f = make_farmer(w, step=3.0)
        f.segment(1.0)
        self.assertGreaterEqual(w.warps, 3)
        self.assertGreaterEqual(f.lanes, 6)

    def test_camera_moved_by_someone_else_stops(self):
        import random
        random.seed(1)          # a camera turn that lands mid-warp is ignored on purpose; keep the timing fixed
        w = World("drop", lanes=4)
        install(w)
        f = make_farmer(w)
        w.events.append((w.t + 10, lambda: w.rot.__setitem__(0, 40.0)))
        with self.assertRaises(farm.Interrupt) as cm:
            f.segment(1.0)
        self.assertIn("camera moved", cm.exception.reason)
        self.assertFalse(any(w.keys.values()))

    def test_teleport_stops(self):
        w = World("drop", lanes=4)
        install(w)
        f = make_farmer(w)
        w.events.append((w.t + 7, lambda: w.pos.__setitem__(2, w.pos[2] + 10)))
        with self.assertRaises(farm.Interrupt) as cm:
            f.segment(1.0)
        self.assertIn("teleported", cm.exception.reason)

    def test_warp_landing_elsewhere_stops(self):
        w = World("drop", lanes=2)
        install(w)
        f = make_farmer(w)
        w.start = (500.0, 70.0, 500.0)           # the Garden spawn isn't on the farm start
        w.pos[:] = [10.0, 100.0, 0.0]
        with self.assertRaises(farm.Interrupt) as cm:
            f.segment(1.0)
        self.assertIn("Garden spawn", cm.exception.reason)

    def test_end_key_stops(self):
        w = World("drop", lanes=4)
        install(w)
        f = make_farmer(w)
        f.events.q.put(types.SimpleNamespace(type="key", key=farm.STOP_KEY, action=1))
        with self.assertRaises(farm.Stop):
            f.segment(1.0)
        self.assertFalse(any(w.keys.values()))

    def test_your_key_press_pauses(self):
        w = World("drop", lanes=4)
        install(w)
        f = make_farmer(w)
        f.events.q.put(types.SimpleNamespace(type="key", key=65, action=1))
        with self.assertRaises(farm.UserActive):
            f.segment(1.0)


class RowsWorld(World):
    """A Potato preset facing east (yaw -90): crop columns x 0..7 and 9..16, a beam (full block) at x 8; rows along
    z 0..19 with walls at z -1 and 20. Strafing right goes +z. Walking into the beam stops you unless you're mid-jump.
    You slide 0.3 blocks after letting go of a strafe key."""
    BEAM = 8
    COLS = [x for x in range(0, 17) if x != 8]

    def __init__(self):
        super().__init__("rows")
        self.start = (0.5, 100.0, 0.5)
        self.pos = list(self.start)
        self.end = (16.5, 100.0, 0.5)
        self.ground_y = 100.0
        self.rot = [-90.0, 70.0]
        self.air = 0.0
        self.vz = 0.0
        self.beam_hits = 0
        self.on_beam_col = 0          # time spent standing in the beam column on the ground
        self.lane_ends = []

    def rows_step(self, d):
        if self.keys["jump"] and self.air <= 0:
            self.air = 0.6
        if self.air > 0:
            self.air -= d
        dz = (1 if self.keys["right"] else 0) - (1 if self.keys["left"] else 0)
        if dz:
            self.vz = dz * self.SPEED * (0.3 if self.keys["sneak"] else 1.0)
        elif self.vz:                                     # sliding to a stop (0.3 blocks)
            self.vz = self.vz * max(0.0, 1 - d * self.SPEED / 0.3 / abs(self.vz) * abs(self.vz) / self.SPEED)
            if abs(self.vz) < 0.2:
                self.vz = 0.0
        self.pos[2] = min(19.7, max(0.3, self.pos[2] + self.vz * d))
        k = (1 if self.keys["forward"] else 0) - (1 if self.keys["backward"] else 0)
        if k:                                             # walk where you face
            yaw = math.radians(self.rot[0])
            v = self.SPEED * (0.3 if self.keys["sneak"] else 1.0) * k
            mx, mz = -math.sin(yaw) * v * d, math.cos(yaw) * v * d
            nx = self.pos[0] + mx
            side = 0.3 if mx > 0 else -0.3
            if mx and math.floor(nx + side) == self.BEAM and math.floor(self.pos[0] + side) != self.BEAM \
                    and self.air <= 0:
                self.beam_hits += 1
            else:
                self.pos[0] = min(16.7, max(0.3, nx))
            self.pos[2] = min(19.7, max(0.3, self.pos[2] + mz))
        if self.air <= 0 and math.floor(self.pos[0]) == self.BEAM:
            self.on_beam_col += d

    def getblock(self, x, y, z):
        if y != 100:
            return "minecraft:air"
        if z in (-1, 20):
            return "minecraft:cobblestone"
        if x == self.BEAM:
            return "minecraft:spruce_planks"
        if x in self.COLS and 0 <= z <= 19:
            return "minecraft:potatoes[age=7]"
        return "minecraft:air"


class RowsSimTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def test_laps_the_preset_without_leaving_the_rows(self):
        w = RowsWorld()
        install(w)
        M.getblock = w.getblock
        M.player_press_backward = lambda on: w.keys.__setitem__("backward", on)
        w.keys["backward"] = False
        cfg = {"crop": "potato", "start": list(w.start), "end": list(w.end), "yaw": -90.0, "pitch": 70.0,
               "slot": 0, "dir": "right", "step": "rows", "span": [0.5, 19.5], "along": "z"}
        f = farm.Farmer(FakeGui(), FakeEQ(), cfg, None, probe=FakeProbe(w))
        zs = []
        orig = f.back_into_lane

        def spy(**kw):
            orig(**kw)
            zs.append((math.floor(w.pos[0]), w.pos[2]))
        f.back_into_lane = spy
        f.segment(2.5)
        cols = {c for c, _ in zs}
        self.assertTrue(set(w.COLS) <= cols, f"every crop column farmed: {sorted(cols)}")
        self.assertNotIn(w.BEAM, cols)
        self.assertTrue(all(abs(z - 0.5) < 0.45 or abs(z - 19.5) < 0.45 for _, z in zs),
                        f"every lane ends on its last crop: {zs}")
        self.assertEqual(w.beam_hits, 0, "jumped every beam")
        self.assertGreaterEqual(f.rewarps - 1, 1, "finished a lap")
        self.assertLess(w.on_beam_col, 0.5, "never stood on the beam column")
        self.assertFalse(any(w.keys.values()))


class CarrotPlotWorld(RowsWorld):
    """The user's Plot 1 with the default Carrot preset, from \\farm probe map (2026-12-16 22:41): crops x -45..44,
    z -143..-50 on farmland at y 70 (feet 70.9375, crops y 71). Every 9th column (x -41, -32 ... 40) is water at y 70
    under a beam at y 71 (top slab / stairs / planks), so the strips are 4, 8 x9, 4 wide. Posts (a bottom slab at
    y 72 on the beam) on 2 of every 3 rows, never on the end rows: a jump clears the beam (+1.06) but not a post
    (+1.56). The wall rows z -144 / -49 have one-block grass gaps you can walk into. Facing east (yaw -90)."""
    DIVS = [-41 + 9 * k for k in range(10)]
    COLS = sorted(set(range(-45, 45)) - set(DIVS))
    Z0, Z1 = -143, -50
    FEET = 70.9375
    GAPS = (-43, -42, 10, 30)                 # columns where the wall row is grass, not cobble
    BEAMS = True                              # False: the user took the beams (and posts) out; the water is open
    WATER_Y = 70.0                            # feet standing in the 1-deep water

    def __init__(self):
        super().__init__()
        self.trampled = set()                 # (x, z) farmland turned to dirt by a hard landing (crop gone)
        self.jump_ground = False              # this jump started on the farmland (not in the water)
        self.in_water = False
        self.wades = 0                        # climbed out of the water into the next column
        self.dig_t = 0.0
        self.digs = 0                         # attack held on a non-crop long enough to break it
        self.start = (-44.5, self.FEET, -142.5)
        self.pos = list(self.start)
        self.end = (44.5, self.FEET, -142.5)
        self.ground_y = self.FEET
        self.post_hits = 0
        self.crossings = []                   # z where each beam was crossed
        self.cols_done = set()
        self.max_off = 0.0                    # worst distance from a column's centre while strafing
        self.lane_cols = []                   # the columns walked, in order (a repeat = re-farming)

    def post(self, x, z):
        return self.BEAMS and x in self.DIVS and self.Z0 < z < self.Z1 and z % 3 != 0

    def target_type(self, cx, cz):
        if (cx, cz) in self.trampled:
            return "minecraft:dirt"
        if cx in self.DIVS:                   # the crosshair goes through water to the floor under it
            return "minecraft:spruce_slab[type=top]" if self.BEAMS else "minecraft:dirt"
        if not (self.Z0 <= cz <= self.Z1) or not (-45 <= cx <= 44):
            return "minecraft:cobblestone"
        return "minecraft:carrots[age=7]"

    def crosshair(self):
        """At pitch ~81 the crosshair is on the block ~0.25 ahead of your feet."""
        yaw = math.radians(self.rot[0])
        return math.floor(self.pos[0] - math.sin(yaw) * 0.25), math.floor(self.pos[2] + math.cos(yaw) * 0.25)

    def targeted(self, max_distance=20):
        cx, cz = self.crosshair()
        return types.SimpleNamespace(type=self.target_type(cx, cz), position=[cx, 71, cz], distance=1.7, side="up")

    def rows_step(self, d):
        """Strafing follows the real yaw (a yaw off by 0.4 deg drifts you sideways, as in the game: carrots don't
        hold you in a column). A beam needs a jump; a post blocks you if ANY part of your 0.6-wide body overlaps
        a post row, even mid-jump."""
        if self.keys["jump"] and self.air <= 0 and not self.in_water:
            self.air = 0.6
            self.jump_ground = True
        if self.air > 0:
            self.air -= d
            if self.air <= 0 and self.jump_ground and not self.in_water \
                    and math.floor(self.pos[0]) not in self.DIVS:
                self.trampled.add((math.floor(self.pos[0]), math.floor(self.pos[2])))   # a 1.25+ block landing
                self.jump_ground = False
        s = (1 if self.keys["right"] else 0) - (1 if self.keys["left"] else 0)
        if s:
            self.vz = s * self.SPEED * (0.3 if self.keys["sneak"] else 1.0)
        elif self.vz:
            self.vz = self.vz * max(0.0, 1 - d / 0.3)
            if abs(self.vz) < 0.2:
                self.vz = 0.0
        yaw = math.radians(self.rot[0])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        rx, rz = -math.cos(yaw), -math.sin(yaw)
        k = (1 if self.keys["forward"] else 0) - (1 if self.keys["backward"] else 0)
        v = self.SPEED * (0.3 if self.keys["sneak"] else 1.0) * k
        mx = rx * self.vz * d + fx * v * d
        mz = rz * self.vz * d + fz * v * d
        gap = math.floor(self.pos[0]) in self.GAPS
        lo, hi = (self.Z0 - 1 if gap else self.Z0) + 0.3, (self.Z1 + 1 if gap else self.Z1) + 0.7
        self.pos[2] = min(hi, max(lo, self.pos[2] + mz))
        nx = self.pos[0] + mx
        side = 0.3 if mx > 0 else -0.3
        into = math.floor(nx + side)
        edge = math.floor(self.pos[0] + side) != into
        if not self.BEAMS and mx and self.in_water and into not in self.DIVS and edge:
            if self.keys["jump"]:                 # climb out onto the farmland (a short drop: no trampling)
                self.in_water, self.pos[1], self.pos[0] = False, self.FEET, nx
                self.air, self.jump_ground = 0.25, False      # the climb's lift; jump still held after it = a hop
                self.wades += 1
        elif not self.BEAMS and mx and into in self.DIVS and edge and k and not self.in_water:
            self.in_water, self.pos[1], self.pos[0] = True, self.WATER_Y, nx     # into the water
            self.air, self.jump_ground = 0.0, False
        elif mx and into in self.DIVS and math.floor(self.pos[0] + side) != into and not k:
            pass                                  # brushing a beam's side while strafing: just blocked (harmless)
        elif mx and into in self.DIVS and math.floor(self.pos[0] + side) != into:
            rows = {math.floor(self.pos[2] - 0.3), math.floor(self.pos[2] + 0.29)}
            if any(self.post(into, z) for z in rows):
                self.post_hits += 1               # a post is too high to jump
            elif self.air <= 0:
                self.beam_hits += 1
            else:
                self.crossings.append(math.floor(self.pos[2]))
                self.pos[0] = nx
        else:
            self.pos[0] = min(46.7, max(-46.7, nx))
        if self.BEAMS and self.air <= 0 and math.floor(self.pos[0]) in self.DIVS:
            self.on_beam_col += d
        if self.keys["attack"] and self.air <= 0 and not self.in_water \
                and "carrots" not in self.target_type(*self.crosshair()):
            self.dig_t += d
            if self.dig_t >= 0.7:                 # dirt / farmland by hand: ~0.75-0.9 s
                self.digs += 1
                self.dig_t = 0.0
        else:
            self.dig_t = 0.0
        if self.keys["attack"] and self.air <= 0 and self.Z0 + 1 <= self.pos[2] <= self.Z1 - 1:
            col = math.floor(self.pos[0])
            self.cols_done.add(col)
            if abs(self.vz) > 1.0:
                self.max_off = max(self.max_off, abs(self.pos[0] - (col + 0.5)))
                if self.lane_cols and self.lane_cols[-1] != col:
                    self.lane_cols.append(col)
                elif not self.lane_cols:
                    self.lane_cols.append(col)

    def getblock(self, x, y, z):
        if y == 72:
            return "minecraft:spruce_slab[type=bottom]" if self.post(x, z) else "minecraft:air"
        if y == 70:
            if x in self.DIVS:
                return "minecraft:water"
            return "minecraft:dirt" if (x, z) in self.trampled else "minecraft:farmland[moisture=7]"
        if y == 71 and ((x, z) in self.trampled or (x in self.DIVS and not self.BEAMS)):
            return "minecraft:air"
        if y != 71:
            return "minecraft:dirt" if y < 70 else "minecraft:air"
        if z in (self.Z0 - 1, self.Z1 + 1):
            return "minecraft:air" if x in self.GAPS else "minecraft:cobblestone"
        if not (self.Z0 <= z <= self.Z1) or not (-45 <= x <= 44):
            return "minecraft:air"
        return "minecraft:spruce_slab[type=top]" if x in self.DIVS else "minecraft:carrots[age=7]"


class CarrotPlotTest(unittest.TestCase):
    """\\farm auto on the real Carrot preset layout: plans it, then farms a whole lap and starts the next."""
    def tearDown(self):
        restore()

    def test_auto_plan_and_a_full_lap(self):
        w = self.lap(CarrotPlotWorld())
        self.assertEqual(w.post_hits, 0, "never tried to jump a post")
        self.assertEqual(w.beam_hits, 0, "jumped every beam")
        self.assertTrue(w.crossings and all(z in (w.Z0, w.Z1) for z in w.crossings),
                        f"beams crossed only on the end rows: {sorted(set(w.crossings))}")
        self.assertTrue(w.trampled, "a beam landing tramples the farmland (as in game)...")
        self.assertEqual(w.digs, 0, "...but nothing is dug: attack is off unless the crosshair is on a crop")

    def test_beams_taken_out_wades_through_the_water(self):
        """The user's idea: take the beams (and posts) out and cross through the water. No jump from the farmland,
        so nothing is trampled; climbing out of 1-deep water is a short drop."""
        class OpenWater(CarrotPlotWorld):
            BEAMS = False
        w = self.lap(OpenWater())
        self.assertGreaterEqual(w.wades, 9, "waded every strip gap")
        self.assertEqual(w.crossings, [], "no beam jumps")
        self.assertEqual(w.trampled, set(), "no farmland trampled")
        self.assertEqual(w.digs, 0)

    def test_no_digging_on_a_missing_crop(self):
        """The y 67 hole (game, 13:53): a lane ends on bare farmland (crop gone) and the step to the next column
        stalls for seconds (retries). With attack held through it, it dug 4 blocks down. Now attack is off."""
        w = CarrotPlotWorld()
        w.trampled.update({(-44, -143), (-43, -143), (-44, -142), (-43, -142)})
        install(w)
        M.getblock = w.getblock
        f = farm.Farmer(FakeGui(), FakeEQ(), self.cfg(w), None, probe=FakeProbe(w))
        real = f.back_into_lane

        def stalls(**kw):                                  # the slow, retried step at the lane end
            real(**kw)
            if math.floor(w.pos[0]) == -44:
                w.step(2.5)
        f.back_into_lane = stalls
        f.segment(1.5)
        self.assertGreaterEqual(f.col_i, 2, "got past the bare patch")
        self.assertEqual(w.digs, 0)

    def test_guard_follows_the_crosshair(self):
        w = CarrotPlotWorld()
        install(w)
        f = farm.Farmer(FakeGui(), FakeEQ(), self.cfg(w), None, probe=FakeProbe(w))
        w.rot[:] = [-90.0, 81.0]
        w.pos[:] = [-44.5, w.FEET, -120.5]
        f.guard_attack()
        self.assertTrue(w.keys["attack"], "on a crop: attack")
        w.trampled.add((-45, -121))
        f.guard_attack()
        self.assertFalse(w.keys["attack"], "on dirt: let go")

    def test_fell_in_a_hole_stops(self):
        w = CarrotPlotWorld()
        install(w)
        M.getblock = w.getblock
        f = farm.Farmer(FakeGui(), FakeEQ(), self.cfg(w), None, probe=FakeProbe(w))
        w.events.append((w.t + 3.0, lambda: w.pos.__setitem__(1, 67.0)))
        with self.assertRaises(bzauto.Interrupt) as cm:
            f.segment(1.0)
        self.assertIn("fell below the farm", str(cm.exception))
        self.assertFalse(any(w.keys.values()))

    def cfg(self, w):
        cells = {(x, z) for x in w.COLS for z in range(w.Z0, w.Z1 + 1)}
        plan = farm.plan_field(cells, (-44.0, -142.0))
        return {"crop": "carrot", "start": [plan["start"][0], w.FEET, plan["start"][1]],
                "end": [plan["end"][0], w.FEET, plan["end"][1]], "yaw": plan["yaw"], "pitch": farm.AUTO_PITCH,
                "slot": 0, "dir": plan["dir"], "step": "rows", "span": plan["span"], "along": plan["along"],
                "cols": plan["cols"]}

    def lap(self, w, minutes=40.0, full=True):
        install(w)
        M.getblock = w.getblock
        M.player_press_backward = lambda on: w.keys.__setitem__("backward", on)
        w.keys["backward"] = False
        cells = {(x, z) for x in w.COLS for z in range(w.Z0, w.Z1 + 1)}
        plan = farm.plan_field(cells, (-44.0, -142.0))
        self.assertEqual(plan["lanes"], 80)
        self.assertEqual(plan["start"], (-44.5, -142.5))
        self.assertEqual(plan["end"], (44.5, -142.5), "an even number of columns: the lap ends at the start's end")
        self.assertEqual(plan["along"], "z")
        cfg = {"crop": "carrot", "start": [plan["start"][0], w.FEET, plan["start"][1]],
               "end": [plan["end"][0], w.FEET, plan["end"][1]], "yaw": plan["yaw"], "pitch": farm.AUTO_PITCH,
               "slot": 0, "dir": plan["dir"], "step": "rows", "span": plan["span"], "along": plan["along"]}
        self.assertEqual(plan["cols"][:5], [-45, -44, -43, -42, -40])
        cfg["cols"] = plan["cols"]
        cfg["yaw"] = plan["yaw"] + 0.05            # held exact in game (lane 1: 0.01 drift); a hair off here
        f = farm.Farmer(FakeGui(), FakeEQ(), cfg, None, probe=FakeProbe(w))
        rng = random.Random(7)
        real_pump = f.pump

        def slow_pump():                                  # the game's slow moments (inventory reads etc.)
            if rng.random() < 0.08:
                w.step(0.3)
            real_pump()
        f.pump = slow_pump
        steps = []
        real_step = f.row_step

        def timed_step():
            t0, jump = w.t, abs(f.cols[f.col_i + 1] - f.cols[f.col_i]) > 1 if f.col_i + 1 < len(f.cols) else False
            real_step()
            steps.append((w.t - t0, jump))
        f.row_step = timed_step
        why = f.segment(minutes)
        self.assertEqual(why, "time")
        self.assertFalse(any(w.keys.values()))
        if not full:
            return w
        plain = [t for t, j in steps if not j]
        jumps = [t for t, j in steps if j]
        self.assertLess(max(plain), 2.0, f"a one-block step is quick, no back and forth: worst {max(plain):.1f}s")
        self.assertLess(max(jumps), 4.0, f"a beam step: worst {max(jumps):.1f}s")
        self.assertTrue(set(w.COLS) <= w.cols_done, f"missed columns: {sorted(set(w.COLS) - w.cols_done)}")
        lap1 = w.lane_cols[:80]
        self.assertEqual(lap1, plan["cols"], "each column once, in order, no strip farmed twice")
        self.assertLess(w.max_off, 0.3, "stays on the column's x (no W/S mid-lane: x is fixed at each lane end)")
        self.assertLess(w.on_beam_col, 0.5)
        self.assertEqual(w.warps, 1, "starts where you stand (no warp); one /warp garden after the lap")
        self.assertGreaterEqual(len(w.lane_cols), 81, "then the next lap")
        self.assertEqual(f.lost_in_row, 0)
        return w


class CarrotResumeTest(unittest.TestCase):
    """You interfere mid-lane (nudge the player, turn the camera): it carries on from that column, no warp."""
    def tearDown(self):
        restore()

    def test_pause_mid_lane_resumes_in_place(self):
        w = CarrotPlotWorld()
        install(w)
        M.getblock = w.getblock
        cells = {(x, z) for x in w.COLS for z in range(w.Z0, w.Z1 + 1)}
        plan = farm.plan_field(cells, (-44.0, -142.0))
        cfg = {"crop": "carrot", "start": [plan["start"][0], w.FEET, plan["start"][1]],
               "end": [plan["end"][0], w.FEET, plan["end"][1]], "yaw": plan["yaw"], "pitch": farm.AUTO_PITCH,
               "slot": 0, "dir": plan["dir"], "step": "rows", "span": plan["span"], "along": plan["along"],
               "cols": plan["cols"]}
        f = farm.Farmer(FakeGui(), FakeEQ(), cfg, None, probe=FakeProbe(w))
        f.segment(1.2)                                     # a few lanes in
        col_before = f.col_i
        self.assertGreaterEqual(col_before, 2)
        w.pos[0] += 0.4                                    # you bump the player sideways...
        w.rot[0] += 35.0                                   # ...and turn the camera
        f.expect = None                                    # (what wait_until_quiet leaves)
        f.segment(40.0)
        self.assertEqual(w.warps, 1, "no warp on resuming; only the one after the lap")
        self.assertEqual(w.lane_cols[:80], plan["cols"], "carried on in the same column, then in order")
        self.assertEqual(w.post_hits + w.beam_hits, 0)

    def test_camera_moved_right_after_your_input_is_a_pause(self):
        w = CarrotPlotWorld()
        install(w)
        f = farm.Farmer(FakeGui(), FakeEQ(), {"crop": "carrot", "start": list(w.start), "end": list(w.end),
                                              "yaw": -90.0, "pitch": 81.0, "slot": 0, "dir": "right"}, None,
                        probe=FakeProbe(w))
        f.expect = (-90.0, 81.0)
        w.rot[:] = [-60.0, 70.0]
        f.user_at = w.t - 1.0
        with self.assertRaises(bzauto.UserActive):
            f.verify_rot()
        f.user_at = w.t - 60.0
        with self.assertRaises(bzauto.Interrupt):
            f.verify_rot()


class GoToStartTest(unittest.TestCase):
    """\\farm auto: from anywhere near the farm it flies over, lands and walks onto the start (no warp)."""
    def tearDown(self):
        restore()

    def farmer(self, w):
        cfg = {"crop": "potato", "start": list(w.start), "end": [w.start[0] + 60, 100.0, w.start[2]], "yaw": -90.0,
               "pitch": 70.0, "slot": 0, "dir": "right", "step": "rows", "span": [0.5, 93.5], "along": "z"}
        return farm.Farmer(FakeGui(), FakeEQ(), cfg, None, probe=FakeProbe(w))

    def test_flies_over_and_lands_on_the_start(self):
        """...like a player: a few separate curved turns (not a camera glued to the target every frame), looking
        ahead at an everyday pitch, not down at a point in the air."""
        w = World("free")
        install(w)
        w.start = (-44.5, 100.0, 0.5)
        w.pos[:] = [40.0, 100.0, 70.0]            # ~110 blocks away (e.g. paused, then wandered off)
        f = self.farmer(w)
        looks, pitches = [], []
        real_turn = farm.curve_turn

        def counting_turn(yaw, pitch, *a, **kw):
            looks.append((yaw, pitch, w.flying))
            return real_turn(yaw, pitch, *a, **kw)
        farm.curve_turn = counting_turn
        real_set = M.player_set_orientation

        def watch(y, p):
            if w.flying and any(lk[2] for lk in looks[:-1]):       # after the first turn in flight has finished
                pitches.append(p)
            real_set(y, p)
        M.player_set_orientation = watch
        try:
            f.go_to_start()
        finally:
            farm.curve_turn = real_turn
            M.player_set_orientation = real_set
        self.assertLess(farm.xz_dist(w.pos, w.start), 0.3)
        self.assertFalse(w.flying)
        self.assertEqual(w.warps, 0)
        self.assertFalse(any(w.keys.values()))
        flying_looks = [lk for lk in looks if lk[2]]
        self.assertTrue(1 <= len(flying_looks) <= 10, f"a few separate turns in flight, got {len(flying_looks)}")
        self.assertLessEqual(max(pitches), farm.CRUISE_PITCH[1] + 8, "looks ahead, not down at a point")

    def test_rewarp_warps_onto_the_spawn_by_default(self):
        w = World("free")
        install(w)
        w.start = (-44.5, 100.0, 0.5)
        w.pos[:] = [15.0, 100.0, 0.5]             # the farm's far end
        f = self.farmer(w)
        f.rewarp("farm done")
        self.assertLess(farm.xz_dist(w.pos, w.start), 0.3)
        self.assertEqual(w.warps, 1)
        self.assertFalse(w.flying)

    def test_warp_landing_a_few_blocks_off_walks_and_lines_up(self):
        w = World("free")
        install(w)
        w.start = (-44.5, 100.0, 0.5)
        w.pos[:] = [15.0, 100.0, 0.5]
        f = self.farmer(w)
        real = M.execute

        def warp_off(cmd):
            real(cmd)
            w.pos[:] = [w.start[0] + 2.6, 100.0, w.start[2] - 3.1]   # the spawn isn't quite on the start
        M.execute = warp_off
        f.rewarp("farm done")
        self.assertLess(farm.xz_dist(w.pos, w.start), 0.35)
        self.assertFalse(w.flying)
        self.assertFalse(any(w.keys.values()))

    def test_rewarp_flies_back_when_allowed(self):
        w = World("free")
        install(w)
        w.start = (-44.5, 100.0, 0.5)
        w.pos[:] = [15.0, 100.0, 0.5]
        f = self.farmer(w)
        farm.FLY_TO_START = True
        try:
            f.rewarp("farm done")
        finally:
            farm.FLY_TO_START = False
        self.assertLess(farm.xz_dist(w.pos, w.start), 0.3)
        self.assertEqual(w.warps, 0)


class PestTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def test_hunts_and_kills_pests_then_farms_on(self):
        w = World("drop", lanes=4)
        install(w)
        w.pests = [[10.0, 99.0, 6.0], [2.0, 100.5, -5.0], [16.0, 98.0, 9.0]]
        f = make_farmer(w, vacuum=True)
        why = f.segment(2.0)
        self.assertEqual(why, "pests")
        f.hunt()
        self.assertEqual(w.pests, [], "every pest vacuumed")
        self.assertEqual(f.killed, 3)
        self.assertFalse(w.flying, "landed after the hunt")
        self.assertEqual(w.slot, 0, "back on the hoe")
        self.assertEqual(f.slot, 0)
        self.assertLess(farm.xz_dist(w.pos, w.start), 1.0, "warped back to the farm start")
        self.assertFalse(any(w.keys.values()))
        self.assertEqual(f.segment(0.5), "time", "farms on afterwards")

    def test_no_vacuum_means_no_hunt(self):
        w = World("drop", lanes=4)
        install(w)
        w.pests = [[10.0, 99.0, 6.0], [2.0, 100.5, -5.0], [16.0, 98.0, 9.0]]
        f = make_farmer(w, vacuum=False)
        self.assertEqual(f.segment(0.5), "time")
        self.assertFalse(w.flying)

    def test_cant_fly_gives_up_quietly(self):
        w = World("drop", lanes=4)
        install(w)
        w.mayfly = False
        w.pests = [[10.0, 99.0, 6.0]] * 3
        f = make_farmer(w, vacuum=True)
        f.pests = 3
        f.hunt()
        self.assertEqual(f.killed, 0)
        self.assertGreater(f.hunt_after, w.t + 1000)
        self.assertEqual(w.slot, 0)

    def test_pest_recognition(self):
        self.assertEqual(farm.is_pest({"head_id": "MITE_CREATURE", "head": "", "name": ""}), "body")
        self.assertEqual(farm.is_pest({"head_id": "", "head": "", "name": "\u0d60 Mite 3\u2764"}), "tag")
        self.assertEqual(farm.is_pest({"head_id": "", "head": "", "name": "Field Mouse"}), "tag")
        self.assertIsNone(farm.is_pest({"head_id": "", "head": "", "name": "Bazaar"}))
        self.assertIsNone(farm.is_pest({"head_id": "", "head": "Fly", "name": ""}), "a bare head item isn't enough")
        self.assertIsNone(farm.is_pest({"head_id": "", "head": "", "name": "Butterfly Garden"}))


class StubTrader:
    """Just what Farmer.pull_stock uses, with a real Ledger in a temp file."""
    def __init__(self, inv, sack, bid=234.0, bought_week=4_600_000):
        from bz import trader as T
        self.ledger = T.Ledger(os.path.join(tempfile.mkdtemp(), "state.json"))
        self.products = {"ENCHANTED_CARROT": types.SimpleNamespace(bid=bid, bought_week=bought_week)}
        self.names = {"ENCHANTED_CARROT": "Enchanted Carrot"}
        self.inv, self.sack = inv, sack
        self.last_orders = []
        self.gfs_calls = []
        self.no_trade = set()
        self.log_pos = 0

    def read_game_log(self):
        return []

    def route_chat(self, text):
        pass

    def inventory_counts(self):
        return {"ENCHANTED_CARROT": self.inv} if self.inv else {}

    def free_inventory_slots(self):
        return 30 - (self.inv + 63) // 64

    def stack(self, pid):
        return 64

    def pid_of(self, name):
        return "ENCHANTED_CARROT"

    def is_ours(self, o):
        return True


class PullStockTest(unittest.TestCase):
    def tearDown(self):
        restore()

    def setup(self, inv=0, sack=100_000, **kw):
        w = World("drop", lanes=2)
        install(w)
        t = StubTrader(inv, sack, **kw)

        def execute(cmd):
            parts = cmd.split()
            if parts[0] == "/gfs":
                n = int(parts[-1])
                t.gfs_calls.append(cmd)
                k = min(n, t.sack)
                t.sack -= k
                t.inv += k
        M.execute = execute
        f = farm.Farmer(FakeGui(), FakeEQ(), {"crop": "carrot", "start": list(w.start), "end": list(w.end),
                                              "yaw": 0.0, "pitch": 30.0, "slot": 0}, t, probe=FakeProbe(w))
        return f, t

    def test_pulls_and_books_at_instant_sell(self):
        f, t = self.setup()
        f.pull_stock()
        it = t.ledger.items["ENCHANTED_CARROT"]
        self.assertEqual(it.lot.qty, t.inv)
        self.assertEqual(it.lot.qty, 16 * 64)            # MAX_PULL_STACKS, inventory had room
        self.assertAlmostEqual(it.lot.cost, 234.0)
        self.assertEqual(t.gfs_calls, ["/gfs ENCHANTED_CARROT 1024"])

    def test_nothing_pulled_while_an_offer_is_open(self):
        f, t = self.setup()
        t.ledger.bought("ENCHANTED_CARROT", 500, 234.0)
        f.pull_stock()
        self.assertEqual(t.gfs_calls, [])
        self.assertEqual(t.ledger.items["ENCHANTED_CARROT"].lot.qty, 500)

    def test_value_and_flow_limits(self):
        f, t = self.setup(bid=62_000.0, bought_week=168 * 30)    # pricey and slow: 30 an hour
        f.pull_stock()
        self.assertEqual(t.ledger.items["ENCHANTED_CARROT"].lot.qty, 30)

    def test_inventory_stock_counts_toward_the_pull(self):
        f, t = self.setup(inv=100)
        f.pull_stock()
        self.assertEqual(t.ledger.items["ENCHANTED_CARROT"].lot.qty, t.inv)
        self.assertEqual(t.gfs_calls, ["/gfs ENCHANTED_CARROT 924"])

    def test_farm_stock_is_not_charged_to_the_trader_cap(self):
        tr = bzauto.Trader.__new__(bzauto.Trader)
        from bz import trader as T
        tr.ledger = T.Ledger(os.path.join(tempfile.mkdtemp(), "state.json"))
        tr.ledger.bought("ENCHANTED_CARROT", 1000, 234.0)
        tr.ledger.bought("ENCHANTED_COAL", 10, 100.0)
        tr.no_trade = {"ENCHANTED_CARROT"}
        tr.spent_cycle = 0.0
        self.assertAlmostEqual(tr.committed([]), 1000.0)



# ============================================================ V5 ports (2026-12-19 night)

class RangedProbe(FakeProbe):
    """Only what's within the probe radius of you (the real probe's behaviour), plus V5's Silverfish entities."""
    def stands(self, radius):
        e = (self.w.pos[0], self.w.pos[1], self.w.pos[2])
        return [st for st in super().stands(radius) if math.dist(st["pos"], e) <= radius]

    def mobs(self, radius):
        e = (self.w.pos[0], self.w.pos[1], self.w.pos[2])
        return [(p[0], p[1] + 1.25, p[2], 0.3) for p in self.w.pests if math.dist(p, e) <= radius]


class V5PestTest(unittest.TestCase):
    def tearDown(self):
        restore()
        farm.tab_lines = lambda: []

    def test_tab_and_scoreboard_parsing(self):
        tab = ["Pests:", " Alive: 3", " Plots: 4, 7, 12", " Cooldown: 1m 30s", "Pest Traps: 1/3", "Spray: None"]
        self.assertEqual(farm.parse_pests_tab(tab), {"alive": 3, "plots": ["4", "7", "12"], "cooldown": 90,
                                                     "spray": "None"})
        self.assertEqual(farm.parse_pests_tab(["Pests:", " Alive: 0", " Plots: None", " Cooldown: READY"]),
                         {"alive": 0, "plots": [], "cooldown": 0, "spray": None})
        self.assertIsNone(farm.parse_pests_tab(["Skills:", " Farming 50"])["alive"])
        self.assertEqual(farm.parse_plot_line(["The Garden \u0d60 x5", "Plot - 7 \u0d60 x2"]), ("7", 2))
        self.assertEqual(farm.parse_plot_line(["Plot - 12"]), ("12", 0))
        self.assertEqual(farm.parse_plot_line(["The Garden"]), (None, None))

    def test_vacuum_range_by_item(self):
        w = World("drop", lanes=2)
        install(w)
        f = make_farmer(w, vacuum=True)
        self.assertEqual(f.vacuum_range(), 5.0)
        f.gui.inventory = lambda: [types.SimpleNamespace(index=2, sb_id="INFINI_VACUUM_HOOVERIUS", count=1, name="")]
        self.assertEqual(f.vacuum_range(), 15.0)

    def test_silverfish_entities_are_found_and_preferred(self):
        w = World("drop", lanes=2)
        install(w)
        w.pests = [[w.pos[0] + 6, 99.0, 4.0]]
        f = farm.Farmer(FakeGui(), FakeEQ(), {"crop": "carrot", "start": list(w.start), "end": list(w.end), "yaw": 0.0,
                                              "pitch": 30.0, "slot": 0}, None, probe=RangedProbe(w))
        pts = f.find_pests()
        self.assertEqual(len(pts), 1, "the rig's stands and the Silverfish are one pest")
        self.assertAlmostEqual(pts[0][1], 99.0 + 1.25 + 0.15)

    def test_hops_to_the_infested_plot_from_the_tab_list(self):
        w = World("drop", lanes=4)
        install(w)
        far = [[150.0, 99.0, 150.0], [158.0, 100.0, 146.0]]
        w.pests = [list(p) for p in far]
        farm.tab_lines = lambda: (["Pests:", f" Alive: {len(w.pests)}", " Plots: 7" if w.pests else " Plots: None"])
        on7 = lambda: math.hypot(w.pos[0] - 150, w.pos[2] - 150) < 60

        def board():
            n = len(w.pests)
            plot = "7" if on7() else "1"
            here = n if plot == "7" else 0
            return ["The Garden" + (f" \u0d60 x{n}" if n else ""), f"Plot - {plot}" + (f" \u0d60 x{here}" if here else "")]
        bzauto.scoreboard_lines = board
        sent = []
        real = M.execute

        def execute(cmd):
            sent.append(cmd)
            if cmd == "/tptoplot 7":
                w.pos[:] = [140.0, 100.0, 140.0]
                w.flying = True                           # (the sim's lane farm clamps walking to its own x range)
            else:
                real(cmd)
        M.execute = execute
        f = farm.Farmer(FakeGui(), FakeEQ(), {"crop": "carrot", "start": list(w.start), "end": list(w.end), "yaw": 0.0,
                                              "pitch": 30.0, "slot": 0}, None, probe=RangedProbe(w))
        f.gui.vacuum = True
        f.check_pests(board())
        self.assertEqual(f.pests, 2)
        self.assertEqual(f.pest_plots, ["7"])
        f.hunt()
        self.assertIn("/tptoplot 7", sent)
        self.assertEqual(w.pests, [])
        self.assertEqual(f.killed, 2)
        self.assertLess(farm.xz_dist(w.pos, w.start), 1.0, "warped back to the farm afterwards")
        self.assertFalse(any(w.keys.values()))

    def test_in_range_it_turns_only_when_far_off(self):
        """V5's kill rule: in range, a pest that's moved a little doesn't make it turn again."""
        w = World("drop", lanes=2)
        install(w)
        w.pests = [[w.pos[0], 99.0, 3.5]]
        f = make_farmer(w, vacuum=True)
        turns = []
        real = f.look
        f.look = lambda y, p: (turns.append((y, p)), real(y, p))
        f.pests = 1
        f.chase(f.find_pests()[0])
        self.assertLessEqual(len(turns), 2)


class SprayJunkTest(unittest.TestCase):
    def tearDown(self):
        restore()
        farm.tab_lines = lambda: []

    def test_sprays_when_the_plot_has_none(self):
        w = World("drop", lanes=2)
        install(w)
        farm.tab_lines = lambda: ["Area: Garden", "Spray: None"]
        f = make_farmer(w)
        f.gui.inventory = lambda: [types.SimpleNamespace(index=3, sb_id="SPRAYONATOR", count=1, name="Sprayonator")]
        uses = []
        M.player_press_use = lambda on: uses.append((on, w.slot))
        f.maybe_spray()
        self.assertEqual([u for u in uses if u[0]], [(True, 3)])
        self.assertEqual(uses[-1], (False, 3))
        self.assertEqual(w.slot, 0)
        self.assertEqual(f.slot, 0)
        uses.clear()
        f.maybe_spray()
        self.assertFalse(any(u[0] for u in uses), "checks again only after SPRAY_CHECK_SECS")
        farm.tab_lines = lambda: ["Spray: Fine Flour (3m)"]
        f.spray_at = 0
        f.maybe_spray()
        self.assertFalse(any(u[0] for u in uses))

    def test_not_enough_material_turns_it_off(self):
        w = World("drop", lanes=2)
        install(w)
        f = make_farmer(w)
        f.spray_used = farm.time.time()
        f.events.q.put(types.SimpleNamespace(type="chat", message="You don't have enough Compost!"))
        f.pump()
        self.assertTrue(f.spray_off)

    def test_sells_pest_drops_to_trades(self):
        w = World("drop", lanes=2)
        install(w)
        import bzgui
        f = make_farmer(w)
        inv = [types.SimpleNamespace(index=i, sb_id="ENCHANTED_CARROT", count=64, name="Enchanted Carrot")
               for i in range(9, 33)]
        inv += [types.SimpleNamespace(index=33, sb_id="BEADY_EYES", count=3, name="Beady Eyes"),
                types.SimpleNamespace(index=34, sb_id="ATMOSPHERIC_FILTER", count=1, name="Atmospheric Filter"),
                types.SimpleNamespace(index=35, sb_id="SQUEAKY_TOY", count=1, name="Squeaky Toy")]
        f.gui.inventory = lambda: inv
        state = {"open": False, "clicked": []}

        def execute(cmd):
            state["open"] = cmd == "/trades"
        M.execute = execute

        def screen():
            if not state["open"]:
                return None
            slots = [bzgui.Slot(index=10, name="Rune", count=1, sb_id="")]            # an NPC offer: not ours
            for it in inv:
                mi = 54 + (it.index - 9)
                if mi not in state["clicked"]:
                    slots.append(bzgui.Slot(index=mi, name=it.name, count=it.count, sb_id=it.sb_id))
            return bzgui.Screen(kind="container", cls="Container", title="Trades", slots=slots, size=54)
        f.gui.screen = screen
        f.gui.wait_for = lambda pred, timeout=5.0: screen() if pred(screen()) else None
        f.gui.click = lambda i, button=0, shift=False: state["clicked"].append(i)
        f.gui.close = lambda: state.update(open=False)
        f.maybe_sell_junk()
        self.assertEqual(sorted(state["clicked"]), [78, 79, 80])
        self.assertFalse(state["open"])
        self.assertEqual(f.junk_sold, 3)


if __name__ == "__main__":
    unittest.main()
