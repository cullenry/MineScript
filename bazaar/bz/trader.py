"""Auto-trader brain: everything that does NOT touch the game, so it can be unit-tested.

scripts/bzauto.py drives the Bazaar GUI; this module parses what it reads (order lore, chat, scoreboard),
keeps a ledger of what the trader itself bought, and decides what to do each cycle:
claim, keep, relist (outbid/undercut), cancel, list for sale, or open new flips.

Order->offer flips, and crafts whose ingredients all come from the Bazaar (bought by order, Quick Crafted, offered).
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field

from .data import TICK

STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trader_state.json")


@dataclass
class TraderSettings:
    min_margin: float = 0.02         # a flip must still earn this (after tax) at relist prices, else stop buying it
    min_sell_margin: float = 0.01    # never list below cost * (1 + this) / (1 - tax) ...
    stop_loss_hours: float = 6.0     # ...until stock is this old; then allow break-even...
    cut_loss_hours: float = 24.0     # ...then a loss growing to max_cut_loss over this many more hours. Stock that
    max_cut_loss: float = 0.20       # hasn't sold in 6 h at our floor won't come back soon, and an order slot plus
                                     # its coins earn more in new flips (Enchanted Glass held 25 h, 12% under cost,
                                     # 2026-12-16). Past max_cut_loss it is held and reported, not dumped.
    relist_cooldown_s: float = 180   # min seconds between relists of one order
    max_relists_per_hour: int = 6    # per item: stop chasing a price war
    max_buy_hours: float = 12.0      # cancel buy orders still unfilled after this
    price_tolerance: float = 0.03    # confirm-screen price may differ from the API by this fraction (or 1 tick)
    reserve_coins: float = 0.0       # never spend the purse below this
    max_new_per_cycle: int = 3       # new buy orders placed per cycle
    keep_margin_frac: float = 0.5    # a resting top buy order is kept while the trade still earns this share of
                                     # min_margin (was: kept down to 0%). A bid is a free option for sellers: it
                                     # fills exactly when they expect the price to fall, and undercut wars eat
                                     # ~0.3% of the sale (bz/execution.py), so a ~0% bid is a losing trade.
    queue_wait_min: float = 4.0      # outbid/undercut, but the orders ahead of ours clear within this many minutes
                                     # of the item's normal flow: wait instead of relisting. Fills go to the best
                                     # price first, so a small order ahead only delays us; relisting would give
                                     # up 0.1+ coins a unit, cost a cooldown, and invite the next undercut.


# ------------------------------------------------------------------ parsing

def parse_num(text: str) -> float | None:
    """'1,234.5 coins' -> 1234.5; '64x' -> 64; '12.3k' -> 12300."""
    if text is None:
        return None
    t = text.replace(",", "").strip()
    m = re.search(r"(-?\d*\.?\d+)\s*([kmb](?![a-z]))?", t, re.I)
    if not m:
        return None
    v = float(m.group(1))
    return v * {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group(2) or "").lower(), 1)


@dataclass
class OrderInfo:
    slot: int
    side: str                        # "BUY" | "SELL"
    name: str                        # product display name
    amount: int
    filled: int
    price: float                     # per unit
    to_claim: bool
    raw: list = field(default_factory=list)

    @property
    def remaining(self) -> int:
        return max(0, self.amount - self.filled)

    @property
    def done(self) -> bool:
        return self.amount > 0 and self.filled >= self.amount


def _lore_value(lore: list, *keys: str) -> str | None:
    for line in lore:
        low = line.lower()
        for k in keys:
            if low.startswith(k):
                return line[len(k):].strip(" :")
    return None


def parse_order(slot: int, name: str, lore: list) -> OrderInfo | None:
    """One item of the 'manage orders' screen. Names look like 'BUY Enchanted Coal' / 'SELL Enchanted Coal'."""
    m = re.match(r"^(BUY|SELL)\s+(.+)$", name.strip())     # case-sensitive: "Sell Inventory Now" is a button
    if not m:
        return None
    side, pname = m.group(1).upper(), m.group(2).strip()
    amount_txt = _lore_value(lore, "order amount", "offer amount", "amount")
    amount = int(parse_num(amount_txt) or 0)
    filled = 0
    ftxt = _lore_value(lore, "filled")
    if ftxt:
        fm = re.match(r"([\d,]+)\s*/\s*([\d,]+)", ftxt)
        if fm:
            filled = int(fm.group(1).replace(",", ""))
            amount = amount or int(fm.group(2).replace(",", ""))
        elif "100%" in ftxt:
            filled = amount
    price = parse_num(_lore_value(lore, "price per unit", "unit price") or "") or 0.0
    text = " ".join(lore).lower()
    to_claim = "to claim" in text or "click to claim" in text
    return OrderInfo(slot, side, pname, amount, filled, price, to_claim, list(lore))


def parse_orders(slots) -> list[OrderInfo]:
    out = []
    for s in slots:
        o = parse_order(s.index, s.name, s.lore)
        if o:
            out.append(o)
    return out


def parse_purse(lines: list[str]) -> float | None:
    """Sidebar lines -> purse coins ('Purse: 1,234,567' or 'Piggy: ...', possibly '(+50)' after)."""
    for line in lines:
        m = re.search(r"(?:purse|piggy)\s*:\s*([\d,]+(?:\.\d+)?)", line, re.I)
        if m:
            return float(m.group(1).replace(",", ""))
    return None


@dataclass
class ChatEvent:
    kind: str        # buy_setup | sell_setup | claimed_items | claimed_coins | refund_coins | refund_items | filled | no_coins | error
    qty: int = 0
    name: str = ""
    coins: float = 0.0
    side: str = ""


def parse_chat(msg: str) -> ChatEvent | None:
    """Hypixel '[Bazaar] ...' lines. Wording from memory; adjust from gui_record.txt if a pattern misses."""
    t = re.sub(r"§.", "", msg or "").strip()
    if "[Bazaar]" not in t and "Bazaar" not in t[:12]:
        return None
    body = t.split("]", 1)[-1].strip()
    m = re.search(r"(Buy Order|Sell Offer) Setup!\s*([\d,]+)x (.+?) for ([\d,.]+) coins", body, re.I)
    if m:
        return ChatEvent("buy_setup" if m.group(1).lower().startswith("buy") else "sell_setup",
                         int(m.group(2).replace(",", "")), m.group(3).strip(), float(m.group(4).replace(",", "")))
    m = re.search(r"Claimed ([\d,]+)x (.+?) worth ([\d,.]+) coins", body, re.I)
    if m:
        return ChatEvent("claimed_items", int(m.group(1).replace(",", "")), m.group(2).strip(),
                         float(m.group(3).replace(",", "")))
    m = re.search(r"Claimed ([\d,.]+) coins from selling ([\d,]+)x (.+?)(?: at|!|$)", body, re.I)
    if m:
        return ChatEvent("claimed_coins", int(m.group(2).replace(",", "")), m.group(3).strip(),
                         float(m.group(1).replace(",", "")))
    m = re.search(r"Refunded ([\d,.]+) coins", body, re.I)
    if m:
        return ChatEvent("refund_coins", coins=float(m.group(1).replace(",", "")))
    m = re.search(r"Refunded ([\d,]+)x (.+?) from", body, re.I)
    if m:
        return ChatEvent("refund_items", int(m.group(1).replace(",", "")), m.group(2).strip())
    m = re.search(r"Your (Buy Order|Sell Offer) for ([\d,]+)x (.+?) was filled", body, re.I)
    if m:
        return ChatEvent("filled", int(m.group(2).replace(",", "")), m.group(3).strip(),
                         side="BUY" if m.group(1).lower().startswith("buy") else "SELL")
    low = body.lower()
    if "don't have enough coins" in low or "not enough coins" in low:
        return ChatEvent("no_coins")
    if "you reached" in low or "too many orders" in low or "maximum" in low:
        return ChatEvent("error", name=body)
    return None


# ------------------------------------------------------------------ ledger

@dataclass
class Lot:
    qty: int = 0                     # units the trader bought and still holds or has listed
    cost: float = 0.0                # avg price paid per unit
    since: float = 0.0               # when the oldest of these units was bought (for stop-loss)


@dataclass
class ItemState:
    pid: str
    lot: Lot = field(default_factory=Lot)
    relists: list = field(default_factory=list)   # timestamps
    last_relist: float = 0.0
    buy_started: float = 0.0
    listed: float = 0.0               # when we last set up a sell offer (0 = none of ours open)
    blocked_until: float = 0.0        # don't open new buys of this item before then
    rebuy: int = 0                    # an outbid buy order was cancelled and this many are still to re-place. Saved,
                                      # so an AH snipe between the cancel and the re-place can't lose it (2026-12-16)
    profit: float = 0.0               # realised (approx)
    craft_to: str = ""                # this item was bought to craft into craft_to (not to resell)...
    craft_q: int = 0                  # ...craft_q of it per craft...
    craft_count: int = 1              # ...giving craft_count of craft_to
    # Every ingredient of one craft plan has the same craft_to: together they are one craft GROUP that is bought,
    # chased, cancelled and finished as a unit (a recipe with k ingredients = k buy orders + 1 sell offer).
    craft_n: int = 0                  # crafts still to make in this plan (0 = unknown / old ledger)
    craft_stop: bool = False          # the group was given up: cancel its buys, craft complete sets if that pays, sell the rest
    # Multi-step crafts (chains): every member also carries the group's craft list, deepest first, the final last:
    # [[item, crafts per final craft, units per craft, [[ingredient, qty], ...]], ...]. Bought (leaf) members have
    # craft_q = units per final craft. Intermediates the trader crafted are members too (craft_mid=True, never bought,
    # never sold while the group runs), so their cost is tracked from step to step.
    craft_steps: list = field(default_factory=list)
    craft_mid: bool = False
    craft_ah: float = 0.0             # >0: the product sells on the AUCTION HOUSE (bz/ahcraft.py), this many coins a
                                      # unit after AH fees as planned. Crafted, it goes to the AH ledger (ahflip).


class Ledger:
    """Persists what the trader owns, so it never sells the player's own stock and knows its cost basis."""

    def __init__(self, path: str = STATE_FILE):
        self.path = path
        self.items: dict[str, ItemState] = {}
        self.realised = 0.0
        self.game_log: dict = {}          # {"head": first bytes of latest.log, "pos": bytes read}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                for pid, d in raw.get("items", {}).items():
                    lot = Lot(**d.pop("lot", {}))
                    self.items[pid] = ItemState(pid=pid, lot=lot, **{k: v for k, v in d.items() if k != "pid"})
                self.realised = raw.get("realised", 0.0)
                self.game_log = raw.get("game_log", {}) or {}
            except (ValueError, TypeError):
                pass

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": {k: asdict(v) for k, v in self.items.items()}, "realised": self.realised,
                       "game_log": self.game_log}, f, indent=1)
        for i in range(5):                 # Windows: a reader (e.g. an editor) can hold the file for a moment
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.2)

    def get(self, pid: str) -> ItemState:
        if pid not in self.items:
            self.items[pid] = ItemState(pid)
        return self.items[pid]

    def bought(self, pid: str, qty: int, price: float, now: float | None = None) -> None:
        now = now or time.time()
        it = self.get(pid)
        tot = it.lot.qty + qty
        if tot > 0:
            it.lot.cost = (it.lot.cost * it.lot.qty + price * qty) / tot
        if it.lot.qty == 0:
            it.lot.since = now
        it.lot.qty = tot

    def sold(self, pid: str, qty: int, coins_after_tax: float) -> None:
        it = self.get(pid)
        q = min(qty, it.lot.qty)
        it.profit += coins_after_tax - q * it.lot.cost
        self.realised += coins_after_tax - q * it.lot.cost
        it.lot.qty -= q
        if it.lot.qty <= 0:
            it.lot = Lot()

    def note_relist(self, pid: str, now: float | None = None) -> None:
        now = now or time.time()
        it = self.get(pid)
        it.last_relist = now
        it.relists = [t for t in it.relists if now - t < 3600] + [now]

    def can_relist(self, pid: str, ts: TraderSettings, now: float | None = None) -> bool:
        now = now or time.time()
        it = self.get(pid)
        recent = [t for t in it.relists if now - t < 3600]
        return now - it.last_relist >= ts.relist_cooldown_s and len(recent) < ts.max_relists_per_hour


# ------------------------------------------------------------------ decisions

def sell_floor(lot: Lot, tax: float, ts: TraderSettings, now: float | None = None, dip: bool = False) -> float:
    """Lowest per-unit sell price that still makes the lot worth selling: cost + min_sell_margin; break-even once the
    stock is stop_loss_hours old; then down to max_cut_loss under break-even over cut_loss_hours. dip=True (the market
    is unusually low right now vs its 7-day prices): never below break-even, wait for it to come back."""
    now = now or time.time()
    if lot.qty <= 0 or lot.cost <= 0:
        return 0.0
    even = lot.cost / (1 - tax)
    age = (now - lot.since) / 3600 if lot.since else 0.0
    if age <= ts.stop_loss_hours:
        return even * (1 + ts.min_sell_margin)
    if dip or ts.cut_loss_hours <= 0:
        return even
    frac = min(1.0, (age - ts.stop_loss_hours) / ts.cut_loss_hours)
    return even * (1 - ts.max_cut_loss * frac)


def cut_floor(lot: Lot, tax: float, ts: TraderSettings) -> float:
    """The lowest the floor ever goes (max_cut_loss under break-even)."""
    return lot.cost / (1 - tax) * (1 - ts.max_cut_loss) if lot.qty > 0 and lot.cost > 0 else 0.0


def flip_margin(buy: float, sell: float, tax: float) -> float:
    return (sell * (1 - tax) - buy) / buy if buy > 0 else -1.0


@dataclass
class Decision:
    action: str          # keep | relist | cancel
    reason: str = ""


def decide_buy(o: OrderInfo, product, tax: float, ledger: Ledger, pid: str, ts: TraderSettings,
               now: float | None = None, margin=None, top: float | None = None,
               wait_min: float | None = None) -> Decision:
    """An open BUY order: keep it, move it to the new top (outbid), or give up.
    margin(buy_price) -> profit fraction; default = flipping this item (crafts pass their own).
    top: the top buy order that really competes (bait-free); default the raw top.
    wait_min: minutes until the orders ahead of ours have filled at the item's normal flow (queue_minutes)."""
    now = now or time.time()
    if o.done:
        return Decision("keep", "filled; claim")
    it = ledger.get(pid)
    if it.buy_started and now - it.buy_started > ts.max_buy_hours * 3600:
        return Decision("cancel", f"unfilled after {ts.max_buy_hours:g}h")
    if not product or not product.bid or not product.ask:
        return Decision("keep", "no market data")
    top = product.bid if top is None else top
    margin = margin or (lambda b: flip_margin(b, product.ask - TICK, tax))
    keep = ts.min_margin * ts.keep_margin_frac
    if margin(o.price) < keep:
        return Decision("cancel", f"spread closed: under {keep:.1%} even at our price")
    if top <= o.price + TICK / 2:
        return Decision("keep", "top order")
    if wait_min is not None and wait_min <= ts.queue_wait_min:
        return Decision("keep", f"outbid, but the orders ahead fill in ~{wait_min:.1f} min; waiting")
    new_price = top + TICK
    if margin(new_price) < ts.min_margin:
        return Decision("cancel", f"outbid to {top:,.1f}; not worth chasing")
    if not ledger.can_relist(pid, ts, now):
        return Decision("keep", "outbid, relist cooling down")
    return Decision("relist", f"outbid ({o.price:,.1f} < {top:,.1f})")


def decide_sell(o: OrderInfo, product, tax: float, ledger: Ledger, pid: str, ts: TraderSettings,
                now: float | None = None, best: float | None = None, dip: bool = False,
                wait_min: float | None = None) -> Decision:
    """An open SELL offer: keep it, or move it under the new best offer if that still clears our floor.
    best: the best offer that really competes (bait-free); default the raw best offer.
    wait_min: minutes until the offers ahead of ours have filled at the item's normal flow (queue_minutes)."""
    now = now or time.time()
    if o.done:
        return Decision("keep", "filled; claim")
    if not product or not product.ask:
        return Decision("keep", "no market data")
    best = product.ask if best is None else best
    if best >= o.price - TICK / 2:
        return Decision("keep", "best offer")
    it = ledger.get(pid)
    if it.lot.qty <= 0:
        return Decision("keep", "not ours (no ledger stock); leaving it alone")
    if wait_min is not None and wait_min <= ts.queue_wait_min:
        return Decision("keep", f"undercut, but the offers ahead fill in ~{wait_min:.1f} min; waiting")
    floor = sell_floor(it.lot, tax, ts, now, dip)
    if best - TICK < floor:
        if best - TICK < cut_floor(it.lot, tax, ts):
            return Decision("keep", f"undercut to {best:,.1f}, more than {ts.max_cut_loss:.0%} under cost; holding")
        return Decision("keep", f"undercut to {best:,.1f}, below our floor {floor:,.1f}"
                                f"{' (a dip: holding at break-even)' if dip else ''}; waiting")
    if not ledger.can_relist(pid, ts, now):
        return Decision("keep", "undercut, relist cooling down")
    return Decision("relist", f"undercut ({o.price:,.1f} > {best:,.1f})")


def queue_minutes(levels: list, price: float, side: str, flow_week: float) -> float | None:
    """Minutes until every order priced better than ours has filled, at the item's normal flow. Fills go to the
    best price first, so the whole flow of that side (not just our share of it) eats the queue ahead of us.
    side "BUY" (levels = buy orders, best first; flow = instant sells) or "SELL" (sell offers; instant buys).
    None without a book or flow."""
    if not levels or not flow_week or flow_week <= 0:
        return None
    if side == "BUY":
        ahead = sum(l["amount"] for l in levels if l["pricePerUnit"] > price + TICK / 2)
    else:
        ahead = sum(l["amount"] for l in levels if l["pricePerUnit"] < price - TICK / 2)
    return ahead / (flow_week / (7 * 24 * 60))


def price_ok(seen: float, expected: float, ts: TraderSettings) -> bool:
    return abs(seen - expected) <= max(ts.price_tolerance * expected, TICK * 1.5)


def name_index(names: dict, products: dict) -> dict[str, str]:
    """lowercase display name -> bazaar product id (bazaar products win name clashes)."""
    idx = {}
    for pid, name in names.items():
        if name:
            idx.setdefault(re.sub(r"§.", "", name).strip().lower(), pid)
    for pid in products:
        n = names.get(pid)
        if n:
            idx[re.sub(r"§.", "", n).strip().lower()] = pid
    return idx
