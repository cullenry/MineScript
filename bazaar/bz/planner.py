"""Portfolio planning for a given bankroll, and a compounding growth simulation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .engine import Context, Opportunity, Position, size, viable
from .history import load_trends

SIZE_FRACTIONS = (1.0, 0.5, 0.25, 0.1, 0.03)   # batch sizes tried per opportunity, as shares of the position cap


def candidates(ctx: Context, opps: list[Opportunity], capital: float, variants: bool = True) -> list[Position]:
    """Viable positions. With variants, each opportunity is sized at several capital caps: a smaller batch
    that cycles 4x a day can beat one big batch that takes 12h."""
    cap = capital * ctx.settings.max_position_frac
    out = []
    for o in opps:
        seen_n = set()
        for f in (SIZE_FRACTIONS if variants else (1.0,)):
            p = size(o, ctx, cap * f)
            if viable(p, ctx.settings) and p.n not in seen_n:
                seen_n.add(p.n)
                out.append(p)
    out.sort(key=lambda p: p.daily_roi(ctx.settings), reverse=True)
    return out


def _efficiency(p: Position, ctx: Context, capital: float) -> float:
    """Daily profit per share of the scarcest resource it uses (capital, order slots, sell-offer value)."""
    s = ctx.settings
    share = max(p.cost / capital, p.slots / s.slots, p.offer_value / s.max_offer_value)
    return p.daily_profit(s) / share if share > 0 else 0.0


def build_plan(ctx: Context, opps: list[Opportunity], capital: float) -> tuple[list[Position], list[Position]]:
    """Rank products by their most resource-efficient batch, then for each one take the batch size with the
    biggest daily profit that still fits the remaining capital / slots / offer value.
    One position per product; never two positions buying the same ingredient by order (you'd outbid yourself).
    Returns (chosen, best variant per product in ranked order)."""
    s = ctx.settings
    by_output: dict[str, list[Position]] = defaultdict(list)
    for p in candidates(ctx, opps, capital):
        by_output[p.opp.output].append(p)
    best = {o: max(ps, key=lambda p: _efficiency(p, ctx, capital)) for o, ps in by_output.items()}
    order = sorted(by_output, key=lambda o: _efficiency(best[o], ctx, capital), reverse=True)

    chosen: list[Position] = []
    used_cap = used_slots = used_offer = 0.0
    order_inputs: set[str] = set()
    min_position = max(capital * 0.01, 1.0)
    for out in order:
        rem_cap, rem_slots, rem_offer = capital - used_cap, s.slots - used_slots, s.max_offer_value - used_offer
        if rem_cap < min_position or rem_slots <= 0:
            break
        fits = [p for p in by_output[out]
                if p.cost <= rem_cap and p.slots <= rem_slots and p.offer_value <= rem_offer
                and not (p.opp.buy == "order" and any(i in order_inputs for i, _ in p.opp.inputs))]
        if not fits:
            continue
        pick = max(fits, key=lambda p: p.daily_profit(s))
        chosen.append(pick)
        used_cap += pick.cost
        used_slots += pick.slots
        used_offer += pick.offer_value
        if pick.opp.buy == "order":
            order_inputs.update(i for i, _ in pick.opp.inputs)
    return chosen, [best[o] for o in order]


def shortlist_ids(ctx: Context, opps: list[Opportunity], capitals: list[float], per_capital: int = 40):
    """Pass 1 (no trends, one size): the opportunities worth checking history for, and every item id they touch."""
    keep: dict[Opportunity, None] = {}
    for c in capitals:
        cands = candidates(ctx, opps, c, variants=False)            # sorted by daily ROI (%)
        by_coins = sorted(cands, key=lambda p: p.daily_profit(ctx.settings), reverse=True)
        for p in cands[:per_capital] + by_coins[:per_capital]:      # small bankrolls want %, big ones want coins
            keep[p.opp] = None
    ids = {o.output for o in keep} | {i for o in keep for i, _ in o.inputs}
    return list(keep), ids


def with_trends(ctx: Context, opps: list[Opportunity], capitals: list[float], refresh=False):
    """Run pass 1 without trends, fetch history only for the shortlist, return (shortlisted opps, ctx with trends)."""
    s = ctx.settings
    if not s.use_trends:
        return opps, ctx
    s.use_trends = False
    short, ids = shortlist_ids(ctx, opps, capitals)
    s.use_trends = True
    ctx.trends = load_trends(ids, refresh)
    if not ctx.trends:
        s.use_trends = False
    return short, ctx


@dataclass
class GrowthDay:
    day: int
    capital: float
    profit: float
    used: float
    positions: int
    top: str


def simulate_growth(ctx: Context, opps: list[Opportunity], capital: float, target: float, max_days: int) -> list[GrowthDay]:
    """Compound daily: each day re-plan with today's capital and bank that day's expected (risk-adjusted) profit.
    Uses TODAY's market for every day, so it shows how the strategy scales, not a price forecast."""
    s = ctx.settings
    rows, c = [], capital
    for d in range(1, max_days + 1):
        plan, _ = build_plan(ctx, opps, c)
        profit = sum(p.daily_profit(s) for p in plan)
        top = ", ".join(p.name for p in sorted(plan, key=lambda p: -p.daily_profit(s))[:3])
        rows.append(GrowthDay(d, c, profit, sum(p.cost for p in plan), len(plan), top))
        if profit <= 0:
            break
        c += profit
        if c >= target:
            rows.append(GrowthDay(d + 1, c, 0.0, 0.0, 0, "target reached"))
            break
    return rows
