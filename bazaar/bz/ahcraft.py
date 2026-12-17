"""Bazaar -> AH crafts: buy every ingredient on the Bazaar (buy orders), craft it, sell the product on the Auction House.
Read-only prototype scan (2026-12-17). Nothing here buys, crafts or lists.

    python -m bz.ahcraft                     scan: the best crafts right now
    python -m bz.ahcraft --all-unlocked      include recipes your account can't craft yet
    python -m bz.ahcraft --share 0.25        share of an item's daily AH sales you expect to win
    python -m bz.ahcraft --results           how the crafts \\bzauto made really sold (bazaar/ah_flips.json)

Why it can beat Bazaar-only crafts: the product sells on the AH, so it uses no Bazaar sell slot, and AH margins are
wider because fewer people bother (crafting, then listing, then waiting). Why it can lose: AH buyers are few,
so you sell one item at a time to whoever wants it today. The scan is built around that:

- Value of the product = what it reliably sells for: our own AH sales history (bz.ahflip collect) when it has
  MIN_SALES of the item, else Coflnet's median; never above the cheapest clean BIN listed now (minus an undercut).
  A crafted item is plain (no enchants, reforge or stars), so the low end is used (25th percentile x 1.35 cap).
- Proceeds = that price minus every AH seller fee (bz.ahflip.net: listing fee 1/2/2.5%, duration fee, 1% tax >1m).
- Cost = the ingredients at the top Bazaar buy order +0.1, plus the outbid chase measured from the trader's own
  fills (bz.execution). Instant-buy cost is shown too.
- Speed = sales per day x SHARE: the units a day you can sell by being the cheapest listing. Daily profit and the
  capital each craft ties up (ingredients filling + about a day on the AH) follow from that.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass, field

from . import ah, ahflip, execution
from .book import near_top_orders, walk
from .data import TICK, ingame_names, load_bazaar, load_items, load_recipes
from .engine import _rate_per_hour
from .unlocks import fmt_reqs, load_unlocks, split_recipes

SHARE = 0.25            # of an item's AH sales a day we expect to win (listed cheapest; others list too)
ORDER_SHARE = 0.05      # of an ingredient's instant-sell flow our buy order wins (as the Bazaar planner)
ORDER_CROWD = 10.0
MIN_PROFIT = 50_000     # per unit sold
MIN_ROI = 0.08          # AH risk (slow, few buyers): want more than a Bazaar flip
MIN_PER_DAY = 0.5       # sales a day: below this you may hold it for days
SUSPICIOUS_ROI = 3.0    # over 300% per craft is almost always bad recipe data or a soulbound/unsellable product
MAX_BUY_HOURS = 12      # ingredient buy orders slower than this: the order route is impractical
COFL_CALLS = 60         # Coflnet lookups per scan (cached 30 min)
AH_SLOTS = 14           # active auctions allowed (scripts/ahflip.py MAX_AUCTIONS), shared with AH snipes


@dataclass
class AhCraft:
    output: str
    name: str
    count: int                      # units per craft
    ingredients: dict
    requires: list
    locked: bool
    cost: float                     # per craft, buy orders (+ measured chase)
    cost_insta: float | None        # per craft, instant buy (walking the book for one day's batch)
    buy_hours: float                # buy orders: hours to fill one day's batch
    value: float                    # what one unit reliably sells for
    target: float                   # list price (value, capped by the cheapest BIN minus an undercut)
    lowest_bin: float | None
    listings: int                   # clean BIN listings of the item now (competition)
    per_day: float                  # AH sales a day of this item
    basis: str                      # "ours" | "coflnet"
    hours: int                      # listing duration
    proceeds: float                 # per unit after every AH fee
    flags: list = field(default_factory=list)

    @property
    def unit_cost(self) -> float:
        return self.cost / self.count

    @property
    def profit(self) -> float:      # per unit
        return self.proceeds - self.unit_cost

    @property
    def roi(self) -> float:
        return self.profit / self.unit_cost if self.unit_cost else 0.0

    @property
    def profit_insta(self) -> float | None:   # per unit, ingredients bought instantly (no Bazaar slots, no wait)
        return self.proceeds - self.cost_insta / self.count if self.cost_insta else None

    @property
    def units_day(self) -> float:
        return self.per_day * SHARE

    @property
    def daily_profit(self) -> float:
        return self.units_day * self.profit

    @property
    def capital(self) -> float:
        """Coins tied up on average: one day's units, from the first buy order until sold (~half a day listed)."""
        return max(1.0, self.units_day) * self.unit_cost * min(1.0, (self.buy_hours / 24 + 0.5))

    @property
    def roi_day(self) -> float:
        return self.daily_profit / self.capital if self.capital else 0.0


def covered_days(hist: ahflip.History) -> float:
    """Days the sales history really covers: the collector doesn't always run, so count 10-minute buckets that
    have any sale at all (the whole AH sells something every minute) instead of first-to-last."""
    buckets = {int(t // 600) for sales in hist.sales.values() for t, _ in sales}
    return len(buckets) * 600 / 86400


def batch_cost(r: dict, products: dict, crafts: int, chase) -> tuple[float, float | None, float] | None:
    """-> (order cost per craft, instant cost per craft or None, buy-order hours for the batch). None = no market."""
    order = 0.0
    insta = 0.0
    hours = 0.0
    for iid, q in r["ingredients"].items():
        p = products.get(iid)
        if not p or not p.bid or not p.ask:
            return None
        order += (p.bid + TICK) * (1 + chase(iid)) * q
        total = walk(p.asks, q * crafts)
        insta = None if insta is None or total is None else insta + total / crafts
        rate = _rate_per_hour(p.sold_week, ORDER_SHARE, near_top_orders(p.bids), ORDER_CROWD)
        hours = max(hours, q * crafts / rate) if rate > 0 else float("inf")
    return order, insta, hours


def candidates(products: dict, recipes: list[dict]) -> list[dict]:
    """Recipes whose product is NOT a Bazaar item (it sells on the AH) and whose ingredients all are."""
    out, seen = [], set()
    for r in recipes:
        o = r["output"]
        if o in products or ";" in o or o.startswith("PET") or not r["ingredients"]:
            continue
        if not all(i in products for i in r["ingredients"]):
            continue
        key = (o, r["count"], tuple(sorted(r["ingredients"].items())))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def scan(products, names, recipes, allowed_ids: set, market: ahflip.Market, hist: ahflip.History,
         cofl: ahflip.Cofl | None, chase=lambda i: 0.0) -> tuple[list[AhCraft], dict]:
    """-> (crafts that pass the filters, best first by daily profit; counts of why the rest were dropped)."""
    days = covered_days(hist)
    why = {"no Bazaar market": 0, "no AH sales": 0, "too few sales": 0, "unprofitable": 0, "slow buy orders": 0}
    pre = []
    for r in candidates(products, recipes):
        key = r["output"]
        n, _, med, p25 = hist.stats(key)
        low = market.lowest(key)
        per_day = n / days if days > 0 else 0.0
        value, basis = (ahflip.sale_value(med, p25), "ours") if n >= ahflip.MIN_SALES else (None, "")
        pre.append([r, key, low, value, basis, per_day])
    # Coflnet for the rest, most promising first (judged by the cheapest listing against the order cost)
    if cofl:
        def promise(row):
            r, key, low, value, basis, _ = row
            c = batch_cost(r, products, 1, chase)
            return -1e18 if not c or not low else ahflip.net(low.price) * r["count"] - c[0]
        for row in sorted((x for x in pre if x[3] is None), key=promise, reverse=True):
            got = cofl.get(row[1])
            if got:
                row[3], row[4], row[5] = got[0], "coflnet", got[1]
    out = []
    for r, key, low, value, basis, per_day in pre:
        if value is None:
            why["no AH sales"] += 1
            continue
        if per_day < MIN_PER_DAY:
            why["too few sales"] += 1
            continue
        crafts = max(1, math.ceil(per_day * SHARE / r["count"]))
        c = batch_cost(r, products, crafts, chase)
        if c is None:
            why["no Bazaar market"] += 1
            continue
        target = min(value, low.price - max(1.0, low.price * ahflip.UNDERCUT)) if low else value
        hours = ahflip.pick_duration(per_day * SHARE)
        a = AhCraft(key, names.get(key, key), r["count"], dict(r["ingredients"]), r.get("requires") or [],
                    key not in allowed_ids, c[0], c[1], c[2], value, target, low.price if low else None,
                    len(market.by_key.get(key, ())), per_day, basis, hours, ahflip.net(target, hours))
        if a.buy_hours > MAX_BUY_HOURS:
            why["slow buy orders"] += 1
            continue
        if a.profit < MIN_PROFIT or a.roi < MIN_ROI:
            why["unprofitable"] += 1
            continue
        if a.roi > SUSPICIOUS_ROI:
            a.flags.append("CHECK")          # bad recipe data, or a product you can't sell (soulbound)
        if not low:
            a.flags.append("NO-LISTING")      # nobody lists it right now: the value is history only
        if low and low.price < value * 0.8:
            a.flags.append("UNDERCUT")        # listed well under its usual price: the market is falling or flooded
        out.append(a)
    out.sort(key=lambda a: a.daily_profit, reverse=True)
    return out, why


def _f(n) -> str:
    if n is None:
        return "-"
    for d, s in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if abs(n) >= d:
            return f"{n / d:.2f}{s}" if abs(n) < 10 * d else f"{n / d:.1f}{s}"
    return f"{n:.0f}"


def results(items) -> str:
    """Crafts the trader made (AH ledger entries with src=craft): realised vs planned."""
    cr = [it for it in items if it.get("src") == "craft"]
    if not cr:
        return "No AH crafts yet (\\bzauto max / run ... ah <cap> makes them)."
    sold = [it for it in cr if it.get("status") == "sold"]
    out = [f"{len(cr)} crafted: {len(sold)} sold, {sum(1 for it in cr if it.get('status') == 'listed')} listed, "
           f"{sum(1 for it in cr if it.get('status') == 'bought')} waiting to be listed"]
    if sold:
        prof = sum(ahflip.net(it["sold_price"], it.get("listed_hours", 48)) - it["cost"] for it in sold)
        plan = sum(it.get("plan_proceeds", 0) - it["cost"] for it in sold if it.get("plan_proceeds"))
        hrs = sorted((it["sold_at"] - it["bought_at"]) / 3600 for it in sold if it.get("sold_at"))
        out.append(f"realised {_f(prof)} after fees (planned {_f(plan)}); median {hrs[len(hrs) // 2]:.1f} h from "
                   f"crafted to sold" if hrs else f"realised {_f(prof)}")
    by = {}
    for it in cr:
        by.setdefault(it["name"], []).append(it)
    for name, its in sorted(by.items(), key=lambda kv: -len(kv[1])):
        s_ = [it for it in its if it.get("status") == "sold"]
        p = sum(ahflip.net(it["sold_price"], it.get("listed_hours", 48)) - it["cost"] for it in s_)
        out.append(f"  {name[:30]:30} made {len(its):3}  sold {len(s_):3}  profit {_f(p):>8}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bazaar -> AH craft scan (read-only)")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--all-unlocked", action="store_true", help="ignore collection/slayer requirements")
    ap.add_argument("--unlocks", default=None)
    ap.add_argument("--share", type=float, default=SHARE, help=f"share of daily AH sales you win (default {SHARE})")
    ap.add_argument("--no-cofl", action="store_true")
    ap.add_argument("--no-execution", action="store_true", help="don't add the measured buy-order chase")
    ap.add_argument("--results", action="store_true", help="how the trader's AH crafts really sold")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if a.results:
        print(results(ahflip.Ledger().items))
        return
    globals()["SHARE"] = a.share

    products, _ = load_bazaar()
    names, _ = load_items()
    recipes = load_recipes()
    allowed, _ = split_recipes(recipes, load_unlocks(a.unlocks, a.all_unlocked))
    allowed_ids = {r["output"] for r in allowed}
    chase = lambda i: 0.0
    if not a.no_execution:
        shown = dict(names)
        ingame_names(shown, products)
        adj = execution.load(shown).adjustments(shown)
        chase = lambda i: (adj.get(i) or adj.get("*") or (0.0, 0.0))[0]

    neu = ah.load_neu_constants()
    hist = ahflip.History()
    hist.update(neu, force=True)
    mk = ahflip.Market(neu)
    t0 = time.time()
    print("(reading every active auction, ~1 min)", file=sys.stderr)
    n = mk.refresh()
    cofl = None if a.no_cofl else ahflip.Cofl(limit=COFL_CALLS)
    rows, why = scan(products, names, recipes, allowed_ids, mk, hist, cofl, chase)
    if cofl:
        cofl.save()
    cands = len(candidates(products, recipes))
    print(f"{cands} recipes make an AH item from Bazaar ingredients | {n:,} BIN listings read in "
          f"{time.time() - t0:.0f}s | our sales history covers {covered_days(hist) * 24:.1f} h "
          f"| share of AH sales {SHARE:.0%}")
    print("dropped: " + ", ".join(f"{k} {v}" for k, v in why.items()) + "\n")
    usable = [x for x in rows if not x.locked or a.all_unlocked]
    locked = [x for x in rows if x.locked and not a.all_unlocked]
    hdr = (f"{'#':>2} {'item':30} {'cost':>8} {'sells':>8} {'profit':>8} {'ROI':>5} {'insta':>8} {'sales/d':>8} "
           f"{'list':>4} {'buy':>5} {'/day':>7} {'capital':>8}  flags")
    print(hdr)
    for i, x in enumerate(usable[:a.top], 1):
        print(f"{i:>2} {x.name[:30]:30} {_f(x.unit_cost):>8} {_f(x.target):>8} {_f(x.profit):>8} {x.roi:5.0%} "
              f"{_f(x.profit_insta):>8} {x.per_day:6.1f}{'c' if x.basis == 'coflnet' else ' '} {x.listings:4} "
              f"{x.buy_hours:4.1f}h {_f(x.daily_profit):>7} {_f(x.capital):>8}  {' '.join(x.flags)}")
    top = [x for x in usable if "CHECK" not in x.flags]
    best = top[:AH_SLOTS]
    print(f"\nBest {len(best)} (one AH listing each, all {AH_SLOTS} slots, no CHECK rows): "
          f"~{_f(sum(x.daily_profit for x in best))}/day on ~{_f(sum(x.capital for x in best))} of capital "
          f"(instant-buying the ingredients: ~{_f(sum(x.units_day * (x.profit_insta or 0) for x in best))}/day, "
          f"no Bazaar slots)")
    print(f"All {len(top)} usable crafts, if listing slots didn't bind: ~{_f(sum(x.daily_profit for x in top))}/day")
    if locked:
        print(f"\nLocked ({len(locked)}; best few), what they'd need:")
        for x in locked[:8]:
            print(f"   {x.name[:30]:30} {_f(x.daily_profit):>7}/day  ROI {x.roi:4.0%}  needs {fmt_reqs(x.requires)}")
    print("\ncost = ingredients by buy order (+ measured chase) per unit; sells = list price (<= cheapest BIN, <= "
          "what it reliably sells for); profit after AH fees (insta = ingredients bought instantly); sales/d: c = Coflnet, else our history; list = clean "
          "BINs now; buy = order fill time for a day's batch; /day = sales/d x share x profit. These are estimates "
          "at a guessed share: measure real sales before scaling up.")


if __name__ == "__main__":
    main()
