"""Fetching + caching + parsing: Bazaar prices, item names/NPC prices, recipes, current mayor."""
from __future__ import annotations

import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

BAZAAR_URL = "https://api.hypixel.net/v2/skyblock/bazaar"
ITEMS_URL = "https://api.hypixel.net/v2/resources/skyblock/items"
ELECTION_URL = "https://api.hypixel.net/v2/resources/skyblock/election"
NEU_ZIP_URL = "https://codeload.github.com/NotEnoughUpdates/NotEnoughUpdates-REPO/zip/refs/heads/master"
USER_AGENT = "bazaar-analyser/2.0"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
TICK = 0.1          # smallest Bazaar price step
DAY_S = 86400


def http_get(url: str, timeout: int = 60, retries: int = 2) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise RuntimeError("unreachable")


def cached_json(name: str, max_age_s: float, producer, refresh: bool = False):
    """producer() output cached in .cache/<name>; falls back to a stale cache if fetching fails."""
    path = CACHE_DIR / name
    fresh = path.exists() and time.time() - path.stat().st_mtime < max_age_s
    if fresh and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = producer()
    except Exception as e:
        if path.exists():
            print(f"warning: couldn't refresh {name} ({e}); using cached copy", file=sys.stderr)
            return json.loads(path.read_text(encoding="utf-8"))
        raise
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


# ------------------------------------------------------------------ bazaar

@dataclass
class Product:
    id: str
    bid: float | None       # highest buy order  = what an instant-sell gets you
    ask: float | None       # lowest sell offer  = what an instant-buy costs you
    bid_orders: int         # number of active buy orders (competition when buying by order)
    ask_orders: int         # number of active sell offers (competition when selling by offer)
    sold_week: int          # units instant-SOLD in 7d   -> the flow that fills BUY ORDERS
    bought_week: int        # units instant-BOUGHT in 7d -> the flow that fills SELL OFFERS
    bids: list = field(default_factory=list, repr=False)   # buy-order levels, best (highest) first
    asks: list = field(default_factory=list, repr=False)   # sell-offer levels, best (lowest) first


def parse_bazaar(raw: dict) -> dict[str, Product]:
    # Hypixel's naming is inverted from the trader's view:
    #   sell_summary = BUY ORDERS, buy_summary = SELL OFFERS;
    #   quick_status.sell* describe buy orders / instant sells, buy* describe sell offers / instant buys.
    if not raw.get("success"):
        raise RuntimeError(f"Bazaar API returned failure: {raw.get('cause', raw)}")
    out = {}
    for pid, p in raw["products"].items():
        qs = p.get("quick_status") or {}
        bids = p.get("sell_summary") or []
        asks = p.get("buy_summary") or []
        out[pid] = Product(
            id=pid,
            bid=bids[0]["pricePerUnit"] if bids else None,
            ask=asks[0]["pricePerUnit"] if asks else None,
            bid_orders=int(qs.get("sellOrders", 0)),
            ask_orders=int(qs.get("buyOrders", 0)),
            sold_week=int(qs.get("sellMovingWeek", 0)),
            bought_week=int(qs.get("buyMovingWeek", 0)),
            bids=bids,
            asks=asks,
        )
    return out


def load_bazaar(refresh: bool = False) -> tuple[dict[str, Product], float]:
    raw = cached_json("bazaar.json", 20, lambda: json.loads(http_get(BAZAAR_URL)), refresh)
    return parse_bazaar(raw), raw.get("lastUpdated", 0) / 1000


# ------------------------------------------------------------------ items

_COLOR = re.compile("§.")


_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}
_BOOK_ID = re.compile(r"^ENCHANTMENT_(.+)_(\d+)$")


class NameMap(dict):
    """Item names; IDs missing from the API become title case (SHARD_POWER_DRAGON -> Shard Power Dragon), and books
    get their in-game name (ENCHANTMENT_ULTIMATE_WISE_3 -> Ultimate Wise III)."""
    def get(self, key, default=None):
        name = super().get(key)
        if name:
            return name
        b = _BOOK_ID.match(key)
        if b and int(b.group(2)) in _ROMAN:
            return b.group(1).replace("_", " ").title() + " " + _ROMAN[int(b.group(2))]
        return key.replace("_", " ").title()


def load_items(refresh: bool = False) -> tuple[NameMap, dict[str, float]]:
    """-> (names, npc_sell_price by id)."""
    def produce():
        items = json.loads(http_get(ITEMS_URL)).get("items", [])
        return {
            "names": {i["id"]: _COLOR.sub("", i.get("name", i["id"])) for i in items if "id" in i},
            "npc": {i["id"]: i["npc_sell_price"] for i in items if i.get("npc_sell_price")},
        }
    try:
        d = cached_json("items.json", DAY_S, produce, refresh)
        return NameMap(d["names"]), d["npc"]
    except Exception as e:
        print(f"warning: no item metadata ({e}); showing IDs, no NPC floors", file=sys.stderr)
        return NameMap(), {}


# ------------------------------------------------------------------ mayor (tax multiplier)

@dataclass
class Mayor:
    name: str
    perks: list[str]
    tax_multiplier: float


def load_mayor(refresh: bool = False) -> Mayor | None:
    """Current mayor. Derpy's 'QUAD TAXES!!!' perk multiplies Bazaar tax by 4."""
    try:
        e = cached_json("election.json", 3600, lambda: json.loads(http_get(ELECTION_URL)), refresh)
    except Exception as ex:
        print(f"warning: couldn't read current mayor ({ex}); assuming normal tax", file=sys.stderr)
        return None
    return mayor_from_election(e)


def mayor_from_election(e: dict) -> Mayor:
    m = e.get("mayor") or {}
    perks = [p.get("name", "") for p in m.get("perks", []) if isinstance(p, dict)]
    minister = m.get("minister") or {}
    if isinstance(minister.get("perk"), dict):
        perks.append(minister["perk"].get("name", ""))
    quad = m.get("name", "").lower() == "derpy" or any("quad tax" in p.lower() for p in perks)
    return Mayor(m.get("name", "?"), perks, 4.0 if quad else 1.0)


# ------------------------------------------------------------------ recipes (NEU repo)

def parse_cell(cell: str) -> tuple[str, int] | None:
    if not cell:
        return None
    item, _, qty = cell.rpartition(":")
    if not item:            # no ":count" suffix
        item, qty = qty, "1"
    try:
        return item, int(float(qty))
    except ValueError:
        return None


SLAYER_CODES = {"EMAN": "Enderman", "ZOMBIE": "Zombie", "WOLF": "Wolf", "SPIDER": "Spider",
                "BLAZE": "Blaze", "VAMPIRE": "Vampire"}
ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def roman_to_int(text: str) -> int | None:
    text = text.strip().upper()
    if text.isdigit():
        return int(text)
    if not text or any(ch not in ROMAN for ch in text):
        return None
    total = 0
    for i, ch in enumerate(text):
        v = ROMAN[ch]
        total += -v if i + 1 < len(text) and ROMAN[text[i + 1]] > v else v
    return total


def parse_requirements(item: dict) -> list[list]:
    """What an NEU item file says you need before you can craft it.
    -> [["collection", "Sand", 7], ["slayer", "Enderman", 2], ["reputation", "Mage", 500], ["other", "<text>", 0]]"""
    reqs: list[list] = []
    text = re.sub(r"\u00a7.", "", item.get("crafttext") or "").strip()
    if text:
        m = re.match(r"Requires:?\s*(.+?)\s+([IVXLCDM]+|\d+)$", text)
        tier = roman_to_int(m.group(2)) if m else None
        if m and tier is not None:
            name = m.group(1).strip()
            if name.lower().endswith(" slayer"):
                reqs.append(["slayer", name[:-7].strip(), tier])
            else:
                reqs.append(["collection", name, tier])
        else:
            reqs.append(["other", text, 0])
    sr = item.get("slayer_req")
    if isinstance(sr, str) and "_" in sr:
        code, _, lvl = sr.rpartition("_")
        if lvl.isdigit():
            name = SLAYER_CODES.get(code, code.title())
            if not any(r[0] == "slayer" and r[1].lower() == name.lower() and r[2] >= int(lvl) for r in reqs):
                reqs.append(["slayer", name, int(lvl)])
    rr = item.get("reputation_req")
    if isinstance(rr, str) and ":" in rr:
        faction, _, amount = rr.partition(":")
        if amount.isdigit():
            reqs.append(["reputation", faction.title(), int(amount)])
    return reqs


def parse_recipes_from_zip(zip_bytes: bytes) -> list[dict]:
    """Crafting-table recipes from the NEU repo zip: [{output, count, ingredients{id: qty}, requires[...]}]."""
    recipes, seen = [], set()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for name in z.namelist():
            if "/items/" not in name or not name.endswith(".json"):
                continue
            try:
                d = json.loads(z.read(name))
            except ValueError:
                continue
            iid = d.get("internalname")
            candidates = []
            if isinstance(d.get("recipe"), dict):
                candidates.append(dict(d["recipe"], type="crafting"))
            candidates += [r for r in d.get("recipes") or [] if isinstance(r, dict)]
            for r in candidates:
                if r.get("type", "crafting") != "crafting":
                    continue
                ings: dict[str, int] = {}
                for row in "ABC":
                    for col in "123":
                        parsed = parse_cell(r.get(row + col, ""))
                        if parsed:
                            ings[parsed[0]] = ings.get(parsed[0], 0) + parsed[1]
                output = r.get("overrideOutputId") or iid
                if not ings or not output or output in ings:
                    continue
                count = int(r.get("count") or 1)
                key = (output, count, tuple(sorted(ings.items())))
                if key not in seen:
                    seen.add(key)
                    recipes.append({"output": output, "count": count, "ingredients": ings,
                                    "requires": parse_requirements(d)})
    return recipes


def load_recipes(refresh: bool = False) -> list[dict]:
    def produce():
        print("(downloading recipe data, ~23 MB; cached for 7 days)", file=sys.stderr)
        return parse_recipes_from_zip(http_get(NEU_ZIP_URL, 180))
    return cached_json("recipes_v2.json", 7 * DAY_S, produce, refresh)   # v2 = with requirements


_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}


def ingame_names(names: dict, products) -> None:
    """Fix (in place) the item names the API gets wrong vs what the game shows in menus and chat:
    shards aren't in the items API ("<Name> Shard"), "Essence Ice" is "Ice Essence", and
    "Enchantment Smarty Pants 1" is "Smarty Pants I"."""
    for pid in products:
        if pid.startswith("SHARD_") and (pid not in names or names.get(pid).startswith("Shard ")):
            names[pid] = pid[6:].replace("_", " ").title() + " Shard"
        if pid.startswith("ESSENCE_"):
            names[pid] = pid[8:].replace("_", " ").title() + " Essence"
        book = re.match(r"ENCHANTMENT_(.+)_(\d+)$", pid)
        if book and int(book.group(2)) in _ROMAN:
            names[pid] = book.group(1).replace("_", " ").title() + " " + _ROMAN[int(book.group(2))]
