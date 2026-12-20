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
              amethyst jasper opal onyx aquamarine citrine peridot | glacite umber tungsten tunnel (Glacite
              Tunnels) | ores (Dwarven ore blocks) | any block id (e.g. gold_block)
        speed N: your Mining Speed, if it can't read it (it also learns it from how long blocks take)
        minutes M: stop after this long
  \\mine comm [hours H]  the commission macro (V5's, ported): reads your commissions from the tab list, walks to the
        cheapest mining area that has no other player near its vein, mines until the commission is done, then
        claims it (Royal Pigeon in your hotbar, else the nearest Emissary) and picks the next. Not in the Dwarven
        Mines = /warpforge; every vein taken = another lobby. Slayer commissions are skipped (no fighting yet).
  \\mine comms     your commissions as the tab list shows them, and which one the commission macro would pick
  \\mine probe     what it sees around you: target blocks in reach, visible or not, break-time estimates (-> mine.log)
  \\mine path X Y Z   walk to X Y Z (the block you'd stand on), to test the pathfinder
  \\mine status    learned Mining Speed and break times
Stop: press END (or \\killjob <id>). Pressing a key or moving the mouse pauses it; it carries on 5 s after you stop.
A camera turn, teleport, menu or hotbar change it didn't make stops it with an alarm (macro checks), and so does a
player standing inside you, a push that wasn't a hit, or a teleport to 0,0,0 (V5's failsafes).

From V5 (github.com/V5-Client/V5, GPL-3, PROGRESS.md 2026-12-19 night): the commission data (areas, vein waypoints,
Emissaries), Glacite block strengths, Jasper = pink glass, the 3.5x boost at Core of the Mountain 2+, the tab-list
"Pickaxe Ability" widget, "tick glide" (move to the next block once its ticks are up instead of waiting for the
break to come back from the server), and the failsafes above. Kept from ours: the time-based block scorer, learning
your Mining Speed from breaks (now with your ping taken out), curved turns snapped to mouse counts.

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
import pathing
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
BOOST_MULT = 3.0               # Mining Speed Boost: +200%; V5: x3.5 with Core of the Mountain 2+. Learned from
                               # boosted breaks (median), so this is only the starting guess
ABILITY_COOLDOWN = 120.0       # until the chat / tab list says otherwise

# Tick glide (V5 MiningBot TICKGLIDE, on by default there): once the block's ticks are up, turn to the next one
# instead of waiting for the break to come back from the server (that wait is a whole ping). The server breaks
# the block before our "stopped digging" reaches it, so nothing is lost. Only once your speed is known.
GLIDE = True
GLIDE_LAG = 0.05               # seconds after the expected break (1 tick of slack; V5 adds 20 - TPS ticks)
GLIDE_CONFIRM = 1.2            # seconds (+ ping) for a glided block to show as broken, else it's a miss
GLIDE_MISSES = 3               # this many misses in the last 10 glides = glide off for the run
PING_EVERY = 5.0               # seconds between reads of your ping (tab list latency)

# Safety (it never moves, so any of these was someone else)
WATCH_LOOK = 6.0               # degrees the camera turned that it didn't turn
WATCH_MOVE = 2.5               # blocks moved within one check (~0.1 s) = teleported/knocked
WALK_MAX_SPEED = 25.0          # walking (\mine comm / path): blocks/s allowed on top (SkyBlock Speed 400+ sprints ~20)
AOTV = True                    # walking: use an Aspect of the Void / End from the hotbar on long straight stretches
BARITONE = True                # walking: let Baritone plan routes when it's installed (it never moves you), else our A*
AOTV_NAMES = ("Aspect of the Void", "Aspect of the End")
AOTV_PITCH = (-6.0, -1.5)      # look this far UP while teleporting (level or down runs into the floor)
LEAVE = 5.0                    # blocks from where it started = pushed away: stop
DRIFT = 1.2                    # V5 VelocityFailsafe: pushed this far while standing still, with no hit = alarm
HURT_GRACE = 1.5               # seconds after you were hit in which a push is the hit's knockback
PLAYER_NEAR = 3.0              # V5 PlayerGriefFailsafe: another player this close: warn (inside you: alarm)
INSIDE_SECS = 3.0              # ...inside you for this long (warp spawns stack players for a moment: not an alarm)
MOUSE_MIN_MOVE = 4.0           # GUI pixels: the cursor moved = your hand on the mouse (pause, not alarm)
USER_QUIET = 5.0               # seconds of no input from you before it carries on
USER_RECENT = 3.0              # the camera moving this soon after your own input was you: pause, not an alarm
TP_GRACE = 10.0                # seconds after our own /warp or a "Sending to server" line in which a teleport is fine

# Commission macro (\mine comm), from V5 CommissionMacro / CommissionData
AVOID_RADIUS = 10.0            # a vein with another player (or a Crystal Sentry) this close counts as taken
SPOT_IDLE = 20.0               # nothing to mine at a vein for this long = walk to the next vein of the area
PATH_FAILS_HOP = 3             # this many failed walks in a row = change lobby (/hub, then /warpforge)
CLAIM_REACH = 3.0              # blocks from an Emissary to talk to it
COMM_HOURS = None              # stop after this long (\mine comm hours 2)

# Trading while mining (\mine here ... max / \mine comm max): \bzauto max's Bazaar + AH split, one cycle every few minutes
TRADE_EVERY_MIN = (4, 8)       # minutes of mining between trader cycles
SELL_MINED = True              # hand the ore you mine (inventory) to the trader to sell
SELL_WORDS = ("MITHRIL", "TITANIUM", "GEM", "GLACITE", "COBBLESTONE", "HARD_STONE", "STARFALL", "TREASURITE",
              "SULPHUR", "UMBER", "TUNGSTEN", "SAND", "GOLD", "IRON", "COAL", "DIAMOND", "EMERALD", "REDSTONE",
              "LAPIS", "QUARTZ", "OBSIDIAN", "ICE", "NETHERRACK", "END_STONE")
# ----------------------------------------------------------------------------

# Block id (no "minecraft:") -> (kind, strength). Mithril/titanium as they look in the Dwarven Mines.
# Gem colours (V5 MiningUtils BLOCK_HARDNESS_DATA, which a maintained 26.x client uses): Ruby red, Amber orange,
# Topaz yellow, Sapphire light blue, Jade lime, Amethyst purple, Jasper PINK (we had magenta), Opal white, Onyx black,
# Aquamarine blue, Citrine brown, Peridot green. (VeinForge had orange/yellow swapped; V5 agrees with us there.)
GEM_COLOURS = {"ruby": "red", "amber": "orange", "topaz": "yellow", "sapphire": "light_blue", "jade": "lime",
               "amethyst": "purple", "jasper": "pink", "opal": "white", "onyx": "black", "aquamarine": "blue",
               "citrine": "brown", "peridot": "green"}
GEM_STRENGTH = {"ruby": 2300, "amber": 3000, "sapphire": 3000, "jade": 3000, "amethyst": 3000, "opal": 3000,
                "topaz": 3800, "jasper": 4800, "onyx": 5200, "aquamarine": 5200, "citrine": 5200, "peridot": 5200}
BLOCKS = {
    "gray_wool": ("gray_mithril", 500), "cyan_terracotta": ("gray_mithril", 500),
    "prismarine": ("green_mithril", 800), "prismarine_bricks": ("green_mithril", 800),
    "dark_prismarine": ("green_mithril", 800),
    "light_blue_wool": ("blue_mithril", 1500),
    "polished_diorite": ("titanium", 2000),
    # Glacite Tunnels (V5)
    "packed_ice": ("glacite", 6000),
    "clay": ("tungsten", 5600), "infested_cobblestone": ("tungsten", 5600),
    "terracotta": ("umber", 5600), "brown_terracotta": ("umber", 5600), "smooth_red_sandstone": ("umber", 5600),
}
for _gem, _col in GEM_COLOURS.items():
    BLOCKS[f"{_col}_stained_glass"] = (_gem, GEM_STRENGTH[_gem])
    BLOCKS[f"{_col}_stained_glass_pane"] = (_gem, GEM_STRENGTH[_gem])
ORE_BLOCKS = ("coal_block", "quartz_block", "iron_block", "redstone_block", "gold_block", "diamond_block",
              "emerald_block", "lapis_block")
OTHER_STRENGTH = {"stone": 50, "obsidian": 500, "nether_quartz_ore": 600, "sponge": 500}
OTHER_STRENGTH.update({b: 600 for b in ORE_BLOCKS})

# What to mine: kind -> value (relative: how much one block of it is worth to you).
PRESETS = {
    "mithril": {"gray_mithril": 1.0, "green_mithril": 1.0, "blue_mithril": 1.0, "titanium": 3.0},
    "titanium": {"titanium": 10.0, "gray_mithril": 0.3, "green_mithril": 0.3, "blue_mithril": 0.3},
    "gems": {g: 1.0 for g in GEM_COLOURS},
    "glacite": {"glacite": 1.0},
    "umber": {"umber": 1.0},
    "tungsten": {"tungsten": 1.0},
    "tunnel": {"glacite": 1.0, "umber": 1.0, "tungsten": 1.0, "aquamarine": 1.0, "onyx": 1.0, "citrine": 1.0,
               "peridot": 1.0},
    "ores": {b: 1.0 for b in ORE_BLOCKS},
}

# ---- V5 CommissionData.js (coordinates = the block you stand ON; pathing.from_floor makes them feet positions)
EMISSARIES = [                 # the King first (always unlocked); the rest need the Emissaries unlocked
    (129, 194, 194), (42, 134, 22), (171, 149, 31), (-73, 152, -11), (-133, 173, -51), (-38, 199, -132), (58, 197, -9),
]
COMMISSION_DATA = [
    {"names": ("Royal Mines Titanium", "Royal Mines Mithril"), "type": "MINING", "cost": 5,
     "waypoints": [(141, 151, 24), (173, 149, 70), (166, 148, 90)]},
    {"names": ("Cliffside Veins Mithril", "Cliffside Veins Titanium"), "type": "MINING", "cost": 10,
     "waypoints": [(46, 134, 11), (25, 128, 27), (10, 127, 37)]},
    {"names": ("Upper Mines Titanium", "Upper Mines Mithril"), "type": "MINING", "cost": 15,
     "waypoints": [(-113, 166, -75), (-125, 170, -76), (-78, 187, -74)]},
    {"names": ("Rampart's Quarry Titanium", "Rampart's Quarry Mithril"), "type": "MINING", "cost": 15,
     "waypoints": [(-87, 146, -14), (-118, 149, -31), (-116, 149, -25)]},
    {"names": ("Lava Springs Mithril", "Lava Springs Titanium"), "type": "MINING", "cost": 20,
     "waypoints": [(50, 197, -26), (42, 197, -20)]},
    {"names": ("Titanium Miner", "Mithril Miner"), "type": "MINING", "cost": 12, "all_mining": True,
     "waypoints": []},
    {"names": ("Goblin Slayer",), "type": "SLAYER", "cost": 30, "waypoints": [(-130, 145, 147)]},
    {"names": ("Glacite Walker Slayer", "Mines Slayer"), "type": "SLAYER", "cost": 25, "waypoints": [(0, 127, 157)]},
    {"names": ("Treasure Hoarder Puncher",), "type": "SLAYER", "cost": 25, "waypoints": [(-117, 204, -56)]},
]
# Pickonimbus etc. are a pickaxe; a Drill/Gauntlet needs fuel (V5 TOOL_PRIORITY_LIST)
TOOL_WORDS = ("Gauntlet", "Drill", "Pickonimbus", "Pickaxe")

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

def loaded_area(cx0, cz0, n):
  mc = Minecraft.getInstance()
  if mc.level is None:
    return ""
  src = mc.level.getChunkSource()
  out = ""
  for i in range(n):
    for j in range(n):
      if src.hasChunk(cx0 + i, cz0 + j):
        out = out + "1"
      else:
        out = out + "0"
  return out

def ping():
    mc = Minecraft.getInstance()
    conn = mc.getConnection()
    if conn is None or mc.player is None:
        return -1
    info = conn.getPlayerInfo(mc.player.getUUID())
    if info is None:
        return -1
    return info.getLatency()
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


def comm_data(name):
    """V5's data for a commission (area, cost, vein waypoints), or None (not one it knows). "Mithril Miner" /
    "Titanium Miner" can be done anywhere: every mining area's waypoints (V5 useAllMiningWaypoints)."""
    d = next((d for d in COMMISSION_DATA if name in d["names"]), None)
    if d is None:
        return None
    d = dict(d)
    if d.get("all_mining"):
        d["waypoints"] = [w for x in COMMISSION_DATA if x["type"] == "MINING" and not x.get("all_mining")
                          for w in x["waypoints"]]
    return d


def pick_commission(comms):
    """The commission to work on (V5 CommissionMacro): a finished one first (go claim), else the cheapest known
    mining one by V5's area cost (Royal Mines 5 < Cliffside 10 < Mithril/Titanium Miner 12 < Upper Mines,
    Rampart's 15 < Lava Springs 20), more progress first on a tie. Unknown names fall back to VeinForge's score."""
    if not comms:
        return None
    if any(c["done"] for c in comms):
        return next(c for c in comms if c["done"])

    def key(c):
        d = comm_data(c["name"])
        cost = d["cost"] if d else comm_score(c["name"]) + 50
        return (cost, -c["progress"])
    return min(comms, key=key)


def comm_targets(name):
    """What \\mine here mines for a commission (None: not a mining commission). Titanium appears where mithril
    is mined, so a Titanium commission still mines mithril (cheaply valued); a Mithril one values titanium low
    (it doesn't count), like V5's prioritizeTitanium switch."""
    low = name.lower()
    if "titanium" in low:
        return dict(PRESETS["titanium"])
    if "mithril" in low:
        return {"gray_mithril": 1.0, "green_mithril": 1.0, "blue_mithril": 1.0, "titanium": 0.6}
    return None


def mining_tasks(comms, players=(), radius=AVOID_RADIUS):
    """V5 handleChoosing: the unfinished mining commissions we know, cheapest first, each with the waypoints that
    have no player within radius. [(commission, data, safe waypoints)]; tasks with no safe waypoint are left out."""
    out = []
    for c in comms:
        if c["done"]:
            continue
        d = comm_data(c["name"])
        if d is None or d["type"] != "MINING":
            continue
        safe = [w for w in d["waypoints"] if all(math.dist(p, (w[0], w[1] + 1, w[2])) >= radius for p in players)]
        if safe:
            out.append((c, d, safe))
    out.sort(key=lambda t: (t[1]["cost"], -t[0]["progress"]))
    return out


def parse_area(lines):
    for raw in lines:
        t = bzgui.clean(raw).strip()
        if t.startswith("Area:"):
            return t.split(":", 1)[1].strip()
    return None


def parse_ability(lines):
    """V5 TabListUtils.getPickaxeAbilityStatus: the line after "Pickaxe Ability:" ("Mining Speed Boost:
    Available" or "...: 1m 23s"). -> "ready" / "cooldown" / None (no widget)."""
    for i, raw in enumerate(lines):
        t = bzgui.clean(raw).strip()
        if t.startswith("Pickaxe Ability") and i + 1 < len(lines):
            nxt = bzgui.clean(lines[i + 1]).strip()
            if not nxt:
                return None
            return "ready" if "available" in nxt.lower() else "cooldown"
    return None


def parse_cold(lines):
    """Glacite Mineshafts/Tunnels cold from the sidebar ("Cold: -12❄"), 0 if none."""
    for raw in lines:
        g = re.search(r"Cold:\s*-?(\d+)", bzgui.clean(raw))
        if g:
            return int(g.group(1))
    return 0


def cold_factor(cold, resistance=0):
    """V5 getSpeedWithColdPenalty: each point of cold over your resistance costs 0.5% Mining Speed."""
    pen = max(0, cold - resistance)
    return 1.0 - min(100.0, pen / 2.0) / 100.0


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


def _tab_script():
    if _TAB["fn"] is None:
        import java
        s = java.eval_pyjinn_script(_TAB_PYJ)
        _TAB["fn"], _TAB["ping"], _TAB["loaded"] = s.get("tab_lines"), s.get("ping"), s.get("loaded_area")
    return _TAB


def tab_lines():
    try:
        raw = str(_tab_script()["fn"]() or "")
        return sort_tab(raw.split("\n")) if raw else []
    except Exception as e:
        log(f"tab list unreadable: {e}")
        return []


_CHUNKS = {}                       # (cx, cz) -> (loaded?, read at)
HOSTILE_TYPES = {"zombie", "zombie_villager", "husk", "skeleton", "stray", "spider", "cave_spider", "creeper",
                 "silverfish", "endermite", "enderman", "slime", "magma_cube", "blaze", "witch", "vindicator",
                 "pillager", "wolf", "ghast", "wither_skeleton", "zombified_piglin", "drowned", "phantom"}


def chunk_loaded(cx, cz):
    """Is chunk (cx, cz) loaded in the client? Read 8x8 chunks at a time, kept 3 s. True if it can't tell."""
    now = time.time()
    v = _CHUNKS.get((cx, cz))
    if v is not None and now - v[1] < 3.0:
        return v[0]
    x0, z0 = (cx // 8) * 8, (cz // 8) * 8
    try:
        bits = str(_tab_script()["loaded"](x0, z0, 8) or "")
    except Exception:
        bits = ""
    if len(bits) != 64:
        return True
    for i in range(8):
        for j in range(8):
            _CHUNKS[(x0 + i, z0 + j)] = (bits[i * 8 + j] == "1", now)
    return _CHUNKS[(cx, cz)][0]


def hostile_mobs(radius=40.0):
    """Where hostile mobs are: SkyBlock mobs by their name tag (an armour stand showing health, e.g.
    "[Lv10] Goblin 250/250\u2764"), plus vanilla hostile types. Positions roughly at the mob's feet."""
    out = []
    try:
        for e in m.entities(max_distance=radius):
            t = str(getattr(e, "type", "") or "").split(":")[-1]
            if t == "armor_stand":
                if "\u2764" in bzgui.clean(str(getattr(e, "name", "") or "")):
                    x, y, z = e.position
                    out.append((x, y - 2.0, z))           # the tag floats above the mob
            elif t in HOSTILE_TYPES:
                out.append(tuple(e.position))
    except Exception:
        pass
    return out


def read_ping():
    """Your latency in seconds (the tab list's figure), or None."""
    try:
        v = float(str(_tab_script()["ping"]()))
        return v / 1000.0 if v >= 0 else None
    except Exception:
        return None


def other_players():
    """[(name, (x, y, z), uuid)] of real players near you (Hypixel's NPCs are version-2 UUIDs; V5 skips them)."""
    me = m.player_name() if hasattr(m, "player_name") else ""
    out = []
    try:
        for p in m.players(max_distance=40):
            uid = str(getattr(p, "uuid", "") or "")
            if getattr(p, "local", False) or p.name == me:
                continue
            if len(uid) >= 15 and uid[14] == "2":            # version nibble: xxxxxxxx-xxxx-Vxxx-...
                continue
            out.append((bzgui.clean(p.name), tuple(p.position), uid))
    except Exception:
        pass
    return out


def hotbar_find(gui, *words):
    """Hotbar index (0-8) of the first item whose name has any of the words, or None."""
    try:
        for sl in gui.inventory():
            if sl.index <= 8 and any(w.lower() in bzgui.clean(sl.name).lower() for w in words):
                return sl.index
    except Exception:
        pass
    return None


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
    def __init__(self, gui, events, targets, speed=None, minutes=None, rng=random, stop_when=None, idle_stop=None):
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
        self.boost_mult = float(self.learned.get("boost_mult") or BOOST_MULT)
        self.trader = None                  # a bzauto.Trader when run with "max"
        self.sniper = None
        self.next_trade = None
        self.sold_value = 0.0
        self.boost_est = []                 # boost multiplier estimates from boosted breaks
        self.estimates = []                 # Mining Speed estimates from observed breaks
        self.samples = 0
        self.minutes = minutes
        self.stop_when = stop_when          # callable -> reason (str) to stop mining here, or None
        self.idle_stop = NO_BLOCKS_STOP if idle_stop is None else idle_stop
        self.me = m.player_name() if hasattr(m, "player_name") else ""
        try:
            self.my_uuid = str(m.player().uuid)
        except Exception:
            self.my_uuid = ""
        self.start_pos = None
        self.slot = None
        self.expect = None                  # the rotation it last set
        self.last_pos = None
        self.last_pos_t = 0.0
        self.mouse = None
        self.user_at = 0.0
        self.last_check = 0.0
        self.last_slot_check = 0.0
        self.last_player_check = 0.0
        self.near_said = set()
        self.hurt_at = 0.0                  # the last time something hit you (DAMAGE event)
        self.tp_ok_until = 0.0              # a teleport before this is ours (/warp) or a server hop
        self.inside_since = {}              # player name -> when they first stood inside you
        self.travelling = False             # walking (\mine comm): moving is expected
        self.skip = {}                      # pos -> until
        self.fails = {}                     # kind -> breaks that timed out with no success
        self.ok = {}                        # kind -> blocks broken
        self.dropped = set()
        self.attacking = False
        self.changed = {}                   # pos -> time a block-update event said it changed
        # tick glide
        self.ping = 0.0
        self.ping_at = 0.0
        self.glide = GLIDE
        self.glided = {}                    # pos -> (name, kind, t_start, t_glide)
        self.glide_log = []                 # last results: True = confirmed, False = miss
        # pickaxe ability
        self.ability = "unknown" if ABILITY else "off"
        self.ability_at = 0.0               # ready again after this
        self.boost_until = 0.0
        self.ability_pressed = 0.0
        self.ability_misses = 0
        self.tab_ability_at = 0.0
        self.tab_ability = None
        self.cold = 0
        self.cold_at = 0.0
        self.events_seen = {}               # chat events by name -> time (V5 SkyblockEvents)
        # totals
        self.t0 = time.time()
        self.mine_secs = 0.0
        self.next_break = self.t0 + self.rng.uniform(*BREAK_EVERY_MIN) * 60 if BREAK_EVERY_MIN else None

    # ---------------- events, safety
    def pump(self):
        try:
            while True:
                ev = self.events.get(block=False)
                et = getattr(ev, "type", None)
                if et == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
                if (et == EventType.KEY and ev.action == 1) or et == EventType.MOUSE:
                    self.user("key" if et == EventType.KEY else "mouse button")
                if et == EventType.CHAT:
                    self.on_chat(bzgui.clean(ev.message))
                elif et == "block_update":
                    self.on_block(ev)
                elif et == "damage":
                    if self.my_uuid and str(getattr(ev, "entity_uuid", "")) == self.my_uuid:
                        self.hurt_at = time.time()
        except queue.Empty:
            pass
        if self.gui.key_down(STOP_KEY):
            raise Stop()

    def on_block(self, ev):
        """V5 watches block-update packets to know a block broke the moment the server says so; Minescript's
        block_update event is the same packet. Only blocks near you are kept."""
        try:
            p = tuple(int(v) for v in ev.position)
        except Exception:
            return
        if self.last_pos is not None and math.dist(p, self.last_pos) > 8:
            return
        now = time.time()
        self.changed[p] = now
        if len(self.changed) > 200:
            self.changed = {k: t for k, t in self.changed.items() if now - t < 10}

    def note(self, name):
        self.events_seen[name] = time.time()

    def seen(self, name, within=5.0):
        t = self.events_seen.get(name)
        return t is not None and time.time() - t < within

    def on_chat(self, text):
        if "[mine]" in text:
            return
        low = text.lower()
        system = ":" not in text                         # a player's line has "name: message"
        if re.search(r"you used your .* pickaxe ability", low):
            self.ability = "cooldown"
            self.boost_until = time.time() + BOOST_SECS
            self.ability_at = time.time() + ABILITY_COOLDOWN
            self.ability_misses = 0
            log(f"ability used: {text}")
        elif re.search(r"is now available!?$", low) and system:
            self.ability = "ready"
            log(f"ability ready: {text}")
        elif ("cooldown for" in low and "pickaxe" in low) or low.startswith("this ability is on cooldown"):
            g = re.search(r"cooldown for\s+(\d+)\s*([sm])", low)
            secs = (int(g.group(1)) * (60 if g.group(2) == "m" else 1)) if g else 60
            self.ability = "cooldown"
            self.ability_at = time.time() + secs
            self.ability_misses = 0
        elif re.search(r"your .* has expired", low) and system:
            self.boost_until = 0.0
        # V5 SkyblockEvents: the chat lines a mining macro reacts to
        if system:
            if "commission complete" in low:
                self.note("commission")
                log(f"commission complete: {text}")
            if text.startswith("Inventory full?"):
                self.note("full")
            if "is empty! refuel it" in low or "too little fuel to keep mining" in low:
                self.note("fuel")
            if text.startswith("Oh no! Your"):
                self.note("tool broke")
            if text.startswith(" \u2620 You ") or text.startswith("\u2620 You "):
                self.note("death")
            if text.startswith("You were spawned in Limbo"):
                self.note("limbo")
            if "warping..." in low or bzauto._HOP_LINE.match(text):
                self.tp_ok_until = time.time() + TP_GRACE
            if "you haven't unlocked this fast travel destination" in low:
                self.note("warp locked")
            if "not enough mana" in low:
                self.note("mana")
        bzauto.note_server_chat(text)
        bzauto.Trader.check_chat(self, text)            # DMs, staff, your name + macro/AFK words -> alarm

    def user(self, what):
        self.user_at = time.time()
        log(f"user input ({what}): pausing")
        raise UserActive()

    def check(self):
        """Watchdog: camera turned, moved, menu opened, hotbar changed. It never does any of these itself (except
        moving while travelling). Plus V5's: a player inside you, a push with no hit, a teleport to 0,0,0."""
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
        tp_ok = now < self.tp_ok_until or bzauto.hop_pending() or bzauto.reboot_pending()
        loading = scr is not None and scr.kind != "container" and any(
            k in scr.cls for k in ("LevelLoading", "ReceivingLevel", "Connect", "Progress", "DownloadingTerrain",
                                   "GenericMessage"))
        if loading:
            self.tp_ok_until = max(self.tp_ok_until, now + 5)   # a server change / warp in progress
            self.last_pos = None
            return
        if scr is not None and not (tp_ok and scr.kind != "container"):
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
        limit = WATCH_MOVE
        if self.travelling and self.last_pos_t:
            limit += WALK_MAX_SPEED * max(0.0, now - self.last_pos_t)   # (a turn can take 0.4 s at 20 blocks/s)
        if self.last_pos is not None and math.dist(pos, self.last_pos) > limit and not tp_ok:
            if abs(pos[0]) < 1 and abs(pos[1]) < 1 and abs(pos[2]) < 1:
                raise Interrupt("teleported to 0,0,0: a null-position packet, a macro check. Don't react to it")
            raise Interrupt(f"moved {math.dist(pos, self.last_pos):.1f} blocks at once (teleport/knockback)")
        if self.start_pos is not None and not self.travelling and not tp_ok:
            d = math.dist(pos, self.start_pos)
            if d > LEAVE:
                raise Interrupt(f"{d:.1f} blocks from where it started mining")
            if d > DRIFT:
                explained = (now - self.hurt_at <= HURT_GRACE or now - self.user_at <= USER_QUIET
                             or any(math.dist(p, pos) < 1.6 for _, p, _ in other_players()))   # (players push you)
                if not explained:
                    raise Interrupt(f"pushed {d:.1f} blocks while standing still, and nothing hit you "
                                    f"(a velocity check)")
                self.start_pos = pos                 # knocked back by a hit / a player: mine from here now
        self.last_pos = pos
        self.last_pos_t = now
        if now - self.last_player_check > 1.0:
            self.last_player_check = now
            inside = set()
            for name, p, _ in other_players():
                d = math.dist(p, pos)
                if d < 0.5 and abs(p[1] - pos[1]) < 0.5 and not tp_ok and not self.travelling:
                    inside.add(name)
                    since = self.inside_since.setdefault(name, now)
                    if now - since >= INSIDE_SECS:
                        raise Interrupt(f"{name} stood inside you for {now - since:.0f}s (a macro check)")
                if d < PLAYER_NEAR and name not in self.near_said:
                    self.near_said.add(name)
                    say(f"§e{name} is {d:.1f} blocks from you.")
            self.inside_since = {k: v for k, v in self.inside_since.items() if k in inside}
        if self.slot is not None and now - self.last_slot_check > 1.0:
            self.last_slot_check = now
            sel = selected_slot()
            if sel is not None and sel != self.slot:
                raise Interrupt(f"held hotbar slot changed {self.slot} -> {sel}")

    def expect_teleport(self, secs=TP_GRACE):
        self.tp_ok_until = time.time() + secs
        self.last_pos = None
        self.start_pos = None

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

    def refresh_tab(self):
        """Every second: the Pickaxe Ability widget (V5) and the cold on the sidebar; every 5 s: your ping."""
        now = time.time()
        if now - self.tab_ability_at > 1.0:
            self.tab_ability_at = now
            self.tab_ability = parse_ability(tab_lines()) if ABILITY else None
        if now - self.cold_at > 2.0:
            self.cold_at = now
            try:
                self.cold = parse_cold(bzauto.scoreboard_lines())
            except Exception:
                self.cold = 0
        if now - self.ping_at > PING_EVERY:
            self.ping_at = now
            p = read_ping()
            if p is not None:
                self.ping = min(0.6, p)

    def maybe_ability(self):
        """Right click for the pickaxe ability when it's ready. The tab list's "Pickaxe Ability" widget says so
        directly (V5); without it, the chat lines drive it. Left click is let go a tick before (V5 does, so the
        right click isn't swallowed by the swing)."""
        if self.ability == "off":
            return
        now = time.time()
        if self.tab_ability is not None and self.ability not in ("pressed",):
            if self.tab_ability == "cooldown":
                self.ability = "cooldown"
                self.ability_at = max(self.ability_at, now + 2)
                return
            self.ability = "ready"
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
        was = self.attacking
        if was:
            self.attack(False)
            self.sleep_plain(human(0.05, 0.09))
        m.player_press_use(True)                         # ready / unknown: right click
        self.sleep_plain(human(0.05, 0.12))
        m.player_press_use(False)
        self.ability, self.ability_pressed = "pressed", now
        log("pickaxe ability: right click")

    def eff_speed(self):
        spd = self.speed * cold_factor(self.cold)
        return spd * (self.boost_mult if self.boosted() else 1.0)

    def est_secs(self, name):
        return break_ticks(strength_of(name), self.eff_speed()) * 0.05

    def learn(self, name, secs):
        """secs = from pressing attack to seeing the break; the server's part is secs - ping."""
        secs = max(0.05, secs - self.ping)
        if self.boosted():
            est = speed_from(strength_of(name), secs)
            if est is not None and self.speed > 0:
                self.boost_est = (self.boost_est + [est / (self.speed * cold_factor(self.cold))])[-8:]
                if len(self.boost_est) >= 3:
                    self.boost_mult = max(2.5, min(4.0, median(self.boost_est)))
            return
        est = speed_from(strength_of(name), secs)
        if est is None:
            return
        est /= cold_factor(self.cold)
        self.estimates = (self.estimates + [est])[-LEARN_KEEP:]
        self.samples += 1
        if len(self.estimates) >= 3:
            new = median(self.estimates)
            if abs(new - self.speed) / self.speed > 0.08:
                log(f"Mining Speed ~{new:.0f} (was {self.speed:.0f}, {len(self.estimates)} breaks, ping "
                    f"{self.ping * 1000:.0f} ms)")
            self.speed = new
            self.speed_src = "learned"

    def timeout_for(self, name):
        est = self.est_secs(name) + self.ping
        if len(self.estimates) < 3 and self.speed_src not in ("given", "learned"):
            return max(4.0, est * 3 + 1.5)               # not sure of the speed yet: generous
        return max(1.2, est * 1.8 + 0.8)

    def can_glide(self):
        if not self.glide or self.boosted():
            return False
        return self.speed_src == "given" or len(self.estimates) >= 5

    def broke(self, c, t0):
        """Did c break since t0? -> seconds it took, or None. A block-update event is exact; else read the block."""
        t = self.changed.get(c["pos"])
        if t is not None and t >= t0:
            if block_at(c["pos"]) != c["name"]:
                return t - t0
        if block_at(c["pos"]) != c["name"]:
            return time.time() - t0
        return None

    def confirm_glides(self):
        """Glided blocks: count the ones that broke; a block still there after GLIDE_CONFIRM was a miss (the
        speed estimate ran ahead: slow it down, and switch glide off after a few)."""
        now = time.time()
        for pos, (name, kind, t0, tg) in list(self.glided.items()):
            if block_at(pos) != name:
                del self.glided[pos]
                t = self.changed.get(pos)
                if t is not None and t >= t0:
                    self.learn(name, t - t0)
                self.ok[kind] = self.ok.get(kind, 0) + 1
                self.glide_log = (self.glide_log + [True])[-10:]
            elif now - tg > GLIDE_CONFIRM + self.ping:
                del self.glided[pos]
                self.skip.pop(pos, None)
                self.glide_log = (self.glide_log + [False])[-10:]
                self.speed *= 0.95
                log(f"glide miss on {name} {pos}: Mining Speed -> {self.speed:.0f}")
                if self.glide_log.count(False) >= GLIDE_MISSES:
                    self.glide = False
                    say("§7Tick glide off for this run (its timing kept missing; waiting for each break instead).")

    # ---------------- one block
    def mine_one(self, c):
        """Turn to c, check the crosshair, hold attack until it breaks. True = broken (or glided: counted once
        the break shows)."""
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
        self.refresh_tab()
        self.maybe_ability()
        self.attack(True)
        t0 = time.time()
        limit = self.timeout_for(c["name"])
        glide_at = self.est_secs(c["name"]) + GLIDE_LAG
        while True:
            self.pump()
            self.check()
            on_it = targeted_pos() == c["pos"]
            secs = self.broke(c, t0)                     # (read after the crosshair: a gem turning to air moves it)
            if secs is not None:
                self.learn(c["name"], secs)
                self.ok[c["kind"]] = self.ok.get(c["kind"], 0) + 1
                self.fails.pop(c["kind"], None)
                log(f"broke {c['name']} {c['pos']} in {secs:.2f}s (est {self.est_secs(c['name']):.2f}s + ping "
                    f"{self.ping:.2f}, turn {c['turn']:.0f} deg){' boost' if self.boosted() else ''}")
                return True
            if not on_it:
                log(f"crosshair left {c['name']} {c['pos']} while mining")
                self.skip[c["pos"]] = time.time() + 2.0
                return False
            if self.can_glide() and time.time() - t0 >= glide_at:
                self.glided[c["pos"]] = (c["name"], c["kind"], t0, time.time())
                self.skip[c["pos"]] = time.time() + GLIDE_CONFIRM + self.ping + 0.5
                self.fails.pop(c["kind"], None)
                return True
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
    def chat_stop(self):
        """Chat events that end mining here (V5 SkyblockEvents). -> reason or None."""
        if self.seen("full", 30):
            return "inventory full"
        if self.seen("fuel", 30):
            return "drill out of fuel"
        if self.seen("tool broke", 30):
            return "your tool broke"
        if self.seen("death", 10):
            return "you died"
        if self.seen("limbo", 30):
            return "sent to Limbo"
        return None

    def run(self):
        """Mine in reach until the time is up / nothing's left / stop_when says so. Returns why it stopped."""
        self.start_pos = tuple(m.player().position)
        self.slot = selected_slot()
        idle_since = None
        while True:
            try:
                self.pump()
                self.check()
                if self.maybe_trade():
                    idle_since = None
                    continue
                self.confirm_glides()
                now = time.time()
                if self.minutes and now - self.t0 > self.minutes * 60:
                    say(f"§a{self.minutes:g} minutes done.")
                    return "time"
                why = self.chat_stop() or (self.stop_when() if self.stop_when else None)
                if why:
                    self.attack(False)
                    return why
                if self.next_break and now > self.next_break:
                    self.take_break()
                    continue
                if not self.targets:
                    say("§cNothing left that this tool can break. Stopping.")
                    return "nothing breakable"
                self.skip = {p: u for p, u in self.skip.items() if u > now}
                avoid = set(self.skip) | under_feet(tuple(m.player().position)) | set(self.glided)
                cands = candidates(scan_grid(), eye_pos(), tuple(m.player_orientation()), self.targets,
                                   self.eff_speed() / (self.boost_mult if self.boosted() else 1.0), avoid,
                                   boost=False)
                c = pick(cands, self.rng)
                if c is None:
                    if idle_since is None:
                        idle_since = now
                        log("nothing in reach: waiting for respawns")
                    if now - idle_since > 1.0:
                        self.attack(False)
                    if now - idle_since > self.idle_stop and not self.glided:
                        if self.stop_when is None:
                            say(f"§eNothing to mine in reach for {self.idle_stop:.0f}s. Move to a fresh spot and "
                                f"run it again.")
                        return "idle"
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

    # ---------------- trading (\bzauto max, between bursts of mining)
    def maybe_trade(self):
        """Run one trader cycle when it's due. True if it ran."""
        if self.trader is None:
            return False
        now = time.time()
        if self.next_trade is None:
            self.next_trade = now + self.rng.uniform(*TRADE_EVERY_MIN) * 60
        if now < self.next_trade:
            return False
        self.attack(False)
        release_all()
        self.sleep_plain(human(0.3, 0.9))
        t = self.trader
        try:
            t.anchor = t.last_pos = t.expect_rot = t.hotbar = None
            t.mouse, t.last_watch = None, 0.0
            t.watch()
            t.wake = False
            bzauto.log("===== cycle (from \\mine) =====")
            try:
                t.cycle()
                if self.sniper is not None and self.sniper.hot():
                    t.close()
                    self.sniper.snipe_now()
            except UserActive:
                t.wait_until_quiet()
            except (Stop, Interrupt):
                raise
            except Exception as e:
                bzauto.log(traceback.format_exc())
                say(f"§cTrader cycle error: {e} §7(see trader.log)")
            t.close()
            self.book_mined()
        finally:
            if self.gui.screen() is not None:
                self.gui.close()
                self.sleep_plain(human(0.15, 0.35))
            self.next_trade = time.time() + self.rng.uniform(*TRADE_EVERY_MIN) * 60
            self.expect = None
            self.last_pos = None
            self.mouse = None
            self.slot = selected_slot()
            say(f"§7Trader: realised §f{_fmt(t.ledger.realised)}§7; sold-mined so far "
                f"§f{_fmt(self.sold_value)}§7. Back to mining.")
        return True

    def book_mined(self):
        """Hand the mined ore in the inventory to the trader: it lists sell offers for it next cycle."""
        t = self.trader
        if not SELL_MINED:
            return
        inv = t.inventory_counts()
        open_sell = {t.pid_of(o.name) for o in t.last_orders if o.side == "SELL" and t.is_ours(o) and not o.done}
        booked = []
        for pid, n in inv.items():
            if n <= 0 or not any(w in pid for w in SELL_WORDS) or "DRILL" in pid or "PICKAXE" in pid:
                continue
            prod = t.products.get(pid)
            if not prod or not prod.bid:
                continue
            it = t.ledger.items.get(pid)
            if pid in open_sell or (it and (it.lot.qty > 0 or it.buy_started or it.listed)):
                continue                       # one sell offer at a time: the rest waits for the next cycle
            t.no_trade.add(pid)                # never flip what we're selling from mining
            t.ledger.bought(pid, n, prod.bid)  # cost = instant-sell, so "realised" counts only the offer's extra
            self.sold_value += n * prod.bid
            booked.append(f"{n:,} {t.names.get(pid, pid)}")
        if booked:
            t.ledger.save()
            say("§7Handing to the trader: " + ", ".join(booked))
            self.next_trade = 0                # list them now, not in a few minutes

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
        self.confirm_glides()
        total = sum(self.ok.values())
        parts = ", ".join(f"{n} {k}" for k, n in sorted(self.ok.items(), key=lambda kv: -kv[1])) or "nothing"
        glides = self.glide_log.count(True)
        say(f"§fMined {parts} in {secs / 60:.1f} min ({total / secs * 60:.1f}/min). "
            f"Mining Speed ~{self.speed:.0f} ({self.speed_src})"
            + (f", ping {self.ping * 1000:.0f} ms" if self.ping else "")
            + (f", {glides} tick glides" if glides else "") + ".")
        if self.samples:
            self.learned["speed"] = round(self.speed)
            self.learned["speed_at"] = time.strftime("%Y-%m-%d %H:%M")
        if len(self.boost_est) >= 3:
            self.learned["boost_mult"] = round(self.boost_mult, 2)
        if self.samples or len(self.boost_est) >= 3:
            save_learned(self.learned)


# ============================================================ the commission macro (V5 CommissionMacro, ported)

class CommissionMacro(Miner):
    """Choose -> travel -> mine -> claim, as V5's state machine, written as a plain loop. Travel is our pathing
    module (V5's pathfinder is native code in its loader); mining is the Miner above at each vein."""

    def __init__(self, gui, events, hours=None, rng=random):
        super().__init__(gui, events, PRESETS["mithril"], rng=rng, idle_stop=SPOT_IDLE)
        self.hours = hours
        self.world = pathing.BlockWorld(loaded=chunk_loaded)
        planner = None
        if BARITONE and pathing.baritone_ready():
            planner = lambda w, start, goals, radius: pathing.baritone_route(w, start, goals, radius, sleep=self.sleep)
            log("routes: Baritone plans, we walk")
        self.walker = pathing.Walker(self.world, look=self.walk_look, sleep=self.sleep, log=log, rng=rng,
                                     tp=self.aotv if AOTV else None, threats=hostile_mobs, planner=planner)
        self.walker.dump_dir = os.path.join(MINE_DIR, "stuck")   # stuck spots, to rebuild offline
        self.aotv_slot = None
        self.aotv_checked = 0.0
        self.path_fails = 0
        self.claimed = 0
        self.king_only = False
        self.just_claimed = {}              # name -> time (the tab list lags the claim by a few seconds)
        self.current = None
        self.tool_slot = None
        self.spot_idle = {}                 # waypoint -> when mining there last ran dry

    # ---- helpers
    def walk_look(self, yaw, pitch, pace):
        self.look(yaw, pitch, pace)

    def tab(self):
        return tab_lines()

    def in_mines(self, lines=None):
        return (parse_area(lines if lines is not None else self.tab()) or "") == "Dwarven Mines"

    def command(self, cmd, tp=True):
        log(f"/{cmd}")
        if tp:
            self.expect_teleport(TP_GRACE + 5)
        m.execute(f"/{cmd}")

    def warp_to_mines(self):
        """V5 handleChoosing: not in the Dwarven Mines -> /warpforge, again every 10 s."""
        for attempt in range(3):
            if self.in_mines():
                return True
            say("§7Not in the Dwarven Mines: /warpforge")
            self.command("warpforge")
            end = time.time() + 10
            while time.time() < end:
                self.sleep(0.5)
                if self.in_mines():
                    self.sleep(human(0.8, 1.6))
                    return True
            if self.seen("warp locked", 15):
                raise Interrupt("/warpforge isn't unlocked on this profile (unlock the Forge warp, or start in the "
                                "Dwarven Mines)")
        return False

    def new_lobby(self, why):
        """V5 handleNoAvailableSpots: /hub, then back with /warpforge (a different Dwarven Mines lobby)."""
        say(f"§7{why}: changing lobby.")
        self.command("hub")
        self.sleep(human(4.0, 6.0))
        self.path_fails = 0
        self.world.forget()
        self.warp_to_mines()

    def select_tool(self):
        if self.tool_slot is None:
            self.tool_slot = hotbar_find(self.gui, *TOOL_WORDS)
        if self.tool_slot is not None and selected_slot() != self.tool_slot:
            m.player_inventory_select_slot(self.tool_slot)
            self.sleep(human(0.15, 0.35))
        self.slot = selected_slot()

    def comms(self):
        now = time.time()
        out = find_commissions(self.tab())
        for c in out:
            if c["done"] and now - self.just_claimed.get(c["name"], 0) < 8:
                c["done"] = False                        # stale: claimed a moment ago, the tab hasn't caught up
                c["progress"] = 0.0
        return out

    # ---- Aspect of the Void (the walker calls this on long straight stretches)
    def aotv(self, target):
        """Right click the Aspect of the Void toward target. -> blocks teleported (0 = it didn't: no item, low mana)."""
        now = time.time()
        if self.seen("mana", 12):
            return 0.0
        if self.aotv_slot is None and now - self.aotv_checked > 30:
            self.aotv_checked = now
            self.aotv_slot = hotbar_find(self.gui, *AOTV_NAMES)
            if self.aotv_slot is not None:
                log(f"Aspect of the Void in hotbar slot {self.aotv_slot}")
        if self.aotv_slot is None:
            return 0.0
        if selected_slot() != self.aotv_slot:
            m.player_inventory_select_slot(self.aotv_slot)
            self.slot = self.aotv_slot
            self.sleep_plain(human(0.08, 0.18))
        pos = tuple(m.player().position)
        yaw = pathing.yaw_to(pos, target) + self.rng.gauss(0.0, 1.0)
        rot = tuple(m.player_orientation())
        if ang_diff(rot[0], yaw) > 4 or not (AOTV_PITCH[0] - 1 <= rot[1] <= AOTV_PITCH[1] + 1):
            self.look(yaw, self.rng.uniform(*AOTV_PITCH), self.rng.uniform(0.75, 0.95))
        self.tp_ok_until = time.time() + 1.0 + self.ping       # our own teleport
        before = tuple(m.player().position)
        m.player_press_use(True)
        self.sleep_plain(human(0.04, 0.08))
        m.player_press_use(False)
        end = time.time() + 0.35 + self.ping
        prev = before
        while time.time() < end:
            self.sleep_plain(0.03)
            cur = tuple(m.player().position)
            if math.hypot(cur[0] - prev[0], cur[2] - prev[2]) > 2.5:      # a jump between two samples, not running
                self.last_pos = None
                return math.hypot(cur[0] - before[0], cur[2] - before[2])
            prev = cur
        return 0.0

    # ---- travel
    def travel(self, waypoints, radius=2.0):
        """Walk to the nearest reachable waypoint (V5 Pathfinder.findPath with several goals)."""
        goals = pathing.from_floor(waypoints)
        self.attack(False)
        self.start_pos = None               # mining starts afresh wherever it ends up (run() sets it again)
        self.travelling = True
        ok = False
        try:
            for attempt in range(5):
                try:
                    ok = self.walker.go(goals, radius=radius)
                    break
                except UserActive:                       # you touched the game: wait, then walk on from there
                    release_all()
                    self.travelling = False
                    self.wait_until_quiet()
                    self.travelling = True
                    self.start_pos = None
        finally:
            self.travelling = False
            release_all()
        self.expect = tuple(m.player_orientation())
        self.last_pos = None
        if ok:
            self.path_fails = 0
            self.sleep(human(0.2, 0.6))
        else:
            self.path_fails += 1
            log(f"walk failed ({self.path_fails} in a row)")
        return ok

    # ---- claiming (V5 CommissionClaimer)
    def claim(self):
        pigeon = hotbar_find(self.gui, "Royal Pigeon")
        if pigeon is not None:
            m.player_inventory_select_slot(pigeon)
            self.sleep(human(0.15, 0.35))
            self.slot = selected_slot()
            m.player_press_use(True)
            self.sleep(human(0.06, 0.12))
            m.player_press_use(False)
            s = self.gui.wait_for(lambda x: x is not None and "commission" in x.title.lower(), 4.0)
            if s is None:
                log("Royal Pigeon: no Commissions menu")
                return False
            return self.claim_in_menu(s)
        locs = [EMISSARIES[0]] if self.king_only else EMISSARIES
        pos = tuple(m.player().position)
        order = sorted(locs, key=lambda e: math.dist(pos, (e[0], e[1] + 1, e[2])))
        for loc in order[:2]:
            if math.dist(pos, (loc[0] + 0.5, loc[1] + 1, loc[2] + 0.5)) > CLAIM_REACH + 1:
                say(f"§7Walking to the {'King' if loc == EMISSARIES[0] else 'Emissary'} at {loc[0]} {loc[1]} {loc[2]}.")
                if not self.travel([loc], radius=CLAIM_REACH - 0.5):
                    continue
            npc = self.find_npc(loc)
            if npc is None:
                if loc != EMISSARIES[0]:
                    self.king_only = True                 # V5 checkEmissaryUnlocked: no Emissary here
                    say("§eNo Emissary there (not unlocked?): claiming at the King from now on.")
                    return self.claim()
                log("the King isn't there")
                continue
            s = self.talk_to(npc)
            if s is not None:
                return self.claim_in_menu(s)
        return False

    def find_npc(self, loc):
        """The Emissary / King standing at loc (Hypixel NPCs are player entities with a version-2 UUID)."""
        best = None
        try:
            for e in m.players(max_distance=12) + m.entities(max_distance=12):
                if getattr(e, "local", False):
                    continue
                d = math.dist(tuple(e.position), (loc[0] + 0.5, loc[1] + 1, loc[2] + 0.5))
                if d < 3.0 and (best is None or d < best[0]):
                    if e.type and "armor_stand" in e.type:
                        continue
                    best = (d, e)
        except Exception:
            pass
        return best[1] if best else None

    def talk_to(self, npc):
        bx, by, bz = npc.position
        for attempt in range(3):
            eye = eye_pos()
            yaw, pitch = angles_to(eye, (bx + self.rng.uniform(-0.1, 0.1), by + self.rng.uniform(1.1, 1.5),
                                         bz + self.rng.uniform(-0.1, 0.1)))
            self.look(yaw, pitch, self.rng.uniform(0.8, 1.0))
            self.sleep(human(0.1, 0.25))
            tgt = None
            try:
                tgt = m.player_get_targeted_entity(4)
            except Exception:
                pass
            if tgt is None or getattr(tgt, "id", None) != getattr(npc, "id", None):
                log(f"aim at NPC, try {attempt + 1}: looking at {getattr(tgt, 'name', None)}")
                continue
            m.player_press_use(True)
            self.sleep(human(0.06, 0.12))
            m.player_press_use(False)
            s = self.gui.wait_for(lambda x: x is not None and x.kind == "container", 3.0)
            if s is not None:
                return s
        return None

    def claim_in_menu(self, s):
        """V5 claimCompletedCommission: click each commission (slots 9-16) whose lore says COMPLETED."""
        n = 0
        for _ in range(6):
            s = self.gui.screen()
            if s is None:
                break
            done = [x for x in s.slots if 9 <= x.index <= 16 and any("COMPLETED" in bzgui.clean(l) for l in x.lore)]
            if not done:
                break
            log(f"claim {bzgui.clean(done[0].name)}")
            self.just_claimed[bzgui.clean(done[0].name)] = time.time()
            self.gui.click(done[0].index)
            n += 1
            self.sleep_plain(human(0.35, 0.7))
        if self.gui.screen() is not None:
            self.gui.close()
            self.sleep_plain(human(0.3, 0.6))
        self.claimed += n
        if n:
            say(f"§aClaimed {n} commission{'s' if n > 1 else ''} ({self.claimed} this run).")
        return n > 0

    # ---- the loop
    def stop_here(self):
        """stop_when for the Miner at a vein: the commission finished (chat, or the tab list says DONE)."""
        if self.seen("commission", 10):
            return "commission complete"
        if time.time() - getattr(self, "_comm_check", 0) > 2.0:
            self._comm_check = time.time()
            if self.current and any(c["name"] == self.current and c["done"] for c in self.comms()):
                return "commission complete"
        return None

    def mine_at_spot(self, comm, data):
        self.targets = comm_targets(comm["name"]) or dict(PRESETS["mithril"])
        self.select_tool()
        self.dropped = set()
        self.stop_when = self.stop_here
        self.events_seen.pop("commission", None)
        self.near_said = set()
        why = self.run()
        self.stop_when = None
        self.attack(False)
        return why

    def run_comms(self):
        end = time.time() + self.hours * 3600 if self.hours else None
        self.slot = selected_slot()
        while True:
            try:
                self.pump()
                self.check()
                self.maybe_trade()
                if end and time.time() > end:
                    say(f"§a{self.hours:g} h done.")
                    return
                if self.next_break and time.time() > self.next_break:
                    self.take_break()
                    continue
                why = self.chat_stop()
                if why:
                    raise Interrupt(f"{why}: stopped")
                if not self.warp_to_mines():
                    raise Interrupt("couldn't get to the Dwarven Mines")
                comms = self.comms()
                if not comms:
                    say("§eNo commissions in the tab list. Turn the Commissions widget on (/tab), or talk to the King "
                        "once first.")
                    return
                done = next((c for c in comms if c["done"]), None)
                if done:
                    say(f"§b{done['name']}§7 done: claiming.")
                    if not self.claim():
                        self.path_fails += 1
                        if self.path_fails >= PATH_FAILS_HOP:
                            self.new_lobby("can't reach anyone to claim with")
                        else:
                            self.sleep(human(2, 4))
                    self.sleep(human(1.0, 2.0))
                    continue
                players = [p for _, p, _ in other_players()]
                tasks = mining_tasks(comms, players)
                if not tasks:
                    if not any(comm_data(c["name"]) and comm_data(c["name"])["type"] == "MINING"
                               for c in comms if not c["done"]):
                        say("§eOnly slayer commissions left (" + ", ".join(c["name"] for c in comms) +
                            "). Do those by hand, then run \\mine comm again.")
                        return
                    self.new_lobby("every vein for these commissions has a player near it")
                    continue
                comm, data, safe = tasks[0]
                self.current = comm["name"]
                say(f"Commission: §b{comm['name']}§7 ({comm['progress'] * 100:.0f}%), {data['names'][0].rsplit(' ', 1)[0]}.")
                now = time.time()
                # nearest first, but a vein that just ran dry goes to the back (it respawns; the others may not be dry)
                order = sorted(safe, key=lambda w: (now - self.spot_idle.get(w, 0) < 90,
                                                    math.dist(m.player().position, (w[0], w[1] + 1, w[2]))))
                arrived = False
                for w in order:
                    if math.dist(m.player().position, (w[0] + 0.5, w[1] + 1, w[2] + 0.5)) <= 3.0 or self.travel([w]):
                        arrived = True
                        why = self.mine_at_spot(comm, data)
                        log(f"at {w}: {why}")
                        if why == "commission complete":
                            break
                        if why != "idle":
                            raise Interrupt(f"{why}: stopped")
                        self.spot_idle[w] = time.time()
                if not arrived and self.path_fails >= PATH_FAILS_HOP:
                    self.new_lobby(f"couldn't walk to {comm['name']} ({self.path_fails} tries)")
            except UserActive:
                self.wait_until_quiet()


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
    targets = targets_from([w for w in words if w != "max"])

    def go(gui, events):
        miner = Miner(gui, events, targets, speed, minutes)
        say(f"§aMining {', '.join(sorted(targets))} (Mining Speed {miner.speed:.0f}, {miner.speed_src})"
            + (f" for {minutes:g} min" if minutes else "") + ". END stops.")
        return miner, miner.run
    run_job(go, trade="max" in low)


def run_job(make, trade=False):
    """Lock, event queue (keys, mouse, chat, block updates, damage), run, summary, alarm on an interrupt.
    make(gui, events) -> (miner, function to run)."""
    if not take_lock():
        m.echo(f"{TAG} §c\\mine is already running. Stop it first (END, or §f\\killjob -1§c).")
        return
    if trade and not bzauto.take_lock():
        drop_lock()
        m.echo(f"{TAG} §cA \\bzauto is already running. Stop it first (END, or §f\\killjob -1§c).")
        return
    gui = bzgui.Gui()
    interrupted = None
    miner = None
    try:
        with EventQueue() as events:
            events.register_key_listener()
            events.register_mouse_listener()
            events.register_chat_listener()
            for extra in ("register_block_update_listener", "register_damage_listener"):
                try:
                    getattr(events, extra)()
                except Exception as e:
                    log(f"{extra}: {e}")
            try:
                miner, fn = make(gui, events)
                if trade:
                    attach_trader(miner, gui, events)
                fn()
            except Interrupt as e:
                interrupted = e.reason
            except Stop:
                pass
            except Exception:
                log(traceback.format_exc())
                say("§cError, see mining/mine.log")
            finally:
                release_all()
                if miner is not None and miner.trader is not None:
                    miner.trader.ledger.save()
                if miner is not None:
                    miner.summary()
                say("stopped.")
    finally:
        release_all()
        drop_lock()
        if trade:
            bzauto.drop_lock()
    if interrupted:
        log(f"ALERT {interrupted}")
        bzauto.alarm(gui, interrupted)


def _fmt(v):
    from bz import fmt
    return fmt.fmt(v)


def attach_trader(miner, gui, events):
    """\\bzauto max's split (Bazaar cap + AH snipe cap) on a Trader the miner runs between bursts."""
    caps = bzauto.max_caps()
    if caps is None:
        raise Interrupt("can't read your purse from the sidebar (needed for max)")
    purse, held, ah_held, total, bz, ah = caps
    t = bzauto.Trader(gui, events, False, bz)
    t.compound = False
    miner.trader = t
    if ah > 0:
        try:
            import ahflip
            miner.sniper = ahflip.Sniper(gui, events, ah)
            t.ah = miner.sniper
        except Exception as e:
            log(traceback.format_exc())
            say(f"§cAH snipes unavailable: {e}")
    say(f"§fmax§7: Bazaar §f{_fmt(bz)}§7, AH §f{_fmt(ah)}§7; a trader cycle every "
        f"{TRADE_EVERY_MIN[0]}-{TRADE_EVERY_MIN[1]} min" + (", mined ore gets sold" if SELL_MINED else "") + ".")


def cmd_comm(args):
    low = [a.lower() for a in args]
    hours = COMM_HOURS
    if "hours" in low and low.index("hours") + 1 < len(low):
        try:
            hours = float(low[low.index("hours") + 1])
        except ValueError:
            pass

    def go(gui, events):
        mac = CommissionMacro(gui, events, hours=hours)
        say("§aCommission macro on" + (f" for {hours:g} h" if hours else "") + f" (Mining Speed {mac.speed:.0f}, "
            f"{mac.speed_src}). END stops.")
        return mac, mac.run_comms
    run_job(go, trade="max" in low)


def cmd_path(args):
    try:
        x, y, z = (int(float(a)) for a in args[:3])
    except ValueError:
        m.echo(f"{TAG} §fUsage: §e\\mine path X Y Z§7 (the block to stand on)")
        return

    def go(gui, events):
        mac = CommissionMacro(gui, events)

        def walk():
            log(f"\\mine path {x} {y} {z} from {tuple(round(v, 1) for v in m.player().position)}")
            ok = mac.travel([(x, y, z)], radius=1.5)
            say("§aArrived." if ok else "§eCouldn't find or walk a route there (see mining/mine.log).")
        return mac, walk
    run_job(go, trade="max" in low)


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
    elif cmd == "comm":
        cmd_comm(rest)
    elif cmd == "path":
        cmd_path(rest)
    elif cmd == "probe":
        cmd_probe(rest)
    elif cmd == "status":
        cmd_status()
    else:
        m.echo(f"{TAG} §fCommands: §e\\mine here [mithril|titanium|gems|<gem>|tunnel|ores] [speed N] [minutes M]§7, "
               f"§e\\mine comm [hours H]§7, §e\\mine comms§7, §e\\mine probe [what]§7, §e\\mine path X Y Z§7, "
               f"§e\\mine status")


if __name__ == "__main__":
    main(sys.argv[1:])
