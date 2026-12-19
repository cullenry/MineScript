"""Offline tests for scripts/pathing.py: block classes, A*, smoothing, and the walker on a small physics sim
(walk speed, step-ups only with a jump, falling, walls stop you).
Run from bazaar/:  python -m unittest -v test_pathing
"""
import math
import os
import random
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

fake_m = types.ModuleType("minescript")
fake_m.EventType = types.SimpleNamespace(KEY="key", CHAT="chat", MOUSE="mouse")
fake_m.echo = lambda *a: None
sys.modules.setdefault("minescript", fake_m)
sys.modules.setdefault("java", types.ModuleType("java"))
sys.path.insert(0, SCRIPTS)
import pathing  # noqa: E402

M = sys.modules["minescript"]
P = pathing


def floor(x0, x1, z0, z1, y=99, block="minecraft:stone"):
    return {(x, y, z): block for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)}


class ClassifyTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(P.classify(None), P.AIR)
        self.assertEqual(P.classify("minecraft:stone"), P.SOLID)
        self.assertEqual(P.classify("minecraft:torch"), P.AIR)
        self.assertEqual(P.classify("minecraft:wall_torch[facing=north]"), P.AIR)
        self.assertEqual(P.classify("minecraft:oak_sign[rotation=0]"), P.AIR)
        self.assertEqual(P.classify("minecraft:stone_slab[type=bottom,waterlogged=false]"), P.HALF)
        self.assertEqual(P.classify("minecraft:stone_slab[type=top,waterlogged=false]"), P.SOLID)
        self.assertEqual(P.classify("minecraft:stone_brick_stairs[facing=east,half=bottom,shape=straight]"), P.HALF)
        self.assertEqual(P.classify("minecraft:cobblestone_wall[up=true]"), P.TALL)
        self.assertEqual(P.classify("minecraft:oak_fence"), P.TALL)
        self.assertEqual(P.classify("minecraft:lava[level=0]"), P.DANGER)
        self.assertEqual(P.classify("minecraft:water[level=0]"), P.WATER)
        self.assertEqual(P.classify("minecraft:light_blue_stained_glass_pane"), P.TALL)
        self.assertEqual(P.classify("minecraft:gray_wool"), P.SOLID)
        self.assertEqual(P.classify("minecraft:barrier"), P.SOLID)

    def test_block_world_reads_cubes_once(self):
        calls = []

        class Reg:
            def __init__(self, lo, hi):
                n = P.CUBE ** 3
                self.blocks = tuple("minecraft:stone" if (i // (P.CUBE * P.CUBE)) % P.CUBE == 3 else None
                                    for i in range(n))
                self.min_pos, self.max_pos = lo, hi

        def get(lo, hi):
            calls.append(lo)
            return Reg(lo, hi)
        w = P.BlockWorld(get)
        self.assertEqual(w.kind(5, 3, 7), P.SOLID)
        self.assertEqual(w.kind(5, 4, 7), P.AIR)
        self.assertEqual(w.kind(-1, 3, -1), P.SOLID)        # another cube (negative coords)
        self.assertEqual(len(calls), 2)
        w.kind(6, 3, 8)
        self.assertEqual(len(calls), 2)


class AStarTest(unittest.TestCase):
    def test_straight_and_around_a_wall(self):
        b = floor(-2, 12, -6, 6)
        for z in range(-3, 4):                               # wall across x=5, 2 high, open at |z| > 3
            b[(5, 100, z)] = b[(5, 101, z)] = "minecraft:stone"
        w = P.DictWorld(b)
        path = P.find_path(w, (0, 100, 0), [(10, 100, 0)], radius=0.5)
        self.assertIsNotNone(path)
        self.assertTrue(all((p[0], p[2]) not in {(5, z) for z in range(-3, 4)} for p in path))
        self.assertEqual(path[-1][:3], (10, 100, 0))
        legs = P.smooth(w, path)
        self.assertLessEqual(len(legs), 4, legs)             # a few straight legs, not 20 nodes

    def test_step_up_needs_a_jump_and_drops_are_fine(self):
        b = floor(0, 10, -1, 1)
        b.update(floor(5, 10, -1, 1, y=100))                 # a 1-block step at x=5
        w = P.DictWorld(b)
        path = P.find_path(w, (0, 100, 0), [(9, 101, 0)], radius=0.5)
        self.assertIsNotNone(path)
        jumps = [p for p in path if p[4]]
        self.assertEqual(len(jumps), 1)
        self.assertEqual(jumps[0][0], 5)
        back = P.find_path(w, (9, 101, 0), [(0, 100, 0)], radius=0.5)
        self.assertIsNotNone(back)
        self.assertFalse(any(p[4] for p in back))           # walking off: no jump

    def test_two_high_wall_blocks_and_no_headroom_no_jump(self):
        b = floor(0, 10, -1, 1)
        b.update(floor(5, 10, -1, 1, y=100))
        b.update(floor(5, 10, -1, 1, y=101))                 # 2 high: can't climb
        w = P.DictWorld(b)
        self.assertIsNone(P.find_path(w, (0, 100, 0), [(9, 102, 0)], radius=0.5))
        b2 = floor(0, 10, -1, 1)
        b2.update(floor(5, 10, -1, 1, y=100))
        b2.update(floor(0, 4, -1, 1, y=102))                 # a ceiling over you: no room to jump
        self.assertIsNone(P.find_path(P.DictWorld(b2), (0, 100, 0), [(9, 101, 0)], radius=0.5))

    def test_slab_steps_need_no_jump(self):
        b = floor(0, 10, -1, 1)
        b[(4, 100, 0)] = b[(4, 100, -1)] = b[(4, 100, 1)] = "minecraft:stone_slab[type=bottom]"
        b.update(floor(5, 10, -1, 1, y=100))
        w = P.DictWorld(b)
        path = P.find_path(w, (0, 100, 0), [(9, 101, 0)], radius=0.5)
        self.assertIsNotNone(path)
        self.assertFalse(any(p[4] for p in path))

    def test_no_corner_cutting_and_lava_kept_away(self):
        b = floor(0, 6, 0, 6)
        b[(3, 100, 2)] = b[(3, 101, 2)] = "minecraft:stone"
        w = P.DictWorld(b)
        path = P.find_path(w, (2, 100, 2), [(4, 100, 3)], radius=0.1)
        for a, c in zip(path, path[1:]):
            if a[0] != c[0] and a[2] != c[2]:
                self.assertTrue(P.passable(w.kind(c[0], 100, a[2])) and P.passable(w.kind(a[0], 100, c[2])))
        b = floor(0, 12, -2, 2)
        for x in range(4, 9):
            b[(x, 99, 0)] = "minecraft:lava"
        path = P.find_path(P.DictWorld(b), (0, 100, 0), [(11, 100, 0)], radius=0.5)
        self.assertTrue(all(not (4 <= p[0] <= 8 and p[2] == 0) for p in path))

    def test_several_goals_nearest_reachable(self):
        b = floor(0, 20, -1, 1)
        w = P.DictWorld(b)
        path = P.find_path(w, (0, 100, 0), [(18, 100, 0), (5, 100, 0), (40, 100, 0)], radius=1)
        self.assertLessEqual(path[-1][0], 6)

    def test_from_floor(self):
        self.assertEqual(P.from_floor([(141, 151, 24)]), [(141, 152, 24)])


# ============================================================ walker sim

class Body:
    """Kinematics only: walk/sprint along the yaw while W is held; a 1-block step needs a jump; fall to the floor."""
    def __init__(self, world, pos, yaw=0.0, mult=1.0):
        self.mult = mult                                     # SkyBlock Speed: 2-4x vanilla
        self.w = world
        self.pos = list(pos)
        self.rot = [yaw, 10.0]
        self.keys = set()
        self.t = 0.0
        self.air = 0.0
        self.sets = 0

    def solid_at(self, x, y, z):
        return not P.passable(self.w.kind(math.floor(x), math.floor(y), math.floor(z)))

    def step(self, dt):
        while dt > 1e-9:
            d = min(dt, 0.01)
            dt -= d
            self.t += d
            if "jump" in self.keys and self.air <= 0 and self.on_ground():
                self.air = 0.45
            if "forward" in self.keys:
                spd = (5.6 if "sprint" in self.keys else 4.3) * self.mult
                yaw = math.radians(self.rot[0])
                nx = self.pos[0] - math.sin(yaw) * spd * d
                nz = self.pos[2] + math.cos(yaw) * spd * d
                lift = 1.2 if self.air > 0 else 0.6
                y = self.pos[1]
                for tx, tz in ((nx, nz), (nx, self.pos[2]), (self.pos[0], nz)):
                    feet = self.floor_under(tx, y + lift, tz)
                    if feet is not None and feet <= y + lift and not self.solid_at(tx, feet + 0.1, tz) \
                            and not self.solid_at(tx, feet + 1.1, tz):
                        self.pos[0], self.pos[2] = tx, tz
                        if feet > y:
                            self.pos[1] = feet
                        break
            if self.air > 0:
                self.air -= d
            f = self.floor_under(self.pos[0], self.pos[1] + 0.01, self.pos[2])
            if f is not None and f < self.pos[1] and self.air <= 0:
                self.pos[1] = max(f, self.pos[1] - 12 * d)

    def floor_under(self, x, y, z):
        for yy in range(math.floor(y), math.floor(y) - 6, -1):
            k = self.w.kind(math.floor(x), yy, math.floor(z))
            if k == P.HALF:
                return yy + 0.5
            if not P.passable(k):
                return yy + 1.0
        return None

    def on_ground(self):
        f = self.floor_under(self.pos[0], self.pos[1] + 0.01, self.pos[2])
        return f is not None and abs(f - self.pos[1]) < 0.05


def install(body):
    M.player = lambda: types.SimpleNamespace(position=tuple(body.pos))
    M.player_orientation = lambda: tuple(body.rot)

    def setter(name):
        def f(on):
            (body.keys.add if on else body.keys.discard)(name)
        return f
    for k in ("forward", "sprint", "jump", "sneak", "backward", "left", "right"):
        setattr(M, f"player_press_{k}", setter(k))


def make_walker(world, body, turns):
    def look(yaw, pitch, pace):
        turns.append((yaw, pitch))
        body.step(0.25 * pace)                               # a turn takes a moment (keys stay held)
        body.rot[:] = [yaw, pitch]

    return P.Walker(world, look=look, sleep=body.step, rng=random.Random(4))


class WalkerTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(M, k, None) for k in ("player", "player_orientation")}
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def sim_clock(self, body):
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)

    def test_walks_an_l_shaped_corridor_in_a_few_turns(self):
        b = floor(-1, 14, -1, 14)
        for x in range(-1, 15):                              # walls: corridor along z at x 0..1, then along x at z 12..13
            for z in range(-1, 15):
                inside = (0 <= x <= 1 and 0 <= z <= 13) or (0 <= x <= 13 and 12 <= z <= 13)
                if not inside:
                    b[(x, 100, z)] = b[(x, 101, z)] = "minecraft:stone"
        w = P.DictWorld(b)
        body = Body(w, (0.5, 100.0, 0.5))
        install(body)
        self.sim_clock(body)
        turns = []
        ok = make_walker(w, body, turns).go([(12, 100, 12)], radius=1.0)
        self.assertTrue(ok, body.pos)
        self.assertLess(math.hypot(body.pos[0] - 12.5, body.pos[2] - 12.5), 1.6)
        self.assertLessEqual(len(turns), 6, turns)             # one per leg (plus small corrections), not per frame
        self.assertFalse(body.keys)                           # keys released
        self.assertLess(body.t, 15)

    def test_hops_up_a_step(self):
        b = floor(0, 12, -1, 1)
        b.update(floor(6, 12, -1, 1, y=100))
        w = P.DictWorld(b)
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
        install(body)
        self.sim_clock(body)
        ok = make_walker(w, body, []).go([(11, 101, 0)], radius=1.0)
        self.assertTrue(ok, body.pos)
        self.assertGreaterEqual(body.pos[1], 101.0)

    def test_no_route_returns_false(self):
        b = floor(0, 5, -1, 1)
        w = P.DictWorld(b)
        body = Body(w, (0.5, 100.0, 0.5))
        install(body)
        self.sim_clock(body)
        self.assertFalse(make_walker(w, body, []).go([(40, 100, 0)], radius=1.0))
        self.assertFalse(body.keys)



class LoadingWorld(P.DictWorld):
    """Only blocks within `view` of the body are loaded (the rest reads as air), like the game's render distance."""
    def __init__(self, blocks, body_ref, view=40):
        super().__init__(blocks)
        self.body_ref, self.view = body_ref, view

    def kind(self, x, y, z):
        b = self.body_ref[0]
        if b is not None and abs(x - b.pos[0]) > self.view:
            return P.AIR
        return super().kind(x, y, z)


class FixesTest(unittest.TestCase):
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def test_already_there_is_arrived_not_a_crash(self):
        w = P.DictWorld(floor(-3, 3, -3, 3))
        body = Body(w, (0.5, 100.0, 0.5))
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        turns = []
        self.assertTrue(make_walker(w, body, turns).go([(1, 100, 0)], radius=1.5))
        self.assertEqual(turns, [])

    def test_search_gives_the_closest_point_when_out_of_reach(self):
        w = P.DictWorld(floor(0, 30, -1, 1))                 # the floor ends at x=30; the goal is at 80
        self.assertIsNone(P.find_path(w, (0, 100, 0), [(80, 100, 0)]))
        path, done, info = P.search(w, (0, 100, 0), [(80, 100, 0)])
        self.assertFalse(done)
        self.assertEqual(path[-1][0], 30, info)
        path, done, _ = P.search(P.DictWorld(floor(0, 3, -1, 1)), (0, 100, 0), [(80, 100, 0)])
        self.assertIsNone(path, "no real progress: no partial route")

    def test_walks_past_the_render_distance_in_segments(self):
        ref = [None]
        w = LoadingWorld(floor(-2, 110, -2, 2), ref, view=40)
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
        ref[0] = body
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.2), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=body.step, log=logs.append, rng=random.Random(2))
        self.assertTrue(walker.go([(100, 100, 0)], radius=1.5), "\n".join(logs))
        self.assertGreater(body.pos[0], 98)
        self.assertTrue(any("partial" in l for l in logs))



def corridor():
    b = floor(-1, 40, -1, 40)
    for x in range(-1, 41):
        for z in range(-1, 41):
            inside = (0 <= x <= 1 and 0 <= z <= 39) or (0 <= x <= 39 and 38 <= z <= 39)
            if not inside:
                b[(x, 100, z)] = b[(x, 101, z)] = "minecraft:stone"
    return P.DictWorld(b)


class SpeedAndTeleportTest(unittest.TestCase):
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def test_fast_player_takes_the_corner_without_overshooting(self):
        w = corridor()
        body = Body(w, (0.5, 100.0, 0.5), mult=3.2)          # ~18 blocks/s sprinting
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.35 * pace), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=body.step, log=logs.append, rng=random.Random(3))
        self.assertTrue(walker.go([(38, 100, 38)], radius=1.2), "\n".join(logs))
        self.assertFalse(any("off the route" in l or "repath" in l for l in logs), "\n".join(logs))
        self.assertGreater(walker.speed, 12)

    def test_aotv_on_long_straights_then_runs_when_mana_is_out(self):
        b = floor(-2, 120, -2, 2)
        w = P.DictWorld(b)
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        state = {"mana": 5, "clicks": 0}

        def tp(target):
            state["clicks"] += 1
            body.step(0.08)
            if state["mana"] <= 0:
                body.step(0.3)
                return 0.0
            state["mana"] -= 1
            yaw = math.radians(body.rot[0])
            d = min(8.0, 118 - body.pos[0])
            body.pos[0] -= math.sin(yaw) * d
            body.pos[2] += math.cos(yaw) * d
            return d
        logs = []
        walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.25), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=body.step, log=logs.append, rng=random.Random(5), tp=tp)
        t0 = body.t
        self.assertTrue(walker.go([(115, 100, 0)], radius=1.5), "\n".join(logs))
        self.assertEqual(walker.tp_count, 5)
        self.assertTrue(any("low mana" in l for l in logs))
        self.assertLess(body.t - t0, 22)                      # 40 blocks by teleport, the rest running

    def test_no_teleports_near_the_end_or_uphill(self):
        b = floor(-2, 6, -2, 2)
        w = P.DictWorld(b)
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        calls = []
        walker = P.Walker(w, look=lambda y, p, pace: body.rot.__setitem__(slice(None), [y, p]), sleep=body.step,
                          rng=random.Random(1), tp=lambda t: calls.append(t) or 0.0)
        self.assertTrue(walker.go([(5, 100, 0)], radius=1.0))
        self.assertEqual(calls, [], "5 blocks: shorter than one teleport")



def zigzag():
    """A 1-wide tunnel: 12 east, 8 south, 12 east, 8 north, 12 east (walls 2 high, ceiling over it)."""
    cells = set()
    x, z = 0, 0
    for dx, dz, n in ((1, 0, 12), (0, 1, 8), (1, 0, 12), (0, -1, 8), (1, 0, 12)):
        for _ in range(n):
            cells.add((x, z))
            x, z = x + dx, z + dz
    cells.add((x, z))
    b = {}
    for cx in range(-2, x + 3):
        for cz in range(-3, 12):
            b[(cx, 99, cz)] = "minecraft:stone"
            b[(cx, 102, cz)] = "minecraft:stone"
            if (cx, cz) not in cells:
                b[(cx, 100, cz)] = b[(cx, 101, cz)] = "minecraft:stone"
    return P.DictWorld(b), (x, 100, z)


class SaferRoutesTest(unittest.TestCase):
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def test_routes_go_around_a_mob(self):
        w = P.DictWorld(floor(-2, 30, -10, 10))
        straight = P.find_path(w, (0, 100, 0), [(28, 100, 0)], radius=0.5)
        self.assertTrue(any(abs(p[2]) < 1 and 12 <= p[0] <= 16 for p in straight))
        w.set_avoid([(14.5, 100.0, 0.5)])
        path = P.find_path(w, (0, 100, 0), [(28, 100, 0)], radius=0.5)
        closest = min(math.hypot(p[0] + 0.5 - 14.5, p[2] + 0.5 - 0.5) for p in path)
        self.assertGreater(closest, 3.0, path)

    def test_a_mob_stepping_onto_the_route_gets_walked_around(self):
        w = P.DictWorld(floor(-2, 40, -10, 10))
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        mob = []
        t0 = body.t
        body_ref = body

        def threats():
            if body_ref.t - t0 > 1.0 and not mob:
                mob.append((24.5, 100.0, 0.5))           # walks out onto the line ahead of you
            return list(mob)
        logs, near = [], []
        real_step = body.step

        def step(dt):
            real_step(dt)
            if mob:
                near.append(math.hypot(body.pos[0] - mob[0][0], body.pos[2] - mob[0][2]))
        body.step = step
        walker = P.Walker(w, look=lambda y, p, pace: (step(0.25), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=step, log=logs.append, rng=random.Random(4), threats=threats)
        self.assertTrue(walker.go([(38, 100, 0)], radius=1.2), "\n".join(logs))
        self.assertTrue(any("mob on the route" in l for l in logs), "\n".join(logs))
        self.assertGreater(min(near), 2.5, "kept away from it")

    def test_goal_in_unloaded_chunks_stops_at_the_edge_quickly(self):
        b = floor(-2, 80, -3, 3)
        for x in range(31, 81):
            for z in range(-3, 4):
                for y in range(98, 104):
                    b[(x, y, z)] = "minecraft:void_air"
        w = P.DictWorld(b)
        clock = [0.0]
        path, done, info = P.search(w, (0, 100, 0), [(75, 100, 0)])
        self.assertFalse(done)
        self.assertIn("not loaded", info)
        self.assertGreaterEqual(path[-1][0], 27)

    def test_block_world_blanks_unloaded_chunks(self):
        class Reg:
            def __init__(self):
                self.blocks = tuple("minecraft:stone" for _ in range(P.CUBE ** 3))
        w = P.BlockWorld(lambda lo, hi: Reg(), loaded=lambda cx, cz: cx != 1)
        self.assertEqual(w.kind(3, 3, 3), P.SOLID)
        self.assertEqual(w.kind(20, 3, 3), P.UNKNOWN)          # chunk x=1
        self.assertFalse(P.passable(P.UNKNOWN))

    def test_fast_through_a_one_wide_zigzag_without_hitting_walls(self):
        w, goal = zigzag()
        body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0, mult=3.0)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.35 * pace), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=body.step, log=logs.append, rng=random.Random(7))
        self.assertTrue(walker.go([goal], radius=1.0), "\n".join(logs))
        self.assertFalse(any("stuck" in l or "repath" in l for l in logs), "\n".join(logs))


if __name__ == "__main__":
    unittest.main()
