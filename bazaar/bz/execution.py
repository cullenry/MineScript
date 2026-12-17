"""Execution quality: what the trader really got, against the prices it quoted (read from bazaar/trader.log).

The planner prices a flip at the quoted spread: buy at the top bid +0.1, sell at the best offer -0.1. What a market
maker actually earns is the EFFECTIVE spread, which is smaller for three reasons. Each is measured per item, in
price terms (a share of the price), from the trader's own fills:

  chase    buy fill price / the first bid of that buy campaign - 1. Outbid wars make you pay up (>= 0).
  markout  the first list price after the buy filled / the sell price the plan counted on - 1. Negative = the
           market moved against you while your bid waited: ADVERSE SELECTION. Sellers fill a resting bid exactly
           when they think the price is about to fall, so a bid that fills is, on average, a slightly bad trade.
           (Needs PLAN lines with q=<quoted sell>, logged since 2026-12-17.)
  slip     sell fill price / the first list price - 1. Undercut wars and loss cuts make you sell lower (<= 0).

Small samples are noisy, so each item's estimate is shrunk toward the average of all items (an empirical-Bayes
weighted mean: the item's coins traded count as evidence, PRIOR_COINS of the average count as the prior). Only
the costly side is applied: a price that happened to rise after we bought is luck, not something to plan on.

The engine then plans every order leg at the price it really expects: buy x (1 + chase), sell x (1 + markout + slip).
"""
from __future__ import annotations

import os
import re
import statistics
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime

LOG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trader.log")
PRIOR_COINS = 20e6          # the population average weighs as much as this many coins of an item's own fills
MAX_ADJ = 0.15              # never adjust a price by more than this (a broken log line must not wreck the plan)
TAX = 0.0125                # only used for the report's margins (fills are logged before tax)

_TS = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
_BUY = re.compile(r"^Buy order: ([\d,]+) (.+) @ ([\d,.]+)$")
_SELL = re.compile(r"^Sell offer: (.+) @ ([\d,.]+)$")
_FLIPPED = re.compile(r"^Flipped ([\d,]+) (.+) @ ([\d,.]+)$")
_BFILL = re.compile(r"^CHAT \[Bazaar\] Claimed ([\d,]+)x (.+) worth [\d,.]+ coins bought for ([\d,.]+) each")
_OFLIP = re.compile(r"^CHAT \[Bazaar\] Order Flipped! ([\d,]+)x (.+) for ")      # buy filled, went straight to an offer
_SFILL = re.compile(r"^CHAT \[Bazaar\] Claimed [\d,.]+ coins from selling ([\d,]+)x (.+) at ([\d,.]+) each")
_PLAN_ITEM = re.compile(r"(?:CHAIN |CRAFT )?([A-Z0-9_:;-]+) n=\d+ cost=[\d,]+(?: q=([\d.]+))?")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


@dataclass
class Fill:
    """One sold slice of a bought lot (flips: the same item bought and sold)."""
    name: str
    qty: float
    buy: float               # what we paid per unit
    first_bid: float         # the buy campaign's first bid
    first_list: float        # our first sell price for the lot
    sell: float              # what it sold at (before tax)
    planned: float | None    # the sell price the plan counted on (PLAN q=), if logged
    hours: float             # buy claimed -> sold
    rest_hours: float        # last bid placed -> bought (how long the bid was exposed)
    relists: int             # sell offers set up between buying and selling

    @property
    def coins(self) -> float:
        return self.qty * self.buy

    @property
    def chase(self) -> float:
        return self.buy / self.first_bid - 1 if self.first_bid else 0.0

    @property
    def slip(self) -> float:
        return self.sell / self.first_list - 1 if self.first_list else 0.0

    @property
    def markout(self) -> float | None:
        return self.first_list / self.planned - 1 if self.planned and self.first_list else None

    @property
    def quoted(self) -> float:
        return self.first_list * (1 - TAX) / self.buy - 1

    @property
    def realised(self) -> float:
        return self.sell * (1 - TAX) / self.buy - 1


@dataclass
class Est:
    """An item's (or the population's) measured costs, coin-weighted."""
    coins: float = 0.0
    chase: float = 0.0
    slip: float = 0.0
    markout: float = 0.0
    markout_coins: float = 0.0


def _wavg(fills, key) -> tuple[float, float]:
    pairs = [(f.coins, getattr(f, key)) for f in fills if getattr(f, key) is not None]
    w = sum(c for c, _ in pairs)
    return (sum(c * v for c, v in pairs) / w if w else 0.0), w


def estimate(fills) -> Est:
    chase, coins = _wavg(fills, "chase")
    slip, _ = _wavg(fills, "slip")
    mk, mk_coins = _wavg(fills, "markout")
    return Est(coins, chase, slip, mk, mk_coins)


def parse(lines, names: dict | None = None) -> list[Fill]:
    """trader.log lines -> matched fills. names: product id -> display name (to read PLAN lines, which use ids)."""
    state: dict = defaultdict(lambda: {"lots": deque(), "camp": None, "bid_t": 0.0, "bid": None, "plan": None})
    fills: list[Fill] = []
    for raw in lines:
        m = _TS.match(raw.rstrip("\n"))
        if not m:
            continue
        try:
            t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        body = m.group(2)
        if body.startswith("PLAN "):
            for part in body[5:].split("; "):
                pm = _PLAN_ITEM.match(part.strip())
                if pm and pm.group(2):
                    name = (names or {}).get(pm.group(1), pm.group(1))
                    state[name]["plan"] = float(pm.group(2))
            continue
        if (x := _BUY.match(body)):
            st = state[x.group(2)]
            if st["camp"] is None:
                st["camp"] = (_num(x.group(3)), st["plan"])
            st["bid_t"], st["bid"] = t, _num(x.group(3))
        elif (x := _SELL.match(body)) or (x := _FLIPPED.match(body)):
            name, price = (x.group(1), x.group(2)) if body.startswith("Sell") else (x.group(2), x.group(3))
            for lot in state[name]["lots"]:
                if lot["first_list"] is None:
                    lot["first_list"] = _num(price)
                lot["relists"] += 1
        elif (x := _BFILL.match(body)) or (x := _OFLIP.match(body)):
            st = state[x.group(2)]
            buy = _num(x.group(3)) if body.startswith("CHAT [Bazaar] Claimed") else st["bid"]
            if not buy:
                continue
            camp = st["camp"] or (buy, st["plan"])
            st["lots"].append({"qty": _num(x.group(1)), "buy": buy, "t": t, "first_bid": camp[0],
                               "planned": camp[1], "rest": (t - st["bid_t"]) / 3600 if st["bid_t"] else 0.0,
                               "first_list": None, "relists": 0})
            st["camp"] = None
        elif (x := _SFILL.match(body)):
            st = state[x.group(2)]
            left, sell = _num(x.group(1)), _num(x.group(3))
            while left > 0 and st["lots"]:
                lot = st["lots"][0]
                take = min(left, lot["qty"])
                fills.append(Fill(x.group(2), take, lot["buy"], lot["first_bid"], lot["first_list"] or sell, sell,
                                  lot["planned"], (t - lot["t"]) / 3600, lot["rest"], lot["relists"]))
                lot["qty"] -= take
                left -= take
                if lot["qty"] <= 0:
                    st["lots"].popleft()
    return fills


@dataclass
class ExecModel:
    """Per-item execution costs (by display name), shrunk toward the population, ready for the engine."""
    items: dict = field(default_factory=dict)      # name -> Est
    pop: Est = field(default_factory=Est)
    fills: list = field(default_factory=list)

    @classmethod
    def from_fills(cls, fills) -> "ExecModel":
        by = defaultdict(list)
        for f in fills:
            by[f.name].append(f)
        return cls({n: estimate(fs) for n, fs in by.items()}, estimate(fills), list(fills))

    def _shrunk(self, name: str, key: str, coins_key: str = "coins") -> float:
        e, p = self.items.get(name), self.pop
        own_w = getattr(e, coins_key) if e else 0.0
        own = getattr(e, key) if e else 0.0
        prior_w = PRIOR_COINS if getattr(p, coins_key) > 0 else 0.0
        if own_w + prior_w <= 0:
            return 0.0
        return (own * own_w + getattr(p, key) * prior_w) / (own_w + prior_w)

    def buy_adj(self, name: str) -> float:
        """Share of the price an order buy really pays over the quoted top bid +0.1 (>= 0)."""
        return min(MAX_ADJ, max(0.0, self._shrunk(name, "chase")))

    def sell_adj(self, name: str) -> float:
        """Share of the price an offer sale really gets under the quoted best offer -0.1 (<= 0)."""
        v = self._shrunk(name, "slip") + self._shrunk(name, "markout", "markout_coins")
        return max(-MAX_ADJ, min(0.0, v))

    def adjustments(self, names: dict) -> dict:
        """{product id: (buy_adj, sell_adj)} for every product, plus "*" = the population (items never traded)."""
        out = {pid: (self.buy_adj(n), self.sell_adj(n)) for pid, n in names.items() if n in self.items}
        out["*"] = (self.buy_adj(""), self.sell_adj(""))
        return out


_cache: dict = {}


def load(names: dict | None = None, path: str = LOG_FILE, max_age_s: float = 1800) -> ExecModel:
    """The model from trader.log (empty if there's no log). Re-read at most every max_age_s, or when it shrinks."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ExecModel()
    import time
    hit = _cache.get(path)
    if hit and hit[1] <= size and time.time() - hit[2] < max_age_s:
        return hit[0]
    with open(path, encoding="utf-8", errors="replace") as f:
        model = ExecModel.from_fills(parse(f, names))
    _cache[path] = (model, size, time.time())
    return model


def report(model: ExecModel, top: int = 25) -> str:
    """Text report: quoted vs effective spread, adverse selection, and the per-item costs the planner applies."""
    fs = model.fills
    if not fs:
        return "No matched fills in trader.log yet (needs live trading: buy fills and sell fills of the same item)."

    def w(rows, key):
        return _wavg(rows, key)[0]
    out = []
    coins = sum(f.coins for f in fs)
    q, r = w(fs, "quoted"), w(fs, "realised")
    p = model.pop
    out.append(f"{len(fs):,} fills, {coins / 1e6:,.1f}m coins bought then sold (coin-weighted, after {TAX:.2%} tax)")
    out.append(f"  quoted margin {q:.2%}  ->  realised {r:.2%}   (you keep {r / q:.0%} of the quoted spread)"
               if q > 0 else f"  realised {r:.2%}")
    out.append(f"  buy chase {p.chase:+.2%}   sell slip {p.slip:+.2%}   "
               + (f"markout {p.markout:+.2%} over {p.markout_coins / 1e6:,.1f}m" if p.markout_coins
                  else "markout: not measured yet (needs PLAN q= lines)"))
    out.append("\nAdverse selection: the longer a bid rests before it fills, the more the ask falls meanwhile")
    out.append("  (markout = first list after the fill vs the sell price the plan counted on; needs PLAN q= lines, logged since 2026-12-17)")
    for lo, hi in [(0, 0.05), (0.05, 0.25), (0.25, 1), (1, 4), (4, 1e9)]:
        rows = [f for f in fs if lo <= f.rest_hours < hi]
        if rows:
            mk = [f for f in rows if f.markout is not None]
            mk_txt = f"markout {w(mk, 'markout'):+6.2%}" if mk else "markout    n/a"
            out.append(f"  bid rested {lo:>4g}-{hi if hi < 1e9 else 99:<4g}h  n={len(rows):4}  {mk_txt}  "
                       f"quoted {w(rows, 'quoted'):6.2%}  realised {w(rows, 'realised'):6.2%}")
    out.append("\nInventory risk: realised margin by how long stock was held")
    for lo, hi in [(0, 0.5), (0.5, 2), (2, 8), (8, 24), (24, 1e9)]:
        rows = [f for f in fs if lo <= f.hours < hi]
        if rows:
            out.append(f"  held {lo:>4g}-{hi if hi < 1e9 else 99:<4g}h  n={len(rows):4}  coins {sum(f.coins for f in rows) / 1e6:7.1f}m"
                       f"  quoted {w(rows, 'quoted'):6.2%}  realised {w(rows, 'realised'):6.2%}"
                       f"  losses {sum(f.realised < 0 for f in rows) / len(rows):4.0%}")
    out.append(f"\nPer item (most traded first): what the planner now charges each order leg")
    out.append(f"  {'item':28} {'coins':>7} {'quoted':>7} {'real':>7} {'chase':>7} {'slip':>7} {'buy+':>6} {'sell-':>6}"
               f" {'hold':>5} {'relists':>7}")
    by = defaultdict(list)
    for f in fs:
        by[f.name].append(f)
    for name, rows in sorted(by.items(), key=lambda kv: -sum(f.coins for f in kv[1]))[:top]:
        e = model.items[name]
        out.append(f"  {name[:28]:28} {e.coins / 1e6:6.1f}m {w(rows, 'quoted'):7.2%} {w(rows, 'realised'):7.2%}"
                   f" {e.chase:+7.2%} {e.slip:+7.2%} {model.buy_adj(name):6.2%} {model.sell_adj(name):6.2%}"
                   f" {statistics.median(f.hours for f in rows):4.1f}h {statistics.median(f.relists for f in rows):7.0f}")
    out.append(f"  (never traded: buy +{model.buy_adj(''):.2%}, sell {model.sell_adj(''):.2%}; "
               f"each item is shrunk toward that with {PRIOR_COINS / 1e6:g}m coins of weight)")
    return "\n".join(out)
