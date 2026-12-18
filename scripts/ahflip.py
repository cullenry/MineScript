"""\\ahflip: Auction House flipping. Buys BIN listings priced well under what the same item resells for (bazaar/bz/ahflip.py
values them from our sales history and Coflnet), lists them as BIN auctions just under the next listing, and collects
the coins when they sell.

Usage (in-game chat, Booster Cookie on, coins in your purse):
    \\ahflip scan [budget]       verified flips now, numbered (saved for `buy`)
    \\ahflip buy 2 5             buy flips 2 and 5 from the last scan (checked on screen: item id and price)
    \\ahflip sell                list everything it bought that isn't listed yet (BIN, 48 h)
    \\ahflip claim               collect sold auctions (coins) and expired ones (item comes back; `sell` relists)
    \\ahflip status              ledger: bought / listed / sold, realised profit
    \\ahflip run 20m [hours H]   all of it on a loop: claim, relist, scan each API update, buy the best flips
                                with at most 20m tied up. Try scan/buy/sell/claim by hand first.
    \\bzauto run 40m ah 15m      Bazaar flipping, plus AH sniping: a background watcher judges every new listing
                                each AH update; a really good deal (bz/ahflip.py judge_snipe) pulls the trader out
                                of its Bazaar cycle at once to buy it. At most 15m tied up in AH items.

How to stop: END (checked between clicks) or \\killjob. Ledger: bazaar/ah_flips.json. Log: bazaar/ahflip.log (screen dumps
when a menu doesn't match). Menu names for creating an auction (Create Auction / Manage Auctions / Create BIN Auction /
Item Price / Duration / Confirm BIN Auction / Confirm) are from memory: untested.
"""
import json
import os
import random
import re
import sys
import time
import traceback

import minescript as m
from minescript import EventQueue

import ahshop
import bzauto
import bzgui
from bzauto import STOP_KEY, WORKSPACE, human
from ahshop import Stop, parse_coins

# ---------------------------------------------------------------- CONFIG
TAG = "§b[ahflip]§r"
PICKS_FILE = os.path.join(WORKSPACE, ".cache", "ahflip_picks.json")
LOG_FILE = os.path.join(WORKSPACE, "ahflip.log")
LIST_HOURS = 48
MAX_AUCTIONS = 14             # active auction slots (base; ended-but-unclaimed count too)
AUTO_MIN_ROI = 0.10           # run mode: stricter than the scan
AUTO_MIN_PROFIT = 200_000
AUTO_MIN_PER_DAY = 3.0        # run mode: only things that sell at least 3 times a day
AUTO_MAX_BUYS = 2             # per scan
FLOOR_ROI = 0.02              # never list below cost + 2% after fees
RELIST_DROP = 0.97            # an expired item is relisted at 97% of the new target (still >= floor)
FOLLOW_GAP = 0.10             # undercut a competitor listed up to 10% under our target; ignore cheaper one-offs
SWAP_MIN_LISTED_H = 12        # slots full + items waiting: a listing up this long may be cancelled for a better waiting
SWAP_MIN_GAIN = 500_000       # item (swap_slow) when that gains this much after the fee of relisting it later
SWAP_PER_PASS = 1
SWAP_MAX_PER_ITEM = 2         # an item swapped out this often stays listed (reprice / dump age deal with it)
REPRICE_PER_PASS = 2          # stale listings cancelled + relisted per housekeeping pass (bz/ahflip.py AH_STALE_HOURS)
UNMATCHED_CHECK_SECS = 600    # a listing the API never matched to us is looked up in Manage Auctions after this
UNMATCHED_RECHECK_SECS = 1800  # ...and again every 30 min while it's still up there
CYCLE_SECS = (55, 80)
TITLE_AH = ("Auction House",)
TITLE_MANAGE = ("Manage Auctions", "Your Auctions", "Auctions Management")
TITLE_CREATE = ("Create BIN Auction", "Create Auction")
TITLE_CONFIRM = ("Confirm BIN Auction", "Confirm")
BTN_CREATE = ("Create Auction",)
BTN_MANAGE = ("Manage Auctions", "Your Auctions", "Auctions Management")   # (seen: "Auctions Management")
BTN_TO_BIN = ("Switch to BIN",)
BTN_PRICE = ("Item Price", "BIN Price", "Price")
BTN_DURATION = ("Duration",)
BTN_SUBMIT = ("Create BIN Auction",)
BTN_CONFIRM = ("Confirm",)
BTN_CANCEL = ("Cancel Auction",)   # in our own auction's view (from memory: not recorded yet)
DURATION_NAMES = {1: "1 Hour", 6: "6 Hours", 12: "12 Hours", 24: "24 Hours", 48: "2 Days"}
CHAT_LISTED = re.compile(r"BIN Auction started for", re.I)
CHAT_SOLD = re.compile(r"\[Auction\] (.+?) bought (.+?) for ([\d,]+) coins", re.I)
# ----------------------------------------------------------------------

ahshop.LOG_FILE = LOG_FILE      # the shared buyer logs here when run from \ahflip


def log(msg):
    try:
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


def my_uuid():
    try:
        return str(m.player().uuid).replace("-", "").lower()
    except Exception:
        return None


def purse():
    try:
        from bz import trader as T
        return T.parse_purse(bzauto.scoreboard_lines())
    except Exception:
        return None


class Flipper(ahshop.Shop):
    def __init__(self, gui, events):
        super().__init__(gui, events)
        from bz import ah, ahflip
        self.F = ahflip
        self.neu = ah.load_neu_constants()
        self.hist = ahflip.History()
        self.market = ahflip.Market(self.neu)
        self.cofl = ahflip.Cofl()
        self.led = ahflip.Ledger()
        self.me = my_uuid()
        self.last_refresh = 0.0

    # ---- data
    def refresh(self):
        say("§7reading the Auction House ...")
        self.hist.update(self.neu, force=True, me=self.me)
        self.market.refresh()
        self.last_refresh = time.time()
        self.sync_listings()

    def sync_listings(self):
        """Match our live auctions (auctioneer = us) to ledger items by item uuid."""
        if not self.me:
            return
        live = {li.item_uuid: li for li in self.market.cache.values() if li.seller == self.me and li.item_uuid}
        for it in self.led.items:
            li = live.get(it.get("item_uuid"))
            if li and it.get("status") in ("bought", "listed"):
                it["status"], it["listed_auction"], it["listed_price"] = "listed", li.uuid, li.price
        self.led.save()

    def flips(self, budget, auto=False):
        fs = self.F.find_flips(self.market, self.hist, budget, me=self.me, cofl=self.cofl)
        if auto:
            fs = [f for f in fs if f.status == "ok" and f.roi >= AUTO_MIN_ROI and f.profit >= AUTO_MIN_PROFIT
                  and f.per_day >= AUTO_MIN_PER_DAY]
        held = {it.get("key") for it in self.led.open_items()}
        return [f for f in fs if f.listing.key not in held]          # one of each item at a time

    # ---- buying
    def buy_flip(self, pick):
        if self.buy(pick, 1.0, ours_if_collectable=False):
            self.led.items.append({"item_uuid": pick.get("item_uuid", ""), "item_id": pick["item_id"],
                                   "key": pick["key"], "name": pick["name"], "cost": float(pick["price"]),
                                   "target": float(pick["target"]), "bought_at": time.time(), "status": "bought",
                                   "bought_auction": pick["uuid"]})
            self.led.save()
            return True
        return False

    # ---- selling
    def target_for(self, it):
        """The listing price: what it was judged to resell for when bought (cost + the flip's profit + fees).
        If someone now lists the same key a little cheaper (within FOLLOW_GAP), undercut them; a much cheaper one is
        a one-off (it sells first, then ours does), so keep ours. Each expiry drops it RELIST_DROP. Never under the
        floor (cost + FLOOR_ROI after fees)."""
        tgt = float(it.get("target") or 0)
        skip = {it["bought_auction"]} if it.get("bought_auction") else set()   # (still in the market for a minute)
        nxt = self.market.lowest(it["key"], skip, seller_not=self.me) if self.market else None
        if tgt <= 0:
            tgt, *_ = self.F.resale(it["key"], self.market, self.hist, exclude=skip, me=self.me, cofl=self.cofl)
            tgt = tgt or 0
        elif nxt is not None:
            under = nxt.price - max(1.0, nxt.price * self.F.UNDERCUT)
            if tgt * (1 - FOLLOW_GAP) <= under < tgt:
                tgt = under
        if it.get("expired"):
            tgt *= RELIST_DROP ** it["expired"]
            # it didn't sell at the old price: also no more than what it resells for now (the market moved)
            fresh, *_ = self.F.resale(it["key"], self.market, self.hist, exclude=skip, me=self.me, cofl=self.cofl)
            if fresh:
                tgt = min(tgt, fresh)
        return max(round(tgt), round(self.floor_for(it)))

    def floor_for(self, it):
        """Lowest price for it now: cost + FLOOR_ROI, relaxing with age (list_floor). Held AH_DUMP_HOURS: no cost floor
        (a bad buy, e.g. 2026-12-17's Diver's Shirt bought at 1.31m, selling for 0.65m, shouldn't hold a slot
        forever), only a guard against a one-off mislisted cheap one: not under the low end of the key's sales."""
        held_h = (time.time() - it.get("bought_at", time.time())) / 3600
        if held_h >= self.F.AH_DUMP_HOURS:
            _, _, _, p25 = self.hist.stats(it["key"])
            return p25 * self.F.AH_DUMP_SALE_GUARD if p25 else 0.0
        return self.F.list_floor(it["cost"], held_h, self.duration_for(it), FLOOR_ROI)

    def duration_for(self, it):
        _, per_day, _, _ = self.hist.stats(it["key"])
        return self.F.pick_duration(per_day)

    def stale_price(self, it):
        """A listing up AH_STALE_HOURS with someone else's cheaper one still in front of it isn't going to sell: the
        new price is just under that one, never under floor_for (cost + FLOOR_ROI relaxing with age; none past
        AH_DUMP_HOURS). None = leave it (not stale, nothing cheaper, or the floor keeps it within AH_REPRICE_MIN_DROP)."""
        now = time.time()
        if it.get("status") != "listed" or not self.market:
            return None
        if now - it.get("listed_at", now) < self.F.AH_STALE_HOURS * 3600:
            return None
        listed = float(it.get("listed_price") or 0)
        skip = {x for x in (it.get("listed_auction"), it.get("bought_auction")) if x}
        nxt = self.market.lowest(it["key"], skip, seller_not=self.me)
        if nxt is None or nxt.price >= listed:
            return None
        new = nxt.price - max(1.0, nxt.price * self.F.UNDERCUT)
        floor = self.floor_for(it)
        new = max(round(new), round(floor))
        if new > listed * (1 - self.F.AH_REPRICE_MIN_DROP):
            return None
        return new

    def cancel_auction(self, it):
        """Manage Auctions -> our auction -> Cancel Auction (-> Confirm, if asked). True once the item is back in the
        inventory. The cancel menu names are from memory, not recorded: a mismatch is dumped to ahflip.log."""
        s = self.open_manage()
        sl = self.manage_slot(s, it)
        if sl is None or self.auction_done(sl):
            self.gui.close()
            return False                             # gone, or sold/expired: claim_all deals with it
        title = s.title
        self.click(sl)
        v = self.wait_screen(lambda x: x is not None and x.kind == "container" and x.title != title,
                             ahshop.OPEN_TIMEOUT)
        if not v or isinstance(v, str):
            self.dump(self.gui.screen(), "auction view didn't open")
            raise RuntimeError("our auction's view didn't open")
        b = v.find(*BTN_CANCEL)
        if not b:
            self.dump(v, "no cancel button")
            raise RuntimeError("no 'Cancel Auction' button (someone just bought it?)")
        self.click(b)
        end = time.time() + 6
        while time.time() < end and not self.find_held(it):
            cur = self.gui.screen()
            ok = cur.find(*BTN_CONFIRM) if cur is not None and cur.kind == "container" and cur.title != v.title else None
            if ok and not ok.name.lower().startswith("cancel"):
                self.click(ok)
            self.sleep(0.3)
        if self.gui.screen():
            self.gui.close()
        if not self.find_held(it):
            self.dump(self.gui.screen(), "cancelled item not back")
            raise RuntimeError("cancelled, but the item isn't back in the inventory")
        return True

    def reprice_stale(self, most=REPRICE_PER_PASS):
        """Cancel and relist stale listings (stale_price) at the price that sells. Items keep buying either way:
        what doesn't fit in an auction slot waits in the inventory."""
        todo = [(it, p) for it in self.led.items if it.get("reprice_fails", 0) < 3
                for p in [self.stale_price(it)] if p is not None]
        todo.sort(key=lambda x: x[1] / max(1.0, x[0].get("listed_price", 1)))    # the furthest off first
        n = 0
        for it, price in todo[:most]:
            if len(self.gui.inventory()) >= 36:
                say("§einventory full: can't take a stale auction back to reprice it")
                break
            old = it.get("listed_price", 0)
            log(f"STALE {it['name']} listed {old} for {(time.time() - it['listed_at']) / 3600:.1f} h; relisting at {price}")
            try:
                if not self.cancel_auction(it):
                    continue
            except RuntimeError as e:
                it["reprice_fails"] = it.get("reprice_fails", 0) + 1
                say(f"§e{it['name']}: couldn't cancel to reprice ({e})")
                if self.gui.screen():
                    self.gui.close()
                continue
            it.setdefault("first_target", it.get("target"))
            it.update(status="bought", target=float(price), listed_auction="", repriced=it.get("repriced", 0) + 1)
            self.led.save()
            say(f"§e{it['name']}: {fmt(old)} wasn't selling (cheaper ones in front); relisting at {fmt(price)}")
            self.sleep(human(1.5, 3.0))
            try:
                self.list_item(it, price, self.duration_for(it))
                n += 1
            except RuntimeError as e:                # still held: sell_all lists it at its new target
                say(f"§c{it['name']}: {e}")
                if self.gui.screen():
                    self.gui.close()
            self.sleep(human(1.5, 3.0))
        return n

    def slot_rate(self, it, price=None, listed_h=0.0):
        """-> (expected profit per day it holds an auction slot, expected days to sell). Profit = what it nets at price
        (default target_for) after that listing's fees and the tax, minus cost. Days = 1 / sales a day (3 if unknown),
        and at least as long again as it's already been up without selling."""
        hours = self.duration_for(it)
        if price is None:
            price = self.target_for(it)
        _, per_day, _, _ = self.hist.stats(it["key"])
        days = max(1 / per_day if per_day > 0 else 3.0, listed_h / 24)
        return (self.F.net(price, hours) - it["cost"]) / (days + 0.25), days

    def swap_plan(self):
        """(slow listing, waiting item, gain) worth swapping, or None. Only while every auction slot is in use and
        bought items wait. Gain = what the waiting item makes in its slot time - what the slow listing would make
        in that time - the listing fee the slow one pays again when it's relisted (the fee it paid is gone either way)."""
        listed = [it for it in self.led.items if it.get("status") == "listed"]
        waiting = [it for it in self.led.items if it.get("status") == "bought"]
        if len(listed) < MAX_AUCTIONS or not waiting:
            return None
        now = time.time()
        best = None
        for b in waiting:
            if not self.find_held(b):
                continue
            rb, db = self.slot_rate(b)
            if best is None or rb > best[1]:
                best = (b, rb, db)
        if best is None or best[1] <= 0:
            return None
        b, rb, db = best
        profit_b = rb * (db + 0.25)
        plan = None
        for a in listed:
            up_h = (now - a.get("listed_at", now)) / 3600
            if up_h < SWAP_MIN_LISTED_H or a.get("swapped_out", 0) >= SWAP_MAX_PER_ITEM:
                continue
            price = float(a.get("listed_price") or a.get("target") or 0)
            ra, _ = self.slot_rate(a, price, up_h)
            fee = self.F.listing_fee(price, self.duration_for(a))
            gain = profit_b - max(0.0, ra) * (db + 0.25) - fee
            if gain >= SWAP_MIN_GAIN and (plan is None or gain > plan[2]):
                plan = (a, b, gain)
        return plan

    def swap_slow(self, most=SWAP_PER_PASS):
        """Cancel the slowest listing for a clearly better waiting item (swap_plan) and list that one in its place."""
        n = 0
        while n < most:
            plan = self.swap_plan()
            if plan is None or len(self.gui.inventory()) >= 36:
                break
            a, b, gain = plan
            up_h = (time.time() - a["listed_at"]) / 3600
            log(f"SWAP out {a['name']} (listed {fmt(a.get('listed_price', 0))} for {up_h:.1f} h) for {b['name']}: "
                f"+{fmt(gain)} after the relist fee")
            try:
                if not self.cancel_auction(a):
                    break                                # sold or expired meanwhile: claim_all frees the slot
            except RuntimeError as e:
                a["swapped_out"] = a.get("swapped_out", 0) + 1   # (don't keep trying this one)
                say(f"§e{a['name']}: couldn't cancel to swap ({e})")
                if self.gui.screen():
                    self.gui.close()
                break
            a.update(status="bought", target=float(a.get("listed_price") or a.get("target") or 0), listed_auction="",
                     swapped_out=a.get("swapped_out", 0) + 1)
            self.led.save()
            say(f"§e{a['name']} wasn't selling: swapped out for {b['name']} (+{fmt(gain)} expected after fees)")
            self.sleep(human(1.5, 3.0))
            try:
                self.list_item(b, self.target_for(b), self.duration_for(b))
                n += 1
            except RuntimeError as e:                    # sell_all tries again (best first)
                say(f"§c{b['name']}: {e}")
                if self.gui.screen():
                    self.gui.close()
                break
            self.sleep(human(1.5, 3.0))
        return n

    def find_held(self, it):
        for sl in self.gui.inventory():
            if it.get("item_uuid") and sl.uuid == it["item_uuid"]:
                return sl
        # without a uuid (only stackable things have none) match by id, but never an item that has its own uuid: that's
        # one of yours (your Terminator always has one), never something the flipper bought
        for sl in self.gui.inventory():
            if not it.get("item_uuid") and not sl.uuid and sl.sb_id == it["item_id"]:
                return sl
        return None

    def wait_title(self, names, timeout=None):
        return self.wait_screen(lambda s: s is not None and s.kind == "container" and any(n in s.title for n in names),
                                timeout or ahshop.OPEN_TIMEOUT)

    def open_create(self):
        self.chat.clear()
        m.execute("/ah")
        s = self.wait_title(TITLE_AH)
        if not s or isinstance(s, str):
            raise RuntimeError(f"/ah didn't open ({s})")
        b = s.find(*BTN_CREATE) or s.find(*BTN_MANAGE)
        if not b:
            self.dump(s, "no create/manage")
            raise RuntimeError("no Create Auction / Manage Auctions button")
        end = time.time() + 3                        # its lore says "Loading..." for a moment after the menu opens
        while time.time() < end and "loading" in b.text().lower():
            self.sleep(0.25)
            cur = self.gui.screen()
            b = (cur.find(*BTN_CREATE) or cur.find(*BTN_MANAGE) or b) if cur else b
        ah_title = s.title                           # e.g. "Co-op Auction House"
        self.click(b)
        s = self.wait_screen(lambda x: x is not None and x.kind == "container" and x.title != ah_title,
                             ahshop.OPEN_TIMEOUT)
        if s and not isinstance(s, str) and not any(t in s.title for t in TITLE_CREATE):
            b = s.find(*BTN_CREATE)                  # a management menu: its Create Auction button
            if not b:
                self.dump(s, "manage without create")
                raise RuntimeError("Manage Auctions has no Create Auction button (all slots used?)")
            self.click(b)
            s = self.wait_title(TITLE_CREATE)
        if not s or isinstance(s, str) or not any(t in s.title for t in TITLE_CREATE):
            self.dump(self.gui.screen(), "no create menu")
            raise RuntimeError("the Create Auction menu didn't open")
        if "BIN" not in s.title:
            b = s.find(*BTN_TO_BIN)
            if not b:
                self.dump(s, "no switch to BIN")
                raise RuntimeError("no 'Switch to BIN' button")
            self.click(b)
            s = self.wait_title(("Create BIN Auction",))
            if not s or isinstance(s, str):
                raise RuntimeError("couldn't switch to a BIN auction")
        return s

    def in_auction_slot(self, s, it):
        """The create menu already holds this item (a listing that stopped half way leaves it there)."""
        return any(sl.index < s.size and (it.get("item_uuid") and sl.uuid == it["item_uuid"] or sl.sb_id == it["item_id"])
                   for sl in s.slots)

    def list_item(self, it, price, hours=LIST_HOURS):
        held = self.find_held(it)
        s = self.open_create()
        if not self.in_auction_slot(s, it):
            if not held:
                self.gui.close()
                raise RuntimeError("not in your inventory")
            self.sleep(human(*ahshop.CLICK_WAIT))
            self.gui.click(s.inv_slot(held.index))
            s = self.wait_screen(lambda x: x is not None and x.kind == "container" and self.in_auction_slot(x, it), 3)
            if not s or isinstance(s, str):
                self.dump(self.gui.screen(), "item not placed")
                raise RuntimeError("the item didn't go into the auction slot")
        pb = s.find(*BTN_PRICE)
        if not pb:
            self.dump(s, "no price button")
            raise RuntimeError("no Item Price button")
        self.click(pb)
        if not self.wait_screen(lambda x: x is not None and x.kind == "sign", 3):
            self.dump(self.gui.screen(), "no price sign")
            raise RuntimeError("the price sign didn't open")
        self.sleep(human(0.4, 0.9))
        self.gui.fill_sign(str(int(price)))
        s = self.wait_title(("Create BIN Auction",))
        if not s or isinstance(s, str):
            raise RuntimeError("didn't come back to the auction menu after the price")
        pb = s.find(*BTN_PRICE)
        shown = parse_coins(pb.text()) if pb else None
        if shown is None or abs(shown - price) > 1:
            self.dump(s, "price mismatch")
            raise RuntimeError(f"the menu shows {shown}, not {int(price)}")
        db = s.find(*BTN_DURATION)
        want = DURATION_NAMES[hours]
        if db and want.lower() not in db.text().lower():
            self.click(db)
            ds = self.wait_screen(lambda x: x is not None and x.kind == "container" and x.find(want), 3)
            if ds and not isinstance(ds, str):
                self.click(ds.find(want))
                s = self.wait_title(("Create BIN Auction",))
            else:
                log(f"duration menu without {want!r}; keeping the default")
                s = self.gui.screen()
        sub = next((x for x in s.slots if x.index < s.size and any(x.name.lower().startswith(b.lower()) for b in BTN_SUBMIT)), None)
        if not sub:
            self.dump(s, "no submit")
            raise RuntimeError("no Create BIN Auction button")
        self.click(sub)
        cs = self.wait_title(TITLE_CONFIRM)
        if not cs or isinstance(cs, str):
            raise RuntimeError("the confirm menu didn't open")
        ok = next((x for x in cs.slots if x.index < cs.size and any(x.name.lower().startswith(c.lower()) for c in BTN_CONFIRM)), None)
        if not ok:
            self.dump(cs, "no confirm")
            raise RuntimeError("no Confirm button")
        self.click(ok)
        end = time.time() + 6
        while time.time() < end and not any(CHAT_LISTED.search(l) for l in self.chat):
            self.sleep(0.2)
        if self.gui.screen():
            self.gui.close()
        if self.find_held(it):
            raise RuntimeError("the item is still in your inventory: not listed")
        it.update(status="listed", listed_price=float(price), listed_at=time.time(), listed_auction="",
                  listed_hours=hours, stale_said=False)
        self.led.save()
        say(f"§alisted {it['name']} at {fmt(price)}")
        return True

    def collect_missing(self):
        """Bought items that never reached the inventory (the collect after buying failed): collect them now."""
        n = 0
        for it in self.led.items:
            if it.get("status") != "bought" or not it.get("bought_auction") or it.get("collect_tries", 0) >= 5:
                continue
            if self.find_held(it):
                continue
            it["collect_tries"] = it.get("collect_tries", 0) + 1
            if self.collect(it["bought_auction"], tries=1):
                n += 1
            self.sleep(human(0.8, 1.5))
        if n:
            self.led.save()
        return n

    def sell_all(self):
        self.collect_missing()
        todo = [it for it in self.led.items if it.get("status") == "bought"]
        if len(todo) > 1:                                # a free slot goes to the best profit per day first
            todo.sort(key=lambda it: -self.slot_rate(it)[0])
        listed = sum(1 for it in self.led.items if it.get("status") == "listed")
        n = 0
        for it in todo:
            if listed >= MAX_AUCTIONS:
                say("§eall auction slots are in use")
                break
            price = self.target_for(it)
            hours = self.duration_for(it)
            try:
                self.list_item(it, price, hours)
                listed += 1
                n += 1
            except RuntimeError as e:
                say(f"§c{it['name']}: {e}")
                if self.gui.screen():
                    self.gui.close()
            self.sleep(human(1.5, 3.5))
        return n

    # ---- claiming
    def open_manage(self):
        """/ah -> Manage Auctions. None when nothing is listed (the button is Create Auction then)."""
        self.chat.clear()
        m.execute("/ah")
        s = self.wait_title(TITLE_AH)
        if not s or isinstance(s, str):
            raise RuntimeError(f"/ah didn't open ({s})")
        b = s.find(*BTN_MANAGE) or s.find(*BTN_CREATE)
        end = time.time() + 3                        # its lore says "Loading..." for a moment after the menu opens
        while b and time.time() < end and "loading" in b.text().lower():
            self.sleep(0.25)
            cur = self.gui.screen()
            b = (cur.find(*BTN_MANAGE) or cur.find(*BTN_CREATE) or b) if cur else b
        if not b:
            self.dump(s, "no manage button")
            raise RuntimeError("no Manage Auctions button")
        if not any(n.lower() in b.name.lower() for n in BTN_MANAGE):
            self.gui.close()
            return None                              # nothing listed
        ah_title = s.title
        self.click(b)
        s = self.wait_screen(lambda x: x is not None and x.kind == "container" and x.title != ah_title,
                             ahshop.OPEN_TIMEOUT)
        if not s or isinstance(s, str) or not any(t in s.title for t in TITLE_MANAGE):
            self.dump(self.gui.screen(), "manage didn't open")
            raise RuntimeError("Manage Auctions didn't open")
        return s

    @staticmethod
    def manage_slot(s, it):
        """The ledger item's auction in the Manage Auctions menu: by uuid, else by SkyBlock id + name."""
        if s is None:
            return None
        for sl in s.slots:
            if it.get("item_uuid") and sl.uuid == it["item_uuid"]:
                return sl
        name = re.sub(r"[^a-z0-9 ]", "", it.get("name", "").lower()).strip()
        for sl in s.slots:
            if sl.sb_id == it.get("item_id") and name and name in re.sub(r"[^a-z0-9 ]", "", sl.name.lower()):
                return sl
        return None

    @staticmethod
    def auction_done(sl):
        t = sl.text().lower()
        return any(w in t for w in ("status: sold", "status: expired", "sold!", "expired!", "status: ended"))

    def claim_all(self, sold_names=()):
        """Listed ledger items that are no longer live on the AH: claim them all at once with Manage Auctions ->
        "Claim Your Listings Only" (only your own listings, not a co-op partner's), which also frees the AH slots.
        After it: an item back in the inventory expired (relist it); otherwise it sold. One that's gone from the
        menu without us claiming it (claimed elsewhere, e.g. by hand) counts as sold too."""
        live = {li.uuid for li in self.market.cache.values() if li.seller == self.me}
        now = time.time()
        todo = []
        for it in self.led.items:
            if it.get("status") != "listed":
                continue
            sold = self.hist.mine.get(it.get("item_uuid") or "-")
            if sold and not it.get("listed_auction"):
                it["listed_auction"] = sold[0]           # sold before the API ever showed the listing
            au = it.get("listed_auction")
            if au and au not in live:
                todo.append(it)
            elif (not au and now - it.get("listed_at", now) > UNMATCHED_CHECK_SECS
                  and now - it.get("menu_checked", 0) > UNMATCHED_RECHECK_SECS):
                it["menu_checked"] = now
                # the API never matched it to us (no item uuid, e.g. a minion skin; seen 2026-12-17 with two such
                # "listings" gone from Manage Auctions but held as listed for a day, blocking 2 of the 14 slots):
                # the menu says whether it's still up
                todo.append(it)
        forced = []                                  # chat said it sold, but the API (a minute or more behind) still
        if sold_names:                               # shows it: the menu decides (stars aren't in the name: may be 2)
            for it in self.led.items:
                if it.get("status") == "listed" and it not in todo and norm_name(it.get("name")) in sold_names:
                    todo.append(it)
                    forced.append(it)
        if not todo:
            return 0
        try:
            s = self.open_manage()
        except RuntimeError as e:
            say(f"§ecouldn't open Manage Auctions to claim: {e}")
            return 0
        settle, claimable = [], []
        for it in todo:
            sl = self.manage_slot(s, it)
            if sl is None:
                if it not in forced:                 # (forced and not found: leave it to the API)
                    settle.append(it)                # not in the menu: already claimed
            elif self.auction_done(sl):
                claimable.append(it)
            # else: still running (the API is a minute behind): next time
        if claimable:
            b = s.find("Claim Your Listings Only")
            if b:
                self.click(b)
                self.sleep(human(0.8, 1.4))
                settle += claimable
                log(f"CLAIMED {[it['name'] for it in claimable]}")
            else:
                # (the claim buttons only show sometimes: 3 times on 2026-12-16 they were missing with one sold item)
                log("no 'Claim Your Listings Only' button; collecting each auction instead")
        if self.gui.screen():
            self.gui.close()
        if claimable and not any(it in settle for it in claimable):
            for it in claimable:                     # fallback: open each auction and collect
                if self.collect(it["listed_auction"]):
                    settle.append(it)
                self.sleep(human(0.8, 1.5))
        n = 0
        for it in settle:
            sold = self.hist.mine.get(it.get("item_uuid") or "-")
            if self.find_held(it):                   # it came back: expired
                it["status"] = "bought"
                it["expired"] = it.get("expired", 0) + 1
                say(f"§e{it['name']} didn't sell; it will be relisted")
            else:
                it["status"] = "sold"
                it["sold_price"] = float(sold[1]) if sold else it.get("listed_price", 0)
                it["sold_at"] = time.time()
                gain = self.F.net(it["sold_price"]) - it["cost"]
                self.led.realised += gain
                say(f"§asold {it['name']} for {fmt(it['sold_price'])} ({'+' if gain >= 0 else ''}{fmt(gain)})")
                n += 1
        self.led.save()
        return n


# ---------------------------------------------------------------- commands

# ---------------------------------------------------------------- snipes inside \bzauto
# What counts as a deal: bz/ahflip.py judge_snipe (SNIPE_* there). Here: how fast and how much.
SNIPE_EVERY_SECS = (150, 240)  # housekeeping between Bazaar cycles: collect sold auctions, list what it bought
SNIPE_MAX_BUYS = 2            # per interrupt (best first)
SNIPE_STALE_SECS = 90         # a deal found longer ago than this is gone: skip it
SNIPE_CLICK_WAIT = (0.12, 0.28)   # quicker clicks while sniping (someone else is trying for the same listing)
SNIPE_MAX_WAITING = 6         # auction slots full: only super deals (bz/ahflip.py snipe_super), and none at all while
                              # this many bought items wait unlisted (coins tied up not selling, inventory filling)
SALE_CLAIM_DELAY = (4, 12)    # "[Auction] X bought Y" in chat: claim it this many seconds later (like a person would)
SALE_RE = re.compile(r"^\[Auction\] (?:\[[^\]]+\] )?\S+ bought (.+?) for ([\d,]+) coins")
SNIPE_MIN_FREE_SLOTS = 8      # ...or while fewer inventory slots than this are free (the Bazaar needs the room)


def norm_name(name):
    """Item name for matching chat to the ledger: letters, digits and single spaces (no stars, icons or colours)."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", (name or "").lower())).strip()


class Sniper:
    """AH sniping alongside \\bzauto. A background SnipeFeed watches every AH update and queues really good deals;
    bzauto leaves its cycle at the next safe point (hot()) and calls snipe_now(), which buys them at once and lists
    them. step() (between cycles) collects sold auctions and lists anything still held. Any error turns sniping off
    for the run; the Bazaar trading carries on."""

    def __init__(self, gui, events, cap, feed=None):
        self.fl = Flipper(gui, events)
        self.cap = cap
        self.purse = purse()
        self.feed = feed or self.fl.F.SnipeFeed(self.fl.neu, hist=self.fl.hist, me=self.fl.me, budget=self.budget,
                                                     strict=lambda: self.strict)
        self.fl.market = self.feed.market          # one market, kept fresh by the feed
        self.fl.cofl = self.feed.cofl
        if not self.feed.is_alive() and feed is None:
            self.feed.start()
        self.next_at = time.time() + random.uniform(60, 120)
        self.off = False
        self.handling = False
        self.sniped = 0
        self.reserved = 0.0                         # AH cap coins bzauto has in Bazaar->AH craft ingredients
        self.paused = None                          # why sniping is paused (backlog / full inventory), or None
        self.strict = False                         # auction slots full: super deals only
        self.sales, self.sale_at = set(), 0.0       # names chat said sold, not yet claimed; when to claim them
        self.update_pause()

    def update_pause(self):
        """Main thread only (reads the inventory). The feed thread just reads self.paused / self.strict."""
        waiting = sum(1 for it in self.fl.led.items if it.get("status") == "bought")
        listed = sum(1 for it in self.fl.led.items if it.get("status") == "listed")
        try:
            free = 36 - len(self.fl.gui.inventory())
        except Exception:
            free = None
        why = None
        if waiting >= SNIPE_MAX_WAITING:
            why = f"{waiting} bought items waiting for an auction slot"
        elif free is not None and free < SNIPE_MIN_FREE_SLOTS:
            why = f"only {free} inventory slots free"
        strict = listed + waiting >= MAX_AUCTIONS
        if why and not self.paused:
            say(f"§eAH snipes paused: {why} (selling those first; Bazaar trading carries on)")
        elif not why and (self.paused or strict != self.strict):
            say("§eAH snipes: auction slots full, super deals only" if strict else "§aAH snipes: normal")
        self.paused, self.strict = why, strict

    def budget(self):
        """Most a snipe may cost now (read by the feed thread: uses the purse read in the main thread)."""
        if self.paused:
            return 0.0
        room = self.cap - self.fl.led.tied_up() - self.reserved
        return max(0.0, min(room, self.purse) if self.purse is not None else room)

    def on_auction_chat(self, text):
        """bzauto passes "[Auction] ..." chat here. A sale: claim it at the next safe point, a few seconds from now."""
        mt = SALE_RE.match(text or "")
        if not mt:
            return
        name = norm_name(mt.group(1))
        if name and name not in self.sales:
            log(f"SALE (chat) {mt.group(1).strip()} for {mt.group(2)}")
            self.sales.add(name)
            if not self.sale_at:
                self.sale_at = time.time() + random.uniform(*SALE_CLAIM_DELAY)

    def sale_due(self):
        return bool(self.sales) and time.time() >= self.sale_at

    def hot(self):
        return not self.off and not self.handling and (not self.feed.deals.empty() or self.sale_due())

    def due(self):
        return not self.off and time.time() >= self.next_at

    def close(self):
        self.feed.stop()

    def _guard(self, what, fn):
        try:
            return fn()
        except Stop:
            raise bzauto.Stop()
        except bzauto.Stop:
            raise
        except Exception as e:
            log(traceback.format_exc())
            say(f"§cAH snipes off for this run ({what}: {e}; see ahflip.log). Bazaar trading carries on.")
            self.off = True
            self.feed.stop()
            try:
                if self.fl.gui.screen():
                    self.fl.gui.close()
            except Exception:
                pass
        finally:
            self.fl.led.save()

    def step(self):
        """Housekeeping between Bazaar cycles."""
        self.next_at = time.time() + random.uniform(*SNIPE_EVERY_SECS)

        def go():
            self.purse = purse()
            if not self.feed.primed:
                return                              # (the market isn't read yet: can't tell what's sold)
            self.fl.sync_listings()
            self.fl.claim_all()
            self.fl.reprice_stale()
            self.fl.sell_all()
            self.fl.swap_slow()
            self.update_pause()
            log(f"snipe housekeeping: tied up {fmt(self.fl.led.tied_up())}, realised {fmt(self.fl.led.realised)}, "
                f"{self.feed.updates} AH updates read, sniped {self.sniped}"
                f"{f'; paused: {self.paused}' if self.paused else '; slots full: super deals only' if self.strict else ''}")
        self._guard("housekeeping", go)

    def snipe_now(self):
        """Buy the waiting deals, best (profit per day held) first."""
        self.handling = True
        old = ahshop.CLICK_WAIT
        ahshop.CLICK_WAIT = SNIPE_CLICK_WAIT

        def go():
            if self.sale_due():                      # chat said something sold: claim it, list the next in its slot
                names, self.sales, self.sale_at = self.sales, set(), 0.0
                self.fl.claim_all(names)
                self.fl.sell_all()
                self.update_pause()
            deals = []
            while not self.feed.deals.empty():
                deals.append(self.feed.deals.get_nowait())
            deals.sort(key=lambda d: -self.fl.F.snipe_rate(d[1]))
            held = {it.get("key") for it in self.fl.led.open_items()}
            bought = 0
            for found, f in deals:
                li = f.listing
                if bought >= SNIPE_MAX_BUYS:
                    break
                if time.time() - found > SNIPE_STALE_SECS:
                    log(f"snipe skipped (stale, {time.time() - found:.0f}s): {li.name} {fmt(li.price)}")
                    continue
                if li.key in held or li.price > self.budget():
                    continue
                if self.strict and not self.fl.F.snipe_super(f):
                    log(f"snipe skipped (auction slots full, not a super deal): {li.name} {fmt(li.price)}")
                    continue
                say(f"§b§lSNIPE§r {li.name} for §e{fmt(li.price)}§r → ~{fmt(f.target)} "
                    f"(+{fmt(f.profit)}, {f.roi * 100:.0f}%, sells {f.per_day:.1f}/day)")
                log(f"SNIPE {json.dumps(f.to_json())} found {time.time() - found:.1f}s ago")
                try:
                    if self.fl.buy_flip(f.to_json()):
                        bought += 1
                        self.sniped += 1
                        held.add(li.key)
                        if self.purse is not None:
                            self.purse -= li.price
                except RuntimeError as e:
                    say(f"§7missed {li.name}: {e}")
                    if self.fl.gui.screen():
                        self.fl.gui.close()
            if bought:
                self.purse = purse()
                ahshop.CLICK_WAIT = old
                self.fl.sell_all()
            self.update_pause()
        try:
            self._guard("snipe", go)
        finally:
            ahshop.CLICK_WAIT = old
            self.handling = False


def save_picks(lst):
    os.makedirs(os.path.dirname(PICKS_FILE), exist_ok=True)
    with open(PICKS_FILE, "w", encoding="utf-8") as f:
        json.dump(lst, f)


def load_picks():
    try:
        with open(PICKS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def show(fs, top=12):
    out = []
    for i, f in enumerate(fs[:top], 1):
        li = f.listing
        m.echo(f"§7[{i}]§r §e{fmt(li.price)}§r → {fmt(f.target)} §a+{fmt(f.profit)}§r ({f.roi * 100:.0f}%, "
               f"~{f.per_day:.0f}/day) §f{li.name}")
        out.append(f.to_json())
    if not out:
        say("no verified flips right now")
    save_picks(out)
    return out


def session(fn):
    """Run fn(flipper) with the lock, the event queue and cleanup."""
    if not bzauto.take_lock():
        say("§c\\bzauto, \\farm or another trader is running; stop it first (END)")
        return
    gui = bzgui.Gui()
    with EventQueue() as eq:
        eq.register_key_listener()
        eq.register_chat_listener()
        fl = None
        try:
            fl = Flipper(gui, eq)
            fn(fl)
        except Stop:
            say("stopped (END)")
        except Exception as e:
            log(traceback.format_exc())
            say(f"§cerror: {e} (see ahflip.log)")
        finally:
            try:
                if gui.screen():
                    gui.close()
            except Exception:
                pass
            if fl is not None:
                fl.led.save()
            bzauto.drop_lock()


def cmd_scan(args):
    from bz.fmt import parse_amount
    budget = parse_amount(args[0]) if args else float("inf")

    def go(fl):
        fl.refresh()
        show(fl.flips(budget))
        say(f"buy with §f\\ahflip buy <numbers>")
    session(go)


def cmd_buy(args):
    picks = load_picks()
    try:
        todo = [picks[int(x) - 1] for x in args]
    except (ValueError, IndexError):
        say("numbers from the last §f\\ahflip scan")
        return
    if not todo:
        say("nothing to buy: §f\\ahflip scan§r first")
        return

    def go(fl):
        for p in todo:
            try:
                fl.buy_flip(p)
            except RuntimeError as e:
                say(f"§c{p['name']}: {e}")
                if fl.gui.screen():
                    fl.gui.close()
            fl.sleep(human(2.0, 4.0))
        say("now §f\\ahflip sell§r lists them")
    session(go)


def cmd_sell(args):
    def go(fl):
        fl.refresh()
        say(f"listed {fl.sell_all()}")
    session(go)


def cmd_claim(args):
    def go(fl):
        fl.refresh()
        say(f"collected {fl.claim_all()} sales")
    session(go)


def cmd_status(args):
    from bz import ahflip
    led = ahflip.Ledger()
    say(f"realised §a{fmt(led.realised)}§r, tied up {fmt(led.tied_up())}")
    for it in led.items[-12:]:
        extra = f" sold {fmt(it['sold_price'])}" if it.get("sold_price") else (
            f" at {fmt(it['listed_price'])}" if it.get("listed_price") and it["status"] == "listed" else "")
        m.echo(f"§7{it['status']:7}§r {fmt(it['cost'])} → {fmt(it.get('target', 0))}{extra} §f{it['name']}")


def cmd_run(args):
    from bz.fmt import parse_amount
    if not args:
        say("give a cap: §f\\ahflip run 20m§r (most coins tied up in flips at once)")
        return
    cap = parse_amount(args[0])
    hours = float(args[args.index("hours") + 1]) if "hours" in args else None

    def go(fl):
        stop_at = time.time() + hours * 3600 if hours else None
        say(f"flipping with at most {fmt(cap)} tied up{f' for {hours:g} h' if hours else ''}. END stops.")
        while stop_at is None or time.time() < stop_at:
            fl.refresh()
            fl.claim_all()
            fl.sell_all()
            room = cap - fl.led.tied_up()
            p = purse()
            budget = min(room, p) if p is not None else room
            slots = MAX_AUCTIONS - sum(1 for it in fl.led.items if it.get("status") in ("bought", "listed"))
            bought = 0
            if budget > 0 and slots > 0:
                for f in fl.flips(budget, auto=True)[:min(AUTO_MAX_BUYS, slots)]:
                    if f.listing.price > budget:
                        continue
                    pick = f.to_json()
                    try:
                        if fl.buy_flip(pick):
                            bought += 1
                            budget -= f.listing.price
                    except RuntimeError as e:
                        say(f"§7missed {f.listing.name}: {e}")
                        if fl.gui.screen():
                            fl.gui.close()
                    fl.sleep(human(1.0, 2.5))
            if bought:
                fl.sell_all()
            say(f"§7tied up {fmt(fl.led.tied_up())}, realised {fmt(fl.led.realised)}")
            fl.sleep(human(*CYCLE_SECS))
        say("time's up")
    session(go)


def main():
    args = sys.argv[1:]
    cmd = args[0].lower() if args else "status"
    rest = args[1:]
    fn = {"scan": cmd_scan, "buy": cmd_buy, "sell": cmd_sell, "claim": cmd_claim, "status": cmd_status,
          "run": cmd_run}.get(cmd)
    if not fn:
        say("commands: scan [budget] | buy <n...> | sell | claim | status | run <cap> [hours H]")
        return
    try:
        fn(rest)
    except Exception as e:
        log(traceback.format_exc())
        say(f"§cerror: {e} (see ahflip.log)")


if __name__ == "__main__":
    main()
