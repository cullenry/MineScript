"""Auction House flipping: find Buy It Now listings priced well under what the same item resells for, net of the AH
fees. Read-only here. The in-game buyer and seller is scripts/ahflip.py.

    python -m bz.ahflip collect            keep a sales history (polls auctions_ended every minute; leave it running)
    python -m bz.ahflip scan --budget 50m  flips right now
    python -m bz.ahflip item PET_MOOSHROOM_COW;4;90-99
    python -m bz.ahflip status             the flip ledger (what \\ahflip bought, listed, sold)
    python -m bz.ahflip snipes             really good deals as they're listed (what \\bzauto ... ah snipes)

How a listing is valued (2026-12-16):
- Items are grouped by a key: SkyBlock id, plus stars and recombobulator; pets by type, rarity, level band, held item
  and candy; enchanted books by their single enchantment. Listings with extras we can't price (gemstones, attributes,
  skins, dyes, Art of War, scrolls, kill counters, stacks of more than 1...) are "dirty": never bought, never used as
  a reference.
- Resale target = the next-cheapest clean BIN of the same key, minus a small undercut, capped at the median of
  recent sales when the history has enough of them (MIN_SALES). Without enough history a flip is "thin": shown,
  needs a bigger margin, and the auto mode skips it.
- Profit = target - listing fee (1% / 2% / 2.5% from 10m / 100m) - duration fee - collection tax (1% over 1m) - price.
- Ranked by profit per coin per hour held (hold time = 24 h / sales a day), after MIN_PROFIT and MIN_ROI.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from collections import defaultdict
import queue
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from . import ah
from .data import CACHE_DIR, http_get

ENDED_URL = "https://api.hypixel.net/v2/skyblock/auctions_ended"
SALES_FILE = CACHE_DIR / "ah_sales.jsonl"
LEDGER_FILE = CACHE_DIR.parent / "ah_flips.json"
HISTORY_DAYS = 3
MIN_SALES = 6                 # sales of a key in the history before its median is trusted
MIN_PRICE = 50_000
MIN_PROFIT = 150_000
MIN_ROI = 0.06
THIN_ROI = 0.20               # without history, want this much
MAX_GAP_THIN = 1.5            # without history, ignore "next listing is more than 2x" gaps (usually a bad key)
UNDERCUT = 0.002              # relist this fraction under the next listing
LIST_HOURS = 48
DURATION_FEE = {1: 20, 6: 45, 12: 100, 24: 350, 48: 1200}
MAX_HOLD_H = 72

# ExtraAttributes that don't change the price much (anything else makes a listing "dirty")
BORING = {"id", "uuid", "timestamp", "modifier", "originTag", "enchantments", "_count", "rarity_upgrades",
          "upgrade_level", "dungeon_item_level", "donated_museum", "item_tier", "baseStatBoostPercentage",
          "dungeon_skill_req", "boss_tier", "anvil_uses", "petInfo", "color", "hideRightClick", "hideInfo",
          "recipient_id", "recipient_name", "spawnedFor", "bossId", "drill_fuel", "hot_potato_count",
          "dungeon_paper_id", "originalOwner", "bow_kills", "sword_kills", "spider_kills", "zombie_kills",
          "eman_kills", "blaze_kills", "fishing_rod_casts", "rarity_upgrade_bonus", "item_durability",
          "timestamp_created", "chiseled", "hide_extra_lore", "tier", "unlocked_slots", "abiphoneTier",
          "model", "builder's_wand_data", "new_year_cake_bag_data", "personal_compact_0", "party_hat_color",
          "party_hat_emoji", "ranchers_speed", "mined_crops", "farmed_cultivating", "compact_blocks", "lavalamp",
          "raider_kills", "trapper_kills", "stats_book_data", "fungi_cutter_mode", "leaderboard_player",
          "leaderboard_score", "event", "power_ability_scroll_data", "dungeon_item", "backpack_color",
          "rift_transferred", "td_attune_mode", "logs_cut", "absorb_logs_chopped"}
DIRTY_ENCHANT = re.compile(r"^ultimate_")


def pet_level(neu, tier, exp):
    pets = neu.get("pets") or {}
    levels, off = pets.get("pet_levels") or [], int((pets.get("pet_rarity_offset") or {}).get(tier, 0))
    lvl, need = 1, 0.0
    for inc in levels[off:off + 99]:
        need += inc
        if exp < need:
            break
        lvl += 1
    return min(lvl, 100)


def level_band(lvl):
    if lvl >= 100:
        return "100"
    for lo, hi in ((90, 99), (80, 89), (50, 79), (10, 49), (1, 9)):
        if lo <= lvl <= hi:
            return f"{lo}-{hi}"
    return "1-9"


def item_key(ea: dict, tier: str = "", neu: dict | None = None):
    """-> (key, clean). key is None when the item can't be read."""
    iid = str(ea.get("id", "") or "")
    if not iid:
        return None, False
    if int(ea.get("_count", 1) or 1) > 1:
        return f"{iid}x{ea.get('_count')}", False
    extras = set(ea) - BORING
    if iid == "PET":
        try:
            p = json.loads(ea.get("petInfo") or "{}")
        except ValueError:
            return None, False
        t = p.get("tier", tier)
        lvl = pet_level(neu or {}, t, float(p.get("exp", 0) or 0))
        key = f"PET_{p.get('type', '?')};{t};{level_band(lvl)}"
        if p.get("heldItem"):
            key += f";{p['heldItem']}"
        if int(p.get("candyUsed", 0) or 0):
            key += ";candy"
        return key, not p.get("skin") and not extras
    ench = ea.get("enchantments") or {}
    if iid == "ENCHANTED_BOOK":
        if len(ench) != 1:
            return f"BOOK_MULTI", False
        (name, lvl), = ench.items()
        return f"BOOK_{name.upper()}_{lvl}", not extras
    stars = int(ea.get("upgrade_level", ea.get("dungeon_item_level", 0)) or 0)
    key = iid + (f"*{stars}" if stars else "") + ("+R" if ea.get("rarity_upgrades") else "")
    clean = not extras and not any(DIRTY_ENCHANT.match(e) for e in ench)
    return key, clean


def duration_fee(hours):
    return DURATION_FEE.get(hours, DURATION_FEE[48])


def listing_fee(price, hours=LIST_HOURS):
    """Paid up front when listing (not refunded on cancel): 1% / 2% (10m+) / 2.5% (100m+) + the duration fee."""
    rate = 0.01 if price < 10e6 else 0.02 if price < 100e6 else 0.025
    return price * rate + duration_fee(hours)


def seller_fees(price, hours=LIST_HOURS):
    tax = min(price * 0.01, max(0.0, price - 1e6)) if price > 1e6 else 0.0     # (on collecting the coins)
    return listing_fee(price, hours) + tax


def net(price, hours=LIST_HOURS):
    return price - seller_fees(price, hours)


# ---- relisting: how long to list for, and the lowest price as an item ages (2026-12-16: 38m of a 40m AH cap sat in
# 13 listings, some 12 h old, so the sniper could only buy deals under ~2m). Every relist pays the listing fee again
# (1% / 2% / 2.5% + the duration fee): what was paid before is gone either way, so a relist is judged on its own fees.
AH_DURATIONS = (12, 24, 48)
AH_BREAKEVEN_HOURS = 48       # held this long: the floor drops from cost + FLOOR_ROI to break-even (after this listing's fees)
AH_CUT_HOURS = 96             # ...and from here to AH_MAX_LOSS under cost
AH_MAX_LOSS = 0.10
AH_STALE_HOURS = 6            # a listing this old with a cheaper one in front of it is cancelled and relisted under it
AH_REPRICE_MIN_DROP = 0.02    # ...only when that lowers it at least 2% (each relist pays the listing fees again)
AH_DUMP_HOURS = AH_CUT_HOURS  # held this long and still stale: no cost floor, it goes to the market price (a bad buy
AH_DUMP_SALE_GUARD = 0.90     #   shouldn't hold a slot forever), but never under 90% of what the key's sales' p25 is


def pick_duration(per_day):
    """Shortest listing that still gives the item about twice its expected time to sell (24 h / sales a day), so an
    item that didn't sell comes back for repricing soon. Unknown rate: 48 h. Shorter listings also have a lower
    duration fee (100 coins for 12 h vs 1,200 for 48 h); the cost is the listing fee again if it comes back."""
    if not per_day or per_day <= 0:
        return 48
    for h in AH_DURATIONS:
        if h >= 2 * 24 / per_day:
            return h
    return 48


def price_for_net(goal, hours=LIST_HOURS):
    """Smallest list price whose net (after this listing's fees and the collection tax) is at least goal."""
    p = max(1.0, goal)
    while net(p, hours) < goal:
        p *= 1.002
    return p


def list_floor(cost, held_hours, hours=LIST_HOURS, roi=0.02):
    """Lowest list price for an item held this long: cost + roi, then break-even, then up to AH_MAX_LOSS under."""
    if held_hours < AH_BREAKEVEN_HOURS:
        goal = cost * (1 + roi)
    elif held_hours < AH_CUT_HOURS:
        goal = cost
    else:
        goal = cost * (1 - AH_MAX_LOSS)
    return price_for_net(goal, hours)


# ---------------------------------------------------------------- sales history

class History:
    def __init__(self, path=SALES_FILE, days=HISTORY_DAYS):
        self.path, self.days = path, days
        self.sales = defaultdict(list)          # key -> [(t, price)]
        self.ids = set()
        self.first = None                       # oldest sale time we hold
        self.last_fetch = 0.0
        self.last_updated = 0
        self.mine = {}                          # item uuid -> (auction id, price): our own sales seen in the feed
        self._load()

    def _load(self):
        cut = time.time() - self.days * 86400
        kept, old = [], 0
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d["t"] < cut:
                        old += 1
                        continue
                    kept.append(line)
                    self._add(d)
        except OSError:
            return
        if old > len(kept) * 0.3:                # compact the file now and then
            tmp = str(self.path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(kept)
            os.replace(tmp, self.path)

    def _add(self, d):
        if d["id"] in self.ids:
            return False
        self.ids.add(d["id"])
        self.sales[d["k"]].append((d["t"], d["p"]))
        self.first = d["t"] if self.first is None else min(self.first, d["t"])
        return True

    def update(self, neu=None, force=False, me=None) -> int:
        """Fetch the last minute of ended auctions (if the API has a new one) and add the clean BIN sales."""
        if not force and time.time() - self.last_fetch < 50:
            return 0
        self.last_fetch = time.time()
        try:
            data = json.loads(http_get(ENDED_URL, 30, 1))
        except Exception as e:
            print(f"warning: auctions_ended: {e}", file=sys.stderr)
            return 0
        if data.get("lastUpdated") == self.last_updated:
            return 0
        self.last_updated = data.get("lastUpdated")
        new = []
        for a in data.get("auctions", []):
            if me and a.get("seller") == me:
                ea = ah.decode_item(a.get("item_bytes") or "")
                if ea.get("uuid"):
                    self.mine[str(ea["uuid"])] = (a.get("auction_id"), a.get("price", 0))
            if not a.get("bin") or a.get("auction_id") in self.ids:
                continue
            key, clean = item_key(ah.decode_item(a.get("item_bytes") or ""), "", neu)
            if not key or not clean:
                continue
            d = {"t": a.get("timestamp", 0) / 1000, "k": key, "p": a.get("price", 0), "id": a["auction_id"]}
            if self._add(d):
                new.append(d)
        if new:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.writelines(json.dumps(d) + "\n" for d in new)
        return len(new)

    def coverage_days(self):
        return max((time.time() - self.first) / 86400, 60 / 86400) if self.first else 0.0

    def stats(self, key):
        """-> (n, sales per day, median price, 25th percentile) over the history window. The prices come from the
        last day alone when it has MIN_SALES of them (prices move); the rate always from the whole window."""
        now = time.time()
        sales = [(t, p) for t, p in self.sales.get(key, ()) if t >= now - self.days * 86400]
        if not sales:
            return 0, 0.0, None, None
        cov = self.coverage_days()
        recent = sorted(p for t, p in sales if t >= now - 86400)
        ps = recent if len(recent) >= MIN_SALES else sorted(p for _, p in sales)
        return len(sales), len(sales) / cov if cov else 0.0, ps[len(ps) // 2], ps[len(ps) // 4]


# ---------------------------------------------------------------- active auctions

def fetch_raw():
    """Every active auction, raw from the API (not cached to disk). -> (auctions, lastUpdated)"""
    first = json.loads(http_get(ah.AUCTIONS_URL.format(0), 30, 1))
    n = int(first.get("totalPages", 1))

    def page(p):
        try:
            return json.loads(http_get(ah.AUCTIONS_URL.format(p), 30, 1)).get("auctions", [])
        except Exception:
            return []
    with ThreadPoolExecutor(8) as ex:
        rest = list(ex.map(page, range(1, n)))
    out = first.get("auctions", [])
    for r in rest:
        out += r
    return out, first.get("lastUpdated", 0)


@dataclass
class Listing:
    uuid: str
    key: str
    clean: bool
    item_id: str
    name: str
    tier: str
    price: float
    start: float
    end: float
    seller: str
    item_uuid: str = ""


class Market:
    """Clean BIN listings by key. Decoded items are kept between scans (only new auctions get decoded)."""

    def __init__(self, neu):
        self.neu = neu
        self.cache = {}                      # auction uuid -> Listing
        self.by_key = defaultdict(list)
        self.updated = 0

    def listing(self, a):
        """A raw API auction -> Listing (None if it has no usable key)."""
        ea = ah.decode_item(a.get("item_bytes") or "")
        key, clean = item_key(ea, a.get("tier", ""), self.neu)
        if not key:
            return None
        return Listing(a.get("uuid"), key, clean, str(ea.get("id", "")), re.sub(r"§.", "", a.get("item_name") or ""),
                       a.get("tier", ""), float(a.get("starting_bid") or 0), (a.get("start") or 0) / 1000,
                       (a.get("end") or 0) / 1000, a.get("auctioneer", ""), str(ea.get("uuid", "") or ""))

    def refresh(self, raw=None, known=None):
        """Rebuild from the API (or `raw`). `known`: listings already decoded by uuid. The new state is swapped in
        at the end, so another thread reading the market never sees it half built."""
        if raw is None:
            raw, self.updated = fetch_raw()
        live = {}
        for a in raw:
            if not a.get("bin") or a.get("claimed"):
                continue
            u = a.get("uuid")
            li = self.cache.get(u) or (known or {}).get(u)
            if li is None:
                li = self.listing(a)
                if li is None:
                    continue
            live[u] = li
        by_key = defaultdict(list)
        for li in live.values():
            if li.clean:
                by_key[li.key].append(li)
        for v in by_key.values():
            v.sort(key=lambda x: x.price)
        self.cache, self.by_key = live, by_key
        return len(live)

    def lowest(self, key, exclude=(), seller_not=None):
        for li in self.by_key.get(key, ()):
            if li.uuid in exclude or (seller_not and li.seller == seller_not):
                continue
            return li
        return None


# ---------------------------------------------------------------- Coflnet (second opinion while our history is short)

COFL_URL = "https://sky.coflnet.com/api/item/price/{}"
COFL_FILE = CACHE_DIR / "cofl_prices.json"
COFL_TTL = 1800
COFL_PER_SCAN = 30


class Cofl:
    """Median sale price and daily volume of a key from sky.coflnet.com (cached 30 min, a few calls per scan)."""

    def __init__(self, enabled=True, limit=COFL_PER_SCAN):
        self.enabled = enabled
        self.calls = 0
        self.limit = limit                     # network calls allowed per scan (cache hits are free)
        try:
            with open(COFL_FILE, encoding="utf-8") as f:
                self.cache = json.load(f)
        except (OSError, ValueError):
            self.cache = {}

    @staticmethod
    def query(key):
        if key.startswith("PET_"):
            parts = key.split(";")
            q = f"{parts[0]}?Rarity={parts[1]}"
            lo, _, hi = parts[2].partition("-")
            q += f"&PetLevel={lo}" if not hi else f"&PetLevel={lo}-{hi}"
            return q
        if key.startswith("BOOK_"):
            return "ENCHANTMENT_" + key[5:]
        return re.split(r"[*+]", key)[0]           # stars / recomb only add value: the plain median is a floor

    def get(self, key):
        """-> (median, volume per day) or None."""
        hit = self.cache.get(key)
        if hit and time.time() - hit["t"] < COFL_TTL:
            return (hit["median"], hit["volume"]) if hit.get("median") else None
        if not self.enabled or self.calls >= self.limit:
            return None
        self.calls += 1
        try:
            d = json.loads(http_get(COFL_URL.format(self.query(key)), 20, 0))
            med, vol = float(d.get("median") or 0), float(d.get("volume") or 0)
        except Exception:
            med, vol = 0.0, 0.0
        self.cache[key] = {"t": time.time(), "median": med, "volume": vol}
        return (med, vol) if med else None

    def save(self):
        try:
            COFL_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(COFL_FILE, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in self.cache.items() if time.time() - v["t"] < COFL_TTL}, f)
        except OSError:
            pass


SPREAD_P25 = 1.35            # value = median, but at most 1.35 x the 25th percentile: when the same key sells at
                             # very different prices (1.5m and 4m: really different variants), trust the low end


def sale_value(med, p25):
    """What a key reliably sells for, from its median and 25th percentile."""
    if med is None:
        return None
    return min(med, p25 * SPREAD_P25) if p25 else med


def plain_key(key):
    """Keys whose Coflnet price is for exactly this item (no stars/recomb in the key: Coflnet mixes those)."""
    return "*" not in key and not key.endswith("+R")


def resale(key, market: Market, hist: History, exclude=(), me=None, cofl: Cofl | None = None, cofl_min_vol=1.0):
    """-> (target price, n sales, sales/day, value, 'ok'|'thin'|why-not). 'ok' = backed by our history or Coflnet.
    Target = the next cheapest other listing (minus an undercut), never above what the key reliably sells for."""
    nxt = market.lowest(key, exclude, seller_not=me)
    n, per_day, med, p25 = hist.stats(key)
    target = nxt.price - max(1.0, nxt.price * UNDERCUT) if nxt else None
    if n >= MIN_SALES:
        val = sale_value(med, p25)
        return (min(target, val) if target else val), n, per_day, val, "ok"
    cm = cofl.get(key) if cofl else None
    if cm and cm[1] >= cofl_min_vol:
        cmed, vol = cm
        return (min(target, cmed) if target else cmed), n, vol, cmed, "ok"
    if target is None:
        return None, n, per_day, med, "no other listing"
    return target, n, 0.0, med, "thin"            # too few sales to say how fast it sells


@dataclass
class Flip:
    listing: Listing
    target: float
    profit: float
    roi: float
    n_sales: int
    per_day: float
    median: float | None
    status: str                 # ok | thin
    hold_h: float
    new: bool = False

    @property
    def score(self):
        return self.roi / max(self.hold_h, 1.0) * (0.5 if self.status == "thin" else 1.0)

    def to_json(self):
        li = self.listing
        return {"uuid": li.uuid, "item_id": li.item_id, "key": li.key, "name": li.name, "price": li.price,
                "target": round(self.target), "profit": round(self.profit), "status": self.status,
                "label": f"{li.name} [{li.key}]", "item_uuid": li.item_uuid}


def find_flips(market: Market, hist: History, budget=float("inf"), min_profit=MIN_PROFIT, min_roi=MIN_ROI,
               allow_thin=False, new_since=None, me=None, cofl: Cofl | None = None):
    """Two passes: first judge every cheap listing from listings + our history (no network); then ask Coflnet about
    the best-looking ones that our history can't back yet."""
    now = time.time()
    cands = []
    for key, ls in market.by_key.items():
        for li in ls[:2]:                       # only the cheapest couple of each key can be under market
            if li.price < MIN_PRICE or li.price > budget or li.end < now + 120 or li.seller == me:
                continue
            target, n, per_day, med, st = resale(key, market, hist, exclude={li.uuid}, me=me)
            if target is None or net(target) - li.price < min_profit:
                continue
            cands.append((st, (net(target) - li.price) / li.price, li))
    cands.sort(key=lambda c: (c[0] != "ok", -c[1]))
    out = []
    for _, _, li in cands:
        key = li.key
        if True:
            target, n, per_day, med, st = resale(key, market, hist, exclude={li.uuid}, me=me, cofl=cofl)
            if target is None or st not in ("ok", "thin") or (st == "thin" and not allow_thin):
                continue
            if st == "thin" and target > li.price * MAX_GAP_THIN:
                continue
            profit = net(target) - li.price
            roi = profit / li.price
            if profit < min_profit or roi < (min_roi if st == "ok" else max(min_roi, THIN_ROI)):
                continue
            hold = min(MAX_HOLD_H, 24 / per_day) if per_day > 0 else MAX_HOLD_H
            out.append(Flip(li, target, profit, roi, n, per_day, med, st, hold,
                            new=new_since is not None and li.start >= new_since))
    out.sort(key=lambda f: -f.score)
    if cofl:
        cofl.save()
    return out


# ---------------------------------------------------------------- snipes: really good deals, the moment they're listed
# A snipe must be (all of):
#   backed by real sales (our history >= MIN_SALES, or Coflnet), clean, not ours, ending in more than 2 min;
#   selling often enough for its price (SNIPE_MIN_PER_DAY: cheap things must move fast, dear things may move slowly);
#   under its worth by enough for how slowly it sells: ROI >= snipe_roi_needed(sales a day, profit);
#   worth the wait: profit >= SNIPE_MIN_PROFIT and profit per day held >= SNIPE_MIN_RATE.
# Ranked by profit per day held, so a 20m profit on something that sells twice a day beats 1m on something that
# sells hourly.
SNIPE_MIN_PROFIT = 750_000
SNIPE_MIN_RATE = 1_000_000        # coins of profit per day the coins are tied up (hold = 1 / sales a day + 6 h)
SNIPE_BASE_ROI = 0.08             # needed ROI = base + liq / sqrt(sales a day), at most SNIPE_MAX_ROI
SNIPE_LIQ_ROI = 0.15
SNIPE_MAX_ROI = 0.25
SNIPE_BIG_PROFIT = 5_000_000      # from this profit, the ROI bar drops by a quarter (never under 10%)
SNIPE_MIN_PER_DAY = ((5_000_000, 2.0), (50_000_000, 1.0), (float("inf"), 0.3))   # (price under, sales a day)
SNIPE_COFL_MIN_VOL = 0.3          # Coflnet sales a day that still count as backing for a valuation
# Auction slots full (14 listed, or bought items already waiting for one): a snipe waits in the inventory without
# selling, so only take super deals that also sell often for what they cost (snipe_super).
SNIPE_FULL_MIN_ROI = 0.40
SNIPE_FULL_MIN_PROFIT = 2_000_000
SNIPE_FULL_MIN_RATE = 5_000_000   # profit per day held
SNIPE_FULL_MIN_PER_DAY = ((5_000_000, 10.0), (20_000_000, 5.0), (50_000_000, 3.0))   # (price under, sales a day); dearer: never


def snipe_roi_needed(per_day, profit):
    req = min(SNIPE_MAX_ROI, SNIPE_BASE_ROI + SNIPE_LIQ_ROI / math.sqrt(max(per_day, 0.05)))
    if profit >= SNIPE_BIG_PROFIT:
        req = max(0.10, req * 0.75)
    return req


def snipe_min_per_day(price):
    return next(v for top, v in SNIPE_MIN_PER_DAY if price < top)


def snipe_super(f) -> bool:
    """Good enough to buy while the auction slots are full (SNIPE_FULL_*)."""
    need = next((v for top, v in SNIPE_FULL_MIN_PER_DAY if f.listing.price < top), None)
    return (need is not None and f.per_day >= need and f.roi >= SNIPE_FULL_MIN_ROI
            and f.profit >= SNIPE_FULL_MIN_PROFIT and snipe_rate(f) >= SNIPE_FULL_MIN_RATE)


def judge_snipe(li: Listing, market: Market, hist: History, me=None, cofl: Cofl | None = None,
                budget=float("inf"), strict=False):
    """A Flip if this listing is a really good deal (see above), else None. strict: only a snipe_super one."""
    if (not li.clean or li.price < MIN_PRICE or li.price > budget or li.seller == me
            or li.end < time.time() + 120):
        return None
    target, n, per_day, med, st = resale(li.key, market, hist, exclude={li.uuid}, me=me)
    if target is None or net(target) - li.price < SNIPE_MIN_PROFIT:
        return None                                   # not even the next listing makes it worth it
    if st != "ok" and cofl is not None:
        target, n, per_day, med, st = resale(li.key, market, hist, exclude={li.uuid}, me=me, cofl=cofl,
                                             cofl_min_vol=SNIPE_COFL_MIN_VOL)
    if st != "ok" or target is None:
        return None
    if cofl is not None and plain_key(li.key):          # second opinion: never value above Coflnet's median
        cm = cofl.get(li.key)
        if cm and cm[1] >= SNIPE_COFL_MIN_VOL and cm[0] < target:
            target = cm[0]
    profit = net(target) - li.price
    roi = profit / li.price
    hold_d = 1 / per_day if per_day > 0 else 3.0
    if (profit < SNIPE_MIN_PROFIT or per_day < snipe_min_per_day(li.price) or roi < snipe_roi_needed(per_day, profit)
            or profit / (hold_d + 0.25) < SNIPE_MIN_RATE):
        return None
    f = Flip(li, target, profit, roi, n, per_day, med, st, hold_d * 24, new=True)
    return None if strict and not snipe_super(f) else f


def snipe_rate(f: Flip):
    return f.profit / (f.hold_h / 24 + 0.25)


class SnipeFeed(threading.Thread):
    """Watches the AH in the background. Waits for each API update (about every 60 s), fetches all pages at once and
    judges every NEW listing as its page arrives, so a deal is known a few seconds after the API shows it. Deals go
    to .deals (a Queue of (found_at, Flip)). It also keeps .market (all clean BINs) and .hist (sales) fresh, for
    pricing what we hold. budget(): the most a snipe may cost right now. strict(): True = only snipe_super deals."""

    def __init__(self, neu, hist: History | None = None, me=None, budget=lambda: float("inf"), cofl=True,
                 fetch_page=None, now=time.time, sleep=time.sleep, strict=lambda: False):
        super().__init__(daemon=True, name="snipe-feed")
        self.neu, self.me, self.budget, self.strict = neu, me, budget, strict
        self.hist = hist or History()
        self.market = Market(neu)
        self.cofl = Cofl(enabled=cofl)
        self.deals = queue.Queue()
        self.fetch_page = fetch_page or (lambda p: json.loads(http_get(ah.AUCTIONS_URL.format(p), 15, 1)))
        self.now, self.sleep = now, sleep
        self.last_updated = None
        self.seen_at = 0.0
        self.judged = set()
        self.primed = False
        self.stopped = False
        self.updates = 0
        self.error = None
        self.last_hist = 0.0

    def stop(self):
        self.stopped = True

    def run(self):
        while not self.stopped:
            try:
                self.poll()
                self.error = None
            except Exception as e:                    # the network: try again shortly
                self.error = str(e)
                self.sleep(5)

    def poll(self):
        """One check: wait until an update is due, then (if there is one) read it."""
        if self.last_updated is not None:
            due = self.seen_at + 55 - self.now()
            if due > 0:
                self.sleep(min(due, 5))
                return
        first = self.fetch_page(0)
        upd = first.get("lastUpdated")
        if upd == self.last_updated:
            self.sleep(1.5)                               # not yet: look again soon
            return
        self.last_updated, self.seen_at = upd, self.now()
        self.read(first)

    def read(self, first):
        n = int(first.get("totalPages", 1))
        raw, known = list(first.get("auctions", [])), {}
        self.judge_page(first.get("auctions", []), known)
        with ThreadPoolExecutor(8) as ex:
            futs = [ex.submit(self.fetch_page, p) for p in range(1, n)]
            for fu in as_completed(futs):
                try:
                    page = fu.result().get("auctions", [])
                except Exception:
                    continue
                raw += page
                self.judge_page(page, known)
        if self.now() - self.last_hist > 120:
            self.last_hist = self.now()
            self.hist.update(self.neu, force=True, me=self.me)
        self.market.refresh(raw, known)
        self.market.updated = self.last_updated or 0
        self.cofl.calls = 0
        self.cofl.save()
        self.primed = True
        self.updates += 1

    def judge_page(self, auctions, known):
        if not self.primed:
            return                                        # the first read only learns the market
        budget, strict = self.budget(), self.strict()
        for a in auctions:
            u = a.get("uuid")
            if not a.get("bin") or a.get("claimed") or u in self.market.cache or u in self.judged:
                continue
            self.judged.add(u)
            li = self.market.listing(a)
            if li is None:
                continue
            known[u] = li
            f = judge_snipe(li, self.market, self.hist, self.me, self.cofl, budget, strict)
            if f is not None:
                self.deals.put((self.now(), f))


# ---------------------------------------------------------------- flip ledger (written by scripts/ahflip.py)

class Ledger:
    def __init__(self, path=LEDGER_FILE):
        self.path = path
        self.items = []             # dicts: item_uuid, item_id, key, name, cost, target, bought_at, status, ...
        self.realised = 0.0
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.items, self.realised = d.get("items", []), d.get("realised", 0.0)
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = str(self.path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": self.items, "realised": self.realised}, f, indent=1)
        os.replace(tmp, self.path)

    def open_items(self):
        return [it for it in self.items if it.get("status") in ("bought", "listed")]

    def tied_up(self):
        return sum(it["cost"] for it in self.open_items())

    def find(self, item_uuid=None, auction=None):
        for it in self.items:
            if (item_uuid and it.get("item_uuid") == item_uuid) or (auction and it.get("listed_auction") == auction):
                return it
        return None


# ---------------------------------------------------------------- CLI

def _fmt(n):
    from .fmt import fmt
    return fmt(n)


def cmd_scan(a):
    neu = ah.load_neu_constants()
    hist = History()
    hist.update(neu, force=True)
    mk = Market(neu)
    t0 = time.time()
    n = mk.refresh()
    clean = sum(len(v) for v in mk.by_key.values())
    print(f"{n} BIN listings ({clean} clean, {len(mk.by_key)} keys) in {time.time() - t0:.0f}s; history "
          f"{sum(len(v) for v in hist.sales.values())} sales over {hist.coverage_days() * 24:.1f} h")
    flips = find_flips(mk, hist, a.budget, a.min_profit, a.min_roi, allow_thin=a.thin,
                       cofl=Cofl(not a.no_cofl))
    if not flips:
        print("no flips right now")
    for i, f in enumerate(flips[:a.top], 1):
        li = f.listing
        hist_s = (f"{f.per_day:.0f}/day, median {_fmt(f.median)}" + (" (ours)" if f.n_sales >= MIN_SALES else " (Coflnet)")
                  if f.status == "ok" else f"{f.n_sales} sales seen")
        print(f"[{i:2}] {_fmt(li.price):>8} -> {_fmt(f.target):>8}  +{_fmt(f.profit):>7} ({f.roi * 100:4.0f}%)  "
              f"hold ~{f.hold_h:4.0f}h  {f.status:4}  {li.name}  [{li.key}]  ({hist_s})")
    if hist.coverage_days() < 0.5:
        print("\nThe sales history is short: run `python -m bz.ahflip collect` and leave it going; until it has a few "
              "hours, most flips show as 'thin' (judged from listings only).")


def cmd_collect(a):
    neu = ah.load_neu_constants()
    hist = History()
    print(f"collecting into {SALES_FILE} (Ctrl+C to stop); have {sum(len(v) for v in hist.sales.values())} sales")
    try:
        while True:
            n = hist.update(neu, force=True)
            if n:
                print(time.strftime("%H:%M:%S"), f"+{n} sales, {sum(len(v) for v in hist.sales.values())} total, "
                                                  f"{len(hist.sales)} keys")
            time.sleep(20)
    except KeyboardInterrupt:
        pass


def cmd_item(a):
    hist = History()
    n, per_day, med, p25 = hist.stats(a.key)
    print(f"{a.key}: {n} sales, {per_day:.1f}/day, median {_fmt(med) if med else '-'}, p25 {_fmt(p25) if p25 else '-'}")
    if a.listings:
        mk = Market(ah.load_neu_constants())
        mk.refresh()
        for li in mk.by_key.get(a.key, [])[:10]:
            print(f"  {_fmt(li.price):>8}  {li.name}  ends in {(li.end - time.time()) / 3600:.1f}h")


def cmd_snipes(a):
    """Print really good deals as they're listed (what \\bzauto ... ah would snipe). Ctrl+C stops."""
    neu = ah.load_neu_constants()
    feed = SnipeFeed(neu, budget=lambda: a.budget)
    feed.start()
    print("reading the whole AH once, then watching each update for new listings ...")
    try:
        while True:
            try:
                t, f = feed.deals.get(timeout=5)
            except queue.Empty:
                if feed.error:
                    print(f"  (network: {feed.error})")
                continue
            li = f.listing
            print(f"{time.strftime('%H:%M:%S')} {_fmt(li.price):>8} -> {_fmt(f.target):>8}  +{_fmt(f.profit):>7} "
                  f"({f.roi * 100:4.0f}%)  {f.per_day:5.1f}/day  {li.name} [{li.key}]  /viewauction {li.uuid}")
    except KeyboardInterrupt:
        pass


def cmd_status(a):
    led = Ledger()
    print(f"realised {_fmt(led.realised)}, tied up {_fmt(led.tied_up())}")
    for it in led.items[-30:]:
        sold = f" sold {_fmt(it['sold_price'])}" if it.get("sold_price") else ""
        print(f"  {it.get('status'):7} {_fmt(it['cost']):>8} -> {_fmt(it.get('target', 0)):>8}{sold}  {it['name']}")


def main(argv=None):
    import argparse
    from .fmt import parse_amount
    ap = argparse.ArgumentParser(description="Auction House flip finder (read-only)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--budget", type=parse_amount, default=float("inf"))
    s.add_argument("--min-profit", type=parse_amount, default=MIN_PROFIT)
    s.add_argument("--min-roi", type=float, default=MIN_ROI)
    s.add_argument("--thin", action="store_true", help="also show flips nothing backs yet (listings only; risky)")
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--no-cofl", action="store_true", help="don't ask sky.coflnet.com about candidates")
    s.set_defaults(func=cmd_scan)
    sub.add_parser("collect").set_defaults(func=cmd_collect)
    i = sub.add_parser("item")
    i.add_argument("key")
    i.add_argument("--listings", action="store_true")
    i.set_defaults(func=cmd_item)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sn = sub.add_parser("snipes", help="print really good deals the moment they're listed")
    sn.add_argument("--budget", type=parse_amount, default=float("inf"))
    sn.set_defaults(func=cmd_snipes)
    a = ap.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    main()
