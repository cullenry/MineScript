"""Quick market scans (top-of-book, no sizing/trends): order flips and single-recipe craft flips."""
from __future__ import annotations

from dataclasses import dataclass

from .data import TICK, Product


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
