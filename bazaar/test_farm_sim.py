"""Offline simulation of scripts/farm.py: a fake player walks a fake lane farm on a fake clock (no game needed).
Checks lane changes (drop and step farms), the rewarp after a lap, and the watchdog. Run from bazaar/:
python -m unittest -v test_farm_sim
"""
import os
import queue
import sys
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


class World:
    """Lanes along x from 0 to L. drop: lane k at y = 100 - 3k, a hole at each lane's end drops you into the next.
    step: every lane at y = 100, lane k at z = 3k; walls at both x ends; W walks to the next lane."""
    SPEED = 5.0          # blocks/s sideways
    FALL = 12.0

    def __init__(self, mode="drop", lanes=4, length=20.0):
        self.mode, self.n, self.L = mode, lanes, length
        self.t = 1_000_000.0
        self.keys = {k: False for k in ("left", "right", "forward", "attack")}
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
            if self.fall_to is not None:
                self.pos[1] = max(self.fall_to, self.pos[1] - self.FALL * d)
                if self.pos[1] <= self.fall_to:
                    self.fall_to = None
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

    def inventory(self):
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
    for k in ("left", "right", "forward", "attack"):
        setattr(M, f"player_press_{k}", lambda on, k=k: world.keys.__setitem__(k, on))
    for k in ("backward", "jump", "sprint", "sneak", "use"):
        setattr(M, f"player_press_{k}", lambda on: None)
    M.player_inventory = lambda: [types.SimpleNamespace(slot=0, selected=True)]
    M.player_inventory_select_slot = lambda n: 0

    def execute(cmd):
        if cmd.startswith("/warp garden"):
            world.warps += 1
            world.pos[:] = list(world.start)
            world.fall_to = None
    M.execute = execute
    bzauto.scoreboard_lines = lambda: ["The Garden", "Plot - 2"]


def restore():
    farm.time = _time
    bzauto.time = _time


def make_farmer(world, step=0.0):
    cfg = {"crop": "carrot", "start": list(world.start), "end": list(world.end), "yaw": 0.0, "pitch": 30.0,
           "slot": 0, "dir": "left", "step": step}
    return farm.Farmer(FakeGui(), FakeEQ(), cfg, None)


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
                                              "yaw": 0.0, "pitch": 30.0, "slot": 0}, t)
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


if __name__ == "__main__":
    unittest.main()
