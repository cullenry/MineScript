"""\\farm: Garden crop macro. Every few minutes it stops and hands the game to \\bzauto for one Bazaar cycle,
so farming and trading earn at the same time. The farmed crops are sold by bzauto too (sell offers).

Usage (in-game chat):
  \\farm setup <crop> [left|right] [step N | drop | rows]
        Stand at the START of the first lane, facing the crops at the angle you farm with, tool in hand.
        crop: wheat carrot potato wart cane melon pumpkin cactus cocoa mushroom
        left|right: which way the first lane goes (default left)
        step N: at a lane end, walk N blocks forward into the next lane (flat farms)
        drop:   lanes are stacked; at a lane end you fall to the next one (default)
        rows:   a /desk preset (crop strips split by water + a wooden beam). Lanes run along the rows; a lane ends
                where the crops stop, then it walks into the next crop column, jumping the beam between strips.
                Stand IN the first column at one end, face across the rows (toward the others), and look down
                steeply (~65-75 deg) so the crosshair is on the crop you stand in.
        Then set your Garden spawn on this spot, so /warp garden brings you back here.
  \\farm auto [crop] [solo [hours H] | run <cap> ...]
        For a /desk preset farm (rows mode): stand on the plot. It finds the crop rows and saves the farm (start
        at the corner nearest you, end, angle, hoe slot). If you're not on that corner it tells you where it is.
        On it, it lines you up (sneaking, WASD), faces the farm, sets your Garden spawn there (/setspawn) and farms
        (solo by default). After each lap /warp garden brings you back. No flying (FLY_TO_START = False).
  \\farm end                    stand where the farm FINISHES (the last lane's end) and run this
  \\farm run <cap> [slots N] [fixed] [hours H]   farm + trade (cap etc. as for \\bzauto run)
  \\farm solo [hours H]          farm only, no trading
  \\farm status                  the saved farm and the totals of the last run
  \\farm probe                   map the blocks around you to farm.log (to plan a farm's lanes)
  \\farm probe map               a top-down map of 193x193 blocks around you -> farming/probe_map.txt
  \\farm pests                   what it sees: pest count, flight, nearby armour stands (to check pest detection)
Stop: press END (or \\killjob <id>). Pressing any key or moving the mouse pauses it; it carries on
(from the farm start) once you leave the game alone for a few seconds.

What you need (see docs/farming.md):
  - an Agronomy Sack plus a Personal Farming Compactor set to the crop's enchanted forms. Crops then go to
    your sacks and get compacted there. Without a sack the inventory fills in seconds and the farm stops.
  - a tool with Replenish for wheat/carrot/potato/wart/cocoa (the Advanced Gardening Hoe has it).
  - a Booster Cookie, for /bz and /gfs anywhere.
Pests (Garden 5+): at PEST_KILL_AT pests on the scoreboard it stops farming, takes the vacuum from your hotbar,
flies (double-tap jump), finds the pests (invisible armour stands wearing a "..._CREATURE" head), flies to each, aims
and holds right click until it's gone, then warps back to the farm start, lands and carries on.
From V5 (github.com/V5-Client/V5): the tab list's Pests widget gives the count and the infested plots, it
/tptoplot's to each one in turn (30 s per plot), Silverfish/Bat entities count as pests too, in vacuum range it
only turns when the pest is 45+ degrees off (range by vacuum: 5 SkyMart ... 15 Hooverius), a Sprayonator in the
hotbar is used when the tab says "Spray: None", and pest drops are sold to /trades when under 14 slots are free.
Selling: before each Bazaar cycle it pulls the crop's enchanted items out of your sacks (/gfs) into the
inventory, books them in the trader's ledger at the instant-sell price, and bzauto lists them with a sell offer
(best offer -0.1, never below instant-sell + margin). One sell offer per item; the sack holds the rest until it sells.
It sells EVERY item of the crop's enchanted forms in your inventory, so don't keep your own there.
Visitors: every VISIT_EVERY_MIN minutes, if the tab list shows any waiting (or it can't tell), it runs \visitors
(teleport to the barn, serve the offers worth taking), then warps back to the farm start.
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
from collections import deque

import minescript as m
from minescript import EventQueue, EventType

import bzgui
import bzauto
from bzauto import Interrupt, Stop, UserActive, curve_turn, human

# --- CONFIG -----------------------------------------------------------------
TAG = "§a[farm]§r"
STOP_KEY = 269                 # GLFW_KEY_END
FARM_DIR = os.path.join(os.path.dirname(bzauto.WORKSPACE), "farming")
CONFIG_FILE = os.path.join(FARM_DIR, "farm.json")
LOG_FILE = os.path.join(FARM_DIR, "farm.log")

# Farming / trading rhythm
SEGMENT_MIN = (4.0, 8.0)       # minutes of farming between two Bazaar cycles (random each time)
SEGMENT_EARLY = 2.5            # after this many minutes, one of the trader's orders filling ends the segment early
BREAK_EVERY_MIN = (50, 100)    # a short break after this many minutes of farming...
BREAK_LENGTH_MIN = (3, 10)     # ...for this long (the trader keeps trading). None = no breaks
MAX_HOURS = None               # stop after this long (also: \farm run 40m hours 4)

# Lanes
LANE_GRACE = 0.6               # seconds after starting a lane before a stop can count as the lane end
STUCK_SECS = 0.35              # no movement for this long = you've hit the lane's end wall
STUCK_MOVE = 0.12              # blocks: "no movement"
STEP_TIMEOUT = 1.5             # extra seconds allowed for a "step N" move
DROP_FALL = 0.9                # blocks fallen = dropped into the next lane (drop mode)
END_RADIUS = 1.2               # this close (x/z) to the saved end point = farm done: rewarp
LOST_MIN = 2.0                 # no lane finished (and no rewarp) for this many minutes = lost: rewarp anyway.
                               # (Per lane, not per lap: a lap of a full /desk plot takes ~25 min.)
LOST_LIMIT = 3                 # ...this many times in a row = stop with an alarm
WARP_CMD = "/warp garden"
WARP_TIMEOUT = 8.0
START_RADIUS = 3.0             # after a rewarp you must be this close to the saved start
DRIFT = (0.5, 0.4)             # yaw / pitch: up to this many degrees of variation, re-picked now and then
DRIFT_CHANCE = 0.15            # ...at this share of lane changes (a locked-mouse farmer rarely touches it)

# Safety (things the farm never does itself: if one happens, someone else did it -> stop + alarm)
WATCH_LOOK = 6.0               # degrees the camera turned that the farm didn't turn
WATCH_TELEPORT = 3.0           # blocks moved sideways within one check (~0.1 s) = teleported
LEAVE_MARGIN = 25.0            # blocks beyond the farm's size = pushed/teleported away
GARDEN_GRACE = 10.0            # seconds without "Garden"/"Plot" on the scoreboard = not in the Garden any more
MOUSE_MIN_MOVE = 4.0           # GUI pixels: the cursor moved = your hand on the mouse (pause, not alarm)
USER_QUIET = 5.0               # seconds of no input from you before it carries on
USER_RECENT = 3.0              # the camera moving this soon after your own input was you: pause, not an alarm

# Inventory / selling
SELL = True                    # pull compacted crops from sacks and let bzauto sell them (False = leave them in sacks)
MIN_FREE_SLOTS = 3             # fewer free inventory slots = sell now; still full afterwards = stop farming
SPARE_SLOTS = 4                # free slots kept when pulling stock out of the sacks
MAX_PULL_STACKS = 16           # at most this many stacks of one item pulled out per cycle...
MAX_PULL_VALUE = 5_000_000     # ...worth at most this much at instant-sell...
MAX_PULL_HOURS = 1.0           # ...and no more than buyers take in this many hours (its Bazaar insta-buy flow)
RAW_WARN_STACKS = 4            # this many stacks of RAW crop in the inventory = it isn't going to a sack
PEST_WARN = 4                  # pests in the Garden from which it warns (4+ = Farming Fortune penalty)

# Pest hunting (needs Garden 5, a vacuum in the hotbar, and flight in the Garden)
PEST_KILL = True
PEST_KILL_AT = 3               # hunt once the scoreboard shows this many pests (the penalty starts at 4)
VACUUM_RANGE = 5.0             # blocks from your eyes at which it stops and vacuums (the item only says "nearby")
PEST_AIM_DY = 1.4              # aim this far above the armour stand's feet (where the pest's head is)
PEST_SCAN = 96.0               # look for pests within this many blocks
HUNT_HEIGHT = 4.0              # fly this far above the farm start before looking around
HUNT_MAX_SECS = 150            # give up a hunt after this long
CHASE_SECS = 25                # ...or one pest after this long
HUNT_AGAIN_SECS = 60           # earliest next hunt after a hunt that killed something...
VISITORS = True               # serve Garden visitors between segments (scripts/visitors.py)
VISIT_EVERY_MIN = (20, 35)
VISIT_FIRST_MIN = (3, 8)       # first visit this long after starting
HUNT_RETRY_SECS = 300          # ...or after one that found nothing
FLY_TO_START = False           # True: fly back to the farm start when near it. False (default): /warp garden onto the
                               # Garden spawn, which \farm auto sets on the start (/setspawn), like a player does
WALK_TO_START_MAX = 8.0        # a warp that lands this close to the start: walk the rest (further: alarm, or fly)
CRUISE_PITCH = (6.0, 20.0)     # flying: look this far down ahead (picked per trip), not at the target point
LOOK_EVERY = (0.35, 1.1)       # flying: seconds between two course corrections (human-shaped)
LOOK_SLOP = (6.0, 12.0)        # flying: heading error you put up with before correcting (picked per trip)
AIM_SLOP = 4.0                 # chasing a pest within AIM_NEAR blocks: correct the aim beyond this many degrees
AIM_NEAR = 10.0
COAST = (1.2, 2.4)             # flying: let go of W this many blocks early and drift in
PLOT_SIZE = 96                 # Garden plots are 96 x 96, centred on multiples of 96 (the barn is at 0, 0)
PEST_NAMES = ("beetle", "cricket", "dragonfly", "earthworm", "field mouse", "firefly", "fly", "locust", "moth",
              "mite", "mosquito", "praying mantis", "rat", "slug", "mouse")
# From V5 (github.com/V5-Client/V5, GPL-3.0): its PestKiller / PestESP / AutoSell / Sprayonator, ported
PEST_MOBS = ("Silverfish", "Bat")  # a pest is also a real Silverfish / Bat entity inside its rig (V5 aims at that)
PEST_TURN = 45.0               # in vacuum range: turn to the pest only once it's this many degrees off your aim (V5)
VACUUM_RANGES = {"SKYMART_VACUUM": 5.0, "SKYMART_TURBO_VACUUM": 7.5, "SKYMART_HYPER_VACUUM": 10.0,
                 "INFINI_VACUUM": 12.5, "INFINI_VACUUM_HOOVERIUS": 15.0}   # by item id; others: VACUUM_RANGE
PEST_TAB = True                # read the tab list's Pests widget: alive count and which plots have them (V5)
PLOT_TIMEOUT = 30.0            # seconds on one infested plot (after /tptoplot) before trying the next (V5)
SPRAY = True                   # right click a Sprayonator from the hotbar when the tab list says "Spray: None" (V5)
SPRAY_CHECK_SECS = 30.0
JUNK_SELL = True               # sell pest drops to /trades when fewer than JUNK_FREE_SLOTS are free (V5 AutoSell)
JUNK_FREE_SLOTS = 14
PEST_JUNK = ("Atmospheric Filter", "Squeaky Toy", "Beady Eyes", "Clipped Wings", "Overclocker", "Mantid Claw",
             "Flowering Bouquet", "Bookworm", "Chirping Stereo", "Firefly", "Capsule", "Vinyl", "Wriggling Larva",
             "Quickdraw", "Rarefinder", "Chum", "Rune")

# Crops: what lands in the sack (raw) and what the compactor makes (sell, best first). Item ids from the NEU recipes.
CROPS = {
    "wheat":    {"raw": ("WHEAT", "SEEDS"), "sell": ("ENCHANTED_HAY_BALE", "ENCHANTED_WHEAT", "BOX_OF_SEEDS",
                                                     "ENCHANTED_SEEDS")},
    "carrot":   {"raw": ("CARROT_ITEM",), "sell": ("ENCHANTED_CARROT",)},
    "potato":   {"raw": ("POTATO_ITEM",), "sell": ("ENCHANTED_BAKED_POTATO", "ENCHANTED_POTATO")},
    "wart":     {"raw": ("NETHER_STALK",), "sell": ("MUTANT_NETHER_STALK", "ENCHANTED_NETHER_STALK")},
    "cane":     {"raw": ("SUGAR_CANE",), "sell": ("ENCHANTED_SUGAR_CANE", "ENCHANTED_SUGAR")},
    "melon":    {"raw": ("MELON",), "sell": ("ENCHANTED_MELON_BLOCK", "ENCHANTED_MELON")},
    "pumpkin":  {"raw": ("PUMPKIN",), "sell": ("POLISHED_PUMPKIN", "ENCHANTED_PUMPKIN")},
    "cactus":   {"raw": ("CACTUS",), "sell": ("ENCHANTED_CACTUS", "ENCHANTED_CACTUS_GREEN")},
    "cocoa":    {"raw": ("INK_SACK:3",), "sell": ("ENCHANTED_COCOA",)},
    "mushroom": {"raw": ("RED_MUSHROOM", "BROWN_MUSHROOM"),
                 "sell": ("ENCHANTED_HUGE_MUSHROOM_2", "ENCHANTED_HUGE_MUSHROOM_1",
                          "ENCHANTED_RED_MUSHROOM", "ENCHANTED_BROWN_MUSHROOM")},
}
# ----------------------------------------------------------------------------


def log(msg: str) -> None:
    os.makedirs(FARM_DIR, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8", errors="replace") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def say(msg: str) -> None:
    log(bzgui.clean(msg))
    m.echo(f"{TAG} {msg}")


def fmt(x: float) -> str:
    for div, suf in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if abs(x) >= div:
            return f"{x / div:.2f}{suf}"
    return f"{x:.0f}"


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    os.makedirs(FARM_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)


# "rows" farms (a /desk preset: crop strips split by water + a beam): lanes run along the crop rows, each lane
# ends where the crops stop, and the step to the next lane walks to the next crop column, jumping any beam.
CROP_BLOCKS = {"wheat": ("wheat",), "carrot": ("carrots",), "potato": ("potatoes",), "wart": ("nether_wart",),
               "cane": ("sugar_cane",), "melon": ("melon",), "pumpkin": ("pumpkin",), "cactus": ("cactus",),
               "cocoa": ("cocoa",), "mushroom": ("red_mushroom", "brown_mushroom")}
ROW_END_LOOK = (0.8, 1.8)      # rows mode: a lane ends when neither of these points (blocks, along the lane) holds a crop
ROW_STEP_MAX = 4               # rows mode: look this far ahead for the next crop column
ROW_STEP_SLACK = 0.35          # rows mode: how far off the new column's centre still counts as in it
ROW_STOP_EARLY = 0.3           # rows mode (\farm auto): stop a lane this far before the last crop's centre...
ROW_STOP_REACT = 0.25          # ...plus this many seconds of walking (the loop's reaction time + sliding)
PASSABLE = ("air", "cave_air", "water", "short_grass", "tall_grass", "fern", "snow", "light")


def block_id(b):
    return (b or "").replace("minecraft:", "").split("[")[0]


def facing_axis(yaw):
    """The (dx, dz) a yaw faces, snapped to the nearest axis."""
    return [(0, 1), (-1, 0), (0, -1), (1, 0)][int(((yaw % 360) + 45) % 360 // 90)]


def strafe_axis(yaw, d):
    """The (dx, dz) that holding left/right moves you, for a yaw."""
    fx, fz = facing_axis(yaw)
    return (-fz, fx) if d == "right" else (fz, -fx)


def row_ended(getblock, pos, vec, crops):
    """Rows mode: True when the lane has no crops left just ahead (a one-block gap doesn't count)."""
    x, y, z = pos
    cy = round(y)
    return not any(block_id(getblock(math.floor(x + vec[0] * k), cy, math.floor(z + vec[1] * k))) in crops
                   for k in ROW_END_LOOK)


def next_row(getblock, pos, f, crops):
    """Rows mode: ((x, z) centre of the next crop column ahead, must_jump) or None if there's none close."""
    x, y, z = pos
    cy = round(y)
    bx, bz = math.floor(x), math.floor(z)
    jump = False
    for n in range(1, ROW_STEP_MAX + 1):
        cx, cz = bx + f[0] * n, bz + f[1] * n
        b = block_id(getblock(cx, cy, cz))
        if b in crops:
            return (cx + 0.5, cz + 0.5), jump
        if b not in PASSABLE:
            jump = True
    return None


AUTO_PITCH = 81.0              # \farm auto: look this far down (crosshair well inside the crop you stand in: at 78
                               # a little drift put it on the next column's crop)
COL_STEP_TOL = 0.18            # rows: a step to the next column ends this close to its centre (sneaking onto it)
LOG_LANES = True               # rows: one farm.log line per lane (column, where it ended, worst drift)
DIG_GUARD = True               # hold attack only while the crosshair is on a crop. On bare farmland or dirt (a block
                               # trampled by a beam landing, a crop not regrown yet) a held attack digs the ground away:
                               # \farm dug 4 blocks down at a column step (2026-12-16 23:09 and 12-17 13:53, y 67)
FALL_STOP = 0.6                # rows: feet this far below the farm while on a crop column = in a hole: stop (alarm)
AUTO_MIN_COL = 0.25            # \farm auto: a column needs this share of the fullest column's crops to be farmed


def plan_field(cells, near):
    """\farm auto: the lanes of a rows farm from its crop cells {(x, z)}. Starts at the corner nearest `near`
    (x, z). Returns {start: (x, z), end: (x, z), yaw, dir, lanes, along} or None."""
    if len(cells) < 20:
        return None
    adj_z = sum((x, z + 1) in cells for x, z in cells)
    adj_x = sum((x + 1, z) in cells for x, z in cells)
    along_z = adj_z >= adj_x                                # rows run along z: lanes along z, step along x
    col = (lambda c: c[0]) if along_z else (lambda c: c[1])
    run = (lambda c: c[1]) if along_z else (lambda c: c[0])
    counts = {}
    for c in cells:
        counts[col(c)] = counts.get(col(c), 0) + 1
    cols = sorted(k for k, n in counts.items() if n >= AUTO_MIN_COL * max(counts.values()))
    lo, hi = min(run(c) for c in cells if col(c) in cols), max(run(c) for c in cells if col(c) in cols)
    nx, nz = near
    near_col, near_run = (nx, nz) if along_z else (nz, nx)
    c0 = cols[0] if abs(near_col - cols[0]) <= abs(near_col - cols[-1]) else cols[-1]
    r0 = lo if abs(near_run - lo) <= abs(near_run - hi) else hi
    step = 1 if c0 == cols[0] else -1                        # we walk across the columns this way
    lane = 1 if r0 == lo else -1                             # the first lane goes this way
    c1 = cols[-1] if step == 1 else cols[0]
    r1 = r0 if len(cols) % 2 == 0 else (hi if r0 == lo else lo)
    f = (step, 0) if along_z else (0, step)
    yaw = {(1, 0): -90.0, (-1, 0): 90.0, (0, 1): 0.0, (0, -1): 180.0}[f]
    lane_vec = (0, lane) if along_z else (lane, 0)
    d = "right" if strafe_axis(yaw, "right") == lane_vec else "left"
    xy = (lambda cc, rr: (cc + 0.5, rr + 0.5)) if along_z else (lambda cc, rr: (rr + 0.5, cc + 0.5))
    return {"start": xy(c0, r0), "end": xy(c1, r1), "yaw": yaw, "dir": d, "lanes": len(cols),
            "cols": cols if step == 1 else cols[::-1],
            "along": "z" if along_z else "x", "length": hi - lo + 1, "span": (lo + 0.5, hi + 0.5)}


def micro_turn(yaw, pitch):
    """A small camera nudge (up to a few degrees): eased in and out over a human-varied 0.1-0.3 s, no bow."""
    y0, p0 = m.player_orientation()
    dy = (yaw - y0 + 180) % 360 - 180
    dp = max(-90.0, min(90.0, pitch)) - p0
    if abs(dy) <= 0.05 and abs(dp) <= 0.05:
        return
    dur = human(0.1, 0.3)
    step = bzauto.mouse_gcd()                             # whole mouse counts, like curve_turn
    t0 = time.time()
    while True:
        u = min(1.0, (time.time() - t0) / dur)
        e = u * u * (3 - 2 * u)
        m.player_set_orientation(y0 + bzauto.snap(dy * e, step), p0 + bzauto.snap(dp * e, step))
        if u >= 1.0:
            break
        time.sleep(0.004)


def nudge_keys(dx, dz, yaw, tol):
    """Line up on a spot (dx, dz) away, sneaking: hold W/S/A/D by where the spot is relative to the camera."""
    r = math.radians(yaw)
    f = (-math.sin(r), math.cos(r))                       # where W takes you
    rt = (-math.cos(r), -math.sin(r))                     # where D takes you
    a_f = dx * f[0] + dz * f[1]
    a_r = dx * rt[0] + dz * rt[1]
    k = tol * 0.6
    m.player_press_sneak(True)
    m.player_press_forward(a_f > k)
    m.player_press_backward(a_f < -k)
    m.player_press_right(a_r > k)
    m.player_press_left(a_r < -k)


def release_all():
    for press in (m.player_press_forward, m.player_press_backward, m.player_press_left, m.player_press_right,
                  m.player_press_jump, m.player_press_sprint, m.player_press_sneak, m.player_press_use,
                  m.player_press_attack):
        try:
            press(False)
        except Exception:
            pass


_PROBE = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
DataComponents = JavaClass("net.minecraft.core.component.DataComponents")
EquipmentSlot = JavaClass("net.minecraft.world.entity.EquipmentSlot")
FS = "~f~"
RS = "~r~"

def player_state():
  p = Minecraft.getInstance().player
  a = p.getAbilities()
  return str(a.flying) + FS + str(a.mayfly) + FS + str(p.onGround())

def stands(radius):
  mc = Minecraft.getInstance()
  p = mc.player
  px = p.getX()
  py = p.getY()
  pz = p.getZ()
  parts = []
  for e in mc.level.entitiesForRendering():
    if "ArmorStand" in e.getClass().getName():
      dx = e.getX() - px
      dy = e.getY() - py
      dz = e.getZ() - pz
      if dx * dx + dy * dy + dz * dz <= radius * radius:
        sid = ""
        hname = ""
        try:
          st = e.getItemBySlot(EquipmentSlot.HEAD)
          if not st.isEmpty():
            hname = st.getHoverName().getString()
            cd = st.get(DataComponents.CUSTOM_DATA)
            if cd is not None:
              sid = cd.copyTag().getStringOr("id", "")
        except Exception as ex:
          sid = ""
        cn = ""
        if e.getCustomName() is not None:
          cn = e.getCustomName().getString()
        parts.append(str(e.getX()) + FS + str(e.getY()) + FS + str(e.getZ()) + FS + sid + FS + hname + FS + cn + FS + str(e.isInvisible()))
  return RS.join(parts)

def mobs(radius):
  mc = Minecraft.getInstance()
  p = mc.player
  px = p.getX()
  py = p.getY()
  pz = p.getZ()
  parts = []
  for e in mc.level.entitiesForRendering():
    n = e.getClass().getSimpleName()
    if (n == "Silverfish" or n == "Bat") and e.isAlive():
      dx = e.getX() - px
      dy = e.getY() - py
      dz = e.getZ() - pz
      if dx * dx + dy * dy + dz * dz <= radius * radius:
        parts.append(str(e.getX()) + FS + str(e.getY()) + FS + str(e.getZ()) + FS + n + FS + str(e.getBbHeight()))
  return RS.join(parts)
'''


class Probe:
    """Reads what Minescript's API doesn't give: flight state and armour stands' head items (one in-game call)."""
    def __init__(self):
        import java
        script = java.eval_pyjinn_script(_PROBE)
        self._state = script.get("player_state")
        self._stands = script.get("stands")
        self._mobs = script.get("mobs")

    def player_state(self):
        try:
            f, mf, g = str(self._state()).split(bzgui.FS)
            return {"flying": f.lower() == "true", "mayfly": mf.lower() == "true", "ground": g.lower() == "true"}
        except Exception:
            return {"flying": False, "mayfly": False, "ground": True}

    def stands(self, radius):
        out = []
        raw = str(self._stands(float(radius)) or "")
        for rec in raw.split(bzgui.RS) if raw else []:
            f = rec.split(bzgui.FS)
            if len(f) < 7:
                continue
            out.append({"pos": (float(f[0]), float(f[1]), float(f[2])), "head_id": f[3],
                        "head": bzgui.clean(f[4]), "name": bzgui.clean(f[5]), "invisible": f[6].lower() == "true"})
        return out

    def mobs(self, radius):
        """Silverfish / Bat entities near you: [(x, y, z, height)] (V5's pest detection)."""
        out = []
        raw = str(self._mobs(float(radius)) or "")
        for rec in raw.split(bzgui.RS) if raw else []:
            f = rec.split(bzgui.FS)
            if len(f) >= 5:
                out.append((float(f[0]), float(f[1]), float(f[2]), float(f[4])))
        return out


def is_pest(st):
    """A pest's body is an invisible armour stand wearing a '<NAME>_CREATURE' head (NEU mobs/pest_*.json); its name
    tag (another stand just above) shows the pest symbol or name."""
    if st["head_id"].endswith("_CREATURE"):
        return "body"
    text = f"{st['head']} {st['name']}".lower()
    if "\u0d60" in text or (st["name"] and any(re.search(rf"\b{n}\b", text) for n in PEST_NAMES)):
        return "tag"
    return None


def tab_lines():
    """The tab list, sorted like the screen (mine.py's reader). [] if unreadable."""
    try:
        import mine
        return mine.tab_lines()
    except Exception as e:
        log(f"tab list unreadable: {e}")
        return []


def parse_pests_tab(lines):
    """The tab list's Pests widget (V5 TabListUtils.readPests / getPestCooldown, hasNoSpray) ->
    {"alive": int|None, "plots": [str], "cooldown": secs|None, "spray": str|None}. alive None = no widget."""
    out = {"alive": None, "plots": [], "cooldown": None, "spray": None}
    start = next((i for i, l in enumerate(lines) if l.strip().startswith("Pests:")), None)
    body = lines[start + 1:] if start is not None else lines
    for raw in body:
        t = raw.strip()
        if start is not None and (t.startswith("Pest Traps:") or (t.endswith(":") and not t.startswith(("Alive", "Plots",
                                                                                                         "Cooldown")))):
            break
        g = re.match(r"Alive:\s*(\d+)", t)
        if g:
            out["alive"] = int(g.group(1))
        g = re.match(r"Plots:\s*(.*)", t)
        if g:
            out["plots"] = [p.strip() for p in g.group(1).split(",") if p.strip() and p.strip().lower() != "none"]
        g = re.match(r"Cooldown:\s*(?:(\d+)m\s*)?(?:(\d+)s)?\s*$", t)
        if g and (g.group(1) or g.group(2)):
            out["cooldown"] = int(g.group(1) or 0) * 60 + int(g.group(2) or 0)
        elif re.match(r"Cooldown:\s*(READY|Ready|None)", t):
            out["cooldown"] = 0
    for raw in lines:
        g = re.search(r"\bSpray:\s*(.+)$", raw.strip())
        if g:
            out["spray"] = g.group(1).strip()
    if out["alive"] is None and out["plots"]:
        out["alive"] = len(out["plots"])
    return out


def parse_plot_line(lines):
    """Scoreboard: 'Plot - 7 \u0d60 x2' -> ("7", 2); ("7", 0) with no pests; (None, None) off a plot (V5)."""
    for l in lines:
        g = re.search(r"\bPlot\s*-\s*([^\u0d60]+?)(?:\s+\u0d60\s*x\s*(\d+))?\s*$", l.strip())
        if g:
            return g.group(1).strip(), int(g.group(2) or 0)
    return None, None


def selected_slot():
    try:
        return next((it.slot for it in m.player_inventory() if getattr(it, "selected", False)), None)
    except Exception:
        return None


def xz_dist(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


def ang_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


class _Chat:
    """bzauto's chat watchdog without a trader (for \\farm solo)."""
    def __init__(self):
        self.me = m.player_name() if hasattr(m, "player_name") else ""

    def route_chat(self, text):
        if "[bzauto]" in text or "[farm]" in text:
            return
        bzauto.Trader.check_chat(self, text)


# ============================================================ the farmer

class Farmer:
    def __init__(self, gui, events, cfg, trader=None, probe=None):
        self.gui, self.events, self.cfg, self.t = gui, events, cfg, trader
        self.crop = CROPS[cfg["crop"]]
        self.start = tuple(cfg["start"])
        self.end = tuple(cfg["end"])
        self.base_rot = (cfg["yaw"], cfg["pitch"])
        self.slot = cfg.get("slot")
        self.first_dir = cfg.get("dir", "left")
        self.rows = cfg.get("step") == "rows"
        self.step = 1.0 if self.rows else float(cfg.get("step", 0) or 0)
        self.crop_blocks = CROP_BLOCKS.get(cfg.get("crop"), ())
        self.span = tuple(cfg["span"]) if self.rows and cfg.get("span") else None   # (first, last) crop centre on a lane
        self.lane_axis = 2 if cfg.get("along", "z") == "z" else 0
        self.col_axis = 0 if self.lane_axis == 2 else 2       # rows: the axis you step along, column to column
        self.cols = [int(c) for c in cfg.get("cols") or []] if self.rows else []   # column coords, walking order
        self.col_i = 0                                          # which of them you're on
        self.lane_drift = 0.0
        reach = xz_dist(self.start, self.end)
        if self.span:                                      # rows: the lanes reach the span's far end too
            reach = math.hypot(reach, self.span[1] - self.span[0])
        self.radius = reach + LEAVE_MARGIN
        self.chat = trader if trader is not None else _Chat()
        self.probe = probe
        if self.probe is None and PEST_KILL:
            try:
                self.probe = Probe()
            except Exception as e:             # no pest hunting, but farming still works
                log(f"pest probe unavailable: {e}")
        self.hoe_slot = self.slot
        self.pests = 0                     # from the scoreboard (or the tab list's Pests widget)
        self.pest_plots = []               # infested plots per the tab list (V5)
        self.plot_name, self.plot_pests = None, None    # the plot you're on, per the scoreboard
        self.spray = None                  # the tab list's "Spray:" for this plot
        self.spray_at = 0.0
        self.spray_off = False
        self.spray_used = 0.0
        self.junk_sold = 0
        self.hunting = False
        self.hunt_after = 0.0
        self.visit_after = time.time() + random.uniform(*VISIT_FIRST_MIN) * 60
        self.visitors = None
        self.killed = 0
        self.no_vac_said = False
        self.expect = None                 # the rotation the farm last set
        self.last_pos = None
        self.warping = False
        self.mouse = None
        self.user_at = 0.0
        self.last_check = 0.0
        self.last_slot_check = 0.0
        self.last_log_read = 0.0
        self.last_inv_check = 0.0
        self.garden_seen = time.time()
        self.last_garden_check = 0.0
        self.warned = set()
        self.pest_said = 0.0
        self.dir = self.first_dir
        self.hist = deque()
        # totals for this run
        self.farm_secs = 0.0
        self.lanes = 0
        self.rewarps = 0
        self.lost_in_row = 0
        self.last_rewarp = time.time()
        self.last_lane_t = 0.0
        self.left_end = False
        self.booked = {}                   # item id -> units handed to the trader
        self.booked_value = 0.0
        self.handoffs = 0

    # ---------------- events, safety
    def pump(self):
        """Your input, END, chat. Real key presses / mouse clicks are you (the farm's own presses aren't events)."""
        try:
            while True:
                ev = self.events.get(block=False)
                if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
                if (ev.type == EventType.KEY and ev.action == 1) or ev.type == EventType.MOUSE:
                    self.user("key" if ev.type == EventType.KEY else "mouse button")
                if ev.type == EventType.CHAT:
                    text = bzgui.clean(ev.message)
                    if text.startswith("You don't have enough ") and time.time() - self.spray_used < 5:
                        self.spray_off = True              # V5: out of spray material
                        say("§eThe Sprayonator needs material you don't have: not spraying this run.")
                    if "[farm]" not in text:            # (our own status lines)
                        self.chat.route_chat(text)
        except queue.Empty:
            pass
        if self.gui.key_down(STOP_KEY):
            raise Stop()
        if self.t is not None and time.time() - self.last_log_read > 2.0:
            self.last_log_read = time.time()
            backlog = self.t.log_pos is None      # the first read replays chat from before: only [Bazaar] lines
            for line in self.t.read_game_log():
                if backlog and not line.startswith("[Bazaar]"):
                    continue
                if "sack" in line.lower():
                    log(f"CHAT {line}")
                self.t.route_chat(line)

    def user(self, what):
        self.user_at = time.time()
        log(f"user input ({what}): pausing")
        raise UserActive()

    def sleep(self, secs):
        end = time.time() + secs
        while True:
            self.pump()
            self.check()
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def check(self):
        """Watchdog: camera turned, teleported, pushed away, hotbar changed, menu opened, left the Garden."""
        now = time.time()
        if now - self.last_check < 0.1:
            return
        self.last_check = now
        mp = self.gui.mouse_pos()
        mouse_moved = False
        if mp == "away":
            self.mouse = None
        elif mp is not None:
            mouse_moved = self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE
            self.mouse = mp
        if mouse_moved:
            self.user("mouse moved")
        scr = self.gui.screen()
        if scr is not None and not (self.warping and scr.kind != "container"):   # (a warp may show a loading screen)
            if any(k in scr.cls for k in ("ChatScreen", "PauseScreen", "Inventory")):
                self.user(f"{scr.cls} open")
            raise Interrupt(f"a menu opened while farming: {scr.title or scr.cls}")
        try:
            pos = tuple(m.player().position)
            rot = tuple(m.player_orientation())
        except Exception:
            return
        if self.expect is not None and max(ang_diff(rot[0], self.expect[0]), abs(rot[1] - self.expect[1])) > WATCH_LOOK:
            if time.time() - self.user_at < USER_RECENT:
                raise UserActive()                     # you were just using the game: that was you, pause
            raise Interrupt(f"camera moved {max(ang_diff(rot[0], self.expect[0]), abs(rot[1] - self.expect[1])):.0f} "
                            f"degrees by someone else")
        if not self.warping and self.last_pos is not None:
            jump = xz_dist(pos, self.last_pos)
            limit = WATCH_TELEPORT * (2 if self.hunting else 1)          # flying is quicker than walking
            if jump > limit or pos[1] - self.last_pos[1] > (4.0 if self.hunting else 2.5):
                raise Interrupt(f"teleported {max(jump, pos[1] - self.last_pos[1]):.1f} blocks")
            radius = 3 * PLOT_SIZE if self.hunting else self.radius
            if xz_dist(pos, self.start) > radius and xz_dist(pos, self.end) > radius:
                raise Interrupt(f"{xz_dist(pos, self.start):.0f} blocks from the farm")
        self.last_pos = pos
        if self.slot is not None and now - self.last_slot_check > 1.0:
            self.last_slot_check = now
            sel = selected_slot()
            if sel is not None and sel != self.slot:
                raise Interrupt(f"held hotbar slot changed {self.slot} -> {sel}")
        if now - self.last_garden_check > 2.0:
            self.last_garden_check = now
            lines = bzauto.scoreboard_lines()
            if not lines or any("garden" in l.lower() or "plot" in l.lower() for l in lines):
                self.garden_seen = now          # (no scoreboard at all = can't tell: don't alarm)
            elif now - self.garden_seen > GARDEN_GRACE and not self.warping:
                raise Interrupt("not in the Garden any more: " + " | ".join(lines[:4]))
            self.check_pests(lines)

    def check_pests(self, lines):
        n = 0
        for l in lines:
            g = re.search(r"ൠ\s*x?\s*(\d+)", l) or re.search(r"pests?\W*(\d+)", l, re.I)
            if g:
                n = max(n, int(g.group(1)))
        self.plot_name, self.plot_pests = parse_plot_line(lines)
        if PEST_TAB:
            tab = parse_pests_tab(tab_lines())
            if tab["alive"] is not None:
                n = tab["alive"]
            self.pest_plots = tab["plots"]
            self.spray = tab["spray"]
        self.pests = n
        hunts = PEST_KILL and self.probe is not None and self.vacuum_slot() is not None
        if n >= PEST_WARN and not hunts and time.time() - self.pest_said > 600:
            self.pest_said = time.time()
            say(f"§e{n} pests in the Garden: from 4 your Farming Fortune drops (8 = -75%). Kill them with a vacuum.")

    def wait_until_quiet(self):
        """You're using the game: wait until you've left it alone for USER_QUIET s with no menu open.
        END still stops; DMs / staff in chat still raise the alarm."""
        release_all()
        say(f"§7You're using the game; farm paused. It carries on {USER_QUIET:.0f}s after you stop.")
        self.mouse = None
        while time.time() - self.user_at < USER_QUIET:
            try:
                self.pump()
            except UserActive:
                pass                                   # (user_at is updated)
            mp = self.gui.mouse_pos()
            if mp not in (None, "away"):
                if self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE:
                    self.user_at = time.time()
                self.mouse = mp
            if self.gui.screen() is not None:
                self.user_at = time.time()
            time.sleep(0.2)
        self.expect = None                             # re-place: from where you are (rows) or the farm start
        self.last_pos = None
        self.mouse = None
        say("§7Carrying on.")

    # ---------------- camera, movement
    def verify_rot(self):
        """Before the farm turns the camera itself: was it turned by someone else since the farm last set it?"""
        if self.expect is None:
            return
        rot = m.player_orientation()
        off = max(ang_diff(rot[0], self.expect[0]), abs(rot[1] - self.expect[1]))
        if off > WATCH_LOOK:
            if time.time() - self.user_at < USER_RECENT:
                raise UserActive()                     # you were just using the game: that was you, pause
            raise Interrupt(f"camera moved {off:.0f} degrees by someone else")

    def set_rotation(self, yaw, pitch, smooth=True):
        self.verify_rot()
        if smooth:
            curve_turn(yaw, pitch, self.sleep_plain)
        micro_turn(yaw, pitch)                              # small corrections: an eased nudge, not a slide
        self.expect = tuple(m.player_orientation())

    def look(self, yaw, pitch):
        """A curved, human-timed turn (bzauto.curve_turn) that the watchdog knows we made."""
        curve_turn(yaw, max(-89.0, min(89.0, pitch)), self.sleep_plain)
        self.expect = tuple(m.player_orientation())

    def sleep_plain(self, secs):
        end = time.time() + secs
        while time.time() < end:
            self.pump()
            time.sleep(0.02)

    def farm_rotation(self):
        dy = 0.0 if self.rows else DRIFT[0]                # rows: you strafe 94 blocks; 0.5 deg off = 0.8 blocks off
        return (self.base_rot[0] + random.uniform(-dy, dy),
                max(-90.0, min(90.0, self.base_rot[1] + random.uniform(-DRIFT[1], DRIFT[1]))))

    def press_dir(self, d, on):
        (m.player_press_left if d == "left" else m.player_press_right)(on)

    def rewarp(self, why):
        release_all()
        log(f"rewarp ({why})")
        self.sleep(human(0.25, 0.9))
        pos = tuple(m.player().position)
        if FLY_TO_START and self.rows and self.probe is not None and xz_dist(pos, self.start) < 2 * PLOT_SIZE:
            self.last_pos = pos                     # in the Garden near the farm: fly back, no warp
            self.go_to_start()
        elif xz_dist(pos, self.start) > 1.0:
            self.warping = True
            try:
                landed = False
                for attempt in range(2):
                    before = tuple(m.player().position)
                    m.execute(WARP_CMD)
                    end = time.time() + WARP_TIMEOUT
                    while time.time() < end:
                        self.pump()
                        self.expect = None              # the warp may set the camera
                        p = tuple(m.player().position)
                        if math.dist(p, before) > 3.0 or xz_dist(p, self.start) < START_RADIUS:
                            landed = True
                            break
                        time.sleep(0.1)
                    if landed:
                        break
                    self.sleep(human(1.0, 2.0))
                if not landed:
                    raise Interrupt(f"{WARP_CMD} didn't move you")
                self.sleep_plain(human(0.6, 1.2))       # let the chunk and position settle
                p = tuple(m.player().position)
                if xz_dist(p, self.start) > 2 * PLOT_SIZE:
                    raise Interrupt(f"{WARP_CMD} landed {xz_dist(p, self.start):.0f} blocks from the farm start. "
                                    f"Set your Garden spawn on the farm start.")
                off = xz_dist(p, self.start)
                if off > START_RADIUS and off <= WALK_TO_START_MAX and abs(p[1] - self.start[1]) < 1.5:
                    log(f"{WARP_CMD} landed {off:.1f} blocks from the farm start: walking there")
                    self.warping = False
                    self.land()
                    if not self.walk_to(self.start[0], self.start[2], tol=0.3):
                        raise Interrupt(f"couldn't walk onto the farm start ({self.start[0]:.1f} {self.start[2]:.1f})")
                elif off > START_RADIUS and FLY_TO_START and self.probe is not None:
                    log(f"{WARP_CMD} landed {off:.0f} blocks from the farm start: flying there")
                    self.last_pos = p
                    self.warping = False
                    self.go_to_start()
                elif off > START_RADIUS:
                    raise Interrupt(f"{WARP_CMD} landed {off:.0f} blocks from the farm start. Stand on the start "
                                    f"({self.start[0]:.1f} {self.start[2]:.1f}) and run \\farm auto again: it sets "
                                    f"your Garden spawn there (/setspawn).")
            finally:
                self.last_pos = tuple(m.player().position)
                self.warping = False
        self.land()
        self.rewarps += 1
        self.last_rewarp = time.time()
        self.left_end = False
        self.dir = self.first_dir
        self.col_i = 0
        self.lane_drift = 0.0
        self.set_rotation(*self.farm_rotation())
        if self.slot is not None and selected_slot() != self.slot:
            m.player_inventory_select_slot(self.slot)
        self.sleep(human(0.15, 0.5))

    def segment(self, minutes):
        """Farm for `minutes` (ends earlier on an order fill after SEGMENT_EARLY, or a full inventory)."""
        t0 = time.time()
        end = t0 + minutes * 60
        pos = tuple(m.player().position)
        if self.expect is None or xz_dist(pos, self.start) > self.radius:
            if not self.resume_in_place():
                self.rewarp("start")
        else:
            self.set_rotation(*self.expect, smooth=False)
        self.attacking = None
        self.guard_attack()
        self.press_dir(self.dir, True)
        lane_t = time.time()
        lane_y = m.player().position[1]
        falling = False
        self.hist.clear()
        why = "time"
        try:
            while True:
                now = time.time()
                if now >= end:
                    break
                if self.t is not None and self.t.wake and now - t0 > SEGMENT_EARLY * 60:
                    why = "an order filled"
                    break
                if MAX_HOURS and self.run_secs() > MAX_HOURS * 3600:
                    why = "hours"
                    break
                if self.hunt_due():
                    why = "pests"
                    break
                self.pump()
                self.check()
                if now - self.last_inv_check > 1.0:
                    self.last_inv_check = now
                    if self.inventory_full():
                        why = "inventory"
                        break
                p = tuple(m.player().position)
                self.guard_attack()
                if self.rows and self.cols and p[1] < self.start[1] - FALL_STOP \
                        and math.floor(p[self.col_axis]) in self.cols:
                    raise Interrupt(f"fell below the farm at {p[0]:.1f} {p[1]:.1f} {p[2]:.1f} (a hole?): "
                                    f"fill it and till it again")
                self.hist.append((now, p))
                while self.hist and now - self.hist[0][0] > STUCK_SECS:
                    self.hist.popleft()
                if xz_dist(p, self.end) > END_RADIUS + 2 or abs(p[1] - self.end[1]) > 3:
                    self.left_end = True               # (a farm can start next to where it ends)
                if not self.cols and self.left_end and xz_dist(p, self.end) < END_RADIUS \
                        and abs(p[1] - self.end[1]) < 1.5:
                    self.lost_in_row = 0
                    self.lanes += 1
                    self.rewarp("farm done")
                    self.attacking = None
                    self.guard_attack()
                    self.press_dir(self.dir, True)
                    lane_t, lane_y, falling = time.time(), m.player().position[1], False
                    self.hist.clear()
                    continue
                if now - max(self.last_rewarp, self.last_lane_t) > LOST_MIN * 60:
                    self.lost_in_row += 1
                    if self.lost_in_row >= LOST_LIMIT:
                        raise Interrupt(f"no lane of the farm finished in {LOST_MIN:.0f} min, {LOST_LIMIT} times running")
                    self.rewarp("lost")
                    self.attacking = None
                    self.guard_attack()
                    self.press_dir(self.dir, True)
                    lane_t, lane_y, falling = time.time(), m.player().position[1], False
                    self.hist.clear()
                    continue
                if not self.step:                          # drop mode: fell into the next lane -> turn round
                    if p[1] < lane_y - DROP_FALL:
                        falling = True
                    if falling and len(self.hist) > 2 and abs(self.hist[-3][1][1] - p[1]) < 0.05:
                        self.next_lane(forward=False)
                        lane_t, lane_y, falling = time.time(), p[1], False
                        self.hist.clear()
                        continue
                stuck = (now - lane_t > LANE_GRACE and self.hist and now - self.hist[0][0] >= STUCK_SECS * 0.9
                         and xz_dist(self.hist[0][1], p) < STUCK_MOVE)
                if self.rows and not stuck and now - lane_t > LANE_GRACE:
                    if self.span:                          # we know where the rows end: stop by position
                        left = self.lane_left(p)
                        speed = (xz_dist(self.hist[0][1], p) / max(0.05, now - self.hist[0][0])) if self.hist else 0.0
                        stuck = left <= ROW_STOP_EARLY + speed * ROW_STOP_REACT
                    else:
                        stuck = row_ended(m.getblock, p, strafe_axis(self.base_rot[0], self.dir), self.crop_blocks)
                if self.cols:
                    self.track_drift(p)
                if stuck and not falling and self.cols and self.col_i >= len(self.cols) - 1:
                    self.end_lane_log()
                    self.lost_in_row = 0
                    self.lanes += 1
                    self.rewarp("farm done")
                    self.attacking = None
                    self.guard_attack()
                    self.press_dir(self.dir, True)
                    lane_t, lane_y, falling = time.time(), m.player().position[1], False
                    self.hist.clear()
                    continue
                if stuck and not falling:
                    self.next_lane(forward=self.step > 0)
                    lane_t, lane_y = time.time(), m.player().position[1]
                    self.hist.clear()
                time.sleep(0.03)
        finally:
            release_all()
            self.farm_secs += time.time() - t0
        return why

    def lane_sign(self):
        v = strafe_axis(self.base_rot[0], self.dir)
        return v[0] if self.lane_axis == 0 else v[1]

    def lane_left(self, p):
        """Rows mode with a known span: blocks left to the last crop's centre on this lane (negative = past it)."""
        sign = self.lane_sign()
        target = self.span[1] if sign > 0 else self.span[0]
        return (target - p[self.lane_axis]) * sign

    def resume_in_place(self):
        """Rows with a column list: after a pause (or a trade cycle), carry on from where you stand instead of
        warping back to the start. Lane i = column i at a fixed x: take the column nearest your x, line up on it with
        WASD and finish that lane in its own direction. False when you're not on the field (then it warps)."""
        if not self.cols or not self.span:
            return False
        p = tuple(m.player().position)
        lo, hi = sorted(self.span)
        lane_pos = p[self.lane_axis]
        if not (lo - 1.5 <= lane_pos <= hi + 1.5) or not (-0.5 <= p[1] - self.start[1] <= 1.3):
            return False
        i = min(range(len(self.cols)), key=lambda k: abs(self.col_centre(k) - p[self.col_axis]))
        if abs(self.col_centre(i) - p[self.col_axis]) > 1.2:
            return False
        lane_pos = min(hi, max(lo, lane_pos))
        tx, tz = (self.col_centre(i), lane_pos) if self.col_axis == 0 else (lane_pos, self.col_centre(i))
        release_all()
        self.set_rotation(*self.farm_rotation())             # face the farm first, so WASD line up the right way
        if not line_up(tx, tz, tol=0.12):
            return False
        self.col_i = i
        self.dir = self.first_dir if i % 2 == 0 else ("left" if self.first_dir == "right" else "right")
        self.left_end = True
        self.lane_drift = 0.0
        self.last_pos = tuple(m.player().position)
        self.last_lane_t = time.time()
        log(f"resuming in place: lane {i + 1}/{len(self.cols)} (column {self.cols[i]}), going {self.dir}")
        say(f"§7Carrying on from lane {i + 1}/{len(self.cols)}.")
        return True

    def col_centre(self, i=None):
        return self.cols[self.col_i if i is None else i] + 0.5

    def track_drift(self, p):
        """Rows: note how far off the column's x you are (for the lane log). No W/S corrections mid-lane: with the
        yaw held exactly you don't drift (lane 1 in game: 0.01), and W held through one of the loop's slow moments
        pushed you a whole column over. The x is fixed at each lane end instead (row_step)."""
        self.lane_drift = max(self.lane_drift, abs(p[self.col_axis] - self.col_centre()))

    def end_lane_log(self):
        if LOG_LANES and self.cols:
            p = m.player().position
            log(f"lane {self.col_i + 1}/{len(self.cols)} (column {self.cols[self.col_i]}) ended at "
                f"{p[0]:.2f} {p[2]:.2f}, worst drift {self.lane_drift:.2f}")
        self.lane_drift = 0.0

    def back_into_lane(self, tol=0.4):
        """At a lane's end, get onto the last crop: strafe on if it stopped short (sneaking, so it can't slide off
        the rows), back if it slid past. Before a beam jump tol is tight: you're 0.6 wide, and if you overlap the
        next row, the post on the beam there blocks the jump (the end rows have no posts)."""
        time.sleep(0.15)                                    # let the slide finish
        for _ in range(3):
            left = self.lane_left(m.player().position)
            if -tol <= left <= tol:
                return
            d = self.dir if left > 0 else ("left" if self.dir == "right" else "right")
            stop = min(0.15, tol * 0.5)
            m.player_press_sneak(True)
            self.press_dir(d, True)
            end = time.time() + 2.5
            try:
                while time.time() < end:
                    left = self.lane_left(m.player().position)
                    if (left <= stop) if d == self.dir else (left >= -stop):
                        break
                    time.sleep(0.02)
            finally:
                self.press_dir(d, False)
                m.player_press_sneak(False)
            time.sleep(0.12)

    def attack_ok(self):
        """True when the crosshair is on a crop (or we can't tell). Anything else under it while attack is held gets
        dug: farmland, dirt, the floor under the water."""
        if not DIG_GUARD or not self.crop_blocks:
            return True
        try:
            tb = m.player_get_targeted_block(6)
        except Exception:
            return True
        return tb is not None and block_id(tb.type) in self.crop_blocks

    def guard_attack(self):
        """Hold attack while on a crop, let go elsewhere (called every loop turn while strafing a lane)."""
        want = self.attack_ok()
        if want != getattr(self, "attacking", None):
            m.player_press_attack(want)
            self.attacking = want

    def stop_attack(self):
        m.player_press_attack(False)
        self.attacking = False

    def next_lane(self, forward):
        self.press_dir(self.dir, False)
        self.stop_attack()                                 # no attack through the step: the guard re-presses it
        self.end_lane_log()
        self.lanes += 1
        self.last_lane_t = time.time()
        self.lost_in_row = 0
        if self.rows and self.span:
            jump_next = bool(self.cols) and self.col_i + 1 < len(self.cols) and \
                abs(self.cols[self.col_i + 1] - self.cols[self.col_i]) > 1
            self.back_into_lane(tol=0.12 if jump_next else 0.4)
        if forward and self.rows:
            self.row_step()
        elif forward:
            a = tuple(m.player().position)
            m.player_press_forward(True)
            end = time.time() + self.step / 4.0 + STEP_TIMEOUT
            while time.time() < end and xz_dist(tuple(m.player().position), a) < self.step - 0.15:
                self.pump()
                self.check()
                time.sleep(0.02)
            m.player_press_forward(False)
        self.last_pos = tuple(m.player().position)         # we moved ourselves (the step doesn't run the watchdog)
        self.dir = "right" if self.dir == "left" else "left"
        if random.random() < DRIFT_CHANCE:                 # now and then a slightly different angle, never a snap
            self.set_rotation(*self.farm_rotation(), smooth=False)
        time.sleep(human(0.03, 0.12))
        self.press_dir(self.dir, True)

    def row_step(self):
        """Rows mode: walk forward into the next crop column, jumping a beam on the way, and stop on its centre.
        With the column list (\\farm auto) it checks by position that you really are in the next column, and
        retries a failed beam jump (twice) before stopping with an alarm: never re-farm the same strip."""
        f = facing_axis(self.base_rot[0])
        along = lambda q: q[0] * f[0] + q[2] * f[1]
        p = tuple(m.player().position)
        if self.cols and self.col_i + 1 < len(self.cols):    # we know the columns: go to the next one by position
            a, b = self.cols[self.col_i], self.cols[self.col_i + 1]
            jump = abs(b - a) > 1
            wade = jump and self.water_gap(a, b)
            target = along(((b + 0.5, 0, 0) if self.col_axis == 0 else (0, 0, b + 0.5)))
            back_to = along(((a + 0.5, 0, 0) if self.col_axis == 0 else (0, 0, a + 0.5)))
            for attempt in range(3 if jump else 2):
                self.step_once(target, jump, along, wade=wade)
                now_col = math.floor(m.player().position[self.col_axis])
                if now_col == b:
                    self.col_i += 1
                    if LOG_LANES and (jump or attempt):
                        how = " through the water" if wade else " over the beam" if jump else ""
                        log(f"rows: into column {b}{how}{f' (try {attempt + 1})' if attempt else ''}")
                    return
                q = m.player().position
                log(f"rows: step into column {b} didn't make it: at {q[0]:.2f} {q[1]:.2f} {q[2]:.2f} "
                    f"(column {now_col}); retrying")
                if now_col != a:                            # somewhere odd: get back to where we came from
                    self.step_once(back_to, False, along)
                self.back_into_lane(tol=0.12)
                self.sleep(human(0.2, 0.5))
            q = m.player().position
            raise Interrupt(f"couldn't get {'over the beam ' if jump else ''}into column {b} "
                            f"(stuck at {q[0]:.1f} {q[2]:.1f})")
        got = next_row(m.getblock, p, f, self.crop_blocks)
        if got is None:
            log(f"rows: no crop column within {ROW_STEP_MAX} blocks ahead of {p[0]:.1f} {p[2]:.1f}; stepping 1")
            target, jump = along((math.floor(p[0]) + 0.5 + f[0], 0, math.floor(p[2]) + 0.5 + f[1])), False
        else:
            (tx, tz), jump = got
            target = along((tx, 0, tz))
        self.step_once(target, jump, along)

    def water_gap(self, a, b):
        """True when every column between a and b is open water with nothing over it (the beams taken out)."""
        try:
            p = m.player().position
            y = math.floor(self.start[1])                  # the farmland layer (your feet are 15/16 above it)
            lane = math.floor(p[self.lane_axis])
            for c in range(min(a, b) + 1, max(a, b)):
                x, z = (c, lane) if self.col_axis == 0 else (lane, c)
                if block_id(m.getblock(x, y, z)) != "water" or block_id(m.getblock(x, y + 1, z)) not in PASSABLE:
                    return False
            return True
        except Exception:
            return False

    def wade_over(self, target, along):
        """Cross open water: walk in (a jump from the farmland lands hard enough to trample the far side to dirt),
        then hold jump against the far edge to climb out, and let go of it once up (one hold: a double tap flies)."""
        p = m.player().position
        sign = 1 if target >= along(p) else -1
        key = m.player_press_forward if sign > 0 else m.player_press_backward
        jumping = False
        key(True)
        end = time.time() + STEP_TIMEOUT + abs(target - along(p)) / 2.0 + 1.5
        try:
            while time.time() < end:
                q = m.player().position
                low = q[1] < self.start[1] - 0.25             # in the water (feet ~0.94 under the farm)
                if low != jumping:                         # hold jump to climb out; let go as you rise (the climb
                    m.player_press_jump(low)               # carries you up): held on the farmland it would hop,
                    jumping = low                          # and that landing tramples
                if q[1] >= self.start[1] - 0.05 and along(q) * sign >= target * sign - 0.7:
                    break
                if not jumping:
                    self.pump()                            # (no slow checks while jump is held)
                time.sleep(0.02 if not jumping else 0.01)
        finally:
            key(False)
            m.player_press_jump(False)
        time.sleep(human(0.1, 0.25))

    def step_once(self, target, jump, along, wade=False):
        """One step to `target` (a position along the facing axis). A beam: walk and jump until you're down in the
        next column (sneaking would stop you at the beam's edge). Open water (no beam): wade through. Then, and for
        a plain one-block step, sneak onto the centre: ~1.3 blocks/s, so it stops where it should. At full speed it
        overshot and went back and forth. Attack stays off through the step (guard_attack turns it back on)."""
        self.stop_attack()
        if wade:
            self.wade_over(target, along)
        elif jump:
            p = tuple(m.player().position)
            sign = 1 if target >= along(p) else -1
            key = m.player_press_forward if sign > 0 else m.player_press_backward
            key(True)
            m.player_press_jump(True)
            end = time.time() + STEP_TIMEOUT + abs(target - along(p)) / 3.0
            try:
                while time.time() < end:
                    q = m.player().position
                    a = along(q) * sign
                    if a > target * sign - 1.0:            # over the beam: no more jumps
                        m.player_press_jump(False)
                    if a >= target * sign - 0.2 and q[1] < self.start[1] + 0.3:    # past it and down
                        break
                    self.pump()
                    time.sleep(0.02)
            finally:
                key(False)
                m.player_press_jump(False)
            time.sleep(human(0.15, 0.3))                    # land
        elif abs(target - along(m.player().position)) > 1.6:   # a long way (not a column step): walk most of it
            self.walk_along(target - math.copysign(0.6, target - along(m.player().position)), along)
        self.sneak_onto(target, along, COL_STEP_TOL if self.cols else ROW_STEP_SLACK)

    def walk_along(self, target, along, secs=4.0):
        p = m.player().position
        sign = 1 if target >= along(p) else -1
        key = m.player_press_forward if sign > 0 else m.player_press_backward
        key(True)
        end = time.time() + secs
        try:
            while time.time() < end and along(m.player().position) * sign < target * sign:
                self.pump()
                time.sleep(0.02)
        finally:
            key(False)

    def sneak_onto(self, target, along, tol, secs=3.0):
        """Sneak W/S until within `tol` of `target` along the facing axis. Polls only the position (no slow
        checks in between, which let you slide past)."""
        held = None
        m.player_press_sneak(True)
        try:
            end = time.time() + secs
            while time.time() < end:
                err = target - along(m.player().position)
                if abs(err) <= tol:
                    break
                want = "forward" if err > 0 else "backward"
                if want != held:
                    if held:
                        getattr(m, f"player_press_{held}")(False)
                    getattr(m, f"player_press_{want}")(True)
                    held = want
                time.sleep(0.01)
        finally:
            if held:
                getattr(m, f"player_press_{held}")(False)
            m.player_press_sneak(False)
        time.sleep(human(0.04, 0.1))

    # ---------------- pests
    def vacuum_slot(self):
        try:
            return next((sl.index for sl in self.gui.inventory() if sl.index <= 8 and "VACUUM" in (sl.sb_id or "")), None)
        except Exception:
            return None

    def vacuum_range(self):
        try:
            sid = next((sl.sb_id for sl in self.gui.inventory() if sl.index <= 8 and "VACUUM" in (sl.sb_id or "")), "")
        except Exception:
            sid = ""
        return VACUUM_RANGES.get(sid, VACUUM_RANGE)

    def hunt_due(self):
        if not PEST_KILL or self.probe is None or self.pests < PEST_KILL_AT or time.time() < self.hunt_after:
            return False
        if self.vacuum_slot() is None:
            if not self.no_vac_said:
                self.no_vac_said = True
                say("§ePests to kill, but no vacuum in your hotbar (SkyMart Vacuum / InfiniVacuum). Not hunting.")
            self.hunt_after = time.time() + HUNT_RETRY_SECS
            return False
        return True

    def eye(self):
        x, y, z = m.player().position
        return (x, y + 1.62, z)

    def find_pests(self):
        """Pest positions (aim points), nearest first. A name tag within 2.5 blocks of a body is the same pest."""
        bodies, tags = [], []
        for st in self.probe.stands(PEST_SCAN):
            kind = is_pest(st)
            x, y, z = st["pos"]
            if kind == "body":
                bodies.append((x, y + PEST_AIM_DY, z))
            elif kind == "tag":
                tags.append((x, y, z))
        pts = bodies + [t for t in tags if all(math.dist(t, b) > 2.5 for b in bodies)]
        mobs_fn = getattr(self.probe, "mobs", None)
        if mobs_fn is not None:                            # V5: the Silverfish / Bat inside the rig is the real target
            try:
                mobs = [(x, y + h * 0.5, z) for x, y, z, h in mobs_fn(PEST_SCAN)]
            except Exception:
                mobs = []
            pts = mobs + [q for q in pts if all(math.dist(q, b) > 2.5 for b in mobs)]
        e = self.eye()
        return sorted(pts, key=lambda q: math.dist(q, e))

    def start_trip(self):
        """Pick this trip's habits: how far down you look while flying, how sloppy a heading you accept, when you
        let go of W. Picked per trip, so no two flights look the same."""
        self.cruise_pitch = random.uniform(*CRUISE_PITCH)
        self.look_slop = random.uniform(*LOOK_SLOP)
        self.coast = random.uniform(*COAST)
        self.next_look = 0.0
        self.trip_prev = None

    def move_toward(self, target, near, dt, aim=False):
        """One frame of flying toward `target`. The camera is NOT glued to the target: you look roughly where you're
        going at a normal "looking ahead" pitch and correct the heading now and then with a curved turn, like a
        player. With aim=True (a pest), the last AIM_NEAR blocks aim at it, again by separate turns. W is let go
        a little early so you drift in. True once within `near` blocks."""
        e = self.eye()
        dx, dy, dz = target[0] - e[0], target[1] - e[1], target[2] - e[2]
        horiz = math.hypot(dx, dz)
        d = math.dist(e, target)
        if d <= near:
            m.player_press_forward(False)
            m.player_press_jump(False)
            m.player_press_sneak(False)
            return True
        now = time.time()
        speed = 0.0
        if self.trip_prev is not None:
            pt, pe = self.trip_prev
            speed = math.hypot(e[0] - pe[0], e[2] - pe[2]) / max(0.01, now - pt)
        self.trip_prev = (now, e)
        want_yaw = -math.degrees(math.atan2(dx, dz))
        aiming = aim and d < AIM_NEAR
        want_pitch = -math.degrees(math.atan2(dy, horiz)) if aiming else self.cruise_pitch
        slop = AIM_SLOP if aiming else self.look_slop
        y0, p0 = m.player_orientation()
        off_yaw = ang_diff(y0, want_yaw)
        if horiz > 1.0 and (off_yaw > slop or abs(p0 - want_pitch) > slop * 1.5) and now >= self.next_look:
            if off_yaw > 50:
                m.player_press_forward(False)              # a big turn: stop pushing forward while you turn
            jitter = 0.6 if aiming else 1.5
            self.look(want_yaw + random.gauss(0.0, jitter), want_pitch + random.gauss(0.0, jitter))
            self.next_look = time.time() + human(*LOOK_EVERY) * (0.5 if aiming else 1.0)
        facing = ang_diff(m.player_orientation()[0], want_yaw) < 40
        coasting = horiz < self.coast and speed > 2.0
        m.player_press_forward(facing and horiz > near * 0.6 and not coasting)
        want = target[1] - 1.62 + 0.3                       # feet a little below the target: eyes level with it
        y = m.player().position[1]
        m.player_press_jump(y < want - 0.5)
        m.player_press_sneak(y > want + 0.5)
        return False

    def fly(self, on):
        """Double-tap jump until flight is on/off. False if the game won't let you fly."""
        for _ in range(4):
            st = self.probe.player_state()
            if st["flying"] == on:
                return True
            if on and not st["mayfly"]:
                return False
            for _tap in range(2):                    # each press/release spans 1-2 ticks, both inside the 7-tick window
                m.player_press_jump(True)
                time.sleep(human(0.06, 0.09))
                m.player_press_jump(False)
                time.sleep(human(0.06, 0.09))
            self.sleep(human(0.3, 0.45))
        return self.probe.player_state()["flying"] == on

    def land(self):
        """Flying after a warp (or you left flight on): switch it off and wait to touch down."""
        if self.probe is None or not self.probe.player_state()["flying"]:
            return
        self.warping = True                    # (falling a few blocks isn't a teleport)
        try:
            self.fly(False)
            end = time.time() + 4.0
            while time.time() < end and not self.probe.player_state()["ground"]:
                self.sleep_plain(0.1)
        finally:
            self.last_pos = tuple(m.player().position)
            self.warping = False

    def climb(self, y, secs=4.0):
        end = time.time() + secs
        m.player_press_jump(True)
        try:
            while time.time() < end and m.player().position[1] < y:
                self.sleep(0.03)
        finally:
            m.player_press_jump(False)

    def chase(self, first):
        """Fly to one pest and vacuum it. True when it's gone."""
        last = first
        t0 = time.time()
        prev = time.time()
        best = (time.time(), math.dist(self.eye(), first))
        sucking = 0.0
        reach = self.vacuum_range()
        self.start_trip()
        while time.time() - t0 < CHASE_SECS:
            self.pump()
            self.check()
            now = time.time()
            dt = max(0.01, now - prev)
            prev = now
            pts = [q for q in self.find_pests() if math.dist(q, last) < 6.0]
            if not pts:
                return sucking > 0.2 or math.dist(self.eye(), last) <= reach + 1   # gone (killed)
            cur = min(pts, key=lambda q: math.dist(q, last))
            last = cur
            e = self.eye()
            d = math.dist(e, cur)
            if d <= reach:
                # V5: in range, stop and hold right click; turn only when the pest is PEST_TURN degrees off the aim
                for press in (m.player_press_forward, m.player_press_jump, m.player_press_sneak):
                    press(False)
                want = (-math.degrees(math.atan2(cur[0] - e[0], cur[2] - e[2])),
                        -math.degrees(math.atan2(cur[1] - e[1], math.hypot(cur[0] - e[0], cur[2] - e[2]))))
                y0, p0 = m.player_orientation()
                if math.hypot(ang_diff(y0, want[0]), p0 - want[1]) >= PEST_TURN or not sucking:
                    self.look(want[0] + random.gauss(0.0, 1.5), want[1] + random.gauss(0.0, 1.5))
                m.player_press_use(True)
                sucking += dt
                if sucking > 3.0 and reach > 3.0:          # still alive: the range guess is too long, close in
                    reach, sucking = reach * 0.7, 0.01
            else:
                m.player_press_use(False)
                self.move_toward(cur, reach * 0.8, dt, aim=d < reach + 3)
            if d < best[1] - 0.5:
                best = (now, d)
            elif now - best[0] > 2.5 and d > reach:      # not getting closer: something's in the way
                m.player_press_use(False)
                m.player_press_forward(False)
                self.climb(m.player().position[1] + 3, 1.5)
                best = (time.time(), d)
            time.sleep(0.03)
        return False

    def fly_to_point(self, target, near=3.0, secs=20.0):
        end = time.time() + secs
        prev = time.time()
        self.start_trip()
        try:
            while time.time() < end:
                self.pump()
                self.check()
                now = time.time()
                if self.move_toward(target, near, max(0.01, now - prev)):
                    return True
                prev = now
                time.sleep(0.03)
            return False
        finally:
            for press in (m.player_press_forward, m.player_press_jump, m.player_press_sneak):
                press(False)

    def walk_to(self, x, z, tol=0.2, secs=8.0):
        """Walk to (x, z): turn toward it with a curved turn (a varied, everyday pitch), walk, and for the last
        metre line up with WASD while sneaking, as a player does, instead of swinging the camera at the spot."""
        end = time.time() + secs
        pitch = random.uniform(15.0, 45.0)
        try:
            while time.time() < end:
                p = m.player().position
                dx, dz = x - p[0], z - p[2]
                d = math.hypot(dx, dz)
                if d <= tol:
                    return True
                if d > 1.3:
                    yaw = -math.degrees(math.atan2(dx, dz))
                    off = ang_diff(yaw, m.player_orientation()[0])
                    if off > 25:
                        if off > 60:
                            m.player_press_forward(False)
                        self.look(yaw + random.gauss(0.0, 2.0), pitch + random.gauss(0.0, 2.0))
                    for press in (m.player_press_left, m.player_press_right, m.player_press_backward):
                        press(False)
                    m.player_press_sneak(False)
                    m.player_press_forward(True)
                else:
                    nudge_keys(dx, dz, m.player_orientation()[0], tol)
                self.pump()
                time.sleep(0.03)
            return False
        finally:
            for press in (m.player_press_forward, m.player_press_backward, m.player_press_left,
                          m.player_press_right, m.player_press_sneak):
                press(False)

    def go_to_start(self):
        """Get onto the farm start from anywhere in the Garden: fly over to it, land, then walk the last bit."""
        sx, sy, sz = self.start
        p = m.player().position
        if xz_dist(p, self.start) > START_RADIUS or abs(p[1] - sy) > 2.5:
            if self.probe is None:
                raise Interrupt(f"can't fly to the farm start ({sx:.0f} {sy:.0f} {sz:.0f}); stand on it and start again")
            self.hunting = True                     # (the watchdog allows flying speeds and distances)
            try:
                if not self.fly(True):
                    raise Interrupt(f"couldn't switch flying on to reach the farm start ({sx:.0f} {sy:.0f} {sz:.0f})")
                cruise = sy + random.uniform(3.5, 6.5)       # climb on the way, not straight up first
                if not self.fly_to_point((sx, cruise + 1.62, sz), near=1.2, secs=45.0):
                    raise Interrupt(f"couldn't fly to the farm start ({sx:.0f} {sy:.0f} {sz:.0f})")
            finally:
                self.hunting = False
        self.land()
        if not self.walk_to(sx, sz):
            raise Interrupt(f"couldn't walk onto the farm start ({sx:.1f} {sz:.1f})")
        self.last_pos = tuple(m.player().position)
        self.dir = self.first_dir
        self.set_rotation(*self.farm_rotation())
        if self.slot is not None and selected_slot() != self.slot:
            m.player_inventory_select_slot(self.slot)

    def plot_centre(self, pos=None):
        p = pos if pos is not None else self.start
        return tuple(round(v / PLOT_SIZE) * PLOT_SIZE for v in (p[0], p[2]))

    def tp_plot(self, plot):
        """/tptoplot <plot> (V5 PestKiller.findNewPlot). True once you've moved there."""
        release_all()
        before = tuple(m.player().position)
        self.warping = True
        try:
            log(f"/tptoplot {plot}")
            m.execute(f"/tptoplot {plot}")
            end = time.time() + WARP_TIMEOUT
            moved = False
            while time.time() < end:
                self.sleep_plain(0.2)
                if xz_dist(m.player().position, before) > 8:
                    moved = True
                    break
            self.sleep_plain(human(0.4, 0.8))
        finally:
            self.warping = False
            self.last_pos = tuple(m.player().position)
            self.expect = tuple(m.player_orientation())
        return moved

    def hunt(self):
        vac = self.vacuum_slot()
        release_all()
        say(f"§7{self.pests} pests: hunting them.")
        self.hunting = True
        killed = 0
        try:
            m.player_inventory_select_slot(vac)
            self.slot = vac
            self.sleep(human(0.2, 0.5))
            if not self.fly(True):
                say("§eCan't fly here, so it can't reach the pests. Not hunting for a while.")
                self.hunt_after = time.time() + 1800
                return
            top = max(self.start[1], self.end[1]) + HUNT_HEIGHT
            self.climb(top)
            end = time.time() + HUNT_MAX_SECS
            misses = 0
            looked = False
            tried = set()                          # infested plots already teleported to (V5 visitedPlots)
            plot_until = 0.0
            while time.time() < end and misses < 3:
                pests = self.find_pests()
                if pests and time.time() > plot_until and plot_until and self.pest_plots:
                    pests = []                     # V5: PLOT_TIMEOUT on one plot, then the next
                if not pests:
                    self.check_pests(bzauto.scoreboard_lines())
                    if self.pests == 0:
                        break
                    nxt = next((p for p in self.pest_plots if p not in tried and p != self.plot_name), None)
                    if nxt is not None:
                        tried.add(nxt)
                        if self.tp_plot(nxt):
                            self.fly(True)
                            self.climb(m.player().position[1] + HUNT_HEIGHT)
                            top = m.player().position[1]
                            plot_until = time.time() + PLOT_TIMEOUT
                            looked = False
                        continue
                    if looked:
                        break
                    looked = True                  # look again from above the plot's middle
                    cx, cz = self.plot_centre(m.player().position if tried else None)
                    self.fly_to_point((cx, top + 1.62 + 6, cz), near=4.0)
                    continue
                if self.chase(pests[0]):
                    killed += 1
                    looked = False
                else:
                    misses += 1
                m.player_press_use(False)
        finally:
            for press in (m.player_press_use, m.player_press_forward, m.player_press_jump, m.player_press_sneak):
                press(False)
            if self.hoe_slot is not None:
                m.player_inventory_select_slot(self.hoe_slot)
            self.slot = self.hoe_slot
            self.hunting = False
        self.killed += killed
        self.hunt_after = time.time() + (HUNT_AGAIN_SECS if killed else HUNT_RETRY_SECS)
        say(f"§7Pests: killed {killed}" + ("" if killed else " (none found; it tries again in a few minutes)") + ".")
        self.hunting = True                        # (maybe on another plot: far from the farm until the warp lands)
        try:
            self.rewarp("after pests")
        finally:
            self.hunting = False

    # ---------------- V5's Sprayonator and AutoSell
    def hotbar_slot(self, id_part):
        try:
            return next((sl.index for sl in self.gui.inventory() if sl.index <= 8 and id_part in (sl.sb_id or "")), None)
        except Exception:
            return None

    def maybe_spray(self):
        """V5 trySprayonator: the plot you farm has no spray -> Sprayonator out, right click, back to the hoe."""
        if not SPRAY or self.spray_off or time.time() - self.spray_at < SPRAY_CHECK_SECS:
            return
        self.spray_at = time.time()
        if PEST_TAB:
            self.spray = parse_pests_tab(tab_lines())["spray"]
        if not self.spray or self.spray.lower() != "none":
            return
        slot = self.hotbar_slot("SPRAYONATOR")
        if slot is None:
            return
        release_all()
        log("Sprayonator: this plot has no spray")
        m.player_inventory_select_slot(slot)
        self.slot = slot
        self.sleep_plain(human(0.1, 0.2))
        self.spray_used = time.time()
        m.player_press_use(True)
        self.sleep_plain(human(0.06, 0.12))
        m.player_press_use(False)
        self.sleep_plain(human(0.1, 0.2))
        if self.hoe_slot is not None:
            m.player_inventory_select_slot(self.hoe_slot)
        self.slot = self.hoe_slot
        self.sleep_plain(human(0.25, 0.5))

    def junk_slots(self, inv=None):
        inv = self.gui.inventory() if inv is None else inv
        return [sl for sl in inv if any(j.lower() in bzgui.clean(sl.name).lower() for j in PEST_JUNK)]

    def maybe_sell_junk(self):
        """V5 AutoSell: fewer than JUNK_FREE_SLOTS free -> /trades and click each pest drop to sell it to the NPC.
        (V5 then sells the whole inventory at the Bazaar; here the trader sells crops at its own prices.)"""
        if not JUNK_SELL:
            return
        inv = self.gui.inventory()
        if 36 - len(inv) >= JUNK_FREE_SLOTS or not self.junk_slots(inv):
            return
        release_all()
        log("/trades: selling pest drops")
        m.execute("/trades")
        s = self.gui.wait_for(lambda x: x is not None and x.kind == "container" and "trade" in x.title.lower(), 4.0)
        if s is None:
            log("/trades didn't open")
            return
        sold = 0
        end = time.time() + 15
        while time.time() < end:
            s = self.gui.screen()
            if s is None:
                break
            junk = [sl for sl in s.slots if sl.index >= s.size
                    and any(j.lower() in bzgui.clean(sl.name).lower() for j in PEST_JUNK)]
            if not junk:
                break
            self.gui.click(junk[0].index)
            sold += 1
            self.sleep_plain(human(0.25, 0.55))
        if self.gui.screen() is not None:
            self.gui.close()
            self.sleep_plain(human(0.2, 0.4))
        self.junk_sold += sold
        if sold:
            say(f"§7Sold {sold} stack{'s' if sold > 1 else ''} of pest drops to /trades.")

    # ---------------- inventory, selling
    def inventory_full(self):
        inv = self.gui.inventory()
        free = 36 - len(inv)
        raw = sum(1 for sl in inv if sl.sb_id in self.crop["raw"])
        if raw >= RAW_WARN_STACKS and "raw" not in self.warned:
            self.warned.add("raw")
            say("§eRaw crops are piling up in your inventory: they aren't going to an Agronomy Sack. "
                "Without a sack the farm stops when the inventory is full.")
        return free < MIN_FREE_SLOTS

    def pull_stock(self):
        """Move the crop's compacted items from the sacks into the inventory and book them for the trader."""
        t = self.t
        if t is None or not SELL:
            return
        inv = t.inventory_counts()
        open_sell = {t.pid_of(o.name) for o in t.last_orders if o.side == "SELL" and t.is_ours(o) and not o.done}
        for pid in self.crop["sell"]:
            prod = t.products.get(pid)
            if not prod or not prod.bid:
                continue
            it = t.ledger.items.get(pid)
            if pid in open_sell or (it and (it.lot.qty > 0 or it.buy_started or it.listed)):
                continue                       # one sell offer at a time: the rest waits in the sack
            have = inv.get(pid, 0)
            room = min(MAX_PULL_STACKS, t.free_inventory_slots() - SPARE_SLOTS)
            n = min(room * t.stack(pid), int(MAX_PULL_VALUE / prod.bid),
                    int(prod.bought_week / 168 * MAX_PULL_HOURS)) - have
            moved = self.gfs(pid, n, have) if n > 0 else 0
            total = have + moved
            if total <= 0:
                continue
            # cost = what an instant sell would get, so the trader's "realised" counts only the extra the offer earns
            t.ledger.bought(pid, total, prod.bid)
            t.ledger.save()
            self.booked[pid] = self.booked.get(pid, 0) + total
            self.booked_value += total * prod.bid
            say(f"§7Handing {total:,} {t.names.get(pid, pid)} to the trader (~{fmt(total * prod.bid)} at instant-sell).")

    def gfs(self, pid, n, before):
        """/gfs <item> <n>: take n out of the sacks. Returns how many arrived in the inventory."""
        t = self.t
        for name in (pid, t.names.get(pid)):
            if not name:
                continue
            m.execute(f"/gfs {name} {n}")
            end = time.time() + 3.0
            got = 0
            while time.time() < end:
                self.sleep_plain(0.25)
                got = t.inventory_counts().get(pid, 0) - before
                if got > 0:
                    self.sleep_plain(0.4)                  # let the rest of the stacks arrive
                    return max(got, t.inventory_counts().get(pid, 0) - before)
            log(f"/gfs {name} {n}: nothing arrived")
        return 0

    # ---------------- trading
    def handoff(self):
        """One bzauto cycle. The farm stands still meanwhile; the trader owns the GUI."""
        t = self.t
        self.handoffs += 1
        self.sleep_plain(human(0.3, 0.9))
        try:
            self.pull_stock()
            t.anchor = t.last_pos = t.expect_rot = t.hotbar = None     # the watchdog starts from here
            t.mouse, t.last_watch = None, 0.0
            t.watch()
            log(f"===== handoff {self.handoffs}: trader cycle =====")
            bzauto.log(f"===== cycle (from \\farm, handoff {self.handoffs}) =====")
            t.wake = False
            try:
                t.cycle()
            except UserActive:
                t.wait_until_quiet()
                self.expect = None                 # you moved things: restart the farm from its start
            except (Stop, Interrupt):
                raise
            except Exception as e:
                bzauto.log(traceback.format_exc())
                say(f"§cTrader cycle error: {e} §7(see trader.log)")
            t.close()
        finally:
            if self.gui.screen() is not None:
                self.gui.close()
                self.sleep_plain(human(0.15, 0.35))
        self.last_pos = tuple(m.player().position)
        self.summary()

    def take_break(self, mins):
        release_all()
        say(f"§7Short break, ~{mins:.0f} min{' (the trader keeps trading)' if self.t else ''}.")
        end = time.time() + mins * 60
        if self.t is None:
            while time.time() < end:
                try:
                    self.sleep_plain(1.0)
                except UserActive:
                    self.wait_until_quiet()
        else:
            t = self.t
            while time.time() < end:
                t.anchor = t.last_pos = t.expect_rot = t.hotbar = None
                t.mouse, t.last_watch = None, 0.0
                try:
                    t.idle(max(5.0, end - time.time()), wakeable=True)
                    if time.time() < end:              # woke on a fill: run a cycle, then keep resting
                        self.handoff()
                except UserActive:
                    t.wait_until_quiet()
        self.expect = None

    # ---------------- stats
    def run_secs(self):
        return time.time() - self.t_start

    def summary(self):
        h = max(self.farm_secs / 3600, 1e-6)
        msg = (f"farmed {self.farm_secs / 60:.0f} min, {self.lanes} lanes, {self.rewarps} laps, {self.killed} pests; "
               f"handed {fmt(self.booked_value)} of crops to the trader (~{fmt(self.booked_value / h)}/h farming)")
        if self.t is not None:
            msg += f"; trader realised {fmt(self.t.ledger.realised)}"
        say("§7" + msg)
        cfg = load_config()
        cfg["last_run"] = {"at": time.strftime("%Y-%m-%d %H:%M"), "farm_min": round(self.farm_secs / 60, 1),
                           "lanes": self.lanes, "laps": self.rewarps, "booked": self.booked,
                           "booked_value": round(self.booked_value)}
        save_config(cfg)

    # ---------------- visitors
    def visit(self):
        """Serve the Garden visitors, then warp back. The trader (if any) buys missing items."""
        import visitors
        self.visit_after = time.time() + random.uniform(*VISIT_EVERY_MIN) * 60
        if self.visitors is None:
            self.visitors = visitors.Visitors(self.gui, self.sleep_plain, self.t, buy=self.t is not None)
        v = self.visitors
        n = v.waiting()
        if n == 0:
            log("visitors: none waiting (tab list)")
            return
        release_all()
        log(f"===== visitors ({n if n is not None else '?'} waiting) =====")
        self.warping = True
        try:
            v.done.clear()
            v.served = v.skipped = 0
            v.serve()
        finally:
            release_all()
            self.warping = False
            if self.gui.screen() is not None:
                self.gui.close()
            self.expect = None
            if self.hoe_slot is not None and selected_slot() != self.hoe_slot:
                m.player_inventory_select_slot(self.hoe_slot)
                self.slot = self.hoe_slot
        self.rewarp("visitors")

    # ---------------- main loop
    def run(self):
        self.t_start = time.time()
        next_break = self.farm_secs + random.uniform(*BREAK_EVERY_MIN) * 60 if BREAK_EVERY_MIN else None
        if self.slot is not None and selected_slot() != self.slot:
            m.player_inventory_select_slot(self.slot)
        self.go_to_start()
        while True:
            try:
                why = self.segment(human(SEGMENT_MIN[0], SEGMENT_MIN[1]))
            except UserActive:
                self.wait_until_quiet()
                continue
            log(f"segment over ({why})")
            if why == "pests":
                try:
                    self.hunt()
                except UserActive:
                    self.wait_until_quiet()
                except (Stop, Interrupt):
                    raise
                except Exception as e:             # a bug in hunting mustn't stop the farm: farm on without it
                    release_all()
                    log(traceback.format_exc())
                    say(f"§cPest hunt failed ({e}); hunting is off for this run. Details in farming/farm.log.")
                    self.hunt_after = float("inf")
                    if self.hoe_slot is not None:
                        m.player_inventory_select_slot(self.hoe_slot)
                    self.slot, self.hunting, self.expect = self.hoe_slot, False, None
                continue
            if why == "hours":
                say("§aTime's up.")
                break
            for extra in (self.maybe_spray, self.maybe_sell_junk):
                try:
                    extra()
                except UserActive:
                    self.wait_until_quiet()
                except (Stop, Interrupt):
                    raise
                except Exception as e:             # an extra mustn't stop the farm
                    release_all()
                    log(traceback.format_exc())
                    say(f"§c{extra.__name__} failed ({e}); see farming/farm.log.")
                    if self.gui.screen() is not None:
                        self.gui.close()
                    self.expect = None
                    if self.hoe_slot is not None:
                        m.player_inventory_select_slot(self.hoe_slot)
                        self.slot = self.hoe_slot
            if VISITORS and time.time() >= self.visit_after:
                try:
                    self.visit()
                except UserActive:
                    self.wait_until_quiet()
                except (Stop, Interrupt):
                    raise
                except Exception as e:             # a visitor bug mustn't stop the farm
                    release_all()
                    log(traceback.format_exc())
                    say(f"§cVisitors failed ({e}); visitors are off for this run. Details in farming/farm.log.")
                    self.visit_after = float("inf")
                    self.expect = None
                    try:
                        self.rewarp("after visitors failed")
                    except Interrupt:
                        raise
            if self.t is not None:
                try:
                    self.handoff()
                except UserActive:
                    self.wait_until_quiet()
            if why == "inventory" and (self.t is None or self.inventory_full()):
                say("§cInventory full and nothing more to sell: farm stopped. Do you have an Agronomy Sack?")
                break
            if next_break is not None and self.farm_secs > next_break:
                try:
                    self.take_break(random.uniform(*BREAK_LENGTH_MIN))
                except UserActive:
                    self.wait_until_quiet()
                next_break = self.farm_secs + random.uniform(*BREAK_EVERY_MIN) * 60


# ============================================================ commands

def cmd_setup(args):
    if not args or args[0].lower() not in CROPS:
        m.echo(f"{TAG} §cWhich crop? §f\\farm setup <crop> [left|right] [step N | drop | rows]§c. Crops: {', '.join(CROPS)}")
        return
    crop = args[0].lower()
    rest = [a.lower() for a in args[1:]]
    d = "right" if "right" in rest else "left"
    step = 0.0
    if "rows" in rest:
        step = "rows"
    elif "step" in rest:
        try:
            step = float(rest[rest.index("step") + 1])
        except (IndexError, ValueError):
            m.echo(f"{TAG} §c'step' needs a number of blocks, e.g. §fstep 3")
            return
    pos = tuple(round(v, 2) for v in m.player().position)
    yaw, pitch = m.player_orientation()
    cfg = load_config()
    cfg.update({"crop": crop, "start": pos, "yaw": round(yaw, 1), "pitch": round(pitch, 1),
                "slot": selected_slot(), "dir": d, "step": step})
    for k in ("end", "span", "along"):
        cfg.pop(k, None)
    save_config(cfg)
    m.echo(f"{TAG} §aSaved: {crop}, start {pos[0]:.1f} {pos[1]:.1f} {pos[2]:.1f}, yaw {yaw:.1f} pitch {pitch:.1f}, "
           f"first lane {d}, {'rows (a /desk preset)' if step == 'rows' else 'step ' + str(step) if step else 'drop'} "
           f"between lanes, tool in slot {cfg['slot']}.")
    m.echo(f"{TAG} §fNow set your Garden spawn HERE (so {WARP_CMD} lands here), then walk to the farm's end and "
           f"run §e\\farm end§f.")


def scan_crops(crops, r=PLOT_SIZE // 2):
    """The crop cells {(x, z)} of the plot you're on, at the height with the most of them, and that height."""
    p = m.player().position
    cx, cz = (round(v / PLOT_SIZE) * PLOT_SIZE for v in (p[0], p[2]))
    xs, zs = range(cx - r, cx + r), range(cz - r, cz + r)
    best, best_y = set(), None
    for y in range(round(p[1]) - 4, round(p[1]) + 5):
        pos = [[x, y, z] for z in zs for x in xs]
        got = []
        for i in range(0, len(pos), 4096):
            got += m.getblocklist(pos[i:i + 4096])
        cells = {(q[0], q[2]) for q, b in zip(pos, got) if block_id(b) in crops}
        if len(cells) > len(best):
            best, best_y = cells, y
    return best, best_y


def hoe_slot():
    try:
        for it in m.player_inventory():
            if it.slot is not None and 0 <= it.slot <= 8 and "hoe" in (it.item or "").lower():
                return it.slot
    except Exception:
        pass
    return None


AUTO_ON_START = 2.5            # \farm auto starts farming only when you stand this close to the start corner
SETSPAWN_CMD = "/setspawn"     # the Garden's "set spawn here" command (/warp garden then lands here)


def compass(dx, dz):
    """'north-west' etc. for a direction (dx, dz); north is -z."""
    ns = "north" if dz < -0.4 * abs(dx) else "south" if dz > 0.4 * abs(dx) else ""
    ew = "west" if dx < -0.4 * abs(dz) else "east" if dx > 0.4 * abs(dz) else ""
    return "-".join(w for w in (ns, ew) if w) or "here"


def corner_name(plan):
    """Which corner of the field the plan starts at: 'north-west' etc."""
    (sx, sz), (lo, hi) = plan["start"], plan["span"]
    if plan["along"] == "z":
        ns = "north" if abs(sz - lo) <= abs(sz - hi) else "south"
        ew = "west" if plan["yaw"] == -90.0 else "east"      # facing east = walking across toward the east
    else:
        ew = "west" if abs(sx - lo) <= abs(sx - hi) else "east"
        ns = "north" if plan["yaw"] == 0.0 else "south"      # facing south = walking across toward the south
    return f"{ns}-{ew}"


def line_up(x, z, tol=0.15, secs=6.0):
    """Sneak onto (x, z) with WASD (no camera moves). True when there."""
    end = time.time() + secs
    try:
        while time.time() < end:
            p = m.player().position
            dx, dz = x - p[0], z - p[2]
            if math.hypot(dx, dz) <= tol:
                return True
            nudge_keys(dx, dz, m.player_orientation()[0], tol)
            time.sleep(0.03)
        return False
    finally:
        release_all()


def cmd_auto(args):
    """\farm auto [crop] [solo [hours H] | run <cap> ...]: find the farm on this plot and save it. If you stand on
    its start corner: line up, face the farm, /setspawn there, and farm. If not: say where the start is."""
    low = [a.lower() for a in args]
    crop = low[0] if low and low[0] in CROPS else None
    rest = args[1:] if crop else args
    found = None
    for name in ([crop] if crop else list(CROPS)):
        cells, y = scan_crops(CROP_BLOCKS[name])
        if found is None or len(cells) > len(found[1]):
            found = (name, cells, y)
    name, cells, y = found
    p = m.player().position
    plan = plan_field(cells, (p[0], p[2]))
    if plan is None:
        m.echo(f"{TAG} §cNo crop farm found on this plot. Stand on the plot you want farmed and try again.")
        return
    feet = y - 1 + 0.9375                                   # standing on the farmland under the crops
    slot = hoe_slot()
    cfg = load_config()
    cfg.update({"crop": name, "start": (plan["start"][0], feet, plan["start"][1]),
                "end": (plan["end"][0], feet, plan["end"][1]), "yaw": plan["yaw"], "pitch": AUTO_PITCH,
                "slot": slot if slot is not None else selected_slot(), "dir": plan["dir"], "step": "rows",
                "span": plan["span"], "along": plan["along"], "cols": plan["cols"]})
    save_config(cfg)
    log(f"auto: {name}, {len(cells)} crops, {plan['lanes']} lanes x {plan['length']} along {plan['along']}, "
        f"start {cfg['start']}, end {cfg['end']}, yaw {plan['yaw']}, first lane {plan['dir']}")
    sx, sz = plan["start"]
    d = math.hypot(p[0] - sx, p[2] - sz)
    if d > AUTO_ON_START or abs(p[1] - feet) > 1.5:
        m.echo(f"{TAG} §aFound a {name} farm: {plan['lanes']} rows x {plan['length']} blocks. §eIts start is the "
               f"{corner_name(plan)} corner, x {sx:.1f} z {sz:.1f}: {d:.0f} blocks {compass(sx - p[0], sz - p[2])} "
               f"of you. Walk onto it and run §f\\farm auto {name}{(' ' + ' '.join(rest)) if rest else ''}§e again "
               f"(it sets your Garden spawn there, so /warp garden brings you back after each lap).")
        return
    if not line_up(sx, sz):
        m.echo(f"{TAG} §cCouldn't line up on the start (x {sx:.1f} z {sz:.1f}). Stand on it and try again.")
        return
    curve_turn(plan["yaw"] + random.uniform(-DRIFT[0], DRIFT[0]), AUTO_PITCH + random.uniform(-DRIFT[1], DRIFT[1]))
    time.sleep(human(0.25, 0.7))
    m.execute(SETSPAWN_CMD)
    time.sleep(human(0.6, 1.2))
    cfg["spawn"] = [sx, sz]
    save_config(cfg)
    log(f"auto: {SETSPAWN_CMD} on the start ({sx}, {sz})")
    m.echo(f"{TAG} §aFound a {name} farm: {plan['lanes']} rows x {plan['length']} blocks. Garden spawn set on its "
           f"start (check chat for the game's reply), so /warp garden brings you back here after each lap.")
    sub = [a.lower() for a in rest]
    if sub and sub[0] == "run":
        cmd_farm(rest[1:], trade=True)
    else:
        cmd_farm(rest[1:] if sub and sub[0] == "solo" else rest, trade=False)


def cmd_end():
    cfg = load_config()
    if "start" not in cfg:
        m.echo(f"{TAG} §cRun §f\\farm setup§c at the start first.")
        return
    pos = tuple(round(v, 2) for v in m.player().position)
    cfg["end"] = pos
    save_config(cfg)
    m.echo(f"{TAG} §aEnd saved at {pos[0]:.1f} {pos[1]:.1f} {pos[2]:.1f} "
           f"({xz_dist(pos, cfg['start']):.0f} blocks from the start). Try §e\\farm solo§a, then §e\\farm run <cap>§a.")


def cmd_pests():
    """What the hunter would see: the scoreboard's pest count, flight, and armour stands nearby."""
    probe = Probe()
    lines = bzauto.scoreboard_lines()
    f = Farmer.__new__(Farmer)
    f.pests, f.pest_said, f.probe = 0, time.time(), None
    Farmer.check_pests(f, lines)
    st = probe.player_state()
    m.echo(f"{TAG} scoreboard pests: §f{f.pests}§r | flying {st['flying']}, can fly {st['mayfly']}, on ground {st['ground']}")
    me = tuple(m.player().position)
    stands = sorted(probe.stands(PEST_SCAN), key=lambda s: math.dist(s["pos"], me))
    log("PESTS scoreboard: " + " | ".join(lines))
    found = 0
    for s in stands[:60]:
        kind = is_pest(s)
        line = (f"{kind or '-':4} {math.dist(s['pos'], me):5.1f}m {s['pos'][0]:.1f} {s['pos'][1]:.1f} {s['pos'][2]:.1f} "
                f"head_id={s['head_id']!r} head={s['head']!r} name={s['name']!r} invisible={s['invisible']}")
        log("PESTS " + line)
        if kind:
            found += 1
            m.echo(f"{TAG} §a{line}")
    m.echo(f"{TAG} {found} pest stand(s) among {len(stands)} armour stands within {PEST_SCAN:.0f} blocks. "
           f"All of them are listed in farming/farm.log.")


def cmd_probe(n=24):
    """Map the blocks around you to farm.log: along where you face (ahead/behind) and to both sides,
    floor (y-1), feet (y) and head (y+1). For checking a farm's layout (beams, water, walls) from here."""
    x, y, z = (math.floor(v) for v in m.player().position)
    yaw = m.player().yaw % 360
    fx, fz = [(0, 1), (-1, 0), (0, -1), (1, 0)][int(((yaw + 45) % 360) // 90)]   # facing, snapped to an axis
    rx, rz = -fz, fx                                                           # to the right... of facing
    def short(b):
        b = (b or "?").replace("minecraft:", "")
        return b.split("[")[0] + ("" if "age=" not in b else "(" + b.split("age=")[1].split(",")[0].split("]")[0] + ")")
    def line(dx, dz, label):
        log(f"PROBE {label} (dx={dx}, dz={dz}) from {x},{y},{z}")
        for d in range(-n, n + 1):
            bx, bz = x + dx * d, z + dz * d
            cells = [short(m.getblock(bx, y + dy, bz)) for dy in (-2, -1, 0, 1)]
            log(f"PROBE {label} {d:+3d}: y-2 {cells[0]:<16} y-1 {cells[1]:<18} y {cells[2]:<18} y+1 {cells[3]}")
    log(f"PROBE start: yaw {yaw:.0f}, facing dx={fx} dz={fz}, standing on {short(m.getblock(x, y - 1, z))}")
    line(fx, fz, "ahead")
    line(rx, rz, "right")
    m.echo(f"{TAG} §7mapped {2 * n + 1} blocks ahead/behind and to each side -> farming/farm.log")


MAP_FILE = os.path.join(FARM_DIR, "probe_map.txt")


def map_char(top, floor):
    """One map cell from the block at crop height (top) and the one under it (floor)."""
    t, f = top.replace("minecraft:", "").split("[")[0], floor.replace("minecraft:", "").split("[")[0]
    if t in ("potatoes",):
        return "."
    if t in ("wheat", "carrots", "beetroots", "nether_wart", "sugar_cane", "melon", "pumpkin", "cactus", "cocoa"):
        return "c"
    if t == "air" or t.endswith("grass") or t in ("short_grass", "tall_grass", "fern", "snow"):
        return {"farmland": ",", "water": "~", "air": "o"}.get(f, "_")
    if t == "water":
        return "w"
    if t == "barrier":
        return "B"
    if t.endswith("_slab"):
        return "s" if "type=top" not in top else "S"
    if t.endswith("_stairs"):
        return "t"
    if t.endswith(("_fence", "_wall", "_fence_gate", "_pane")) or t == "iron_bars":
        return "F"
    if t.endswith("_leaves"):
        return "L"
    if t.endswith(("_trapdoor", "_carpet", "_pressure_plate", "_button", "torch", "lantern")):
        return "-"
    return "P" if t.endswith(("_planks", "_log", "_wood")) else "#"


def side_char(b):
    """One cell of a side view: crops, farmland, water, beams and solid ground."""
    t = (b or "?").replace("minecraft:", "").split("[")[0]
    if t == "farmland":
        return ","
    if t in ("dirt", "grass_block", "coarse_dirt", "stone", "cobblestone", "podzol", "mycelium"):
        return "_"
    return map_char(b or "?", "air")


def probe_crop_y(x0, y, z0, r):
    """The height (y-5..y+3) with the most crop blocks on a sparse grid around you; None if there are none."""
    crops = {c for v in CROP_BLOCKS.values() for c in v}
    best, best_y = 0, None
    for yy in range(y - 5, y + 4):
        pos = [[x, yy, z] for z in range(z0 - r, z0 + r + 1, 3) for x in range(x0 - r, x0 + r + 1, 3)]
        got = []
        for i in range(0, len(pos), 4096):
            got += m.getblocklist(pos[i:i + 4096])
        n = sum(1 for b in got if block_id(b) in crops)
        if n > best:
            best, best_y = n, yy
    return best_y


def side_views(x0, z0, cy, r):
    """Two side views through (x0, z0): along x (looking north) and along z (looking west), cy-3..cy+4."""
    out = []
    for label, cells in (("along x at z=%d (west left, east right); first column x=%d" % (z0, x0 - r),
                          [(x, z0) for x in range(x0 - r, x0 + r + 1)]),
                         ("along z at x=%d (north left, south right); first column z=%d" % (x0, z0 - r),
                          [(x0, z) for z in range(z0 - r, z0 + r + 1)])):
        ys = range(cy + 4, cy - 4, -1)
        pos = [[a, yy, b] for yy in ys for a, b in cells]
        got = []
        for i in range(0, len(pos), 4096):
            got += m.getblocklist(pos[i:i + 4096])
        out.append(f"side view {label}")
        for j, yy in enumerate(ys):
            row = got[j * len(cells):(j + 1) * len(cells)]
            mark = " <- crops" if yy == cy else ""
            out.append(f"{yy:5d} " + "".join(side_char(b) for b in row) + mark)
    return out


def cmd_probe_map(r=96):
    """A top-down character map of (2r+1)^2 blocks around you, at crop height, to farming/probe_map.txt.
    Crop height is found by itself (the height with the most crops), so it works wherever you stand. Side views
    through where you stand (along x and along z) follow the map, from 3 blocks below the crops to 4 above."""
    x0, feet, z0 = (math.floor(v) for v in m.player().position)
    cy = probe_crop_y(x0, feet, z0, r)
    y = (cy - 1) if cy is not None else feet                # y = the layer under the crops; the map is at y + 1
    xs, zs = range(x0 - r, x0 + r + 1), range(z0 - r, z0 + r + 1)
    pos = [[x, yy, z] for z in zs for x in xs for yy in (y + 1, y)]
    got = []
    for i in range(0, len(pos), 4096):
        got += m.getblocklist(pos[i:i + 4096])
    odd = {}
    rows = []
    k = 0
    for z in zs:
        row = []
        for x in xs:
            top, floor = got[k], got[k + 1]
            k += 2
            c = map_char(top or "?", floor or "?")
            if c == "#":
                odd[top] = odd.get(top, 0) + 1
            row.append("@" if (x, z) == (x0, z0) else c)
        rows.append(f"{z:5d} " + "".join(row))
    yaw = m.player().yaw % 360
    with open(MAP_FILE, "w", encoding="utf-8") as fh:
        found = "found by scan" if cy is not None else "NO CROPS FOUND within 5 below / 3 above your feet, so your feet"
        fh.write(f"map at crop height y={y + 1} ({found}) around {x0},{feet},{z0} (yaw {yaw:.0f}); north (-z) is up, "
                 f"east (+x) right; x from {x0 - r} to {x0 + r}\n")
        fh.write("legend: . potato  c other crop  , empty farmland  ~ open water  w water  _ bare ground  o hole  "
                 "P plank/log  s slab  S top slab  t stairs  F fence/wall  L leaves  - thin  B barrier  # other  @ you\n")
        fh.write("other blocks: " + ", ".join(f"{b} x{n}" for b, n in sorted(odd.items(), key=lambda kv: -kv[1])[:30]) + "\n")
        fh.write("\n".join(rows) + "\n")
        fh.write("\nside views: . potato  c other crop  , farmland  _ dirt/grass/stone  w water  o air  "
                 "s/S slab  t stairs  P plank/log  F fence  # other\n")
        fh.write("\n".join(side_views(x0, z0, y + 1, 48)) + "\n")
    m.echo(f"{TAG} §7mapped {len(xs)}x{len(zs)} blocks at crop height y={y + 1}"
           f"{'' if cy is not None else ' (no crops found: used your feet)'} -> farming/probe_map.txt")


def cmd_status():
    cfg = load_config()
    if not cfg:
        m.echo(f"{TAG} No farm saved. §f\\farm setup <crop>")
        return
    m.echo(f"{TAG} {cfg.get('crop')} | start {cfg.get('start')} | end {cfg.get('end', 'NOT SET')} | "
           f"yaw {cfg.get('yaw')} pitch {cfg.get('pitch')} | first lane {cfg.get('dir')} | "
           f"{'step ' + str(cfg.get('step')) if cfg.get('step') else 'drop'} | slot {cfg.get('slot')}")
    lr = cfg.get("last_run")
    if lr:
        m.echo(f"{TAG} last run {lr['at']}: {lr['farm_min']} min farming, {lr['lanes']} lanes, {lr['laps']} laps, "
               f"{fmt(lr['booked_value'])} of crops handed to the trader")


def cmd_farm(args, trade):
    global MAX_HOURS
    cfg = load_config()
    if "start" not in cfg or "end" not in cfg:
        m.echo(f"{TAG} §cSet the farm up first: §f\\farm setup <crop>§c at the start, §f\\farm end§c at the end.")
        return
    low = [a.lower() for a in args]
    if "hours" in low:
        try:
            MAX_HOURS = float(low[low.index("hours") + 1])
        except (IndexError, ValueError):
            pass
    gui = bzgui.Gui()
    cap = None
    if trade:
        from bz import fmt as bzfmt
        cap = bzfmt.parse_amount(args[0]) if args else None
        if cap is None:
            m.echo(f"{TAG} §cGive the trader a cap, e.g. §f\\farm run 40m§c (or §f\\farm solo§c to only farm).")
            return
        if not bzauto.take_lock():
            m.echo(f"{TAG} §cA \\bzauto is already running. Stop it first (END, or §f\\killjob -1§c).")
            return
    interrupted = None
    farmer = None
    try:
        with EventQueue() as events:
            events.register_key_listener()
            events.register_mouse_listener()
            events.register_chat_listener()
            t = None
            if trade:
                t = bzauto.Trader(gui, events, False, cap)
                slots = next((int(b) for a, b in zip(low[1:], low[2:]) if a == "slots" and b.isdigit()), None)
                if slots:
                    t.slots_max = max(1, slots)
                    t.flipper = max(0, (slots - 14) // 7)
                t.compound = "fixed" not in low
                for c in CROPS.values():               # never flip or craft the farm's crops
                    t.no_trade |= set(c["sell"]) | set(c["raw"])
            farmer = Farmer(gui, events, cfg, t)
            say(f"§aFarming {cfg['crop']}" + (f" + trading (cap {fmt(cap)}, {t.slots_max} slots)" if t else " (no trading)")
                + (f" for {MAX_HOURS:g} h" if MAX_HOURS else "") + ". END stops.")
            try:
                farmer.run()
            except Interrupt as e:
                interrupted = e.reason
            except Stop:
                pass
            finally:
                release_all()
                if t is not None:
                    t.ledger.save()
                if farmer is not None:
                    farmer.summary()
                say("stopped.")
    finally:
        release_all()
        if trade:
            bzauto.drop_lock()
    if interrupted:
        log(f"ALERT {interrupted}")
        bzauto.alarm(gui, interrupted)


def main(args):
    cmd = args[0].lower() if args else "help"
    rest = args[1:]
    if cmd == "setup":
        cmd_setup(rest)
    elif cmd == "auto":
        cmd_auto(rest)
    elif cmd == "end":
        cmd_end()
    elif cmd == "status":
        cmd_status()
    elif cmd == "probe":
        if len(args) > 1 and args[1].lower() == "map":
            cmd_probe_map()
        else:
            cmd_probe()
    elif cmd == "pests":
        cmd_pests()
    elif cmd == "run":
        cmd_farm(rest, trade=True)
    elif cmd == "solo":
        cmd_farm(rest, trade=False)
    else:
        m.echo(f"{TAG} §fCommands: §e\\farm setup <crop> [left|right] [step N|drop|rows]§7, §e\\farm end§7, "
               f"§e\\farm run <cap> [slots N] [fixed] [hours H]§7, §e\\farm solo [hours H]§7, §e\\farm status§7, "
               f"§e\\farm pests")


if __name__ == "__main__":
    main(sys.argv[1:])
