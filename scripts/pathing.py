"""pathing: find a walking route between two places and walk it like a player. Shared by \\mine (commissions:
travel to a vein, walk to an Emissary); \\farm and \\visitors can use it later.

Not a command (no main). V5 (github.com/V5-Client, PROGRESS.md 2026-12-19) paths with a native A* inside its Fabric
loader, which we can't run. This is a Python A* over the blocks Minescript reads (get_block_region, fetched lazily in
32^3 cubes and classified once). The walker follows docs/human-like-input.md:
  - the path is smoothed into a few straight legs (string pulling), so it walks in lines, not a staircase of nodes;
  - each leg is ONE curved camera turn (the caller's look(), i.e. bzauto.curve_turn) with a small aiming error,
    started a little before the corner, with W held; the camera never tracks the path frame by frame;
  - per-trip habits: walking pitch, how sloppy a heading it accepts, sprint or not, how early it leads a corner;
  - a hop for one-block steps, and when stuck; a repath when it's stuck for good or knocked off the line.

Usage:
    world = pathing.BlockWorld()                      # reads blocks from the game
    path = pathing.find_path(world, pathing.feet_node(world, pos), goals, radius=2)
    walker = pathing.Walker(world, look=my_look, sleep=my_sleep, log=log)
    walker.go(goals, radius=2)                        # True = arrived
goals are feet positions (x, y, z) as ints. V5's waypoint tables give the block you stand ON: use from_floor().
"""
import heapq
import math
import random
import time

import minescript as m

# --- CONFIG -----------------------------------------------------------------
CUBE = 32                      # blocks fetched per get_block_region call: CUBE^3
MAX_EXPAND = 120_000           # A* node budget
MAX_SECS = 4.0                 # ...and time budget (standing still while it thinks looks odd)
FRONTIER_EXTRA = 4000          # the goal is in chunks not loaded yet: after reaching their edge, look this much more
HEURISTIC_W = 1.6              # >1 = greedier (much faster, paths a little longer)
DROP_MAX = 3                   # blocks it will walk off (Hypixel: no fall damage up to ~3)
WALL_COST = 0.45               # per solid block beside you: keeps paths in the middle of tunnels, like a person
MOB_RADIUS = 4.5               # routes keep this far from hostile mobs where they can...
MOB_COST = 6.0                 # ...at up to this extra cost per block (scaled by how close)
MOB_AHEAD = 3.0                # walking: a mob this close to the next stretch of route -> plan around it
MOB_REPLANS = 8
JUMP_COST = 1.4
WATER_COST = 2.5
SMOOTH_LOOK = 40               # string pulling looks this many nodes ahead

# Walker habits (picked per trip)
WALK_PITCH = (4.0, 16.0)       # degrees down while walking
HEADING_SLOP = (3.5, 6.5)      # heading error it lives with before turning
PURSUIT = 2.5                  # steer at a point this far ahead on the route line (+ speed * 0.25): fixes drift
LEAD = (0.7, 1.5)              # blocks before a corner it starts the next turn
SPRINT_CHANCE = 0.85
TURN_PACE = (0.55, 0.85)       # curve_turn pace for turns while walking
AIM_ERROR = 1.6                # degrees (sd) of error on each turn
STUCK_SECS = 0.9               # no progress for this long = stuck (hop, then repath)
OFF_LINE = 2.6                 # blocks off the leg = knocked off: repath
REPATHS = 3
TURN_TIME = 0.35               # seconds a turn takes: at speed v, corners are started v * this early
TP_GAP = (0.12, 0.3)           # seconds between two teleport clicks (Aspect of the Void), human-ish spam
TP_REST = (12.0, 20.0)         # a click that didn't teleport (low mana?): just run for this long, then try again
PARTIAL_MIN = 6.0              # a search that can't reach the goal: walk to its closest point if that's this much closer
MAX_SEGMENTS = 15              # ...and plan again from there, at most this many times per trip
# ----------------------------------------------------------------------------

AIR, SOLID, HALF, TALL, WATER, DANGER, SLOW, UNKNOWN = range(8)   # UNKNOWN: chunk not loaded

_PASS_EXACT = {
    "air", "cave_air", "light", "structure_void", "torch", "soul_torch", "redstone_torch",
    "short_grass", "grass", "tall_grass", "fern", "large_fern", "dead_bush", "snow", "rail", "powered_rail",
    "detector_rail", "activator_rail", "redstone_wire", "tripwire", "string", "lever", "vine", "ladder",
    "glow_lichen", "sculk_vein", "hanging_roots", "cave_vines", "cave_vines_plant", "spore_blossom",
    "dandelion", "poppy", "blue_orchid", "allium", "azure_bluet", "oxeye_daisy", "cornflower", "lily_of_the_valley",
    "sunflower", "lilac", "rose_bush", "peony", "pink_petals", "brown_mushroom", "red_mushroom", "sugar_cane",
    "wheat", "carrots", "potatoes", "beetroots", "nether_wart", "melon_stem", "pumpkin_stem", "attached_melon_stem",
    "attached_pumpkin_stem", "weeping_vines", "twisting_vines", "weeping_vines_plant", "twisting_vines_plant",
    "nether_sprouts", "crimson_roots", "warped_roots", "small_dripleaf", "moss_carpet",
}
_PASS_SUFFIX = ("_torch", "_carpet", "_sapling", "_tulip", "_button", "_pressure_plate", "_sign", "_banner",
                "_rail")
_WATER = {"water", "bubble_column", "seagrass", "tall_seagrass", "kelp", "kelp_plant"}
_DANGER = {"lava", "fire", "soul_fire", "magma_block", "campfire", "soul_campfire", "cactus", "powder_snow",
           "sweet_berry_bush", "wither_rose", "pointed_dripstone"}
_HALF_EXACT = {"stonecutter", "daylight_detector", "flower_pot", "cake", "repeater", "comparator", "lantern",
               "soul_lantern", "sea_pickle", "candle", "player_head", "skeleton_skull", "zombie_head",
               "creeper_head", "dragon_head", "piglin_head", "wither_skeleton_skull"}
_TALL_SUFFIX = ("_fence", "_fence_gate", "_pane", "_wall")
_TALL_EXACT = {"iron_bars", "glass_pane", "chain", "bamboo"}

_KIND_MEMO = {}


def bid(s) -> str:
    s = str(s or "")
    s = s.split("[", 1)[0]
    return s.split(":", 1)[1] if ":" in s else s


def classify(raw) -> int:
    """A block id (with or without its [state]) -> AIR/SOLID/HALF/TALL/WATER/DANGER/SLOW. None = air (Minescript's
    BlockRegionReader leaves air out)."""
    if raw is None:
        return AIR
    k = _KIND_MEMO.get(raw)
    if k is not None:
        return k
    n = bid(raw)
    state = str(raw)
    if n == "void_air":                                   # what an unloaded chunk reads as
        k = UNKNOWN
    elif n in _PASS_EXACT or (n.endswith(_PASS_SUFFIX) and not n.endswith("_wall")):
        k = AIR
    elif n in _WATER:
        k = WATER
    elif n in _DANGER:
        k = DANGER
    elif n == "cobweb":
        k = SLOW
    elif n.endswith("_slab"):
        k = HALF if "type=bottom" in state else SOLID
    elif n.endswith("_stairs"):
        k = SOLID if "half=top" in state else HALF
    elif n.endswith("_trapdoor"):
        k = HALF if ("half=bottom" in state and "open=false" in state) else (AIR if "open=true" in state else SOLID)
    elif n.endswith(("_bed", "_head", "_skull", "_candle")) or n in _HALF_EXACT:
        k = HALF
    elif n in _TALL_EXACT or (n.endswith(_TALL_SUFFIX) and not n.endswith(("_wall_torch", "_wall_sign",
                                                                              "_wall_banner", "_wall_head",
                                                                              "_wall_skull", "_wall_hanging_sign"))):
        k = TALL
    elif n.endswith("_wall_torch") or n.endswith(("_wall_sign", "_wall_banner", "_wall_hanging_sign")):
        k = AIR
    else:
        k = SOLID
    _KIND_MEMO[raw] = k
    return k


def passable(k) -> bool:
    return k in (AIR, WATER, SLOW)


class BlockWorld:
    """Block kinds around the player, fetched from the game in CUBE^3 pieces as the search reaches them.
    get_region(lo, hi) -> object with .blocks (tuple, x fastest, then z, then y), .min_pos, .max_pos."""
    def __init__(self, get_region=None, loaded=None):
        self.get_region = get_region or (lambda lo, hi: m.get_block_region(lo, hi))
        self.loaded = loaded            # loaded(chunk_x, chunk_z) -> bool; unloaded chunks become UNKNOWN
        self.cubes = {}
        self.fetches = 0
        self.mob_pen = {}               # (x, z) -> [(y, penalty)] near hostile mobs

    def set_avoid(self, points, radius=MOB_RADIUS, cost=MOB_COST):
        """Hostile mobs at points [(x, y, z)]: blocks within radius cost more to walk through (more, the closer)."""
        pen = {}
        r = int(math.ceil(radius))
        for px, py, pz in points:
            bx, bz = math.floor(px), math.floor(pz)
            for dx in range(-r, r + 1):
                for dz in range(-r, r + 1):
                    d = math.hypot(dx, dz)
                    if d <= radius:
                        pen.setdefault((bx + dx, bz + dz), []).append((py, cost * (1.0 - d / (radius + 0.5))))
        self.mob_pen = pen

    def mob_cost(self, x, y, z):
        lst = self.mob_pen.get((x, z))
        if not lst:
            return 0.0
        return max((c for my, c in lst if abs(my - y) < 3.5), default=0.0)

    def _cube(self, cx, cy, cz):
        key = (cx, cy, cz)
        c = self.cubes.get(key)
        if c is None:
            lo = (cx * CUBE, cy * CUBE, cz * CUBE)
            hi = (lo[0] + CUBE - 1, lo[1] + CUBE - 1, lo[2] + CUBE - 1)
            try:
                reg = self.get_region(lo, hi)
                c = bytearray(classify(b) for b in reg.blocks)
            except Exception:
                c = bytearray([UNKNOWN]) * (CUBE ** 3)    # unreadable: unknown
            if self.loaded is not None:                   # blank out chunks the game hasn't loaded (they read as air)
                for qx in range(CUBE // 16):
                    for qz in range(CUBE // 16):
                        try:
                            ok = self.loaded(cx * (CUBE // 16) + qx, cz * (CUBE // 16) + qz)
                        except Exception:
                            ok = True
                        if not ok:
                            for y in range(CUBE):
                                for z in range(qz * 16, qz * 16 + 16):
                                    base = y * CUBE * CUBE + z * CUBE + qx * 16
                                    c[base:base + 16] = bytes([UNKNOWN]) * 16
            c = bytes(c)
            self.cubes[key] = c
            self.fetches += 1
        return c

    def kind(self, x, y, z) -> int:
        c = self._cube(x // CUBE, y // CUBE, z // CUBE)
        return c[(x % CUBE) + (z % CUBE) * CUBE + (y % CUBE) * CUBE * CUBE]

    def forget(self, around=None):
        """Drop cached blocks (they change: mined mithril, doors). around=(x,y,z): only the cubes near it."""
        if around is None:
            self.cubes.clear()
            return
        cx, cy, cz = (int(around[0]) // CUBE, int(around[1]) // CUBE, int(around[2]) // CUBE)
        for k in [k for k in self.cubes if abs(k[0] - cx) <= 1 and abs(k[1] - cy) <= 1 and abs(k[2] - cz) <= 1]:
            del self.cubes[k]


class DictWorld(BlockWorld):
    """For tests: {(x, y, z): block id}; anything missing is air."""
    def __init__(self, blocks):
        super().__init__(get_region=None)
        self.blocks = blocks

    def kind(self, x, y, z) -> int:
        return classify(self.blocks.get((x, y, z)))


# ============================================================ standing and moving

def stand_h(w, x, y, z):
    """Floor height if you can stand with your feet in block (x, y, z), else None."""
    k = w.kind(x, y, z)
    if k == HALF:                                         # in a bottom slab / stairs: standing half a block up
        if passable(w.kind(x, y + 1, z)) and passable(w.kind(x, y + 2, z)):
            return y + 0.5
        return None
    if not passable(k) or not passable(w.kind(x, y + 1, z)):
        return None
    if w.kind(x, y + 1, z) == DANGER:
        return None
    below = w.kind(x, y - 1, z)
    if below == SOLID:
        return float(y)
    if k == WATER and below == WATER:
        return None                                       # deep water: swimming, not walking
    return None


def feet_node(w, pos):
    """The node you're standing in: (x, y, z) block of your feet, searching down a little if you're mid-air."""
    x, z = math.floor(pos[0]), math.floor(pos[2])
    y0 = math.floor(pos[1] + 0.01)
    for y in (y0, y0 - 1, y0 + 1, y0 - 2, y0 - 3):
        if stand_h(w, x, y, z) is not None:
            return (x, y, z)
    # on an edge: a neighbour you overlap
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        for y in (y0, y0 - 1):
            if stand_h(w, x + dx, y, z + dz) is not None:
                return (x + dx, y, z + dz)
    return (x, y0, z)


def from_floor(pts):
    """V5 / VeinForge waypoints name the block you stand ON; our goals are feet blocks (one up)."""
    return [(int(p[0]), int(p[1]) + 1, int(p[2])) for p in pts]


DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def neighbours(w, node, h1):
    """[(next node, its floor height, cost, jump)] from node (floor h1)."""
    x, y, z = node
    out = []
    head_clear = passable(w.kind(x, math.floor(h1) + 2, z))        # room to jump from here
    for dx, dz in DIRS:
        diag = dx != 0 and dz != 0
        if diag:                                          # no cutting corners
            if not (passable(w.kind(x + dx, y, z)) and passable(w.kind(x + dx, y + 1, z))
                    and passable(w.kind(x, y, z + dz)) and passable(w.kind(x, y + 1, z + dz))):
                continue
        x2, z2 = x + dx, z + dz
        for dy in (1, 0, -1, -2, -3):
            if -dy > DROP_MAX:
                break
            y2 = y + dy
            h2 = stand_h(w, x2, y2, z2)
            if h2 is None:
                if dy >= 0:
                    k = w.kind(x2, y2, z2)
                    if dy == 0 and not passable(k) and k != HALF:
                        break                             # a wall at body height and nothing to step onto
                continue
            rise = h2 - h1
            if rise > 1.25 or (rise > 0.6 and (not head_clear or diag)):
                break
            if rise < -0.01:                              # walking off: the column must be open on the way down
                if diag and rise < -1.01:
                    break
                ok = all(passable(w.kind(x2, yy, z2)) for yy in range(y2 + 1, math.floor(h1) + 2))
                if not ok:
                    break
            jump = rise > 0.6
            c = math.sqrt(2) if diag else 1.0
            if jump:
                c += JUMP_COST
            if rise < -0.01:
                c += 0.3 * -rise
            if w.kind(x2, y2, z2) == WATER:
                c += WATER_COST
            if w.kind(x2, y2, z2) == SLOW:
                c += 6.0
            walls = sum(1 for ax, az in ((1, 0), (-1, 0), (0, 1), (0, -1))
                        if w.kind(x2 + ax, y2 + 1, z2 + az) in (SOLID, TALL)
                        or w.kind(x2 + ax, y2, z2 + az) in (SOLID, TALL))
            if w.mob_pen:
                c += w.mob_cost(x2, y2, z2)
            danger = any(w.kind(x2 + ax, yy, z2 + az) == DANGER
                         for ax, az in ((1, 0), (-1, 0), (0, 1), (0, -1)) for yy in (y2 - 1, y2))
            c += walls * WALL_COST + (4.0 if danger else 0.0)
            out.append(((x2, y2, z2), h2, c, jump))
            break
    return out


def _near_goal(node, goals, radius):
    for g in goals:
        if math.hypot(node[0] - g[0], node[2] - g[2]) <= radius and abs(node[1] - g[1]) <= 1.5:
            return True
    return False


def find_path(w, start, goals, radius=1.5, max_expand=MAX_EXPAND, max_secs=MAX_SECS, clock=time.time):
    """A* from start (a feet node) to within radius of any goal. [(x, y, z, floor_h, jump)] or None."""
    path, done, _ = search(w, start, goals, radius, max_expand, max_secs, clock)
    return path if done else None


def search(w, start, goals, radius=1.5, max_expand=MAX_EXPAND, max_secs=MAX_SECS, clock=time.time):
    """A* as find_path, but when the goal can't be reached (too far, not loaded yet, out of budget) it returns the
    path to the node that got closest instead (Baritone's "best so far"). -> (path or None, reached goal?, info)."""
    goals = [tuple(g) for g in goals]
    if not goals:
        return None, False, "no goals"
    h0 = stand_h(w, *start)
    if h0 is None:
        h0 = float(start[1])

    def heur(n):
        return min(max(abs(n[0] - g[0]), abs(n[2] - g[2])) + 0.41 * min(abs(n[0] - g[0]), abs(n[2] - g[2]))
                   + 0.5 * abs(n[1] - g[1]) for g in goals) * HEURISTIC_W

    def trace(node):
        out = []
        cur = node
        while cur is not None:
            parent, h, jump = came[cur]
            out.append((cur[0], cur[1], cur[2], h, jump))
            cur = parent
        return out[::-1]

    t_end = clock() + max_secs
    openq = [(heur(start), 0.0, start)]
    best = {start: 0.0}
    came = {start: (None, h0, False)}
    closest, closest_h = start, heur(start)
    h_start = heur(start)
    frontier, frontier_h, frontier_n = None, math.inf, 0
    n = 0
    why = "no way through"
    while openq:
        f, g, node = heapq.heappop(openq)
        if g > best.get(node, math.inf) + 1e-9:
            continue
        if _near_goal(node, goals, radius):
            return trace(node), True, f"{n} expanded"
        hn = heur(node)
        if hn < closest_h:
            closest, closest_h = node, hn
        if hn < frontier_h and hn < h_start - PARTIAL_MIN * HEURISTIC_W and any(
                w.kind(node[0] + ax, yy, node[2] + az) == UNKNOWN
                for ax, az in ((2, 0), (-2, 0), (0, 2), (0, -2)) for yy in (node[1], node[1] - 1)):
            if frontier is None:
                frontier_n = n
            frontier, frontier_h = node, hn               # the edge of the loaded world, toward the goal
        if frontier is not None and n - frontier_n > FRONTIER_EXTRA:
            gain = (h_start - frontier_h) / HEURISTIC_W
            return trace(frontier), False, (f"goal not loaded yet: to the loaded edge {frontier}, "
                                             f"{frontier_h / HEURISTIC_W:.0f} from the goal ({gain:.0f} closer)")
        n += 1
        if n > max_expand or (n % 512 == 0 and clock() > t_end):
            why = "search budget used up"
            break
        h1 = came[node][1]
        for nxt, h2, c, jump in neighbours(w, node, h1):
            g2 = g + c
            if g2 < best.get(nxt, math.inf) - 1e-9:
                best[nxt] = g2
                came[nxt] = (node, h2, jump)
                heapq.heappush(openq, (g2 + heur(nxt), g2, nxt))
    if frontier is not None:                              # (the loaded world ran out before the goal)
        closest, closest_h = frontier, frontier_h
        why = "goal not loaded yet"
    gain = (heur(start) - closest_h) / HEURISTIC_W
    info = (f"{why} after {n} expanded; closest {closest}, {closest_h / HEURISTIC_W:.0f} from the goal "
            f"({gain:.0f} closer than the start)")
    if closest != start and gain >= PARTIAL_MIN:
        return trace(closest), False, info
    return None, False, info


# ============================================================ smoothing

def _clear_line(w, a, b, mob_allow=math.inf):
    """Can you walk the straight line a -> b (nodes with floor heights) without a jump or a drop over a block,
    your 0.6-wide body clear of walls the whole way?"""
    ax, az, bx, bz = a[0] + 0.5, a[2] + 0.5, b[0] + 0.5, b[2] + 0.5
    d = math.hypot(bx - ax, bz - az)
    if d < 1e-6:
        return True
    ux, uz = (bx - ax) / d, (bz - az) / d
    px, pz = -uz * 0.32, ux * 0.32                       # half a body width to each side
    h = a[3]
    steps = max(2, int(d / 0.25))
    for i in range(1, steps + 1):
        t = d * i / steps
        cx, cz = ax + ux * t, az + uz * t
        cell_x, cell_z = math.floor(cx), math.floor(cz)
        best = None
        for y in (math.floor(h) + 1, math.floor(h), math.floor(h) - 1):
            sh = stand_h(w, cell_x, y, cell_z)
            if sh is not None and (best is None or abs(sh - h) < abs(best[1] - h)):
                best = (y, sh)
        if best is None:
            return False
        y, sh = best
        if w.mob_pen and w.mob_cost(cell_x, y, cell_z) > mob_allow + 0.5:
            return False                                  # the shortcut would pass closer to a mob than the route
        if sh - h > 0.6 or sh - h < -1.01:
            return False
        for sx, sz in ((cx + px, cz + pz), (cx - px, cz - pz)):
            fx, fz = math.floor(sx), math.floor(sz)
            if (fx, fz) == (cell_x, cell_z):
                continue
            yy = math.floor(sh)
            if not (passable(w.kind(fx, yy + 1, fz)) and (w.kind(fx, yy, fz) in (AIR, WATER, SLOW, HALF))):
                return False
            if w.kind(fx, yy, fz) == DANGER or w.kind(fx, yy - 1, fz) == DANGER:
                return False
            if stand_h(w, fx, yy, fz) is None and stand_h(w, fx, yy - 1, fz) is None:
                return False                              # the edge of a drop: don't brush past it
        h = sh
    return abs(h - b[3]) < 1.01


def smooth(w, path):
    """Path nodes -> legs [(x+0.5, floor_h, z+0.5, jump)]: as few straight legs as walk cleanly."""
    if not path:
        return []
    legs = []
    i = 0
    n = len(path)
    while i < n - 1:
        j = min(n - 1, i + SMOOTH_LOOK)
        while j > i + 1:
            allow = max((w.mob_cost(q[0], q[1], q[2]) for q in path[i:j + 1]), default=0.0) if w.mob_pen else 0.0
            if not any(p[4] for p in path[i + 1:j + 1]) and _clear_line(w, path[i], path[j], allow):
                break
            j -= 1
        p = path[j]
        legs.append((p[0] + 0.5, p[3], p[2] + 0.5, bool(p[4])))
        i = j
    return legs


# ============================================================ the walker

def yaw_to(src, dst):
    return -math.degrees(math.atan2(dst[0] - src[0], dst[2] - src[2]))


def ang(a, b):
    return (a - b + 180) % 360 - 180


class Walker:
    """Walks routes. look(yaw, pitch, pace) turns the camera (the caller's curve_turn wrapper, so its watchdog
    knows where the camera should be); sleep(secs) waits while the caller pumps events and checks its watchdog.
    Both may raise to abort; keys are always released."""
    def __init__(self, world=None, look=None, sleep=None, log=None, rng=random, tp=None, threats=None):
        self.w = world or BlockWorld()
        self.look = look
        self.sleep = sleep or time.sleep
        self.log = log or (lambda s: None)
        self.rng = rng
        self.tp = tp                    # tp(target) -> blocks teleported (0 = nothing happened): Aspect of the Void
        self.threats = threats          # threats() -> [(x, y, z)] of hostile mobs near you
        self.mob_replans = 0
        self.tp_next = 0.0
        self.tp_range = 8.0             # learned from real teleports (8; 12 with Tuned Transmission)
        self.tp_misses = 0
        self.tp_count = 0
        self.speed = 5.6                # measured while walking (SkyBlock Speed makes this 2-4x vanilla)
        self.keys = set()

    def press(self, name, on):
        fn = getattr(m, f"player_press_{name}")
        if on and name not in self.keys:
            fn(True)
            self.keys.add(name)
        elif not on and name in self.keys:
            fn(False)
            self.keys.discard(name)

    def release(self):
        for k in list(self.keys):
            self.press(k, False)
        for k in ("forward", "sprint", "jump", "sneak"):
            try:
                getattr(m, f"player_press_{k}")(False)
            except Exception:
                pass

    def hop(self):
        self.press("jump", True)
        self.sleep(self.rng.uniform(0.08, 0.14))
        self.press("jump", False)

    def plan(self, goals, radius):
        """-> (legs, reached goal?, end node) or (None, False, None). legs [] = already there."""
        pos = tuple(m.player().position)
        start = feet_node(self.w, pos)
        t0 = time.time()
        path, done, info = search(self.w, start, goals, radius)
        self.log(f"path from {start} to {goals[0]}{' (+%d)' % (len(goals) - 1) if len(goals) > 1 else ''}: "
                 f"{'none' if path is None else len(path)} nodes{'' if done else ' (partial)'} in "
                 f"{time.time() - t0:.2f}s, {self.w.fetches} block fetches; {info}")
        if path is None:
            return None, False, None
        legs = smooth(self.w, path)
        self.log("legs: " + " ".join(f"({x:.0f},{h:.1f},{z:.0f}{' J' if j else ''})" for x, h, z, j in legs))
        return legs, done, path[-1][:3]

    def go(self, goals, radius=1.5, max_secs=180.0):
        """Walk to within radius of any goal (feet positions). True = arrived."""
        goals = [tuple(g) for g in goals]
        pitch = self.rng.uniform(*WALK_PITCH)
        slop = self.rng.uniform(*HEADING_SLOP)
        lead = self.rng.uniform(*LEAD)
        sprint = self.rng.random() < SPRINT_CHANCE
        deadline = time.time() + max_secs
        repaths = 0
        segments = 0
        self.mob_replans = 0
        try:
            while repaths <= REPATHS:
                if self.arrived(tuple(m.player().position), goals, radius):
                    return True
                if self.threats is not None:
                    try:
                        mobs = self.threats()
                    except Exception:
                        mobs = []
                    self.w.set_avoid(mobs)
                legs, done, end = self.plan(goals, radius)
                if legs is None:
                    return False
                if not legs:                              # (the start already counts as there)
                    return True
                if done:
                    res = self.walk(legs, goals, radius, pitch, slop, lead, sprint, deadline)
                else:                                     # walk to the closest point, then look again from there
                    segments += 1
                    if segments > MAX_SEGMENTS:
                        self.log("too many partial routes: giving up")
                        return False
                    res = self.walk(legs, [end], 1.2 + self.speed * 0.15, pitch, slop, lead, sprint, deadline)
                    if res == "arrived":
                        self.release()                    # (don't run on blind while it plans the next part)
                        self.w.forget(tuple(m.player().position))     # chunks ahead may have loaded since
                        continue
                if res == "arrived":
                    return True
                if res == "timeout":
                    return False
                if res == "mob ahead":
                    self.mob_replans += 1
                    self.log(f"mob on the route ahead: planning around it ({self.mob_replans}/{MOB_REPLANS})")
                    self.release()                        # stop a moment (a person would too), don't run blind
                    continue
                repaths += 1
                self.log(f"repath ({res}), {repaths}/{REPATHS}")
                self.release()
                self.w.forget(tuple(m.player().position))
                self.sleep(self.rng.uniform(0.2, 0.5))
            return False
        finally:
            self.release()

    def arrived(self, pos, goals, radius):
        return any(math.hypot(pos[0] - (g[0] + 0.5), pos[2] - (g[2] + 0.5)) <= radius and abs(pos[1] - g[1]) <= 1.6
                   for g in goals)

    def walk(self, legs, goals, radius, pitch, slop, lead, sprint, deadline):
        if not legs:
            return "arrived"
        pos = tuple(m.player().position)
        prev = (pos[0], pos[1], pos[2])
        i = 0
        first = legs[0]
        self.look(yaw_to(pos, (first[0], 0, first[2])) + self.rng.gauss(0, AIM_ERROR),
                  pitch + self.rng.gauss(0, 1.0), self.rng.uniform(0.8, 1.0))
        self.sleep(self.rng.uniform(0.05, 0.2))
        self.press("forward", True)
        if sprint:
            self.press("sprint", True)
        last_move, last_pos = time.time(), pos
        stuck_hops = 0
        v_t, v_pos = time.time(), pos
        shortcut = {}                                     # leg index -> (checked at, clear?)
        mob_t = time.time()
        while True:
            if time.time() > deadline:
                return "timeout"
            pos = tuple(m.player().position)
            now = time.time()
            if now - v_t >= 0.3:                          # your real speed (SkyBlock Speed stat), smoothed
                v = math.hypot(pos[0] - v_pos[0], pos[2] - v_pos[2]) / (now - v_t)
                if 1.0 < v < 40.0 and "forward" in self.keys:
                    self.speed = 0.7 * self.speed + 0.3 * v
                v_t, v_pos = now, pos
            if self.arrived(pos, goals, radius):
                return "arrived"
            tgt = legs[i]
            dx, dz = tgt[0] - pos[0], tgt[2] - pos[2]
            dist = math.hypot(dx, dz)
            seg = (tgt[0] - prev[0], tgt[2] - prev[2])
            passed = seg[0] * (pos[0] - tgt[0]) + seg[1] * (pos[2] - tgt[2]) > 0
            lead_v = lead + self.speed * TURN_TIME * 0.6
            if i < len(legs) - 1 and (passed or dist < 0.6):
                prev = (tgt[0], tgt[1], tgt[2])
                i += 1
                continue
            if i < len(legs) - 1 and dist < lead_v:
                # start the next turn early only if the cut across the corner is clear for your whole body
                ck = shortcut.get(i)
                if ck is None or now - ck[0] > 0.15:
                    nxt = legs[i + 1]
                    a = (math.floor(pos[0]), math.floor(pos[1] + 0.01), math.floor(pos[2]), pos[1])
                    b = (math.floor(nxt[0]), math.floor(nxt[1]), math.floor(nxt[2]), nxt[1])
                    allow = max(self.w.mob_cost(a[0], a[1], a[2]), self.w.mob_cost(b[0], b[1], b[2]))
                    ck = shortcut[i] = (now, _clear_line(self.w, a, b, allow))
                if ck[1]:
                    prev = (tgt[0], tgt[1], tgt[2])
                    i += 1
                    continue
            last = i == len(legs) - 1
            if last and (dist < max(0.4, self.speed * 0.08) or passed):
                return "arrived" if self.arrived(pos, goals, radius + 0.6 + self.speed * 0.1) else "missed the end"
            # off the line we're walking?
            sl = math.hypot(*seg)
            if sl > 0.5:
                off = abs(seg[0] * (pos[2] - prev[2]) - seg[1] * (pos[0] - prev[0])) / sl
                if off > OFF_LINE + self.speed * 0.15:
                    return f"{off:.1f} blocks off the route"
            if last and dist < 3.0 + self.speed * 0.3:
                self.press("sprint", False)
            if "forward" not in self.keys:
                self.press("forward", True)
            # steer at a point a little ahead on the route line (pure pursuit): drift gets corrected as you go
            sl = math.hypot(*seg)
            if sl > 0.5:
                ux, uz = seg[0] / sl, seg[1] / sl
                along = (pos[0] - prev[0]) * ux + (pos[2] - prev[2]) * uz
                ahead = min(sl, max(0.0, along) + PURSUIT + self.speed * 0.25)
                aim = (prev[0] + ux * ahead, 0, prev[2] + uz * ahead)
            else:
                aim = (tgt[0], 0, tgt[2])
            want = yaw_to(pos, aim)
            yaw = m.player_orientation()[0]
            # a mob stepping onto the route ahead: plan around it (V5's PathFinder avoids mobs too)
            if self.threats is not None and now - mob_t > 0.4 and self.mob_replans < MOB_REPLANS:
                mob_t = now
                try:
                    mobs = self.threats()
                except Exception:
                    mobs = []
                if mobs and self.mob_on_route(pos, legs, i, mobs):
                    return "mob ahead"
            # Aspect of the Void: a long straight, nearly level stretch ahead -> right click along it
            if (self.tp is not None and now >= self.tp_next and dist >= self.tp_range + 1.0
                    and abs(tgt[1] - pos[1]) <= 1.0 and abs(ang(want, yaw)) < 35):
                moved = self.tp((tgt[0], tgt[1], tgt[2]))
                if moved > 0:
                    self.tp_count += 1
                    self.tp_misses = 0
                    self.tp_range = max(self.tp_range, min(12.0, moved))
                    self.tp_next = time.time() + self.rng.uniform(*TP_GAP)
                    last_move, last_pos = time.time(), tuple(m.player().position)
                    v_t, v_pos = time.time(), last_pos
                    continue
                self.tp_misses += 1
                if self.tp_misses >= 2:                   # two clicks, no teleport: out of mana (or blocked)
                    rest = self.rng.uniform(*TP_REST)
                    self.tp_next = time.time() + rest
                    self.tp_misses = 0
                    self.log(f"teleport did nothing twice (low mana?): running for {rest:.0f}s")
                else:
                    self.tp_next = time.time() + self.rng.uniform(*TP_GAP)
                yaw = m.player_orientation()[0]
            if abs(ang(want, yaw)) > slop:
                big = abs(ang(want, yaw)) > 100
                if big:
                    self.press("sprint", False)
                self.look(want + self.rng.gauss(0, AIM_ERROR), pitch + self.rng.gauss(0, 1.2),
                          self.rng.uniform(*TURN_PACE))
                if big and sprint and not (dist < 3.0 and i == len(legs) - 1):
                    self.press("sprint", True)
            if tgt[3] and dist < 1.6 and pos[1] < tgt[1] - 0.3:
                self.hop()
            elif self.step_ahead(pos):
                self.hop()
            if math.dist(pos, last_pos) > 0.25:
                last_move, last_pos = time.time(), pos
                stuck_hops = 0
            elif time.time() - last_move > STUCK_SECS:
                if stuck_hops >= 2:
                    return "stuck"
                stuck_hops += 1
                self.log(f"stuck at {tuple(round(v, 1) for v in pos)}: hop")
                self.hop()
                last_move = time.time()
            self.sleep(0.05)

    def mob_on_route(self, pos, legs, i, mobs, reach=10.0):
        """Any mob within MOB_AHEAD of the next `reach` blocks of route (in front of you)?"""
        pts = []
        cur = (pos[0], pos[2])
        left = reach
        for leg in legs[i:]:
            d = math.hypot(leg[0] - cur[0], leg[2] - cur[1])
            n = max(1, int(min(d, left) / 1.0))
            for k in range(1, n + 1):
                t = min(d, left) * k / n / max(d, 1e-6)
                pts.append((cur[0] + (leg[0] - cur[0]) * t, leg[1], cur[1] + (leg[2] - cur[1]) * t))
            left -= d
            if left <= 0:
                break
            cur = (leg[0], leg[2])
        for mx, my, mz in mobs:
            if math.hypot(mx - pos[0], mz - pos[2]) < 1.2:
                continue                                  # already on you: re-planning won't help, run on
            for qx, qy, qz in pts:
                if math.hypot(mx - qx, mz - qz) < MOB_AHEAD and abs(my - qy) < 3.0:
                    return True
        return False

    def step_ahead(self, pos):
        """A one-block step right in front of you (walking won't climb it)."""
        yaw = math.radians(m.player_orientation()[0])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        x, z = math.floor(pos[0] + fx * 0.75), math.floor(pos[2] + fz * 0.75)
        y = math.floor(pos[1] + 0.01)
        if (x, z) == (math.floor(pos[0]), math.floor(pos[2])):
            return False
        here = stand_h(self.w, math.floor(pos[0]), y, math.floor(pos[2]))
        up = stand_h(self.w, x, y + 1, z)
        return here is not None and up is not None and up - here > 0.6
