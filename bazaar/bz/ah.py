"""Auction House: every active auction from the public Hypixel API, with each item's data decoded (reforge, rarity,
enchantments, pet level), and farming gear ranked by Farming Fortune per coin. Read-only. Buying happens in game
(scripts/ahshop.py, via /viewauction). The fetch/decode half is generic, so it's also the base for AH flipping.

    from bz import ah
    picks = ah.shop(farming=17, garden=4)        # {kind: [Pick, ...]} best value first

Performance model (2026-12-15):
- base Farming Fortune from the Hypixel items API (stats.FARMING_FORTUNE) at the item's base rarity;
- reforge fortune from the NEU repo (constants/reforgestones.json + reforges.json) at the listing's actual rarity
  (so a recombobulated piece counts its higher-rarity reforge);
- Pesterminator on armour: +2 FF per level (wiki: +48 over a full set at VI);
- Farmer / Rancher's Boots: +1 FF per Farming level on the Garden;
- pets: FARMING_FORTUNE stat interpolated over levels 1-100 (petnums.json), plus the Elephant's Trunk Efficiency;
  the level comes from the pet's XP (pets.json levelling table);
- NOT counted: gemstones, Green Thumb (scales with your visitors), set / tiered bonuses (the same for every copy).
Value: coins per FF and hours to pay back at COINS_PER_FF_HOUR (each +1 FF = ~2,850 coins/h on carrots at ~18
blocks/s; see docs/farming.md). For each clean listing it also prices "buy it + apply the best reforge stone yourself"
(stone at the Bazaar ask + the blacksmith's apply cost).
"""
from __future__ import annotations

import base64
import gzip
import io
import json
import re
import struct
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .data import CACHE_DIR, NEU_ZIP_URL, cached_json, http_get, load_bazaar

AUCTIONS_URL = "https://api.hypixel.net/v2/skyblock/auctions?page={}"
ITEMS_URL = "https://api.hypixel.net/v2/resources/skyblock/items"
COINS_PER_FF_HOUR = 2850.0
RARITIES = ["COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "DIVINE", "SPECIAL", "VERY_SPECIAL"]

# The shopping list (docs/farming.md): item id prefix / exact id -> kind (what slot it fills)
ARMOUR_SETS = {"FARM_SUIT": "Farmhand", "FARM_ARMOR": "Haymaker", "PUMPKIN": "Sprout", "MELON": "Tater",
               "CROPIE": "Cropie", "SQUASH": "Squash", "FERMENTO": "Fermento", "HELIANTHUS": "Helianthus"}
EQUIP_SETS = {"LOTUS": "Peony", "BLOSSOM": "Blossom", "PESTHUNTERS": "Pesthunter's"}
PIECES = ("HELMET", "CHESTPLATE", "LEGGINGS", "BOOTS")
EQUIP_PIECES = ("NECKLACE", "CLOAK", "BELT", "BRACELET", "GLOVES")
LEVEL_BOOTS = ("FARMER_BOOTS", "RANCHERS_BOOTS")
VACUUMS = ("SKYMART_VACUUM", "SKYMART_TURBO_VACUUM", "SKYMART_HYPER_VACUUM", "INFINI_VACUUM", "INFINI_VACUUM_HOOVERIUS")
FARM_PETS = ("MOOSHROOM_COW", "ELEPHANT")
FLAT_ITEMS = {"GREEN_BANDANA": "pet item"}
# reforge stones worth applying yourself, per kind (all are Bazaar products)
DIY_REFORGES = {"armour": ("SKYMART_BROCHURE", "MANTID_CLAW", "OVERGROWN_GRASS"),
                "equipment": ("BURROWING_SPORES", "SQUEAKY_TOY", "FLOWERING_BOUQUET"),
                "vacuum": ("CLIPPED_WINGS",)}


def kind_of(item_id: str) -> str | None:
    if item_id in LEVEL_BOOTS:
        return "boots"
    for pre in ARMOUR_SETS:
        for pc in PIECES:
            if item_id == f"{pre}_{pc}":
                return "boots" if pc == "BOOTS" else pc.lower()
    for pre in EQUIP_SETS:
        for pc in EQUIP_PIECES:
            if item_id == f"{pre}_{pc}":
                return "gloves" if pc in ("BRACELET", "GLOVES") else pc.lower()
    if item_id in VACUUMS:
        return "vacuum"
    if item_id in FLAT_ITEMS:
        return FLAT_ITEMS[item_id]
    return None


# ------------------------------------------------------------------ NBT (item_bytes)

def _nbt_read(buf: io.BytesIO, tag: int):
    r = buf.read
    if tag == 1:
        return struct.unpack(">b", r(1))[0]
    if tag == 2:
        return struct.unpack(">h", r(2))[0]
    if tag == 3:
        return struct.unpack(">i", r(4))[0]
    if tag == 4:
        return struct.unpack(">q", r(8))[0]
    if tag == 5:
        return struct.unpack(">f", r(4))[0]
    if tag == 6:
        return struct.unpack(">d", r(8))[0]
    if tag == 7:
        n = struct.unpack(">i", r(4))[0]
        return r(n)
    if tag == 8:
        n = struct.unpack(">H", r(2))[0]
        return r(n).decode("utf-8", "replace")
    if tag == 9:
        sub = r(1)[0]
        n = struct.unpack(">i", r(4))[0]
        return [_nbt_read(buf, sub) for _ in range(n)]
    if tag == 10:
        out = {}
        while True:
            t = r(1)[0]
            if t == 0:
                return out
            name = r(struct.unpack(">H", r(2))[0]).decode("utf-8", "replace")
            out[name] = _nbt_read(buf, t)
    if tag == 11:
        n = struct.unpack(">i", r(4))[0]
        return list(struct.unpack(f">{n}i", r(4 * n)))
    if tag == 12:
        n = struct.unpack(">i", r(4))[0]
        return list(struct.unpack(f">{n}q", r(8 * n)))
    raise ValueError(f"bad NBT tag {tag}")


def decode_item(item_bytes: str) -> dict:
    """item_bytes (base64 gzip NBT) -> the item's ExtraAttributes plus its count. {} if it can't be read."""
    try:
        buf = io.BytesIO(gzip.decompress(base64.b64decode(item_bytes)))
        t = buf.read(1)[0]
        buf.read(struct.unpack(">H", buf.read(2))[0])
        root = _nbt_read(buf, t)
        it = (root.get("i") or [{}])[0]
        ea = dict((it.get("tag") or {}).get("ExtraAttributes") or {})
        ea["_count"] = it.get("Count", 1)
        return ea
    except Exception:
        return {}


# ------------------------------------------------------------------ data

@dataclass
class Auction:
    uuid: str
    item_id: str
    name: str
    tier: str
    price: float
    bin: bool
    end: float
    seller: str
    extra: dict = field(default_factory=dict, repr=False)

    @property
    def modifier(self) -> str:
        return str(self.extra.get("modifier", "") or "")

    @property
    def recomb(self) -> bool:
        return bool(self.extra.get("rarity_upgrades"))

    @property
    def enchants(self) -> dict:
        return self.extra.get("enchantments") or {}

    @property
    def pet(self) -> dict:
        try:
            return json.loads(self.extra.get("petInfo") or "{}")
        except ValueError:
            return {}


def fetch_auctions(want=None, refresh: bool = False, max_age_s: float = 60) -> list[Auction]:
    """All active auctions (BIN and bid). `want(raw)` filters BEFORE decoding (decoding all ~45k is slow).
    The raw pages are cached for max_age_s."""
    def produce():
        first = json.loads(http_get(AUCTIONS_URL.format(0)))
        pages = [first]
        n = int(first.get("totalPages", 1))

        def page(p):
            try:
                return json.loads(http_get(AUCTIONS_URL.format(p)))
            except Exception:
                return {"auctions": []}
        with ThreadPoolExecutor(8) as ex:
            pages += list(ex.map(page, range(1, n)))
        keep = ("uuid", "item_name", "tier", "starting_bid", "highest_bid_amount", "bin", "end", "auctioneer",
                "item_bytes")
        return {"at": time.time(), "auctions": [{k: a.get(k) for k in keep} for pg in pages for a in pg.get("auctions", [])]}
    raw = cached_json("auctions.json", max_age_s, produce, refresh)
    out = []
    for a in raw.get("auctions", []):
        if want and not want(a):
            continue
        ea = decode_item(a.get("item_bytes") or "")
        price = float(a.get("starting_bid") or 0) if a.get("bin") else float(max(a.get("highest_bid_amount") or 0,
                                                                                   a.get("starting_bid") or 0))
        out.append(Auction(a.get("uuid", ""), str(ea.get("id", "")), re.sub(r"§.", "", a.get("item_name") or ""),
                           a.get("tier") or "", price, bool(a.get("bin")), (a.get("end") or 0) / 1000,
                           a.get("auctioneer", ""), ea))
    return out


def load_item_stats(refresh: bool = False) -> dict:
    """item id -> {"ff": base Farming Fortune, "farming": level needed, "garden": Garden level needed, "tier"}."""
    def produce():
        items = json.loads(http_get(ITEMS_URL)).get("items", [])
        out = {}
        for it in items:
            stats = it.get("stats") or {}
            req_f = req_g = 0
            for r in it.get("requirements") or []:
                if r.get("type") == "SKILL" and str(r.get("skill", "")).upper() == "FARMING":
                    req_f = int(r.get("level", 0))
                elif "GARDEN" in str(r.get("type", "")).upper():
                    req_g = int(r.get("level", 0))
            out[it["id"]] = {"ff": float(stats.get("FARMING_FORTUNE", 0) or 0), "farming": req_f, "garden": req_g,
                             "tier": it.get("tier", ""), "name": it.get("name", it["id"])}
        return out
    return cached_json("item_stats.json", 24 * 3600, produce, refresh)


def load_neu_constants(refresh: bool = False) -> dict:
    """The few NEU repo constants this needs (reforge stats, pet stats and levelling), cached for 7 days."""
    def produce():
        z = zipfile.ZipFile(io.BytesIO(http_get(NEU_ZIP_URL, 180)))
        top = z.namelist()[0].split("/")[0]
        out = {k: json.loads(z.read(f"{top}/constants/{k}.json")) for k in ("reforgestones", "reforges", "petnums", "pets")}
        # base Farming Fortune and requirements from each item's lore: the items API leaves FF out on some items
        # (Tater armour, InfiniVacuum: checked 2026-12-15)
        lore_ff = {}
        for n in z.namelist():
            if not (n.startswith(f"{top}/items/") and n.endswith(".json")):
                continue
            try:
                d = json.loads(z.read(n))
            except ValueError:
                continue
            text = "\n".join(re.sub(r"\u00a7.", "", l) for l in d.get("lore", []))
            g = re.search(r"Farming Fortune: \+([\d.]+)", text)
            if not g:
                continue
            f = re.search(r"Requires Farming Skill (\d+)", text)
            gl = re.search(r"Requires Garden Level (\d+)", text)
            lore_ff[n.rsplit("/", 1)[-1][:-5]] = [float(g.group(1)), int(f.group(1)) if f else 0, int(gl.group(1)) if gl else 0]
        out["lore_ff"] = lore_ff
        return out
    return cached_json("neu_constants2.json", 7 * 24 * 3600, produce, refresh)


class Model:
    """Farming Fortune of a listing, and what it costs to reforge it yourself."""

    def __init__(self, neu: dict, stats: dict, products: dict, farming: int, garden: int):
        self.stats, self.products, self.farming, self.garden = dict(stats), products, farming, garden
        for iid, (ff, rf, rg) in (neu.get("lore_ff") or {}).items():       # fill gaps in the items API
            st = dict(self.stats.get(iid) or {"ff": 0.0, "farming": 0, "garden": 0})
            st["ff"] = max(float(st.get("ff", 0) or 0), ff)
            st["farming"] = max(int(st.get("farming", 0) or 0), rf)
            st["garden"] = max(int(st.get("garden", 0) or 0), rg)
            self.stats[iid] = st
        self.reforge = {}            # nbt modifier -> {rarity: ff}
        self.stones = {}             # stone id -> (modifier, {rarity: ff}, {rarity: apply cost})
        for sid, st in (neu.get("reforgestones") or {}).items():
            name = st.get("reforgeName", "")
            mod = (st.get("nbtModifier") or name.lower().replace(" ", "_")).lower()
            ff = {r: float((v or {}).get("farming_fortune", 0) or 0) for r, v in (st.get("reforgeStats") or {}).items()}
            self.reforge[mod] = ff
            self.stones[sid] = (mod, ff, st.get("reforgeCosts") or {})
        for name, st in (neu.get("reforges") or {}).items():
            mod = (st.get("nbtModifier") or name.lower().replace(" ", "_")).lower()
            ff = {r: float((v or {}).get("farming_fortune", 0) or 0) for r, v in (st.get("reforgeStats") or {}).items()}
            self.reforge.setdefault(mod, ff)
        self.petnums = neu.get("petnums") or {}
        pets = neu.get("pets") or {}
        self.pet_levels = pets.get("pet_levels") or []
        self.pet_offset = pets.get("pet_rarity_offset") or {}

    def pet_level(self, tier: str, exp: float) -> int:
        off = int(self.pet_offset.get(tier, 0))
        lvl, need = 1, 0.0
        for inc in self.pet_levels[off:off + 99]:
            need += inc
            if exp < need:
                break
            lvl += 1
        return min(lvl, 100)

    def pet_ff(self, ptype: str, tier: str, level: int) -> float:
        nums = (self.petnums.get(ptype) or {}).get(tier)
        if not nums:
            return 0.0
        lo, hi = nums.get("1", {}), nums.get("100", {})
        k = (level - 1) / 99
        lerp = lambda a, b: a + (b - a) * k
        ff = lerp((lo.get("statNums") or {}).get("FARMING_FORTUNE", 0), (hi.get("statNums") or {}).get("FARMING_FORTUNE", 0))
        if ptype == "ELEPHANT" and len(lo.get("otherNums") or []) >= 3:       # Trunk Efficiency (Legendary+)
            ff += lerp(lo["otherNums"][2], hi["otherNums"][2])
        return ff

    def reforge_ff(self, mod: str, tier: str) -> float:
        return float((self.reforge.get(mod.lower()) or {}).get(tier, 0) or 0)

    def ff(self, a: Auction) -> float:
        if a.item_id == "PET":
            p = a.pet
            ff = self.pet_ff(p.get("type", ""), p.get("tier", a.tier), self.pet_level(p.get("tier", a.tier), float(p.get("exp", 0))))
            if p.get("heldItem") == "GREEN_BANDANA":
                ff += 4 * self.garden
            return ff
        if a.item_id == "GREEN_BANDANA":
            return 4.0 * self.garden
        st = self.stats.get(a.item_id, {})
        ff = st.get("ff", 0.0) + self.reforge_ff(a.modifier, a.tier)
        if a.item_id in LEVEL_BOOTS:
            ff += self.farming
        if kind_of(a.item_id) in ("helmet", "chestplate", "leggings", "boots") and a.item_id not in LEVEL_BOOTS:
            ff += 2.0 * int(a.enchants.get("pesterminator", 0) or 0)
        return ff

    def usable(self, a: Auction) -> bool:
        st = self.stats.get(a.item_id, {})
        return st.get("farming", 0) <= self.farming and st.get("garden", 0) <= self.garden

    def diy(self, a: Auction, kind_group: str):
        """Best 'apply this reforge stone yourself' upgrade for a listing: (stone id, extra cost, new ff) or None."""
        best = None
        cur = self.reforge_ff(a.modifier, a.tier)
        for sid in DIY_REFORGES.get(kind_group, ()):
            prod = self.products.get(sid)
            if sid not in self.stones or not prod or not prod.ask:
                continue
            mod, ffs, costs = self.stones[sid]
            gain = float(ffs.get(a.tier, 0) or 0) - cur
            if gain <= 0:
                continue
            extra = prod.ask + float(costs.get(a.tier, 0) or 0)
            ff = self.ff(a) + gain
            score = (a.price + extra) / ff
            if best is None or score < best[3]:
                best = (sid, extra, ff, score, mod)
        return best


@dataclass
class Pick:
    auction: Auction
    kind: str
    ff: float
    cost: float                    # price + any DIY reforge
    usable: bool
    diy: tuple | None = None       # (stone id, stone + apply cost, reforge name)
    dupes: int = 0                 # more listings just like this one

    @property
    def per_ff(self) -> float:
        return self.cost / self.ff if self.ff > 0 else float("inf")

    def payback_h(self, per_ff_hour: float = COINS_PER_FF_HOUR) -> float:
        return self.cost / (self.ff * per_ff_hour) if self.ff > 0 else float("inf")

    def to_json(self) -> dict:
        a = self.auction
        return {"uuid": a.uuid, "item_id": a.item_id, "name": a.name, "price": a.price, "ff": round(self.ff, 1),
                "cost": self.cost, "kind": self.kind, "label": self.label(), "diy": self.diy[0] if self.diy else "",
                "pet_item": a.pet.get("heldItem", "") if a.item_id == "PET" else ""}

    def label(self) -> str:
        a = self.auction
        if a.item_id == "PET":
            p = a.pet
            return f"{a.name} ({p.get('tier', a.tier).title()}{', ' + p.get('heldItem', '').replace('_', ' ').title() if p.get('heldItem') else ''})"
        bits = [a.name]
        if a.recomb:
            bits.append("recomb")
        if self.diy:
            bits.append(f"+ apply {self.diy[2].title()} yourself")
        return " ".join(bits)


def _wanted(raw: dict) -> bool:
    """Cheap pre-filter on the name before decoding item_bytes."""
    n = re.sub(r"§.", "", raw.get("item_name") or "")
    return raw.get("bin") and bool(re.search(
        r"(Farmhand|Haymaker|Sprout|Tater|Cropie|Squash|Fermento|Helianthus) (Helmet|Chestplate|Leggings|Boots)|"
        r"(Peony|Blossom|Pesthunter's) (Necklace|Cloak|Belt|Bracelet|Gloves)|Farmer Boots|Rancher's Boots|"
        r"Vacuum|Mooshroom Cow|Elephant|Green Bandana", n))


def shop(farming: int, garden: int, refresh: bool = False, include_unusable: bool = False,
         per_kind: int = 5) -> dict[str, list[Pick]]:
    """Best Farming Fortune per coin for every shopping-list slot. {kind: [Pick]} best first."""
    auctions = fetch_auctions(_wanted, refresh)
    model = Model(load_neu_constants(refresh), load_item_stats(refresh), load_bazaar(refresh)[0], farming, garden)
    by_kind: dict[str, list[Pick]] = {}
    now = time.time()
    for a in auctions:
        if not a.bin or a.end < now + 60:
            continue
        if a.item_id == "PET":
            if a.pet.get("type") not in FARM_PETS:
                continue
            kind = "pet"
        else:
            kind = kind_of(a.item_id)
            if not kind:
                continue
        ff = model.ff(a)
        if ff <= 0:
            continue
        ok = model.usable(a)
        if not ok and not include_unusable:
            continue
        picks = [Pick(a, kind, ff, a.price, ok)]
        group = ("armour" if kind in ("helmet", "chestplate", "leggings") or (kind == "boots" and a.item_id not in LEVEL_BOOTS)
                 else "equipment" if kind in ("necklace", "cloak", "belt", "gloves") else kind)
        d = model.diy(a, group)
        if d:
            sid, extra, ff2, _, mod = d
            picks.append(Pick(a, kind, ff2, a.price + extra, ok, (sid, extra, mod)))
        by_kind.setdefault(kind, []).extend(picks)
    for kind, ps in by_kind.items():
        ps.sort(key=lambda p: p.per_ff)
        seen, same, out = set(), {}, []
        for p in ps:                      # one line per auction (its better variant), identical listings merged
            if p.auction.uuid in seen:
                continue
            seen.add(p.auction.uuid)
            key = (p.label(), round(p.cost), round(p.ff, 1))
            if key in same:
                same[key].dupes += 1
                continue
            p.dupes = 0
            same[key] = p
            out.append(p)
            if len(out) >= per_kind:
                break
        by_kind[kind] = out
    return by_kind


def plan(picks: dict[str, list[Pick]], budget: float, have: set | None = None) -> list[Pick]:
    """At most one listing per slot, most Farming Fortune for the budget: start from the cheapest per FF in each slot,
    then keep taking the step (a new slot, or a better listing in a slot already chosen) with the best extra FF per
    extra coin until nothing more fits. `have`: slots you already filled (skipped)."""
    have = set(have or ())
    cands = {k: [p for p in ps if p.usable] for k, ps in picks.items() if k not in have}
    chosen: dict[str, Pick] = {}
    spent = 0.0
    while True:
        best = None
        for k, ps in cands.items():
            cur = chosen.get(k)
            if k == "pet item" and chosen.get("pet") and chosen["pet"].auction.pet.get("heldItem") == "GREEN_BANDANA":
                continue
            for p in ps:
                d_cost = p.cost - (cur.cost if cur else 0)
                d_ff = p.ff - (cur.ff if cur else 0)
                if d_ff <= 0 or spent + d_cost > budget:
                    continue
                rate = d_ff / max(d_cost, 1.0)
                if best is None or rate > best[0]:
                    best = (rate, k, p, d_cost)
        if best is None:
            break
        _, k, p, d_cost = best
        chosen[k] = p
        spent += d_cost
        if k == "pet" and p.auction.pet.get("heldItem") == "GREEN_BANDANA":
            chosen.pop("pet item", None)
            spent = sum(x.cost for x in chosen.values())
    return [chosen[k] for k in ORDER if k in chosen]


ORDER = ("pet", "helmet", "chestplate", "leggings", "boots", "necklace", "cloak", "belt", "gloves", "vacuum", "pet item")


def report(farming: int, garden: int, refresh: bool = False, include_unusable: bool = False, per_kind: int = 5,
           per_ff_hour: float = COINS_PER_FF_HOUR) -> list[Pick]:
    from .fmt import fmt
    picks = shop(farming, garden, refresh, include_unusable, per_kind)
    flat = []
    missing = [k for k in ORDER if k not in picks]
    print(f"Farming gear on the Auction House (BIN), Farming {farming}, Garden {garden}"
          f"{'' if not include_unusable else ', incl. gear you cannot use yet'}; 1 FF = {per_ff_hour:,.0f} coins/h")
    for kind in ORDER:
        ps = picks.get(kind)
        if not ps:
            continue
        print(f"\n== {kind}")
        for p in ps:
            flat.append(p)
            flag = "" if p.usable else "  (locked)"
            print(f"  [{len(flat):2}] {fmt(p.cost):>8}  {p.ff:6.1f} FF  {fmt(p.per_ff):>7}/FF  payback {p.payback_h(per_ff_hour):5.1f}h  "
                  f"{p.label()}{flag}{f'  (+{p.dupes} more at this price)' if p.dupes else ''}")
    if missing:
        print(f"\nNothing usable listed for: {', '.join(missing)} (try --all; some gear, e.g. Sprout, comes from NPCs)")
    return flat


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Farming gear on the AH by Farming Fortune per coin")
    ap.add_argument("--farming", type=int, default=None)
    ap.add_argument("--garden", type=int, default=4)
    ap.add_argument("--all", action="store_true", help="include gear your Farming/Garden level can't use yet")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--plan", default=None, metavar="BUDGET", help="best set of one item per slot for this budget, e.g. 10m")
    a = ap.parse_args(argv)
    if a.farming is None:
        from .unlocks import load_unlocks
        a.farming = load_unlocks().have("collection", "Farming") or 0   # skills are stored with the collections
    report(a.farming, a.garden, a.refresh, a.all, a.top)
    if a.plan:
        from .fmt import fmt, parse_amount
        budget = parse_amount(a.plan)
        chosen = plan(shop(a.farming, a.garden, False, False, max(a.top, 8)), budget)
        print(f"\nBest set for {fmt(budget)}:")
        for p in chosen:
            print(f"  {fmt(p.cost):>8}  +{p.ff:5.1f} FF  {p.kind:10} {p.label()}")
        tot, ff = sum(p.cost for p in chosen), sum(p.ff for p in chosen)
        print(f"  {fmt(tot):>8}  +{ff:5.1f} FF  total: about +{fmt(ff * COINS_PER_FF_HOUR)}/h, pays back in "
              f"{tot / max(ff * COINS_PER_FF_HOUR, 1):.0f}h of farming")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    main()
