"""\\mine: mining macro (phase 1 of the HOTM / gemstone plan: the block miner every later step reuses).

Stand in a mining spot with your pickaxe/drill in hand. It mines the target blocks in reach, one after another:
it scans the blocks around you, keeps only ones it can actually see (line of sight to a face), scores each by
value / time (break time + how far the camera must turn), turns with a curved, human-timed flick (bzauto.curve_turn,
snapped to whole mouse counts), checks the crosshair is really on the block, holds left click until it breaks, and
moves on after a short reaction delay. It never walks: when nothing is left in reach it waits for blocks to respawn
(Dwarven Mines mithril comes back) and stops if none do.

Usage (in-game chat):
  \\mine here [what...] [speed N] [minutes M]
        what: mithril (default; titanium too, valued higher) | titanium | gems | ruby amber topaz sapphire jade
              amethyst jasper opal onyx aquamarine citrine peridot | any block id (e.g. gold_block)
        speed N: your Mining Speed, if it can't read it (it also learns it from how long blocks take)
        minutes M: stop after this long
  \\mine comms     your commissions as the tab list shows them, and which one the commission macro would pick
  \\mine probe     what it sees around you: target blocks in reach, visible or not, break-time estimates (-> mine.log)
  \\mine status    learned Mining Speed and break times
Stop: press END (or \\killjob <id>). Pressing a key or moving the mouse pauses it; it carries on 5 s after you stop.
A camera turn, teleport, menu or hotbar change it didn't make stops it with an alarm (macro checks).

Mining facts used (Hypixel SkyBlock wiki, "Mining Guide"):
  ticks to break = round(strength * 30 / mining speed); under half a tick = instant (1 tick); otherwise at least 4.
  Strengths: gray mithril 500, green (prismarine) 800, blue (light-blue wool) 1500, titanium 2000, Ruby 2300,
  Amber/Sapphire/Jade/Amethyst/Opal 3000, Topaz 3800, Jasper 4800, Onyx/Aquamarine/Citrine/Peridot 5200.
  Block efficiency (time between blocks) is what separates good miners: the scorer prefers blocks close to the
  crosshair, like a person sweeping a vein.
Plan and the research behind it: PROGRESS.md 2026-12-19, docs/mining.md.
"""
import json
import math
import os
import queue
import random
import re
import sys
import time
import traceback

import minescript as m
from minescript import EventQueue, EventType

import bzgui
import bzauto
from bzauto import Interrupt, Stop, UserActive, curve_turn, human

# --- CONFIG -----------------------------------------------------------------
TAG = "§b[mine]§r"
STOP_KEY = 269                 # GLFW_KEY_END
REPO = os.path.dirname(bzauto.WORKSPACE)
MINE_DIR = os.path.join(REPO, "mining")
LEARN_FILE = os.path.join(MINE_DIR, "mine.json")     # learned Mining Speed (kept between runs)
LOG_FILE = os.path.join(MINE_DIR, "mine.log")
LOCK_FILE = os.path.join(MINE_DIR, "mine.lock")      # one \mine here at a time

# Reach and scanning
REACH = 4.4                    # blocks from your eyes to the point it aims at (vanilla block reach is 4.5)
SCAN_H = 6                     # scan this many blocks around you sideways...
SCAN_DOWN, SCAN_UP = 4, 6      # ...and down / up from your feet
EYE = 1.62                     # eye height standing (sneaking would be 1.27; it doesn't sneak)

# Timing (all human-shaped: bzauto.human = log-normal, a long tail)
REACT = (0.07, 0.24)           # seconds between a block breaking and the turn to the next one
PACE = (0.55, 0.85)            # curve_turn speed for block-to-block flicks (1 = bzauto's Bazaar turns)
AIM_CHECK = 0.35               # seconds after a turn for the crosshair to land on the block
HESITATE = 0.03                # share of blocks after which it pauses a moment...
HESITATE_SECS = (0.5, 1.8)     # ...for this long
SKIP_SECS = 10.0               # a block it couldn't aim at / didn't break is left alone this long
NO_BLOCKS_STOP = 45.0          # nothing to mine for this long = stop (respawns didn't come)
BREAK_EVERY_MIN = (40, 80)     # a short break after this many minutes of mining...
BREAK_LENGTH_MIN = (2, 6)      # ...for this long. None = no breaks

# Mining Speed
DEFAULT_SPEED = 450            # used until it reads or learns yours (a Fractured Mithril Pickaxe is around here)
LEARN_MIN_TICKS = 5.5          # only breaks slower than this teach it the speed (4-tick floor / instant say nothing)
LEARN_KEEP = 15                # median of the last this many estimates

# Mining Speed Boost (the pickaxe ability; right click)
ABILITY = True
BOOST_SECS = 15.0              # how long the boost lasts (15 s at level 1, up to 20)
BOOST_MULT = 3.0               # Mining Speed Boost: +200%
ABILITY_COOLDOWN = 120.0       # until the chat says otherwise

# Safety (it never moves, so any of these was someone else)
WATCH_LOOK = 6.0               # degrees the camera turned that it didn't turn
WATCH_MOVE = 2.5               # blocks moved within one check (~0.1 s) = teleported/knocked
LEAVE = 5.0                    # blocks from where it started = pushed away: stop
MOUSE_MIN_MOVE = 4.0           # GUI pixels: the cursor moved = your hand on the mouse (pause, not alarm)
USER_QUIET = 5.0               # seconds of no input from you before it carries on
USER_RECENT = 3.0              # the camera moving this soon after your own input was you: pause, not an alarm
# ----------------------------------------------------------------------------

# Block id (no "minecraft:") -> (kind, strength). Mithril/titanium as they look in the Dwarven Mines.
# Gem colours: Ruby red, Amber orange, Topaz yellow, Sapphire light blue, Jade lime, Amethyst purple, Jasper magenta,
# Opal white, Onyx black, Aquamarine blue, Citrine brown, Peridot green. (VeinForge maps orange = Topaz and
# yellow = Amber; \mine probe prints the colours it finds, so check one vein in-game before trusting a gem name.)
GEM_COLOURS = {"ruby": "red", "amber": "orange", "topaz": "yellow", "sapphire": "light_blue", "jade": "lime",
               "amethyst": "purple", "jasper": "magenta", "opal": "white", "onyx": "black", "aquamarine": "blue",
               "citrine": "brown", "peridot": "green"}
GEM_STRENGTH = {"ruby": 2300, "amber": 3000, "sapphire": 3000, "jade": 3000, "amethyst": 3000, "opal": 3000,
                "topaz": 3800, "jasper": 4800, "onyx": 5200, "aquamarine": 5200, "citrine": 5200, "peridot": 5200}
BLOCKS = {
    "gray_wool": ("gray_mithril", 500), "cyan_terracotta": ("gray_mithril", 500),
    "prismarine": ("green_mithril", 800), "prismarine_bricks": ("green_mithril", 800),
    "dark_prismarine": ("green_mithril", 800),
    "light_blue_wool": ("blue_mithril", 1500),
    "polished_diorite": ("titanium", 2000),
}
for _gem, _col in GEM_COLOURS.items():
    BLOCKS[f"{_col}_stained_glass"] = (_gem, GEM_STRENGTH[_gem])
    BLOCKS[f"{_col}_stained_glass_pane"] = (_gem, GEM_STRENGTH[_gem])
OTHER_STRENGTH = {"stone": 50, "gold_block": 600, "obsidian": 500, "coal_block": 600, "iron_block": 600,
                  "redstone_block": 600, "lapis_block": 600, "emerald_block": 600, "diamond_block": 600,
                  "quartz_block": 600, "nether_quartz_ore": 600, "sponge": 500}

# What to mine: kind -> value (relative: how much one block of it is worth to you).
PRESETS = {
    "mithril": {"gray_mithril": 1.0, "green_mithril": 1.0, "blue_mithril": 1.0, "titanium": 3.0},
    "titanium": {"titanium": 10.0, "gray_mithril": 0.3, "green_mithril": 0.3, "blue_mithril": 0.3},
    "gems": {g: 1.0 for g in GEM_COLOURS},
}

# Blocks a line of sight passes through (everything else is a wall). Thin/odd shapes are treated as walls too;
# the crosshair check after each turn catches the rare block that looked hidden but wasn't (or the reverse).
PASSABLE = {"air", "cave_air", "void_air", "light", "torch", "wall_torch", "soul_torch", "soul_wall_torch",
            "redstone_torch", "redstone_wall_torch", "short_grass", "tall_grass", "fern", "large_fern", "snow",
            "rail", "powered_rail", "detector_rail", "activator_rail", "vine", "cobweb", "water", "bubble_column"}

FACES = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))

# The tab list's entries come from the game unordered; the screen sorts them (PlayerTabOverlay's comparator: list order
# descending, then team name, then profile name). Hypixel lays its columns out through those names ("!A-a", ...), so
# each entry is sent with its sort keys and sorted in Python. 2026-12-19: unsorted, "Commissions:" and its lines were
# scattered and \mine comms found nothing in the Dwarven Mines.
_TAB_PYJ = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
FS = "~f~"
def keys(p):
    order = 0
    try:
        order = p.getTabListOrder()
    except Exception as e:
        order = 0
    team = ""
    try:
        t = p.getTeam()
        if t is not None:
            team = t.getName()
    except Exception as e:
        team = ""
    name = ""
    try:
        name = p.getProfile().name()
    except Exception as e:
        try:
            name = p.getProfile().getName()
        except Exception as e2:
            name = ""
    return str(order) + FS + str(team) + FS + str(name)

def tab_lines():
    mc = Minecraft.getInstance()
    conn = mc.getConnection()
    if conn is None:
        return ""
    out = []
    for p in conn.getListedOnlinePlayers():
        c = p.getTabListDisplayName()
        if c is not None:
            out.append(keys(p) + FS + c.getString())
    return "\n".join(out)
'''


def log(msg: str) -> None:
    try:
        os.makedirs(MINE_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def say(msg: str) -> None:
    m.echo(f"{TAG} {msg}")
    log(re.sub(r"§.", "", msg))


# ============================================================ pure helpers (tested offline: bazaar/test_mine.py)

def bid(s) -> str:
    """'minecraft:gray_wool[...]' -> 'gray_wool'."""
    s = str(s or "")
    s = s.split("[", 1)[0]
    return s.split(":", 1)[1] if ":" in s else s


def strength_of(name: str) -> int:
    if name in BLOCKS:
        return BLOCKS[name][1]
    return OTHER_STRENGTH.get(name, 1000)


def kind_of(name: str) -> str:
    return BLOCKS[name][0] if name in BLOCKS else name


def break_ticks(strength: float, speed: float) -> int:
    """Ticks to break a block (wiki): round(strength*30/speed); under half a tick = instant (1); else at least 4."""
    t = strength * 30.0 / max(1.0, speed)
    r = math.floor(t + 0.5)
    if r < 1:
        return 1
    return max(4, r)


def targets_from(words):
    """\\mine here args -> {kind: value}. Unknown words are taken as block ids (value 1)."""
    out = {}
    for w in words:
        w = w.lower()
        if w in PRESETS:
            for k, v in PRESETS[w].items():
                out[k] = max(out.get(k, 0.0), v)
        elif w in GEM_COLOURS:
            out[w] = max(out.get(w, 0.0), 1.0)
        elif w:
            out[bid(w)] = max(out.get(bid(w), 0.0), 1.0)
    return out or dict(PRESETS["mithril"])


def angles_to(eye, point):
    """(yaw, pitch) that look from eye at point: yaw = -atan2(dx, dz), pitch = -atan2(dy, horizontal)."""
    dx, dy, dz = point[0] - eye[0], point[1] - eye[1], point[2] - eye[2]
    return (-math.degrees(math.atan2(dx, dz)), -math.degrees(math.atan2(dy, math.hypot(dx, dz))))


def turn_deg(rot, ang):
    dy = (ang[0] - rot[0] + 180) % 360 - 180
    return math.hypot(dy, ang[1] - rot[1])


def turn_secs(deg, pace=0.7):
    """Roughly how long curve_turn takes for this angle (its duration formula; < 1.5 deg isn't turned at all)."""
    if deg < 1.5:
        return 0.0
    return min(0.95, 0.28 + deg / 260) * pace


class Grid:
    """Block ids around the player: from a Minescript BlockRegion, or a dict {(x, y, z): id} in tests.
    Outside the scanned box = None (a wall for sight lines, never a target)."""
    def __init__(self, region=None, blocks=None):
        self.region = region
        self.blocks = blocks
        if region is not None:
            self.lo, self.hi = tuple(region.min_pos), tuple(region.max_pos)

    def get(self, x, y, z):
        if self.blocks is not None:
            return bid(self.blocks.get((x, y, z), "air"))
        if not (self.lo[0] <= x <= self.hi[0] and self.lo[1] <= y <= self.hi[1] and self.lo[2] <= z <= self.hi[2]):
            return None
        # Minescript's BlockRegionReader skips air (BlockState.isAir) and leaves those entries None. 2026-12-19:
        # read as a wall, so every block looked buried ("0 visible") and \mine here never mined anything.
        b = self.region.get_block(x, y, z)
        return bid(b) if b else "air"


def passable(name) -> bool:
    return name is not None and name in PASSABLE


def first_wall(grid, a, b):
    """Walk the voxels on the segment a -> b (Amanatides-Woo). The first non-passable block on it (not the one
    you're in), or None if the way is clear."""
    x, y, z = math.floor(a[0]), math.floor(a[1]), math.floor(a[2])
    start = (x, y, z)
    d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    step, t_max, t_delta = [], [], []
    for i, c in enumerate((x, y, z)):
        if d[i] > 0:
            step.append(1)
            t_max.append((c + 1 - a[i]) / d[i])
            t_delta.append(1 / d[i])
        elif d[i] < 0:
            step.append(-1)
            t_max.append((c - a[i]) / d[i])
            t_delta.append(-1 / d[i])
        else:
            step.append(0)
            t_max.append(math.inf)
            t_delta.append(math.inf)
    cur = [x, y, z]
    for _ in range(64):
        if tuple(cur) != start and not passable(grid.get(*cur)):
            return tuple(cur)
        i = min(range(3), key=lambda k: t_max[k])
        if t_max[i] > 1.0:
            return None
        cur[i] += step[i]
        t_max[i] += t_delta[i]
    return None


def face_points(pos, face, spread=0.28):
    """Aim points on one face of a block: the centre and four around it, a hair inside the block."""
    n = face
    c = [pos[i] + 0.5 + 0.5 * n[i] - 0.01 * n[i] for i in range(3)]
    axes = [i for i in range(3) if n[i] == 0]
    pts = [tuple(c)]
    for su, sv in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        p = list(c)
        p[axes[0]] += su * spread
        p[axes[1]] += sv * spread
        pts.append(tuple(p))
    return pts


def visible_points(grid, eye, pos, reach=REACH):
    """Points on pos's faces that face you, are within reach, and that a straight line from your eye reaches
    without passing through another block first. [(point, face)]"""
    out = []
    for f in FACES:
        nb = (pos[0] + f[0], pos[1] + f[1], pos[2] + f[2])
        if not passable(grid.get(*nb)):
            continue                                   # covered face
        centre = (pos[0] + 0.5 + 0.5 * f[0], pos[1] + 0.5 + 0.5 * f[1], pos[2] + 0.5 + 0.5 * f[2])
        if sum((eye[i] - centre[i]) * f[i] for i in range(3)) <= 0:
            continue                                   # faces away from you
        for p in face_points(pos, f):
            if math.dist(eye, p) > reach:
                continue
            if first_wall(grid, eye, p) == pos:
                out.append((p, f))
    return out


def candidates(grid, eye, rot, targets, speed, skip=(), reach=REACH, boost=False):
    """Every target block you could mine from here, best first. Each: {pos, name, kind, point, dist, turn, secs,
    score}. score = value / (break time + turn time + reaction): blocks per second, weighted by what they're worth."""
    out = []
    r = int(math.ceil(reach)) + 1
    ex, ey, ez = (math.floor(eye[0]), math.floor(eye[1]), math.floor(eye[2]))
    spd = speed * (BOOST_MULT if boost else 1.0)
    for x in range(ex - r, ex + r + 1):
        for y in range(ey - r, ey + r + 1):
            for z in range(ez - r, ez + r + 1):
                name = grid.get(x, y, z)
                if name is None:
                    continue
                kind = kind_of(name)
                value = targets.get(kind)
                if not value or (x, y, z) in skip:
                    continue
                if math.dist(eye, (x + 0.5, y + 0.5, z + 0.5)) > reach + 0.9:
                    continue
                pts = visible_points(grid, eye, (x, y, z), reach)
                if not pts:
                    continue
                # aim where a person would: the visible point nearest the crosshair, from the face with most visible
                by_face = {}
                for p, f in pts:
                    by_face.setdefault(f, []).append(p)
                best_face = max(by_face.values(), key=len)
                point = min(best_face, key=lambda p: turn_deg(rot, angles_to(eye, p)))
                deg = turn_deg(rot, angles_to(eye, point))
                secs = break_ticks(strength_of(name), spd) * 0.05
                score = value / (secs + turn_secs(deg) + sum(REACT) / 2)
                out.append({"pos": (x, y, z), "name": name, "kind": kind, "point": point, "points": best_face,
                            "dist": math.dist(eye, point), "turn": deg, "secs": secs, "score": score})
    out.sort(key=lambda c: -c["score"])
    return out


def under_feet(pos):
    """The blocks you stand on (your 0.6 x 0.6 footprint). Never mined: a gem turns to air and you'd fall."""
    y = math.floor(pos[1] - 0.001)                         # feet at 100.0 stand on y 99; on a slab (100.5) on 100
    return {(math.floor(pos[0] + dx), y, math.floor(pos[2] + dz)) for dx in (-0.3, 0.3) for dz in (-0.3, 0.3)}


def pick(cands, rng=random):
    """Mostly the best, sometimes a close second (people don't always take the optimal block)."""
    if not cands:
        return None
    top = [c for c in cands[:3] if c["score"] >= cands[0]["score"] * 0.85]
    w = [c["score"] ** 4 for c in top]
    return rng.choices(top, weights=w)[0]


def speed_from(strength, secs):
    """A Mining Speed estimate from one observed break (None when the 4-tick floor or instant-break hides it)."""
    ticks = secs / 0.05
    if ticks < LEARN_MIN_TICKS:
        return None
    return strength * 30.0 / ticks


def median(xs):
    s = sorted(xs)
    n = len(s)
    return None if not n else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


# ---------------- tab list: commissions, Mining Speed

_COMM_SCORE = (("Titanium", 5), ("Mithril Miner", 15), ("Mithril", 10), ("Glacite Walker", 20), ("Goblin", 30),
               ("Mines Slayer", 30), ("Treasure Hoarder", 50))


def parse_commissions(lines):
    """Tab list lines -> [{"name", "progress" (0..1), "done"}] from the "Commissions:" section."""
    out = []
    on = False
    for raw in lines:
        t = bzgui.clean(raw).strip()
        if not on:
            if t.rstrip(":").lower() in ("commissions", "commission"):
                on = True
            continue
        if not t or ":" not in t:
            if out or not t:
                break
            continue
        name, rest = t.split(":", 1)
        rest = rest.strip()
        done = "DONE" in rest.upper() or "COMPLETE" in rest.upper()
        g = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", rest)
        if not (done or g):
            break                  # the next widget's heading ("Pet:", "Skills: ..."): an empty Commissions widget
        prog = 1.0 if done else min(1.0, float(g.group(1)) / 100)
        out.append({"name": name.strip(), "progress": prog, "done": done})
    return out


_COMM_LINE = re.compile(r"^([A-Z][A-Za-z' ]+?):\s*(DONE|\d{1,3}(?:\.\d+)?\s*%)$")
_COMM_WORDS = re.compile(r"Mithril|Titanium|Slayer|Miner|Puncher|Hunter|Collector|Gemstone|Glacite|Corpse|Lava|Golden")


def find_commissions(lines):
    """parse_commissions, or (if the tab order is off) any 'Name: N%' / 'Name: DONE' line that names a commission."""
    out = parse_commissions(lines)
    if out:
        return out
    for raw in lines:
        g = _COMM_LINE.match(bzgui.clean(raw).strip())
        if g and _COMM_WORDS.search(g.group(1)) and g.group(1) != "Goblin Raid":   # (the event widget)
            done = g.group(2).upper() == "DONE"
            out.append({"name": g.group(1), "done": done,
                        "progress": 1.0 if done else min(1.0, float(g.group(2).rstrip("% ")) / 100)})
    return out


def comm_score(name):
    for key, s in _COMM_SCORE:
        if key.lower() in name.lower():
            return s
    return 100


def pick_commission(comms):
    """The commission to work on (VeinForge's rule): a finished one first (go claim), else the lowest
    base score + (1 - progress) * 6 (Titanium 5 < Mithril 10 < Mithril Miner 15 < Glacite 20 < Goblin 30)."""
    if not comms:
        return None
    if any(c["done"] for c in comms):
        return next(c for c in comms if c["done"])
    return min(comms, key=lambda c: (comm_score(c["name"]) + (1 - c["progress"]) * 6, -c["progress"]))


def comm_targets(name):
    """What \\mine here mines for a commission (None: not a mining commission)."""
    low = name.lower()
    if "titanium" in low:
        return dict(PRESETS["titanium"])
    if "mithril" in low:
        return dict(PRESETS["mithril"])
    return None


def parse_mining_speed(lines):
    for raw in lines:
        g = re.search(r"Mining Speed:?\s*\D?\s*([\d,]+(?:\.\d+)?)", bzgui.clean(raw))
        if g:
            try:
                return float(g.group(1).replace(",", ""))
            except ValueError:
                pass
    return None


# ============================================================ in-game helpers

_TAB = {"fn": None}


def sort_tab(records):
    """'order~f~team~f~name~f~text' records -> the texts in on-screen order (see _TAB_PYJ)."""
    rows = []
    for r in records:
        f = r.split(bzgui.FS, 3)
        if len(f) < 4:
            rows.append((0, "", "", r))
            continue
        try:
            order = int(f[0])
        except ValueError:
            order = 0
        rows.append((-order, f[1], f[2].lower(), f[3]))
    rows.sort(key=lambda t: t[:3])
    return [t[3] for t in rows]


def tab_lines():
    try:
        if _TAB["fn"] is None:
            import java
            _TAB["fn"] = java.eval_pyjinn_script(_TAB_PYJ).get("tab_lines")
        raw = str(_TAB["fn"]() or "")
        return sort_tab(raw.split("\n")) if raw else []
    except Exception as e:
        log(f"tab list unreadable: {e}")
        return []


def eye_pos():
    p = m.player().position
    return (p[0], p[1] + EYE, p[2])


def scan_grid():
    p = m.player().position
    x, y, z = math.floor(p[0]), math.floor(p[1]), math.floor(p[2])
    return Grid(m.get_block_region((x - SCAN_H, y - SCAN_DOWN, z - SCAN_H), (x + SCAN_H, y + SCAN_UP, z + SCAN_H)))


def targeted_pos():
    try:
        tb = m.player_get_targeted_block(6)
    except Exception:
        return None
    return tuple(int(v) for v in tb.position) if tb is not None else None


def block_at(pos):
    return bid(m.getblock(*pos))


def selected_slot():
    try:
        return next((it.slot for it in m.player_inventory() if getattr(it, "selected", False)), None)
    except Exception:
        return None


def release_all():
    for press in (m.player_press_forward, m.player_press_backward, m.player_press_left, m.player_press_right,
                  m.player_press_jump, m.player_press_sprint, m.player_press_sneak, m.player_press_use,
                  m.player_press_attack):
        try:
            press(False)
        except Exception:
            pass


def ang_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def take_lock() -> bool:
    """False if another \\mine here is still running (2026-12-19: a second one started while the first ran, and both
    fought over the camera)."""
    try:
        with open(LOCK_FILE, encoding="utf-8") as f:
            other = int(f.read().strip() or 0)
        if other and other != os.getpid() and bzauto._pid_alive(other):
            return False
    except (OSError, ValueError):
        pass
    os.makedirs(MINE_DIR, exist_ok=True)
    with open(LOCK_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True


def drop_lock():
    try:
        with open(LOCK_FILE, encoding="utf-8") as f:
            ours = int(f.read().strip() or 0) == os.getpid()
        if ours:
            os.remove(LOCK_FILE)
    except (OSError, ValueError):
        pass


def load_learned():
    try:
        with open(LEARN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_learned(d):
    try:
        os.makedirs(MINE_DIR, exist_ok=True)
        with open(LEARN_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
    except OSError as e:
        log(f"can't save {LEARN_FILE}: {e}")


# ============================================================ the miner

class Miner:
    def __init__(self, gui, events, targets, speed=None, minutes=None, rng=random):
        self.gui, self.events, self.targets, self.rng = gui, events, dict(targets), rng
        self.learned = load_learned()
        self.speed_src = "given" if speed else None
        if not speed:
            speed = self.learned.get("speed")
            self.speed_src = "learned" if speed else None
        if not speed:
            speed = parse_mining_speed(tab_lines())
            self.speed_src = "tab list" if speed else None
        if not speed:
            speed, self.speed_src = DEFAULT_SPEED, "default guess"
        self.speed = float(speed)
        self.estimates = []                 # Mining Speed estimates from observed breaks
        self.samples = 0
        self.minutes = minutes
        self.me = m.player_name() if hasattr(m, "player_name") else ""
        self.start_pos = None
        self.slot = None
        self.expect = None                  # the rotation it last set
        self.last_pos = None
        self.mouse = None
        self.user_at = 0.0
        self.last_check = 0.0
        self.last_slot_check = 0.0
        self.skip = {}                      # pos -> until
        self.fails = {}                     # kind -> breaks that timed out with no success
        self.ok = {}                        # kind -> blocks broken
        self.dropped = set()
        self.attacking = False
        # pickaxe ability
        self.ability = "unknown" if ABILITY else "off"
        self.ability_at = 0.0               # ready again after this
        self.boost_until = 0.0
        self.ability_pressed = 0.0
        self.ability_misses = 0
        # totals
        self.t0 = time.time()
        self.mine_secs = 0.0
        self.next_break = self.t0 + self.rng.uniform(*BREAK_EVERY_MIN) * 60 if BREAK_EVERY_MIN else None

    # ---------------- events, safety
    def pump(self):
        try:
            while True:
                ev = self.events.get(block=False)
                if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
                if (ev.type == EventType.KEY and ev.action == 1) or ev.type == EventType.MOUSE:
                    self.user("key" if ev.type == EventType.KEY else "mouse button")
                if ev.type == EventType.CHAT:
                    self.on_chat(bzgui.clean(ev.message))
        except queue.Empty:
            pass
        if self.gui.key_down(STOP_KEY):
            raise Stop()

    def on_chat(self, text):
        if "[mine]" in text:
            return
        low = text.lower()
        if re.search(r"you used your .* pickaxe ability", low):
            self.ability = "cooldown"
            self.boost_until = time.time() + BOOST_SECS
            self.ability_at = time.time() + ABILITY_COOLDOWN
            self.ability_misses = 0
            log(f"ability used: {text}")
        elif re.search(r"is now available!?$", low) and ":" not in text:
            self.ability = "ready"
            log(f"ability ready: {text}")
        elif "cooldown for" in low and "pickaxe" in low:
            g = re.search(r"cooldown for\s+(\d+)\s*([sm])", low)
            secs = (int(g.group(1)) * (60 if g.group(2) == "m" else 1)) if g else 60
            self.ability = "cooldown"
            self.ability_at = time.time() + secs
            self.ability_misses = 0
        elif re.search(r"your .* has expired", low) and ":" not in text:
            self.boost_until = 0.0
        bzauto.Trader.check_chat(self, text)            # DMs, staff, your name + macro/AFK words -> alarm

    def user(self, what):
        self.user_at = time.time()
        log(f"user input ({what}): pausing")
        raise UserActive()

    def check(self):
        """Watchdog: camera turned, moved, menu opened, hotbar changed. It never does any of these itself."""
        now = time.time()
        if now - self.last_check < 0.1:
            return
        self.last_check = now
        mp = self.gui.mouse_pos()
        if mp == "away":
            self.mouse = None
        elif mp is not None:
            moved = self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE
            self.mouse = mp
            if moved:
                self.user("mouse moved")
        scr = self.gui.screen()
        if scr is not None:
            if any(k in scr.cls for k in ("ChatScreen", "PauseScreen", "Inventory")):
                self.user(f"{scr.cls} open")
            raise Interrupt(f"a menu opened while mining: {scr.title or scr.cls}")
        try:
            pos = tuple(m.player().position)
            rot = tuple(m.player_orientation())
        except Exception:
            return
        if self.expect is not None:
            off = max(ang_diff(rot[0], self.expect[0]), abs(rot[1] - self.expect[1]))
            if off > WATCH_LOOK:
                if now - self.user_at < USER_RECENT:
                    raise UserActive()
                raise Interrupt(f"camera moved {off:.0f} degrees by someone else")
        if self.last_pos is not None and math.dist(pos, self.last_pos) > WATCH_MOVE:
            raise Interrupt(f"moved {math.dist(pos, self.last_pos):.1f} blocks at once (teleport/knockback)")
        if self.start_pos is not None and math.dist(pos, self.start_pos) > LEAVE:
            raise Interrupt(f"{math.dist(pos, self.start_pos):.1f} blocks from where it started mining")
        self.last_pos = pos
        if self.slot is not None and now - self.last_slot_check > 1.0:
            self.last_slot_check = now
            sel = selected_slot()
            if sel is not None and sel != self.slot:
                raise Interrupt(f"held hotbar slot changed {self.slot} -> {sel}")

    def sleep(self, secs):
        end = time.time() + secs
        while True:
            self.pump()
            self.check()
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def sleep_plain(self, secs):
        end = time.time() + secs
        while time.time() < end:
            self.pump()
            time.sleep(0.02)

    def wait_until_quiet(self):
        self.attack(False)
        release_all()
        say(f"§7You're using the game; mining paused. It carries on {USER_QUIET:.0f}s after you stop.")
        self.mouse = None
        while time.time() - self.user_at < USER_QUIET:
            try:
                self.pump()
            except UserActive:
                pass
            mp = self.gui.mouse_pos()
            if mp not in (None, "away"):
                if self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE:
                    self.user_at = time.time()
                self.mouse = mp
            if self.gui.screen() is not None:
                self.user_at = time.time()
            time.sleep(0.2)
        self.expect = None
        self.last_pos = None
        self.mouse = None
        self.start_pos = tuple(m.player().position)      # you may have stepped: mine from where you are now
        self.slot = selected_slot()
        say("§7Carrying on.")

    # ---------------- actions
    def attack(self, on):
        if on != self.attacking:
            m.player_press_attack(on)
            self.attacking = on

    def look(self, yaw, pitch, pace):
        if self.expect is not None:                      # turned by someone since we last set it?
            rot = m.player_orientation()
            off = max(ang_diff(rot[0], self.expect[0]), abs(rot[1] - self.expect[1]))
            if off > WATCH_LOOK:
                if time.time() - self.user_at < USER_RECENT:
                    raise UserActive()
                raise Interrupt(f"camera moved {off:.0f} degrees by someone else")
        try:
            curve_turn(yaw, max(-89.5, min(89.5, pitch)), self.sleep_plain, pace=pace, watch=True)
        except bzauto.TurnDisturbed as e:                # moved mid-turn: you (pause) or someone else (alarm)
            self.expect = None
            mp = self.gui.mouse_pos()
            if mp not in (None, "away") and self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE:
                self.user("mouse moved during a turn")
            if time.time() - self.user_at < USER_RECENT:
                raise UserActive()
            raise Interrupt(str(e))
        self.expect = tuple(m.player_orientation())

    def boosted(self):
        return time.time() < self.boost_until

    def maybe_ability(self):
        """Right click for Mining Speed Boost when it's ready (or unknown at the start)."""
        if self.ability == "off":
            return
        now = time.time()
        if self.ability == "pressed":                    # waiting for chat to say it was used / on cooldown
            if now - self.ability_pressed < 2.5:
                return
            self.ability_misses += 1                     # no answer
            if self.ability_misses >= 3:
                self.ability = "off"
                say("§eNo chat answer to the pickaxe ability (3 tries): not using it this run. "
                    "Pick one in your HOTM tree, or turn its chat messages on.")
                return
            self.ability, self.ability_at = "cooldown", now + 30
            return
        if self.ability == "cooldown":
            if now < self.ability_at:
                return
            self.ability = "ready"
        m.player_press_use(True)                         # ready / unknown: right click
        self.sleep_plain(human(0.05, 0.12))
        m.player_press_use(False)
        self.ability, self.ability_pressed = "pressed", now
        log("pickaxe ability: right click")

    def est_secs(self, name):
        spd = self.speed * (BOOST_MULT if self.boosted() else 1.0)
        return break_ticks(strength_of(name), spd) * 0.05

    def learn(self, name, secs):
        if self.boosted():
            return
        est = speed_from(strength_of(name), secs)
        if est is None:
            return
        self.estimates = (self.estimates + [est])[-LEARN_KEEP:]
        self.samples += 1
        if len(self.estimates) >= 3:
            new = median(self.estimates)
            if abs(new - self.speed) / self.speed > 0.08:
                log(f"Mining Speed ~{new:.0f} (was {self.speed:.0f}, {len(self.estimates)} breaks)")
            self.speed = new
            self.speed_src = "learned"

    def timeout_for(self, name):
        est = self.est_secs(name)
        if len(self.estimates) < 3 and self.speed_src not in ("given", "learned"):
            return max(4.0, est * 3 + 1.5)               # not sure of the speed yet: generous
        return max(1.2, est * 1.8 + 0.8)

    # ---------------- one block
    def mine_one(self, c):
        """Turn to c, check the crosshair, hold attack until it breaks. True = broken."""
        eye = eye_pos()
        yaw, pitch = angles_to(eye, c["point"])
        self.look(yaw, pitch, self.rng.uniform(*PACE))
        # the crosshair has to land on it (a block that only looked visible, or a mob in the way)
        t_end = time.time() + AIM_CHECK
        while targeted_pos() != c["pos"]:
            if time.time() > t_end:
                alt = [p for p in c["points"] if p != c["point"]]
                if alt and not c.get("retried"):
                    c["retried"] = True
                    c["point"] = self.rng.choice(alt)
                    return self.mine_one(c)
                log(f"can't aim at {c['name']} {c['pos']} (crosshair on {targeted_pos()})")
                self.skip[c["pos"]] = time.time() + SKIP_SECS
                return False
            self.sleep(0.03)
        self.maybe_ability()
        self.attack(True)
        t0 = time.time()
        limit = self.timeout_for(c["name"])
        while True:
            self.pump()
            self.check()
            on_it = targeted_pos() == c["pos"]
            if block_at(c["pos"]) != c["name"]:          # (read after the crosshair: a gem turning to air moves it)
                secs = time.time() - t0
                self.learn(c["name"], secs)
                self.ok[c["kind"]] = self.ok.get(c["kind"], 0) + 1
                self.fails.pop(c["kind"], None)
                log(f"broke {c['name']} {c['pos']} in {secs:.2f}s (est {self.est_secs(c['name']):.2f}s, "
                    f"turn {c['turn']:.0f} deg){' boost' if self.boosted() else ''}")
                return True
            if not on_it:
                log(f"crosshair left {c['name']} {c['pos']} while mining")
                self.skip[c["pos"]] = time.time() + 2.0
                return False
            if time.time() - t0 > limit:
                self.skip[c["pos"]] = time.time() + SKIP_SECS
                n = self.fails[c["kind"]] = self.fails.get(c["kind"], 0) + 1
                log(f"{c['name']} {c['pos']} didn't break in {limit:.1f}s ({n} in a row)")
                if n >= 3 and not self.ok.get(c["kind"]) and c["kind"] in self.targets:
                    self.targets.pop(c["kind"])
                    self.dropped.add(c["kind"])
                    say(f"§e{c['kind']} won't break with this tool (3 tries): skipping it. "
                        f"Too little breaking power?")
                return False
            time.sleep(0.03)

    # ---------------- the loop
    def run(self):
        self.start_pos = tuple(m.player().position)
        self.slot = selected_slot()
        idle_since = None
        while True:
            try:
                self.pump()
                self.check()
                now = time.time()
                if self.minutes and now - self.t0 > self.minutes * 60:
                    say(f"§a{self.minutes:g} minutes done.")
                    return
                if self.next_break and now > self.next_break:
                    self.take_break()
                    continue
                if not self.targets:
                    say("§cNothing left that this tool can break. Stopping.")
                    return
                self.skip = {p: u for p, u in self.skip.items() if u > now}
                avoid = set(self.skip) | under_feet(tuple(m.player().position))
                cands = candidates(scan_grid(), eye_pos(), tuple(m.player_orientation()), self.targets,
                                   self.speed, avoid, boost=self.boosted())
                c = pick(cands, self.rng)
                if c is None:
                    if idle_since is None:
                        idle_since = now
                        log("nothing in reach: waiting for respawns")
                    if now - idle_since > 1.0:
                        self.attack(False)
                    if now - idle_since > NO_BLOCKS_STOP:
                        say(f"§eNothing to mine in reach for {NO_BLOCKS_STOP:.0f}s. Move to a fresh spot and run it again.")
                        return
                    self.sleep(human(0.3, 0.9))
                    continue
                if idle_since is not None:
                    self.attack(False)                    # a person lets go while waiting, then clicks again
                    self.sleep(human(0.15, 0.5))
                idle_since = None
                t0 = time.time()
                broke = self.mine_one(c)
                self.mine_secs += time.time() - t0
                if broke:
                    if self.rng.random() < HESITATE:
                        self.attack(False)
                        self.sleep(human(*HESITATE_SECS))
                    else:
                        self.sleep(human(*REACT))
            except UserActive:
                self.wait_until_quiet()
                idle_since = None

    def take_break(self):
        mins = self.rng.uniform(*BREAK_LENGTH_MIN)
        self.attack(False)
        say(f"§7Short break: {mins:.0f} min.")
        self.sleep(mins * 60)
        self.next_break = time.time() + self.rng.uniform(*BREAK_EVERY_MIN) * 60
        self.expect = tuple(m.player_orientation())
        say("§7Back to mining.")

    def summary(self):
        secs = max(1.0, time.time() - self.t0)
        total = sum(self.ok.values())
        parts = ", ".join(f"{n} {k}" for k, n in sorted(self.ok.items(), key=lambda kv: -kv[1])) or "nothing"
        say(f"§fMined {parts} in {secs / 60:.1f} min ({total / secs * 60:.1f}/min). "
            f"Mining Speed ~{self.speed:.0f} ({self.speed_src}).")
        if self.samples:
            self.learned["speed"] = round(self.speed)
            self.learned["speed_at"] = time.strftime("%Y-%m-%d %H:%M")
            save_learned(self.learned)


# ============================================================ commands

def cmd_here(args):
    low = [a.lower() for a in args]
    speed = minutes = None
    words = []
    i = 0
    while i < len(low):
        if low[i] in ("speed", "minutes") and i + 1 < len(low):
            try:
                v = float(low[i + 1].replace(",", ""))
            except ValueError:
                v = None
            if low[i] == "speed":
                speed = v
            else:
                minutes = v
            i += 2
            continue
        words.append(low[i])
        i += 1
    targets = targets_from(words)
    if not take_lock():
        m.echo(f"{TAG} §c\\mine is already running. Stop it first (END, or §f\\killjob -1§c).")
        return
    gui = bzgui.Gui()
    interrupted = None
    miner = None
    try:
        with EventQueue() as events:
            events.register_key_listener()
            events.register_mouse_listener()
            events.register_chat_listener()
            miner = Miner(gui, events, targets, speed, minutes)
            say(f"§aMining {', '.join(sorted(targets))} (Mining Speed {miner.speed:.0f}, {miner.speed_src})"
                + (f" for {minutes:g} min" if minutes else "") + ". END stops.")
            try:
                miner.run()
            except Interrupt as e:
                interrupted = e.reason
            except Stop:
                pass
            except Exception:
                log(traceback.format_exc())
                say("§cError, see mining/mine.log")
            finally:
                release_all()
                if miner is not None:
                    miner.summary()
                say("stopped.")
    finally:
        release_all()
        drop_lock()
    if interrupted:
        log(f"ALERT {interrupted}")
        bzauto.alarm(gui, interrupted)


def cmd_comms():
    lines = tab_lines()
    log("TAB\n" + "\n".join(bzgui.clean(l) for l in lines))
    comms = find_commissions(lines)
    if not comms:
        say("§eNo commissions in the tab list. They only show in the Dwarven Mines (§f/warp mines§e), with the "
            "Commissions widget on (/tab). Tab list written to mining/mine.log.")
        return
    for c in comms:
        what = comm_targets(c["name"])
        tag = "§aDONE" if c["done"] else f"§f{c['progress'] * 100:.0f}%"
        say(f"  §e{c['name']}§7: {tag}§7  " + (f"-> mines {', '.join(sorted(what))}" if what else "(not a mining one)"))
    best = pick_commission(comms)
    say(f"Would do: §b{best['name']}" + (" (claim it)" if best["done"] else ""))
    spd = parse_mining_speed(lines)
    if spd:
        say(f"Mining Speed in the tab list: {spd:.0f}")


def cmd_probe(args):
    targets = targets_from(args)
    grid = scan_grid()
    eye = eye_pos()
    rot = tuple(m.player_orientation())
    learned = load_learned()
    speed = learned.get("speed") or parse_mining_speed(tab_lines()) or DEFAULT_SPEED
    cands = candidates(grid, eye, rot, targets, speed, under_feet(tuple(m.player().position)))
    seen = {}
    hidden = 0
    r = int(math.ceil(REACH)) + 1
    ex, ey, ez = (math.floor(eye[0]), math.floor(eye[1]), math.floor(eye[2]))
    colours = {}
    for x in range(ex - r, ex + r + 1):
        for y in range(ey - r, ey + r + 1):
            for z in range(ez - r, ez + r + 1):
                n = grid.get(x, y, z)
                if n and ("stained_glass" in n or n in BLOCKS):
                    colours[n] = colours.get(n, 0) + 1
                if n and targets.get(kind_of(n)) and math.dist(eye, (x + .5, y + .5, z + .5)) <= REACH + 0.9:
                    seen[n] = seen.get(n, 0) + 1
    hidden = sum(seen.values()) - len(cands)
    log(f"PROBE eye={tuple(round(v, 2) for v in eye)} rot={rot} speed={speed} targets={targets}")
    for c in cands:
        log(f"  {c['name']:<28} {c['pos']} dist {c['dist']:.2f} turn {c['turn']:5.1f} break {c['secs']:.2f}s "
            f"score {c['score']:.3f}")
    say(f"In reach: {sum(seen.values())} target blocks, {len(cands)} visible, {hidden} hidden behind others. "
        f"Mining Speed used: {speed:.0f}.")
    if colours:
        say("§7Mining blocks around you: " + ", ".join(f"{k} x{v}" for k, v in sorted(colours.items(), key=lambda kv: -kv[1])))
    for c in cands[:5]:
        say(f"  §e{c['name']}§7 {c['pos']}: {c['secs']:.2f}s to break, turn {c['turn']:.0f} deg")


def cmd_status():
    d = load_learned()
    say(f"Learned Mining Speed: {d.get('speed', 'none yet')}" + (f" ({d['speed_at']})" if d.get("speed_at") else ""))
    for name, (kind, s) in sorted(BLOCKS.items(), key=lambda kv: kv[1][1]):
        if name.endswith("_pane"):
            continue
        if d.get("speed"):
            say(f"  §7{kind:<14} {name:<26} {break_ticks(s, d['speed']) * 0.05:.2f}s")


def main(args):
    cmd = args[0].lower() if args else "help"
    rest = args[1:]
    if cmd == "here":
        cmd_here(rest)
    elif cmd == "comms":
        cmd_comms()
    elif cmd == "probe":
        cmd_probe(rest)
    elif cmd == "status":
        cmd_status()
    else:
        m.echo(f"{TAG} §fCommands: §e\\mine here [mithril|titanium|gems|<gem>] [speed N] [minutes M]§7, "
               f"§e\\mine comms§7, §e\\mine probe [what]§7, §e\\mine status")


if __name__ == "__main__":
    main(sys.argv[1:])
