"""pathing: find a walking route between two places and walk it like a player. Shared by \\mine (commissions:
travel to a vein, walk to an Emissary); \\farm and \\visitors can use it later.

Not a command (no main). V5 (github.com/V5-Client, PROGRESS.md 2026-12-19) paths with a native A* inside its Fabric
loader, which we can't run. This is a Python A* over the blocks Minescript reads (get_block_region, fetched lazily in
32^3 cubes and classified once). The walker follows docs/human-like-input.md:
  - the path is smoothed into a few straight legs (string pulling), so it walks in lines, not a staircase of nodes;
  - each leg is ONE curved camera turn (the caller's look(), i.e. bzauto.curve_turn) with a small aiming error,
    started a little before the corner, with W held; the camera never tracks the path frame by frame;
  - per-trip habits: walking pitch, how sloppy a heading it accepts, sprint or not, how early it leads a corner;
  - jumps when the ground ahead ON THE ROUTE rises more than a slab, holding jump up a run of steps so the hops
    chain; stops, turns and goes on at the corners of narrow staircases; holds sneak near steps when SkyBlock Speed
    would overshoot them; a repath when it's stuck for good or knocked off the line.
Routes come from Baritone when it's installed (baritone_route: Baritone only plans, through its Java classes; it never
moves you or turns the camera), else from our own A* (search). Tested offline against real vanilla movement
physics (bazaar/mcphys.py: 20 ticks/s, gravity, momentum, sprint-jump, step-up, the 0.6 x 1.8 hitbox).

Usage:
    world = pathing.BlockWorld()                      # reads blocks from the game
    path = pathing.find_path(world, pathing.feet_node(world, pos), goals, radius=2)
    walker = pathing.Walker(world, look=my_look, sleep=my_sleep, log=log)
    walker.go(goals, radius=2)                        # True = arrived
goals are feet positions (x, y, z) as ints. V5's waypoint tables give the block you stand ON: use from_floor().
"""
import heapq
import json
import math
import os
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
PURSUIT = 1.0                  # steer at a point this far ahead on the route (+ speed * 0.25): fixes drift
LEAD = (0.7, 1.5)              # extra look-ahead (personal taste, per walk)
SPRINT_CHANCE = 0.85
TURN_PACE = (0.55, 0.85)       # curve_turn pace for turns while walking
AIM_ERROR = 1.6                # degrees (sd) of error on each turn
STUCK_SECS = 0.9               # no progress for this long = stuck (hop, then repath)
OFF_LINE = 2.6                 # blocks off the leg = knocked off: repath
REPATHS = 3
TURN_TIME = 0.35               # seconds a turn takes: at speed v, corners are started v * this early
STEP_SNEAK = 7.5               # blocks/s: faster than this (SkyBlock Speed), hold sneak near steps so you don't overshoot
CORNER_DEG = 35                # a bend sharper than this is a corner: no cutting it unless the cut is clear
SHARP_DEG = 55                 # at speed, coast into a corner this sharp and turn on it
TP_GAP = (0.12, 0.3)           # seconds between two teleport clicks (Aspect of the Void), human-ish spam
TP_REST = (12.0, 20.0)         # a click that didn't teleport (low mana?): just run for this long, then try again
PARTIAL_MIN = 6.0              # a search that can't reach the goal: walk to its closest point if that's this much closer
MAX_SEGMENTS = 15              # ...and plan again from there, at most this many times per trip
# ----------------------------------------------------------------------------

AIR, SOLID, HALF, TALL, WATER, DANGER, SLOW, UNKNOWN = range(8)   # UNKNOWN: chunk not loaded
# bottom stairs, by the side their tall back is on (you climb them walking that way): low half y+0.5, back half y+1
STAIR_N, STAIR_S, STAIR_E, STAIR_W = range(8, 12)
STAIR_DIR = {STAIR_N: (0, -1), STAIR_S: (0, 1), STAIR_E: (1, 0), STAIR_W: (-1, 0)}
_STAIR_OF = {"north": STAIR_N, "south": STAIR_S, "east": STAIR_E, "west": STAIR_W}


def low(k) -> bool:
    """A block you stand IN, half a block up: a bottom slab, bottom stairs, a closed trapdoor..."""
    return k == HALF or k in STAIR_DIR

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
        if "half=top" in state:
            k = SOLID
        else:
            f = state.split("facing=", 1)[1].split(",", 1)[0].split("]", 1)[0] if "facing=" in state else ""
            k = _STAIR_OF.get(f, HALF)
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
    if low(k):                                            # in a bottom slab / stairs: standing half a block up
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


def stair_rise(w, a, ha, b, hb):
    """Height change walking from node a (floor ha) to the next node b (floor hb). Stairs are half a block at
    the front and a full block at the back, so up a staircase each step is half a block, not a whole one."""
    dx, dz = b[0] - a[0], b[2] - a[2]
    ka, kb = w.kind(*a), w.kind(*b)
    if ka in STAIR_DIR and STAIR_DIR[ka][0] * dx + STAIR_DIR[ka][1] * dz > 0:
        ha = a[1] + 1.0                                   # leaving a stair over its back
    if kb in STAIR_DIR and STAIR_DIR[kb][0] * dx + STAIR_DIR[kb][1] * dz < 0:
        hb = b[1] + 1.0                                   # stepping onto a stair from behind it (going down)
    return hb - ha


def surface(w, x, y, z, fx, fz, h, margin=0.0):
    """The floor under the point (fx, fz) in block (x, y, z) whose stand height is h: the back half of a stair is
    half a block higher than its front. margin=0.3: under a 0.6-wide body centred there (it's up on the back half
    0.3 before its centre is)."""
    k = w.kind(x, y, z)
    if k in STAIR_DIR:
        ddx, ddz = STAIR_DIR[k]
        u = (fx - x - 0.5) * ddx + (fz - z - 0.5) * ddz
        if u >= -margin:
            return y + 1.0
    return h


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
                    if dy == 0 and not passable(k) and not low(k):
                        break                             # a wall at body height and nothing to step onto
                continue
            rise = stair_rise(w, node, h1, (x2, y2, z2), h2)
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
            # a drop beside you (the edge of a staircase, a ledge): as bad as a wall, run wide and you fall
            walls += sum(1 for ax, az in ((1, 0), (-1, 0), (0, 1), (0, -1))
                         if passable(w.kind(x2 + ax, y2, z2 + az)) and passable(w.kind(x2 + ax, y2 + 1, z2 + az))
                         and all(passable(w.kind(x2 + ax, yy, z2 + az)) for yy in (y2 - 1, y2 - 2)))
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
    px, pz = -uz * 0.45, ux * 0.45                       # half a body width to each side, and a bit
    h = a[3]
    steps = max(2, int(d / 0.25))
    for i in range(1, steps + 1):
        t = d * i / steps
        cx, cz = ax + ux * t, az + uz * t
        cell_x, cell_z = math.floor(cx), math.floor(cz)
        best = None
        for y in (math.floor(h) + 1, math.floor(h), math.floor(h) - 1):
            sh = stand_h(w, cell_x, y, cell_z)
            if sh is not None:
                sh = surface(w, cell_x, y, cell_z, cx, cz, sh)        # stairs: front half, then back half
                if best is None or abs(sh - h) < abs(best[1] - h):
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
            yy = y
            if not (passable(w.kind(fx, yy + 1, fz)) and (passable(w.kind(fx, yy, fz)) or low(w.kind(fx, yy, fz)))):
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


# ============================================================ Baritone as the planner (optional)

# Baritone (github.com/cabaletta/baritone, the "unoptimized" fabric jar, so its class names are readable) plans the
# route; our Walker walks it. Its A* runs on a Java thread of its own (a 2 s search on the render thread would freeze
# the game); its settings are switched to walk-only (no breaking, placing, parkour, digging down, bucket drops) just
# while the search is set up, then put back, so the user's own Baritone settings are untouched.
_BARITONE_PYJ = r"""
Thread = JavaClass("java.lang.Thread")
Runnable = JavaClass("java.lang.Runnable")
state = {"job": 0, "out": None, "finder": None, "t0": 0, "t1": 0}

def available():
    try:
        JavaClass("baritone.pathing.calc.AStarPathFinder")
        JavaClass("baritone.api.BaritoneAPI").getProvider().getPrimaryBaritone()
        return True
    except Exception as e:
        return False

def _setting(settings, name):
    return settings.byLowerName.get(name.lower())

def _work():
    job = state["job"]
    out = "ERR no result"
    try:
        res = state["finder"].calculate(state["t0"], state["t1"])
        path = res.getPath()
        kind = str(res.getType())
        if not path.isPresent():
            out = kind + "||"
        else:
            p = path.get()
            pos = ";".join([str(b.getX()) + "," + str(b.getY()) + "," + str(b.getZ()) for b in p.positions()])
            mv = ",".join([mo.getClass().getSimpleName() for mo in p.movements()])
            out = kind + "|" + pos + "|" + mv
    except Exception as e:
        out = "ERR " + str(e)
    if state["job"] == job:
        state["out"] = out

WALK_ONLY = [("allowBreak", False), ("allowPlace", False), ("allowParkour", False), ("allowParkourPlace", False),
             ("allowDownward", False), ("allowWaterBucketFall", False), ("allowInventory", False),
             ("allowDiagonalAscend", False), ("avoidance", True)]

def start(sx, sy, sz, goals, rng, t0, t1):
    # goals: "x,y,z;x,y,z..." feet blocks. -> job id (poll it), or -1 and the reason in poll(-1)
    state["job"] = state["job"] + 1
    state["out"] = None
    try:
        API = JavaClass("baritone.api.BaritoneAPI")
        BBP = JavaClass("baritone.api.utils.BetterBlockPos")
        GoalNear = JavaClass("baritone.api.pathing.goals.GoalNear")
        GoalComposite = JavaClass("baritone.api.pathing.goals.GoalComposite")
        Goal = JavaClass("baritone.api.pathing.goals.Goal")
        Ctx = JavaClass("baritone.pathing.movement.CalculationContext")
        Fav = JavaClass("baritone.utils.pathing.Favoring")
        AStar = JavaClass("baritone.pathing.calc.AStarPathFinder")
        bar = API.getProvider().getPrimaryBaritone()
        settings = API.getSettings()
        saved = []
        try:
            for nv in WALK_ONLY:
                st = _setting(settings, nv[0])
                if st is not None:
                    saved.append((st, st.value))
                    st.getClass().getField("value").set(st, nv[1])
            ctx = Ctx(bar, True)
            fav = Fav(bar.getPlayerContext(), None, ctx)
        finally:
            for sv in saved:
                sv[0].getClass().getField("value").set(sv[0], sv[1])
        gl = []
        for g in goals.split(";"):
            c = g.split(",")
            gl.append(GoalNear(BBP(int(c[0]), int(c[1]), int(c[2])), rng))
        goal = gl[0] if len(gl) == 1 else GoalComposite(JavaArray(tuple(gl), Goal))
        state["finder"] = AStar(BBP(sx, sy, sz), sx, sy, sz, goal, fav, ctx)
        state["t0"] = t0
        state["t1"] = t1
    except Exception as e:
        state["out"] = "ERR " + str(e)
        return -1
    th = Thread(Runnable(_work))
    th.setDaemon(True)
    th.start()
    return state["job"]

def poll(job):
    if job != -1 and state["job"] != job:
        return "ERR superseded"
    r = state["out"]
    if r is None:
        return ""
    return r
"""
_BARITONE = {"script": None, "ok": None}
JUMP_MOVES = ("MovementParkour",)       # gap jumps; ascents are judged by the real rise (slabs/stairs: no jump)


def baritone_ready():
    """Is Baritone (the unoptimized jar) loaded in the game? Checked once."""
    if _BARITONE["ok"] is None:
        try:
            import java
            sc = java.eval_pyjinn_script(_BARITONE_PYJ)
            _BARITONE["script"] = sc
            _BARITONE["ok"] = bool(sc.get("available")())
        except Exception:
            _BARITONE["ok"] = False
    return _BARITONE["ok"]


def parse_baritone(w, text):
    """Baritone's answer "TYPE|x,y,z;...|Movement,..." -> (nodes [(x, y, z, floor_h, jump)] or None, reached?, why)."""
    if not text or text.startswith("ERR"):
        return None, False, text or "no answer"
    kind, _, rest = text.partition("|")
    pos_s, _, mv_s = rest.partition("|")
    if not pos_s:
        return None, False, kind
    moves = mv_s.split(",") if mv_s else []
    nodes = []
    prev_h = None
    prev = None
    for i, c in enumerate(pos_s.split(";")):
        x, y, z = (int(v) for v in c.split(","))
        h = stand_h(w, x, y, z)
        if h is None and low(w.kind(x, y - 1, z)):       # Baritone's feet sit above stairs: ours are in them
            h2 = stand_h(w, x, y - 1, z)
            if h2 is not None:
                y, h = y - 1, h2
        h = float(y) if h is None else h
        mv = moves[i - 1] if 0 < i <= len(moves) else ""
        node = (x, y, z)
        # a jump only where the floor really rises more than a step (slabs and stairs are walked up)
        rise = stair_rise(w, prev, prev_h, node, h) if prev is not None else 0.0
        jump = i > 0 and (mv in JUMP_MOVES or rise > 0.6)
        nodes.append((x, y, z, h, jump))
        prev, prev_h = node, h
    return nodes, kind == "SUCCESS_TO_GOAL", f"baritone {kind.lower()}"


def baritone_route(w, start, goals, radius, sleep=time.sleep, primary_ms=500, failure_ms=2500):
    """Ask Baritone for a walking route (it runs on its own thread; this waits, sleeping through `sleep` so the
    caller's watchdog keeps running). -> (nodes, reached goal?, info) like search(), or (None, False, why)."""
    if not baritone_ready():
        return None, False, "baritone not loaded"
    sc = _BARITONE["script"]
    g = ";".join(f"{int(a)},{int(b)},{int(c)}" for a, b, c in goals[:16])
    job = sc.get("start")(int(start[0]), int(start[1]), int(start[2]), g, max(1, int(round(radius))),
                          int(primary_ms), int(failure_ms))
    end = time.time() + (primary_ms + failure_ms) / 1000.0 + 1.5
    text = ""
    while time.time() < end:
        text = str(sc.get("poll")(int(job)) or "")
        if text or job == -1:
            break
        sleep(0.05)
    return parse_baritone(w, text)


# ============================================================ the walker

def yaw_to(src, dst):
    return -math.degrees(math.atan2(dst[0] - src[0], dst[2] - src[2]))


def ang(a, b):
    return (a - b + 180) % 360 - 180


class Walker:
    """Walks routes. look(yaw, pitch, pace) turns the camera (the caller's curve_turn wrapper, so its watchdog
    knows where the camera should be); sleep(secs) waits while the caller pumps events and checks its watchdog.
    Both may raise to abort; keys are always released."""
    def __init__(self, world=None, look=None, sleep=None, log=None, rng=random, tp=None, threats=None,
                 planner=None):
        self.w = world or BlockWorld()
        self.planner = planner          # planner(world, start, goals, radius) -> like search(): Baritone, or None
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
        self.dump_dir = None            # a folder: stuck spots are saved there (blocks + route + your last seconds)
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
        path = None
        if self.planner is not None:
            try:
                path, done, info = self.planner(self.w, start, goals, radius)
            except Exception as e:
                path, info = None, f"planner failed: {e}"
            if path is None or len(path) < 2:
                self.log(f"{info}: using our own A*")
                path = None
        if path is None:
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
                self.land()                               # plan from where you stand, not from mid-jump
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

    # ---- route geometry (the polyline from where you stand through the legs)
    @staticmethod
    def _seg_t(pts, k, pos):
        ax, _, az = pts[k]
        bx, _, bz = pts[k + 1]
        sx, sz = bx - ax, bz - az
        l2 = sx * sx + sz * sz
        return ((pos[0] - ax) * sx + (pos[2] - az) * sz) / l2 if l2 > 1e-9 else 1.0

    @staticmethod
    def _seg_off(pts, k, pos):
        ax, _, az = pts[k]
        bx, _, bz = pts[k + 1]
        sx, sz = bx - ax, bz - az
        l = math.hypot(sx, sz)
        if l < 1e-6:
            return math.hypot(pos[0] - ax, pos[2] - az)
        t = max(0.0, min(1.0, ((pos[0] - ax) * sx + (pos[2] - az) * sz) / (l * l)))
        return math.hypot(pos[0] - (ax + sx * t), pos[2] - (az + sz * t))

    @staticmethod
    def _at(pts, cum, s):
        """Point (x, h, z) at distance s along the route, and its segment."""
        s = max(0.0, min(s, cum[-1]))
        k = 0
        while k < len(pts) - 2 and cum[k + 1] < s:
            k += 1
        seg = cum[k + 1] - cum[k]
        t = (s - cum[k]) / seg if seg > 1e-9 else 1.0
        a, b = pts[k], pts[k + 1]
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t), k

    @staticmethod
    def _bend(pts, j):
        """Turn in degrees at route point j."""
        a = math.atan2(pts[j][2] - pts[j - 1][2], pts[j][0] - pts[j - 1][0])
        b = math.atan2(pts[j + 1][2] - pts[j][2], pts[j + 1][0] - pts[j][0])
        return abs((math.degrees(b - a) + 180) % 360 - 180)

    def narrow(self, pt):
        """Is the footing at route point pt narrow (a drop of 2+ next to it)? Cached per walk."""
        key = (math.floor(pt[0]), math.floor(pt[1] + 0.01), math.floor(pt[2]))
        hit = self._narrow.get(key)
        if hit is None:
            hit = False
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                h = self.floor_at(key[0] + dx + 0.5, key[2] + dz + 0.5, pt[1])
                if h is None and stand_h(self.w, key[0] + dx, key[1] + 1, key[2] + dz) is None and \
                        passable(self.w.kind(key[0] + dx, key[1], key[2] + dz)):
                    hit = True                            # nothing to stand on beside it (a hole or a long drop)
                elif h is not None and h < pt[1] - 1.5:
                    hit = True
            self._narrow[key] = hit
        return hit

    def floor_at(self, x, z, near, margin=0.0):
        """Standing height in column (x, z) closest to `near`, or None (a hole, or a wall). margin: see surface()."""
        bx, bz = math.floor(x), math.floor(z)
        y0 = math.floor(near + 0.01)
        best = None
        for y in (y0, y0 + 1, y0 - 1, y0 - 2, y0 - 3):
            h = stand_h(self.w, bx, y, bz)
            if h is not None:
                h = surface(self.w, bx, y, bz, x, z, h, margin)
                if best is None or abs(h - near) < abs(best - near):
                    best = h
        return best

    def chord_ok(self, pos, h0, q):
        """Can you run the straight line from pos (floor h0) to q (x, floor, z)? The floor under it must follow
        the route's (within a step of a straight ramp between the two), with room for your body each side."""
        dx, dz = q[0] - pos[0], q[2] - pos[2]
        d = math.hypot(dx, dz)
        if d < 0.3:
            return True
        ux, uz = dx / d, dz / d
        climbs = q[1] - h0 > 0.6
        last = h0
        n = max(2, int(d / 0.25))
        for i in range(1, n + 1):
            t = i / n
            x, z = pos[0] + dx * t, pos[2] + dz * t
            ramp = h0 + (q[1] - h0) * t
            f = None                                      # the floor under your 0.6-wide body there
            for ox, oz in ((0.0, 0.0), (-uz * 0.3, ux * 0.3), (uz * 0.3, -ux * 0.3)):
                g = self.floor_at(x + ox, z + oz, ramp + 0.3)
                if g is not None and (f is None or abs(g - ramp) < abs(f - ramp)):
                    f = g
            if f is None or abs(f - ramp) > 1.05 or f < last - 1.05 or (f - last > 0.6 and not climbs):
                return False
            for sx, sz in ((x - uz * 0.38, z + ux * 0.38), (x + uz * 0.38, z - ux * 0.38)):
                bx, bz = math.floor(sx), math.floor(sz)
                k1 = self.w.kind(bx, math.floor(f + 0.55), bz)
                if not (passable(k1) or low(k1)) or not passable(self.w.kind(bx, math.floor(f + 1.5), bz)):
                    return False                          # a wall (or a stair's side) where your shoulder goes
            last = f
        return True

    def pick_aim(self, pts, cum, s, ahead, pos, h0):
        """How far along the route to aim: the farthest point within `ahead` that chord_ok reaches."""
        d = ahead
        while d > 0.75:
            q, _ = self._at(pts, cum, s + d)
            if self.chord_ok(pos, h0, q):
                return d
            d -= 0.5
        return min(ahead, 1.5)                            # nothing clear (you're off the line): a gentle way back

    def tp_target(self, pts, cum, s, pos):
        """Where an Aspect of the Void click would take you along the route: the farthest route point a teleport
        away (or more) that a straight line reaches through open air, the route never straying from that line and
        staying about level. None if there's no such line (bends, steps, walls) or the route ends too soon."""
        if cum[-1] - s < self.tp_range + 1.0:
            return None
        fy = math.floor(pos[1] + 0.01)
        best = None
        d = self.tp_range
        while d <= self.tp_range + 4.0 and s + d <= cum[-1]:
            q, _ = self._at(pts, cum, s + d)
            dx, dz = q[0] - pos[0], q[2] - pos[2]
            chord = math.hypot(dx, dz)
            if chord < self.tp_range - 0.5:
                break                                     # the route doubles back
            ok = True
            t = 0.5
            while t < d and ok:                           # the route between stays near the line, about level
                r, _ = self._at(pts, cum, s + t)
                u = ((r[0] - pos[0]) * dx + (r[2] - pos[2]) * dz) / chord
                off = abs((r[0] - pos[0]) * dz - (r[2] - pos[2]) * dx) / chord
                if off > 0.9 or u < -0.5 or not (-2.0 <= r[1] - pos[1] <= 1.0):
                    ok = False
                t += 0.5
            c = 0.5
            while c < chord and ok:                       # open air along the line at body height
                cx, cz = math.floor(pos[0] + dx * c / chord), math.floor(pos[2] + dz * c / chord)
                if not (passable(self.w.kind(cx, fy + 1, cz)) and passable(self.w.kind(cx, fy + 2, cz))):
                    ok = False
                c += 0.4
            if not ok:
                break
            best = q
            d += 1.0
        return best

    def support_h(self, x, z, y):
        """What your 0.6 x 0.6 feet stand on at (x, y, z): the highest floor under any part of them that isn't above
        you (step onto a block's edge and you're on it, though your centre is still over the lower block)."""
        best = None
        for ox, oz in ((0.0, 0.0), (-0.3, -0.3), (-0.3, 0.3), (0.3, -0.3), (0.3, 0.3)):
            h = self.floor_at(x + ox, z + oz, y)
            if h is not None and h <= y + 0.05 and (best is None or h > best):
                best = h
        return best

    def walk(self, legs, goals, radius, pitch, slop, lead, sprint, deadline):
        """Follow the legs like a player: steer at a point ahead on the route, jump when the ground ahead on the
        route rises more than a slab (held through a run of steps so the hops chain), sneak near steps when
        SkyBlock Speed would overshoot them, coast into sharp corners at speed. -> "arrived" or why it stopped."""
        if not legs:
            return "arrived"
        pos = tuple(m.player().position)
        pts = [(pos[0], pos[1], pos[2])]
        for l in legs:
            if math.hypot(l[0] - pts[-1][0], l[2] - pts[-1][2]) < 0.15 and len(pts) > 1:
                pts[-1] = (l[0], l[1], l[2])              # the same spot twice: keep the later (its height)
            else:
                pts.append((l[0], l[1], l[2]))
        cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[2] - a[2]))
        bends = {j: self._bend(pts, j) for j in range(1, len(pts) - 1)
                 if cum[j] - cum[j - 1] > 0.2 and cum[j + 1] - cum[j] > 0.2}
        n = len(pts)
        k = 0                                             # segment you're on: pts[k] -> pts[k + 1]
        best_s, best_t = 0.0, time.time()
        trail = []                                        # (t, x, y, z, yaw, keys): the last few seconds, for dumps
        cuts = {}                                         # corner index -> (checked at, clear?)
        stuck_hops = 0
        v_t, v_pos = time.time(), pos
        vh = self.speed if sprint else self.speed / 1.3   # horizontal speed now, smoothed
        prev_y, ground_y = pos[1], pos[1]
        turned = set()                                    # step corners already stopped and turned on
        self._narrow = {}
        mob_t = time.time()
        first = True
        while True:
            if time.time() > deadline:
                return "timeout"
            pos = tuple(m.player().position)
            now = time.time()
            # on the ground: height unchanged, or just landed (feet exactly on a block or slab top)
            on_half = abs(pos[1] * 2 - round(pos[1] * 2))
            # (exactly on a block / slab height: step-ups lift you there at once, and a turn can hide several)
            grounded = abs(pos[1] - prev_y) < 0.002 or on_half < 0.0005 or (pos[1] <= prev_y and on_half < 0.002)
            if grounded:                                  # (two reads in one tick look "unchanged" mid-jump too)
                fh = self.support_h(pos[0], pos[2], pos[1])
                grounded = fh is not None and -0.05 < pos[1] - fh < 0.15
            prev_y = pos[1]
            if grounded:
                ground_y = pos[1]
            if self.dump_dir:
                trail.append((round(now, 2), round(pos[0], 2), round(pos[1], 3), round(pos[2], 2),
                              round(m.player_orientation()[0], 1), "".join(sorted(k[0] for k in self.keys))))
                if len(trail) > 120:
                    del trail[:40]
            dt = now - v_t
            if dt >= 0.05:
                v = math.hypot(pos[0] - v_pos[0], pos[2] - v_pos[2]) / dt
                vh = 0.6 * vh + 0.4 * v
                if dt >= 0.3 or v > 0:
                    if 1.0 < v < 40.0 and "forward" in self.keys and "sneak" not in self.keys and grounded:
                        top = v if "sprint" in self.keys else v * 1.3
                        a = 0.4 if top > self.speed else 0.1          # learns a higher speed fast, forgets slowly
                        self.speed = (1 - a) * self.speed + a * top   # your real speed (SkyBlock Speed stat)
                v_t, v_pos = now, pos
            if self.arrived(pos, goals, radius):
                return "arrived"
            # where on the route are you?
            while k < n - 2 and (self._seg_t(pts, k, pos) >= 1.0
                                 or self._seg_off(pts, k + 1, pos) < self._seg_off(pts, k, pos) - 0.05):
                k += 1
            t = self._seg_t(pts, k, pos)
            s = cum[k] + max(0.0, min(1.0, t)) * (cum[k + 1] - cum[k])
            end = pts[-1]
            dist_end = math.hypot(end[0] - pos[0], end[2] - pos[2])
            if k == n - 2 and abs(pos[1] - end[1]) < 0.7 and (t >= 1.0 or dist_end < max(0.4, vh * 0.06)):
                return "arrived" if self.arrived(pos, goals, radius + 0.6 + self.speed * 0.1) else "missed the end"
            off = self._seg_off(pts, k, pos)
            if off > OFF_LINE + self.speed * 0.15:
                return f"{off:.1f} blocks off the route"
            low = min(pts[k][1], pts[k + 1][1])
            if grounded and pos[1] < low - 1.6:
                return "fell"
            # the ground ahead on the route: a step up within reach? a drop?
            step_d = drop_d = None
            d = 0.25
            last_h = ground_y                             # each step against the floor just before it: a run of
            while d <= 3.0 and s + d <= cum[-1] + 0.3:    # slabs / stairs rises half a block at a time, no jumps
                q, _ = self._at(pts, cum, s + d)
                h = self.floor_at(q[0], q[2], q[1])
                if h is not None:
                    if step_d is None and h - last_h > 0.6:
                        step_d = d
                    if drop_d is None and h < last_h - 0.6:
                        drop_d = d
                    last_h = h
                d += 0.25
            fast = max(vh, self.speed / 1.3) > STEP_SNEAK             # even walking, SkyBlock Speed overshoots steps
            # sneak to slow the run-up to steps. On wide ground only on the ground (in the air it just kills your air
            # control); on narrow steps (a drop beside them) the whole way, so you don't drift off
            sneak = False
            if fast and step_d is not None and step_d < 2.5 and (drop_d is None or drop_d > 2.5):
                sq, _ = self._at(pts, cum, s + step_d + 0.3)
                if self.narrow((sq[0], math.floor(sq[1] + 0.5), sq[2])):
                    sneak = True
                else:
                    sneak = grounded and step_d >= 0.6
            # look-ahead point: no cutting a corner unless the cut is clear for your whole body
            ahead = PURSUIT + lead * 0.5 + min(vh, 12.0) * 0.25
            if step_d is not None:
                ahead = 3.0                               # on steps: a steady line, not the step underfoot
            coast = False
            aim = None
            sharp_j = None
            walking = step_d is None and grounded         # no 1-block step to jump: steer by clear lines
            restart = False
            no_jump = False
            hover = False
            for j in range(max(1, k), n - 1):                # (pts[k] too: you may be just past it)
                if cum[j] - s > ahead + 0.5:
                    break
                bend = bends.get(j, 0.0)
                if bend <= CORNER_DEG:
                    continue
                to_c = math.hypot(pts[j][0] - pos[0], pts[j][2] - pos[2])
                stepped = pts[j - 1][1] != pts[j][1] or pts[j + 1][1] != pts[j][1]
                corner_stop = stepped and bend > SHARP_DEG and j not in turned and to_c < 2.0 and \
                    self.narrow(pts[j])
                level = abs(pos[1] - pts[j][1]) < 0.05
                if corner_stop and to_c < 1.3 and pos[1] >= pts[j][1] - 0.05:
                    no_jump = True                        # at the corner step's height: land on it, don't hop on
                if j == k and not (corner_stop and to_c <= 0.6):
                    continue                              # a corner you've passed (or turned on already)
                if corner_stop and to_c <= 0.55 and not level:
                    hover = True                          # in the air over the corner step: let it land you
                    break
                if corner_stop and level and to_c > 0.6 and to_c < 0.06 * vh + 0.45:
                    coast = True                          # fast: let go of W and slide onto the corner step
                if corner_stop and level and to_c <= 0.6:
                    # a corner on a staircase: stop on the step, turn, then go on (no hopping off its edge)
                    turned.add(j)
                    for key in ("forward", "sprint", "jump"):
                        self.press(key, False)
                    self.settle()
                    p2 = tuple(m.player().position)
                    self.look(yaw_to(p2, (pts[j + 1][0], 0, pts[j + 1][2])) + self.rng.gauss(0, 0.5),
                              pitch + self.rng.gauss(0, 1.0), self.rng.uniform(0.85, 1.0))
                    best_t = time.time()
                    prev_y = p2[1]
                    restart = True
                    break
                if to_c <= 0.55:
                    continue                              # on this corner: mind the next one
                if walking:
                    if bend > SHARP_DEG and vh > STEP_SNEAK and to_c < 0.07 * vh + 0.3:
                        sharp_j = j                       # fast into a sharp corner: coast, if it can't be cut
                    break
                # jumping up real steps: straight at the corner unless the cut is clear (a steady heading)
                ck = cuts.get(j)
                if ck is None or now - ck[0] > 0.2:
                    tip, _ = self._at(pts, cum, s + ahead)
                    a = (math.floor(pos[0]), math.floor(ground_y + 0.01), math.floor(pos[2]), ground_y)
                    b = (math.floor(tip[0]), math.floor(tip[1] + 0.01), math.floor(tip[2]), tip[1])
                    allow = max(self.w.mob_cost(a[0], a[1], a[2]), self.w.mob_cost(b[0], b[1], b[2]))
                    ck = cuts[j] = (now, a[1] == b[1] and _clear_line(self.w, a, b, allow))
                if not ck[1]:
                    aim = pts[j]
                    if bend > SHARP_DEG and vh > STEP_SNEAK and to_c < 0.07 * vh + 0.3:
                        coast = True                      # let go of W and slide onto the corner
                break
            if restart:
                continue
            if aim is None and walking:
                # the farthest point within `ahead` that a straight line reaches over the route's floor with room
                # for your body: no turning off a staircase early into its wall, no cutting a corner into a drop
                d_aim = self.pick_aim(pts, cum, s, ahead, pos, ground_y if grounded else pos[1])
                aim, _ = self._at(pts, cum, s + d_aim)
                if sharp_j is not None and s + d_aim <= cum[sharp_j] + 0.3:
                    coast = True                          # can't cut it: let go of W and slide onto the corner
            if aim is None:
                aim, _ = self._at(pts, cum, s + ahead)
            want = yaw_to(pos, (aim[0], 0, aim[2]))
            yaw = m.player_orientation()[0]
            err = abs(ang(want, yaw))
            # a mob stepping onto the route ahead: plan around it (V5's PathFinder avoids mobs too)
            if self.threats is not None and now - mob_t > 0.4 and self.mob_replans < MOB_REPLANS:
                mob_t = now
                try:
                    mobs = self.threats()
                except Exception:
                    mobs = []
                if mobs and self.mob_on_route(pos, legs, max(0, k), mobs):
                    return "mob ahead"
            # Aspect of the Void: a long straight, nearly level stretch ahead -> right click along it
            tgt = self.tp_target(pts, cum, s, pos) if (self.tp is not None and now >= self.tp_next
                                                       and grounded and not hover) else None
            if tgt is not None:
                moved = self.tp((tgt[0], tgt[1], tgt[2]))
                if moved > 0:
                    self.tp_count += 1
                    self.tp_misses = 0
                    self.tp_range = max(self.tp_range, min(12.0, moved))
                    self.tp_next = time.time() + self.rng.uniform(*TP_GAP)
                    best_t = v_t = time.time()
                    v_pos = tuple(m.player().position)
                    prev_y = v_pos[1]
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
                err = abs(ang(want, yaw))
            # keys
            near_end = cum[-1] - s < 2.5 + self.speed * 0.25
            self.press("sneak", sneak)
            steps_near = step_d is not None and step_d < 2.5     # sprint-jumping overshoots 1-block steps
            self.press("sprint", sprint and not steps_near and not near_end and not coast and err < 60)
            jump = step_d is not None and step_d <= max(0.7, 0.35 + vh * 0.12)
            self.press("jump", not no_jump and (jump or (grounded and self.step_ahead(pos))))
            # turn: a big turn (or one right next to the aim point) with W up, so you don't run wide or orbit
            if hover:
                self.press("forward", False)
                self.press("sprint", False)
                self.press("jump", False)
                self.sleep(0.05)
                continue
            if err > slop or first:
                close_corner = aim is not None and len(aim) == 3 and aim in pts and \
                    math.hypot(aim[0] - pos[0], aim[2] - pos[2]) < 1.2
                stop = err > 100 or (err > 45 and (fast or ahead < 1.0)) or close_corner or \
                    (fast and step_d is not None and step_d < 1.5)
                if stop or coast:
                    self.press("forward", False)
                    self.press("sprint", False)
                self.look(want + self.rng.gauss(0, AIM_ERROR * (0.4 if ahead < 1.5 else 1.0)),
                          pitch + self.rng.gauss(0, 1.2), self.rng.uniform(*TURN_PACE))
                first = False
            if coast:
                self.press("forward", False)
            else:
                self.press("forward", True)
            # progress along the route (not just movement: circling isn't progress)
            if s > best_s + 0.25:
                best_s, best_t = s, time.time()
                stuck_hops = 0
            elif time.time() - best_t > STUCK_SECS + (0.6 if coast else 0.0):
                if stuck_hops >= 2:
                    return "stuck"
                stuck_hops += 1
                self.log(f"stuck at {tuple(round(v, 1) for v in pos)}: hop")
                self.dump(pos, pts, trail)
                self.hop()
                best_t = time.time()
            self.sleep(0.05)

    def dump(self, pos, pts, trail, keep=12):
        """Save the blocks around you, the route and your last few seconds to dump_dir (a stuck spot, to rebuild
        it in the offline physics tests). Keeps the newest `keep` files."""
        if not self.dump_dir:
            return
        try:
            os.makedirs(self.dump_dir, exist_ok=True)
            bx, by, bz = math.floor(pos[0]), math.floor(pos[1]), math.floor(pos[2])
            blocks = []
            for x in range(bx - 14, bx + 15):
                for z in range(bz - 14, bz + 15):
                    for y in range(by - 6, by + 9):
                        k = self.w.kind(x, y, z)
                        if k != AIR:
                            blocks.append((x, y, z, k))
            name = os.path.join(self.dump_dir, time.strftime("stuck-%Y%m%d-%H%M%S.json"))
            with open(name, "w", encoding="utf-8") as f:
                json.dump({"pos": pos, "route": pts, "trail": trail[-80:], "speed": self.speed,
                           "blocks": blocks}, f, separators=(",", ":"))
            old = sorted(n for n in os.listdir(self.dump_dir) if n.startswith("stuck-"))
            for n in old[:-keep]:
                os.remove(os.path.join(self.dump_dir, n))
            self.log(f"saved the spot to {os.path.basename(name)}")
        except Exception as e:
            self.log(f"couldn't save the spot: {e}")

    def settle(self, secs=0.8):
        """Wait until you've landed and stopped sliding (after letting go of W)."""
        end = time.time() + secs
        prev = tuple(m.player().position)
        while time.time() < end:
            self.sleep(0.05)
            cur = tuple(m.player().position)
            if math.hypot(cur[0] - prev[0], cur[2] - prev[2]) < 0.02 and abs(cur[1] - prev[1]) < 0.01:
                return
            prev = cur

    def land(self, secs=1.5):
        """Wait (keys up) until your height stops changing: falling or mid-jump starts are bad search starts."""
        if "jump" in self.keys:
            self.press("jump", False)
        end = time.time() + secs
        prev = m.player().position[1]
        while time.time() < end:
            self.sleep(0.05)
            y = m.player().position[1]
            if abs(y - prev) < 0.002:
                return
            prev = y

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
        px, pz = pos[0] + fx * 0.75, pos[2] + fz * 0.75
        if (math.floor(px), math.floor(pz)) == (math.floor(pos[0]), math.floor(pos[2])):
            return False
        here = self.support_h(pos[0], pos[2], pos[1])
        if here is None or abs(here - pos[1]) > 0.05:     # not standing on a floor we know
            return False
        last = here                                       # half steps on the way (a stair's front) are walked up
        for i in range(1, 6):
            up = self.floor_at(pos[0] + fx * 0.15 * i, pos[2] + fz * 0.15 * i, last + 0.5)
            if up is None:
                continue
            if up - last > 0.6:
                return True
            last = up
        return False
