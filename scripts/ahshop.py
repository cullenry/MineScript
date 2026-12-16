"""\\ahshop: buy farming gear on the Auction House at the best Farming Fortune per coin.

Ranking uses the public Auction House API through bazaar/bz/ah.py (every active BIN, with the reforge, rarity,
enchantments and pet level read from the item data). Buying opens the exact listing with /viewauction <id> (works
anywhere with a Booster Cookie). Before clicking, it checks on screen that the item id and price match what was ranked.
Nothing is bought unless you name it.

Usage (in-game chat):
    \\ahshop                     ranked list for your level (2 per slot), numbered; saved for `buy`
    \\ahshop all                 also gear your Farming/Garden level can't use yet (marked "locked")
    \\ahshop plan 10m            best set (one item per slot) for a budget; saved for `buy plan`
    \\ahshop buy 3 7             buy listings 3 and 7 from the last list
    \\ahshop buy plan            buy everything in the last plan
    \\ahshop claim               collect the items you bought (if a purchase wasn't collected straight away)
    options: farming N / garden N  (default: Farming from bazaar/unlocks.json, Garden 4)
             max 1.05            pay at most 5% over the listed price if the seller relisted (default 1.0 = exact)

How to stop: press END (checked between every click), or \\killjob. Bought items are collected from the auction view.

Menu names below (BIN Auction View / Buy Item Right Now / Confirm Purchase / Confirm / Collect Auction) come from
memory of the Hypixel menus and the wiki's interface mock-up. If a step doesn't match, it stops and writes the screen
to bazaar/ahshop.log.
"""
import json
import os
import random
import re
import sys
import time
import traceback

import minescript as m
from minescript import EventQueue, EventType

import bzauto
import bzgui
from bzauto import STOP_KEY, WORKSPACE, human

# ---------------------------------------------------------------- CONFIG
TAG = "§6[ahshop]§r"
PICKS_FILE = os.path.join(WORKSPACE, ".cache", "ahshop_picks.json")
LOG_FILE = os.path.join(WORKSPACE, "ahshop.log")
DEFAULT_GARDEN = 4
PER_KIND = 2                 # listings shown per slot
MAX_OVER = 1.0               # price guard: pay at most this x the ranked price
OPEN_TIMEOUT = 6.0           # seconds for /viewauction to open
CLICK_WAIT = (0.35, 0.9)     # human pause before each click
BETWEEN_BUYS = (0.6, 1.5)    # pause between two purchases (items are collected after the last one)
VIEW_TITLES = ("Auction View",)                  # "BIN Auction View" (and "Auction View" for bid auctions)
BUY_BUTTON = ("Buy Item Right Now", "Buy Item")
CONFIRM_TITLE = ("Confirm Purchase", "Confirm")
CONFIRM_BUTTON = ("Confirm",)
COLLECT_BUTTON = ("Collect Auction", "Claim")
CHAT_BOUGHT = re.compile(r"You purchased (.+?) for ([\d,]+) coins", re.I)
CHAT_ERRORS = re.compile(r"(auction wasn't found|this auction has ended|couldn't find|not enough coins|cannot afford|"
                         r"error with the auction|already been bought|can't buy your own|grace period|wait)", re.I)
# ----------------------------------------------------------------------


def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def say(msg):
    m.echo(f"{TAG} {msg}")
    log(re.sub(r"§.", "", msg))


class Stop(Exception):
    pass


def fmt(n):
    from bz.fmt import fmt as f
    return f(n)


def parse_coins(text):
    g = re.search(r"([\d,]+(?:\.\d+)?)\s*coins", text.replace(" ", " "), re.I)
    return float(g.group(1).replace(",", "")) if g else None


class Shop:
    def __init__(self, gui, events):
        self.gui, self.events = gui, events
        self.chat = []
        self.log_read = 0.0
        try:                         # Hypixel's chat doesn't reach Minescript's chat listener: tail latest.log
            self.log_pos = os.path.getsize(bzauto.GAME_LOG)
        except (OSError, TypeError, AttributeError):
            self.log_pos = None

    def read_log(self):
        """New [CHAT] lines from the game log (our own [ahshop]/[ahflip] lines skipped)."""
        if self.log_pos is None or time.time() - self.log_read < 0.25:
            return
        self.log_read = time.time()
        try:
            size = os.path.getsize(bzauto.GAME_LOG)
            if size < self.log_pos:              # latest.log was rotated
                self.log_pos = 0
            with open(bzauto.GAME_LOG, "rb") as f:
                f.seek(self.log_pos)
                chunk = f.read()
        except OSError:
            return
        cut = chunk.rfind(b"\n") + 1
        self.log_pos += cut
        for raw in chunk[:cut].decode("utf-8", "replace").splitlines():
            raw = bzgui.clean(raw)
            if "[CHAT] " in raw:
                msg = raw.split("[CHAT] ", 1)[1].strip()
                if not msg.startswith(("[ahshop]", "[ahflip]")):
                    self.chat.append(msg)

    # ---- events / safety
    def pump(self):
        while True:
            try:
                ev = self.events.get(block=False)
            except Exception:
                break
            if ev is None:
                break
            if ev.type == EventType.KEY and getattr(ev, "key", None) == STOP_KEY and getattr(ev, "action", 0) == 1:
                raise Stop()
            if ev.type == EventType.CHAT:
                msg = re.sub(r"§.", "", getattr(ev, "message", "") or "")
                if not msg.startswith("[ahshop]"):
                    self.chat.append(msg)
                bzauto.note_server_chat(msg)     # (a restart warning eaten here must still reach the trader)
            if ev.type == getattr(EventType, "WORLD", "world"):
                bzauto.server_moved(ev)          # (the queue is shared with \bzauto: it rejoins SkyBlock)
        bzauto.check_moved()
        self.read_log()
        if self.gui.key_down(STOP_KEY):
            raise Stop()

    def sleep(self, secs):
        end = time.time() + secs
        while time.time() < end:
            self.pump()
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def wait_screen(self, pred, timeout):
        end = time.time() + timeout
        while time.time() < end:
            self.pump()
            s = self.gui.screen()
            try:
                if pred(s):
                    return s
            except Exception:
                pass
            err = self.chat_error()
            if err:
                return err
            time.sleep(0.1)
        return None

    def chat_error(self):
        for line in self.chat:
            if CHAT_ERRORS.search(line) and not CHAT_BOUGHT.search(line):
                return line
        return None

    def click(self, slot):
        self.sleep(human(*CLICK_WAIT))
        self.gui.click(slot.index)

    def dump(self, s, why):
        log(f"SCREEN ({why}): " + (f"{s.title!r} " + " | ".join(f"{x.index}:{x.name}[{x.sb_id}]:{'/'.join(x.lore[:6])}"
                                                                     for x in s.slots if x.index < 54) if s else "none"))

    # ---- one purchase
    def open_view(self, uuid):
        if self.gui.screen() is not None:        # never mistake the last auction's view for this one
            self.gui.close()
            end = time.time() + 1.5
            while time.time() < end and self.gui.screen() is not None:
                self.sleep(0.05)
        self.chat.clear()
        m.execute(f"/viewauction {uuid}")
        s = self.wait_screen(lambda s: s and s.kind == "container" and any(t in s.title for t in VIEW_TITLES), OPEN_TIMEOUT)
        if isinstance(s, str):
            raise RuntimeError(f"server said: {s}")
        if not s:
            raise RuntimeError(f"/viewauction didn't open an auction view (see {os.path.basename(LOG_FILE)})")
        return s

    def buy(self, pick, max_over, collect=True, ours_if_collectable=True):
        """Buy one listing. collect=False: leave it to collect later (\\ahshop buy collects all at the end).
        ours_if_collectable=False (snipes): a view with a Collect button means someone else bought it first."""
        uuid, want_id, price = pick["uuid"], pick["item_id"], float(pick["price"])
        say(f"buying §f{pick['label']}§r for §e{fmt(price)}§r ...")
        s = self.open_view(uuid)
        item = next((x for x in s.slots if x.index < 54 and x.sb_id == want_id), None)
        if not item:
            self.dump(s, "item missing")
            raise RuntimeError(f"the auction view doesn't show a {want_id}; not buying")
        btn = s.find(*BUY_BUTTON)
        if not btn:
            col = s.find(*COLLECT_BUTTON)
            if col and not ours_if_collectable:
                raise RuntimeError("already sold to someone else")
            if col:
                say("this one is already yours: collecting it")
                self.click(col)
                return True
            self.dump(s, "no buy button")
            raise RuntimeError("no 'Buy Item Right Now' button (sold, or a bid auction?)")
        text = btn.text()
        if re.search(r"afford|not enough coins", text, re.I):
            raise RuntimeError("you can't afford it (purse, not bank: withdraw first)")
        shown = parse_coins(text) or parse_coins(item.text())
        if shown is None:
            self.dump(s, "no price")
            raise RuntimeError("couldn't read the price on the button; not buying")
        if shown > price * max_over + 0.5:
            raise RuntimeError(f"price is now {fmt(shown)}, not {fmt(price)}; not buying (use max 1.05 to allow more)")
        self.click(btn)
        s2 = self.wait_screen(lambda x: x and x.kind == "container" and any(t in x.title for t in CONFIRM_TITLE), OPEN_TIMEOUT)
        if isinstance(s2, str):
            raise RuntimeError(f"server said: {s2}")
        if not s2:
            self.dump(self.gui.screen(), "no confirm")
            raise RuntimeError("the Confirm Purchase menu didn't open")
        ok = next((x for x in s2.slots if x.index < 54 and any(x.name.lower().startswith(c.lower()) for c in CONFIRM_BUTTON)), None)
        if not ok:
            self.dump(s2, "no confirm button")
            raise RuntimeError("no Confirm button")
        cost = parse_coins(ok.text())
        if cost is not None and cost > price * max_over + 0.5:
            raise RuntimeError(f"confirm says {fmt(cost)}, not {fmt(price)}; not buying")
        self.click(ok)
        end = time.time() + 8
        bought = None
        while time.time() < end and not bought:
            self.sleep(0.2)
            bought = next((l for l in self.chat if CHAT_BOUGHT.search(l)), None)
            err = self.chat_error()
            if err and not bought:
                raise RuntimeError(f"server said: {err}")
        if not bought:
            say("§eno purchase message seen; checking the auction")
        else:
            say(f"§a{bought}")
        log(f"BOUGHT {json.dumps(pick)}")
        if collect:
            self.sleep(human(0.8, 1.6))
            self.collect(uuid)
        elif self.gui.screen():
            self.gui.close()
        return True

    def collect(self, uuid, tries=3):
        """Open the auction and click Collect. Right after a purchase the server may not offer it yet (seen: 1 s
        after buying, the view still had no Collect button): look again a couple of times."""
        for attempt in range(tries):
            try:
                s = self.open_view(uuid)
            except RuntimeError as e:
                say(f"§ecouldn't reopen the auction to collect it ({e}); collect it in /ah > View Bids")
                return False
            end = time.time() + 3                  # the button reads "Loading..." for a moment (seen 2026-12-16)
            while time.time() < end and not s.find(*COLLECT_BUTTON) and s.find("Loading..."):
                self.sleep(0.25)
                s = self.gui.screen() or s
            col = s.find(*COLLECT_BUTTON)
            if col or attempt == tries - 1:
                break
            self.gui.close()
            self.sleep(human(1.5, 2.5))
        if not col:
            self.dump(s, "no collect button")
            say("§eno Collect button: it may already be in your inventory, else /ah > View Bids")
            self.gui.close()
            return False
        self.click(col)
        self.sleep(human(0.6, 1.2))
        if self.gui.screen():
            self.gui.close()
        say("§acollected")
        log(f"COLLECTED {uuid}")
        return True


# ---------------------------------------------------------------- commands

def load_picks():
    try:
        with open(PICKS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_picks(d):
    os.makedirs(os.path.dirname(PICKS_FILE), exist_ok=True)
    with open(PICKS_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f)


def opts(args):
    o = {"farming": None, "garden": DEFAULT_GARDEN, "max": MAX_OVER, "all": False}
    rest, i = [], 0
    while i < len(args):
        a = args[i].lower()
        if a in ("farming", "garden", "max") and i + 1 < len(args):
            o[a] = float(args[i + 1]) if a == "max" else int(args[i + 1])
            i += 2
            continue
        if a == "all":
            o["all"] = True
        else:
            rest.append(args[i])
        i += 1
    if o["farming"] is None:
        from bz.unlocks import load_unlocks
        o["farming"] = load_unlocks().have("collection", "Farming") or 0
    return o, rest


def cmd_list(o):
    from bz import ah
    say(f"reading the Auction House (Farming {o['farming']}, Garden {o['garden']}) ...")
    picks = ah.shop(o["farming"], o["garden"], include_unusable=o["all"], per_kind=PER_KIND)
    flat = []
    for kind in ah.ORDER:
        for p in picks.get(kind, []):
            flat.append(p)
            lock = " §c(locked)" if not p.usable else ""
            m.echo(f"§7[{len(flat)}]§r §e{fmt(p.cost)}§r +{p.ff:.0f} FF §7{fmt(p.per_ff)}/FF§r {kind}: §f{p.label()}{lock}")
    if not flat:
        say("nothing found")
    d = load_picks()
    d["list"] = [p.to_json() for p in flat]
    save_picks(d)
    say(f"buy with §f\\ahshop buy <numbers>§r, or get a set with §f\\ahshop plan <budget>")


def cmd_plan(o, rest):
    from bz import ah
    from bz.fmt import parse_amount
    if not rest:
        say("give a budget, e.g. §f\\ahshop plan 10m")
        return
    budget = parse_amount(rest[0])
    say(f"best set for {fmt(budget)} (Farming {o['farming']}, Garden {o['garden']}) ...")
    chosen = ah.plan(ah.shop(o["farming"], o["garden"], per_kind=8), budget)
    for i, p in enumerate(chosen, 1):
        diy = f" §d(then apply {p.diy[2].title()})" if p.diy else ""
        m.echo(f"§7[{i}]§r §e{fmt(p.cost)}§r +{p.ff:.0f} FF {p.kind}: §f{p.auction.name}{diy}")
    tot, ff = sum(p.cost for p in chosen), sum(p.ff for p in chosen)
    say(f"total §e{fmt(tot)}§r for §a+{ff:.0f} FF§r (about +{fmt(ff * ah.COINS_PER_FF_HOUR)}/h). Buy: §f\\ahshop buy plan")
    d = load_picks()
    d["plan"] = [p.to_json() for p in chosen]
    save_picks(d)


def cmd_buy(o, rest):
    d = load_picks()
    if rest and rest[0].lower() == "plan":
        todo = d.get("plan") or []
    else:
        lst = d.get("list") or []
        try:
            todo = [lst[int(x) - 1] for x in rest]
        except (ValueError, IndexError):
            say("numbers from the last §f\\ahshop§r list, e.g. §f\\ahshop buy 2 5")
            return
    if not todo:
        say("nothing to buy: run §f\\ahshop§r or §f\\ahshop plan <budget>§r first")
        return
    age = time.time() - os.path.getmtime(PICKS_FILE)
    if age > 3600:
        say(f"§ethat list is {age / 3600:.1f}h old; listings may be gone. Run \\ahshop again if buys fail.")
    if not bzauto.take_lock():
        say("§c\\bzauto or \\farm is running; stop it first (END)")
        return
    gui = bzgui.Gui()
    bought, failed = [], []
    with EventQueue() as eq:
        eq.register_key_listener()
        eq.register_chat_listener()
        shop = Shop(gui, eq)
        try:
            for i, pick in enumerate(todo):
                try:
                    shop.buy(pick, o["max"], collect=False)
                    bought.append(pick)
                except RuntimeError as e:
                    say(f"§c{pick['label']}: {e}")
                    failed.append(pick)
                    if gui.screen():
                        gui.close()
                if i + 1 < len(todo):
                    shop.sleep(human(*BETWEEN_BUYS))
            if bought:
                say(f"bought {len(bought)}; collecting them now")
            for pick in bought:                    # all purchases first (listings can go), then collect
                shop.collect(pick["uuid"])
                shop.sleep(human(0.5, 1.0))
        except Stop:
            say("stopped (END)")
        except Exception as e:
            log(traceback.format_exc())
            say(f"§cerror: {e} (see ahshop.log)")
        finally:
            try:
                if gui.screen():
                    gui.close()
            except Exception:
                pass
            bzauto.drop_lock()
    spent = sum(float(p["price"]) for p in bought)
    say(f"done: bought {len(bought)} for {fmt(spent)}, {len(failed)} failed")
    diy = [p for p in bought if p.get("diy")]
    if diy:
        say("§dreforge these at the blacksmith: " + ", ".join(f"{p['name']} + {p['diy'].replace('_', ' ').title()}" for p in diy))


def cmd_claim(o):
    d = load_picks()
    uuids, done = [], set()
    try:
        with open(LOG_FILE, encoding="utf-8") as f:
            for line in f:
                if " BOUGHT " in line:
                    uuids.append(json.loads(line.split(" BOUGHT ", 1)[1])["uuid"])
                elif " COLLECTED " in line:
                    done.add(line.split(" COLLECTED ", 1)[1].strip())
    except (OSError, ValueError):
        pass
    if not uuids:
        say("no purchases logged; use /ah > View Bids")
        return
    gui = bzgui.Gui()
    with EventQueue() as eq:
        eq.register_key_listener()
        eq.register_chat_listener()
        shop = Shop(gui, eq)
        try:
            for u in [u for u in uuids if u not in done][-10:]:
                shop.collect(u)
                shop.sleep(human(1.0, 2.0))
        except Stop:
            say("stopped (END)")
        finally:
            if gui.screen():
                gui.close()


def main():
    args = sys.argv[1:]
    try:
        o, rest = opts(args)
    except ValueError:
        say("bad option; see \\help ahshop")
        return
    cmd = rest[0].lower() if rest else "list"
    try:
        if cmd in ("list", "ls"):
            cmd_list(o)
        elif cmd == "plan":
            cmd_plan(o, rest[1:])
        elif cmd == "buy":
            cmd_buy(o, rest[1:])
        elif cmd == "claim":
            cmd_claim(o)
        else:
            say("commands: (list) | all | plan <budget> | buy <n...>|plan | claim")
    except Exception as e:
        log(traceback.format_exc())
        say(f"§cerror: {e} (see ahshop.log)")


if __name__ == "__main__":
    main()
