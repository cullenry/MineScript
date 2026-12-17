"""Opportunity model: enumerate flips/craft routes, size a batch to capital + market limits, price it, score it.

Vocabulary
  bid  = highest buy order;  ask = lowest sell offer.
  buy legs:  "order"   -> place a buy order at (real top bid + 0.1); fills from other players' INSTANT SELLS (sold_week)
             "instant" -> eat sell offers from the cheapest up (depth-weighted price), fills now
  sell legs: "offer"   -> place a sell offer at (real top ask - 0.1); fills from other players' INSTANT BUYS (bought_week)
             "instant" -> dump into buy orders from the highest down (depth-weighted), fills now
  Tax applies only to selling (offers and instant sells), never to buying.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .book import depth, near_top_orders, true_top, walk
from .data import TICK, Product
from .history import Trend


@dataclass
class Settings:
    tax: float = 0.0125              # effective sell tax (base x mayor multiplier)
    share: float = 0.05              # fraction of an item's market flow you'd win with no competition...
    crowd: float = 10.0              # ...shrunk by crowd/(crowd + rivals within 1% of the best price): 10 rivals halves it
    max_hours: float = 12.0          # a cycle (fill buys + craft + fill sells) must fit in this
    max_week_frac: float = 0.02      # each leg's quantity <= this fraction of its weekly flow (don't move the market)
    max_order_units: int = 71_680    # Hypixel cap per order (bigger legs need several orders/slots)
    slots: int = 14                  # concurrent Bazaar orders allowed on your account
    max_offer_value: float = 1e9     # total value of active sell offers allowed
    max_position_frac: float = 0.25  # no single position may use more than this share of capital
    risk_aversion: float = 0.5       # coins of profit given up per coin of 1-sigma price risk
    min_roi: float = 0.02            # ignore positions returning less than this per cycle (noise/undercut buffer)
    craft_hours: float = 0.15        # fixed hands-on time per craft batch (open menus, relist)
    inventory_units: int = 35 * 64   # items one inventory-load can claim (35 free slots x 64)
    secs_per_load: float = 20.0      # your time to claim + craft one inventory-load
    flip_hours: float = 0.1          # hands-on time per flip (claim + flip order)
    ghost_frac: float = 0.10         # a level must hold >= this share of your qty to count as the real top of book
    max_cycles_per_day: float = 4.0  # how many times a day you realistically re-run a position
    max_sell_hours: float | None = None  # size each batch so the SELL side (buyers' flow) clears it within this many hours
    multi_craft_units: int | None = None  # crafts with 2+ ingredients: a batch's ingredients must all fit in this many
                                          # item units at once (the auto-trader holds a whole set in one inventory)
    auto_crafted: frozenset = frozenset()  # items your Personal Compactor makes by itself: those steps need no clicks
    secs_per_click: float = 0.75     # one Quick Craft click = one craft (with the trader's human-like delays)
    secs_per_anvil: float = 3.0      # one anvil book combine: two books in, Combine, take the result
    chain_max_loads: float = 12.0    # multi-step crafts: raw items compressed on arrival may need this many loads
    upside_cap: float = 0.05         # never count on more than +5% price drift
    spike_z: float = 2.0             # live price this many std-devs above its 7d mean = spike
    crash_slope: float = -3.0        # %/day downtrend (with decent fit) that counts as crashing
    default_vol: float = 0.15        # assumed daily volatility when there's no history
    min_leg_coins_day: float = 5e6   # every leg needs this much real daily coin flow at OUR price (kills lowball-bait markets)
    max_flip_roi: float = 0.30       # flips above this per cycle are almost always broken/manipulated markets
    max_craft_roi: float = 1.00      # crafts above this are almost always bad recipe data or dead markets
    max_chain_roi: float = 5.00      # ...but raw-item compaction chains really do return 100-400%: raw items are dumped
                                     # in bulk (Ender Pearl 176M/week at 6.4). Inventory loads are what limit them.
    max_anvil_roi: float = 5.00      # anvil book combines (2x level N -> N+1, chains of them): bz/anvil.py already
                                     # screens out drop-only levels (table max, ROI_CAP, probe limit, refusals), and a
                                     # real combine can return 100-400% because few people bother (volume limits it)
    allow_suspicious: bool = False
    use_trends: bool = True
    # Measured execution costs (bz/execution.py, from the trader's own fills): {product id: (buy_adj, sell_adj)},
    # "*" = items never traded. An order buy is planned at quote x (1 + buy_adj) (outbid wars), an offer sale at
    # quote x (1 + sell_adj) (adverse selection + undercut wars). Empty = plan at the quoted spread.
    execution: dict = field(default_factory=dict)

    def exec_adj(self, pid: str) -> tuple:
        return self.execution.get(pid) or self.execution.get("*") or (0.0, 0.0)


@dataclass(frozen=True)
class Opportunity:
    kind: str                        # "flip" | "craft"
    output: str
    count: int                       # output units per craft (1 for flips)
    inputs: tuple                    # ((id, qty_per_craft), ...)  for a chain: the BOUGHT (leaf) items per final craft
    buy: str                         # "order" | "instant"
    sell: str                        # "offer" | "instant"
    steps: tuple = ()                # multi-step craft: intermediates crafted first, in order (deepest first):
                                     # ((intermediate id, crafts per final craft, units per craft, ((ing, qty), ...)), ...)
    final: tuple = ()                # multi-step craft: the final recipe's own ingredients ((id, qty), ...)

    @property
    def route(self) -> str:
        r = f"{'Order' if self.buy == 'order' else 'Insta'}->{'Offer' if self.sell == 'offer' else 'Insta'}"
        return r + (f" +{len(self.steps)} step" if self.steps else "")


@dataclass
class Position:
    opp: Opportunity
    name: str
    n: int                           # crafts (flips: units)
    units_out: int
    buy_prices: dict                 # input id -> price per unit to order at (instant: avg price paid)
    sell_price: float                # per output unit before tax: the price to list at (instant: avg received)
    cost: float
    revenue: float                   # after tax, at today's realistic price
    profit: float
    exp_profit: float                # after trend drift
    risk: float                      # 1-sigma coin risk over the holding period (capped by NPC floor)
    score: float                     # exp_profit - risk_aversion * risk   (what we rank and plan with)
    buy_hours: float
    sell_hours: float
    hours: float
    slots: int
    offer_value: float
    flags: list = field(default_factory=list)
    exp_sell: float = 0.0            # the sell price really expected after execution costs (revenue uses this)

    @property
    def roi(self) -> float:          # risk-adjusted return per cycle
        return self.score / self.cost if self.cost else 0.0

    def cycles_per_day(self, s: Settings) -> float:
        return min(24.0 / self.hours, s.max_cycles_per_day)

    def daily_roi(self, s: Settings) -> float:
        return self.roi * self.cycles_per_day(s)

    def daily_profit(self, s: Settings) -> float:
        return self.score * self.cycles_per_day(s)


def enumerate_opportunities(products: dict[str, Product], recipes: list[dict]) -> list[Opportunity]:
    opps = [Opportunity("flip", p.id, 1, ((p.id, 1),), "order", "offer")
            for p in products.values() if p.bid and p.ask]
    seen = set()
    for r in recipes:
        ings = tuple(sorted(r["ingredients"].items()))
        if r["output"] not in products or any(i not in products for i, _ in ings):
            continue
        key = (r["output"], r["count"], ings)
        if key in seen:
            continue
        seen.add(key)
        for buy in ("order", "instant"):
            for sell in ("offer", "instant"):
                opps.append(Opportunity("craft", r["output"], r["count"], ings, buy, sell))
    return opps


def _merge_steps(steps: list) -> tuple:
    """One step per intermediate (an intermediate needed in two branches is crafted once, in its first place)."""
    merged: dict = {}
    for mid, crafts, cnt, ings in steps:
        if mid in merged:
            merged[mid] = (mid, merged[mid][1] + crafts, cnt, ings)
        else:
            merged[mid] = (mid, crafts, cnt, ings)
    return tuple(merged.values())


def chain_footprint(inputs, steps, final) -> tuple[dict, set]:
    """Inventory use of a multi-step craft, per final craft. An item whose ONLY use is a one-ingredient step (raw ->
    enchanted) is compressed as soon as it arrives, so it never has to be held in full. Everything else (the inputs
    of multi-ingredient steps, and of the final craft) waits until its whole set is there.
    -> ({item: units per final craft that must be held at once}, {bought items that are compressed on arrival})"""
    units = dict(inputs)
    for mid, crafts, cnt, _ in steps:
        units[mid] = units.get(mid, 0) + crafts * cnt
    users: dict[str, list] = {}
    for mid, _, _, ings in list(steps) + [("", 1, 1, final)]:
        for ing, _ in ings:
            users.setdefault(ing, []).append(len(ings))
    compressed = {i for i, n in users.items() if all(k == 1 for k in n)}
    resting = {i: u for i, u in units.items() if i not in compressed}
    return resting, {i for i, _ in inputs if i in compressed}


CHAIN_DEPTH = 3         # crafting levels in a multi-step chain, the final craft included
CHAIN_MAX_LEAVES = 8     # bought items a chain may need (each is a buy order, so an order slot)


def enumerate_chains(products: dict[str, Product], recipes: list[dict], depth: int = CHAIN_DEPTH,
                     max_leaves: int = CHAIN_MAX_LEAVES) -> list[Opportunity]:
    """Multi-step crafts (buy-order -> sell-offer route only). Every item gets its cheapest source right now:
    a buy order (top bid +0.1) or crafting it from ITS cheapest sources, recursively up to `depth` levels. A
    product's chain is kept when at least one ingredient is crafted rather than bought (because that's cheaper, or
    because the ingredient isn't sold on the Bazaar at all). Its inputs are the bought (leaf) items per final craft.
    Intermediates must come out in whole crafts (needed qty divisible by the recipe's count)."""
    by_out: dict[str, list[dict]] = {}
    for r in recipes:
        by_out.setdefault(r["output"], []).append(r)

    def buy_price(i):
        p = products.get(i)
        return p.bid + TICK if p and p.bid and p.ask else None

    memo: dict = {}

    def cheapest(i, d):
        """-> (cost per unit, plan) where plan = None (buy it) or (recipe, [(ingredient, qty, subplan), ...])."""
        key = (i, d)
        if key in memo:
            return memo[key]
        best = (buy_price(i), None)
        if d > 0:
            for r in by_out.get(i, []):
                total, subs = 0.0, []
                for ing, q in r["ingredients"].items():       # (recipe cycles end at the depth limit)
                    c, sub = cheapest(ing, d - 1)
                    if c is None or (sub is not None and q % sub[0]["count"]):
                        break
                    total += c * q
                    subs.append((ing, q, sub))
                else:
                    c = total / r["count"]
                    if best[0] is None or c < best[0]:
                        best = (c, (r, subs))
        memo[key] = best
        return best

    def flatten(plan, mult, leaves, steps):
        """Walk a plan: leaves[id] += bought qty per final craft; steps get the intermediates, deepest first."""
        _, subs = plan
        for ing, q, sub in subs:
            if sub is None:
                leaves[ing] = leaves.get(ing, 0) + mult * q
            else:
                cnt = sub[0]["count"]
                crafts = mult * q // cnt
                flatten(sub, crafts, leaves, steps)
                steps.append((ing, crafts, cnt, tuple(sorted(sub[0]["ingredients"].items()))))

    opps, seen = [], set()
    for out, p in products.items():
        if not p.ask or out not in by_out:
            continue
        for r in by_out[out]:                             # each final recipe, its ingredients at their cheapest
            subs = []
            for ing, q in r["ingredients"].items():
                c, sub = cheapest(ing, depth - 1)
                if c is None or (sub is not None and q % sub[0]["count"]):
                    break
                subs.append((ing, q, sub))
            else:
                if all(sub is None for _, _, sub in subs):
                    continue                              # nothing crafted below: an ordinary one-step craft
                leaves, steps = {}, []
                flatten((r, subs), 1, leaves, steps)
                if len(leaves) > max_leaves or out in leaves or any(i not in products for i in leaves):
                    continue
                steps = _merge_steps(steps)
                key = (out, r["count"], tuple(sorted(leaves.items())), steps)
                if key in seen:
                    continue
                seen.add(key)
                opps.append(Opportunity("craft", out, r["count"], tuple(sorted(leaves.items())),
                                        "order", "offer", steps, tuple(sorted(r["ingredients"].items()))))
    return opps


@dataclass
class Context:
    products: dict
    names: dict
    npc: dict
    trends: dict
    settings: Settings


def _rate_per_hour(units_week: int, share: float, competitors: int = 0, crowd: float = 30.0) -> float:
    """Units/hour that would fill YOUR order: the side's flow x your share, diluted by how many rivals queue there."""
    return units_week / 168.0 * share * crowd / (crowd + max(0, competitors))


def _price(opp: Opportunity, ctx: Context, n: int):
    """Prices for a batch of n crafts. buy_prices and the quoted sell price are where the orders go; cost and the
    expected sell price include the measured execution costs (Settings.execution).
    -> (buy_prices, cost, expected sell price before tax, flags, quoted sell price) or None."""
    s, P = ctx.settings, ctx.products
    out = P[opp.output]
    units_out = n * opp.count
    buy_prices, cost, flags = {}, 0.0, []
    for iid, q in opp.inputs:
        p, qty = P[iid], n * q
        if opp.buy == "order":
            top = true_top(p.bids, s.ghost_frac * qty)
            if top is None:
                return None
            price = top + TICK
            paid = price * (1 + s.exec_adj(iid)[0])      # outbid wars: what an order buy really ends up paying
        else:
            total = walk(p.asks, qty)
            if total is None:
                return None
            price = paid = total / qty
        buy_prices[iid] = price
        cost += paid * qty
    if opp.sell == "offer":
        top = true_top(out.asks, s.ghost_frac * units_out)
        if top is None:
            return None
        sell = top - TICK
        tr = ctx.trends.get(out.id) if s.use_trends else None
        if tr is not None and tr.z_live("ask", out.ask or sell) > s.spike_z:
            flags.append("SPIKE")                      # today's ask is far above normal: assume it reverts
            sell = min(sell, tr.ask.median)
        quote = sell
        sell *= 1 + s.exec_adj(out.id)[1]              # adverse selection + undercut wars: what offers really get
    else:
        total = walk(out.bids, units_out)
        if total is None:
            return None
        sell = quote = total / units_out
    if opp.kind == "flip" and sell <= cost / units_out:
        return None
    return buy_prices, cost, sell, flags, quote


def _typical_profit(opp: Opportunity, ctx: Context, n: int, units_out: int) -> float | None:
    """Profit of this batch at 7-day MEDIAN prices (None if any leg lacks history)."""
    T, s = ctx.trends, ctx.settings
    cost = 0.0
    for iid, q in opp.inputs:
        tr = T.get(iid)
        if tr is None:
            return None
        cost += ((tr.bid.median + TICK) * (1 + s.exec_adj(iid)[0]) if opp.buy == "order" else tr.ask.median) * n * q
    tr = T.get(opp.output)
    if tr is None:
        return None
    sell = (tr.ask.median - TICK) * (1 + s.exec_adj(opp.output)[1]) if opp.sell == "offer" else tr.bid.median
    return sell * units_out * (1 - ctx.settings.tax) - cost


def size(opp: Opportunity, ctx: Context, capital_cap: float) -> Position | None:
    """Largest batch that fits the capital cap AND the market (fill time, % of weekly flow, visible depth)."""
    s, P = ctx.settings, ctx.products
    out = P[opp.output]
    ins = [(P[i], q) for i, q in opp.inputs]
    if capital_cap <= 0:
        return None

    # rough unit cost at top of book
    est = 0.0
    for p, q in ins:
        px = (p.bid + TICK) if opp.buy == "order" and p.bid else p.ask
        if not px:
            return None
        est += px * q
    if est <= 0:
        return None

    # hours per craft for each leg, from the flow that fills it
    buy_h_per = 0.0
    if opp.buy == "order":
        for p, q in ins:
            rate = _rate_per_hour(p.sold_week, s.share, near_top_orders(p.bids), s.crowd)
            if rate <= 0:
                return None
            buy_h_per = max(buy_h_per, q / rate)
    sell_h_per = 0.0
    if opp.sell == "offer":
        rate = _rate_per_hour(out.bought_week, s.share, near_top_orders(out.asks), s.crowd)
        if rate <= 0:
            return None
        sell_h_per = opp.count / rate
    anvil = is_anvil(opp)
    unit = 1 / 64 if anvil else 1                  # books don't stack: an inventory load holds 1/64 as many
    inv_units = s.inventory_units * unit
    click_secs = s.secs_per_anvil if anvil else s.secs_per_click

    def hands_on_for(n_: int) -> float:
        if opp.kind != "craft":
            return s.flip_hours
        loads = math.ceil(n_ * sum(q for _, q in opp.inputs) / inv_units)
        return (s.craft_hours * (1 + len(opp.steps)) + loads * s.secs_per_load / 3600
                + n_ * clicks * click_secs / 3600)
    clicks = 1 + sum(st[1] for st in opp.steps if st[0] not in s.auto_crafted)   # Quick Craft: a click per craft
    per_craft_hands = ((sum(q for _, q in opp.inputs) / inv_units * s.secs_per_load
                        + clicks * click_secs) / 3600 if opp.kind == "craft" else 0.0)
    hands_on = hands_on_for(1)

    caps = [capital_cap / est]
    if buy_h_per + sell_h_per + per_craft_hands > 0:
        caps.append((s.max_hours - hands_on) / (buy_h_per + sell_h_per + per_craft_hands))
    for p, q in ins:
        flow = p.sold_week if opp.buy == "order" else p.bought_week
        caps.append(s.max_week_frac * flow / q)
        if opp.buy == "instant":
            caps.append(0.5 * depth(p.asks) / q)
    out_flow = out.bought_week if opp.sell == "offer" else out.sold_week
    caps.append(s.max_week_frac * out_flow / opp.count)
    multi = s.multi_craft_units * unit if s.multi_craft_units else None
    if multi and opp.kind == "craft" and opp.steps:
        resting, compressed = chain_footprint(opp.inputs, opp.steps, opp.final)
        if resting:                                      # what must sit in the inventory together
            caps.append(multi / sum(resting.values()))
        for i, q in opp.inputs:                          # raw items compressed on arrival: a few loads at most
            if i in compressed:
                caps.append(s.chain_max_loads * multi / q)
    elif multi and opp.kind == "craft" and len(opp.inputs) > 1:
        caps.append(multi / sum(q for _, q in opp.inputs))
    if s.max_sell_hours and sell_h_per > 0:            # adaptive size: as big as the buyers' volume can absorb quickly
        caps.append(s.max_sell_hours / sell_h_per)
    if opp.sell == "instant":
        caps.append(0.5 * depth(out.bids) / opp.count)
    n = int(min(caps))

    priced = None
    for _ in range(6):                     # depth-walking can raise the cost; shrink until it fits
        if n < 1:
            return None
        priced = _price(opp, ctx, n)
        if priced is None:
            n //= 2
            continue
        if priced[1] > capital_cap:
            n = int(n * capital_cap / priced[1] * 0.98)
            continue
        break
    else:
        return None
    if priced is None or n < 1:
        return None
    buy_prices, cost, sell, flags, quote = priced
    units_out = n * opp.count

    # real-market check: the flow that fills each leg, valued at the price we'd trade at
    for p, _ in ins:
        flow = p.sold_week if opp.buy == "order" else p.bought_week
        if flow / 7 * buy_prices[p.id] < s.min_leg_coins_day:
            return None
    out_flow = out.bought_week if opp.sell == "offer" else out.sold_week
    if out_flow / 7 * sell < s.min_leg_coins_day:
        return None
    revenue = sell * units_out * (1 - s.tax)
    profit = revenue - cost

    # ---- snapshot vs typical: value the position at the LOWER of today's margin and its 7-day-median margin.
    # A margin that only exists right now gets competed away (or was a blip), so we don't bank on it.
    haircut = 0.0
    if s.use_trends:
        typ = _typical_profit(opp, ctx, n, units_out)
        if typ is not None and typ < profit:
            haircut = profit - typ
            if typ < 0.5 * profit:
                flags.append("TRANSIENT")

    hands_on = hands_on_for(n)
    buy_hours = n * buy_h_per
    sell_hours = n * sell_h_per
    hours = buy_hours + sell_hours + hands_on

    # ---- trend drift + risk on what we're exposed to: the output's price until it's sold
    side = "ask" if opp.sell == "offer" else "bid"
    horizon_days = (buy_hours + (sell_hours / 2 if opp.sell == "offer" else 0) + hands_on) / 24
    tr: Trend | None = ctx.trends.get(out.id) if s.use_trends else None
    if tr is not None:
        st = tr.side(side)
        drift = st.slope_pct_day / 100 * horizon_days * st.r2
        drift = max(-0.5, min(s.upside_cap, drift))
        vol = st.vol_pct_day / 100
        if st.slope_pct_day <= s.crash_slope and st.r2 >= 0.4:
            flags.append("FALLING")
        if st.slope_pct_day >= -s.crash_slope and st.r2 >= 0.4:
            flags.append("RISING")
        if vol > 0.15:
            flags.append("VOLATILE")
        if tr.demand_change_pct < -30:
            flags.append("DEMAND-DOWN")
    else:
        drift, vol = 0.0, s.default_vol
        if s.use_trends:
            flags.append("NO-HISTORY")
    exp_revenue = revenue * (1 + drift)
    risk = exp_revenue * vol * math.sqrt(max(horizon_days, 1 / 24))
    npc = ctx.npc.get(out.id)
    if npc:
        floor = npc * units_out                      # NPC sales aren't taxed
        risk = min(risk, max(0.0, exp_revenue - floor))
        if floor >= cost:
            flags.append("NPC-SAFE")                  # worst case: sell to NPC at no loss
    exp_profit = exp_revenue - cost - haircut
    score = exp_profit - s.risk_aversion * risk

    slots = sum(math.ceil(n * q / s.max_order_units) for _, q in opp.inputs) if opp.buy == "order" else 0
    if opp.sell == "offer":
        slots += math.ceil(units_out / s.max_order_units)
    offer_value = quote * units_out if opp.sell == "offer" else 0.0

    return Position(opp, ctx.names.get(out.id, out.id), n, units_out, buy_prices, quote, cost, revenue, profit,
                    exp_profit, risk, score, buy_hours, sell_hours, hours, slots, offer_value, flags, sell)


def is_anvil(opp) -> bool:
    """A book combine (or a chain of them): enchanted books in, an enchanted book out."""
    def book(i):
        return i.startswith("ENCHANTMENT_") and i[-1].isdigit()
    return opp.kind == "craft" and book(opp.output) and all(book(i) for i, _ in opp.inputs) and \
        all(book(st[0]) for st in getattr(opp, "steps", ()) or ())


def viable(pos: Position | None, s: Settings) -> bool:
    if pos is None or pos.score <= 0 or pos.roi < s.min_roi or "FALLING" in pos.flags:
        return False
    if pos.opp.kind == "flip":
        cap = s.max_flip_roi
    elif is_anvil(pos.opp):
        cap = s.max_anvil_roi
    else:
        cap = s.max_chain_roi if pos.opp.steps else s.max_craft_roi
    if pos.profit / pos.cost > cap:
        if not s.allow_suspicious:
            return False
        if "SUSPICIOUS" not in pos.flags:
            pos.flags.append("SUSPICIOUS")
    return True
