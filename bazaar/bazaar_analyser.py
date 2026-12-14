#!/usr/bin/env python3
"""Hypixel SkyBlock Bazaar margin analyser (read-only, no API key needed).

Finds:
  flips   order flips: buy order just above the best bid, then a sell offer just below the best ask
  crafts  craft flips: buy the ingredients, craft, sell the product
  item    order book, volumes and recipes for one product

Data sources:
  Bazaar   https://api.hypixel.net/v2/skyblock/bazaar             (live, public, keyless)
  Names    https://api.hypixel.net/v2/resources/skyblock/items    (cached 24h)
  Recipes  NotEnoughUpdates-REPO on GitHub                         (cached 7 days)

Examples:
  python bazaar_analyser.py flips --capital 300m --top 30
  python bazaar_analyser.py crafts --buy instant --sell instant
  python bazaar_analyser.py item ENCHANTED_DIAMOND
  python bazaar_analyser.py flips --watch 60
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

BAZAAR_URL = "https://api.hypixel.net/v2/skyblock/bazaar"
ITEMS_URL = "https://api.hypixel.net/v2/resources/skyblock/items"
NEU_ZIP_URL = "https://codeload.github.com/NotEnoughUpdates/NotEnoughUpdates-REPO/zip/refs/heads/master"
USER_AGENT = "bazaar-analyser/1.0"
CACHE_DIR = Path(__file__).resolve().parent / ".cache"
TICK = 0.1  # smallest Bazaar price step
DAY_S = 86400


# ---------------------------------------------------------------- data loading

def http_get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def cached_json(name: str, max_age_s: float, producer, refresh: bool = False):
    """Return producer() output, cached in .cache/<name>. Falls back to a stale cache if fetching fails."""
    path = CACHE_DIR / name
    fresh = path.exists() and time.time() - path.stat().st_mtime < max_age_s
    if fresh and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = producer()
    except Exception as e:  # network down, API error...
        if path.exists():
            print(f"warning: couldn't refresh {name} ({e}); using cached copy", file=sys.stderr)
            return json.loads(path.read_text(encoding="utf-8"))
        raise
    CACHE_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


@dataclass
class Product:
    id: str
    bid: float | None       # highest buy order  = what an instant-sell gets you
    ask: float | None       # lowest sell offer  = what an instant-buy costs you
    bid_orders: int         # number of competing buy orders
    ask_orders: int         # number of competing sell offers
    sold_week: int          # units instant-SOLD in 7d  -> rate buy orders get filled
    bought_week: int        # units instant-BOUGHT in 7d -> rate sell offers get filled
    bids: list = field(default_factory=list, repr=False)   # top buy-order levels
    asks: list = field(default_factory=list, repr=False)   # top sell-offer levels


def parse_bazaar(raw: dict) -> dict[str, Product]:
    # NB Hypixel's naming is inverted from the trader's view:
    #   sell_summary = BUY ORDERS (highest first), buy_summary = SELL OFFERS (lowest first);
    #   quick_status.sell* fields describe buy orders, buy* fields describe sell offers.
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
            bids=bids[:10],
            asks=asks[:10],
        )
    return out


def load_bazaar(refresh: bool = False) -> tuple[dict[str, Product], float]:
    raw = cached_json("bazaar.json", 20, lambda: json.loads(http_get(BAZAAR_URL)), refresh)
    return parse_bazaar(raw), raw.get("lastUpdated", 0) / 1000


_COLOR = re.compile("§.")


def load_names(refresh: bool = False) -> dict[str, str]:
    def produce():
        items = json.loads(http_get(ITEMS_URL)).get("items", [])
        return {i["id"]: _COLOR.sub("", i.get("name", i["id"])) for i in items if "id" in i}
    try:
        names = cached_json("names.json", DAY_S, produce, refresh)
    except Exception as e:
        print(f"warning: no item names ({e}); showing IDs", file=sys.stderr)
        names = {}
    return NameMap(names)


class NameMap(dict):
    """Item names; IDs missing from the API become title case (SHARD_POWER_DRAGON -> Shard Power Dragon)."""
    def get(self, key, default=None):
        return super().get(key) or key.replace("_", " ").title()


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


def parse_recipes_from_zip(zip_bytes: bytes) -> list[dict]:
    """Extract crafting-table recipes from the NEU repo zip: [{output, count, ingredients{id: qty}}]."""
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
                if not ings or not output:
                    continue
                count = int(r.get("count") or 1)
                key = (output, count, tuple(sorted(ings.items())))
                if key not in seen:
                    seen.add(key)
                    recipes.append({"output": output, "count": count, "ingredients": ings})
    return recipes


def load_recipes(refresh: bool = False) -> list[dict]:
    def produce():
        print("(downloading recipe data, ~23 MB; cached for 7 days)", file=sys.stderr)
        return parse_recipes_from_zip(http_get(NEU_ZIP_URL, 180))
    return cached_json("recipes.json", 7 * DAY_S, produce, refresh)


# ---------------------------------------------------------------- analysis

@dataclass
class Flip:
    id: str
    name: str
    buy_at: float
    sell_at: float
    profit_unit: float
    margin_pct: float
    daily_units: float
    daily_coins: float
    competition: int
    est_units_day: float
    est_profit_day: float
    flag: str


def compute_flips(products: dict[str, Product], names: dict[str, str], *, tax: float, share: float,
                  capital: float, min_daily_coins: float = 0, min_price: float = 0,
                  max_price: float = float("inf"), search: str = "", suspicious_margin: float = 30,
                  show_suspicious: bool = True) -> list[Flip]:
    flips = []
    for p in products.values():
        if p.bid is None or p.ask is None:
            continue
        buy_at = round(p.bid + TICK, 1)
        sell_at = round(p.ask - TICK, 1)
        if sell_at <= buy_at or not (min_price <= buy_at <= max_price):
            continue
        profit = sell_at * (1 - tax) - buy_at
        if profit <= 0:
            continue
        name = names.get(p.id, p.id)
        if search and search.lower() not in (name + " " + p.id).lower():
            continue
        daily = min(p.sold_week, p.bought_week) / 7      # both legs must fill
        daily_coins = daily * buy_at
        if daily_coins < min_daily_coins:
            continue
        units = min(daily * share, capital / buy_at)
        margin = 100 * profit / buy_at
        if margin > suspicious_margin and not show_suspicious:
            continue
        flips.append(Flip(p.id, name, buy_at, sell_at, profit, margin, daily, daily_coins,
                          p.bid_orders + p.ask_orders, units, units * profit,
                          "!" if margin > suspicious_margin else ""))
    return flips


@dataclass
class Craft:
    id: str
    name: str
    count: int
    ingredients: str
    cost: float
    revenue: float
    profit_craft: float
    roi_pct: float
    crafts_day: float
    est_profit_day: float
    instant_profit_craft: float
    flag: str


def compute_crafts(products: dict[str, Product], names: dict[str, str], recipes: list[dict], *,
                   tax: float, share: float, capital: float, buy_mode: str = "order", sell_mode: str = "offer",
                   min_profit_day: float = 0, search: str = "", suspicious_roi: float = 100,
                   show_suspicious: bool = True) -> list[Craft]:
    """buy_mode: 'order' (buy order at bid+0.1) | 'instant' (pay ask).
       sell_mode: 'offer' (sell offer at ask-0.1) | 'instant' (take bid)."""
    best: dict[str, Craft] = {}
    for r in recipes:
        out = products.get(r["output"])
        ings = r["ingredients"]
        if out is None or any(i not in products for i in ings):
            continue

        def cost_of(mode):
            total = 0.0
            for i, q in ings.items():
                ip = products[i]
                price = (ip.bid + TICK) if mode == "order" and ip.bid is not None else ip.ask
                if price is None:
                    return None
                total += q * price
            return total

        def revenue_of(mode):
            price = (out.ask - TICK) if mode == "offer" and out.ask is not None else out.bid
            return None if price is None else price * (1 - tax) * r["count"]

        cost, revenue = cost_of(buy_mode), revenue_of(sell_mode)
        if not cost or revenue is None:
            continue
        profit = revenue - cost
        if profit <= 0:
            continue
        name = names.get(out.id, out.id)
        if search and search.lower() not in (name + " " + out.id).lower():
            continue

        # Throughput: the slowest leg limits how many crafts per day can actually be filled.
        out_daily = (out.bought_week if sell_mode == "offer" else out.sold_week) / 7 / r["count"]
        ing_daily = min(((products[i].sold_week if buy_mode == "order" else products[i].bought_week) / 7 / q)
                        for i, q in ings.items())
        crafts_day = min(out_daily, ing_daily) * share
        crafts_day = min(crafts_day, capital / cost)
        profit_day = crafts_day * profit
        if profit_day < min_profit_day:
            continue

        ic, ir = cost_of("instant"), revenue_of("instant")
        instant_profit = (ir - ic) if ic and ir is not None else 0.0
        roi = 100 * profit / cost
        if roi > suspicious_roi and not show_suspicious:
            continue
        ing_text = ", ".join(f"{q}x {names.get(i, i)}" for i, q in sorted(ings.items(), key=lambda kv: -kv[1]))
        c = Craft(out.id, name, r["count"], ing_text, cost, revenue, profit, roi, crafts_day, profit_day,
                  instant_profit, "!" if roi > suspicious_roi else "")
        if out.id not in best or c.est_profit_day > best[out.id].est_profit_day:
            best[out.id] = c        # keep the best recipe per product
    return list(best.values())


# ---------------------------------------------------------------- output

def parse_amount(text: str) -> float:
    """'300m' -> 300_000_000; '1.5b', '250k', '12345' also accepted."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([kmb]?)\s*", text.lower())
    if not m:
        raise argparse.ArgumentTypeError(f"bad amount: {text!r} (try 300m, 1.5b, 250k)")
    return float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2)]


def fmt(n: float) -> str:
    a = abs(n)
    for div, suf in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if a >= div:
            return f"{n / div:.2f}{suf}"
    return f"{n:.1f}"


def fmt_price(n: float) -> str:
    """Prices need full precision when small (a 0.1 step matters); abbreviate big ones."""
    return f"{n:,.1f}" if abs(n) < 100_000 else fmt(n)


def print_table(headers: list[str], rows: list[list[str]], right_from: int = 1) -> None:
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    def line(cells):
        return "  ".join(c.rjust(w) if i >= right_from else c.ljust(w) for i, (c, w) in enumerate(zip(cells, widths)))
    print(line(headers))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(line(r))


def trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "~"


def write_csv(path: str, rows: list) -> None:
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(rows[0])))
        w.writeheader()
        w.writerows(asdict(r) for r in rows)
    print(f"wrote {len(rows)} rows to {path}")


def header(updated: float, a) -> None:
    age = time.time() - updated if updated else 0
    print(f"Bazaar data from {time.strftime('%H:%M:%S', time.localtime(updated))} ({age:.0f}s old) | "
          f"tax {a.tax:g}% | capital {fmt(a.capital)} | assumed market share {a.share:g}%\n")


def cmd_flips(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names = load_names(a.refresh)
    flips = compute_flips(products, names, tax=a.tax / 100, share=a.share / 100, capital=a.capital,
                          min_daily_coins=a.min_daily_coins, min_price=a.min_price, max_price=a.max_price,
                          search=a.search, show_suspicious=a.show_suspicious)
    key = {"profit": lambda f: f.est_profit_day, "margin": lambda f: f.margin_pct,
           "unit": lambda f: f.profit_unit, "volume": lambda f: f.daily_coins}[a.sort]
    flips.sort(key=key, reverse=True)
    header(updated, a)
    shown = flips[: a.top]
    print_table(
        ["#", "Item", "Buy order", "Sell offer", "Profit/u", "Margin", "Vol/day", "Coins/day", "Orders", "Units/day", "Est profit/day"],
        [[str(i + 1), trunc(f.name, 30) + f.flag, fmt_price(f.buy_at), fmt_price(f.sell_at), fmt_price(f.profit_unit),
          f"{f.margin_pct:.1f}%", fmt(f.daily_units), fmt(f.daily_coins), str(f.competition),
          fmt(f.est_units_day), fmt(f.est_profit_day)] for i, f in enumerate(shown)],
        right_from=2)
    print(f"\n{len(flips)} profitable flips after filters." + (" '!' = margin over 30%: often thin or manipulated, check before buying."
          if a.show_suspicious else " Margins over 30% are hidden (usually dead or manipulated markets); --show-suspicious shows them."))
    print("Est profit/day = min(daily volume x share, capital / price) x profit per unit. A rough ceiling, not a promise.")
    if a.csv:
        write_csv(a.csv, flips)


def cmd_crafts(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names = load_names(a.refresh)
    recipes = load_recipes(a.refresh)
    crafts = compute_crafts(products, names, recipes, tax=a.tax / 100, share=a.share / 100, capital=a.capital,
                            buy_mode=a.buy, sell_mode=a.sell, min_profit_day=a.min_profit_day, search=a.search,
                            show_suspicious=a.show_suspicious)
    key = {"profit": lambda c: c.est_profit_day, "roi": lambda c: c.roi_pct,
           "unit": lambda c: c.profit_craft}[a.sort]
    crafts.sort(key=key, reverse=True)
    header(updated, a)
    print(f"Buying ingredients by {'BUY ORDER' if a.buy == 'order' else 'INSTANT BUY'}, "
          f"selling by {'SELL OFFER' if a.sell == 'offer' else 'INSTANT SELL'}.\n")
    print_table(
        ["#", "Product", "Ingredients (per craft)", "Cost", "Revenue", "Profit/craft", "ROI", "Crafts/day", "Est profit/day", "Instant-both"],
        [[str(i + 1), trunc(c.name, 28) + c.flag + (f" x{c.count}" if c.count > 1 else ""), trunc(c.ingredients, 38),
          fmt(c.cost), fmt(c.revenue), fmt(c.profit_craft), f"{c.roi_pct:.1f}%", fmt(c.crafts_day),
          fmt(c.est_profit_day), fmt(c.instant_profit_craft)] for i, c in enumerate(crafts[: a.top])],
        right_from=3)
    print(f"\n{len(crafts)} profitable crafts." + (" '!' = ROI over 100%: probably a recipe-data issue, a locked recipe or a dead market."
          if a.show_suspicious else " ROI over 100% is hidden (usually bad data or dead markets); --show-suspicious shows them."))
    print("Recipes come from the NEU repo; many need a collection unlock. 'Instant-both' = profit per craft if you "
          "instant-buy and instant-sell (fast but thin).")
    if a.csv:
        write_csv(a.csv, crafts)


def cmd_item(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names = load_names(a.refresh)
    pid = a.product_id.upper()
    if pid not in products:
        matches = [p for p in products if a.product_id.lower() in (p + " " + names.get(p, "")).lower()]
        if len(matches) == 1:
            pid = matches[0]
        else:
            print(f"No product '{a.product_id}'." + (f" Did you mean: {', '.join(matches[:15])}" if matches else ""))
            return
    p = products[pid]
    header(updated, a)
    print(f"{names.get(pid, pid)}  [{pid}]")
    print(f"  instant-buy (lowest offer): {fmt_price(p.ask) if p.ask else '-'}   instant-sell (highest order): {fmt_price(p.bid) if p.bid else '-'}")
    print(f"  7d instant-bought: {fmt(p.bought_week)}   7d instant-sold: {fmt(p.sold_week)}   "
          f"buy orders: {p.bid_orders}   sell offers: {p.ask_orders}\n")
    def level(side, i):
        if i >= len(side):
            return ["", "", ""]
        return [fmt_price(side[i]["pricePerUnit"]), fmt(side[i]["amount"]), str(side[i]["orders"])]
    depth = max(len(p.bids[:5]), len(p.asks[:5]))
    print_table(["Buy orders (price)", "amount", "orders", "Sell offers (price)", "amount ", "orders "],
                [level(p.bids, i) + level(p.asks, i) for i in range(depth)], right_from=0)
    f = compute_flips({pid: p}, names, tax=a.tax / 100, share=a.share / 100, capital=a.capital)
    print("\nFlip: " + (f"buy order {fmt_price(f[0].buy_at)} -> sell offer {fmt_price(f[0].sell_at)} = {fmt_price(f[0].profit_unit)}/unit "
                         f"({f[0].margin_pct:.2f}%) after tax" if f else "no profitable spread right now"))
    if a.recipes:
        recipes = load_recipes(a.refresh)
        for mode in (("order", "offer"), ("instant", "instant")):
            c = compute_crafts(products, names, [r for r in recipes if r["output"] == pid], tax=a.tax / 100,
                               share=a.share / 100, capital=a.capital, buy_mode=mode[0], sell_mode=mode[1])
            for x in c:
                print(f"Craft ({mode[0]}/{mode[1]}): {x.ingredients} -> cost {fmt(x.cost)}, "
                      f"revenue {fmt(x.revenue)}, profit {fmt(x.profit_craft)} ({x.roi_pct:.1f}%)")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--tax", type=float, default=1.25, help="Bazaar sell tax %% (default 1.25; lower with the Bazaar Flipper upgrade)")
    common.add_argument("--capital", type=parse_amount, default=parse_amount("300m"), help="coins available, e.g. 300m (default 300m)")
    common.add_argument("--share", type=float, default=5, help="%% of daily volume you expect to capture (default 5)")
    common.add_argument("--refresh", action="store_true", help="ignore caches and re-download")
    common.add_argument("--watch", type=int, default=0, metavar="SECONDS", help="re-run every N seconds (min 20)")

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("flips", parents=[common], help="buy-order/sell-offer flips")
    f.add_argument("--top", type=int, default=25)
    f.add_argument("--sort", choices=["profit", "margin", "unit", "volume"], default="profit")
    f.add_argument("--min-daily-coins", type=parse_amount, default=parse_amount("10m"),
                   help="skip items trading less than this many coins/day (default 10m)")
    f.add_argument("--min-price", type=parse_amount, default=0)
    f.add_argument("--max-price", type=parse_amount, default=float("inf"))
    f.add_argument("--search", default="", help="only items whose name/ID contains this text")
    f.add_argument("--csv", help="also write all results to this CSV file")
    f.add_argument("--show-suspicious", action="store_true", help="include margins over 30%% (usually dead/manipulated)")
    f.set_defaults(func=cmd_flips)

    c = sub.add_parser("crafts", parents=[common], help="craft flips (ingredients -> product)")
    c.add_argument("--top", type=int, default=25)
    c.add_argument("--sort", choices=["profit", "roi", "unit"], default="profit")
    c.add_argument("--buy", choices=["order", "instant"], default="order", help="how ingredients are bought (default order)")
    c.add_argument("--sell", choices=["offer", "instant"], default="offer", help="how the product is sold (default offer)")
    c.add_argument("--min-profit-day", type=parse_amount, default=parse_amount("100k"))
    c.add_argument("--search", default="")
    c.add_argument("--csv")
    c.add_argument("--show-suspicious", action="store_true", help="include ROI over 100%% (usually bad data/dead markets)")
    c.set_defaults(func=cmd_crafts)

    i = sub.add_parser("item", parents=[common], help="order book + flip/craft math for one product")
    i.add_argument("product_id", help="e.g. ENCHANTED_DIAMOND (partial names work if unique)")
    i.add_argument("--no-recipes", dest="recipes", action="store_false", help="skip recipe lookup")
    i.set_defaults(func=cmd_item)
    return ap


def main(argv=None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    a = build_parser().parse_args(argv)
    if not a.watch:
        a.func(a)
        return
    interval = max(20, a.watch)
    try:
        while True:
            print("\033[2J\033[H", end="")
            a.func(a)
            a.refresh = False  # names/recipes are long-lived; the 20s bazaar cache keeps prices live
            print(f"\n(refreshing every {interval}s, Ctrl+C to stop)")
            time.sleep(interval)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
