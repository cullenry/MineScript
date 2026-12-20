"""\\bzauto: Bazaar auto-trader. It runs order->offer flips through the /bz GUI on its own.

Usage (in-game chat):
  \\bzauto dry [capital]   -> full cycle, but stops at every confirm screen and never cancels: TEST THIS FIRST
  \\bzauto run <capital>   -> trade for real, never tying up more than <capital> (orders + stock it holds). e.g. \\bzauto run 1m
                            Profit is compounded: the cap grows by what this run has banked (and shrinks on losses).
  \\bzauto run <capital> fixed -> same, but the cap stays at <capital>
  \\bzauto run <capital> ah <cap> -> also AH snipes between cycles (really good deals only, at most <cap> in them;
                            see ahflip.py SNIPE_*)
  \\bzauto run <capital> slots 21 -> your order limit, if it isn't 14 + 7 per Bazaar Flipper level in unlocks.json
                            (it lowers it itself if Hypixel says "too many orders")
  \\bzauto finish          -> stop buying: cancel the trader's buy orders, sell what it holds, stop when all sold
  \\bzauto max [afk]       -> ONE COMMAND: reads your purse, gives the Bazaar what it can use (~45m) and the AH
                             (snipes + Bazaar->AH crafts) the rest, keeps 5% back. afk = leave the server on an alarm
  \\bzauto status          -> what the trader owns (ledger) and realised profit
  \\bzauto exec            -> execution quality: quoted vs realised spread, adverse selection, per-item costs
  \\bzauto record          -> logs every menu you open + chat to bazaar/gui_record.txt (for fixing menu labels)
  \\bzauto screen          -> dump the open menu to the same file
  \\bzauto inv             -> how the trader reads each inventory slot (and ledger stock it can't find) -> trader.log
  \\bzauto combine [book] -> test the anvil: combine one pair of identical books from your inventory with /av
Stop: press END (or \\killjob <id>). Don't click in menus while it runs; it owns the GUI.

Each cycle (every CYCLE_SECONDS):
  1. opens Manage Orders, claims filled orders the trader placed (never touches orders you placed yourself)
  2. outbid buy orders: cancel + re-place at top +0.1 if the flip is still worth it, else cancel
     undercut sell offers: cancel + relist at best -0.1, unless that's below cost (+margin) -> waits
  3. crafts complete ingredient sets it holds, lists stock (Create Sell Offer -> Best Offer -0.1), never below cost
  4. fills free order slots with the planner's best flips and crafts (Create Buy Order -> amount -> Top Order +0.1).
     A craft buys every ingredient by buy order (k ingredients = k orders + 1 sell offer); the orders are one group:
     if one is given up, the craft is dropped. Complete sets are Quick Crafted (/craft), then the product is listed.
     Book combines (2x level N -> N+1, and chains like 8x III -> V) are planned like crafts and made in the anvil
     (/av, 0 XP). Which levels it trusts: bazaar/bz/anvil.py; what the anvil refused/allowed: anvil_learned.json.
Between cycles (with `ah <cap>`) it snipes really good Auction House deals, then lists them (see ahflip.py).
Hypixel moving you to another server (lobby, limbo, restart) is handled: it runs /skyblock and carries on.
Every confirm screen is checked against the API price before clicking. Log: bazaar/trader.log
Buy orders are paid from your PURSE (not the bank), so withdraw what you want it to trade with.
Without a Booster Cookie /bz doesn't work: stand next to the Bazaar NPC in the Hub.
"""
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

# --- CONFIG -----------------------------------------------------------------
TAG = "§6[bzauto]§r"
STOP_KEY = 269              # GLFW_KEY_END
WORKSPACE = os.environ.get("BZ_ANALYSER_PATH", r"C:\Users\ryanc\Documents\MineScript\bazaar")
RECORD_FILE = os.path.join(WORKSPACE, "gui_record.txt")
LOG_FILE = os.path.join(WORKSPACE, "trader.log")
LOCK_FILE = os.path.join(WORKSPACE, "trader.lock")     # only one trader at a time
STACK_FILE = os.path.join(WORKSPACE, ".cache", "stack_sizes.json")   # item id -> how many fit in one slot (learned)
def _find_game_log():
    """<profile>/logs/latest.log. The script sits in <profile>/minescript; the process cwd varies."""
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(os.path.dirname(here), "logs", "latest.log"),
             os.path.join(os.getcwd(), "logs", "latest.log"),
             os.path.join(os.path.dirname(os.getcwd()), "logs", "latest.log"),
             os.path.join(os.environ.get("APPDATA", ""), "ModrinthApp", "profiles", "minescript", "logs", "latest.log")]
    return next((c for c in cands if os.path.isfile(c)), cands[0])


GAME_LOG = _find_game_log()
CYCLE_SECONDS = 90          # pause between cycles
# Planner settings for the trader. It ranks flips by profit per coin per day (that's what compounds), i.e.
# profit per flip x how many times a day the same coins can go round. A person re-runs a flip ~4x a day; the trader
# re-runs it as soon as it fills, so fast, high-volume items are worth far more to it than slow high-margin ones.
CRAFTING = True             # also plan crafts: buy the ingredients, Quick Craft them (/craft), sell the result.
                            # Unlocked crafting-table recipes whose ingredients ALL come from the Bazaar (one buy
                            # order per ingredient; together they are one craft group, bought and dropped as a unit).
CRAFT_MAX_LOADS = 3         # a ONE-ingredient craft buys at most this many inventories-full (each load = 1 cycle)
CHAINS = True               # also plan multi-step crafts: an ingredient crafted from its own parts when that's cheaper
                            # than buying it (raw -> enchanted -> block, or an ingredient not sold on the Bazaar).
                            # Each step is a Quick Craft; raw items with a one-ingredient step are compressed as they
                            # arrive, so a chain may buy up to CHAIN_MAX_LOADS inventories of them.
CHAIN_MAX_LOADS = 12
COMPACTOR = ()              # what a compactor makes on its own from claimed raw items, e.g. ("ENCHANTED_ENDER_PEARL",).
                            # The trader never flips or one-step-crafts its raw input; in a chain that step is done by
                            # the compactor (booked, no clicks). EMPTY since 2026-12-15 19:50: the NEU repo says the
                            # Personal Compactor 4000 is a LEGACY item that "no longer compacts materials" (/reclaim it
                            # for 6 Personal Skill Compactors). The new skill compactors only compact items in your SACKS,
                            # and Bazaar claims land in the inventory, so nothing compacts the trader's stock.
ANVIL = True                # also plan anvil book combines: 2x a level-N book -> one N+1 (and multi-level chains, e.g.
                            # 8x III -> V) with /av (needs the Booster Cookie). Combining books costs 0 XP levels (seen
                            # 2026-12-16). Which levels it trusts: bazaar/bz/anvil.py (refused pairs are remembered).
ANVIL_MAX_PER_PASS = 36     # combines per visit to the anvil (~3 s each); the rest wait for the next cycle
ANVIL_PREVIEW_WAIT = 4.0    # seconds for the result to show once both books are in (no result after this = refused,
                            # unless it might be lag: then it's a suspect, and a second miss blocks the pair)
ANVIL_DROP_DELAY = (0.12, 0.3)  # between picking a book up and dropping it in its slot (one quick motion)
ANVIL_NO_WORDS = ("cannot", "can't", "not combin", "incompatib", "invalid", "maximum", "max level")
ANVIL_LEFT, ANVIL_RIGHT, ANVIL_OUT, ANVIL_GO = 29, 33, 13, 22   # /av menu slots (gui_record.txt, 2026-12-16)
MAX_CLICKS_PER_PASS = 150   # Quick Craft is one click per craft (~1.1 s): a long chain is crafted over several cycles
CRAFT_SPARE_SLOTS = 2       # a multi-ingredient craft buys only what fits in the inventory at once (every ingredient
                            # plus the product, 64 a stack), keeping this many slots free for other claims
# Bazaar -> AH crafts (bz/ahcraft.py; only with `ah <cap>` or \bzauto max): buy the ingredients by Bazaar buy order,
# Quick Craft ONE unit, hand it to the AH ledger; the sniper's housekeeping lists it (BIN), reprices it and collects.
AHCRAFT = True
AHCRAFT_ORDER_SLOTS = 5     # Bazaar order slots AH-craft ingredients may use at once (the rest stay for flips)
AHCRAFT_SNIPE_SLOTS = 3     # of the 14 auction slots, always leave this many free for snipes
AHCRAFT_PER_ITEM = 2        # at most this many of one item listed or being crafted (don't flood its market)
AHCRAFT_NEW_PER_CYCLE = 2
AHCRAFT_MIN_ROI = 0.25      # stricter than the scan: a live AH sale is slower and less certain than a Bazaar one
AHCRAFT_MIN_PROFIT = 150_000
AHCRAFT_MIN_PER_DAY = 4.0   # AH sales a day
AHCRAFT_SCAN_S = 300        # re-run the scan at most this often (the market comes from the snipe watcher)
AHCRAFT_BLOCK_S = 86400     # a craft that failed (Quick Craft didn't offer it, ...) isn't tried again for this long
# \bzauto max: one command. Reads purse + what the trader and the AH hold, gives the Bazaar what it can use (it
# saturates ~40-50m on 14 slots: planner grid 2026-12-17) and the AH (snipes + crafts) the rest.
MAX_BAZAAR_CAP = 45e6
MAX_BAZAAR_SHARE = 0.4      # ...but never more than this share of the total
MAX_RESERVE = 0.05          # kept back in the purse
EXECUTION_COSTS = True      # plan with the costs measured from the trader's own fills (bz/execution.py: outbid
                            # chase, undercut slip, adverse selection), not the quoted spread. `\bzauto exec` = report
QUEUE_WAIT_MAX_S = 600      # outbid/undercut by orders that fill within TraderSettings.queue_wait_min: wait at most
                            # this long in total before relisting anyway (bz/trader.py queue_minutes)
PLAN_CYCLES_PER_DAY = 48    # most turnovers a day it counts on for one item (planner default 4 = a person)
PLAN_FLIP_HOURS = 0.05      # trader overhead per flip (~2 cycles to claim + relist)
PLAN_MAX_HOURS = 8          # skip batches that take longer than this to buy + sell
PLAN_MAX_POSITION = 0.30    # at most this share of the cap in one item; within that, size follows sell volume:
PLAN_MAX_SELL_HOURS = 1.5   # each batch must be sellable within this long of the item's buyer flow (busy items get
                            # bigger batches, thin ones smaller)
# Manipulation guards (2026-12-15). Rivals post tiny "bait" orders a tick above our buy / below our sell so we
# cancel, chase and pay up (or sell down); prices also get pumped for a few hours.
BAIT_COINS = 50_000         # a price level only counts as real competition once the orders at or ahead of it hold
BAIT_FRAC = 0.10            # this many coins AND this share of our amount; smaller ones are ignored (they fill & vanish)
BAIT_SLIP = 0.005           # the confirm screen may beat the bait-free price by at most this (else a bait is on top: wait)
DIP_Z = 2.0                 # a live best offer this many std-devs UNDER its 7-day mean is a dip: old stock is then
                            # held at break-even instead of cutting the loss into it (trader.sell_floor)
INVENTORY_REPORT_SECS = 3600   # "what's filling your inventory" when it blocks a relist/craft: at most this often
FLIP_SPARE_SLOTS = 1        # a flip's size fits the inventory minus this, so cancelling its sell offer to relist
                            # always has room for the refund (1,400 Enchanted Copper Ingot needed 23 slots, 15 free)
SPIKE_Z = 2.0               # a live best offer this many std-devs over its 7-day mean is a spike: value it at the median
# Pricing (2026-12-15). Every order gets a target price; if the menu's "Top Order +0.1" / "Best Offer -0.1" button
# matches it the trader clicks that, otherwise it types the target in with "Custom Price".
CROWD_RIVALS = 6            # this many rival orders within 1% of the best price = a penny war...
JUMP_SPREAD = 0.10          # ...so a NEW order steps this share of the spread ahead (Hypixel's "10% of Spread")...
JUMP_MAX = 0.0075           # ...but never more than this share of the price. Relists only step 0.1 (no race down).
COOLDOWN_S = 60             # "Placing orders is on cooldown!": no new orders for this long
FLIP_ORDERS = True          # a fully filled flip buy -> right-click -> "Flip Order" -> sign with the price: the items
                            # go straight into a sell offer, never into the inventory (recorded 2026-12-15 15:07)
ANTI_AFK = True
MISSING_WRITE_OFF_H = 0.75  # ledger stock missing this long (after a stash pickup) is dropped from the ledger
STASH_MIN_FREE = 6          # free inventory slots needed before /pickupstash (stash items the trader bought)
AFK_NAP = (6, 40)           # seconds between anti-AFK moves (a random amount each time)
LEAVE_ON_ALARM = False      # `\bzauto run <cap> afk`: when the watchdog stops the trader, also leave the server
REJOIN = True               # Hypixel sends you to another server (a lobby, limbo, a SkyBlock restart): /skyblock and
                            # carry on trading. False = stop with the alarm instead.
REJOIN_TRIES = 4            # /skyblock attempts before giving up (then it alarms, and leaves in afk mode)
REBOOT_WINDOW = 180          # seconds after Hypixel's "server will restart soon" in which a teleport is the evacuation
HOP_WINDOW = 20             # seconds after "Sending to server ..." in which a teleport is that server hop
REJOIN_WAIT = 30            # seconds each /skyblock gets to land you back in SkyBlock
BREAK_EVERY_MIN = (60, 120)   # take a short break after this many minutes of trading...
BREAK_LENGTH_MIN = (3, 10)    # ...for this long (orders keep filling meanwhile; set BREAK_EVERY_MIN = None to disable)
# Watchdog: things the trader never does itself. If one happens, someone else did it (a staff check, a server move, or
# you taking over): stop everything at once, leave the screen as it is, and sound an alarm on the PC.
WATCHDOG = True
WATCH_TELEPORT = 2.5        # blocks moved between two checks (~0.25 s) = teleported
WATCH_DRIFT = 4.0           # blocks away from where the run started
WATCH_LOOK = 15.0           # degrees the camera turned that the trader didn't turn
ALERT_SECONDS = 60          # how long the alarm sounds (END silences it)
MOUSE_MIN_MOVE = 4.0        # GUI pixels the cursor must move (on two checks in a row) to count as you
USER_QUIET = 5              # you pressed a key / moved the mouse: the trader pauses (no alarm) and carries on
                            # once you've left the game alone this many seconds
STAFF_TAG = r"\[(ADMIN|MOD|HELPER|JR HELPER|GM|OWNER|STAFF)\]"
ALERT_WORDS = r"\bmacro|\bbot\b|are you (there|afk|ok|here)|respond|you are afk|\blimbo\b|\bafk\b"             # while waiting: small, smooth glances (and now and then a sneak tap) so you aren't AFK
# Menu pacing (2026-12-15: quicker, every wait a random amount in its range; never a fixed 1 s). MENU_SPEED scales all of
# them at once: 1.0 = these ranges, 0.8 = 20% quicker, 1.3 = slower. Waits are log-normal (see human()), not uniform.
MENU_SPEED = 1.0
CLICK_DELAY = (0.2, 0.5)    # before each click (was 0.35-0.8)
HESITATE = (0.02, 0.8, 2.5)  # now and then (2%) a longer pause before a click
AFTER_CONFIRM = (0.45, 0.9)  # after confirming an order, for the "Setup!" chat line (was a fixed 1.0)
AFTER_CANCEL = (0.4, 0.8)    # after Cancel Order (was a fixed 0.8)
AFTER_CLOSE = (0.15, 0.35)   # after closing a menu (was a fixed 0.3)
AFTER_CLAIM = (0.3, 0.6)     # between claims (was 0.6-0.9)
REREAD = (0.5, 0.9)          # before re-reading the order list after claims / retrying the NPC (was a fixed 1.0)
CRAFT_CLICK = (0.2, 0.45)    # between Quick Craft clicks (was 0.35-0.7)
SCREEN_TIMEOUT = 6.0        # wait this long for a menu to open
USE_BZ_COMMAND = None       # None = use the Booster Cookie flag from unlocks.json; True/False to force
SELL_ONLY_TRACKED = True    # Create Sell Offer lists ALL of an item in your inventory. If you hold more than the
                            # trader bought, skip it rather than sell your own stock.
VERBOSE = True              # chat line for every action (the log always has everything)
STORAGE_PREFIXES = ("ESSENCE_",)    # claimed into a storage (essence), not the inventory: no room needed to claim,
                            # and Create Sell Offer first asks "How many are you selling?" (Custom Amount + sign)
NO_TRADE_PREFIXES = (       # never trade these (as a flip, a craft's product or an ingredient)
    "ENCHANTMENT_SMARTY_PANTS",     # its product page never opens from search (11 failures, 2026-12-15)
    "PLANTBOY_ADVANCE",             # same (3 failures)
    "BOX_OF_FISHING_BAIT_MYTHIC",   # Quick Craft never offers it, whatever the NEU recipe says (6 failures)
)

# Menu labels (matched case-insensitively as substrings of item names / titles; colours stripped).
# If a label is wrong on Hypixel, fix it here from gui_record.txt.
L = {
    "bazaar_title": ["Bazaar"],
    "manage_orders": ["Manage Orders"],
    "orders_title": ["Bazaar Orders", "Your Orders", "Orders"],
    "order_options": ["Order options"],
    "search": ["Search"],
    "create_buy": ["Create Buy Order"],
    "create_sell": ["Create Sell Offer"],
    "custom_amount": ["Custom Amount"],
    "top_plus": ["Top Order +0.1", "Top Order + 0.1", "+0.1"],
    "best_minus": ["Best Offer -0.1", "Best Offer - 0.1", "-0.1"],
    "confirm_buy_title": ["Confirm Buy Order"],
    "confirm_sell_title": ["Confirm Sell Offer"],
    "sell_amount_title": ["How many are you selling"],   # essence only (recorded 2026-12-15)
    "confirm_buy": ["Buy Order"],         # the item to click on the "Confirm Buy Order" screen
    "confirm_sell": ["Sell Offer"],
    "cancel_order": ["Cancel Order", "Cancel Offer", "Cancel"],
    "price_line": ["price per unit", "unit price", "per unit"],
    "custom_price": ["Custom Price"],
    "flip_order": ["Flip Order"],
    "price_title": ["How much do you want to pay", "At what price are you selling"],
}
# ----------------------------------------------------------------------------

sys.path.insert(0, WORKSPACE)


def human(lo, hi):
    """A human-shaped wait: right-skewed (log-normal) like real reaction times, centred in the lower part of lo..hi,
    with an occasional longer one. Uniform random waits are a known bot tell."""
    med = lo + (hi - lo) * 0.4
    return max(lo * 0.8, min(med * math.exp(random.gauss(0.0, 0.35)), hi * 2.5))


def menu_wait(rng):
    """A menu wait from one of the ranges above, scaled by MENU_SPEED."""
    return human(rng[0] * MENU_SPEED, rng[1] * MENU_SPEED)


_GCD = {"read": False, "v": None}
_SENS_PYJ = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
def sens():
  return Minecraft.getInstance().options.sensitivity().get()
'''


def mouse_step(sens):
    """The smallest camera turn (degrees) a real mouse can make at this sensitivity (0..1, the options slider / 200%).
    Vanilla MouseHandler turns by whole mouse counts x 0.15 x 8 x f^3, f = sens * 0.6 + 0.2, so every rotation a person
    makes is a multiple of this. A turn that isn't (e.g. 0.0731 deg) is something no mouse could have done."""
    f = max(0.0, min(1.0, float(sens))) * 0.6 + 0.2
    return 1.2 * f * f * f


def mouse_gcd():
    """mouse_step() of the game's own sensitivity setting, read once. None if it can't be read (then turns aren't
    snapped, as before)."""
    if not _GCD["read"]:
        _GCD["read"] = True
        try:
            import java
            _GCD["v"] = mouse_step(float(str(java.eval_pyjinn_script(_SENS_PYJ).get("sens")())))
            log(f"mouse step {_GCD['v']:.5f} deg (from the game's sensitivity)")
        except Exception as e:
            log(f"mouse sensitivity unreadable, turns not snapped: {e}")
    return _GCD["v"]


def snap(delta, step):
    """A camera change rounded to whole mouse counts (see mouse_step)."""
    return round(delta / step) * step if step else delta


def curve_turn(yaw1, pitch1, wait=time.sleep, correcting=False, pace=1.0, watch=False):
    """Turn the camera to (yaw1, pitch1) along a smooth curve, like a wrist moving a mouse: a cubic Bezier bowed
    slightly to one side, minimum-jerk easing (slow start, fast middle, gentle landing), driven by the clock with one
    update per game frame. Duration grows with the angle and varies each time; bigger turns sometimes overshoot a
    little and correct. No random shake. `wait` is used for the pause between an overshoot and its correction.
    Every step is a whole number of mouse counts away from where the turn started (mouse_gcd), like a real mouse.
    pace < 1 = quicker (\\mine's short block-to-block flicks). Shared by Trader.turn_to, \\farm and \\mine.
    watch=True: if the camera isn't where the last frame put it (someone else turned it mid-turn), raise
    TurnDisturbed instead of carrying on and quietly overwriting their move (a staff camera check)."""
    yaw0, pitch0 = m.player_orientation()
    dyaw = (yaw1 - yaw0 + 180) % 360 - 180
    dpitch = pitch1 - pitch0
    dist = math.hypot(dyaw, dpitch)
    if dist < 1.5:
        return
    if not correcting and dist > 20 and random.random() < 0.35:
        k = 1 + random.uniform(0.03, 0.08)
        curve_turn(yaw0 + dyaw * k, max(-90.0, min(90.0, pitch0 + dpitch * k)), wait, correcting=True, pace=pace,
                   watch=watch)
        wait(human(0.06, 0.18))
        curve_turn(yaw1, pitch1, wait, correcting=True, pace=pace, watch=watch)
        return
    step = mouse_gcd()
    dur = min(0.95, 0.28 + dist / 260) * random.uniform(0.9, 1.12) * pace
    nx, ny = -dpitch / dist, dyaw / dist                  # unit vector perpendicular to the straight path
    bend = dist * random.uniform(0.05, 0.12) * random.choice((-1, 1))
    c1 = (dyaw / 3 + nx * bend, dpitch / 3 + ny * bend)
    c2 = (2 * dyaw / 3 + nx * bend * 0.7, 2 * dpitch / 3 + ny * bend * 0.7)

    def point(e):
        a, b, c, d = (1 - e) ** 3, 3 * (1 - e) ** 2 * e, 3 * (1 - e) * e * e, e ** 3
        return (b * c1[0] + c * c2[0] + d * dyaw, b * c1[1] + c * c2[1] + d * dpitch)

    t0 = time.time()
    last = (yaw0, pitch0)
    while True:
        u = min(1.0, (time.time() - t0) / dur)
        e = u * u * u * (10 - 15 * u + 6 * u * u)          # minimum-jerk easing
        ox, oy = point(e)
        if watch:
            cy, cp = m.player_orientation()
            off = max(abs((cy - last[0] + 180) % 360 - 180), abs(cp - last[1]))
            if off > TURN_WATCH:
                raise TurnDisturbed(off)
        last = (yaw0 + snap(ox, step), max(-90.0, min(90.0, pitch0 + snap(oy, step))))
        m.player_set_orientation(*last)
        if u >= 1.0:
            break
        time.sleep(0.004)                                  # the call itself waits for the next frame


class Stop(Exception):
    pass


TURN_WATCH = 4.0               # degrees: the camera moved this far between two frames of a turn = not us


class TurnDisturbed(Exception):
    """curve_turn(watch=True): the camera moved mid-turn by something other than the turn (you, or a macro check)."""
    def __init__(self, off):
        super().__init__(f"camera moved {off:.0f} degrees during a turn")
        self.off = off


class UserActive(Exception):
    """You're using the game: pause quietly (not an alarm)."""


class SnipeNow(Exception):
    """A really good AH deal just appeared: drop what the Bazaar cycle is doing and go buy it."""


class ServerMoved(BaseException):
    """Hypixel moved us to another server (world change). A BaseException so no `except Exception` in a cycle swallows
    it; the run loop catches it and goes back to SkyBlock (see rejoin_skyblock)."""


_SERVER = {"moved": 0.0, "rejoining": False, "reboot": 0.0, "hop": 0.0}   # shared by every Trader/Shop on the queue (the AH sniper has its own pump)


def server_moved(ev=None):
    """A world event arrived: remember it; the next pump raises ServerMoved (unless a rejoin is already handling it)."""
    log(f"world event: connected={getattr(ev, 'connected', '?')}")
    if REJOIN:
        _SERVER["moved"] = time.time()
    else:
        raise Interrupt("Hypixel moved us to another server")


# Hypixel's scheduled reboots (2026-12-16 21:01 and 21:32): "[Important] This server will restart soon: Scheduled
# Reboot", 60 s in which /bz answers "You can't use this when the server is about to restart!", then "Evacuating to
# Hub..." / "Evacuating to Your Island..." teleports us before the world event arrives. The watchdog took that teleport
# for an alarm and stopped (and in afk mode left the server). System lines only: a player's chat starts with a name.
_REBOOT_LINES = re.compile(r"^(\[Important\] This server will restart soon|You can't use this when the server is about "
                           r"to restart|Evacuating to )")


# 2026-12-18 16:06: the reboot evacuation landed on mini111DD, then 3 min later "Sending to server mini64DW..." moved
# us again, 4 s after REBOOT_WINDOW ran out. A SkyBlock -> SkyBlock hop fires no world event on 26.4, so the watchdog
# saw a 23.8-block teleport, stopped the run, and nothing traded for the next 7.7 h.
_HOP_LINE = re.compile(r"^Sending to server \S+\.\.\.$")


def note_server_chat(text):
    """Remember Hypixel's restart warning, so the evacuation that follows is a server move, not an alarm."""
    if _HOP_LINE.match(text or ""):
        log(f"server hop: {text[:60]}")
        _SERVER["hop"] = time.time()
    if _REBOOT_LINES.match(text or ""):
        if not reboot_pending():
            log(f"server restart announced: {text[:80]}")
        _SERVER["reboot"] = time.time()


def reboot_pending() -> bool:
    return bool(_SERVER["reboot"]) and time.time() - _SERVER["reboot"] < REBOOT_WINDOW


def hop_pending() -> bool:
    return bool(_SERVER["hop"]) and time.time() - _SERVER["hop"] < HOP_WINDOW


def check_moved():
    if _SERVER["moved"] and not _SERVER["rejoining"]:
        raise ServerMoved()


class Interrupt(Stop):
    """Something the trader didn't cause: stop and alert."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def log(msg: str) -> None:
    with open(LOG_FILE, "a", encoding="utf-8", errors="replace") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def say(msg: str, chat: bool = True) -> None:
    log(bzgui.clean(msg))
    if chat:
        m.echo(f"{TAG} {msg}")


def describe(s) -> str:
    if s is None:
        return "(no screen)"
    out = [f"SCREEN kind={s.kind} title={s.title!r} class={s.cls} container_id={s.container_id}"]
    for sl in s.slots:
        sid = f" id={sl.sb_id}" if sl.sb_id else ""
        out.append(f"  [{sl.index:2}] {sl.name!r} x{sl.count}{sid}")
        for line in sl.lore:
            out.append(f"         | {line}")
    return "\n".join(out)


def scoreboard_lines() -> list:
    try:
        sb = m.get_scoreboard()
    except Exception:
        return []
    if not sb:
        return []
    return [bzgui.clean(f"{e.display_name or ''} {e.name or ''}") for e in sb.entries]


def title_has(s, key) -> bool:
    return s is not None and any(t.lower() in s.title.lower() for t in L[key])


def find(s, key, exact=False):
    return s.find(*L[key], exact=exact) if s is not None and s.kind == "container" else None


def find_btn(s, key):
    """Exact label first (so 'Buy Order' doesn't hit 'Create Buy Order'), then substring."""
    return find(s, key, exact=True) or find(s, key)


# ============================================================ trader

class Trader:
    @property
    def cap(self):
        """The capital limit. When compounding, it grows with the profit banked since this run started."""
        if self.base_cap is None:
            return None
        gain = self.ledger.realised - self.r0 if getattr(self, "compound", False) and hasattr(self, "r0") else 0.0
        return max(0.0, self.base_cap + gain)

    @cap.setter
    def cap(self, v):
        self.base_cap = v

    def __init__(self, gui: bzgui.Gui, events: EventQueue, dry: bool, cap: float | None):
        from bz import anvil, data, engine, execution, planner, trader, unlocks
        self.A = anvil
        self.gui, self.events, self.dry, self.cap = gui, events, dry, cap
        self.finish = False                # finish mode: no buying at all, only sell what it holds
        self.wake = False                  # an order of ours filled: start the next cycle early
        self.data, self.engine, self.planner, self.T, self.U = data, engine, planner, trader, unlocks
        self.execution = execution
        self.ts = trader.TraderSettings()
        self.ledger = trader.Ledger()
        self.r0 = self.ledger.realised      # profit banked before this run (compounding counts from here)
        self.compound = False
        acct = unlocks.load_unlocks().account or {}
        self.flipper = int(acct.get("bazaar_flipper", 0))
        self.slots_max = 14 + 7 * self.flipper
        self.use_cmd = bool(acct.get("cookie_buff", False)) if USE_BZ_COMMAND is None else USE_BZ_COMMAND
        self.names, self.npc = data.load_items()
        self.products = {}
        self.name_idx = {}
        self.tax = 0.0125
        self.no_coins_until = 0.0
        self.warned = set()
        self.unlisted = {}                 # pid -> why its stock isn't being listed (logged once per reason)
        self.log_pos = None
        self.spent_cycle = 0.0
        self.last_orders = []
        self.cancelled = set()
        self.queue_since = {}              # (pid, side) -> when we started waiting behind a short queue
        self.ah = None                     # the AH Sniper (ahflip.py) when AH trading is on: crafts hand items to it
        self.ah_rows, self.ah_scan, self.ah_scan_at = [], {}, 0.0   # last Bazaar -> AH craft scan
        self.ah_blocked = {}               # AH craft output -> don't plan it again before this time
        self.me = m.player_name() if hasattr(m, "player_name") else ""
        self.anchor = self.last_pos = self.expect_rot = None
        self.hotbar = None
        self.last_hotbar = 0.0
        self.user_at = 0.0                 # last time YOU pressed a key / clicked / moved the mouse
        self.pausing = False
        self.mouse = None
        self.mouse_moves = 0
        self.focus_at = 0.0
        self.last_watch = 0.0
        self.idling = False
        self.watch()                       # remember where we stand and look
        self.refresh_market()              # names + index before the first log read, so resumed lines map to products
        self.recipes = []
        self.inv_full_said = False
        if CRAFTING:
            try:
                allowed, _ = unlocks.split_recipes(data.load_recipes(), unlocks.load_unlocks())
                self.recipes = [r for r in allowed if r["ingredients"]]   # non-Bazaar ingredients: dropped by the planner
            except Exception as e:             # no recipe data: just flip
                log(f"recipes unavailable ({e}); flipping only")
        self.anvil_on = ANVIL and CRAFTING and self.use_cmd   # /av needs the Booster Cookie
        self.anvil_tmax = anvil.load_table_max() if self.anvil_on else {}
        self.miss = {}                     # (side, pid) -> cycles in a row a tracked order was not listed
        self.craft_fails = {}              # craft output -> Quick Craft attempts in a row that made nothing
        self.stacks = self.load_stacks()   # item id -> stack size, read from the game (not every item stacks to 64)
        self.compact = {}                  # raw id -> (compacted id, raw per item): your Personal Compactor's slots
        for target in COMPACTOR:
            r = next((r for r in self.recipes if r["output"] == target and r["count"] == 1
                      and len(r["ingredients"]) == 1), None)
            if r:
                (raw, q), = r["ingredients"].items()
                self.compact[raw] = (target, q)
        self.trends = {}                   # item id -> 7-day Trend (from the planner), for spike-proof valuations
        self.stuck_said = set()            # items reported as "more than max_cut_loss under cost" (once a run)
        self.inv_said = 0.0                # last "what's filling your inventory" report
        self.cooldown_until = 0.0          # Hypixel's order-placing cooldown
        self.pending_flip = None           # (pid, qty, cost) between typing a flip price and "Order Flipped!"
        self.no_trade = set()              # item ids never flipped or crafted (\\farm puts its crops here)
        self.cancel_result = None          # "ok" / "error" from the Bazaar's chat after Cancel Order
        self.stash_at = None               # when Hypixel last said items are stashed away
        self.stash_tried = 0.0
        self.missing_since = {}            # pid -> when its ledger stock was first seen missing (this run)
        self.home_look = None              # anti-AFK looks wander around this (yaw, pitch), set on the first move
        self.snipe_check = None            # () -> True when an AH snipe is waiting (\\bzauto run ... ah <cap>)

    # ---------------- events / pacing
    def pump(self):
        try:
            while True:
                ev = self.events.get(block=False)
                if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
                if ev.type == EventType.KEY and ev.action == 1 or ev.type == EventType.MOUSE:
                    self.user_seen("key" if ev.type == EventType.KEY else "mouse button")
                if ev.type == EventType.CHAT:
                    self.route_chat(bzgui.clean(ev.message))
                if ev.type == EventType.WORLD:
                    server_moved(ev)
        except queue.Empty:
            pass
        if self.gui.key_down(STOP_KEY):
            raise Stop()
        check_moved()                          # (before watch(): the move itself is a "teleport")
        backlog = self.log_pos is None         # the first read replays chat from while the trader was stopped
        for line in self.read_game_log():
            if backlog and not line.startswith("[Bazaar]"):
                continue                       # (old messages must not set off the alarm)
            self.route_chat(line)
        self.watch()

    def safe_point(self):
        """Between two Bazaar actions (nothing half done): if an AH snipe is waiting, leave the cycle for it."""
        if self.snipe_check is not None and not self.pausing and self.snipe_check():
            raise SnipeNow()

    def user_seen(self, what):
        """Real keyboard/mouse input on this PC. The trader's own clicks and turns don't produce any."""
        self.user_at = time.time()
        if not self.pausing:
            log(f"user input ({what}): pausing")
            raise UserActive()

    def user_recent(self, secs=5.0):
        return time.time() - self.user_at < secs

    def wait_until_quiet(self):
        """You're using the game. Wait (END still stops; DMs/staff/teleports still alarm) until you've left it alone
        for USER_QUIET seconds, then forget where things were so your changes don't set off the watchdog."""
        say(f"§7You're using the game; trader paused. It carries on {USER_QUIET}s after you stop.")
        self.pausing = True
        try:
            while time.time() - self.user_at < USER_QUIET:
                self.sleep(0.5)
        finally:
            self.pausing = False
        self.forget_place()
        say("§7Carrying on.")

    def forget_place(self):
        """Forget where we stood, looked and what we held, so the watchdog starts fresh from here."""
        self.anchor = self.expect_rot = self.hotbar = None
        self.mouse = None
        self.last_watch = 0.0
        self.watch()

    def route_chat(self, text):
        note_server_chat(text)
        if "stashed away" in text.lower():
            self.stash_at = time.time()          # Hypixel put items in your stash (no room when they came)
        if text.startswith("[Bazaar]"):
            self.on_chat(text)
        elif text.startswith("[Auction]") and self.ah is not None:
            self.ah.on_auction_chat(text)        # "[Auction] X bought Y for N coins": claim it in a few seconds
        elif WATCHDOG and "[bzauto]" not in text:
            self.check_chat(text)

    def check_chat(self, text):
        """Stop for: a private message, anyone with a staff rank, Hypixel's AFK notices, or someone saying your name
        together with macro/bot/AFK/'are you there'. (Hypixel's periodic Watchdog announcements are ignored.)"""
        if "WATCHDOG ANNOUNCEMENT" in text.upper() or "[WATCHDOG]" in text.upper():
            return
        if self.me and re.match(rf"^(\[[^\]]+\] )*{re.escape(self.me)}: ", text, re.I):
            return                              # your own chat message
        low = text.lower()
        named = bool(self.me) and re.search(rf"(?<![A-Za-z0-9_]){re.escape(self.me)}(?![A-Za-z0-9_])", text, re.I)
        is_player_line = re.match(r"^(\[[^\]]+\] )*[A-Za-z0-9_]{3,16}: ", text) is not None
        if re.match(r"^From ", text):
            raise Interrupt(f"private message: {text[:120]}")
        if re.search(STAFF_TAG, text):
            raise Interrupt(f"staff in chat: {text[:120]}")
        if re.search(ALERT_WORDS, low) and (named or not is_player_line):
            raise Interrupt(f"chat: {text[:120]}")

    def watch(self):
        """Teleport / pushed away / camera moved by someone else."""
        if not WATCHDOG or time.time() - self.last_watch < 0.25:
            return
        self.last_watch = time.time()
        mp = self.gui.mouse_pos() if hasattr(self.gui, "mouse_pos") else None
        now = time.time()
        hand = False                                      # the mouse moved since the last check
        if mp == "away":                    # tabbed out: whatever the cursor does now isn't in the game
            self.mouse, self.mouse_moves, self.focus_at = None, 0, now
        elif mp is not None:
            moved = self.mouse is not None and math.dist(mp, self.mouse) > MOUSE_MIN_MOVE
            hand = moved
            settling = now - self.focus_at < 2.0          # just tabbed back in: the cursor jumps once
            self.mouse_moves = self.mouse_moves + 1 if moved and not settling else 0
            self.mouse = mp
            if self.mouse_moves >= 2:                     # moving across two checks in a row = a hand on the mouse
                self.mouse_moves = 0
                self.user_seen("mouse moved")
        try:
            pos = tuple(m.player().position)
            rot = tuple(m.player_orientation())
        except Exception:
            return                          # API unavailable (tests) or a loading screen: check next time
        if self.user_recent():                  # you're playing: whatever moved, you moved it
            self.anchor, self.last_pos, self.expect_rot, self.hotbar = pos, pos, rot, None
            return
        if self.anchor is None:
            self.anchor, self.last_pos, self.expect_rot = pos, pos, rot
            return
        jump = math.dist(pos, self.last_pos)
        self.last_pos = pos
        away = math.dist(pos, self.anchor)
        if (jump > WATCH_TELEPORT or away > WATCH_DRIFT) and REJOIN and (reboot_pending() or hop_pending()):
            why = "Hypixel's server restart: the evacuation" if reboot_pending() else "a server hop"
            log(f"moved {max(jump, away):.1f} blocks during {why}, rejoining")
            _SERVER["moved"] = time.time()
            raise ServerMoved()
        if jump > WATCH_TELEPORT:
            raise Interrupt(f"teleported {jump:.1f} blocks")
        if away > WATCH_DRIFT:
            raise Interrupt(f"moved {away:.1f} blocks from where it started")
        if time.time() - self.last_hotbar > 2.0:            # the held slot: the trader never changes it
            self.last_hotbar = time.time()
            try:
                sel = next((it.slot for it in m.player_inventory() if getattr(it, "selected", False)), None)
            except Exception:
                sel = self.hotbar
            if sel is not None and self.hotbar is not None and sel != self.hotbar:
                raise Interrupt(f"held hotbar slot changed {self.hotbar} -> {sel}")
            if sel is not None:
                self.hotbar = sel
        if getattr(self, "turning", False):
            return                                        # the trader is turning the camera itself
        dyaw = abs((rot[0] - self.expect_rot[0] + 180) % 360 - 180)
        dpitch = abs(rot[1] - self.expect_rot[1])
        if max(dyaw, dpitch) > WATCH_LOOK and hand:
            self.user_seen("camera turned with the mouse")   # your hand on the mouse, not someone else
        if max(dyaw, dpitch) > WATCH_LOOK:
            raise Interrupt(f"camera moved {max(dyaw, dpitch):.0f} degrees by someone else")

    def read_game_log(self):
        """Hypixel's [Bazaar] chat doesn't reach Minescript's chat listener (seen 2026-12-14), so tail latest.log.
        The read position is kept in the ledger, so claims made while the trader was stopped still count."""
        try:
            size = os.path.getsize(GAME_LOG)
            with open(GAME_LOG, "rb") as f:
                head = f.readline(300).decode("utf-8", "replace")      # the first line identifies the file
                if self.log_pos is None:
                    gl = self.ledger.game_log
                    self.log_pos = gl.get("pos", size) if gl.get("head") == head and gl.get("pos", 0) <= size else size
                    log(f"game log {GAME_LOG} (resume at {self.log_pos:,} of {size:,})")
                    self.ledger.game_log = {"head": head, "pos": self.log_pos}
                    self.ledger.save()
                    self.log_saved = time.time()
                if size < self.log_pos:          # new game session: latest.log was rotated
                    self.log_pos = 0
                f.seek(self.log_pos)
                chunk = f.read()
        except OSError as e:
            if "gamelog" not in self.warned:
                self.warned.add("gamelog")
                say(f"§cCan't read the game log ({e}); fills won't be tracked. Press END.")
            return []
        cut = chunk.rfind(b"\n") + 1               # only whole lines
        chunk = chunk[:cut]
        self.log_pos += cut
        if cut:
            self.ledger.game_log = {"head": head, "pos": self.log_pos}
            if time.time() - getattr(self, "log_saved", 0) > 10:
                self.ledger.save()
                self.log_saved = time.time()
        out = []
        for raw in chunk.decode("utf-8", "replace").splitlines():
            raw = bzgui.clean(raw)                   # "was filled!" lines carry § colour codes
            if "[CHAT] " in raw:
                out.append(raw.split("[CHAT] ", 1)[1].strip())
        return out

    def sleep(self, secs: float):
        end = time.time() + secs
        while True:
            self.pump()
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.1, left))

    def on_chat(self, msg: str):
        low = msg.lower()
        if "error cancelling your order" in low:
            self.cancel_result = "error"
        elif "cancelled! refunded" in low:
            self.cancel_result = "ok"
        if "placing orders is on cooldown" in msg.lower():
            self.cooldown_until = time.time() + COOLDOWN_S
        fm = re.search(r"Order Flipped! ([\d,]+)x (.+?) for ", msg)
        if fm:
            log(f"CHAT {bzgui.clean(msg)}")
            self.book_flip(self.name_idx.get(fm.group(2).strip().lower()), int(fm.group(1).replace(",", "")))
            return
        ev = self.T.parse_chat(msg)
        if not ev:
            return
        log(f"CHAT {bzgui.clean(msg)}")
        pid = self.name_idx.get(ev.name.lower()) if ev.name else None
        now = time.time()
        if ev.kind == "claimed_items" and pid and ev.qty:
            self.ledger.bought(pid, ev.qty, ev.coins / ev.qty, now)
        elif ev.kind == "claimed_coins" and pid:
            self.ledger.sold(pid, ev.qty, ev.coins)
        elif ev.kind == "buy_setup" and pid:
            self.ledger.get(pid).buy_started = now
        elif ev.kind == "sell_setup" and pid:
            self.ledger.get(pid).listed = now
        elif ev.kind == "filled" and pid and pid in self.ledger.items:
            self.wake = True
        elif ev.kind == "no_coins":
            self.no_coins_until = now + 600
            say("§cNot enough coins in purse; pausing new orders for 10 min.")
        elif ev.kind == "error":
            say(f"§cBazaar: {ev.name}")
        self.ledger.save()

    # ---------------- GUI primitives
    def click(self, slot, wait=True, nav=True, button=0):
        """Click a slot once the menu really shows it. nav=True: the click opens another menu, so wait until the
        title changes (Hypixel updates contents before it switches menus; a second click too early lands on
        the next menu). nav=False (claiming): wait for any change in the contents."""
        if slot is None:
            raise RuntimeError("button not found on " + repr(getattr(self.gui.screen(), "title", None)))
        self.sleep(menu_wait(CLICK_DELAY))
        if random.random() < HESITATE[0]:          # now and then a person hesitates
            self.sleep(menu_wait(HESITATE[1:]))

        def shows(x):
            return x is not None and any(sl.index == slot.index and sl.name == slot.name for sl in x.slots)

        cur = self.gui.screen()
        if not shows(cur):
            cur = self.gui.wait_for(shows, 3.0)
            if cur is None:
                raise RuntimeError(f"button {slot.name!r} is no longer on screen")
        log(f"{'right-' if button else ''}click {slot.index} {slot.name!r} on {cur.title!r}")
        self.gui.click(slot.index, button)
        if not wait:
            return None
        if nav:
            key = (cur.kind, cur.title)
            s = self.gui.wait_for(lambda x: x is not None and (x.kind, x.title) != key, SCREEN_TIMEOUT)
        else:
            s = self.gui.wait_change(cur, SCREEN_TIMEOUT)
        self.pump()
        return s

    def wait(self, pred, timeout=SCREEN_TIMEOUT):
        s = self.gui.wait_for(pred, timeout)
        self.pump()
        return s

    def close(self):
        if self.gui.screen() is not None:
            self.gui.close()
            self.sleep(menu_wait(AFTER_CLOSE))

    def fail(self, what, s):
        log(f"FAILED {what}\n{describe(s)}")
        say(f"§c{what} §7(screen: {s.title if s else 'none'}; details in trader.log)")
        self.leave()
        return None

    @staticmethod
    def is_home(s):
        return find(s, "search") is not None and find(s, "manage_orders") is not None

    def leave(self):
        """Back to the Bazaar home screen via 'Go Back' buttons, waiting out Hypixel's loading moments.
        It closes the menu only when truly stuck, because reopening means turning to the NPC again."""
        if self.gui.wait_for(lambda x: x is not None, 0.4) is None:
            return None                       # no menu open (168 three-second "stuck on no screen" waits, 2026-12-16)
        for _ in range(10):
            s = self.gui.wait_for(lambda x: x is not None and (self.is_home(x) or self._back_btn(x) is not None), 3.0)
            if s is None:
                s = self.gui.screen()
                log(f"leave: stuck on {s.title if s else 'no screen'!r}")
                break
            if self.is_home(s):
                return s
            self.click(self._back_btn(s))
        if self.gui.screen() is not None:
            self.close()
        return None

    @staticmethod
    def _back_btn(s):
        if s is None or s.kind != "container":
            return None
        backs = [sl for sl in s.slots if sl.name.lower() == "go back"]
        return next((sl for sl in backs if any("bazaar" in l.lower() for l in sl.lore)), None) or \
            (backs[0] if backs else None)

    # ---------------- NPC (only when the Bazaar isn't open at all)
    def find_npc(self):
        """The Bazaar NPC body: Hypixel NPCs are player entities standing exactly under a 'Bazaar' name-tag
        armor stand. Real players can stand close to it too, so take the body nearest the tag (and, once known,
        the same NPC name as before)."""
        tags = [e for e in m.entities(max_distance=8, sort="nearest") if "bazaar" in bzgui.clean(e.name).lower()]
        if not tags:
            return None, None
        tx, ty, tz = tags[0].position
        me = m.player_name()
        bodies = []
        for e in m.players(max_distance=8, sort="nearest"):
            d = math.hypot(e.position[0] - tx, e.position[2] - tz)
            if e.name != me and d < 1.2:
                bodies.append((e.name != getattr(self, "npc_name", None), d, e))
        if not bodies:
            return tags[0], None
        bodies.sort(key=lambda b: (b[0], b[1]))
        body = bodies[0][2]
        if bodies[0][1] < 0.3:
            self.npc_name = body.name
        return tags[0], body

    def smooth_look(self, x, y, z):
        """Turn the camera to (x, y, z) along a smooth curve, like a wrist moving a mouse.
        Path: a cubic Bezier bowed slightly to one side. Speed: minimum-jerk profile (slow start, fast middle,
        gentle landing). Driven by the clock, one update per game frame, so frame timing can't make it stutter.
        No random shake. Duration grows with the angle and varies a little each time."""
        px, py, pz = m.player().position
        dx, dy, dz = x - px, y - (py + 1.62), z - pz
        yaw1 = -math.degrees(math.atan2(dx, dz))
        pitch1 = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))
        self.turn_to(yaw1, pitch1)

    def turn_to(self, yaw1, pitch1, correcting=False):
        """The smooth curved turn (see curve_turn), with the watchdog told about it."""
        self.watch()                                           # was the camera moved before we turn it?
        self.turning = True                # (mid-turn, e.g. the pause after an overshoot, the camera is ours)
        try:
            curve_turn(yaw1, pitch1, self.sleep)
        finally:
            self.turning = False
        self.expect_rot = tuple(m.player_orientation())
        self.pump()

    def idle(self, secs, wakeable=True):
        """Wait between cycles without looking AFK: every 15-35 s glance a few degrees away along the same smooth
        curve, rest, then drift back near where it was; sometimes tap sneak. The player never walks."""
        end = time.time() + secs
        first = self.gui.screen()
        base = first.title if first is not None else None   # the menu it left open (the Bazaar) is its own
        while True:
            self.safe_point()
            left = end - time.time()
            if self.wake and wakeable:               # react to a fill within a few seconds, like a person would
                self.wake = False
                say("§7An order filled; checking now.", VERBOSE)
                self.sleep(human(3, 8))
                return
            if left <= 0:
                return
            scr = self.gui.screen()
            if scr is None:
                base = None                          # menu closed (by the server or you): fine
            elif WATCHDOG and scr.title != base and not self.user_recent() and \
                    not any(k in scr.cls for k in ("ChatScreen", "PauseScreen")):
                # the trader opens nothing while it waits, so a NEW menu appearing now was opened by someone else
                raise Interrupt(f"a menu opened while waiting: {scr.title or scr.cls}")
            if not ANTI_AFK or scr is not None:
                self.sleep(min(left, 1.0))
                continue
            nap = time.time() + min(left, random.uniform(*AFK_NAP))
            while time.time() < nap and not self.wake:
                self.sleep(0.25)
                self.safe_point()
            if self.wake or time.time() >= end - 3:
                continue
            self.fidget()

    def fidget(self, depth=0):
        """One anti-AFK move, picked at random each time so there's no pattern: look somewhere new (a random walk
        around where it was facing on the first move, never straight back), look at a nearby player, a few small
        fidgets, a sneak tap, a jump, or a tiny step and back. Sometimes nothing."""
        yaw, pitch = m.player_orientation()
        if self.home_look is None:
            self.home_look = (yaw, pitch)
        hy = self.home_look[0]

        def look(dy, dp):
            y0, p0 = m.player_orientation()
            ny = hy + max(-55.0, min(55.0, ((y0 + dy - hy + 180) % 360) - 180))    # stay within ~55 deg of home
            self.turn_to(ny, max(-35.0, min(50.0, p0 + dp)))

        pick = random.choices(("look", "glance", "player", "fidgets", "sneak", "jump", "step", "none"),
                              (30, 14, 14, 10, 10, 6, 6, 10))[0]
        if pick == "look":
            look(random.choice((-1, 1)) * random.uniform(5, 35), random.uniform(-12, 12))
        elif pick == "glance":
            look(random.choice((-1, 1)) * random.uniform(20, 50), random.uniform(-15, 15))
            self.sleep(human(0.6, 3.0))
            look(random.uniform(-25, 25), random.uniform(-8, 8))
        elif pick == "player":
            me = m.player()
            others = [e for e in m.entities(type="minecraft:player", sort="nearest", limit=6, max_distance=12)
                      if e.name != me.name]
            if not others:
                return self.fidget(depth + 1) if depth < 3 else None
            e = random.choice(others)
            ex, ey, ez = me.position
            dx, dy, dz = e.position[0] - ex, e.position[1] + 1.5 - (ey + 1.62), e.position[2] - ez
            ty = -math.degrees(math.atan2(dx, dz))
            tp = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))
            look(((ty - yaw + 180) % 360) - 180, tp - pitch)
            self.sleep(human(1.0, 4.0))
        elif pick == "fidgets":
            for _ in range(random.randint(2, 4)):
                look(random.uniform(-8, 8), random.uniform(-4, 4))
                self.sleep(human(0.2, 0.9))
        elif pick == "sneak":
            for _ in range(random.choice((1, 1, 1, 2, 3))):
                m.player_press_sneak(True)
                self.sleep(human(0.12, 0.45))
                m.player_press_sneak(False)
                self.sleep(human(0.1, 0.4))
        elif pick == "jump":
            m.player_press_jump(True)
            self.sleep(human(0.08, 0.15))
            m.player_press_jump(False)
            self.sleep(0.8)
        elif pick == "step":
            keys = random.choice(((m.player_press_left, m.player_press_right),
                                  (m.player_press_right, m.player_press_left),
                                  (m.player_press_forward, m.player_press_backward),
                                  (m.player_press_backward, m.player_press_forward)))
            secs = human(0.08, 0.2)
            for press in keys:                       # a little step, then back to the same spot
                press(True)
                self.sleep(secs)
                press(False)
                self.sleep(human(0.3, 1.2))

    BAZAAR_TITLES = ("bazaar", "how many do you want", "how much do you want", "confirm buy order",
                     "confirm sell offer", "order options", "at what price", "edit sign")

    def is_bazaar_screen(self, s):
        """A Bazaar menu (or its sign). Anything else (a player's profile, the pets menu...) is a misclick."""
        if s is None:
            return False
        t = s.title.lower()
        return "➜" in s.title or s.kind == "sign" or any(k in t for k in self.BAZAAR_TITLES)

    def open_bazaar(self):
        s = self.gui.screen() or self.gui.wait_for(lambda x: x is not None, 1.5)
        if s is not None and not self.is_bazaar_screen(s):
            log(f"open_bazaar: wrong menu {s.title!r} open; closing it")
            self.close()
            s = None
        if s is not None and not self.is_home(s):
            s = self.leave()
        if self.is_home(s):
            return s
        log(f"open_bazaar: not in the Bazaar (screen {s.title if s else None!r}); reopening")
        for attempt in range(6):
            if self.use_cmd:
                m.execute("/bz")
            else:
                tag, body = self.find_npc()
                if not tag:
                    say("§cNo Booster Cookie and no Bazaar NPC within 8 blocks. Stand next to the Bazaar NPC.")
                    raise Stop()
                # aim at the NPC; if someone stands in the way, try another spot on it (head, left, right)
                spots = [(0, random.uniform(1.0, 1.5), 0), (0, random.uniform(1.6, 1.8), 0),
                         (-0.3, random.uniform(0.9, 1.5), 0), (0.3, random.uniform(0.9, 1.5), 0)]
                tgt = None
                for i, (side, h, _) in enumerate(spots):
                    tgt = m.player_get_targeted_entity(4)
                    if tgt is not None and body is not None and tgt.name == body.name:
                        break
                    bx, by, bz = body.position if body else tag.position
                    px, _, pz = m.player().position
                    d = math.hypot(bx - px, bz - pz) or 1.0
                    ox, oz = -(bz - pz) / d * side, (bx - px) / d * side     # sideways, across the line of sight
                    self.smooth_look(bx + ox + random.uniform(-0.1, 0.1), by + h, bz + oz + random.uniform(-0.1, 0.1))
                    self.sleep(human(0.1, 0.25))
                tgt = m.player_get_targeted_entity(4)
                log(f"NPC attempt {attempt + 1}: body {body.name if body else None!r}, "
                    f"looking at {bzgui.clean(tgt.name) + ' ' + tgt.type if tgt else 'nothing'}")
                if body is not None and tgt is not None and tgt.name != body.name and "player" in tgt.type:
                    log("someone is in the way; waiting for them to move")
                    self.sleep(human(1.5, 3.0))
                    continue
                m.player_press_use(True)
                self.sleep(human(0.06, 0.12))
                m.player_press_use(False)
            s = self.wait(lambda x: x is not None, 4)
            if s is not None and not self.is_bazaar_screen(s):
                log(f"misclick opened {s.title!r}; closing and trying again")
                self.close()
                self.sleep(human(0.6, 1.2))
                continue
            s = self.wait(self.is_home, 3) if s is not None else None
            if s:
                return s
            self.sleep(menu_wait(REREAD))
        return self.fail("couldn't open the Bazaar", self.gui.screen())

    def open_manage(self):
        self.safe_point()
        s = self.open_bazaar()
        if not s:
            return None
        s = self.click(find(s, "manage_orders"))
        s = self.wait(lambda s: s is not None and s.kind == "container" and
                      (title_has(s, "orders_title") or self.T.parse_orders(s.slots)))
        return s or self.fail("couldn't open Manage Orders", self.gui.screen())

    def open_product(self, pid):
        self.safe_point()
        name = bzgui.clean(self.names.get(pid))

        def target(s):
            """The product page, or the search-result slot for this product (matched by SkyBlock id, then name)."""
            if s is None or s.kind != "container":
                return None
            if find(s, "create_buy"):
                return "page"
            return next((sl for sl in s.slots if sl.sb_id == pid), None) or s.find(name, exact=True)

        if self.use_cmd:
            self.close()
            m.execute(f"/bz {name}")
        else:
            s = self.open_bazaar()
            if not s:
                return None
            self.click(find(s, "search"))
            if not self.wait(lambda s: s is not None and s.kind == "sign"):
                return self.fail("search sign didn't open", self.gui.screen())
            self.sleep(menu_wait(CLICK_DELAY))
            self.gui.fill_sign(name[:15])          # sign lines hold ~15 characters
        s = self.wait(target)
        t = target(s)
        if s is not None:
            self.learn_stacks(s.slots, pid, name)
        if t is not None and t != "page":
            locked = next((l for l in t.lore if any(k in l.lower() for k in ("haven't analyzed", "haven't unlocked"))), None)
            if locked:          # e.g. garden mutations: "You haven't analyzed this mutation!" -> can't open its page
                self.ledger.get(pid).blocked_until = time.time() + 7 * 86400
                self.ledger.save()
                say(f"§eSkipping {name} for a week: {locked}")
                self.leave()
                return None
            self.click(t)
            s = self.wait(lambda s: find(s, "create_buy") is not None)
        if s:
            self.learn_stacks(s.slots, pid, name)
            return s
        self.ledger.get(pid).blocked_until = time.time() + 6 * 3600     # don't keep planning what we can't find
        return self.fail(f"couldn't open the product page for {name} (skipping it for 6 h)", self.gui.screen())

    def confirm_price(self, s):
        for sl in s.slots:
            for line in sl.lore:
                if any(k in line.lower() for k in L["price_line"]):
                    v = self.T.parse_num(line.split(":", 1)[-1])
                    if v:
                        return v
        return None

    # ---------------- actions
    def cooling(self):
        return time.time() < self.cooldown_until

    @staticmethod
    def unit_price(slot):
        """'Unit price: 455.1 coins' from a pricing button's lore."""
        for line in (slot.lore if slot else []):
            if line.lower().startswith("unit price"):
                from bz.trader import parse_num
                return parse_num(line.split(":", 1)[-1])
        return None

    def jump(self, pid, side, chase=False):
        """How far a NEW order steps past the best price: 0.1, or into the spread when the top is crowded
        (a penny war). Not on relists, so undercut wars can't walk the price down in big steps; except chase=True:
        an outbid craft INGREDIENT, whose penny war would otherwise hold the rest of the set idle (2026-12-15: a
        Glistening Scale outbid by 0.1 six times in an hour while a 905k Hydra Heart waited for it)."""
        prod = self.products.get(pid)
        it = self.ledger.items.get(pid)
        if not prod or (not chase and it and [t for t in it.relists if time.time() - t < 3600]):
            return 0.1
        from bz.book import near_top_orders
        rivals = near_top_orders((prod.bids if side == "buy" else prod.asks) or [])
        bid, ask = self.real_top(pid, "bid"), self.real_top(pid, "ask")
        if rivals < CROWD_RIVALS or not bid or not ask or ask <= bid:
            return 0.1
        return max(0.1, round(min(JUMP_SPREAD * (ask - bid), JUMP_MAX * (ask if side == "sell" else bid)), 1))

    def sell_target(self, pid, qty):
        """Our sell offer price: bait-free best offer minus the jump, never at or below the top buy order."""
        ask = self.real_top(pid, "ask", qty)
        if not ask:
            return None
        p = ask - self.jump(pid, "sell")
        bid = self.real_top(pid, "bid")
        return round(max(p, bid + 0.1) if bid and bid + 0.1 < ask else p, 1)

    def set_price(self, s, key, target, side, name):
        """On the price screen: click the preset button (key) when it gives the target (or better for us), else
        type the target in with Custom Price. Returns the confirm screen, or None."""
        btn = find(s, key)
        bp = self.unit_price(btn)
        better = bp is not None and (bp <= target + 0.05 if side == "buy" else bp >= target - 0.05)
        exact = bp is not None and abs(bp - target) < 0.05
        custom = find(s, "custom_price")
        if bp is not None and not self.T.price_ok(bp, target, self.ts):
            # far off (> price_tolerance): the API snapshot is stale or the market jumped; don't guess
            self.fail(f"{name}: the menu's price {bp:,.1f} is far from the expected {target:,.1f}; skipped", s)
            return None
        if btn and (bp is None or exact or (better and self.jump_off)):
            self.click(btn)
        elif custom:
            log(f"{name}: preset gives {bp}, target {target:,.1f}: typing it with Custom Price")
            self.click(custom)
            if not self.wait(lambda x: x is not None and x.kind == "sign"):
                self.fail("price sign didn't open", self.gui.screen())
                return None
            self.sleep(menu_wait(CLICK_DELAY))
            self.gui.fill_sign(f"{target:.1f}")
        elif btn:
            self.click(btn)
        else:
            self.fail(f"no price button for {name}", s)
            return None
        title = "confirm_buy_title" if side == "buy" else "confirm_sell_title"
        btn_key = "confirm_buy" if side == "buy" else "confirm_sell"
        c = self.wait(lambda x: title_has(x, title) and find_btn(x, btn_key) is not None)
        if c is None:
            cur = self.gui.screen()
            err = next((l for sl in (cur.slots if cur else []) for l in sl.lore if "invalid price" in l.lower()
                        or "too much" in l.lower()), None)
            self.fail(f"Hypixel refused {name} at {target:,.1f}: {err}" if err else
                      f"no {side} confirm screen", cur)
        return c

    def confirm_blocked(self, s, name):
        """Confirm screens that can't be confirmed: all 14 slots used, or the placing cooldown."""
        if self.too_many_orders(s):
            n = len(getattr(self, "last_orders", None) or [])
            if 14 <= n < self.slots_max:       # Hypixel's real limit is lower than we thought: learn it
                log(f"Hypixel says the order slots are full at {n}; slots {self.slots_max} -> {n}")
                say(f"§eHypixel allows {n} orders, not {self.slots_max}; using {n}.")
                self.slots_max = n
            return self.fail(f"all order slots are in use; {name} skipped", s) or True
        if any("on cooldown" in l.lower() for sl in s.slots for l in sl.lore):
            self.cooldown_until = time.time() + COOLDOWN_S
            return self.fail(f"Hypixel's order cooldown; no new orders for {COOLDOWN_S}s", s) or True
        return False

    def place_buy(self, pid, qty, expect, jumped=False):
        """Buy order for qty at `expect` per unit (the target: bait-free top +0.1, or more for a crowded new
        order). jumped=True: the target deliberately beats the top by more than 0.1."""
        name = self.names.get(pid)
        if self.cooling():
            log(f"order cooldown: not buying {name} now")
            return False
        self.jump_off = not jumped
        s = self.open_product(pid)
        if not s:
            return False
        self.click(find(s, "create_buy"))
        s = self.wait(lambda s: find(s, "custom_amount") is not None)
        btn = find(s, "custom_amount")
        if not btn:
            return self.fail("no Custom Amount button", s)
        self.click(btn)
        if not self.wait(lambda s: s is not None and s.kind == "sign"):
            return self.fail("amount sign didn't open", self.gui.screen())
        self.sleep(menu_wait(CLICK_DELAY))
        self.gui.fill_sign(str(int(qty)))
        s = self.wait(lambda s: find(s, "top_plus") is not None or find(s, "custom_price") is not None)
        if not s:
            return self.fail("no price screen after the amount", self.gui.screen())
        s = self.set_price(s, "top_plus", round(expect, 1), "buy", name)
        if not s:
            return False
        if self.confirm_blocked(s, name):
            return False
        seen = self.confirm_price(s)
        if seen is None:
            return self.fail("can't read the price on the confirm screen; skipped", s)
        if not self.T.price_ok(seen, expect, self.ts):
            return self.fail(f"buy price {seen:,.1f} is off the expected {expect:,.1f}; skipped {name}", s)
        if seen > expect + max(expect * BAIT_SLIP, 0.15):
            return self.fail(f"{name}: 'Top Order +0.1' gives {seen:,.1f} but real buyers are at {expect - 0.1:,.1f} "
                             f"(a small order on top?); waiting", s)
        if self.margin_for(pid, seen) < self.ts.min_margin:
            return self.fail(f"{name} margin gone at {seen:,.1f}; skipped", s)
        if self.cap and self.committed(self.last_orders, self.cancelled) + qty * seen > self.cap * 1.001:
            return self.fail(f"{qty:,} {name} @ {seen:,.1f} would go over your cap; skipped", s)
        self.spent_cycle += qty * seen
        if self.dry:
            say(f"§7DRY: would buy §f{qty:,} {name} §7@ {seen:,.1f}")
            self.leave()
            return True
        self.click(find_btn(s, "confirm_buy"), wait=False)
        self.sleep(menu_wait(AFTER_CONFIRM))
        it = self.ledger.get(pid)
        it.buy_started = it.buy_started or time.time()
        self.ledger.save()
        say(f"§aBuy order§7: §f{qty:,} {name} §7@ {seen:,.1f}", VERBOSE)
        self.leave()
        return True

    def margin_for(self, pid, buy_price):
        """Profit fraction of buying pid at buy_price: as a flip, or, for a craft ingredient, of the WHOLE recipe
        (every ingredient: what's held at its cost, what's still to buy at the current top bid +0.1)."""
        it = self.ledger.items.get(pid)
        if it and it.craft_to and it.craft_ah > 0:      # sold on the AH: its proceeds after AH fees
            per_craft = self.craft_cost(it.craft_to, {pid: buy_price})
            if per_craft is None or per_craft <= 0:
                return -1.0
            return (self.ah_proceeds(it.craft_to) * max(1, it.craft_count) - per_craft) / per_craft
        if it and it.craft_to:
            sell = self.sell_value(it.craft_to)
            per_craft = self.craft_cost(it.craft_to, {pid: buy_price})
            if sell is None or per_craft is None:
                return -1.0
            return self.T.flip_margin(per_craft / max(1, it.craft_count), sell, self.tax)
        sell = self.sell_value(pid)
        return -1.0 if sell is None else self.T.flip_margin(buy_price, sell, self.tax)

    # ---------------- manipulation guards
    def real_top(self, pid, side, qty=1):
        """Best price that real competition sits at: skip tiny levels (bait) until BAIT_COINS and BAIT_FRAC of
        our amount are reached. side 'bid' (buy orders) or 'ask' (sell offers). None without data."""
        prod = self.products.get(pid)
        if not prod:
            return None
        raw = prod.bid if side == "bid" else prod.ask
        levels = getattr(prod, "bids" if side == "bid" else "asks", None) or []
        if not raw or not levels:
            return raw
        from bz.book import true_top
        return true_top(levels, max(BAIT_FRAC * qty, BAIT_COINS / raw))

    def sell_value(self, pid, qty=1):
        """Price we count on selling pid at: bait-free best offer -0.1, and during a spike (live price over
        SPIKE_Z std-devs above its 7-day mean) no more than the 7-day median. None if there's no market."""
        ask = self.real_top(pid, "ask", qty)
        if not ask:
            return None
        v = ask - 0.1
        tr = self.trends.get(pid)
        if tr is not None and tr.z_live("ask", ask) > SPIKE_Z:
            v = min(v, tr.ask.median - 0.1)
        return v

    def buy_price(self, pid, qty=1):
        """Where our buy order should go: bait-free top buy order +0.1."""
        top = self.real_top(pid, "bid", qty)
        return top + 0.1 if top else None

    def buy_target(self, pid, qty=1, chase=False):
        """A NEW buy order's price: bait-free top + the jump (more than 0.1 in a penny war), kept below the best
        offer. -> (price, jumped)"""
        top = self.real_top(pid, "bid", qty)
        if not top:
            return None, False
        p = top + self.jump(pid, "buy", chase)
        ask = self.real_top(pid, "ask")
        if ask and p >= ask - 0.1:
            p = max(top + 0.1, ask - 0.2)
        p = round(p, 1)
        return p, p > top + 0.15

    # ---------------- craft groups (all ingredients of one craft plan share craft_to)
    def craft_members(self, out):
        """pid -> ItemState of every ingredient bought to craft `out`."""
        return {pid: it for pid, it in self.ledger.items.items() if it.craft_to == out and it.craft_q > 0}

    def craft_groups(self):
        return list(dict.fromkeys(it.craft_to for it in self.ledger.items.values() if it.craft_to))

    def craft_leaves(self, out):
        """The BOUGHT members of a group (a chain's intermediates are crafted, never bought)."""
        return {pid: it for pid, it in self.craft_members(out).items() if not it.craft_mid}

    def chain_steps(self, out):
        """A chain group's craft list (deepest first, the final last); [] for a one-step craft."""
        return next((it.craft_steps for it in self.craft_members(out).values() if it.craft_steps), [])

    def chain_items(self):
        """Every item a running chain crafts (intermediates are often not Bazaar products)."""
        return {st[0] for it in self.ledger.items.values() if it.craft_to for st in it.craft_steps}

    def auto_step(self, step):
        """A chain step your Personal Compactor does by itself (raw -> its compacted form, nothing else)."""
        item, _, cnt, ings = step
        return len(ings) == 1 and cnt == 1 and self.compact.get(ings[0][0]) == (item, ings[0][1])

    def compactor_clash(self, o):
        """Would your Personal Compactor eat items of this trade before they're used or sold? A compactor input may
        only be bought as a chain leaf whose sole use is the compactor's own step."""
        raws = set(self.compact)
        if not raws:
            return False
        steps = list(getattr(o, "steps", ()))
        if o.output in raws or any(st[0] in raws for st in steps):
            return True
        if not steps:
            return any(i in raws for i, _ in o.inputs)
        uses = [st for st in steps if any(i in raws for i, _ in st[3])]
        return any(i in raws for i, _ in o.final) or not all(self.auto_step(st) for st in uses)

    def sync_compactor(self, out, inv):
        """Book what the compactor made from a chain's raw items: the compacted items that appeared beyond the
        ledger, but no more than the trader's raw items that left the inventory. -> crafts booked"""
        booked = 0
        for step in self.chain_steps(out):
            if not self.auto_step(step):
                continue
            item, per_final, cnt, ((raw, q),) = step
            r = self.ledger.items.get(raw)
            if not r or r.craft_to != out or r.lot.qty < q:
                continue
            mid = self.ledger.items.get(item)
            mine = mid.lot.qty if mid and mid.craft_to == out else 0
            gone = max(0, r.lot.qty - inv.get(raw, 0)) // q             # raw pearls the compactor took
            made = min(gone, max(0, inv.get(item, 0) - mine) // cnt)
            if made < 1:
                continue
            cost = q * r.lot.cost
            r.lot.qty -= made * q
            if r.lot.qty <= 0:
                r.lot = self.T.Lot()
            self.ledger.bought(item, made * cnt, cost / cnt)
            it = self.ledger.get(item)
            lead = self.craft_leaves(out)
            lead = next(iter(lead.values())) if lead else r
            it.craft_to, it.craft_q, it.craft_count = out, per_final * cnt, lead.craft_count
            it.craft_n, it.craft_stop, it.craft_steps, it.craft_mid = lead.craft_n, lead.craft_stop, lead.craft_steps, True
            self.ledger.save()
            booked += made
            log(f"compactor made {made * cnt:,} {self.names.get(item, item)} from {made * q:,} {self.names.get(raw, raw)}")
        return booked

    @staticmethod
    def chain_plan(steps, held, finals):
        """Top-down: to make `finals` final crafts from what's `held` (intermediates are used first), how many
        crafts each step needs and how many units of every item are needed. -> (crafts, need)"""
        need, crafts = {}, {}
        for i, (item, _, cnt, ings) in enumerate(reversed(steps)):
            n = finals if i == 0 else math.ceil(max(0, need.get(item, 0) - held.get(item, 0)) / cnt)
            crafts[item] = n
            for ing, q in ings:
                need[ing] = need.get(ing, 0) + q * n
        return crafts, need

    def chain_held(self, out, inv=None):
        """Units of each member the trader holds (per the ledger, and, given inv, also in the inventory)."""
        return {pid: (it.lot.qty if inv is None else min(it.lot.qty, inv.get(pid, 0)))
                for pid, it in self.craft_members(out).items()}

    def chain_sets(self, out, inv=None):
        """Complete final crafts a chain group could still finish from what it holds (leaves + intermediates)."""
        steps, leaves = self.chain_steps(out), self.craft_leaves(out)
        held = self.chain_held(out, inv)
        crafted = {st[0] for st in steps}

        def ok(k):
            _, need = self.chain_plan(steps, held, k)
            return all(need.get(i, 0) <= held.get(i, 0) for i in need if i not in crafted)
        lo, hi = 0, max([it.craft_n for it in leaves.values()] + [0]) + 1
        while lo + 1 < hi:                      # largest k that's feasible (feasibility only shrinks as k grows)
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if ok(mid) else (lo, mid)
        return lo

    def chain_progress(self, out, inv=None):
        """Can any step of a running chain craft at least once now (raw items compressed as they arrive)?"""
        steps = self.chain_steps(out)
        held = self.chain_held(out, inv)
        finals = max([it.craft_n for it in self.craft_leaves(out).values()] + [0])
        crafts, _ = self.chain_plan(steps, held, finals)
        return any(crafts.get(st[0], 0) >= 1 and all(held.get(i, 0) >= q for i, q in st[3])
                   for st in steps if not self.auto_step(st))

    @staticmethod
    def sets_held(members, inv=None):
        """Complete ingredient sets the trader holds (per the ledger, and, given inv, also in the inventory)."""
        if not members:
            return 0
        return min((it.lot.qty if inv is None else min(it.lot.qty, inv.get(pid, 0))) // it.craft_q
                   for pid, it in members.items())

    def craft_cost(self, out, prices=None):
        """Coins per craft of `out`: per ingredient, the part held at its cost and the part still to buy at
        prices[pid] (default: top bid +0.1). None if a missing part has no price."""
        if self.chain_steps(out):
            return self.chain_cost(out, prices)
        members = self.craft_members(out)
        if not members:
            return None
        total = 0.0
        for pid, it in members.items():
            price = (prices or {}).get(pid)
            prod = self.products.get(pid)
            if price is None and prod and prod.bid:
                price = self.buy_price(pid, max(1, it.craft_n) * it.craft_q)
            need = max(it.craft_n, 1) * it.craft_q
            held = min(it.lot.qty, need)
            if held < need and price is None:
                return None
            total += (held * it.lot.cost + (need - held) * (price or 0.0)) / need * it.craft_q
        return total

    def chain_cost(self, out, prices=None):
        """Coins per final craft of a chain: everything the group holds at its cost (leaves AND intermediates already
        crafted from them), plus the bought items still missing at prices[pid] (default: top bid +0.1)."""
        leaves = self.craft_leaves(out)
        finals = max([it.craft_n for it in leaves.values()] + [0])
        if not leaves or finals < 1:
            return None
        held = self.chain_held(out)
        _, need = self.chain_plan(self.chain_steps(out), held, finals)
        total = sum(it.lot.qty * it.lot.cost for it in self.craft_members(out).values())
        for pid, it in leaves.items():
            missing = max(0, need.get(pid, 0) - held.get(pid, 0))
            if missing:
                price = (prices or {}).get(pid)
                if price is None and getattr(self.products.get(pid), "bid", None):
                    price = self.buy_price(pid, missing)
                if price is None:
                    return None
                total += missing * price
        return total / finals

    def craft_pays(self, out, members):
        """For a group that was given up: is a complete set worth more crafted than sold as ingredients?"""
        if self.ah_group(out):
            cnt = max(1, next(iter(members.values())).craft_count)
            as_ingredients = sum(it.craft_q * max(0.0, (getattr(self.products.get(pid), "ask", 0) or 0) - 0.1)
                                 for pid, it in members.items())
            return self.ah is not None and self.ah_proceeds(out) * cnt >= as_ingredients
        o = self.products.get(out)
        if not o or not o.ask or self.anvil_refused(out):
            return False
        cnt = max(1, next(iter(members.values())).craft_count)
        as_ingredients = sum(it.craft_q * max(0.0, (getattr(self.products.get(pid), "ask", 0) or 0) - 0.1)
                             for pid, it in members.items() if not it.craft_mid)
        return (o.ask - 0.1) * cnt >= as_ingredients

    def drop_group(self, out, why):
        """Give up a craft plan as a unit: its open buys get cancelled, complete sets still get crafted when that
        beats selling the ingredients, and the rest is sold."""
        members = self.craft_members(out)
        if members and any(it.craft_ah > 0 for it in members.values()):
            self.ah_blocked[out] = time.time() + AHCRAFT_BLOCK_S
        if members and not all(it.craft_stop for it in members.values()):
            for it in members.values():
                it.craft_stop = True
            self.ledger.save()
            say(f"§eDropping the {self.names.get(out, out)} craft: {why}", VERBOSE)

    def end_group(self, out):
        """The plan is over: the ingredients become ordinary stock (leftovers are sold)."""
        for pid, it in self.craft_members(out).items():
            if it.craft_mid and it.lot.qty and not getattr(self.products.get(pid), "ask", None):
                # crafted halfway and not sold on the Bazaar: the trader can't sell it, so its cost is a loss
                say(f"§e{it.lot.qty:,} {self.names.get(pid, pid)} left over from the {self.names.get(out, out)} "
                    f"chain (not on the Bazaar): they're yours now; their cost is booked as a loss")
                self.ledger.sold(pid, it.lot.qty, 0.0)
            it.craft_to, it.craft_q, it.craft_count, it.craft_n, it.craft_stop = "", 0, 1, 0, False
            it.craft_steps, it.craft_mid, it.craft_ah = [], False, 0.0
        self.craft_fails.pop(out, None)
        self.ledger.save()

    def craft_fit(self, ings, count):
        """Most crafts to buy at once. One ingredient: CRAFT_MAX_LOADS inventories (it's crafted as it arrives).
        Several: every ingredient AND the product must fit in the free inventory at the same time, so a half-claimed
        set can never fill the inventory and block the rest."""
        free = self.free_inventory_slots()
        if len(ings) == 1:
            i, q = ings[0]
            return CRAFT_MAX_LOADS * max(0, free - CRAFT_SPARE_SLOTS) * self.stack(i) // q
        free -= CRAFT_SPARE_SLOTS

        def slots(n):
            return sum(math.ceil(n * q / self.stack(i)) for i, q in ings) + math.ceil(n * count / 64)

        n = max(0, free * 64 // sum(q for _, q in ings))
        while n > 0 and slots(n) > free:
            n -= 1
        return n

    def chain_fit(self, opp):
        """Most chain crafts to buy at once: what must wait in the inventory together (inputs of multi-ingredient
        steps, the product) fits in the free slots, and raw items compressed on arrival take <= CHAIN_MAX_LOADS loads."""
        free = self.free_inventory_slots() - CRAFT_SPARE_SLOTS
        if free < 1:
            return 0
        resting, compressed = self.engine.chain_footprint(opp.inputs, opp.steps, opp.final)
        caps = [CHAIN_MAX_LOADS * free * self.stack(i) // q for i, q in opp.inputs if i in compressed]

        def slots(n):
            return sum(math.ceil(n * u / self.stack(i)) for i, u in resting.items()) + \
                math.ceil(n * opp.count / self.stack(opp.output))
        n = min(caps + [free * 64])
        while n > 0 and slots(n) > free:
            n = n - 1 if slots(n) <= free + 2 else n * free // max(1, slots(n))
        return max(0, n)

    def craft_failed(self, what):
        """Log the crafting menu and just close it ('Go Back' there leads to the SkyBlock Menu, not the Bazaar)."""
        s = self.gui.screen()
        log(f"FAILED {what}\n{describe(s)}")
        say(f"§c{what} §7(details in trader.log)")
        self.close()
        return 0

    def craft(self, out):
        """Turn complete ingredient sets we hold into `out` with Hypixel's Quick Craft (/craft), one craft per
        click, and move the cost from the ingredient lots to the product's. Returns crafts made."""
        if self.chain_steps(out):
            return self.craft_chain(out)
        members = self.craft_members(out)
        if not members:
            return 0
        inv = self.inventory_counts()
        have = {pid: inv.get(pid, 0) for pid in members}
        k = self.sets_held(members, inv)
        if k < 1:
            return 0
        cnt = max(1, next(iter(members.values())).craft_count)
        oname = self.names.get(out, out)
        iname = " + ".join(f"{k * it.craft_q:,} {self.names.get(pid, pid)}" for pid, it in members.items())
        if self.dry:
            say(f"§7DRY: would craft {k} {oname} from {iname}")
            return 0
        ah = self.ah_group(out)
        if ah and self.ah is None:
            log(f"AH craft {out}: AH trading is off this run; holding the ingredients until it's on")
            return 0
        before = {sl.uuid for sl in self.gui.inventory() if sl.sb_id == out and sl.uuid} if ah else set()
        if not self.quick_craft(out, k):
            return 0
        after = self.inventory_counts()
        crafted = min(max(0, have[pid] - after.get(pid, 0)) // it.craft_q for pid, it in members.items())
        if crafted:
            cost = sum(it.lot.cost * it.craft_q for it in members.values())     # coins per craft
            for it in members.values():
                it.lot.qty -= crafted * it.craft_q
                if it.lot.qty <= 0:
                    it.lot = self.T.Lot()
                it.craft_n = max(0, it.craft_n - crafted)
            self.ledger.bought(out, crafted * cnt, cost / cnt)
            self.ledger.save()
            if ah:
                self.ah_handoff(out, crafted * cnt, cost / cnt, before)
            used = " + ".join(f"{crafted * it.craft_q:,} {self.names.get(pid, pid)}" for pid, it in members.items())
            say(f"§aCrafted§7 {crafted * cnt:,} {oname} from {used}", VERBOSE)
        else:
            log(f"craft: clicking Quick Craft for {oname} used none of {iname}")
        return crafted

    def craft_chain(self, out):
        """One pass over a chain group, deepest step first: craft every step as far as the held items allow and the
        plan still needs (raw items get compressed as they arrive), then the final product once a set is there.
        Costs move step by step: an intermediate's cost = what it used. A dropped chain only crafts toward complete
        final crafts. Returns crafts made (all steps)."""
        members, steps = self.craft_members(out), self.chain_steps(out)
        leaves = self.craft_leaves(out)
        if not members or not steps or not leaves:
            return 0
        lead = next(iter(leaves.values()))
        inv = self.inventory_counts()
        held = self.chain_held(out, inv)
        dropped = any(it.craft_stop for it in members.values())
        finals = self.chain_sets(out, inv) if dropped else max(it.craft_n for it in leaves.values())
        need_crafts, _ = self.chain_plan(steps, held, finals)
        made_total = clicks = 0
        for item, per_final, cnt, ings in steps:
            final = item == out
            if self.auto_step((item, per_final, cnt, ings)):
                continue                                 # the Personal Compactor does this one (sync_compactor)
            possible = min(held.get(i, 0) // q for i, q in ings)
            n = min(need_crafts.get(item, 0), possible, MAX_CLICKS_PER_PASS - clicks)
            if n < 1:
                continue
            name = self.names.get(item, item)
            used = " + ".join(f"{n * q:,} {self.names.get(i, i)}" for i, q in ings)
            if self.dry:
                say(f"§7DRY: would craft {n * cnt:,} {name} from {used}")
                for i, q in ings:
                    held[i] = held.get(i, 0) - n * q
                held[item] = held.get(item, 0) + n * cnt
                continue
            before = self.inventory_counts()
            if not self.quick_craft(item, n):
                break
            after = self.inventory_counts()
            made = min(max(0, before.get(i, 0) - after.get(i, 0)) // q for i, q in ings)
            if made < 1:
                log(f"chain {out}: clicking Quick Craft for {name} used none of {used}")
                break
            cost = 0.0                                   # coins per craft of this step
            for i, q in ings:
                it = self.ledger.get(i)
                cost += q * it.lot.cost
                it.lot.qty -= made * q
                if it.lot.qty <= 0:
                    it.lot = self.T.Lot()
                held[i] = held.get(i, 0) - made * q
            self.ledger.bought(item, made * cnt, cost / cnt)
            held[item] = held.get(item, 0) + made * cnt
            if final:
                for it in members.values():
                    it.craft_n = max(0, it.craft_n - made)
            else:
                it = self.ledger.get(item)
                it.craft_to, it.craft_q, it.craft_count = out, per_final * cnt, lead.craft_count
                it.craft_n, it.craft_stop, it.craft_steps, it.craft_mid = lead.craft_n, lead.craft_stop, steps, True
                members[item] = it
            self.ledger.save()
            made_total += made
            clicks += made
            say(f"§aCrafted§7 {made * cnt:,} {name} from "
                + " + ".join(f"{made * q:,} {self.names.get(i, i)}" for i, q in ings), VERBOSE)
            if made < n:
                break                                    # Quick Craft stopped early: the next cycle carries on
        return made_total

    def quick_craft(self, out, k):
        """Open /craft and click Quick Craft for `out` k times (one craft per click). False if it's not offered.
        A book above level I is made in the anvil instead (anvil_combine)."""
        if self.A.source_of(out):
            return self.anvil_combine(out, k)
        oname = self.names.get(out, out)
        self.close()
        m.execute("/craft")

        def suggestion(s):
            return next((sl for sl in s.slots if sl.sb_id == out), None) if s is not None else None

        def loaded(s):
            """'Craft Item' with its contents in: Hypixel shows the title first and fills the slots a moment later
            (2026-12-15: two 'not offered' failures while the suggestion was about to appear)."""
            return s is not None and s.kind == "container" and "craft item" in s.title.lower() and \
                (suggestion(s) is not None or any("quick craft" in sl.name.lower() for sl in s.slots))

        s = self.wait(loaded)
        if s is not None and suggestion(s) is None:
            s = self.wait(lambda x: suggestion(x) is not None, 1.5) or self.gui.screen()   # late slots
        if not loaded(s):
            return self.craft_failed("the crafting menu (/craft) didn't open or load")
        if suggestion(s) is None:             # not among the 3 Quick Craft suggestions: open the full list
            more = s.find("More Quick Craft")
            if more:
                s = self.click(more)
                s = self.wait(lambda x: suggestion(x) is not None, 4)
        if suggestion(s) is None:
            return self.craft_failed(f"Quick Craft doesn't offer {oname}")
        for _ in range(k):
            sl = suggestion(self.gui.screen())
            if sl is None:
                break
            self.click(sl, wait=False)
            self.sleep(menu_wait(CRAFT_CLICK))
        self.sleep(menu_wait((0.35, 0.6)))
        self.close()                          # anything left on the cursor drops back into the inventory
        self.sleep(menu_wait((0.2, 0.4)))
        return True

    # ---------------- anvil (book combines)
    def anvil_recipes(self):
        if not self.anvil_on:
            return []
        return self.A.recipes(self.products, self.anvil_tmax, self.A.load_learned())

    def anvil_refused(self, out):
        """Does the group for `out` need a combine the anvil has refused (the product or any chain step)?"""
        blocked = set(self.A.load_learned()["blocked"])
        return bool(blocked) and any(x in blocked for x in [out] + [st[0] for st in self.chain_steps(out)])

    @staticmethod
    def anvil_slot(s, idx):
        return next((sl for sl in s.slots if sl.index == idx), None) if s is not None else None

    def anvil_ids(self, s, idx):
        sl = self.anvil_slot(s, idx)
        return sl.sb_id if sl is not None else ""

    @staticmethod
    def is_anvil(s):
        return s is not None and s.kind == "container" and "anvil" in s.title.lower() and \
            any(sl.index == ANVIL_GO for sl in s.slots)

    def anvil_claimable(self, s):
        go = self.anvil_slot(s, ANVIL_GO)
        return go is not None and "claim" in go.text().lower()

    def anvil_empty(self, s):
        return self.is_anvil(s) and not self.anvil_ids(s, ANVIL_LEFT) and not self.anvil_ids(s, ANVIL_RIGHT) \
            and not self.anvil_claimable(s)

    def anvil_open(self):
        """/av, then wait for an empty anvil. A result left unclaimed is taken; books left in it are returned."""
        self.close()
        m.execute("/av")
        s = self.wait(self.is_anvil)
        if s is None:
            return None
        if self.anvil_claimable(s):
            log(f"anvil: taking a result left in it ({self.anvil_ids(s, ANVIL_OUT)})")
            s = self.anvil_take(s) or self.gui.screen()
        if not self.anvil_empty(s):                   # closing the menu gives the books back
            log("anvil: books left in it; closing and opening again")
            self.close()
            self.sleep(menu_wait((0.3, 0.6)))
            m.execute("/av")
            s = self.wait(self.anvil_empty)
        return s if self.anvil_empty(s) else None

    def anvil_take(self, s):
        """Click the result (slot 13) after Combine; wait until the anvil is empty again."""
        out = self.anvil_slot(s, ANVIL_OUT)
        if out is None:
            return None
        self.click(out, nav=False)
        return self.wait(self.anvil_empty, 4)

    def anvil_put(self, src):
        """Put one `src` book from the inventory into the anvil's first free book slot. True once it's there.
        In /av a click on an inventory book picks it up onto the cursor (seen 2026-12-16), so: click the book, then
        click the free book slot. (If a click ever moves it straight in, that's noticed and the drop is skipped.)"""
        def placed(x):
            return sum(1 for i in (ANVIL_LEFT, ANVIL_RIGHT) if self.anvil_ids(x, i) == src)

        def on_cursor(index):
            return not any(sl.index == index and sl.sb_id == src for sl in self.gui.inventory())

        s = self.gui.screen()
        before = placed(s)
        book = next((sl for sl in self.gui.inventory() if sl.sb_id == src), None)
        free = next((i for i in (ANVIL_LEFT, ANVIL_RIGHT) if not self.anvil_ids(s, i)), None)
        if book is None or free is None or not self.is_anvil(s):
            return False
        self.sleep(menu_wait(CLICK_DELAY))
        self.gui.click(s.inv_slot(book.index))
        end = time.time() + 1.5                              # the server confirms the pickup within a tick or two
        while not on_cursor(book.index) and time.time() < end:
            self.sleep(0.05)
        if placed(self.gui.screen()) > before:
            return True                                      # it went straight in
        if not on_cursor(book.index):
            log(f"anvil: click on inventory slot {book.index} didn't pick up {src}; trying shift-click")
            self.sleep(menu_wait(CLICK_DELAY))
            self.gui.click(s.inv_slot(book.index), 0, True)
        else:
            self.sleep(menu_wait(ANVIL_DROP_DELAY))
            self.gui.click(free)
        return self.wait(lambda x: placed(x) > before, 2.5) is not None

    def anvil_combine(self, out, k):
        """Combine up to k pairs of source_of(out) into `out` in /av. False if the anvil couldn't be used or refused
        the pair (then remembered as blocked). The callers book the result from the inventory change."""
        src = self.A.source_of(out)
        oname, sname = self.names.get(out, out), self.names.get(src, src)
        k = min(k, ANVIL_MAX_PER_PASS)
        if sum(sl.count for sl in self.gui.inventory() if sl.sb_id == src) < 2:
            log(f"anvil: fewer than 2 {sname} in the inventory")
            return False
        s = self.anvil_open()
        if s is None:
            return self.craft_failed("the anvil (/av) didn't open empty")
        made = 0
        for _ in range(k):
            if sum(sl.count for sl in self.gui.inventory() if sl.sb_id == src) < 2:
                break
            if not (self.anvil_put(src) and self.anvil_put(src)):
                self.craft_failed(f"couldn't put two {sname} in the anvil")
                return made > 0
            s = self.wait(lambda x: self.anvil_ids(x, ANVIL_OUT) == out, ANVIL_PREVIEW_WAIT)
            if s is None:
                s = self.gui.screen()
                shown = self.anvil_ids(s, ANVIL_OUT)
                if shown and shown != out:            # some other result: a misread, not a refusal
                    self.craft_failed(f"the anvil offers {shown} for two {sname}, not {oname}")
                    return made > 0
                res = self.anvil_slot(s, ANVIL_OUT)
                sure = res is not None and any(w in res.text().lower() for w in ANVIL_NO_WORDS)
                state = self.A.remember(out, ok=False, sure=sure)
                log(f"anvil: no {out} from two {src} ({state})\n{describe(s)}")
                if state == "blocked":
                    say(f"§eThe anvil won't combine two {sname} into {oname}; remembered (bazaar/anvil_learned.json).")
                else:
                    say(f"§eNo {oname} showed in the anvil (lag?); trying again next cycle.")
                self.close()                           # the books go back to the inventory
                return made > 0
            go = self.anvil_slot(s, ANVIL_GO)
            self.click(go, nav=False)
            s = self.wait(self.anvil_claimable, 4)
            if s is None:
                self.craft_failed(f"Combine Items didn't combine the {sname}")
                return made > 0
            if self.anvil_take(s) is None:
                self.craft_failed(f"couldn't take the {oname} out of the anvil")
                return made > 0
            if made == 0 and out not in self.A.load_learned()["ok"]:
                self.A.remember(out, ok=True)
                log(f"anvil: {src} x2 -> {out} verified")
            made += 1
            self.sleep(menu_wait(CRAFT_CLICK))
        log(f"anvil: combined {made}x 2 {sname} -> {oname}")
        self.sleep(menu_wait((0.2, 0.4)))
        self.close()
        self.sleep(menu_wait((0.2, 0.4)))
        return True

    @staticmethod
    def in_storage(pid):
        """Claimed into a storage (essence) instead of the inventory."""
        return bool(pid) and pid.startswith(STORAGE_PREFIXES)

    @staticmethod
    def too_many_orders(s):
        return s is not None and any("too many orders" in l.lower() for sl in s.slots for l in sl.lore)

    def place_sell(self, pid, floor, qty=None):
        """Create Sell Offer at our target price (sell_target: bait-free best -0.1, or a step into the spread for a
        crowded new listing). Inventory items: Hypixel sells every one you carry. Storage items (essence, recorded
        2026-12-15): it first asks 'How many are you selling?', so type in qty (ours only)."""
        name = self.names.get(pid)
        if self.cooling():
            log(f"order cooldown: not listing {name} now")
            return False
        target = self.sell_target(pid, qty or 1)
        self.jump_off = target is None or self.jump(pid, "sell") <= 0.1
        s = self.open_product(pid)
        if not s:
            return False
        # essence: a LEFT click offers ALL of it (20,310, the player's own too: seen 2026-12-15 14:35); only a
        # RIGHT click ("Right-Click to pick amount!") opens "How many are you selling?"
        s = self.click(find(s, "create_sell"), button=1 if self.in_storage(pid) else 0)
        s = self.wait(lambda s: find(s, "best_minus") is not None or
                      (title_has(s, "sell_amount_title") and find(s, "custom_amount") is not None))
        if s is not None and find(s, "best_minus") is None:            # the quantity step
            if not qty:
                return self.fail(f"{name} asks how many to sell, and the trader has none on record", s)
            self.click(find(s, "custom_amount"))
            if not self.wait(lambda s: s is not None and s.kind == "sign"):
                return self.fail("sell amount sign didn't open", self.gui.screen())
            self.sleep(menu_wait(CLICK_DELAY))
            self.gui.fill_sign(str(int(qty)))
            s = self.wait(lambda s: find(s, "best_minus") is not None)
        if not s:
            return self.fail(f"no 'Best Offer -0.1' button for {name}", self.gui.screen())
        if target is None:
            s = self.click(find(s, "best_minus"))
            s = self.wait(lambda s: title_has(s, "confirm_sell_title") and find_btn(s, "confirm_sell") is not None)
            if not s:
                return self.fail("no sell-offer confirm screen", self.gui.screen())
        else:
            s = self.set_price(s, "best_minus", max(target, floor), "sell", name)
            if not s:
                return False
        if self.confirm_blocked(s, name):
            return False
        seen = self.confirm_price(s)
        if seen is None:
            return self.fail("can't read the price on the confirm screen; skipped", s)
        selling = next((self.T.parse_num(l.split(":", 1)[1]) for sl in s.slots for l in sl.lore
                        if l.lower().startswith("selling:")), None)
        if qty and selling and selling > qty:
            return self.fail(f"the confirm screen sells {selling:,.0f} {name}, more than the trader's {qty:,}", s)
        if seen < floor:
            return self.fail(f"{name} sell price {seen:,.1f} is under our floor {floor:,.1f}; holding", s)
        want = max(target, floor) if target else None
        if want and seen < want - max(want * BAIT_SLIP, 0.15):
            return self.fail(f"{name}: the confirm screen lists at {seen:,.1f} but we want {want:,.1f} "
                             f"(a small offer underneath?); holding", s)
        if self.dry:
            say(f"§7DRY: would list §f{name} §7@ {seen:,.1f}")
            self.leave()
            return True
        self.click(find_btn(s, "confirm_sell"), wait=False)
        self.sleep(menu_wait(AFTER_CONFIRM))
        self.ledger.get(pid).listed = time.time()
        self.ledger.save()
        say(f"§aSell offer§7: §f{name} §7@ {seen:,.1f}", VERBOSE)
        self.leave()
        return True

    def cancel(self, o):
        if self.dry:
            say(f"§7DRY: would cancel {o.side} {o.name} @ {o.price:,.1f}")
            return True
        s = self.open_manage()
        if not s:
            return False
        cur = next((x for x in self.T.parse_orders(s.slots) if x.side == o.side and x.name == o.name
                    and abs(x.price - o.price) < 0.05), None)
        if not cur:
            return self.fail(f"order {o.side} {o.name} not found to cancel", s)
        s = self.click(next(sl for sl in s.slots if sl.index == cur.slot))
        s = self.wait(lambda s: find(s, "cancel_order") is not None, 3) or s
        btn = find(s, "cancel_order")
        if not btn:
            if s is None or not self.is_bazaar_screen(s) or title_has(s, "orders_title"):
                # it filled between reading the list and clicking it, so the click claimed it instead
                log(f"cancel {o.side} {o.name}: it filled meanwhile (the click claimed it)")
                self.leave()
                return None
            return self.fail("no Cancel button in the order menu", s)
        self.cancel_result = None
        self.click(btn)
        self.sleep(menu_wait(AFTER_CANCEL))
        end = time.time() + 8                      # "Cancelling order..." then "Cancelled! Refunded ..." or an error
        while self.cancel_result is None and time.time() < end:
            self.sleep(0.25)
        if self.cancel_result == "error":
            # seen 2026-12-15 22:42: "There was an error cancelling your order! Please try again later!" was taken as
            # cancelled, and the ledger lost track of 240 Whale Bait. The order is still up: leave it as it is.
            log(f"cancel {o.side} {o.name}: the server said there was an error; the order stays")
            self.leave()
            return False
        if self.cancel_result is None:
            log(f"cancel {o.side} {o.name}: no chat confirmation (assuming it worked)")
        say(f"§eCancelled§7 {o.side} {o.name} @ {o.price:,.1f}", VERBOSE)
        return True

    def write_off_missing(self, missing, inv, offered):
        """Ledger stock that's been nowhere for MISSING_WRITE_OFF_H (not in the inventory, not on an offer, the stash
        already picked up): sold or moved by hand (seen: 'Sold 1x Moondew' by the player). Drop it from the ledger,
        or it blocks that much of the cap for ever."""
        now = time.time()
        for pid in list(self.missing_since):
            if pid not in missing:
                del self.missing_since[pid]
        for pid in missing:
            if inv.get(pid, 0) > 0 or pid in offered:
                continue
            since = self.missing_since.setdefault(pid, now)
            if now - since >= MISSING_WRITE_OFF_H * 3600 and (self.stash_tried > since or not self.stash_at):
                it = self.ledger.items[pid]
                log(f"WRITE-OFF {pid}: {it.lot.qty:,} @ {it.lot.cost:,.1f} missing for "
                    f"{(now - since) / 3600:.1f} h (sold or moved by hand?)")
                say(f"§e{self.names.get(pid, pid)}: {it.lot.qty:,} the ledger held aren't anywhere; dropped from "
                    f"the ledger (frees {it.lot.qty * it.lot.cost / 1e6:.2f}m of the cap)")
                it.lot.qty = 0
                self.ledger.save()
                del self.missing_since[pid]

    def flippable(self, o):
        """A fully filled buy order of a plain flip (craft ingredients must be claimed to be crafted)."""
        if not FLIP_ORDERS or self.dry or o.side != "BUY" or not o.done or self.cooling():
            return False
        pid = self.pid_of(o.name)
        it = self.ledger.items.get(pid)
        return bool(pid and it and not it.craft_to and self.sell_target(pid, o.amount))

    def flip(self, o, slot):
        """Turn a filled buy order straight into a sell offer: right-click it -> Order options -> Flip Order -> type
        the price on the sign. No confirm screen follows, so the price is checked BEFORE typing: our target (bait-free
        best offer minus the jump), never under the sell floor of what the order cost. Returns the orders screen after,
        or None (then the caller claims the items the normal way)."""
        pid = self.pid_of(o.name)
        name = self.names.get(pid, o.name)
        target = self.sell_target(pid, o.amount)
        floor = self.T.sell_floor(self.T.Lot(qty=o.amount, cost=o.price, since=time.time()), self.tax, self.ts)
        if not target or target < floor:
            log(f"flip {name}: target {target} under floor {floor:.1f}; claiming instead")
            return None
        s = self.click(slot, button=1)
        s = self.wait(lambda x: find(x, "flip_order") is not None, 4)        # "Loading..." first
        btn = find(s, "flip_order")
        if btn is None or any("can't be flipped" in l.lower() for l in btn.lore):
            log(f"flip {name}: no usable Flip Order button")
            self.leave()
            return None
        qty = next((int(m_.group(1).replace(",", "")) for l in btn.lore
                    for m_ in [re.search(r"for ([\d,]+)x products", l)] if m_), o.amount)
        self.click(btn, wait=False)
        if not self.wait(lambda x: x is not None and x.kind == "sign", 3.5):
            # 5 of 30 flips on 2026-12-16 got no sign. Click once more only if the menu is still there unchanged (a
            # second click once the sign is on its way opened a stray sign, closed blank: "Couldn't parse that price")
            cur = self.gui.screen()
            again = find(cur, "flip_order") if cur is not None and title_has(cur, "order_options") else None
            if again is not None:
                log(f"flip {name}: no price sign after 3.5 s; clicking Flip Order again")
                self.click(again, wait=False)
            if not self.wait(lambda x: x is not None and x.kind == "sign", 6):
                self.fail(f"flip {name}: the price sign didn't open", self.gui.screen())
                return None
        self.pending_flip = (pid, qty, o.price)
        self.sleep(menu_wait(CLICK_DELAY))
        self.gui.fill_sign(f"{max(target, floor):.1f}")
        s = self.wait(lambda x: x is not None and title_has(x, "orders_title"), 5)
        end = time.time() + 4
        while self.pending_flip and time.time() < end:          # the "Order Flipped!" chat line books it
            self.sleep(0.3)
        if self.pending_flip:                                   # no chat: trust the list if it shows the offer
            s = self.gui.screen()
            if s is not None and any(x.side == "SELL" and x.name == o.name and x.amount == qty
                                     for x in self.T.parse_orders(s.slots)):
                self.book_flip(pid, qty)
            else:
                log(f"flip {name}: no confirmation; the order will be looked at again next cycle")
                self.pending_flip = None
                return self.open_manage()
        say(f"§aFlipped§7 {qty:,} {name} §7@ {max(target, floor):,.1f}", VERBOSE)
        return s if s is not None and title_has(s, "orders_title") else self.open_manage()

    def book_flip(self, pid, qty):
        """'Order Flipped!': the bought items went straight into a sell offer (never claimed)."""
        if not self.pending_flip or self.pending_flip[0] != pid:
            return                                              # not ours (e.g. you flipped one by hand)
        _, n, cost = self.pending_flip
        self.pending_flip = None
        self.ledger.bought(pid, qty or n, cost)
        self.ledger.get(pid).listed = time.time()
        self.ledger.save()

    def claim_all(self, s):
        """Click every order of ours that has something to claim. Returns (screen, claimed anything).
        Claiming a finished order removes it and the list shifts, so the list is re-read before every click."""
        claimed = False
        tried = set()
        full = False
        for _ in range(30):
            full = self.free_inventory_slots() < 1
            mine = [o for o in self.T.parse_orders(s.slots)
                    if o.to_claim and self.is_ours(o) and (o.side, o.name, o.price) not in tried
                    and not (full and o.side == "BUY" and not self.in_storage(self.pid_of(o.name))
                             and not self.flippable(o))]
                                                     # bought items need room; coins, essence and flips don't
            if not mine:
                if full and not self.inv_full_said:
                    say("§eInventory full: not collecting bought items until listing makes room")
                    self.inv_full_said = True
                elif not full:
                    self.inv_full_said = False
                return s, claimed
            o = mine[0]
            if self.dry:
                say(f"§7DRY: would claim {o.side} {o.name}")
                return s, claimed
            tried.add((o.side, o.name, o.price))
            slot = next(sl for sl in s.slots if sl.index == o.slot)
            if self.flippable(o):
                s2 = self.flip(o, slot)
                if s2 is not None:
                    claimed = True
                    s = s2
                    continue
                if full and not self.in_storage(self.pid_of(o.name)):
                    continue                   # couldn't flip and no room to claim: try again next cycle
                s = self.open_manage()
                if not s:
                    return None, claimed
                slot = next((sl for sl in s.slots if sl.index == o.slot and sl.name == slot.name), None)
                if slot is None:
                    continue
            try:
                self.click(slot, nav=False)
                claimed = True
            except RuntimeError as e:          # the list moved under us: read it again
                log(f"claim: {e}; re-reading the list")
            self.sleep(menu_wait(AFTER_CLAIM))
            s2 = self.gui.screen()
            if s2 is None or not title_has(s2, "orders_title") and not self.T.parse_orders(s2.slots or []):
                # clicked into the order's own menu instead of claiming: go back to the list
                s2 = self.open_manage()
                if not s2:
                    return None, claimed
            s = s2
        return s, claimed

    # ---------------- bookkeeping
    def pid_of(self, name):
        return self.name_idx.get(name.lower())

    def is_ours(self, o) -> bool:
        pid = self.pid_of(o.name)
        if not pid or pid not in self.ledger.items:
            return False
        if self.me and any(l.startswith("By:") and self.me not in l for l in o.raw):
            return False
        it = self.ledger.items[pid]
        return bool(it.buy_started) if o.side == "BUY" else bool(it.listed or it.lot.qty)

    def purse(self):
        return self.T.parse_purse(scoreboard_lines())

    def refresh_market(self):
        self.products, _ = self.data.load_bazaar(refresh=True)
        self.data.ingame_names(self.names, self.products)   # shards, essences, books: the names the game shows
        self.name_idx = self.T.name_index(self.names, self.products)
        base = 1.25 - 0.125 * self.flipper
        mayor = self.data.load_mayor()
        self.tax = base * (mayor.tax_multiplier if mayor else 1.0) / 100

    def free_inventory_slots(self):
        try:
            inv = self.gui.inventory()
            self.learn_stacks(inv)
            return 36 - sum(1 for sl in inv if sl.index < 36 and sl.count > 0)
        except Exception:
            return 10

    # ---------------- stack sizes (Enchanted Ender Pearl stacks to 16: 2,560 of them = 160 slots, 2026-12-15)
    @staticmethod
    def load_stacks():
        try:
            import json
            with open(STACK_FILE, encoding="utf-8") as f:
                return {k: int(v) for k, v in json.load(f).items()}
        except (OSError, ValueError):
            return {}

    def learn_stacks(self, slots, pid=None, name=None):
        """Remember max stack sizes of real items seen (by SkyBlock id; or the product page's display item by name)."""
        new = False
        for sl in slots or []:
            sid = sl.sb_id if sl.sb_id in self.products else (pid if name and sl.name == name else None)
            ms = getattr(sl, "max_stack", 0)
            if sid and ms and self.stacks.get(sid) != ms:
                self.stacks[sid] = ms
                new = True
        if new:
            try:
                import json
                os.makedirs(os.path.dirname(STACK_FILE), exist_ok=True)
                with open(STACK_FILE, "w", encoding="utf-8") as f:
                    json.dump(self.stacks, f, indent=0, sort_keys=True)
            except OSError:
                pass

    def queue_min(self, pid, side, price):
        """Minutes until the orders ahead of ours (side BUY/SELL, at price) fill at the item's normal flow.
        None (= relist as before) for craft ingredients (a craft group waits on its slowest member, so those keep
        chasing) and once we've been waiting behind small orders for QUEUE_WAIT_MAX_S (a rival re-posting them)."""
        prod = self.products.get(pid)
        it = self.ledger.items.get(pid)
        if not prod or (side == "BUY" and it and it.craft_to):
            return None
        levels = (prod.bids if side == "BUY" else prod.asks) or []
        w = self.T.queue_minutes(levels, price, side, prod.sold_week if side == "BUY" else prod.bought_week)
        key = (pid, side)
        if not w or w > self.ts.queue_wait_min:         # on top, or a real queue ahead: no waiting clock
            self.queue_since.pop(key, None)
            return w
        since = self.queue_since.setdefault(key, time.time())
        if time.time() - since > QUEUE_WAIT_MAX_S:      # small orders keep appearing ahead of us: chase after all
            return None
        return w

    def is_dip(self, pid, ask):
        """The live best offer is unusually low vs its 7-day prices (a crash that tends to come back)."""
        tr = self.trends.get(pid)
        try:
            return bool(ask) and tr is not None and tr.z_live("ask", ask) < -DIP_Z
        except Exception:
            return False

    def report_stuck(self, pid, o, best):
        """Stock the floor won't sell: more than max_cut_loss under cost. Say so once; you decide."""
        if pid in self.stuck_said:
            return
        self.stuck_said.add(pid)
        it = self.ledger.get(pid)
        say(f"§e{o.name}: the market ({best:,.1f}) is more than {self.ts.max_cut_loss:.0%} under what the trader paid "
            f"({it.lot.cost:,.1f}); holding the sell offer. Cancel it by hand to take the loss.")

    def report_inventory(self, why):
        """Name what fills the inventory (not the trader's stock), at most once an hour."""
        if time.time() - self.inv_said < INVENTORY_REPORT_SECS:
            return
        self.inv_said = time.time()
        try:
            inv = self.gui.inventory()
        except Exception:
            return
        ours = {pid for pid, it in self.ledger.items.items() if it.lot.qty > 0}
        slots = {}
        for sl in inv:
            if sl.index < 36 and sl.count > 0:
                pid = sl.sb_id if sl.sb_id in self.products else self.pid_of(sl.name)
                if pid not in ours:
                    key = bzgui.clean(sl.name) or sl.sb_id or "?"
                    slots[key] = slots.get(key, 0) + 1
        top = sorted(slots.items(), key=lambda kv: -kv[1])[:6]
        say(f"§eInventory is blocking the trader ({why}). Your items using the most slots: "
            + ", ".join(f"{k} ({n})" for k, n in top) + ". Move some to storage/sacks.")

    def stack(self, pid):
        return self.stacks.get(pid, 1 if pid.startswith("ENCHANTMENT_") else 64)     # books never stack

    def inventory_counts(self):
        counts = {}
        chain = self.chain_items()                 # a chain's intermediates may not be Bazaar products
        inv = self.gui.inventory()
        self.learn_stacks(inv)
        for sl in inv:
            pid = sl.sb_id if sl.sb_id in self.products or sl.sb_id in chain else self.pid_of(sl.name)
            if pid:
                counts[pid] = counts.get(pid, 0) + sl.count
        return counts

    # ---------------- the cycle
    def committed(self, orders, cancelled=()):
        """Coins tied up by the trader: its open buy orders + stock it holds or has listed (at cost) +
        buys placed this cycle (not in the `orders` snapshot yet). The cap applies to this total."""
        ah = self.ah_members()                         # Bazaar -> AH craft ingredients count against the AH cap
        open_buys = sum(o.remaining * o.price for o in orders
                        if o.side == "BUY" and o.slot not in cancelled and self.is_ours(o)
                        and self.pid_of(o.name) not in ah)
        held = sum(it.lot.qty * it.lot.cost for pid, it in self.ledger.items.items()
                   if pid not in self.no_trade and pid not in ah)   # \\farm's crops weren't bought with the cap's coins
        return open_buys + held + self.spent_cycle

    def ah_cost(self, orders, cancelled=()):
        """Coins in Bazaar -> AH craft ingredients: their open buy orders + what's held (the AH cap pays for them)."""
        ah = self.ah_members()
        buys = sum(o.remaining * o.price for o in orders if o.side == "BUY" and o.slot not in cancelled
                   and self.is_ours(o) and self.pid_of(o.name) in ah)
        return buys + sum(self.ledger.items[p].lot.qty * self.ledger.items[p].lot.cost for p in ah)

    def cycle(self):
        self.spent_cycle = 0.0
        self.refresh_market()
        s = self.open_manage()
        if not s:
            return
        s, claimed = self.claim_all(s)
        if not s:
            return
        if claimed:
            # the list is rebuilt after claims and reads half-empty for a moment: reopen it for a clean read
            self.sleep(menu_wait(REREAD))
            s = self.open_manage()
            if not s:
                return
        orders = self.T.parse_orders(s.slots)
        self.last_orders = orders
        log("ORDERS " + "; ".join(f"{o.side} {o.name} {o.filled}/{o.amount} @{o.price}" for o in orders))

        # reconcile: tracked orders that are no longer listed are finished
        open_buy = {self.pid_of(o.name) for o in orders if o.side == "BUY"}
        open_sell = {self.pid_of(o.name) for o in orders if o.side == "SELL"}
        # (only after two cycles in a row without it: one misread must not make it buy the same item again)
        for pid, it in self.ledger.items.items():
            for side, attr, open_set in (("BUY", "buy_started", open_buy), ("SELL", "listed", open_sell)):
                k = (side, pid)
                if getattr(it, attr) and pid not in open_set and time.time() - getattr(it, attr) > 20:
                    self.miss[k] = self.miss.get(k, 0) + 1
                    if self.miss[k] >= 2:
                        setattr(it, attr, 0.0)
                        self.miss.pop(k, None)
                else:
                    self.miss.pop(k, None)
        self.ledger.save()
        best_buy, best_sell = {}, {}        # our own best price per item, so we never "outbid" ourselves
        for o in orders:
            if self.is_ours(o):
                pid = self.pid_of(o.name)
                if o.side == "BUY":
                    best_buy[pid] = max(best_buy.get(pid, 0), o.price)
                else:
                    best_sell[pid] = min(best_sell.get(pid, float("inf")), o.price)

        # 1) manage our open orders
        cancelled = self.cancelled = set()
        n_orders = len(orders)
        decisions = []
        for o in orders:
            if not self.is_ours(o):
                continue
            pid = self.pid_of(o.name)
            prod = self.products.get(pid)
            if o.side == "SELL" and self.free_inventory_slots() < 1 and not self.in_storage(pid):
                d = self.T.Decision("keep", "inventory full: can't take the items back to relist")
            elif o.side == "BUY":
                d = self.T.decide_buy(o, prod, self.tax, self.ledger, pid, self.ts,
                                      margin=lambda b, pid=pid: self.margin_for(pid, b),
                                      top=self.real_top(pid, "bid", o.remaining or o.amount),
                                      wait_min=self.queue_min(pid, "BUY", o.price))
            else:
                best = self.real_top(pid, "ask", o.remaining or o.amount)
                d = self.T.decide_sell(o, prod, self.tax, self.ledger, pid, self.ts, best=best,
                                       dip=self.is_dip(pid, best), wait_min=self.queue_min(pid, "SELL", o.price))
                if "under cost; holding" in d.reason:
                    self.report_stuck(pid, o, best)
            if self.finish and o.side == "BUY":
                d = self.T.Decision("cancel", "finishing: no more buying")
            if d.action == "relist" and prod and (
                    (o.side == "BUY" and prod.bid <= best_buy.get(pid, 0) + 0.05) or
                    (o.side == "SELL" and prod.ask >= best_sell.get(pid, float("inf")) - 0.05)):
                d = self.T.Decision("keep", "the top order is our own")
            decisions.append((o, pid, d))
        # a craft group is one unit: giving up one ingredient's order (the whole recipe's margin is gone at the new
        # price, unfilled too long, finishing) gives up the craft, so its other ingredients' buys are cancelled too
        for o, pid, d in decisions:
            it = self.ledger.items.get(pid)
            if o.side == "BUY" and d.action == "cancel" and it and it.craft_to:
                self.drop_group(it.craft_to, f"{o.name}: {d.reason}")
        if self.finish:
            for out in self.craft_groups():
                self.drop_group(out, "finishing")
        for i, (o, pid, d) in enumerate(decisions):
            it = self.ledger.items.get(pid)
            if o.side == "BUY" and d.action != "cancel" and not o.done and it and it.craft_to and it.craft_stop:
                decisions[i] = (o, pid, self.T.Decision("cancel", f"the {self.names.get(it.craft_to)} craft was dropped"))
        room = None
        for o, pid, d in decisions:
            if d.action in ("cancel", "relist") and o.side == "SELL" and o.remaining and not self.in_storage(pid):
                # cancelling a sell offer refunds the unsold items; what doesn't fit goes to the stash (685 White
                # Gifts, 2026-12-16 09:57), where the trader can't see or sell them
                if room is None:
                    room = self.free_inventory_slots()
                need = -(-o.remaining // max(1, self.stack(pid))) + 1
                if need > room:
                    d = self.T.Decision("keep", f"no room for the refund ({need} slots needed, {room} free)")
                    self.report_inventory(f"relisting {o.name} needs {need} free slots, {room} free")
                else:
                    room -= need - 1
            log(f"DECIDE {o.side} {o.name} @{o.price}: {d.action} ({d.reason})")
            if d.action in ("cancel", "relist"):
                if self.cancel(o):
                    n_orders -= 1
                    cancelled.add(o.slot)
                    self.ledger.note_relist(pid)
                    if d.action == "relist" and o.side == "BUY" and o.remaining:
                        self.ledger.get(pid).rebuy = o.remaining   # (re-placed in step 3, or next cycle if cut short)
                        self.ledger.save()
                    if d.action == "cancel" and o.side == "BUY":
                        self.ledger.get(pid).buy_started = 0.0
                        self.ledger.get(pid).blocked_until = time.time() + 3600
                    say(f"§e{d.action}§7 {o.side} {o.name}: {d.reason}", VERBOSE)
        self.leave()

        # 2) craft complete ingredient sets we hold, then list stock (bought or crafted)
        inv = self.inventory_counts()
        for out in self.craft_groups():
            members = self.craft_members(out)
            dropped = any(it.craft_stop for it in members.values())
            chain = bool(self.chain_steps(out))
            if chain and self.sync_compactor(out, inv):
                members = self.craft_members(out)
            if chain:                          # a chain compresses raw items as they arrive; dropped: finish sets only
                can = self.chain_sets(out, inv) >= 1 if dropped else self.chain_progress(out, inv)
            else:
                can = self.sets_held(members, inv) >= 1
            if can and (not dropped or self.craft_pays(out, members)):
                made = self.craft(out)
                inv = self.inventory_counts()
                if made or self.dry:
                    self.craft_fails.pop(out, None)
                else:
                    self.craft_fails[out] = self.craft_fails.get(out, 0) + 1
                    if self.anvil_refused(out):
                        self.drop_group(out, "the anvil won't combine those books")
                        dropped = True
                    elif self.craft_fails[out] >= 2:
                        self.drop_group(out, "Quick Craft made nothing twice in a row")
                        dropped = True
            members = self.craft_members(out)
            if chain:
                idle = not (self.chain_sets(out, inv) >= 1 if dropped else self.chain_progress(out, inv))
            else:
                idle = self.sets_held(members, inv) < 1
            if not any(it.buy_started or it.rebuy for it in members.values()) and (dropped or idle):
                log(f"craft group {out} over ({'dropped' if dropped else 'done'}); leftovers sell as normal")
                self.end_group(out)
        # one sell offer per item: more stock (e.g. crafted each cycle) waits for the next relist, which cancels and
        # lists everything together, instead of using another order slot (3 Absolute Ender Pearl offers, 2026-12-15)
        offered = {self.pid_of(o.name) for o in orders
                   if o.side == "SELL" and o.slot not in cancelled and not o.done and self.is_ours(o)}
        missing = [pid for pid, it in self.ledger.items.items() if it.lot.qty > 0 and not it.craft_to
                   and pid not in offered and not self.in_storage(pid) and inv.get(pid, 0) < it.lot.qty]
        if missing and getattr(self, "stash_at", None) and not self.dry and time.time() - self.stash_tried > 300 \
                and self.free_inventory_slots() >= STASH_MIN_FREE:
            self.stash_tried = time.time()
            log(f"ledger stock missing from the inventory ({', '.join(missing)}) and items are stashed: /pickupstash")
            self.close()
            m.execute("/pickupstash")
            self.sleep(human(1.5, 3.0))
            self.stash_at = None
            inv = self.inventory_counts()
        self.write_off_missing(missing, inv, offered)
        for pid, it in list(self.ledger.items.items()):
            if it.craft_to:
                continue                       # an ingredient of a running craft: it gets crafted, not sold
            if pid in offered:
                continue
            have = it.lot.qty if self.in_storage(pid) else inv.get(pid, 0)   # storage: the amount is typed in
            if it.lot.qty <= 0:
                continue
            if pid not in self.products:
                if self.unlisted.get(pid) != "not a Bazaar item":
                    self.unlisted[pid] = "not a Bazaar item"
                    log(f"not listing {self.names.get(pid, pid)}: not a Bazaar item (an AH craft? needs `ah <cap>`)")
                continue
            if have <= 0 or n_orders >= self.slots_max:
                why = (f"not found in the inventory (the ledger says {it.lot.qty:,})" if have <= 0
                       else f"all {self.slots_max} order slots are in use")
                if self.unlisted.get(pid) != why:          # say it once per reason, not every cycle
                    self.unlisted[pid] = why
                    log(f"not listing {self.names.get(pid, pid)}: {why}")
                continue
            self.unlisted.pop(pid, None)
            if SELL_ONLY_TRACKED and have > it.lot.qty:
                if pid not in self.warned:
                    say(f"§eYou hold {have} {self.names.get(pid)} but the trader bought {it.lot.qty}; "
                        f"not listing (it would sell yours too). Move the extra out of your inventory.")
                    self.warned.add(pid)
                continue
            real = self.real_top(pid, "ask", it.lot.qty)
            floor = self.T.sell_floor(it.lot, self.tax, self.ts, dip=self.is_dip(pid, real))
            if real and real - 0.1 < floor:
                log(f"HOLD {pid}: best real offer {real} - 0.1 < floor {floor:.1f}")
                continue
            if self.place_sell(pid, floor, it.lot.qty):
                n_orders += 1

        if self.finish:
            for it in self.ledger.items.values():
                it.rebuy = 0                   # finishing: no more buying
            return

        # 3) re-place outbid buys: this cycle's, and any an earlier cycle cancelled but didn't get to (an AH snipe
        # took over in between: Rejuvenate II, Fuming Potato Book, Umber Key at 19:48 on 2026-12-16, never re-placed,
        # and the Rejuvenate V chain ended after 1 of 12 combines)
        still_open = {self.pid_of(o.name) for o in orders if o.side == "BUY" and o.slot not in cancelled}
        for pid, qty in [(pid, it.rebuy) for pid, it in self.ledger.items.items() if it.rebuy > 0]:
            it = self.ledger.get(pid)
            if pid in still_open:
                it.rebuy = 0
                log(f"re-buy {self.names.get(pid, pid)}: a buy order is already open; not placing another")
                continue
            if it.craft_to:                    # a craft ingredient: step into the spread so the set isn't held idle
                price, jumped = self.buy_target(pid, qty, chase=True)
                if price and self.margin_for(pid, price) < self.ts.min_margin:
                    price, jumped = self.buy_price(pid, qty), False
            else:
                price, jumped = self.buy_price(pid, qty), False
            if price and self.cap and self.committed(orders, cancelled) + qty * price > self.cap:
                qty = int((self.cap - self.committed(orders, cancelled)) / price)
            # (it.rebuy is cleared only after the attempt: a snipe inside place_buy leaves it for the next cycle)
            if qty >= 1 and n_orders < self.slots_max and price and self.place_buy(pid, qty, price, jumped=jumped):
                n_orders += 1
                it.rebuy = 0
            elif self.cooling():
                pass                           # Hypixel's order cooldown: try again next cycle
            else:
                it.rebuy = 0
                if it.craft_to:                # one ingredient short = no complete sets: drop the unit
                    self.drop_group(it.craft_to, f"couldn't re-place the {self.names.get(pid)} order")
            self.ledger.save()

        # 3b) craft groups missing an ingredient order (placing was on cooldown): place it now
        for out in self.craft_groups():
            members = self.craft_members(out)
            if self.dry or any(it.craft_stop for it in members.values()):
                continue
            if self.chain_steps(out):          # a chain: what's missing after the intermediates already crafted
                _, needs = self.chain_plan(self.chain_steps(out), self.chain_held(out),
                                           max(it.craft_n for it in self.craft_leaves(out).values()))
            for i, it in members.items():
                if it.craft_mid:
                    continue                   # crafted, never bought
                need = (needs.get(i, 0) if self.chain_steps(out) else it.craft_n * it.craft_q) - it.lot.qty
                if it.buy_started or need < 1 or n_orders >= self.slots_max or self.cooling():
                    continue
                price = self.buy_price(i, need)
                if price and self.place_buy(i, need, price):
                    n_orders += 1
                elif not self.cooling():
                    self.drop_group(out, f"couldn't place the {self.names.get(i)} order")
                    break

        # 4) new flips
        free = self.slots_max - n_orders
        if free <= 0 or time.time() < self.no_coins_until:
            return
        purse = self.purse()
        committed = self.committed(orders, cancelled)
        budget = (self.cap - committed) if self.cap else float("inf")
        if self.cap:
            grown = f" (§f{self.base_cap:,.0f}§7 + §a{self.cap - self.base_cap:+,.0f}§7 profit)" if self.compound else ""
            say(f"§7In use: §f{committed:,.0f}§7 of your §f{self.cap:,.0f}§7 cap{grown}", VERBOSE)
        if purse is not None:
            budget = min(budget, purse - self.ts.reserve_coins)
        if budget == float("inf"):
            say("§eCan't read your purse from the sidebar; give a capital: \\bzauto run 5m")
            raise Stop()
        if budget < 50_000:
            log(f"budget {budget:,.0f} too small for new orders")
            return
        start_spent = self.spent_cycle
        if self.ah is not None and AHCRAFT:
            try:
                free -= self.start_ah_crafts(orders, cancelled, free)
            except (Stop, SnipeNow, UserActive, ServerMoved):
                raise
            except Exception as e:
                log(traceback.format_exc())
                say(f"§cAH crafts skipped this cycle: {e} §7(see trader.log)")
            if free <= 0:
                return
        start_spent = self.spent_cycle
        chain_placed = False
        for p in self.pick_flips(budget, free)[: self.ts.max_new_per_cycle]:
            left = budget - (self.spent_cycle - start_spent)
            if getattr(p.opp, "steps", ()):
                if chain_placed:
                    continue                   # one chain at a time
                chain_placed = True
            if p.opp.kind == "craft":
                out, ings = p.opp.output, list(p.opp.inputs)
                if free < len(ings) + 1:
                    continue                   # k ingredient buy orders now + 1 sell offer later
                for i, _ in ings:              # stack size unknown: one look at its Bazaar page teaches it
                    if i not in self.stacks and self.open_product(i):
                        self.leave()
                targets = {i: self.buy_target(i, p.n * q) for i, q in ings}
                prices = {i: t[0] for i, t in targets.items()}
                if not all(prices.values()):
                    continue
                per_craft = sum(q * prices[i] for i, q in ings)
                steps = getattr(p.opp, "steps", ())
                fit = self.chain_fit(p.opp) if steps else self.craft_fit(ings, p.opp.count)
                n = min(p.n, int(left / (per_craft * (1 + self.ts.price_tolerance))), fit)
                if n < 1:
                    log(f"craft {out}: no room (budget {left:,.0f}, {self.free_inventory_slots()} free slots)")
                    continue
                full = ([[a, c, k, [list(x) for x in g]] for a, c, k, g in steps]
                        + [[out, 1, p.opp.count, [list(x) for x in p.opp.final]]]) if steps else []
                for i, q in ings:              # the group: every ingredient points at the same product
                    it = self.ledger.get(i)
                    it.craft_to, it.craft_q, it.craft_count, it.craft_n, it.craft_stop = out, q, p.opp.count, n, False
                    it.craft_steps, it.craft_mid, it.craft_ah = full, False, 0.0
                log(f"craft plan: {n} x {self.names.get(out)} from "
                    + " + ".join(f"{n * q:,} {self.names.get(i)}" for i, q in ings)
                    + ("".join(f" -> {n * c * k:,} {self.names.get(a)}" for a, c, k, _ in steps) if steps else ""))
                placed = 0
                for i, q in ings:
                    if self.place_buy(i, n * q, prices[i], jumped=targets[i][1]):
                        placed += 1
                        free -= 1
                    elif self.cooling():       # Hypixel's cooldown: the top-up step places the rest later
                        break
                    else:                      # a set with a missing ingredient can't be crafted: drop it all
                        self.drop_group(out, f"couldn't place the {self.names.get(i)} order")
                        break
                if not placed:
                    self.end_group(out)
                ok = False                     # slots already counted per ingredient
            else:
                pid = p.opp.output
                price, jumped = self.buy_target(pid, p.n)
                if not price:
                    continue
                n = min(p.n, int(left / (price * (1 + self.ts.price_tolerance))))
                fits = max(0, self.free_inventory_slots() - FLIP_SPARE_SLOTS) * self.stack(pid)
                if n > fits:
                    log(f"flip {pid}: {n:,} -> {fits:,} (what a relist refund would fit in the inventory)")
                    n = fits
                if n < 1:
                    if fits < 1:
                        self.report_inventory("no room for a new flip")
                    continue
                ok = self.place_buy(pid, n, price, jumped=jumped)
            if ok:
                free -= 1
            if free <= 0:
                break

    def finished(self) -> bool:
        """Finish mode is done when the trader holds nothing and has no order left open."""
        return not any(it.lot.qty > 0 or it.listed or it.buy_started for it in self.ledger.items.values())

    def exec_costs(self):
        """Measured execution costs per item from trader.log (bz/execution.py): the planner prices each order leg
        at what the trader really gets, not the quoted spread. Re-read every 30 min. {} if it can't be read."""
        if not EXECUTION_COSTS:
            return {}
        try:
            return self.execution.load(self.names, path=LOG_FILE).adjustments(self.names)
        except Exception as e:
            log(f"execution costs unavailable: {e}")
            return {}

    def busy_items(self):
        """Items a new plan must not touch: open orders, stock, blocked, running craft groups and their chains."""
        busy = {pid for pid, it in self.ledger.items.items()
                if it.buy_started or it.rebuy or it.lot.qty or it.blocked_until > time.time()}
        busy |= {it.craft_to for it in self.ledger.items.values() if it.craft_to}      # a running craft group
        busy |= self.chain_items()                                                    # ...and what its chain crafts
        return busy

    # ---------------- Bazaar -> AH crafts
    def ah_group(self, out):
        return any(it.craft_ah > 0 for it in self.craft_members(out).values())

    def ah_groups(self):
        return [o for o in self.craft_groups() if self.ah_group(o)]

    def ah_members(self):
        return {pid for pid, it in self.ledger.items.items() if it.craft_to and it.craft_ah > 0}

    def ah_proceeds(self, out):
        """Coins one unit of an AH craft brings after AH fees: the latest scan, else what the plan expected."""
        row = self.ah_scan.get(out)
        if row is not None:
            return row.proceeds
        return max([it.craft_ah for it in self.craft_members(out).values()] + [0.0])

    def ah_scan_rows(self):
        """Bazaar -> AH crafts worth doing now (bz/ahcraft.py), from the snipe watcher's live market; cached."""
        if time.time() - self.ah_scan_at < AHCRAFT_SCAN_S:
            return self.ah_rows
        from bz import ahcraft
        fl = self.ah.fl
        adj = self.exec_costs()
        chase = lambda i: (adj.get(i) or adj.get("*") or (0.0, 0.0))[0]
        rows, why = ahcraft.scan(self.products, self.names, self.recipes, {r["output"] for r in self.recipes},
                                 fl.market, fl.hist, fl.cofl, chase)
        try:
            fl.cofl.save()
        except Exception:
            pass
        self.ah_rows, self.ah_scan, self.ah_scan_at = rows, {r.output: r for r in rows}, time.time()
        log("AH CRAFT SCAN " + "; ".join(f"{r.output} cost={r.unit_cost:,.0f} sells={r.target:,.0f} "
                                         f"roi={r.roi:.0%} {r.per_day:.1f}/d {'+'.join(r.flags)}" for r in rows[:12]))
        return rows

    def start_ah_crafts(self, orders, cancelled, free):
        """Plan Bazaar -> AH crafts: one unit each, ingredients by buy order. -> order slots used."""
        sn = self.ah
        if sn.off or self.dry or self.finish or not getattr(sn.feed, "primed", False):
            return 0
        import ahflip
        fl = sn.fl
        groups = self.ah_groups()
        orders_used = sum(1 for o in orders if o.side == "BUY" and o.slot not in cancelled and self.is_ours(o)
                          and self.pid_of(o.name) in self.ah_members())
        room = min(free, AHCRAFT_ORDER_SLOTS - orders_used)
        open_items = fl.led.open_items()
        listing_room = ahflip.MAX_AUCTIONS - len(open_items) - len(groups) - AHCRAFT_SNIPE_SLOTS
        reserved = self.ah_cost(orders, cancelled)
        sn.reserved = reserved
        money = sn.cap - fl.led.tied_up() - reserved
        purse = self.purse()
        if purse is not None:
            money = min(money, purse - self.ts.reserve_coins)
        if room < 1 or listing_room < 1 or money < 100_000:
            return 0
        busy = self.busy_items()
        used = placed = 0
        for r in self.ah_scan_rows():
            if placed >= AHCRAFT_NEW_PER_CYCLE or listing_room < 1:
                break
            out, ings = r.output, list(r.ingredients.items())
            same = sum(1 for it in open_items if it.get("key") == out) + (1 if out in groups else 0)
            if (r.flags or r.roi < AHCRAFT_MIN_ROI or r.profit < AHCRAFT_MIN_PROFIT or r.per_day < AHCRAFT_MIN_PER_DAY
                    or same >= AHCRAFT_PER_ITEM or out in busy or self.ah_blocked.get(out, 0) > time.time()
                    or any(i in busy or i in self.no_trade for i, _ in ings) or len(ings) > room - used
                    or (NO_TRADE_PREFIXES and any(x.startswith(NO_TRADE_PREFIXES) for x in [out] + [i for i, _ in ings]))
                    or self.craft_fit(ings, r.count) < 1):
                continue
            targets = {i: self.buy_target(i, q) for i, q in ings}
            prices = {i: t[0] for i, t in targets.items()}
            if not all(prices.values()):
                continue
            cost = sum(q * prices[i] for i, q in ings)
            if cost * (1 + self.ts.price_tolerance) > money:
                continue
            for i, q in ings:
                it = self.ledger.get(i)
                it.craft_to, it.craft_q, it.craft_count, it.craft_n, it.craft_stop = out, q, r.count, 1, False
                it.craft_steps, it.craft_mid, it.craft_ah = [], False, r.proceeds
            say(f"§bAH craft§7: {self.names.get(out, out)} (~{cost:,.0f} of ingredients -> sells ~{r.target:,.0f}, "
                f"{r.per_day:.0f}/day on the AH)", VERBOSE)
            log(f"AH CRAFT plan {out}: " + " + ".join(f"{q} {i} @ {prices[i]}" for i, q in ings)
                + f" = {cost:,.0f}; sells {r.target:,.0f} (proceeds {r.proceeds:,.0f}), {r.per_day:.1f}/day, {r.basis}")
            ok = 0
            for i, q in ings:
                if self.place_buy(i, q, prices[i], jumped=targets[i][1]):
                    ok += 1
                    used += 1
                elif self.cooling():
                    break
                else:
                    self.drop_group(out, f"couldn't place the {self.names.get(i)} order")
                    break
            if not ok:
                self.end_group(out)
                continue
            busy |= {out} | {i for i, _ in ings}
            money -= cost
            sn.reserved += cost                # (snipes see it at once, not only next cycle)
            placed += 1
            listing_room -= 1
        return used

    def ah_handoff(self, out, units, unit_cost, before):
        """A crafted AH item: move it from the Bazaar ledger to the AH ledger (status bought), where the sniper's
        housekeeping lists it. Each unit is its own entry, matched by its item uuid."""
        fl = self.ah.fl
        row = self.ah_scan.get(out)
        new = [sl.uuid for sl in self.gui.inventory() if sl.sb_id == out and sl.uuid and sl.uuid not in before]
        for i in range(units):
            fl.led.items.append({"item_uuid": new[i] if i < len(new) else "", "item_id": out, "key": out,
                                 "name": self.names.get(out, out), "cost": unit_cost,
                                 "target": float(row.target) if row else 0.0, "bought_at": time.time(),
                                 "status": "bought", "src": "craft",
                                 "plan_proceeds": float(row.proceeds) if row else 0.0,
                                 "plan_per_day": float(row.per_day) if row else 0.0})
        fl.led.save()
        self.ledger.get(out).lot = self.T.Lot()          # (its profit is booked by the AH ledger when it sells)
        self.ledger.save()
        self.ah.next_at = min(self.ah.next_at, time.time() + 5)   # list it at the next housekeeping, soon
        log(f"AH CRAFT handoff {units} x {out} at {unit_cost:,.0f} each (uuids {new})")
        say(f"§bAH craft§7: made {units} {self.names.get(out, out)} at {unit_cost:,.0f}; listing it on the AH", VERBOSE)

    def pick_flips(self, capital, free_slots):
        e = self.engine
        busy = self.busy_items()
        settings = e.Settings(tax=self.tax, slots=free_slots, max_cycles_per_day=PLAN_CYCLES_PER_DAY,
                              flip_hours=PLAN_FLIP_HOURS, max_hours=PLAN_MAX_HOURS,
                              max_position_frac=PLAN_MAX_POSITION, max_sell_hours=PLAN_MAX_SELL_HOURS,
                              craft_hours=0.03, secs_per_load=CYCLE_SECONDS,
                              inventory_units=max(1, self.free_inventory_slots()) * 64,
                              multi_craft_units=max(1, self.free_inventory_slots() - CRAFT_SPARE_SLOTS - 1) * 64,
                              chain_max_loads=CHAIN_MAX_LOADS,
                              auto_crafted=frozenset(t for t, _ in self.compact.values()),
                              execution=self.exec_costs())
        ctx = e.Context(self.products, self.names, self.npc, {}, settings)
        recipes = self.recipes + self.anvil_recipes()
        opps = e.enumerate_opportunities(self.products, recipes)
        if CHAINS and recipes and not any(self.chain_steps(g) for g in self.craft_groups()):
            opps += e.enumerate_chains(self.products, recipes)          # one chain at a time: they share the inventory
        opps = [o for o in opps
                if o.buy == "order" and o.sell == "offer" and o.output not in busy
                and not any(i in busy for i, _ in o.inputs) and not any(st[0] in busy for st in o.steps)
                and not (NO_TRADE_PREFIXES and any(x.startswith(NO_TRADE_PREFIXES) for x in
                                                   [o.output] + [i for i, _ in o.inputs] + [st[0] for st in o.steps]))
                and not any(x in self.no_trade for x in [o.output] + [i for i, _ in o.inputs] + [st[0] for st in o.steps])
                and not self.compactor_clash(o)]
        opps, ctx = self.planner.with_trends(ctx, opps, [capital])
        self.trends.update(ctx.trends or {})          # for spike-proof margins while buying/chasing
        plan, _ = self.planner.build_plan(ctx, opps, capital)
        if any(o.steps for o in opps):
            # the allocation is greedy: a chain can push out two flips that earn more together (14 slots,
            # 2026-12-15: 40.2m/day with chains vs 41.7m without). Keep whichever plan earns more.
            plain, _ = self.planner.build_plan(ctx, [o for o in opps if not o.steps], capital)
            day = lambda ps: sum(p.daily_profit(ctx.settings) for p in ps)
            if day(plain) >= day(plan):
                plan = plain
        plan.sort(key=lambda p: p.daily_profit(ctx.settings), reverse=True)
        log("PLAN " + "; ".join(f"{('CHAIN ' if p.opp.steps else 'CRAFT ') if p.opp.kind == 'craft' else ''}"
                                f"{p.opp.output} n={p.n} cost={p.cost:,.0f} q={p.sell_price:.1f}"
                                for p in plan))
        return plan


# ============================================================ commands

def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259           # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def take_lock() -> bool:
    """False if another \\bzauto run/dry is still running (its process is alive)."""
    try:
        with open(LOCK_FILE, encoding="utf-8") as f:
            other = int(f.read().strip() or 0)
        if other and other != os.getpid() and _pid_alive(other):
            return False
    except (OSError, ValueError):
        pass
    with open(LOCK_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True


def drop_lock():
    try:
        with open(LOCK_FILE, encoding="utf-8") as f:
            mine = int(f.read().strip() or 0) == os.getpid()
        if mine:                                         # (Windows can't delete a file that is still open)
            os.remove(LOCK_FILE)
    except (OSError, ValueError):
        pass


def max_caps():
    """\\bzauto max's split: (purse, Bazaar stock, AH items, total, Bazaar cap, AH cap), or None without a purse."""
    from bz import ahflip as AF, trader as T
    purse = T.parse_purse(scoreboard_lines())
    if purse is None:
        return None
    held = sum(it.lot.qty * it.lot.cost for it in T.Ledger().items.values())
    ah_held = AF.Ledger().tied_up()
    total = purse + held + ah_held
    bz = min(MAX_BAZAAR_CAP, total * MAX_BAZAAR_SHARE)
    ah = max(0.0, total * (1 - MAX_RESERVE) - bz)
    return purse, held, ah_held, total, bz, ah


def cmd_max(gui, args):
    """One command: split everything you have between the Bazaar (what it can use) and the AH (the rest)."""
    from bz import fmt
    caps = max_caps()
    if caps is None:
        m.echo(f"{TAG} §cCan't read your purse from the sidebar (be in SkyBlock with the scoreboard on).")
        return
    purse, held, ah_held, total, bz, ah = caps
    say(f"§fmax§7: purse {fmt.fmt(purse)} + Bazaar stock {fmt.fmt(held)} + AH items {fmt.fmt(ah_held)} = "
        f"§f{fmt.fmt(total)}§7 -> Bazaar §f{fmt.fmt(bz)}§7, AH snipes + crafts §f{fmt.fmt(ah)}§7, "
        f"{MAX_RESERVE:.0%} kept back")
    cmd_trade(gui, [f"{bz / 1e6:.2f}m", "fixed", "ah", f"{ah / 1e6:.2f}m"] + [a for a in args if a.lower() == "afk"],
              dry=False)


def cmd_trade(gui, args, dry, finish=False):
    from bz import fmt
    cap = fmt.parse_amount(args[0]) if args else None
    if cap is None and not dry and not finish:
        m.echo(f"{TAG} §cGive a cap so it never trades your whole purse, e.g. §f\\bzauto run 1m")
        return
    if not take_lock():
        m.echo(f"{TAG} §cAnother \\bzauto is already running. Stop it first (END, or §f\\killjob -1§c).")
        return
    try:
        compound = not finish and not any(a.lower() == "fixed" for a in args[1:])
        slots = next((int(b) for a, b in zip(args[1:], args[2:]) if a.lower() == "slots" and b.isdigit()), None)
        ah_cap = next((fmt.parse_amount(b) for a, b in zip(args[1:], args[2:]) if a.lower() == "ah"), None)
        if any(a.lower() == "afk" for a in args[1:]):
            global LEAVE_ON_ALARM
            LEAVE_ON_ALARM = True
            say("§eAFK mode: if anything unexpected happens, it stops and leaves the server.")
        _trade(gui, cap, dry, finish, compound, slots, ah_cap)
    finally:
        drop_lock()


def _trade(gui, cap, dry, finish=False, compound=True, slots=None, ah_cap=None):
    from bz import fmt
    mode = "§eDRY RUN (no confirms, no cancels)" if dry else "§bFINISH (no buying; selling what it holds)" if finish else "§cLIVE"
    with EventQueue() as events:
        events.register_key_listener()
        events.register_mouse_listener()
        events.register_chat_listener()
        events.register_world_listener()       # without one, Minescript kills the job when Hypixel moves us
        _SERVER.update(moved=0.0, rejoining=False)
        t = Trader(gui, events, dry, cap)
        if slots:                              # \bzauto run 40m slots 21: what the Manage Orders menu allows
            t.slots_max = max(1, slots)
            t.flipper = max(0, (slots - 14) // 7)
        t.finish = finish
        t.compound = compound and cap is not None
        say(f"{mode}§7 | cap {fmt.fmt(cap) if cap else 'purse'}{' compounding' if t.compound else ''} | {t.slots_max} slots | "
            f"{'/bz' if t.use_cmd else 'NPC'}{f' | AH snipes up to {fmt.fmt(ah_cap)}' if ah_cap else ''} | END stops")
        sniper = None
        if ah_cap and not dry and not finish:
            try:
                import ahflip
                sniper = ahflip.Sniper(gui, events, ah_cap)
                t.snipe_check = lambda: not t.user_recent() and sniper.hot()
                t.ah = sniper                  # Bazaar -> AH crafts hand their products to it
            except Exception as e:
                log(traceback.format_exc())
                say(f"§cAH snipes unavailable: {e}")
        n = 0
        interrupted = None
        _next_break.pop(id(t), None)
        try:
            while True:
                try:
                    try:
                        if _trade_step(t, n := n + 1, dry, sniper, fmt):
                            break
                    except SnipeNow:
                        log("AH snipe: leaving the Bazaar cycle")
                        sniper.handling = True                   # (no second interrupt while it closes the menu)
                        try:
                            t.close()
                        finally:
                            sniper.handling = False
                        sniper.snipe_now()
                except ServerMoved:
                    if sniper is not None:
                        sniper.handling = False
                    rejoin_skyblock(t, sniper)
        except Interrupt as e:
            interrupted = e.reason
        except Stop:
            pass
        finally:
            if sniper is not None:
                sniper.close()
            m.player_press_use(False)
            m.player_press_sneak(False)
            if not interrupted:
                try:
                    gui.close()
                except Exception:
                    pass
            t.ledger.save()
            say("stopped.")
        if interrupted:
            if LEAVE_ON_ALARM:
                log(f"AFK mode: leaving the server ({interrupted})")
                left = False
                try:
                    left = gui.disconnect()
                except Exception as e:
                    log(f"disconnect failed: {e!r}")
                log("left the server" if left else "could NOT leave the server")
            alarm(gui, interrupted)


_next_break = {}


def _trade_step(t, n, dry, sniper, fmt):
    """One Bazaar cycle and the wait after it. True = the run is over. Raises SnipeNow at a safe point when a snipe waits."""
    if REJOIN and reboot_pending():
        # /bz is refused until Hypixel moves us: wait for the move (pump raises ServerMoved) instead of failing to open
        log("server restart pending: waiting for Hypixel to move us")
        say("§7Hypixel is restarting this server; waiting to be moved, then carrying on.")
        t.close()
        try:
            t.idle(max(5.0, REBOOT_WINDOW - (time.time() - _SERVER["reboot"])), wakeable=False)
        except UserActive:
            t.wait_until_quiet()
        return False
    log(f"===== cycle {n} =====")
    try:
        t.cycle()
    except UserActive:
        t.wait_until_quiet()
        return False
    except (Stop, SnipeNow):
        raise
    except Exception as e:
        log(traceback.format_exc())
        try:
            t.pump()                           # (a server move breaks whatever the cycle was doing: raises ServerMoved)
        except UserActive:
            pass                               # (you're at the keyboard: the pause comes with the next wait)
        check_moved()
        say(f"§cCycle error: {e} §7(see trader.log; retrying next cycle)")
        t.close()
    say(f"§7cycle {n} done; realised §f{fmt.fmt(t.ledger.realised)}§7. Next in ~{CYCLE_SECONDS}s.", VERBOSE)
    if dry:
        say("§eDry run finished one cycle. Check trader.log, then try \\bzauto run.")
        return True
    if t.finish and t.finished():
        say(f"§aAll sold. Realised profit: §f{fmt.fmt(t.ledger.realised)}§a coins. Stopping.")
        return True
    nb = _next_break.setdefault(id(t), time.time() + random.uniform(*BREAK_EVERY_MIN) * 60
                                if BREAK_EVERY_MIN else None)
    if nb and time.time() > nb and not t.finish:
        mins = random.uniform(*BREAK_LENGTH_MIN)
        say(f"§7Short break, ~{mins:.0f} min (orders keep filling).")
        _next_break[id(t)] = time.time() + random.uniform(*BREAK_EVERY_MIN) * 60
        try:
            t.idle(mins * 60, wakeable=False)
        except UserActive:
            t.wait_until_quiet()
        return False
    if sniper is not None and sniper.due():
        t.close()
        sniper.step()
    if t.use_cmd:
        t.close()      # don't sit on the Bazaar's front page (Mining) between cycles; /bz reopens it in a second
    try:
        t.idle(human(CYCLE_SECONDS * 0.7, CYCLE_SECONDS * 1.3))   # never the same cycle length twice
    except UserActive:
        t.wait_until_quiet()
    return False


def in_world() -> bool:
    try:
        return m.player_position() is not None
    except Exception:
        return False


def in_skyblock() -> bool:
    """SkyBlock's sidebar is titled SKYBLOCK (or SKYBLOCK CO-OP) and shows your purse; lobbies and limbo don't."""
    try:
        sb = m.get_scoreboard()
    except Exception:
        return False
    if not sb:
        return False
    if "SKYBLOCK" in bzgui.clean(f"{sb.display_name or ''} {sb.objective_name or ''}").upper():
        return True
    return any(k in line.lower() for line in scoreboard_lines() for k in ("purse:", "piggy:"))


def _quiet_wait(t, secs, until=None) -> bool:
    """Wait without the watchdog (worlds change under us while rejoining). END still stops. True once until() holds."""
    end = time.time() + secs
    while True:
        try:
            while True:
                ev = t.events.get(block=False)
                if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
                if ev.type == EventType.WORLD:
                    log(f"world event while rejoining: connected={ev.connected}")
        except queue.Empty:
            pass
        if t.gui.key_down(STOP_KEY):
            raise Stop()
        if until is not None and until():
            return True
        if time.time() >= end:
            return False
        time.sleep(0.25)


def rejoin_skyblock(t, sniper=None):
    """Hypixel moved us (seen 2026-12-16 17:24: 'Transferred to another server' into the main lobby, mid-claim).
    Wait for the new world, /skyblock if we're not in SkyBlock, then let the watchdog start fresh and carry on.
    The ledger is untouched: the next cycle re-reads Manage Orders like after any restart."""
    _SERVER["rejoining"] = True
    try:
        m.player_press_use(False)
        m.player_press_sneak(False)
        log("server moved: rejoining SkyBlock")
        say("§eHypixel moved us to another server; going back to SkyBlock.")
        if reboot_pending():
            _quiet_wait(t, human(8, 14))                     # the teleport comes a moment before the server change
        back = False
        for attempt in range(1, REJOIN_TRIES + 1):
            _quiet_wait(t, 60, in_world)
            _quiet_wait(t, human(3, 6))                      # sidebar and chunks arrive a moment after the world
            if in_skyblock():                                # (a SkyBlock -> SkyBlock move, e.g. a server restart)
                back = True
                break
            try:
                t.gui.revive()                               # its in-game helper may have died with the old world
            except Exception as e:
                log(f"gui revive failed: {e!r}")
            log(f"not in SkyBlock (sidebar {scoreboard_lines()[:3]}); /skyblock, try {attempt}")
            m.execute("/skyblock")
            if _quiet_wait(t, REJOIN_WAIT, lambda: in_world() and in_skyblock()):
                back = True
                break
            _quiet_wait(t, human(5, 12) * attempt)           # limbo / "sending commands too fast": back off
        if not back:
            raise Interrupt("Hypixel moved us off SkyBlock and /skyblock didn't get us back")
        _quiet_wait(t, human(4, 9))                          # loading in, like a person would
        try:
            t.gui.screen()
        except Exception:
            t.gui.revive()
        _SERVER["moved"] = 0.0
        _SERVER["reboot"] = 0.0
        _SERVER["hop"] = 0.0
        for tr in (t, getattr(sniper, "fl", None)):
            if tr is None:
                continue
            if hasattr(tr, "forget_place"):
                try:
                    tr.forget_place()
                except UserActive:
                    pass                                     # (anchors are cleared already; the next wait pauses)
            if hasattr(tr, "home_look"):
                tr.home_look = None                          # new spot: anti-AFK glances centre on the new view
        t.log_pos = None             # next log read: only [Bazaar] lines from the gap (fills still count; lobby chat ignored)
        log("back in SkyBlock")
        say("§aBack in SkyBlock; carrying on.")
    finally:
        _SERVER["rejoining"] = False


def alarm(gui, reason):
    """Tell the player loudly that something outside the trader happened. Leaves the game exactly as it is."""
    log(f"ALERT {reason}")
    m.echo(f"{TAG} §c§lSTOPPED: {reason}")
    m.echo(f"{TAG} §cSomething the trader didn't do just happened. Take over. (END silences the alarm)")
    try:
        import winsound
    except ImportError:
        return
    end = time.time() + ALERT_SECONDS
    while time.time() < end:
        if gui.key_down(STOP_KEY):
            break
        winsound.Beep(1200, 250)
        winsound.Beep(800, 250)
        time.sleep(0.4)


def cmd_status():
    from bz import data, trader, fmt
    names, _ = data.load_items()
    led = trader.Ledger()
    say(f"realised §f{fmt.fmt(led.realised)}")
    for pid, it in led.items.items():
        if it.lot.qty or it.buy_started or it.listed:
            state = ("buying " if it.buy_started else "") + ("listed " if it.listed else "")
            if it.craft_to:
                state += (f"for {it.craft_n}x {names.get(it.craft_to)} ({it.craft_q} each"
                          f"{', crafted step' if it.craft_mid else ''}"
                          f"{', chain of ' + str(len(it.craft_steps)) if it.craft_steps else ''}"
                          f"{', dropped' if it.craft_stop else ''}) ")
            say(f"§f{names.get(pid)}§7: hold {it.lot.qty:,} @ {it.lot.cost:,.1f} {state}profit {fmt.fmt(it.profit)}")


def cmd_exec():
    """Execution quality: quoted vs realised spread, adverse selection, per-item costs the planner applies."""
    from bz import data, execution
    names, _ = data.load_items()
    data.ingame_names(names, data.load_bazaar()[0])
    model = execution.load(names, path=LOG_FILE, max_age_s=0)
    text = execution.report(model, top=15)
    for line in text.splitlines()[:3]:
        say(f"§f{line.strip()}")
    say(f"§7planner charges unseen items: buy +{model.buy_adj(''):.2%}, sell {model.sell_adj(''):.2%}. "
        f"Full report in trader.log (or: python bazaar_analyser.py execution)")
    log("EXECUTION REPORT\n" + text)


def cmd_record(gui):
    with open(RECORD_FILE, "a", encoding="utf-8", errors="replace") as f:
        def write(text):
            f.write(text + "\n")
            f.flush()

        write(f"\n===== recording started {time.strftime('%Y-%m-%d %H:%M:%S')} =====")
        write("SIDEBAR:\n  " + "\n  ".join(scoreboard_lines()))
        write("INVENTORY:\n" + "\n".join(f"  [{s.index:2}] {s.name!r} x{s.count} id={s.sb_id}" for s in gui.inventory()))
        m.echo(f"{TAG} §aRecording§7 menus + chat to {RECORD_FILE}. Press §fEND§7 to stop.")
        last, n = None, 0
        with EventQueue() as events:
            events.register_key_listener()
            events.register_chat_listener()
            try:
                while True:
                    try:
                        while True:
                            ev = events.get(block=False)
                            if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                                raise Stop()
                            if ev.type == EventType.CHAT:
                                write(f"{time.strftime('%H:%M:%S')} CHAT {bzgui.fix_text(ev.message)}")
                    except queue.Empty:
                        pass
                    if gui.key_down(STOP_KEY):
                        raise Stop()
                    try:
                        s = gui.screen()
                    except Exception as e:
                        err = str(e).splitlines()[0]
                        if err != last:
                            write(f"(read error: {e})")
                            m.echo(f"{TAG} §cread error: {err[:120]}")
                            last = err
                        time.sleep(1)
                        continue
                    sig = s.signature() if s else None
                    if sig != last:
                        last = sig
                        write(f"{time.strftime('%H:%M:%S')} {describe(s)}")
                        if s:
                            n += 1
                            m.echo(f"{TAG} §7recorded §f{s.title or s.kind}")
                    time.sleep(0.2)
            except Stop:
                pass
            finally:
                write("INVENTORY at end:\n" + "\n".join(f"  [{s.index:2}] {s.name!r} x{s.count} id={s.sb_id}"
                                                         for s in gui.inventory()))
                write(f"===== recording stopped, {n} screens =====")
                m.echo(f"{TAG} stopped; {n} screens saved.")


def cmd_combine(gui, rest):
    """Test the anvil: combine ONE pair of identical one-enchant books from your inventory with /av, exactly as the
    trader would (no Bazaar orders, no ledger). \\bzauto combine [part of the book's id or name]."""
    from bz import anvil
    want = " ".join(rest).upper().replace(" ", "_")
    with EventQueue() as events:
        events.register_key_listener()
        events.register_chat_listener()
        t = Trader(gui, events, dry=False, cap=None)
        counts = {}
        for sl in gui.inventory():
            if anvil.book_parts(sl.sb_id):
                counts[sl.sb_id] = counts.get(sl.sb_id, 0) + sl.count
        say("§7Books in your inventory: " + (", ".join(f"§f{c}x {t.names.get(p, p)}§7 ({p})" for p, c in counts.items())
                                             or "none (or not read as books; see \\bzauto inv)"))
        pairs = [p for p, c in counts.items() if c >= 2 and (not want or want in p or want in t.names.get(p, "").upper())]
        if not pairs:
            say("§cNo two identical books" + (f" matching {want}" if want else "") + " to combine.")
            return
        src = pairs[0]
        e, n = anvil.book_parts(src)
        out = anvil.book_id(e, n + 1)
        say(f"§7Combining two {t.names.get(src, src)} -> {t.names.get(out, out)} (END stops)")
        try:
            ok = t.anvil_combine(out, 1)
        except Stop:
            say("stopped.")
            return
        finally:
            t.close()
        have = sum(sl.count for sl in gui.inventory() if sl.sb_id == out)
        learned = anvil.load_learned()
        verdict = ("verified" if out in learned["ok"] else "REFUSED (blocked)" if out in learned["blocked"]
                   else "no result shown (suspect; run it again to confirm)" if out in learned["suspect"] else "no verdict")
        say(f"{'§a' if ok and have else '§e'}anvil: {verdict}; you now hold {have}x {t.names.get(out, out)} "
            f"§7(details in trader.log)")


def cmd_inv(gui):
    """Every inventory slot as the trader reads it (SkyBlock id, the product it maps to, what the ledger says), and
    ledger stock it can't find. Written to trader.log and gui_record.txt."""
    from bz import data, trader
    products, _ = data.load_bazaar()
    names, _ = data.load_items()
    idx = trader.name_index(names, products)
    led = trader.Ledger()
    seen = {}
    lines = [f"INVENTORY {time.strftime('%H:%M:%S')}"]
    for sl in sorted(gui.inventory(), key=lambda x: x.index):
        pid = sl.sb_id if sl.sb_id in products else idx.get(sl.name.lower())
        it = led.items.get(pid) if pid else None
        seen[pid] = seen.get(pid, 0) + sl.count
        lines.append(f"  [{sl.index:>2}] {sl.count:>3}x {sl.name!r} id={sl.sb_id or '-'} -> "
                     f"{pid or 'NOT A BAZAAR PRODUCT / UNKNOWN NAME'}"
                     + (f" | ledger {it.lot.qty:,} @ {it.lot.cost:,.1f}{' craft:' + it.craft_to if it.craft_to else ''}"
                        f"{' listed' if it.listed else ''}" if it and it.lot.qty else " | not the trader's"))
    missing = [(pid, it) for pid, it in led.items.items() if it.lot.qty and not seen.get(pid)
               and not pid.startswith(STORAGE_PREFIXES)]
    if missing:
        lines.append("  ledger stock NOT in the inventory: " + ", ".join(
            f"{it.lot.qty:,} {names.get(pid)}{' (on offer)' if it.listed else ''}" for pid, it in missing))
    text = "\n".join(lines)
    log(text)
    with open(RECORD_FILE, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n" + text + "\n")
    m.echo(f"{TAG} §7Inventory written to trader.log ({len(lines) - 1} lines)")


def cmd_screen(gui):
    text = describe(gui.screen())
    with open(RECORD_FILE, "a", encoding="utf-8", errors="replace") as f:
        f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    print(text)


def main(args):
    cmd = args[0].lower() if args else "help"
    rest = args[1:]
    if cmd == "status":
        return cmd_status()
    if cmd == "exec":
        return cmd_exec()
    gui = bzgui.Gui()
    if cmd == "record":
        cmd_record(gui)
    elif cmd == "screen":
        cmd_screen(gui)
    elif cmd == "inv":
        cmd_inv(gui)
    elif cmd in ("run", "dry"):
        cmd_trade(gui, rest, dry=(cmd == "dry"))
    elif cmd == "max":
        cmd_max(gui, rest)
    elif cmd == "finish":
        cmd_trade(gui, rest, dry=False, finish=True)
    elif cmd == "combine":
        cmd_combine(gui, rest)
    else:
        m.echo(f"{TAG} §fCommands: §e\\bzauto max§7, §e\\bzauto dry [cap]§7, §e\\bzauto run [cap]§7, §e\\bzauto finish§7, §e\\bzauto status§7, §e\\bzauto exec§7, "
               f"§e\\bzauto record§7, §e\\bzauto screen§7, §e\\bzauto inv§7, §e\\bzauto combine")


if __name__ == "__main__":
    main(sys.argv[1:])
