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
        self.assertEqual(P.classify("minecraft:stone_brick_stairs[facing=east,half=bottom,shape=straight]"), P.STAIR_E)
        self.assertEqual(P.classify("minecraft:oak_stairs[facing=north,half=bottom,shape=straight]"), P.STAIR_N)
        self.assertEqual(P.classify("minecraft:oak_stairs[facing=north,half=top,shape=straight]"), P.SOLID)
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

import mcphys  # noqa: E402


class Body(mcphys.Phys):
    """Real vanilla movement physics (bazaar/mcphys.py); mult = SkyBlock Speed / 100."""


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
        self.assertLessEqual(len(turns), 12, turns)            # one per leg plus a few settling corrections, not per frame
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

    def test_teleport_target_spans_many_short_legs_in_the_open(self):
        """Open ground: a route of short wiggly legs (as Baritone gives) is still one straight teleport line."""
        w = P.DictWorld(floor(-2, 60, -6, 6))
        walker = P.Walker(w, look=None, sleep=None, log=None, rng=random.Random(1))
        pts = [(0.5, 100.0, 0.5)] + [(x + 0.5, 100.0, 0.5 + (0.5 if (x // 3) % 2 else 0.0)) for x in range(3, 50, 3)]
        cum = [0.0]
        for a_, b_ in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(b_[0] - a_[0], b_[2] - a_[2]))
        tgt = walker.tp_target(pts, cum, 0.0, pts[0])
        self.assertIsNotNone(tgt)
        self.assertGreaterEqual(tgt[0] - 0.5, 8.0)
        # a pillar on the line: no teleport through it
        b = floor(-2, 60, -6, 6)
        b[(5, 100, 0)] = b[(5, 101, 0)] = "minecraft:stone"
        walker.w = P.DictWorld(b)
        self.assertIsNone(walker.tp_target(pts, cum, 0.0, pts[0]))
        # a bend: the route turns 90 degrees after 4 blocks
        walker.w = w
        bent = [(0.5, 100.0, 0.5), (4.5, 100.0, 0.5), (4.5, 100.0, 5.5), (4.5, 100.0, -40.5)]
        cum = [0.0, 4.0, 9.0, 55.0]
        self.assertIsNone(walker.tp_target(bent, cum, 0.0, bent[0]))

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



def staircase(n=12, spiral=False):
    """n one-block steps up. Straight: along +x. Spiral: 2 steps per side, turning left each side (like the Dwarven
    Mines towers). Returns (world, goal feet node)."""
    b = {}
    x, z, y = 0, 0, 100
    dirs = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    di = 0
    cells = [(x, z, y)]
    for k in range(n):
        dx, dz = dirs[di]
        x, z = x + dx, z + dz
        y += 1
        cells.append((x, z, y))
        if spiral and k % 2 == 1:
            di = (di + 1) % 4
    for i, (cx, cz, cy) in enumerate(cells):
        if spiral:
            b[(cx, cy - 1, cz)] = "minecraft:stone"           # a floating step: the loop above has headroom
        else:
            for yy in range(98, cy):
                b[(cx, yy, cz)] = "minecraft:stone"
    for cx in range(-3, 4) if spiral else range(-3, 0):         # a landing to start from
        for cz in range(-3, 4) if spiral else range(-1, 2):
            if (cx, cz) not in {(c[0], c[1]) for c in cells}:
                b.setdefault((cx, 98, cz), "minecraft:stone")
                b.setdefault((cx, 99, cz), "minecraft:stone")
    gx, gz, gy = cells[-1]
    if not spiral:                                            # a landing at the top
        for cx in range(gx + 1, gx + 4):
            for cz in (-1, 0, 1):
                for yy in range(98, gy):
                    b[(cx, yy, cz)] = "minecraft:stone"
        return P.DictWorld(b), (gx + 2, gy, 0)
    return P.DictWorld(b), (gx, gy, gz)


def gradual_look(body):
    """A camera turn like bzauto.curve_turn: about 0.3 s (x pace), the view sweeping there tick by tick (eased),
    not frozen and then snapped."""
    def look(yaw, pitch, pace):
        y0, p0 = body.rot
        dy = (yaw - y0 + 180.0) % 360.0 - 180.0
        ticks = max(1, int(round(0.3 * pace / 0.05)))
        for i in range(1, ticks + 1):
            t = i / ticks
            e = t * t * (3 - 2 * t)
            body.rot[0] = y0 + dy * e
            body.rot[1] = p0 + (pitch - p0) * e
            body.step(0.05)
        body.rot[0], body.rot[1] = yaw, pitch
    return look


def half_steps(n=12, kind="slab", turn_at=None, width=3):
    """A staircase that rises half a block at a time, walked up with no jumps in Minecraft: `slab` = slab, block,
    slab, block...; `stairs` = stair blocks (each one a block higher, entered at its low front). Along +x; with
    turn_at, `turn_at` steps along +x, a flat landing, then the rest along +z (an L). width: blocks across.
    Returns (world, start position, goal feet node)."""
    step = 0.5 if kind == "slab" else 1.0
    half = width // 2
    grid = {}                                       # (x, z) -> (floor height, stair facing or None)

    def put(cx, cz, h, d, stair=False):
        across = (0, 1) if d == (1, 0) else (1, 0)
        for o in range(-half, half + 1):
            grid[(cx + across[0] * o, cz + across[1] * o)] = (h, d if stair else None)

    for x in range(-3, 1):                          # start pad
        put(x, 0, 100.0, (1, 0))
    grid_flat = lambda cx, cz, h: [grid.__setitem__((cx + i, cz + j), (h, None))
                                   for i in range(-half, half + 1) for j in range(-half, half + 1)]
    x, z, h = 0, 0, 100.0
    d = (1, 0)
    for i in range(n):
        if turn_at is not None and i == turn_at:    # a flat square landing, then turn to +z
            x += half + 1
            grid_flat(x, z, h)
            d = (0, 1)
            z += half
        x, z = x + d[0], z + d[1]
        h += step
        put(x, z, h, d, kind == "stairs")
    for k in range(1, 4):                           # landing at the top
        put(x + d[0] * k, z + d[1] * k, h, d)
    facing = {(1, 0): "east", (0, 1): "south"}
    b = {}
    for (cx, cz), (ch, dirn) in grid.items():
        if dirn is not None:                        # a stair block whose back top is the floor
            sy = int(ch) - 1
            for yy in range(95, sy):
                b[(cx, yy, cz)] = "minecraft:stone"
            b[(cx, sy, cz)] = f"minecraft:stone_brick_stairs[facing={facing[dirn]},half=bottom,shape=straight]"
        else:
            full = int(ch)
            for yy in range(95, full):
                b[(cx, yy, cz)] = "minecraft:stone"
            if ch - full > 0.25:
                b[(cx, full, cz)] = "minecraft:andesite_slab[type=bottom,waterlogged=false]"
    gx, gz = x + d[0] * 2, z + d[1] * 2
    return P.DictWorld(b), (-1.5, 100.0, 0.5), (gx, int(h), gz)


class HalfStepTest(unittest.TestCase):
    """Slabs and stairs are walked up, never hopped."""
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def run_course(self, kind, mult, turn_at=None, width=3, n=12):
        w, start, goal = half_steps(n, kind, turn_at, width)
        body = Body(w, start, yaw=-90.0, mult=mult)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(w, look=gradual_look(body), sleep=body.step, log=logs.append, rng=random.Random(5))
        ok = walker.go([goal], radius=1.0, max_secs=60)
        return ok, body, logs

    def check(self, kind, turn_at=None, width=3):
        for mult in (1.0, 2.0, 4.0):
            ok, body, logs = self.run_course(kind, mult, turn_at, width)
            info = f"{kind} speed x{mult} turn={turn_at} w={width}: jumps={body.jumps} at {body.pos}\n" + "\n".join(logs)
            self.assertTrue(ok, info)
            self.assertEqual(body.jumps, 0, info)
            self.assertFalse(any("stuck" in l for l in logs), info)

    def test_slab_staircase(self):
        self.check("slab")

    def test_stair_blocks(self):
        self.check("stairs")

    def test_slab_staircase_with_a_corner(self):
        self.check("slab", turn_at=5)

    def test_stair_blocks_with_a_corner(self):
        self.check("stairs", turn_at=5)

    def test_one_wide_stairs(self):
        self.check("stairs", width=1)
        self.check("slab", width=1)

    def test_search_marks_no_jumps_on_half_steps(self):
        for kind in ("slab", "stairs"):
            w, start, goal = half_steps(10, kind)
            path, done, _ = P.search(w, P.feet_node(w, start), [goal], 1.0)
            self.assertTrue(done)
            self.assertFalse(any(p[4] for p in path), (kind, path))

    def test_baritone_ascend_onto_a_slab_or_stair_is_no_jump(self):
        w, start, goal = half_steps(4, "slab")
        # Baritone: (0,100,0) -> slab cell (1,100,0) -> block (2,101,0): a Traverse then an Ascend
        nodes, _, _ = P.parse_baritone(w, "SUCCESS_TO_GOAL|0,100,0;1,100,0;2,101,0|MovementTraverse,MovementAscend")
        self.assertFalse(any(n[4] for n in nodes), nodes)
        w, start, goal = half_steps(4, "stairs")
        # Baritone stands ON the stairs: feet (1,101,0) above the stair at (1,100,0)
        nodes, _, _ = P.parse_baritone(w, "SUCCESS_TO_GOAL|0,100,0;1,101,0;2,102,0|MovementAscend,MovementAscend")
        self.assertFalse(any(n[4] for n in nodes), nodes)
        self.assertEqual(nodes[1][:3], (1, 100, 0))
        # a real one-block step is still a jump
        b = {(x, 99, 0): "minecraft:stone" for x in range(-2, 6)}
        b.update({(x, 100, 0): "minecraft:stone" for x in range(2, 6)})
        nodes, _, _ = P.parse_baritone(P.DictWorld(b), "SUCCESS_TO_GOAL|0,100,0;1,100,0;2,101,0|MovementTraverse,MovementAscend")
        self.assertTrue(nodes[2][4])


def stairwell(n=8, kind="stairs", width=2, turn="left"):
    """An enclosed flight of stairs along +x (walls both sides, a ceiling-free stairwell), then at the top a
    corridor turning left (-z) or right (+z). Turning before the top runs into the stairwell wall.
    Returns (world, start, goal feet node)."""
    b = {}
    zs = list(range(0, width))
    step = 1.0 if kind == "stairs" else 0.5
    h = 100.0
    xs = []
    for x in range(-4, 1):                              # start corridor
        xs.append((x, 100.0, None))
    for i in range(1, n + 1):
        h += step
        xs.append((i, h, "s" if kind == "stairs" else None))
    top = h
    land = list(range(n + 1, n + 1 + width))            # landing, then the corridor turns
    for x in land:
        xs.append((x, top, None))
    def column(x, z, ch, st):
        if st:
            sy = int(ch) - 1
            for yy in range(95, sy):
                b[(x, yy, z)] = "minecraft:stone"
            b[(x, sy, z)] = "minecraft:stone_brick_stairs[facing=east,half=bottom,shape=straight]"
        else:
            full = int(ch)
            for yy in range(95, full):
                b[(x, yy, z)] = "minecraft:stone"
            if ch - full > 0.25:
                b[(x, full, z)] = "minecraft:andesite_slab[type=bottom,waterlogged=false]"
    for x, ch, st in xs:
        for z in zs:
            column(x, z, ch, st)
        for z in (zs[0] - 1, zs[-1] + 1):               # stairwell walls, 4 above the floor
            if x in land and z == (zs[0] - 1 if turn == "left" else zs[-1] + 1):
                continue                                # the opening to the corridor
            for yy in range(95, int(ch) + 4):
                b[(x, yy, z)] = "minecraft:stone"
    for z in range(zs[0] - 1, zs[-1] + 2):              # the wall facing you at the top
        for yy in range(95, int(top) + 4):
            b[(land[-1] + 1, yy, z)] = "minecraft:stone"
    dz = -1 if turn == "left" else 1
    z0 = zs[0] - 1 if turn == "left" else zs[-1] + 1
    for k in range(0, 10):                              # the corridor
        z = z0 + dz * k
        for x in land:
            column(x, z, top, None)
        for x in (land[0] - 1, land[-1] + 1):
            for yy in range(95, int(top) + 4):
                b[(x, yy, z)] = "minecraft:stone"
    goal = (land[0], int(top), z0 + dz * 8)
    return P.DictWorld(b), (-2.5, 100.0, zs[0] + width / 2.0), goal


class KindWorld(P.BlockWorld):
    """A saved stuck spot (mining/stuck/*.json from Walker.dump): block kinds by position."""
    def __init__(self, blocks):
        super().__init__(get_region=None)
        self.k = {(x, y, z): k for x, y, z, k in blocks}

    def kind(self, x, y, z):
        return self.k.get((x, y, z), P.AIR)


def load_dump(path):
    """-> (world, data) for a stuck spot saved by Walker.dump, to replay it: walk data["route"] from the start of
    data["trail"] in the physics sim."""
    import json
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return KindWorld(data["blocks"]), data


class DumpTest(unittest.TestCase):
    def test_a_stuck_spot_is_saved_and_loads_back(self):
        import tempfile, os
        w, start, goal = stairwell(6, "stairs", 2, "left")
        d = tempfile.mkdtemp()
        walker = P.Walker(w, look=None, sleep=None, log=lambda *_: None, rng=random.Random(1))
        walker.dump_dir = d
        walker.dump((3.5, 103.0, 0.5), [(0.0, 100.0, 0.5), (8.5, 106.0, 0.5)], [(1.0, 3.5, 103.0, 0.5, -90.0, "f")])
        files = os.listdir(d)
        self.assertEqual(len(files), 1)
        w2, data = load_dump(os.path.join(d, files[0]))
        for x in range(-2, 9):
            for y in range(98, 110):
                for z in range(-2, 3):
                    self.assertEqual(w2.kind(x, y, z), w.kind(x, y, z), (x, y, z))
        self.assertEqual(data["route"][1], [8.5, 106.0, 0.5])


class StairwellTest(unittest.TestCase):
    """Up an enclosed flight, then turn at the top: no turning into the wall halfway up."""
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def walk(self, w, start, goal, mult, legs=None):
        body = Body(w, start, yaw=-90.0, mult=mult)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(w, look=gradual_look(body), sleep=body.step, log=logs.append, rng=random.Random(3))
        if legs is not None:
            walker.plan = lambda *a, **k: (legs, True)
        ok = walker.go([goal], radius=1.0, max_secs=60)
        return ok, body, logs

    def test_up_the_stairs_then_turn(self):
        for kind in ("stairs", "slab"):
            for turn in ("left", "right"):
                for width in (1, 2, 3):
                    for mult in (1.0, 2.0, 4.0):
                        w, start, goal = stairwell(8, kind, width, turn)
                        ok, body, logs = self.walk(w, start, goal, mult)
                        info = f"{kind} {turn} w={width} x{mult} at {body.pos} jumps={body.jumps}\n" + "\n".join(logs)
                        self.assertTrue(ok, info)
                        self.assertFalse(any("stuck" in l or "repath" in l for l in logs), info)
                        self.assertEqual(body.jumps, 0, info)


class StaircaseTest(unittest.TestCase):
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def climb(self, world, start, goal, mult, yaw=-90.0):
        body = Body(world, start, yaw=yaw, mult=mult)
        install(body)
        P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
        logs = []
        walker = P.Walker(world, look=lambda y, p, pace: (body.step(0.3 * pace), body.rot.__setitem__(slice(None), [y, p])),
                          sleep=body.step, log=logs.append, rng=random.Random(9))
        t0 = body.t
        ok = walker.go([goal], radius=1.0, max_secs=60)
        return ok, body, logs, body.t - t0

    def test_straight_staircase_normal_speed(self):
        w, goal = staircase(12)
        ok, body, logs, secs = self.climb(w, (-1.5, 100.0, 0.5), goal, 1.0)
        self.assertTrue(ok, "\n".join(logs))
        self.assertFalse(any("stuck" in l or "repath" in l for l in logs), "\n".join(logs))
        self.assertLess(secs, 8)

    def test_straight_staircase_skyblock_speed(self):
        w, goal = staircase(12)
        ok, body, logs, secs = self.climb(w, (-1.5, 100.0, 0.5), goal, 3.0)
        self.assertTrue(ok, "\n".join(logs))
        self.assertFalse(any("stuck" in l or "repath" in l for l in logs), "\n".join(logs))

    def test_spiral_staircase(self):
        """1-wide floating steps turning every 2: the worst case (real towers are wider or walled)."""
        for mult in (1.0, 2.0, 4.0):
            w, goal = staircase(16, spiral=True)
            ok, body, logs, secs = self.climb(w, (-1.5, 100.0, 0.5), goal, mult)
            self.assertTrue(ok, f"speed x{mult}\n" + "\n".join(logs))
            self.assertLessEqual(sum("repath" in l for l in logs), 1, f"speed x{mult}\n" + "\n".join(logs))


def rocky(seed, n=36):
    """Random rocky ground: bumps up to 4 high and dips, 2-3 high boulders, a wall round the edge.
    -> (world, heights {(x, z): stand height})."""
    r = random.Random(seed)
    h = {(x, z): 100 for x in range(n) for z in range(n)}
    for _ in range(40):
        cx, cz, rad, up = r.randrange(n), r.randrange(n), r.uniform(2, 7), r.choice((1, 2, 3, 4, -1, -2))
        for x in range(n):
            for z in range(n):
                d = math.hypot(x - cx, z - cz)
                if d < rad:
                    h[(x, z)] += round(up * (1 - d / rad))
    b = {}
    lo = min(h.values()) - 2
    for (x, z), y in h.items():
        for yy in range(lo, y):
            b[(x, yy, z)] = "minecraft:stone"
    for _ in range(25):
        x, z = r.randrange(2, n - 2), r.randrange(2, n - 2)
        for yy in range(h[(x, z)], h[(x, z)] + r.choice((2, 3))):
            b[(x, yy, z)] = "minecraft:stone"
    for x in range(n):
        for z in (-1, n):
            for yy in range(90, 130):
                b[(x, yy, z)] = b[(z, yy, x)] = "minecraft:stone"
    return P.DictWorld(b), h


class RockyGroundTest(unittest.TestCase):
    """Corner to corner over rough ground (1-4 block rises and dips, boulders), vanilla and 4x speed."""
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def test_crosses_rough_ground_at_any_speed(self):
        hops = 0
        for mult in (1.0, 4.0):
            for seed in range(8):
                w, h = rocky(seed)
                body = Body(w, (1.5, float(h[(1, 1)]), 1.5), yaw=-45.0, mult=mult)
                install(body)
                P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
                logs = []
                walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.3 * pace), body.rot.__setitem__(slice(None), [y, p])),
                                  sleep=body.step, log=logs.append, rng=random.Random(seed))
                ok = walker.go([(34, h[(34, 34)], 34)], radius=1.0, max_secs=90)
                self.assertTrue(ok, f"seed {seed} speed x{mult}\n" + "\n".join(logs))
                self.assertLess(body.t, 45, f"seed {seed} speed x{mult}: {body.t:.0f}s")
                hops += sum("stuck" in l for l in logs)
        self.assertLess(hops, 16, f"{hops} stuck hops in 16 walks")



class BaritonePlannerTest(unittest.TestCase):
    """Baritone only plans: its answer becomes our nodes; any trouble -> our own A*."""
    def setUp(self):
        self.time = P.time

    def tearDown(self):
        P.time = self.time

    def test_parses_baritone_route_into_nodes(self):
        b = floor(-1, 6, -1, 1)
        b.update(floor(3, 6, -1, 1, y=100))
        w = P.DictWorld(b)
        nodes, done, info = P.parse_baritone(
            w, "SUCCESS_TO_GOAL|0,100,0;1,100,0;2,100,0;3,101,0;4,101,0|"
               "MovementTraverse,MovementTraverse,MovementAscend,MovementTraverse")
        self.assertTrue(done)
        self.assertEqual([n[:3] for n in nodes], [(0, 100, 0), (1, 100, 0), (2, 100, 0), (3, 101, 0), (4, 101, 0)])
        self.assertEqual([n[4] for n in nodes], [False, False, False, True, False])
        self.assertEqual(nodes[3][3], 101.0)

    def test_partial_and_failed_answers(self):
        w = P.DictWorld(floor(-1, 6, -1, 1))
        nodes, done, _ = P.parse_baritone(w, "SUCCESS_SEGMENT|0,100,0;1,100,0|MovementTraverse")
        self.assertFalse(done)
        self.assertEqual(len(nodes), 2)
        self.assertIsNone(P.parse_baritone(w, "FAILURE||")[0])
        self.assertIsNone(P.parse_baritone(w, "ERR class not found")[0])
        self.assertIsNone(P.parse_baritone(w, "")[0])

    def test_walker_walks_the_planners_route_and_falls_back_to_ours(self):
        b = floor(-1, 20, -1, 1)
        w = P.DictWorld(b)
        for answer, expect in (("SUCCESS_TO_GOAL|" + ";".join(f"{x},100,0" for x in range(0, 13)) + "|"
                                + ",".join(["MovementTraverse"] * 12), "baritone success_to_goal"),
                               ("ERR baritone not loaded", "using our own A*")):
            body = Body(w, (0.5, 100.0, 0.5), yaw=-90.0)
            install(body)
            P.time = types.SimpleNamespace(time=lambda: body.t, sleep=body.step)
            logs = []
            asked = []
            planner = lambda world, start, goals, radius, a=answer: (asked.append(start), P.parse_baritone(world, a))[1]
            walker = P.Walker(w, look=lambda y, p, pace: (body.step(0.3 * pace), body.rot.__setitem__(slice(None), [y, p])),
                              sleep=body.step, log=logs.append, rng=random.Random(1), planner=planner)
            self.assertTrue(walker.go([(12, 100, 0)], radius=1.0), "\n".join(logs))
            self.assertTrue(asked)
            self.assertTrue(any(expect in l for l in logs), "\n".join(logs))

    def test_no_baritone_in_tests(self):
        self.assertFalse(P.baritone_ready())                # the fake java module has no Pyjinn
        self.assertEqual(P.baritone_route(None, (0, 100, 0), [(5, 100, 0)], 1.0)[2], "baritone not loaded")


if __name__ == "__main__":
    unittest.main()
