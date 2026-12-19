"""\\visitors: serve the Garden visitors (the NPCs who queue at the barn wanting crops; they pay Garden XP, Farming XP,
Brass and Bits, and sometimes a rare drop). Garden XP is what unlocks crops, plots, pests and gear, so this is the
quickest way up from Garden 4.

What it does: teleports to the barn (/tptoplot barn), finds each visitor (an NPC with a "CLICK" tag), walks up to it
and opens its offer. Reads "Items Required" and "Rewards", and decides. If the offer is worth taking, it gets the items
from your sacks (/gfs), buys any shortfall instantly on the Bazaar (only when bzauto is set up, and only under
MAX_COST), then reopens the offer and accepts. `\\farm` calls this every VISIT_EVERY_MIN minutes and then warps back.

Usage (in-game chat, in the Garden):
    \\visitors              serve everyone waiting (buys missing items on the Bazaar)
    \\visitors nobuy        only use what's in your inventory and sacks
    \\visitors look         show what it sees (visitors, their offers), change nothing

How to stop: END (checked between steps) or \\killjob. Movement keys are released in `finally`.

Menu names (Accept Offer / Refuse Offer / Items Required / Rewards) are from memory of the Hypixel menus. Every
offer screen is written to farming/visitors.log, so a mismatch can be fixed from there.
"""
import math
import os
import random
import re
import sys
import time
import traceback
from types import SimpleNamespace

import minescript as m
from minescript import EventQueue, EventType

import bzauto
import bzgui
from bzauto import STOP_KEY, Stop, human

# ---------------------------------------------------------------- CONFIG
TAG = "§2[visitors]§r"
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("MINESCRIPT_REPO", r"C:\Users\ryanc\Documents\MineScript")
LOG_FILE = os.path.join(REPO, "farming", "visitors.log")
TP_CMD = "/tptoplot barn"        # teleport to the barn plot (falls back to walking only if you are already there)
BARN_HALF = 48                   # the barn plot spans -48..48 on x and z
SCAN = 40                        # blocks around you to look for visitors
REACH = 2.4                      # stop walking this close (horizontal) to a visitor
WALK_TIMEOUT = 14
MAX_PER_PASS = 10
MAX_COST = 500_000               # never spend more than this on one offer
MAX_LOSS = 150_000               # accept when cost - reward value <= this (Garden XP is the point, so allow a loss)
BRASS_VALUE = 2_000              # coins per Brass (what SkyMart items are worth to you; a guess)
GARDEN_XP_VALUE = 1_500          # coins per Garden XP while you're below Garden 15
FARMING_XP_VALUE = 0.0           # Farming XP is a bonus here; the farm itself levels you
REFUSE_BAD = False               # True: refuse offers that fail the test (frees the slot); False: leave them waiting
ACCEPT = ("Accept Offer",)
GIVE_NOW = "click to give"       # Accept Offer lore when you already carry everything: accept on the spot (V5)
BLACKLIST = ("Vinyl Collector", "Gold Forger", "Rhys")   # V5 refuses these outright (github.com/V5-Client/V5)
REFUSE_BLACKLISTED = True        # False: leave them waiting instead
REFUSE = ("Refuse Offer",)
OPEN_TIMEOUT = 3.0
# ----------------------------------------------------------------------

_TAB_PYJ = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
FS = "~f~"
RS = "~r~"

def scan(radius):
  mc = Minecraft.getInstance()
  p = mc.player
  px = p.getX()
  py = p.getY()
  pz = p.getZ()
  parts = []
  for e in mc.level.entitiesForRendering():
    if e.getId() == p.getId():
      continue
    dx = e.getX() - px
    dy = e.getY() - py
    dz = e.getZ() - pz
    if dx * dx + dy * dy + dz * dz <= radius * radius:
      cn = ""
      if e.getCustomName() is not None:
        cn = e.getCustomName().getString()
      head = e.getClass().getSimpleName() + FS + str(e.getX()) + FS + str(e.getY()) + FS + str(e.getZ())
      parts.append(head + FS + cn + FS + e.getName().getString() + FS + e.getUUID().toString())
  return RS.join(parts)

def tab_lines():
    mc = Minecraft.getInstance()
    conn = mc.getConnection()
    if conn is None:
        return ""
    out = []
    for p in conn.getListedOnlinePlayers():
        c = p.getTabListDisplayName()
        if c is not None:
            out.append(c.getString())
    return "\n".join(out)
'''


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def say(msg):
    m.echo(f"{TAG} {msg}")
    log(re.sub(r"§.", "", msg))


def fmt(n):
    from bz.fmt import fmt as f
    return f(n)


def clean(s):
    return bzgui.clean(s or "")


def num(s):
    return float(s.replace(",", ""))


# ---------------------------------------------------------------- offer parsing (pure: tested offline)

def parse_offer(lore):
    """Accept Offer lore -> (items [(name, qty)], rewards {"garden_xp", "farming_xp", "brass", "bits", "other": [..]})."""
    items, rewards = [], {"garden_xp": 0.0, "farming_xp": 0.0, "brass": 0.0, "bits": 0.0, "other": []}
    mode = None
    for raw in lore:
        line = clean(raw).strip()
        low = line.lower()
        if not line:
            if mode == "items" and items:
                mode = None
            continue
        if "items required" in low or low.startswith("required"):
            mode = "items"
            continue
        if low.startswith("rewards"):
            mode = "rewards"
            continue
        if low.startswith("click") or "you don't have" in low or "missing" in low:
            mode = None
            continue
        if mode == "items":
            g = re.match(r"^(.+?)\s*x\s*([\d,]+)$", line)
            if g:
                items.append((g.group(1).strip(), int(num(g.group(2)))))
            else:
                items.append((line, 1))
        elif mode == "rewards":
            g = re.match(r"^\+?\s*([\d,.]+)\s*([kKmM]?)\s+(.+)$", line)
            if not g:
                rewards["other"].append(line)
                continue
            n = num(g.group(1)) * {"k": 1e3, "m": 1e6}.get(g.group(2).lower(), 1)
            what = g.group(3).lower()
            if "garden" in what and ("experience" in what or "xp" in what):
                rewards["garden_xp"] += n
            elif "farming" in what and ("experience" in what or "xp" in what):
                rewards["farming_xp"] += n
            elif "brass" in what or "copper" in what:
                rewards["brass"] += n
            elif "bits" in what:
                rewards["bits"] += n
            else:
                rewards["other"].append(line)
    return items, rewards


def reward_value(rewards, garden_level=4):
    v = rewards["brass"] * BRASS_VALUE + rewards["farming_xp"] * FARMING_XP_VALUE
    if garden_level < 15:
        v += rewards["garden_xp"] * GARDEN_XP_VALUE
    return v


NOT_VISITORS = {"sam", "jeff", "visitor's logbook", "click to open!", "jacob", "phillip", "pesthunter phillip",
                "skymart", "the desk"}
_NOT_BODY = ("ArmorStand", "Display", "ItemEntity", "ExperienceOrb", "Arrow", "Projectile", "Item", "Marker",
             "Interaction", "Painting", "Frame", "Boat", "Minecart")


def _is_body(e):
    return not any(k in e.cls for k in _NOT_BODY)


def _same(tgt, body):
    """Is the entity under the crosshair this visitor's body? (uuid, else position)"""
    tu = str(getattr(tgt, "uuid", "") or "").lower()
    if tu and body.uuid:
        return tu == body.uuid
    tp = getattr(tgt, "position", None)
    return tp is not None and math.dist(tp, body.position) < 0.5


def parse_tab(lines):
    """Tab list -> number of visitors waiting (None if the tab list has no Visitors line)."""
    for line in lines:
        g = re.search(r"Visitors:?\s*\((\d+)\)", clean(line))
        if g:
            return int(g.group(1))
    return None


# ---------------------------------------------------------------- the server

class Visitors:
    def __init__(self, gui, sleep, trader=None, buy=True, garden_level=4, names=None, products=None):
        self.gui, self.sleep, self.t, self.buy = gui, sleep, trader, buy and trader is not None
        self.garden_level = garden_level
        self.served = self.skipped = 0
        self.spent = 0.0
        self.got = {"garden_xp": 0.0, "farming_xp": 0.0, "brass": 0.0}
        self.done = set()
        self._tab = None
        self._scan = None
        if names is None or products is None:
            from bz import data
            names, products = data.load_items()[0], data.load_bazaar()[0]
        self.names, self.products = names, products
        self.name_idx = {}
        for k, v in self.names.items():             # two items can share a name: prefer the Bazaar product
            key = clean(v).lower()
            if key not in self.name_idx or k in self.products:
                self.name_idx[key] = k

    # ---- what's waiting
    def waiting(self):
        """Visitors waiting per the tab list, or None if it can't tell."""
        try:
            if self._tab is None:
                import java
                self._tab = java.eval_pyjinn_script(_TAB_PYJ).get("tab_lines")
            return parse_tab(str(self._tab() or "").split("\n"))
        except Exception as e:
            log(f"tab list unreadable: {e}")
            return None

    def scan(self, radius):
        """Every entity near you: [SimpleNamespace(cls, position, custom, name, uuid)] (one in-game call)."""
        if self._scan is None:
            import java
            self._scan = java.eval_pyjinn_script(_TAB_PYJ).get("scan")
        raw = str(self._scan(float(radius)) or "")
        out = []
        for rec in raw.split(bzgui.RS) if raw else []:
            f = rec.split(bzgui.FS)
            if len(f) < 7:
                continue
            out.append(SimpleNamespace(cls=f[0], position=(float(f[1]), float(f[2]), float(f[3])),
                                       custom=clean(f[4]), name=clean(f[5]), uuid=f[6].lower()))
        return out

    def find(self):
        """Visitors near you: [(name, body)], nearest first. A visitor = a living NPC (player-like or villager...) under a
        "CLICK" tag; its name is on the tag beside it. Garden NPCs that aren't visitors (NOT_VISITORS) are skipped."""
        ents = self.scan(SCAN)
        tags = [e for e in ents if e.custom and not _is_body(e)]
        clicks = [t for t in tags if t.custom.upper() == "CLICK"]
        bodies = [e for e in ents if _is_body(e)]
        out, seen = [], []
        for c in clicks:
            cx, cy, cz = c.position
            near = [b for b in bodies if math.hypot(b.position[0] - cx, b.position[2] - cz) < 1.2
                    and -4.0 < b.position[1] - cy < 0.5]
            body = min(near, key=lambda b: math.hypot(b.position[0] - cx, b.position[2] - cz), default=None)
            names = [t for t in tags if t is not c and t.custom.upper() != "CLICK"
                     and math.hypot(t.position[0] - cx, t.position[2] - cz) < 0.8 and abs(t.position[1] - cy) < 1.5]
            name = names[0].custom if names else "?"
            if name.lower() in NOT_VISITORS:
                continue
            if body is None:
                seen.append(f"{name}: no body under its CLICK tag")
                continue
            out.append((name, body))
        if not out:
            kinds = {}
            for e in ents:
                kinds[e.cls] = kinds.get(e.cls, 0) + 1
            log(f"find: no visitors. {len(clicks)} CLICK tags, {len(bodies)} bodies; {seen}; entity kinds {kinds}; tags "
                + "; ".join(f"{t.custom!r}@{t.position[0]:.1f},{t.position[1]:.1f},{t.position[2]:.1f}" for t in tags[:30])
                + " | bodies " + "; ".join(f"{b.cls}@{b.position[0]:.1f},{b.position[1]:.1f},{b.position[2]:.1f}" for b in bodies[:30]))
        px, _, pz = m.player().position
        out.sort(key=lambda nb: math.hypot(nb[1].position[0] - px, nb[1].position[2] - pz))
        return out

    # ---- getting there
    def to_barn(self):
        px, _, pz = m.player().position
        if abs(px) < BARN_HALF and abs(pz) < BARN_HALF:
            return True
        before = tuple(m.player().position)
        m.execute(TP_CMD)
        end = time.time() + 5
        while time.time() < end:
            self.sleep(0.2)
            p = m.player().position
            if math.dist(p, before) > 3 and abs(p[0]) < BARN_HALF and abs(p[2]) < BARN_HALF:
                self.sleep(human(0.6, 1.2))
                return True
        say(f"§c{TP_CMD} didn't take you to the barn; set TP_CMD in visitors.py, or stand at the barn and run \\visitors")
        return False

    def look_at(self, x, y, z):
        px, py, pz = m.player().position
        dx, dy, dz = x - px, y - (py + 1.62), z - pz
        yaw = -math.degrees(math.atan2(dx, dz))
        pitch = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))
        bzauto.curve_turn(yaw, pitch, self.sleep)

    def walk_to(self, body):
        end = time.time() + WALK_TIMEOUT
        last, last_t = None, time.time()
        try:
            while time.time() < end:
                bx, by, bz = body.position
                px, py, pz = m.player().position
                d = math.hypot(bx - px, bz - pz)
                if d <= REACH:
                    return True
                yaw = -math.degrees(math.atan2(bx - px, bz - pz))
                cy, _ = m.player_orientation()
                if abs((yaw - cy + 180) % 360 - 180) > 12:
                    m.player_press_forward(False)
                    bzauto.curve_turn(yaw, random.uniform(5, 15), self.sleep)
                m.player_press_forward(True)
                self.sleep(0.1)
                now = time.time()
                if last is None or math.hypot(px - last[0], pz - last[1]) > 0.25:
                    last, last_t = (px, pz), now
                elif now - last_t > 0.6:                   # stuck on something: hop
                    m.player_press_jump(True)
                    self.sleep(0.12)
                    m.player_press_jump(False)
                    last_t = now
            return False
        finally:
            m.player_press_forward(False)
            m.player_press_jump(False)

    def open_offer(self, body):
        bx, by, bz = body.position
        for attempt in range(3):
            self.look_at(bx + random.uniform(-0.1, 0.1), by + random.uniform(1.1, 1.5), bz + random.uniform(-0.1, 0.1))
            self.sleep(human(0.1, 0.25))
            tgt = m.player_get_targeted_entity(4)
            if tgt is None or not _same(tgt, body):
                log(f"aim attempt {attempt + 1}: looking at {clean(tgt.name) if tgt else 'nothing'}")
                continue
            m.player_press_use(True)
            self.sleep(human(0.06, 0.12))
            m.player_press_use(False)
            s = self.gui.wait_for(lambda x: x is not None and x.kind == "container", OPEN_TIMEOUT)
            if s is not None:
                return s
        return None

    def dump(self, why, s):
        log(f"{why}: " + (f"{s.kind} {s.title!r} " + " | ".join(f"{x.index}:{x.name}:{'/'.join(x.lore[:5])}"
                                                                   for x in s.slots if x.index < 54 and x.name)
                          if s else "no screen"))

    def close(self):
        if self.gui.screen() is not None:
            self.gui.close()
            self.sleep(human(0.3, 0.6))

    # ---- items
    def have(self, pid, name):
        n = 0
        for sl in self.gui.inventory():
            if sl.sb_id == pid or (not sl.sb_id and clean(sl.name).lower() == name.lower()):
                n += sl.count
        return n

    def pid(self, name):
        return self.name_idx.get(name.lower())

    def price(self, pid):
        p = self.products.get(pid)
        return (p.ask if p and p.ask else None), (p.bid if p and p.bid else 0.0)

    def gfs(self, pid, name, n):
        before = self.have(pid, name)
        for q in (pid,):                        # Hypixel takes the id ("You have no Enchanted Carrot in your Sacks!")
            m.execute(f"/gfs {q} {n}")
            end = time.time() + 3
            while time.time() < end:
                self.sleep(0.25)
                if self.have(pid, name) > before:
                    self.sleep(0.4)
                    return self.have(pid, name) - before
        return 0

    def bazaar_buy(self, pid, name, n, max_unit):
        """Instant-buy n on the Bazaar through bzauto's menus. Returns how many arrived."""
        t = self.t
        before = self.have(pid, name)
        t.anchor = t.last_pos = t.expect_rot = t.hotbar = None
        t.mouse, t.last_watch = None, 0.0
        s = t.open_product(pid)
        if not s:
            return 0
        btn = s.find("Buy Instantly")
        if not btn:
            t.close()
            return 0
        from bz.trader import parse_num
        unit = next((parse_num(l.split(":", 1)[1]) for l in btn.lore if "per unit" in l.lower() and ":" in l), None)
        if unit is not None and unit > max_unit:
            say(f"§e{name} costs {fmt(unit)} each now (expected under {fmt(max_unit)}); not buying")
            t.close()
            return 0
        t.click(btn)
        s = t.wait(lambda x: x is not None and x.find("Custom Amount") is not None)
        amt = s.find("Custom Amount") if s else None
        if not amt:
            self.dump("instant buy: no Custom Amount button", self.gui.screen())
            t.close()
            return 0
        t.click(amt)                            # like bzauto's buy orders: wait until the menu really switches
        if not t.wait(lambda x: x is not None and x.kind == "sign"):
            self.dump("instant buy: the amount sign didn't open", self.gui.screen())
            t.close()
            return 0
        self.sleep(human(0.3, 0.7))
        self.gui.fill_sign(str(n))
        s = t.wait(lambda x: x is not None and x.kind == "container", 4)
        self.dump("instant buy: after the amount", s)
        if s is not None:                       # a confirm screen: the slot that names the amount / says buy
            ok = next((x for x in s.slots if x.index < 54 and (f"{n:,}" in x.name or str(n) in x.name
                       or "custom amount" in x.name.lower() or "confirm" in x.name.lower())
                       and any(k in l.lower() for l in x.lore for k in ("click to buy", "to purchase", "click to confirm"))), None)
            if ok:
                t.click(ok, nav=False)
        end = time.time() + 4
        while time.time() < end and self.have(pid, name) < before + n:
            self.sleep(0.25)
        t.close()
        got = self.have(pid, name) - before
        log(f"bazaar buy {name} x{n}: got {got}")
        return got

    # ---- one visitor
    def serve_one(self, vname, body, look_only=False):
        if not self.walk_to(body):
            log(f"{vname}: couldn't reach")
            return "unreachable"
        s = self.open_offer(body)
        if s is None:
            log(f"{vname}: no menu opened")
            return "no menu"
        acc = s.find(*ACCEPT)
        log(f"{vname} offer screen {s.title!r}: " + " | ".join(f"{x.index}:{x.name}:{'/'.join(x.lore)}" for x in s.slots if x.index < 54))
        if not acc:
            self.close()
            return "not a visitor"
        if any(vname.lower().startswith(b.lower()) for b in BLACKLIST) and not look_only:
            ref = s.find(*REFUSE)
            if REFUSE_BLACKLISTED and ref:
                self.sleep(human(0.4, 0.9))
                self.gui.click(ref.index)
                say(f"§erefused {vname} (on the blacklist)")
                self.sleep(human(0.5, 1.0))
                self.close()
                return "refused"
            self.close()
            return "skipped"
        items, rw = parse_offer(acc.lore)
        need, cost, unknown = [], 0.0, []
        for name, qty in items:
            pid = self.pid(name)
            if not pid:
                unknown.append(name)
                continue
            have = self.have(pid, name)
            ask, bid = self.price(pid)
            unit = ask or bid
            if unit is None or unit <= 0:
                unknown.append(name)
            need.append((pid, name, qty, have, unit or 0.0))
            cost += max(0, qty) * (unit or 0.0)            # crops from sacks count at their price too
        value = reward_value(rw, self.garden_level)
        what = ", ".join(f"{q}x {n}" for n, q in items) or "?"
        gets = (f"+{rw['garden_xp']:.0f} Garden XP, +{rw['farming_xp']:,.0f} Farming XP, +{rw['brass']:.0f} Brass"
                + (", " + ", ".join(rw["other"]) if rw["other"] else ""))
        say(f"{vname} wants §f{what}§r (~{fmt(cost)}) for {gets}")
        if look_only:
            self.close()
            return "looked"
        ok = not unknown and cost <= MAX_COST and cost - value <= MAX_LOSS
        if not ok:
            why = (f"unknown item {unknown[0]}" if unknown else f"costs {fmt(cost)}" if cost > MAX_COST
                   else f"loses {fmt(cost - value)}")
            if REFUSE_BAD and not unknown:
                ref = s.find(*REFUSE)
                if ref:
                    self.sleep(human(0.4, 0.9))
                    self.gui.click(ref.index)
                    say(f"§erefused ({why})")
                    self.sleep(human(0.5, 1.0))
                    self.close()
                    return "refused"
            say(f"§eleaving it ({why})")
            self.close()
            return "skipped"
        carried = len(need) == len(items) and all(have >= qty for _, _, qty, have, _ in need)
        if carried and any(GIVE_NOW in clean(l).lower() for l in acc.lore):   # V5: everything's on you already
            self.sleep(human(0.4, 0.9))
            self.gui.click(acc.index)
            self.sleep(human(0.8, 1.4))
            self.close()
            self.served += 1
            for k in self.got:
                self.got[k] += rw[k]
            say(f"§aserved {vname}")
            return "served"
        self.close()
        for pid, name, qty, have, unit in need:
            short = qty - have
            if short <= 0:
                continue
            short -= self.gfs(pid, name, short)
            if short > 0:
                if not self.buy:
                    say(f"§enot enough {name} in sacks ({short} short) and buying is off")
                    return "short"
                got = self.bazaar_buy(pid, name, short, max(unit * 1.15, unit + 1))
                self.spent += got * unit
                short -= got
                if short > 0:
                    say(f"§ecouldn't get {short} more {name}")
                    return "short"
                self.to_barn()
        if not self.walk_to(body):
            return "unreachable"
        s = self.open_offer(body)
        acc = s.find(*ACCEPT) if s else None
        if not acc:
            self.close()
            return "no menu"
        self.sleep(human(0.4, 0.9))
        self.gui.click(acc.index)
        self.sleep(human(0.8, 1.4))
        self.close()
        left = [n for pid, n, q, h, u in need if self.have(pid, n) >= q]
        if left and need:
            log(f"{vname}: items still in the inventory after Accept ({left}); maybe not accepted")
        self.served += 1
        for k in self.got:
            self.got[k] += rw[k]
        say(f"§aserved {vname}")
        return "served"

    def serve(self, look_only=False):
        if not self.to_barn():
            return 0
        tries = 0
        while tries < MAX_PER_PASS:
            vs = [(n, b) for n, b in self.find() if b.uuid not in self.done]
            if not vs:
                break
            vname, body = vs[0]
            self.done.add(body.uuid)
            tries += 1
            try:
                r = self.serve_one(vname, body, look_only)
            finally:
                m.player_press_forward(False)
            if r not in ("served", "looked"):
                self.skipped += 1
            self.sleep(human(0.5, 1.5))
        if not tries:
            say("§7no visitors here")
        elif not look_only:
            say(f"served {self.served}, skipped {self.skipped}; +{self.got['garden_xp']:.0f} Garden XP, "
                f"+{self.got['brass']:.0f} Brass, spent {fmt(self.spent)} on the Bazaar")
        return self.served


# ---------------------------------------------------------------- standalone command

def main():
    args = [a.lower() for a in sys.argv[1:]]
    look = "look" in args
    buy = "nobuy" not in args and not look
    gui = bzgui.Gui()
    locked = False
    with EventQueue() as eq:
        eq.register_key_listener()
        eq.register_chat_listener()

        def pump():
            while True:
                try:
                    ev = eq.get(block=False)
                except Exception:
                    break
                if ev is None:
                    break
                if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                    raise Stop()
            if gui.key_down(STOP_KEY):
                raise Stop()

        def sleep(secs):
            end = time.time() + secs
            while True:
                pump()
                left = end - time.time()
                if left <= 0:
                    return
                time.sleep(min(0.05, left))

        trader = None
        try:
            if buy:
                if not bzauto.take_lock():
                    say("§c\\bzauto or \\farm is running; stop it first")
                    return
                locked = True
                trader = bzauto.Trader(gui, eq, dry=False, cap=None)
            Visitors(gui, sleep, trader, buy).serve(look_only=look)
        except Stop:
            say("stopped (END)")
        except Exception as e:
            log(traceback.format_exc())
            say(f"§cerror: {e} (see farming/visitors.log)")
        finally:
            for f in (m.player_press_forward, m.player_press_jump, m.player_press_use):
                f(False)
            try:
                if gui.screen() is not None:
                    gui.close()
            except Exception:
                pass
            if locked:
                bzauto.drop_lock()


if __name__ == "__main__":
    main()
