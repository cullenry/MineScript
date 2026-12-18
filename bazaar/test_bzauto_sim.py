"""Offline simulation of scripts/bzauto.py against a fake Bazaar GUI (no game needed).
Catches flow bugs (wrong button, missing waits, ledger mistakes). The menu texts mirror what the real
Hypixel GUI shows; keep them in sync with bzauto.L when the labels change. Run from bazaar/: python -m unittest -v
"""
import math
import os
import queue
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

# ---- fake minescript / java modules (must exist before bzgui/bzauto import)
fake_m = types.ModuleType("minescript")
fake_m.EventType = types.SimpleNamespace(KEY="key", CHAT="chat", MOUSE="mouse", WORLD="world")
fake_m.echo = lambda *a: None
fake_m.get_scoreboard = lambda: types.SimpleNamespace(entries=[types.SimpleNamespace(display_name="Purse: 1,000,000", name="")])
fake_m.player_press_use = lambda on: None
fake_m.player_name = lambda: "me"
fake_m.players = lambda **kw: []
fake_m.entities = lambda **kw: []
fake_m.player_look_at = lambda *a: None


class FakeEQ:
    def __init__(self):
        self.q = queue.Queue()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def register_key_listener(self):
        pass

    def register_chat_listener(self):
        pass

    def register_mouse_listener(self):
        pass

    def register_world_listener(self):
        pass

    def get(self, block=True):
        return self.q.get(block=False)


fake_m.EventQueue = FakeEQ
_installed = sys.modules.setdefault("minescript", fake_m)
for _k, _v in vars(fake_m).items():          # another test file's fake came first (test_farm_sim): fill in what it lacks
    if not _k.startswith("__") and not hasattr(_installed, _k):   # (no purse sidebar = every cycle stopped, 13 errors)
        setattr(_installed, _k, _v)
for _k, _v in vars(fake_m.EventType).items():
    if not hasattr(_installed.EventType, _k):
        setattr(_installed.EventType, _k, _v)    # (test_farm_sim's EventType has no WORLD)
sys.modules.setdefault("java", types.ModuleType("java"))
sys.path.insert(0, SCRIPTS)
import bzgui   # noqa: E402
import bzauto  # noqa: E402
from bz import data, trader  # noqa: E402

# never write to the real trader.log / read the real game log (a live trader may be running)
_TMP = tempfile.mkdtemp()
bzauto.LOG_FILE = os.path.join(_TMP, "trader.log")
bzauto.GAME_LOG = os.path.join(_TMP, "latest.log")
bzauto.STACK_FILE = os.path.join(_TMP, "stack_sizes.json")

S = bzgui.Slot


class FakeBazaar:
    """A tiny model of Hypixel's /bz menus (one product by default; add() more) and of /craft's Quick Craft."""
    NAME = "Enchanted Coal"

    def __init__(self, bid, ask):
        self.prods = {"ENCHANTED_COAL": dict(name=self.NAME, bid=bid, ask=ask)}
        self.cur = "ENCHANTED_COAL"   # product page last opened
        self.recipes = {}             # output pid -> ({ingredient pid: qty}, count)
        self.slow_craft = False       # /craft shows an empty menu first
        self.storage = {}             # ESSENCE_* pid -> amount (claimed essence never enters the inventory)
        self.cooldown = False         # "Placing orders is on cooldown!" on confirm screens
        self.flips = []               # (name, qty, price) of every Flip Order done
        self.compactor = {}           # raw pid -> (compacted pid, raw per item): a Personal Compactor in the bag
        self.crafted = []             # pid of every Quick Craft click
        self.screen_ = None
        self.anv = {"L": None, "R": None, "done": False}   # /av: the two book slots, combined and waiting to be taken
        self.cursor = None            # a book picked up in /av (a click on an inventory book picks it up, 2026-12-16)
        self.anvil_direct = False     # True: an inventory click moves the book straight in (not how Hypixel does it)
        self.anvil_refuse = set()     # outputs the anvil won't make (drop-only levels)
        self.combined = []            # output pid of every combine
        self.orders = []              # dicts: side, name, amount, filled, price, claimed
        self.inv = []                 # list of (name, count)
        self.chat = []
        self.pending = {}

    # the default product's prices (older tests set bz.bid / bz.ask)
    bid = property(lambda self: self.prods["ENCHANTED_COAL"]["bid"],
                   lambda self, v: self.prods["ENCHANTED_COAL"].__setitem__("bid", v))
    ask = property(lambda self: self.prods["ENCHANTED_COAL"]["ask"],
                   lambda self, v: self.prods["ENCHANTED_COAL"].__setitem__("ask", v))

    def add(self, pid, name, bid, ask):
        self.prods[pid] = dict(name=name, bid=bid, ask=ask)

    def pid(self, name):
        return next(p for p, d in self.prods.items() if d["name"] == name)

    def held(self, pid):
        return sum(c for n, c in self.inv if n == self.prods[pid]["name"])

    def run_compactor(self):
        for raw, (tgt, q) in self.compactor.items():
            n = self.held(raw) // q
            if n:
                self.take(raw, n * q)
                self.inv.append((self.prods[tgt]["name"], n))

    def take(self, pid, qty):
        name, left, out = self.prods[pid]["name"], qty, []
        for n, c in self.inv:
            if n == name and left:
                used = min(c, left)
                left -= used
                c -= used
            if c:
                out.append((n, c))
        self.inv = out

    # --- screens
    def main(self):
        return bzgui.Screen("container", "x", "Bazaar ➜ Mining", 1, [
            S(45, "Search", 1, ""), S(50, "Manage Orders", 1, "")])

    def product(self):
        return bzgui.Screen("container", "x", f"Coal ➜ {self.prods[self.cur]['name']}", 2, [
            S(10, "Buy Instantly", 1, ""), S(11, "Sell Instantly", 1, ""),
            S(15, "Create Buy Order", 1, ""), S(16, "Create Sell Offer", 1, ""),
            S(31, "Go Back", 1, "", ["To Bazaar"]), S(32, "Manage Orders", 1, "")])

    def manage(self):
        slots = []
        for i, o in enumerate(self.orders):
            lore = [f"Order amount: {o['amount']}x", f"Filled: {o['filled']}/{o['amount']}",
                    f"Price per unit: {o['price']:,.1f} coins"]
            if o["filled"] > o["claimed"]:
                if o["side"] == "BUY" and o["filled"] >= o["amount"]:
                    lore.append("Right-click for options!")
                lore.append("Click to claim!")
            slots.append(S(10 + i, f"{o['side']} {o.get('name', self.NAME)}", 1, "", lore + ["", "By: [VIP] me"]))
        slots.append(S(30, "Go Back", 1, "", ["To Bazaar"]))
        return bzgui.Screen("container", "x", "Co-op Bazaar Orders", 3, slots)

    def sell_price_menu(self):
        ask = self.prods[self.cur]["ask"]
        return bzgui.Screen("container", "x", "At what price are you selling?", 7, [
            S(10, "Same as Best Offer", 1, "", [f"Unit price: {ask:,.1f} coins"]),
            S(12, "Best Offer -0.1", 1, "", [f"Unit price: {ask - 0.1:,.1f} coins"]),
            S(16, "Custom Price", 1, "", ["Click to specify!"])])

    def buy_confirm(self):
        lore = [f"Price per unit: {self.pending['price']:,.1f} coins", f"Order: {self.pending['amount']}x"]
        return bzgui.Screen("container", "x", "Confirm Buy Order", 6, [
            S(13, "Buy Order", 1, "", lore + (["Placing orders is on cooldown!"] if self.cooldown else []))])

    def sell_confirm(self):
        lore = [f"Price per unit: {self.pending['price']:,.1f} coins"]
        if self.cur.startswith("ESSENCE_"):
            lore.append(f"Selling: {self.pending.get('sell_qty', self.storage.get(self.cur, 0)):,}x "
                        f"{self.prods[self.cur]['name']}")
        return bzgui.Screen("container", "x", "Confirm Sell Offer", 8, [
            S(13, "Sell Offer", 1, "", lore + (["Placing orders is on cooldown!"] if self.cooldown else []))])

    def craft_menu(self):
        """'Craft Item': Quick Craft suggestions (slots 16/25/34) for whatever the inventory can make."""
        can = [out for out, (ings, _) in self.recipes.items() if all(self.held(i) >= q for i, q in ings.items())]
        slots = [S(23, "Barrier", 1, ""), S(26, "More Quick Craft Options", 1, "")]
        for idx, out in zip((16, 25, 34), can):
            slots.append(S(idx, self.prods[out]["name"], 1, out, ["Click to craft!"]))
        return bzgui.Screen("container", "x", "Craft Item", 10, slots)

    def anvil_result(self):
        from bz import anvil as A
        l, r = self.anv["L"], self.anv["R"]
        if not l or l != r:
            return None
        e, n = A.book_parts(l)
        out = A.book_id(e, n + 1)
        return out if out in self.prods and out not in self.anvil_refuse else None

    def anvil_menu(self):
        """/av as recorded 2026-12-16: books in 29/33, preview in 13, Combine Items in 22 (then 'Claim the result')."""
        res = self.anvil_result()
        slots = [S(11, "Item to Upgrade", 1, ""), S(15, "Item to Sacrifice", 1, ""), S(49, "Close", 1, "")]
        if res:
            slots.append(S(13, "Enchanted Book", 1, res, ["This is the item you will get.",
                                                           "Click the ANVIL BELOW to combine."]))
        elif self.anv["L"] and self.anv["R"] and getattr(self, "refuse_text", ""):
            slots.append(S(13, "Anvil", 1, "", [self.refuse_text]))
        else:
            slots.append(S(13, "Anvil", 1, "", ["Place a target item in the left slot"]))
        if self.anv["done"]:
            slots.append(S(22, "Anvil", 1, "", ["Claim the result item above!"]))
        else:
            slots.append(S(22, "Combine Items", 1, "", ["Combine the items in the slots to the"]))
        for idx, side in ((29, "L"), (33, "R")):
            if self.anv[side] and not self.anv["done"]:
                slots.append(S(idx, "Enchanted Book", 1, self.anv[side], ["Combinable in Anvil"]))
        return bzgui.Screen("container", "x", "Anvil", 12, slots, 54)

    def anvil_click(self, idx):
        if idx >= 54:                                   # a player inventory slot (Screen.inv_slot mapping)
            k = idx - 54
            inv_i = k + 9 if k < 27 else k - 27
            name, c = self.inv[inv_i]
            side = "L" if not self.anv["L"] else "R" if not self.anv["R"] else None
            if self.cursor is None and (side or not self.anvil_direct):
                if self.anvil_direct:
                    self.anv[side] = self.pid(name)
                else:
                    self.cursor = self.pid(name)        # picked up
                self.inv[inv_i] = (name, c - 1)         # (the slot stays where it is, empty)
        elif idx in (29, 33) and self.cursor is not None:
            side = "L" if idx == 29 else "R"
            if not self.anv[side]:
                self.anv[side], self.cursor = self.cursor, None
        elif idx == 22 and not self.anv["done"] and self.anvil_result():
            self.anv["done"] = True
        elif idx == 13 and self.anv["done"]:
            out = self.anvil_result()
            self.inv.append((self.prods[out]["name"], 1))
            self.combined.append(out)
            self.anv = {"L": None, "R": None, "done": False}
        self.screen_ = self.anvil_menu()

    # --- gui API used by bzauto
    def screen(self):
        return self.screen_

    def inventory(self):
        return [S(i, n, c, self.pid(n)) for i, (n, c) in enumerate(self.inv) if c > 0]     # player slots 0-35

    def key_down(self, code):
        return False

    def close(self):
        if self.cursor is not None:                     # whatever is on the cursor drops back into the inventory
            self.inv.append((self.prods[self.cursor]["name"], 1))
            self.cursor = None
        for side in ("L", "R"):                         # closing the anvil gives the books back
            if self.anv[side] and not self.anv["done"]:
                self.inv.append((self.prods[self.anv[side]]["name"], 1))
                self.anv[side] = None
        self.screen_ = None

    def wait_for(self, pred, timeout=5.0, poll=0.1):
        s = self.screen_
        if not pred(s) and self.pending.pop("loading", False):     # the next poll sees the filled-in menu
            s = self.screen_ = self.craft_menu()
        return s if pred(s) else None

    def wait_change(self, before, timeout=5.0):
        return self.screen_

    def fill_sign(self, text):
        kind = self.pending.pop("sign")
        if kind == "sell_amount":
            self.pending["sell_qty"] = int(text)
            self.screen_ = self.sell_price_menu()
        if kind in ("buy_price", "sell_price"):          # Custom Price
            self.pending["price"] = round(float(text), 1)
            self.screen_ = (self.buy_confirm if kind == "buy_price" else self.sell_confirm)()
        if kind == "flip":                               # Flip Order: no confirm screen, straight back to the list
            o = self.pending.pop("opt")
            qty = o["filled"] - o["claimed"]
            self.orders.remove(o)
            name = o.get("name", self.NAME)
            price = round(float(text), 1)
            self.orders.append({"side": "SELL", "name": name, "amount": qty, "filled": 0, "claimed": 0,
                                "price": price})
            self.flips.append((name, qty, price))
            self.chat.append(f"[Bazaar] Order Flipped! {qty}x {name} for {qty * (price - o['price']):,.1f} coins "
                             f"of total expected profit.")
            self.screen_ = self.manage()
        if kind == "amount":
            self.pending["amount"] = int(text)
            cur = self.prods[self.cur]
            self.screen_ = bzgui.Screen("container", "x", "How much do you want to pay?", 5, [
                S(10, "Same as Top Order", 1, "", [f"Unit price: {cur['bid']:,.1f} coins"]),
                S(12, "Top Order +0.1", 1, "", [f"Unit price: {cur['bid'] + 0.1:,.1f} coins"]),
                S(16, "Custom Price", 1, "", ["Click to specify!"])])

    def execute(self, cmd):
        if cmd == "/av":
            self.screen_ = self.anvil_menu()
        elif cmd == "/craft":
            if self.slow_craft:      # like Hypixel: the title first, the slots a moment later
                self.screen_ = bzgui.Screen("container", "x", "Craft Item", 10, [S(23, "Recipe Required", 1, "")])
                self.pending["loading"] = True
            else:
                self.screen_ = self.craft_menu()
        elif cmd.startswith("/bz "):
            self.cur = self.pid(cmd[4:])
            self.screen_ = self.product()
        else:
            self.screen_ = self.main()

    def click(self, idx, button=0, shift=False):
        s = self.screen_
        if s is not None and s.title == "Anvil":
            return self.anvil_click(idx)
        sl = next(sl for sl in s.slots if sl.index == idx)
        name, cur = sl.name, self.prods[self.cur]
        if s.title == "Craft Item":
            if sl.sb_id in self.recipes:          # one click = one craft
                ings, cnt = self.recipes[sl.sb_id]
                self.crafted.append(sl.sb_id)
                for i, q in ings.items():
                    self.take(i, q)
                self.inv.append((self.prods[sl.sb_id]["name"], cnt))
                self.screen_ = self.craft_menu()
        elif name == "Go Back":
            self.screen_ = self.main()
        elif name == "Manage Orders":
            self.screen_ = self.manage()
        elif name == "Create Buy Order":
            self.screen_ = bzgui.Screen("container", "x", "How many do you want?", 4, [
                S(10, "Buy a stack!", 1, ""), S(16, "Custom Amount", 1, "")])
        elif name == "Custom Amount" and s.title != "How many are you selling?":
            self.pending["sign"] = "amount"
            self.screen_ = bzgui.Screen("sign", "x", "")
        elif name == "Top Order +0.1":
            self.pending["price"] = round(cur["bid"] + 0.1, 1)
            self.screen_ = self.buy_confirm()
        elif name == "Custom Price":
            self.pending["sign"] = "buy_price" if "pay" in s.title else "sell_price"
            self.screen_ = bzgui.Screen("sign", "x", "")
        elif name in ("Buy Order", "Sell Offer") and self.cooldown:
            self.chat.append("[Bazaar] Placing orders is on cooldown for up to 1 minute!")
        elif name == "Buy Order":
            self.orders.append(dict(side="BUY", name=cur["name"], amount=self.pending["amount"], filled=0,
                                    price=self.pending["price"], claimed=0))
            self.chat.append(f"[Bazaar] Buy Order Setup! {self.pending['amount']}x {cur['name']} for 1 coins.")
            self.screen_ = None
        elif name == "Create Sell Offer" and self.cur.startswith("ESSENCE_") and button == 1:
            # essence: only a RIGHT click asks for the amount (a left click offers ALL of it), seen 2026-12-15
            self.screen_ = bzgui.Screen("container", "x", "How many are you selling?", 11, [
                S(10, "Sell 50!", 50, ""), S(14, "Sell all your Essence!", 1, ""),
                S(16, "Custom Amount", 1, "", ["Sell Offer Quantity"]), S(30, "Go Back", 1, "", ["To " + cur["name"]])])
        elif name == "Custom Amount" and s.title == "How many are you selling?":
            self.pending["sign"] = "sell_amount"
            self.screen_ = bzgui.Screen("sign", "x", "")
        elif name == "Create Sell Offer":
            self.screen_ = self.sell_price_menu()
        elif name == "Best Offer -0.1":
            self.pending["price"] = round(cur["ask"] - 0.1, 1)
            self.screen_ = self.sell_confirm()
        elif name == "Sell Offer":
            if self.cur.startswith("ESSENCE_"):
                qty = self.pending.pop("sell_qty", self.storage.get(self.cur, 0))
                self.storage[self.cur] -= qty
            else:
                qty = self.held(self.cur)
                self.take(self.cur, qty)
            self.orders.append(dict(side="SELL", name=cur["name"], amount=qty, filled=0,
                                    price=self.pending["price"], claimed=0))
            self.chat.append(f"[Bazaar] Sell Offer Setup! {qty}x {cur['name']} for 1 coins.")
            self.screen_ = None
        elif name.startswith(("BUY ", "SELL ")):
            o = self.orders[idx - 10]
            oname = o.get("name", self.NAME)
            new = o["filled"] - o["claimed"]
            if button == 1 and o["side"] == "BUY":       # right-click: Order options with Flip Order
                ok = o["filled"] >= o["amount"]
                self.screen_ = bzgui.Screen("container", "x", "Order options", 9, [
                    S(11, "Cancel Order", 1, "", ["Cannot cancel order while there are", "goods to claim!"] if new
                      else ["You will be refunded"]),
                    S(15, "Flip Order", 1, "", ["Directly create a new sell offer for", f"{new}x products.", "",
                      f"Current unit price: {o['price']:,.1f} coins", "Top Offers:",
                      "Click to pick new price!" if ok else "This order can't be flipped until it is filled!"])])
                self.pending["opt"] = o
            elif new > 0:
                o["claimed"] = o["filled"]
                if o["side"] == "BUY":
                    if self.pid(oname).startswith("ESSENCE_"):
                        self.storage[self.pid(oname)] = self.storage.get(self.pid(oname), 0) + new
                    elif self.pid(oname).startswith("ENCHANTMENT_"):
                        self.inv.extend([(oname, 1)] * new)       # books don't stack: one per slot
                    else:
                        self.inv.append((oname, new))
                        self.run_compactor()
                    self.chat.append(f"[Bazaar] Claimed {new}x {oname} worth {new * o['price']:,.1f} coins "
                                     f"bought for {o['price']} each!")
                else:
                    self.chat.append(f"[Bazaar] Claimed {new * o['price'] * 0.9875:,.1f} coins from selling "
                                     f"{new}x {oname} at {o['price']} each!")
                if o["claimed"] >= o["amount"]:
                    self.orders.remove(o)
                self.screen_ = self.manage()
            else:
                self.screen_ = bzgui.Screen("container", "x", "Order options", 9, [S(13, "Cancel Order", 1, "")])
                self.pending["opt"] = o
        elif name == "Flip Order":
            if any("pick new price" in l for sl in s.slots if sl.name == "Flip Order" for l in sl.lore):
                self.pending["sign"] = "flip"
                self.screen_ = bzgui.Screen("sign", "x", "")
        elif name == "Cancel Order" and getattr(self, "cancel_fails", False):
            self.pending.pop("opt")
            self.chat.append("[Bazaar] There was an error cancelling your order!")
            self.screen_ = self.manage()
        elif name == "Cancel Order":
            o = self.pending.pop("opt")
            self.orders.remove(o)
            self.chat.append("[Bazaar] Cancelled! Refunded 100 coins from cancelling Buy Order!")
            self.screen_ = self.manage()


class CleanNameTest(unittest.TestCase):
    def test_icons_and_mojibake(self):
        self.assertEqual(bzgui.clean("\u00ee\u20ac? Flawless Ruby Gemstone"), "Flawless Ruby Gemstone")
        self.assertEqual(bzgui.clean("\ue001 Fine Sapphire Gemstone"), "Fine Sapphire Gemstone")
        self.assertEqual(bzgui.clean("Bazaar \u00e2\u017e\u0153 Mining"), "Bazaar \u279c Mining")
        self.assertEqual(bzgui.clean("Enchanted Coal"), "Enchanted Coal")


class FlipOrderTest(unittest.TestCase):
    """A filled flip buy -> right-click -> Flip Order -> price sign (recorded 2026-12-15 15:07)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        self.addCleanup(self.m.stop)
        self.bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = self.bz.execute
        self.t = make_trader(self.bz, self.tmp)

    def filled_buy(self, n=64, price=100.1):
        t, bz = self.t, self.bz
        self.assertTrue(t.place_buy("ENCHANTED_COAL", n, price))
        flush(t, bz)
        bz.orders[0]["filled"] = n

    def test_filled_flip_is_flipped_not_claimed(self):
        t, bz = self.t, self.bz
        self.filled_buy()
        s, claimed = t.claim_all(t.open_manage())
        self.assertTrue(claimed)
        self.assertEqual(bz.inv, [])                                    # nothing went through the inventory
        self.assertEqual(bz.flips, [(bz.NAME, 64, 119.9)])              # best offer 120 - 0.1
        self.assertEqual([(o["side"], o["amount"]) for o in bz.orders], [("SELL", 64)])
        lot = t.ledger.items["ENCHANTED_COAL"].lot
        self.assertEqual((lot.qty, round(lot.cost, 1)), (64, 100.1))   # booked as bought at the order's price
        bz.orders[0]["filled"] = 64                                     # the offer sells: coins booked as profit
        t.claim_all(t.open_manage())
        self.assertEqual(t.ledger.items["ENCHANTED_COAL"].lot.qty, 0)
        self.assertGreater(t.ledger.realised, 0)

    def test_flips_even_when_the_inventory_is_full(self):
        t, bz = self.t, self.bz
        self.filled_buy()
        bz.inv = [("Dirt", 64)] * 36
        t.claim_all(t.open_manage())
        self.assertEqual(len(bz.flips), 1)

    def test_never_flips_under_the_floor(self):
        t, bz = self.t, self.bz
        self.filled_buy()
        self.bz.orders[0]["price"] = 125.0                              # paid more than it sells for now
        t.claim_all(t.open_manage())
        self.assertEqual(bz.flips, [])
        self.assertIn((bz.NAME, 64), bz.inv)                            # claimed the normal way instead

    def test_craft_ingredients_are_claimed_not_flipped(self):
        t, bz = self.t, self.bz
        self.filled_buy()
        t.ledger.get("ENCHANTED_COAL").craft_to = "ENCHANTED_COAL_BLOCK"
        t.claim_all(t.open_manage())
        self.assertEqual(bz.flips, [])
        self.assertIn((bz.NAME, 64), bz.inv)


def make_trader(bz, tmp, dry=False):
    prods = data.parse_bazaar({"success": True, "products": {pid: {
        "sell_summary": [{"amount": 5000, "pricePerUnit": d["bid"], "orders": 2}],
        "buy_summary": [{"amount": 5000, "pricePerUnit": d["ask"], "orders": 2}],
        "quick_status": {"sellOrders": 2, "buyOrders": 2, "sellMovingWeek": 5_000_000, "buyMovingWeek": 5_000_000}}
        for pid, d in bz.prods.items()}})
    names = data.NameMap({pid: d["name"] for pid, d in bz.prods.items()})
    events = FakeEQ()
    with mock.patch.object(data, "load_items", return_value=(names, {})), \
            mock.patch.object(bzauto.Trader, "refresh_market", lambda self: None):
        t = bzauto.Trader(bz, events, dry, None)
    t.ledger = trader.Ledger(os.path.join(tmp, "state.json"))
    t.use_cmd = True
    t.refresh_market = lambda: (setattr(t, "products", prods), setattr(t, "name_idx", trader.name_index(names, prods)))
    t.products = prods
    t.name_idx = trader.name_index(names, prods)
    t.sleep = lambda secs: flush(t, bz)
    return t


def flush(t, bz):
    while bz.chat:
        t.on_chat(bz.chat.pop(0))


def set_price(t, bz, pid, bid=None, ask=None):
    """Move a price in-game AND in the API snapshot (top level of the book too)."""
    p = t.products[pid]
    if bid is not None:
        bz.prods[pid]["bid"] = p.bid = bid
        p.bids = [{"amount": 5000, "pricePerUnit": bid, "orders": 2}] + p.bids[1:]
    if ask is not None:
        bz.prods[pid]["ask"] = p.ask = ask
        p.asks = [{"amount": 5000, "pricePerUnit": ask, "orders": 2}] + p.asks[1:]


class CraftMarginTest(unittest.TestCase):
    def test_margin_uses_the_crafted_product(self):
        bz = FakeBazaar(1000.0, 1200.0)
        with tempfile.TemporaryDirectory() as tmp:
            t = make_trader(bz, tmp)
            t.products["OUT"] = types.SimpleNamespace(bid=1500.0, ask=2000.0)
            it = t.ledger.get("ENCHANTED_COAL")
            it.craft_to, it.craft_q, it.craft_count = "OUT", 2, 1
            self.assertGreater(t.margin_for("ENCHANTED_COAL", 900.0), 0.05)    # 2x900 -> sells ~1978 after tax
            self.assertLess(t.margin_for("ENCHANTED_COAL", 1000.0), 0)        # 2x1000 > 1978
            it.craft_to = ""
            self.assertAlmostEqual(t.margin_for("ENCHANTED_COAL", 100.0),
                                   trader.flip_margin(100.0, bz.ask - 0.1, t.tax))


class ChainTest(unittest.TestCase):
    """Multi-step crafts. Made-up recipes: 10 Ender Pearl -> 1 Ench Pearl (one-ingredient step, compressed as pearls
    arrive), 4 Ench Pearl -> 1 Absolute Pearl; and 2 Ench Pearl + 1 Enchanted Iron -> 1 Pearl Gizmo."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        self.addCleanup(self.m.stop)
        bz = self.bz = FakeBazaar(bid=100.0, ask=110.0)
        bz.add("PEARL", "Ender Pearl", 5.0, 6.0)
        bz.add("ENCH_PEARL", "Ench Pearl", 60.0, 70.0)               # 10 x 5.1 = 51 < 60.1: crafting it is cheaper
        bz.add("ABS_PEARL", "Absolute Pearl", 240.0, 260.0)          # 40 x 5.1 = 204 -> 259.9 (~25%)
        bz.add("ENCHANTED_IRON", "Enchanted Iron", 300.0, 320.0)
        bz.add("GIZMO", "Pearl Gizmo", 400.0, 450.0)                 # 20 x 5.1 + 300.1 = 402.1 -> 449.9
        bz.recipes["ENCH_PEARL"] = ({"PEARL": 10}, 1)
        bz.recipes["ABS_PEARL"] = ({"ENCH_PEARL": 4}, 1)
        bz.recipes["GIZMO"] = ({"ENCH_PEARL": 2, "ENCHANTED_IRON": 1}, 1)
        self.exec.side_effect = bz.execute
        self.t = make_trader(bz, self.tmp)
        self.t.purse = lambda: 20_000_000

    STEP = ("ENCH_PEARL", 4, 1, (("PEARL", 10),))
    ABS = types.SimpleNamespace(opp=types.SimpleNamespace(
        kind="craft", output="ABS_PEARL", count=1, inputs=(("PEARL", 40),), steps=(STEP,),
        final=(("ENCH_PEARL", 4),)), n=5)
    GIZMO = types.SimpleNamespace(opp=types.SimpleNamespace(
        kind="craft", output="GIZMO", count=1, inputs=(("ENCHANTED_IRON", 1), ("PEARL", 20)),
        steps=(("ENCH_PEARL", 2, 1, (("PEARL", 10),)),), final=(("ENCH_PEARL", 2), ("ENCHANTED_IRON", 1))), n=5)

    def order(self, side, name):
        return next((o for o in self.bz.orders if o["side"] == side and o["name"] == name), None)

    def start(self, plan):
        t = self.t
        t.pick_flips = lambda cap, free: [plan]
        t.cycle()
        flush(t, self.bz)
        t.pick_flips = lambda cap, free: []
        for it in t.craft_leaves(plan.opp.output).values():
            it.buy_started -= 60

    def run_cycles(self, n):
        for _ in range(n):
            self.t.cycle()
            flush(self.t, self.bz)

    def test_deep_chain_compresses_as_raw_items_arrive(self):
        t, bz = self.t, self.bz
        self.start(self.ABS)
        pearl = self.order("BUY", "Ender Pearl")
        self.assertEqual((pearl["amount"], pearl["price"]), (200, 5.1))      # 5 x 40 raw pearls, one buy order
        self.assertEqual(len(bz.orders), 1)
        self.assertEqual(t.chain_steps("ABS_PEARL")[-1][0], "ABS_PEARL")       # the craft list ends with the final
        self.assertAlmostEqual(t.margin_for("PEARL", 5.1), trader.flip_margin(204.0, 259.9, t.tax))

        pearl["filled"] = 35                            # 35 pearls: 3 Ench Pearls now (not enough for a final)
        self.run_cycles(1)
        mid = t.ledger.get("ENCH_PEARL")
        self.assertEqual((mid.lot.qty, mid.craft_mid, mid.craft_to), (3, True, "ABS_PEARL"))
        self.assertAlmostEqual(mid.lot.cost, 51.0)
        self.assertEqual(t.ledger.get("PEARL").lot.qty, 5)
        self.assertIsNone(self.order("SELL", "Ench Pearl"))                   # an intermediate is never sold
        self.assertEqual(self.order("BUY", "Ender Pearl")["amount"], 200)     # still buying the rest

        pearl["filled"] = 200                           # the rest: 17 more Ench Pearls, then 5 Absolute Pearls
        self.run_cycles(1)
        out = t.ledger.get("ABS_PEARL")
        self.assertEqual(out.lot.qty, 5)
        self.assertAlmostEqual(out.lot.cost, 204.0)                           # 40 pearls x 5.1, carried step to step
        self.assertEqual((t.ledger.get("PEARL").lot.qty, t.ledger.get("ENCH_PEARL").lot.qty), (0, 0))
        self.assertEqual(self.order("SELL", "Absolute Pearl")["amount"], 5)
        self.order("SELL", "Absolute Pearl")["filled"] = 5
        self.run_cycles(2)
        self.assertEqual(t.craft_groups(), [])
        self.assertAlmostEqual(t.ledger.realised, 5 * (259.9 * 0.9875 - 204.0), places=0)

    def test_chain_with_a_two_ingredient_final(self):
        t, bz = self.t, self.bz
        self.start(self.GIZMO)
        pearl, iron = self.order("BUY", "Ender Pearl"), self.order("BUY", "Enchanted Iron")
        self.assertEqual((pearl["amount"], iron["amount"]), (100, 5))
        pearl["filled"] = 100                           # pearls compress to 10 Ench Pearls; no iron yet
        self.run_cycles(1)
        self.assertEqual(t.ledger.get("ENCH_PEARL").lot.qty, 10)
        self.assertEqual(t.ledger.get("GIZMO").lot.qty, 0)
        iron["filled"] = 5
        self.run_cycles(1)
        gizmo = t.ledger.get("GIZMO")
        self.assertEqual(gizmo.lot.qty, 5)
        self.assertAlmostEqual(gizmo.lot.cost, 20 * 5.1 + 300.1)
        self.assertEqual(self.order("SELL", "Pearl Gizmo")["amount"], 5)

    def test_dropped_chain_writes_off_unsellable_intermediates(self):
        t, bz = self.t, self.bz
        del t.products["ENCH_PEARL"]                    # an intermediate the Bazaar doesn't sell
        self.start(self.ABS)
        pearl = self.order("BUY", "Ender Pearl")
        pearl["filled"] = 30
        self.run_cycles(1)
        self.assertEqual(t.ledger.get("ENCH_PEARL").lot.qty, 3)               # counted by its SkyBlock id
        set_price(t, bz, "PEARL", bid=20.0)             # pearls outbid far: the chain no longer pays
        set_price(t, bz, "ABS_PEARL", ask=100.0)
        self.run_cycles(2)
        self.assertEqual([o for o in bz.orders if o["side"] == "BUY"], [])
        self.assertEqual(t.craft_groups(), [])          # no complete Absolute Pearl: the group is over...
        self.assertEqual(t.ledger.get("ENCH_PEARL").lot.qty, 0)               # ...the 3 Ench Pearls written off
        self.assertAlmostEqual(t.ledger.realised, -3 * 51.0)

    def test_compactor_does_the_raw_step(self):
        t, bz = self.t, self.bz
        bz.compactor = {"PEARL": ("ENCH_PEARL", 10)}
        t.compact = {"PEARL": ("ENCH_PEARL", 10)}
        self.start(self.ABS)
        pearl = self.order("BUY", "Ender Pearl")
        pearl["filled"] = 35                            # claimed -> the compactor makes 3 Ench Pearls, 5 pearls stay
        self.run_cycles(1)
        self.assertEqual(bz.inv.count(("Ench Pearl", 3)), 1)
        mid = t.ledger.get("ENCH_PEARL")
        self.assertEqual((mid.lot.qty, mid.craft_mid), (3, True))
        self.assertAlmostEqual(mid.lot.cost, 51.0)
        self.assertEqual(t.ledger.get("PEARL").lot.qty, 5)
        pearl["filled"] = 200
        self.run_cycles(1)
        self.assertEqual(t.ledger.get("ABS_PEARL").lot.qty, 5)
        self.assertAlmostEqual(t.ledger.get("ABS_PEARL").lot.cost, 204.0)
        self.assertNotIn("ENCH_PEARL", bz.crafted)      # never Quick Crafted: the compactor did it
        self.assertEqual(bz.crafted.count("ABS_PEARL"), 5)

    def test_compactor_inputs_are_not_flipped_or_crafted(self):
        t = self.t
        t.compact = {"PEARL": ("ENCH_PEARL", 10)}
        flip = types.SimpleNamespace(kind="flip", output="PEARL", inputs=(("PEARL", 1),), steps=(), final=())
        craft = types.SimpleNamespace(kind="craft", output="ENCH_PEARL", inputs=(("PEARL", 10),), steps=(), final=())
        mixed = types.SimpleNamespace(kind="craft", output="GIZMO", inputs=(("ENCHANTED_IRON", 1), ("PEARL", 21)),
                                      steps=(("ENCH_PEARL", 2, 1, (("PEARL", 10),)),),
                                      final=(("ENCH_PEARL", 2), ("ENCHANTED_IRON", 1), ("PEARL", 1)))
        self.assertTrue(t.compactor_clash(flip))
        self.assertTrue(t.compactor_clash(craft))
        self.assertTrue(t.compactor_clash(mixed))       # a raw pearl in the final would be compacted away
        self.assertFalse(t.compactor_clash(self.ABS.opp))
        self.assertFalse(t.compactor_clash(self.GIZMO.opp))

    def test_chain_plan_and_sets(self):
        steps = [["ENCH_PEARL", 2, 1, [["PEARL", 10]]], ["GIZMO", 1, 1, [["ENCH_PEARL", 2], ["ENCHANTED_IRON", 1]]]]
        crafts, need = bzauto.Trader.chain_plan(steps, {"ENCH_PEARL": 3}, 4)   # 3 Ench Pearls already made
        self.assertEqual(crafts, {"GIZMO": 4, "ENCH_PEARL": 5})
        self.assertEqual((need["PEARL"], need["ENCHANTED_IRON"]), (50, 4))
        t = self.t
        for pid, q in (("PEARL", 20), ("ENCHANTED_IRON", 1)):
            it = t.ledger.get(pid)
            it.craft_to, it.craft_q, it.craft_n, it.craft_steps = "GIZMO", q, 4, steps
            it.lot = trader.Lot(qty={"PEARL": 25, "ENCHANTED_IRON": 4}[pid], cost=1.0)
        mid = t.ledger.get("ENCH_PEARL")
        mid.craft_to, mid.craft_q, mid.craft_n, mid.craft_steps, mid.craft_mid = "GIZMO", 2, 4, steps, True
        mid.lot = trader.Lot(qty=3, cost=10.0)
        self.assertEqual(t.chain_sets("GIZMO"), 2)      # 3 made + 25 pearls (2 more) = 5 Ench Pearls -> 2 Gizmos
        self.assertEqual(set(t.craft_leaves("GIZMO")), {"PEARL", "ENCHANTED_IRON"})

    def test_chain_fit_counts_only_what_waits(self):
        t, bz = self.t, self.bz
        bz.inv = [("Dirt", 64)] * 26                    # 10 free - 2 spare = 8 slots
        bz.add("DIRT", "Dirt", 1.0, 2.0)
        # pearls are compressed on arrival (12 loads x 8 slots x 64 / 40 = 153); only the product waits
        self.assertEqual(t.chain_fit(self.ABS.opp), 12 * 8 * 64 // 40)
        # Gizmo: Ench Pearls (2) + iron (1) wait for each other, plus the product: 4 a craft -> ~2 slots per 32
        n = t.chain_fit(self.GIZMO.opp)
        self.assertLessEqual(math.ceil(2 * n / 64) + math.ceil(n / 64) + math.ceil(n / 64), 8)
        self.assertGreater(n, 100)


class CraftGroupTest(unittest.TestCase):
    """A 2-ingredient craft: 2 Enchanted Coal + 1 Enchanted Iron -> 1 Tarantula Silk (made-up recipe)."""
    PLAN = types.SimpleNamespace(opp=types.SimpleNamespace(
        kind="craft", output="TARANTULA_SILK", count=1, inputs=(("ENCHANTED_COAL", 2), ("ENCHANTED_IRON", 1))), n=50)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        bzauto.GAME_LOG = os.path.join(self.tmp, "latest.log")
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        bz = self.bz = FakeBazaar(bid=100.0, ask=110.0)
        bz.add("ENCHANTED_IRON", "Enchanted Iron", 300.0, 320.0)
        bz.add("TARANTULA_SILK", "Tarantula Silk", 550.0, 600.0)     # 2x100.1 + 300.1 = 500.3 -> 599.9 (~18%)
        bz.recipes["TARANTULA_SILK"] = ({"ENCHANTED_COAL": 2, "ENCHANTED_IRON": 1}, 1)
        self.exec.side_effect = bz.execute
        self.t = make_trader(bz, self.tmp)
        self.t.purse = lambda: 20_000_000

    def tearDown(self):
        self.m.stop()

    def order(self, side, name):
        return next((o for o in self.bz.orders if o["side"] == side and o["name"] == name), None)

    def start_craft(self):
        t = self.t
        t.pick_flips = lambda cap, free: [self.PLAN]
        t.cycle()
        flush(t, self.bz)
        t.pick_flips = lambda cap, free: []
        coal, iron = self.order("BUY", "Enchanted Coal"), self.order("BUY", "Enchanted Iron")
        self.assertEqual((coal["amount"], coal["price"]), (100, 100.1))     # 50 crafts x 2
        self.assertEqual((iron["amount"], iron["price"]), (50, 300.1))      # 50 crafts x 1
        for pid in ("ENCHANTED_COAL", "ENCHANTED_IRON"):
            it = t.ledger.get(pid)
            self.assertEqual((it.craft_to, it.craft_n), ("TARANTULA_SILK", 50))
            it.buy_started -= 60                        # (the 'order gone' check waits 20 s)
        return coal, iron

    def run_cycles(self, n):
        for _ in range(n):
            self.t.cycle()
            flush(self.t, self.bz)

    def test_two_ingredient_craft_end_to_end(self):
        t, bz = self.t, self.bz
        coal, iron = self.start_craft()
        self.assertAlmostEqual(t.margin_for("ENCHANTED_COAL", 100.1), trader.flip_margin(500.3, 599.9, t.tax))

        iron["filled"] = 50                             # only the iron filled: nothing to craft yet
        self.run_cycles(1)
        self.assertEqual(t.ledger.get("ENCHANTED_IRON").lot.qty, 50)
        self.assertIsNone(self.order("SELL", "Enchanted Iron"))           # an ingredient is never sold
        self.assertEqual(t.ledger.get("TARANTULA_SILK").lot.qty, 0)

        coal["filled"] = 100                            # the set is complete: craft, then list the silk
        self.run_cycles(1)
        silk = t.ledger.get("TARANTULA_SILK")
        self.assertEqual(silk.lot.qty, 50)
        self.assertAlmostEqual(silk.lot.cost, 2 * 100.1 + 300.1)          # the whole recipe's cost
        self.assertEqual(t.ledger.get("ENCHANTED_COAL").lot.qty, 0)
        self.assertEqual(t.ledger.get("ENCHANTED_IRON").lot.qty, 0)
        sell = self.order("SELL", "Tarantula Silk")
        self.assertEqual((sell["amount"], sell["price"]), (50, 599.9))
        self.assertEqual([o for o in bz.orders if o["side"] == "BUY"], [])

        sell["filled"] = 50
        self.run_cycles(2)
        self.assertEqual(bz.orders, [])
        self.assertAlmostEqual(t.ledger.realised, 50 * (599.9 * 0.9875 - 500.3), places=0)
        self.assertEqual(t.craft_groups(), [])          # the plan is over

    def test_craft_menu_that_loads_late(self):
        t, bz = self.t, self.bz
        bz.slow_craft = True
        coal, iron = self.start_craft()
        iron["filled"], coal["filled"] = 50, 100
        self.run_cycles(1)
        self.assertEqual(t.ledger.get("TARANTULA_SILK").lot.qty, 50)
        self.assertEqual(self.order("SELL", "Tarantula Silk")["amount"], 50)

    def test_outbid_ingredient_is_chased_while_the_craft_pays(self):
        t, bz = self.t, self.bz
        coal, iron = self.start_craft()
        iron["filled"] = 50
        set_price(t, bz, "ENCHANTED_COAL", bid=105.0)   # coal outbid a little: 2x105.1 + 300.1 still makes ~15%
        self.run_cycles(1)
        self.assertEqual(self.order("BUY", "Enchanted Coal")["price"], 105.1)
        self.assertEqual(t.ledger.get("ENCHANTED_IRON").lot.qty, 50)
        self.assertIsNone(self.order("SELL", "Enchanted Iron"))           # held for the craft
        self.assertFalse(t.ledger.get("ENCHANTED_COAL").craft_stop)

    def test_outbid_ingredient_in_a_penny_war_jumps(self):
        t, bz = self.t, self.bz
        coal, iron = self.start_craft()
        iron["filled"] = 50
        set_price(t, bz, "ENCHANTED_COAL", bid=105.0)
        t.products["ENCHANTED_COAL"].bids[0]["orders"] = 8       # 8 rivals at the top: a penny war
        self.run_cycles(1)
        # an ingredient steps into the spread (10% of 105 -> 110 = 0.5), not +0.1, so the held iron isn't stuck
        self.assertEqual(self.order("BUY", "Enchanted Coal")["price"], 105.5)

    def test_outbid_ingredient_drops_the_whole_craft(self):
        t, bz = self.t, self.bz
        coal, iron = self.start_craft()
        iron["filled"] = 20                             # 20 iron held, 30 still on order
        set_price(t, bz, "ENCHANTED_COAL", bid=200.0)   # coal outbid far: 2x200.1 + 300.1 > the silk's price
        self.run_cycles(1)
        self.assertEqual([o for o in bz.orders if o["side"] == "BUY"], [])   # BOTH buys cancelled as a unit
        with open(bzauto.LOG_FILE, encoding="utf-8") as f:
            self.assertIn("Dropping the Tarantula Silk craft", f.read())
        self.assertEqual(t.craft_groups(), [])          # no order of the group open: the plan is over...
        self.assertEqual(t.ledger.get("ENCHANTED_IRON").lot.qty, 20)
        sell = self.order("SELL", "Enchanted Iron")     # ...and the iron it holds is sold back
        self.assertEqual((sell["amount"], sell["price"]), (20, 319.9))

    def test_finish_drops_crafts(self):
        t, bz = self.t, self.bz
        self.start_craft()
        t.finish = True
        self.run_cycles(3)
        self.assertEqual([o for o in bz.orders if o["side"] == "BUY"], [])
        self.assertEqual(t.craft_groups(), [])
        self.assertTrue(t.finished())

    def test_batch_fits_the_inventory(self):
        t, bz = self.t, self.bz
        bz.inv = [("Dirt", 64)] * 30                    # 6 free slots - 2 spare = 4: 3 coal + 1 iron... + silk
        bz.add("DIRT", "Dirt", 1.0, 2.0)
        n = t.craft_fit([("ENCHANTED_COAL", 2), ("ENCHANTED_IRON", 1)], 1)
        need = math.ceil(2 * n / 64) + math.ceil(n / 64) + math.ceil(n / 64)
        self.assertLessEqual(need, 4)
        self.assertGreater(n, 0)
        self.assertEqual(t.craft_fit([("ENCHANTED_COAL", 160)], 1), 3 * 4 * 64 // 160)   # one ingredient: 3 loads

    def test_stack_sizes_are_learned_and_used(self):
        t, bz = self.t, self.bz
        bz.add("ENCHANTED_ENDER_PEARL", "Enchanted Ender Pearl", 230.0, 260.0)
        t.products["ENCHANTED_ENDER_PEARL"] = t.products["ENCHANTED_COAL"]
        bz.inv = [("Dirt", 64)] * 6
        bz.add("DIRT", "Dirt", 1.0, 2.0)
        inv = [bzgui.Slot(i, "Enchanted Ender Pearl", 16, "ENCHANTED_ENDER_PEARL", [], 16) for i in range(2)]
        t.learn_stacks(inv)
        self.assertEqual(t.stack("ENCHANTED_ENDER_PEARL"), 16)
        self.assertEqual(bzauto.Trader.load_stacks()["ENCHANTED_ENDER_PEARL"], 16)        # remembered on disk
        # 30 free - 2 spare = 28 slots x 16 = 448 pearls a load; 3 loads / 80 per craft = 16 crafts, not 64's 67
        self.assertEqual(t.craft_fit([("ENCHANTED_ENDER_PEARL", 80)], 1), 3 * 28 * 16 // 80)
        page = [bzgui.Slot(13, "Enchanted Coal", 1, "", [], 64)]                         # product page: no id
        t.learn_stacks(page, "ENCHANTED_COAL", "Enchanted Coal")
        self.assertEqual(t.stack("ENCHANTED_COAL"), 64)


class EssenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()

    def tearDown(self):
        self.m.stop()

    def test_essence_is_claimed_into_storage_and_sold_by_amount(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        bz.add("ESSENCE_UNDEAD", "Undead Essence", 418.0, 455.3)
        bz.storage["ESSENCE_UNDEAD"] = 3814                   # the player's own essence
        bz.inv = [("Enchanted Coal", 64)] * 36                # inventory full: essence still gets claimed
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.pick_flips = lambda cap, free: []
        self.assertTrue(t.place_buy("ESSENCE_UNDEAD", 8248, 418.1))
        bz.orders[0]["filled"] = 8248
        t.cycle()
        flush(t, bz)
        self.assertEqual(t.ledger.get("ESSENCE_UNDEAD").lot.qty, 8248)
        sell = next(o for o in bz.orders if o["side"] == "SELL")
        self.assertEqual((sell["amount"], sell["price"]), (8248, 455.2))   # only ours, typed in
        self.assertEqual(bz.storage["ESSENCE_UNDEAD"], 3814)                # the player's own stays


class ManipulationTest(unittest.TestCase):
    """Bait orders (tiny orders a tick past ours) and price spikes must not make the trader chase or overpay."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        self.bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = self.bz.execute
        self.t = make_trader(self.bz, self.tmp)
        self.t.pick_flips = lambda cap, free: []

    def tearDown(self):
        self.m.stop()

    def bait(self, side, price):
        """One item at `price` on top of the book, in-game and in the API."""
        p = self.t.products["ENCHANTED_COAL"]
        lvl = {"amount": 1, "pricePerUnit": price, "orders": 1}
        if side == "bid":
            p.bids, p.bid, self.bz.bid = [lvl] + p.bids, price, price
        else:
            p.asks, p.ask, self.bz.ask = [lvl] + p.asks, price, price

    def test_bait_buy_order_is_not_chased(self):
        t, bz = self.t, self.bz
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        self.bait("bid", 104.0)                            # 1 coal at 104 above our 100.1
        t.cycle()
        self.assertEqual([o["price"] for o in bz.orders], [100.1])   # kept, not cancelled

    def test_bait_sell_offer_is_not_chased(self):
        t, bz = self.t, self.bz
        t.ledger.bought("ENCHANTED_COAL", 50, 100.0)
        t.ledger.get("ENCHANTED_COAL").listed = time.time()
        bz.orders.append(dict(side="SELL", name=bz.NAME, amount=50, filled=0, price=119.9, claimed=0))
        self.bait("ask", 112.0)                            # 1 coal offered at 112 under our 119.9
        t.cycle()
        self.assertEqual([o["price"] for o in bz.orders], [119.9])

    def test_bait_buy_is_bypassed_with_custom_price(self):
        t, bz = self.t, self.bz
        self.bait("bid", 101.0)                            # in-game "Top Order +0.1" would give 101.1 (+1%)
        self.assertAlmostEqual(t.buy_price("ENCHANTED_COAL", 100), 100.1)   # we want 100.1
        self.assertTrue(t.place_buy("ENCHANTED_COAL", 100, 100.1))
        self.assertEqual([o["price"] for o in bz.orders], [100.1])         # typed in, not the bait's +0.1

    def test_bait_sell_is_bypassed_with_custom_price(self):
        t, bz = self.t, self.bz
        t.ledger.bought("ENCHANTED_COAL", 50, 100.0)
        bz.inv = [(bz.NAME, 50)]
        self.bait("ask", 117.6)                            # "Best Offer -0.1" would list at 117.5; real sellers at 120
        self.assertTrue(t.place_sell("ENCHANTED_COAL", 100.0, 50))
        self.assertEqual([o["price"] for o in bz.orders], [119.9])

    def test_far_off_menu_price_is_skipped(self):
        t, bz = self.t, self.bz
        t.ledger.bought("ENCHANTED_COAL", 50, 100.0)
        bz.inv = [(bz.NAME, 50)]
        self.bait("ask", 110.0)                            # 8% under: not bait-sized, the data is off: don't guess
        self.assertFalse(t.place_sell("ENCHANTED_COAL", 100.0, 50))
        self.assertEqual(bz.orders, [])

    def test_crowded_new_listing_steps_into_the_spread(self):
        t, bz = self.t, self.bz
        p = t.products["ENCHANTED_COAL"]                    # 6 sellers within 1% of the best offer: a penny war
        p.asks = [{"amount": 900, "pricePerUnit": 120.0 + i * 0.1, "orders": 1} for i in range(6)]
        t.ledger.bought("ENCHANTED_COAL", 50, 100.0)
        bz.inv = [(bz.NAME, 50)]
        self.assertAlmostEqual(t.jump("ENCHANTED_COAL", "sell"), 0.9)       # min(10% of 20, 0.75% of 120)
        self.assertTrue(t.place_sell("ENCHANTED_COAL", 100.0, 50))
        self.assertEqual([o["price"] for o in bz.orders], [119.1])
        t.ledger.note_relist("ENCHANTED_COAL")              # a relist only steps 0.1 (no race to the bottom)
        self.assertAlmostEqual(t.jump("ENCHANTED_COAL", "sell"), 0.1)

    def test_order_cooldown_waits_instead_of_clicking(self):
        t, bz = self.t, self.bz
        bz.cooldown = True
        self.assertFalse(t.place_buy("ENCHANTED_COAL", 100, 100.1))
        self.assertTrue(t.cooling())
        bz.cooldown = False
        self.assertFalse(t.place_buy("ENCHANTED_COAL", 100, 100.1))         # still cooling: no menus opened
        self.assertEqual(bz.orders, [])
        t.cooldown_until = 0
        self.assertTrue(t.place_buy("ENCHANTED_COAL", 100, 100.1))

    def test_spiked_price_is_valued_at_the_median(self):
        t = self.t
        side = types.SimpleNamespace(median=102.0, mean=102.0, sd=5.0)
        t.trends["ENCHANTED_COAL"] = types.SimpleNamespace(
            ask=side, z_live=lambda which, v: (v - side.mean) / side.sd)            # 120 is 3 sd over: a spike
        self.assertAlmostEqual(t.sell_value("ENCHANTED_COAL"), 101.9)
        self.assertLess(t.margin_for("ENCHANTED_COAL", 100.1), 0.02)           # not worth buying at the spike
        side.sd = 20.0                                                        # normal swing: live price counts
        self.assertAlmostEqual(t.sell_value("ENCHANTED_COAL"), 119.9)


class MouseTest(unittest.TestCase):
    def feed(self, t, positions):
        seen = []
        for mp in positions:
            t.gui.mouse_pos = lambda mp=mp: mp
            t.last_watch = 0
            try:
                t.watch()
                seen.append(False)
            except bzauto.UserActive:
                seen.append(True)
        return seen

    def test_tabbing_out_and_back_is_not_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make_trader(FakeBazaar(1000.0, 1200.0), tmp)
            seen = self.feed(t, [(100.0, 100.0), "away", "away", (400.0, 300.0), (401.0, 300.0)])
            self.assertFalse(any(seen))

    def test_one_jump_or_jitter_is_not_input_but_real_moving_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make_trader(FakeBazaar(1000.0, 1200.0), tmp)
            self.assertFalse(any(self.feed(t, [(100.0, 100.0), (101.0, 102.0), (160.0, 90.0), (160.0, 90.0)])))
            self.assertTrue(self.feed(t, [(200.0, 100.0), (230.0, 110.0)])[-1])


class SimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        bzauto.GAME_LOG = os.path.join(self.tmp, "latest.log")
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()

    def tearDown(self):
        self.m.stop()

    def test_full_flip(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        self.assertTrue(t.place_buy("ENCHANTED_COAL", 640, 100.1))
        self.assertEqual(bz.orders[0]["amount"], 640)
        self.assertEqual(bz.orders[0]["price"], 100.1)
        self.assertTrue(t.ledger.get("ENCHANTED_COAL").buy_started)

        # the order fills; a cycle claims it and lists the coal
        bz.orders[0]["filled"] = 640
        t.pick_flips = lambda cap, free: []
        t.cycle()
        flush(t, bz)
        it = t.ledger.get("ENCHANTED_COAL")
        self.assertEqual(it.lot.qty, 640)
        self.assertAlmostEqual(it.lot.cost, 100.1)
        sells = [o for o in bz.orders if o["side"] == "SELL"]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["price"], 109.9)

        # the offer fills; next cycle claims the coins and books the profit
        sells[0]["filled"] = 640
        t.cycle()
        flush(t, bz)
        self.assertEqual(t.ledger.get("ENCHANTED_COAL").lot.qty, 0)
        self.assertGreater(t.ledger.realised, 0)
        self.assertEqual(bz.orders, [])

    def test_one_sell_offer_per_item(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.ledger.bought("ENCHANTED_COAL", 30, 100.0)
        t.ledger.get("ENCHANTED_COAL").listed = time.time()
        bz.orders.append(dict(side="SELL", name=bz.NAME, amount=10, filled=0, price=109.9, claimed=0))
        bz.inv = [(bz.NAME, 20)]                           # 20 more (e.g. just crafted) while 10 are on offer
        t.pick_flips = lambda cap, free: []
        t.cycle()
        self.assertEqual([o["amount"] for o in bz.orders if o["side"] == "SELL"], [10])   # no second offer
        set_price(t, bz, "ENCHANTED_COAL", ask=109.0)      # undercut: the relist lists all 30 as one offer
        bz.orders[0]["claimed"] = 0
        bz.inv = [(bz.NAME, 20)]
        t.cancel = lambda o, orig=t.cancel: (bz.inv.append((bz.NAME, 10)), orig(o))[1]   # refund the 10
        t.cycle()
        self.assertEqual([o["amount"] for o in bz.orders if o["side"] == "SELL"], [30])

    def test_outbid_buy_is_relisted(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        set_price(t, bz, "ENCHANTED_COAL", bid=101.0)      # someone outbids us
        t.pick_flips = lambda cap, free: []
        t.cycle()
        flush(t, bz)
        self.assertEqual(len(bz.orders), 1)
        self.assertEqual(bz.orders[0]["price"], 101.1)

    def test_outbid_buy_cancelled_then_cut_short_by_a_snipe_is_replaced_next_cycle(self):
        # 2026-12-16 19:48: the Rejuvenate II, Fuming Potato Book and Umber Key buys were cancelled to relist, an AH
        # snipe took over before the re-place, and the re-buy list (a local variable) was gone: never re-placed
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        set_price(t, bz, "ENCHANTED_COAL", bid=101.0)
        t.pick_flips = lambda cap, free: []
        t.snipe_check = lambda: not bz.orders              # a snipe is waiting once the order has been cancelled
        with self.assertRaises(bzauto.SnipeNow):
            t.cycle()
        self.assertEqual(bz.orders, [])
        self.assertEqual(t.ledger.get("ENCHANTED_COAL").rebuy, 100)
        self.assertEqual(type(t.ledger)(t.ledger.path).get("ENCHANTED_COAL").rebuy, 100, "saved to disk")
        t.snipe_check = None
        t.cycle()
        flush(t, bz)
        self.assertEqual([(o["amount"], o["price"]) for o in bz.orders], [(100, 101.1)])
        self.assertEqual(t.ledger.get("ENCHANTED_COAL").rebuy, 0)
        t.cycle()                                          # and only once
        flush(t, bz)
        self.assertEqual(len(bz.orders), 1)

    def test_a_failed_cancel_keeps_the_order(self):
        # 2026-12-15 22:42: "There was an error cancelling your order!" was booked as cancelled (240 Whale Bait lost)
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        set_price(t, bz, "ENCHANTED_COAL", bid=101.0)
        t.pick_flips = lambda cap, free: []
        bz.cancel_fails = True
        t.cycle()
        flush(t, bz)
        self.assertEqual([(o["price"]) for o in bz.orders], [100.1], "the old order stays, no second one")

    def test_dry_run_places_nothing(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp, dry=True)
        self.assertTrue(t.place_buy("ENCHANTED_COAL", 64, 100.1))
        self.assertEqual(bz.orders, [])

    def test_wrong_price_is_refused(self):
        bz = FakeBazaar(bid=150.0, ask=170.0)              # in-game price far from what the API said
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        self.assertFalse(t.place_buy("ENCHANTED_COAL", 64, 100.1))
        self.assertEqual(bz.orders, [])

    def test_cap_counts_held_stock(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.cap = 100_000
        t.ledger.bought("ENCHANTED_COAL", 900, 100.0)        # 90k of stock already held
        self.assertFalse(t.place_buy("ENCHANTED_COAL", 200, 100.1))   # 20k more would break the 100k cap
        self.assertTrue(t.place_buy("ENCHANTED_COAL", 90, 100.1))     # 9k fits
        self.assertEqual([o["amount"] for o in bz.orders], [90])

    def test_new_orders_shrink_to_fit_cap(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.cap = 50_000
        big = types.SimpleNamespace(opp=types.SimpleNamespace(kind="flip", output="ENCHANTED_COAL"), n=5000)
        t.pick_flips = lambda cap, free: [big]
        t.purse = lambda: 20_000_000
        t.cycle()
        self.assertEqual(len(bz.orders), 1)
        self.assertLessEqual(bz.orders[0]["amount"] * bz.orders[0]["price"], 50_000)

    def test_does_not_touch_foreign_orders(self):
        bz = FakeBazaar(bid=100.0, ask=110.0)
        self.exec.side_effect = bz.execute
        bz.orders.append(dict(side="BUY", amount=10, filled=10, price=50.0, claimed=0))  # the player's own
        t = make_trader(bz, self.tmp)
        t.pick_flips = lambda cap, free: []
        t.cycle()
        self.assertEqual(bz.orders[0]["claimed"], 0)

    def test_does_not_outbid_itself(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        t.products["ENCHANTED_COAL"].bid = 100.1              # the top bid is now our own order
        t.pick_flips = lambda cap, free: []
        t.cycle()
        self.assertEqual([o["price"] for o in bz.orders], [100.1])

    def test_one_missed_read_does_not_forget_an_order(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        it = t.ledger.get("ENCHANTED_COAL")
        it.buy_started -= 60
        saved, bz.orders = bz.orders, []                   # one bad read: the order isn't listed
        t.pick_flips = lambda cap, free: []
        t.cycle()
        self.assertTrue(it.buy_started)                    # still counted as open
        t.cycle()
        self.assertFalse(it.buy_started)                   # gone two cycles in a row: finished

    def test_game_log_resumes_after_restart(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        line = "[23:06:52] [Render thread/INFO]: [System] [CHAT] [Bazaar] Claimed 64x Enchanted Coal worth 6,406 coins bought for 100.1 each!\n"
        with open(bzauto.GAME_LOG, "w", encoding="utf-8") as f:
            f.write("[23:00:00] [main/INFO]: start\n")
        t = make_trader(bz, self.tmp)
        t.pump()                                           # first read: start at the end, remember the spot
        with open(bzauto.GAME_LOG, "a", encoding="utf-8") as f:
            f.write(line)                                  # claimed while the trader was stopped
        t2 = make_trader(bz, self.tmp)
        t2.ledger = trader.Ledger(t.ledger.path)
        t2.pump()
        self.assertEqual(t2.ledger.get("ENCHANTED_COAL").lot.qty, 64)

    def test_finish_cancels_buys_and_buys_nothing(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        t.finish = True
        big = types.SimpleNamespace(opp=types.SimpleNamespace(kind="flip", output="ENCHANTED_COAL"), n=50)
        t.pick_flips = lambda cap, free: [big]
        t.purse = lambda: 20_000_000
        t.cycle()
        flush(t, bz)
        self.assertEqual([o for o in bz.orders if o["side"] == "BUY"], [])
        self.assertTrue(t.finished())

    def test_fill_message_wakes_the_wait(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        t = make_trader(bz, self.tmp)
        t.ledger.get("ENCHANTED_COAL").buy_started = 1.0
        t.on_chat("[Bazaar] Your Buy Order for 64x Enchanted Coal was filled!")
        self.assertTrue(t.wake)
        t0 = time.time()
        t.idle(90)
        self.assertLess(time.time() - t0, 1.0)              # (sleep is stubbed in the sim)
        self.assertFalse(t.wake)

    def test_cap_compounds_with_banked_profit(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        t = make_trader(bz, self.tmp)
        t.cap, t.r0, t.compound = 1_000_000, t.ledger.realised, True
        t.ledger.realised += 50_000
        self.assertEqual(t.cap, 1_050_000)
        t.ledger.realised -= 80_000                           # a loss shrinks it
        self.assertEqual(t.cap, 970_000)
        t.compound = False
        self.assertEqual(t.cap, 1_000_000)

    def test_watchdog_chat(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        t.me = "r1zzy"
        for line in ("From [ADMIN] Bob: hello?", "[MOD] Alice: hi everyone",
                     "You are AFK. Move around to return from AFK.",
                     "[MVP+] somebody: r1zzy are you there?", "[VIP] x_y: r1zzy you macroing?"):
            with self.assertRaises(bzauto.Interrupt, msg=line):
                t.route_chat(line)
        for line in ("[MVP+] somebody: anyone selling a macro?", "[WATCHDOG ANNOUNCEMENT] Watchdog has banned 1,234 players",
                     "[VIP] r1zzyfan: hi", "[Bazaar] Buy Order Setup! 1x Enchanted Coal for 100 coins.",
                     "[bzauto] stopped."):
            t.route_chat(line)                              # no alarm

    def test_watchdog_teleport_and_camera(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        state = {"pos": (0.0, 70.0, 0.0), "rot": (90.0, 10.0)}
        with mock.patch.object(bzauto.m, "player", create=True,
                               new=lambda: types.SimpleNamespace(position=state["pos"])), \
                mock.patch.object(bzauto.m, "player_orientation", create=True, new=lambda: state["rot"]):
            t.anchor = None
            t.last_watch = 0
            t.watch()                                          # remembers where we are
            state["pos"] = (0.3, 70.0, 0.2)                    # nudged by a player: fine
            t.last_watch = 0
            t.watch()
            state["rot"] = (130.0, 10.0)                       # someone turned the camera 40 degrees
            t.last_watch = 0
            with self.assertRaises(bzauto.Interrupt):
                t.watch()
            state["rot"] = (90.0, 10.0)
            state["pos"] = (40.0, 70.0, 0.0)                   # teleported
            t.last_watch = 0
            with self.assertRaises(bzauto.Interrupt):
                t.watch()

    def test_watchdog_ignores_the_bazaar_it_left_open(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        t = make_trader(bz, self.tmp)
        bz.screen_ = bz.main()                              # the trader waits with the Bazaar still open
        t.idle(0.3)                                         # no alarm
        other = bzgui.Screen("container", "x", "Ayzen6's Profile", 9, [])
        t.idle = t.idle                                     # a different menu appears mid-wait -> alarm
        orig = bz.screen
        calls = {"n": 0}
        def screen():
            calls["n"] += 1
            return bz.main() if calls["n"] == 1 else other
        bz.screen = screen
        with self.assertRaises(bzauto.Interrupt):
            t.idle(5)
        bz.screen = orig

    def test_your_own_input_pauses_instead_of_alarming(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        with self.assertRaises(bzauto.UserActive):
            t.user_seen("key")
        state = {"pos": (0.0, 70.0, 0.0), "rot": (90.0, 10.0)}
        with mock.patch.object(bzauto.m, "player", create=True,
                               new=lambda: types.SimpleNamespace(position=state["pos"])), \
                mock.patch.object(bzauto.m, "player_orientation", create=True, new=lambda: state["rot"]):
            t.anchor, t.last_watch = None, 0
            t.watch()
            state["rot"] = (150.0, 10.0)                       # you turned the camera yourself
            t.last_watch = 0
            t.watch()                                          # no alarm: you just used the mouse
            t.route_chat("[VIP] me: brb afk")                  # your own chat line: no alarm


class AnvilRulesTest(unittest.TestCase):
    def test_rules(self):
        from bz import anvil as A
        P = lambda bid, ask: types.SimpleNamespace(bid=bid, ask=ask)
        prods = {"ENCHANTMENT_SHARPNESS_5": P(1e5, 1.2e5), "ENCHANTMENT_SHARPNESS_6": P(2e6, 2.5e6),
                 "ENCHANTMENT_SHARPNESS_7": P(7e7, 7.3e7), "ENCHANTMENT_REJUVENATE_1": P(4e4, 4.5e4),
                 "ENCHANTMENT_REJUVENATE_2": P(9e4, 1e5), "ENCHANTMENT_DEDICATION_3": P(1e6, 1.1e6),
                 "ENCHANTMENT_DEDICATION_4": P(1.5e7, 1.8e7), "ENCHANTMENT_ULTIMATE_WISE_5": P(1e6, 1.1e6),
                 "ENCHANTMENT_ULTIMATE_WISE_6": P(2e6, 2.1e6), "ENCHANTMENT_ULTIMATE_CHIMERA_1": P(2.2e7, 2.3e7),
                 "ENCHANTMENT_ULTIMATE_CHIMERA_2": P(5e7, 5.1e7)}
        tmax = {"sharpness": 5}
        none = {"ok": [], "blocked": []}
        ok = lambda pid, learned=none: A.allowed(pid, prods, tmax, learned)[0]
        self.assertFalse(ok("ENCHANTMENT_SHARPNESS_6"))            # above the table max
        self.assertFalse(ok("ENCHANTMENT_SHARPNESS_7"))
        self.assertTrue(ok("ENCHANTMENT_REJUVENATE_2"))            # not a table enchant: allowed by default
        self.assertFalse(ok("ENCHANTMENT_DEDICATION_4"))           # 7.5x two inputs: a drop-only level
        self.assertFalse(ok("ENCHANTMENT_ULTIMATE_WISE_6"))        # ultimates stop at V
        self.assertFalse(ok("ENCHANTMENT_ULTIMATE_CHIMERA_2"))     # unverified and 44m of inputs
        self.assertTrue(ok("ENCHANTMENT_ULTIMATE_CHIMERA_2", {"ok": ["ENCHANTMENT_ULTIMATE_CHIMERA_2"], "blocked": []}))
        self.assertFalse(ok("ENCHANTMENT_REJUVENATE_2", {"ok": [], "blocked": ["ENCHANTMENT_REJUVENATE_2"]}))
        self.assertFalse(ok("ENCHANTMENT_REJUVENATE_1"))           # level I is never made
        rs = A.recipes(prods, tmax, none)
        self.assertEqual([r["output"] for r in rs], ["ENCHANTMENT_REJUVENATE_2"])
        self.assertEqual(rs[0]["ingredients"], {"ENCHANTMENT_REJUVENATE_1": 2})
        self.assertIsNone(A.source_of("ENCHANTMENT_TABLE"))

    def test_learned_file(self):
        from bz import anvil as A
        with tempfile.TemporaryDirectory() as tmp:
            f = os.path.join(tmp, "learned.json")
            A.remember("ENCHANTMENT_X_2", True, f)
            A.remember("ENCHANTMENT_Y_3", False, f)
            self.assertEqual(A.load_learned(f), {"ok": ["ENCHANTMENT_X_2"], "blocked": ["ENCHANTMENT_Y_3"], "suspect": []})
            self.assertEqual(A.remember("ENCHANTMENT_X_2", False, f), "blocked")   # the anvil has the last word
            self.assertEqual(A.load_learned(f)["ok"], [])
            self.assertEqual(A.remember("ENCHANTMENT_Z_2", False, f, sure=False), "suspect")   # maybe lag
            self.assertTrue(A.allowed("ENCHANTMENT_Z_2", {}, {}, A.load_learned(f))[0])        # still planned
            self.assertEqual(A.remember("ENCHANTMENT_Z_2", False, f, sure=False), "blocked")   # twice: refused
            self.assertEqual(A.remember("ENCHANTMENT_W_2", False, f, sure=False), "suspect")
            self.assertEqual(A.remember("ENCHANTMENT_W_2", True, f), "ok")                     # it was lag
            self.assertNotIn("ENCHANTMENT_W_2", A.load_learned(f)["suspect"])


class AnvilTest(unittest.TestCase):
    """Book combines through /av: 2x Rejuvenate I -> II, and the chain 4x I -> 2x II -> III."""
    R1, R2, R3 = "ENCHANTMENT_REJUVENATE_1", "ENCHANTMENT_REJUVENATE_2", "ENCHANTMENT_REJUVENATE_3"

    def setUp(self):
        from bz import anvil as A
        self.A = A
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        bzauto.GAME_LOG = os.path.join(self.tmp, "latest.log")
        p = mock.patch.object(A, "LEARNED_FILE", Path(self.tmp) / "anvil_learned.json")
        p.start()
        self.addCleanup(p.stop)
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        self.addCleanup(self.m.stop)
        bz = self.bz = FakeBazaar(bid=100.0, ask=110.0)
        bz.add(self.R1, "Rejuvenate I", 40_000.0, 45_000.0)
        bz.add(self.R2, "Rejuvenate II", 95_000.0, 100_000.0)     # 2 x 40,000.1 -> 99,999.9 (~23%)
        bz.add(self.R3, "Rejuvenate III", 200_000.0, 220_000.0)   # 4 x 40,000.1 -> 219,999.9 (~36%)
        self.exec.side_effect = bz.execute
        self.t = make_trader(bz, self.tmp)
        self.t.purse = lambda: 20_000_000

    ONE = types.SimpleNamespace(opp=types.SimpleNamespace(
        kind="craft", output="ENCHANTMENT_REJUVENATE_2", count=1, inputs=(("ENCHANTMENT_REJUVENATE_1", 2),)), n=3)
    CHAIN = types.SimpleNamespace(opp=types.SimpleNamespace(
        kind="craft", output="ENCHANTMENT_REJUVENATE_3", count=1, inputs=(("ENCHANTMENT_REJUVENATE_1", 4),),
        steps=(("ENCHANTMENT_REJUVENATE_2", 2, 1, (("ENCHANTMENT_REJUVENATE_1", 2),)),),
        final=(("ENCHANTMENT_REJUVENATE_2", 2),)), n=2)

    def order(self, side, name):
        return next((o for o in self.bz.orders if o["side"] == side and o["name"] == name), None)

    def start(self, plan):
        t = self.t
        t.pick_flips = lambda cap, free: [plan]
        t.cycle()
        flush(t, self.bz)
        t.pick_flips = lambda cap, free: []
        for it in t.craft_leaves(plan.opp.output).values():
            it.buy_started -= 60

    def run_cycles(self, n):
        for _ in range(n):
            self.t.cycle()
            flush(self.t, self.bz)

    def test_books_do_not_stack(self):
        self.assertEqual(self.t.stack(self.R1), 1)
        self.assertEqual(self.t.stack("ENCHANTED_COAL"), 64)

    def test_combine_end_to_end(self):
        t, bz = self.t, self.bz
        self.start(self.ONE)
        buy = self.order("BUY", "Rejuvenate I")
        self.assertEqual(buy["amount"], 6)
        buy["filled"] = 6
        self.run_cycles(1)
        self.assertEqual(bz.combined, [self.R2] * 3)
        out = t.ledger.get(self.R2)
        self.assertEqual(out.lot.qty, 3)
        self.assertAlmostEqual(out.lot.cost, 2 * 40_000.1)
        self.assertEqual(t.ledger.get(self.R1).lot.qty, 0)
        self.assertEqual(self.order("SELL", "Rejuvenate II")["amount"], 3)
        self.assertIn(self.R2, self.A.load_learned()["ok"])          # verified for next time
        self.assertIsNone(bz.screen_)                                # the anvil was closed

    def test_refused_combine_is_remembered_and_the_books_sold(self):
        t, bz = self.t, self.bz
        bz.anvil_refuse = {self.R2}
        self.start(self.ONE)
        self.order("BUY", "Rejuvenate I")["filled"] = 6
        self.run_cycles(1)
        self.assertIn(self.R2, self.A.load_learned()["suspect"])     # one miss could be lag: retried next cycle
        self.assertEqual(t.craft_groups(), [self.R2])
        self.run_cycles(2)
        self.assertEqual(bz.combined, [])
        self.assertIn(self.R2, self.A.load_learned()["blocked"])
        self.assertEqual(t.craft_groups(), [])                       # the plan is over
        self.assertEqual(self.order("SELL", "Rejuvenate I")["amount"], 6)   # the books are sold as normal stock
        self.assertNotIn(self.R2, [r["output"] for r in t.anvil_recipes()])   # and never planned again

    def test_multi_level_chain(self):
        t, bz = self.t, self.bz
        self.start(self.CHAIN)
        buy = self.order("BUY", "Rejuvenate I")
        self.assertEqual(buy["amount"], 8)
        buy["filled"] = 8
        self.run_cycles(1)
        self.assertEqual(bz.combined, [self.R2] * 4 + [self.R3] * 2)
        out = t.ledger.get(self.R3)
        self.assertEqual(out.lot.qty, 2)
        self.assertAlmostEqual(out.lot.cost, 4 * 40_000.1)
        self.assertEqual((t.ledger.get(self.R1).lot.qty, t.ledger.get(self.R2).lot.qty), (0, 0))
        self.assertEqual(self.order("SELL", "Rejuvenate III")["amount"], 2)
        self.assertIsNone(self.order("SELL", "Rejuvenate II"))      # the middle step is never sold

    def test_a_definite_refusal_blocks_at_once(self):
        t, bz = self.t, self.bz
        bz.anvil_refuse = {self.R2}
        bz.refuse_text = "These items cannot be combined!"
        self.start(self.ONE)
        self.order("BUY", "Rejuvenate I")["filled"] = 6
        self.run_cycles(1)
        self.assertIn(self.R2, self.A.load_learned()["blocked"])

    def test_books_that_go_straight_in_are_not_dropped_twice(self):
        bz = self.bz
        bz.anvil_direct = True
        bz.inv = [("Rejuvenate I", 1), ("Rejuvenate I", 1)]
        self.assertTrue(self.t.anvil_combine(self.R2, 1))
        self.assertEqual(bz.combined, [self.R2])
        self.assertIsNone(bz.cursor)

    def test_combine_command(self):
        bz = self.bz
        bz.inv = [("Rejuvenate I", 1), ("Enchanted Coal", 5), ("Rejuvenate I", 1)]
        with mock.patch.object(bzauto, "Trader", lambda *a, **k: self.t):
            bzauto.cmd_combine(bz, [])
        self.assertEqual(bz.combined, [self.R2])
        self.assertEqual([n for n, c in bz.inv if c and n.startswith("Rejuvenate")], ["Rejuvenate II"])
        self.assertIn(self.R2, self.A.load_learned()["ok"])
        self.assertEqual(self.t.ledger.items.get(self.R2), None)       # a test: nothing booked

    def test_anvil_recipes_reach_the_planner(self):
        from bz import engine as e
        t = self.t
        t.anvil_on, t.anvil_tmax = True, {}
        rs = t.anvil_recipes()
        self.assertEqual(sorted(r["output"] for r in rs), [self.R2, self.R3])
        chains = e.enumerate_chains(t.products, rs)
        self.assertIn(self.R3, [o.output for o in chains])            # III from four I via II
        t.anvil_on = False
        self.assertEqual(t.anvil_recipes(), [])


class RejoinTest(unittest.TestCase):
    """Hypixel moving us to another server (2026-12-16: mid-claim into the main lobby) must not end the run."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        bzauto.GAME_LOG = os.path.join(self.tmp, "latest.log")
        bzauto._SERVER.update(moved=0.0, rejoining=False, reboot=0.0, hop=0.0)
        self.state = {"sb": False, "cmds": []}

        def execute(cmd):
            self.state["cmds"].append(cmd)
            if cmd == "/skyblock":
                self.state["sb"] = True
        self.patches = [
            mock.patch.object(bzauto.m, "execute", create=True, new=execute),
            mock.patch.object(bzauto.m, "player_position", create=True, new=lambda: (0.0, 70.0, 0.0)),
            mock.patch.object(bzauto.m, "player_press_sneak", create=True, new=lambda on: None),
            mock.patch.object(bzauto, "in_skyblock", new=lambda: self.state["sb"]),
            mock.patch.object(bzauto, "human", new=lambda lo, hi: 0.0),
            mock.patch.object(bzauto, "_quiet_wait", new=self.fast_wait),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bzauto._SERVER.update(moved=0.0, rejoining=False, reboot=0.0, hop=0.0)

    @staticmethod
    def fast_wait(t, secs, until=None):
        return bool(until()) if until is not None else False

    def test_world_event_raises_server_moved_and_rejoin_runs_skyblock(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        t.gui.revive = lambda: None
        t.events.q.put(types.SimpleNamespace(type="world", connected=False))
        with self.assertRaises(bzauto.ServerMoved):
            t.pump()
        with self.assertRaises(bzauto.ServerMoved):     # still pending until the rejoin clears it
            t.pump()
        bzauto.rejoin_skyblock(t)
        self.assertEqual(self.state["cmds"], ["/skyblock"])
        self.assertEqual(bzauto._SERVER["moved"], 0.0)
        self.assertIsNone(t.log_pos)
        t.pump()                                         # carries on normally

    def test_already_back_in_skyblock_sends_nothing(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        self.state["sb"] = True
        bzauto._SERVER["moved"] = time.time()
        bzauto.rejoin_skyblock(t)
        self.assertEqual(self.state["cmds"], [])

    def test_gives_up_with_an_alarm(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        t.gui.revive = lambda: None
        self.state["cmds"] = []
        with mock.patch.object(bzauto.m, "execute", create=True, new=lambda c: self.state["cmds"].append(c)):
            with self.assertRaises(bzauto.Interrupt):
                bzauto.rejoin_skyblock(t)
        self.assertEqual(len(self.state["cmds"]), bzauto.REJOIN_TRIES)
        self.assertFalse(bzauto._SERVER["rejoining"])

    def _teleport_after(self, t, line):
        """Watch from one spot, see `line` in chat, then jump 25 blocks (the evacuation). Returns what watch() raised."""
        state = {"pos": (0.0, 70.0, 0.0)}
        with mock.patch.object(bzauto.m, "player", create=True,
                               new=lambda: types.SimpleNamespace(position=state["pos"])), \
                mock.patch.object(bzauto.m, "player_orientation", create=True, new=lambda: (90.0, 10.0)):
            t.anchor, t.last_watch = None, 0
            t.watch()
            t.route_chat(line)
            state["pos"] = (25.4, 70.0, 0.0)
            t.last_watch = 0
            try:
                t.watch()
            except BaseException as e:      # noqa: BLE001 (ServerMoved is a BaseException)
                return e
        return None

    def test_scheduled_reboot_evacuation_is_a_server_move_not_an_alarm(self):
        # 2026-12-16 21:01 and 21:32: the restart warning, then 'Evacuating to Hub...' teleported us and the run stopped
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        t.gui.revive = lambda: None
        bzauto._SERVER["reboot"] = 0.0
        e = self._teleport_after(t, "[Important] This server will restart soon: Scheduled Reboot")
        self.assertIsInstance(e, bzauto.ServerMoved)
        self.state["sb"] = True                          # evacuated to the Hub: still SkyBlock
        bzauto.rejoin_skyblock(t)
        self.assertEqual(self.state["cmds"], [])
        self.assertFalse(bzauto.reboot_pending())        # cleared: the next teleport is an alarm again

    def test_server_hop_after_the_reboot_window_is_a_server_move_not_an_alarm(self):
        # 2026-12-18 16:06: 'Sending to server mini64DW...' 4 s after REBOOT_WINDOW ended; no world event on 26.4
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        t.gui.revive = lambda: None
        bzauto._SERVER.update(reboot=0.0, hop=0.0)
        e = self._teleport_after(t, "Sending to server mini64DW...")
        self.assertIsInstance(e, bzauto.ServerMoved)
        self.assertFalse(bzauto.reboot_pending())        # a hop is not a restart: no 3-minute countdown afterwards
        self.state["sb"] = True
        bzauto.rejoin_skyblock(t)
        self.assertFalse(bzauto.hop_pending())           # cleared: the next teleport is an alarm again

    def test_a_player_typing_the_hop_text_does_not_disarm_the_teleport_alarm(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        bzauto._SERVER.update(reboot=0.0, hop=0.0)
        e = self._teleport_after(t, "[VIP] someone: Sending to server mini64DW...")
        self.assertIsInstance(e, bzauto.Interrupt)

    def test_a_player_typing_the_restart_text_does_not_disarm_the_teleport_alarm(self):
        t = make_trader(FakeBazaar(bid=100.0, ask=120.0), self.tmp)
        bzauto._SERVER["reboot"] = 0.0
        e = self._teleport_after(t, "[VIP] someone: This server will restart soon")
        self.assertIsInstance(e, bzauto.Interrupt)

    def test_restart_countdown_waits_instead_of_opening_the_bazaar(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        t = make_trader(bz, self.tmp)
        bzauto._SERVER["reboot"] = time.time()
        waited = []
        t.idle = lambda secs, wakeable=True: waited.append(secs)
        t.cycle = lambda: self.fail("cycled during the restart countdown")
        self.assertFalse(bzauto._trade_step(t, 1, False, None, None))
        self.assertTrue(waited and 0 < waited[0] <= bzauto.REBOOT_WINDOW)
        bzauto._SERVER["reboot"] = 0.0



class QueueClockTest(unittest.TestCase):
    """bzauto.Trader.queue_min: wait behind a short queue, but not forever (a rival re-posting small orders)."""

    def setUp(self):
        from bz import data, trader as T
        lv = lambda xs: [{"amount": a, "pricePerUnit": p, "orders": 1} for p, a in xs]
        prod = data.parse_bazaar({"success": True, "products": {"X": {
            "sell_summary": lv([(101.0, 3), (100.0, 50)]), "buy_summary": lv([(110.0, 2), (115.0, 50)]),
            "quick_status": {"sellOrders": 1, "buyOrders": 1, "sellMovingWeek": 10_080, "buyMovingWeek": 10_080}}}})
        self.t = types.SimpleNamespace(products=prod, ledger=T.Ledger(os.path.join(tempfile.mkdtemp(), "s.json")),
                                       ts=T.TraderSettings(), T=T, queue_since={})
        self.qm = lambda *a: bzauto.Trader.queue_min(self.t, *a)

    def test_waits_then_gives_up(self):
        now = [1000.0]
        with mock.patch.object(bzauto.time, "time", lambda: now[0]):
            self.assertAlmostEqual(self.qm("X", "BUY", 100.0), 3.0)       # 3 units ahead at 1/min
            now[0] += bzauto.QUEUE_WAIT_MAX_S - 1
            self.assertAlmostEqual(self.qm("X", "BUY", 100.0), 3.0)
            now[0] += 2
            self.assertIsNone(self.qm("X", "BUY", 100.0))                # waited long enough: relist as before
            self.assertEqual(self.qm("X", "BUY", 101.0), 0.0)            # back on top: the clock resets
            self.assertAlmostEqual(self.qm("X", "BUY", 100.0), 3.0)

    def test_real_queue_and_craft_ingredients_are_not_waited_on(self):
        self.assertEqual(self.qm("X", "SELL", 115.0), 2.0)
        self.assertNotIn(("X", "BUY"), self.t.queue_since)
        self.t.ledger.get("X").craft_to = "Y"
        self.assertIsNone(self.qm("X", "BUY", 100.0))                    # a craft group chases its ingredients
        self.assertEqual(self.qm("X", "SELL", 115.0), 2.0)               # (its product's offer still waits)



class AhCraftSimTest(unittest.TestCase):
    """Bazaar -> AH craft: 2 Enchanted Coal + 1 Enchanted Iron -> 1 Tarantula Helmet (made-up recipe), sold on the AH:
    buy orders for one unit, Quick Craft, hand the helmet to the AH ledger (the sniper lists it from there)."""

    def setUp(self):
        from bz import ahflip as AF
        from test_ahcraft import FakeHist, FakeMarket
        self.tmp = tempfile.mkdtemp()
        bzauto.LOG_FILE = os.path.join(self.tmp, "trader.log")
        bzauto.GAME_LOG = os.path.join(self.tmp, "latest.log")
        self.m = mock.patch.object(bzauto.m, "execute", create=True)
        self.exec = self.m.start()
        bz = self.bz = FakeBazaar(bid=100_000.0, ask=110_000.0)
        bz.add("ENCHANTED_IRON", "Enchanted Iron", 300_000.0, 320_000.0)
        bz.recipes["TARANTULA_HELMET"] = ({"ENCHANTED_COAL": 2, "ENCHANTED_IRON": 1}, 1)
        self.exec.side_effect = bz.execute
        t = self.t = make_trader(bz, self.tmp)
        bz.add("TARANTULA_HELMET", "Tarantula Helmet", 0.0, 0.0)      # (for the fake menus only: NOT a Bazaar product)
        t.purse = lambda: 100_000_000
        t.pick_flips = lambda cap, free: []
        t.exec_costs = lambda: {}
        t.recipes = [{"output": "TARANTULA_HELMET", "count": 1, "requires": [],
                      "ingredients": {"ENCHANTED_COAL": 2, "ENCHANTED_IRON": 1}}]
        hist = FakeHist([1_000_000.0] * 30)
        hist.sales["TARANTULA_HELMET"] = hist.sales.pop("BOOTS")
        market = FakeMarket(low=1_050_000.0)
        market.by_key = {"TARANTULA_HELMET": market.by_key["BOOTS"]}
        self.led = AF.Ledger(os.path.join(self.tmp, "ah.json"))
        fl = types.SimpleNamespace(led=self.led, market=market, hist=hist, cofl=None)
        t.ah = types.SimpleNamespace(fl=fl, off=False, feed=types.SimpleNamespace(primed=True), cap=50_000_000,
                                     reserved=0.0, next_at=time.time() + 999)

    def tearDown(self):
        self.m.stop()

    def order(self, side, name):
        return next((o for o in self.bz.orders if o["side"] == side and o["name"] == name), None)

    def cycle(self):
        self.t.cycle()
        flush(self.t, self.bz)

    def test_buy_craft_hand_over(self):
        t, bz = self.t, self.bz
        self.cycle()
        coal, iron = self.order("BUY", "Enchanted Coal"), self.order("BUY", "Enchanted Iron")
        self.assertEqual((coal["amount"], iron["amount"]), (2, 1))           # one unit's ingredients
        for pid in ("ENCHANTED_COAL", "ENCHANTED_IRON"):
            it = t.ledger.get(pid)
            self.assertEqual((it.craft_to, it.craft_n), ("TARANTULA_HELMET", 1))
            self.assertGreater(it.craft_ah, 900_000)
            it.buy_started -= 60
        t.spent_cycle = 0.0                                                # (a new cycle)
        self.assertEqual(t.committed(t.last_orders), 0.0)                 # the AH cap pays, not the Bazaar's
        self.assertGreater(t.ah.reserved, 0.0)
        cost = 2 * coal["price"] + iron["price"]
        self.assertGreater(t.margin_for("ENCHANTED_COAL", coal["price"]), 0.25)

        coal["filled"], iron["filled"] = 2, 1
        self.cycle()
        self.assertEqual(bz.crafted, ["TARANTULA_HELMET"])
        self.assertEqual(len(self.led.items), 1)
        it = self.led.items[0]
        self.assertEqual((it["key"], it["status"], it["src"]), ("TARANTULA_HELMET", "bought", "craft"))
        self.assertAlmostEqual(it["cost"], cost)
        self.assertLess(it["target"], 1_050_000.0)                         # under the cheapest BIN
        self.assertEqual(t.ledger.get("TARANTULA_HELMET").lot.qty, 0)      # not Bazaar stock
        self.assertIsNone(self.order("SELL", "Tarantula Helmet"))          # never offered on the Bazaar
        self.cycle()
        with open(bzauto.LOG_FILE, encoding="utf-8") as f:
            self.assertIn("craft group TARANTULA_HELMET over", f.read())    # the first plan ended...
        new = [o for o in bz.orders if o["side"] == "BUY" and o["filled"] == 0]
        self.assertEqual(len(new), 2)                                      # ...and a second unit started (limit 2)

    def test_respects_slots_and_per_item_limit(self):
        import ahflip as AFS
        t = self.t
        for i in range(AFS.MAX_AUCTIONS - bzauto.AHCRAFT_SNIPE_SLOTS):
            self.led.items.append({"key": f"X{i}", "status": "listed", "cost": 1.0})
        self.cycle()
        self.assertEqual(self.bz.orders, [])                               # auction slots full (snipes keep 3)
        self.led.items = [{"key": "TARANTULA_HELMET", "status": "listed", "cost": 1.0}] * 2
        t.ah_scan_at = 0
        self.cycle()
        self.assertEqual(self.bz.orders, [])                               # already 2 of it on the AH

    def test_without_the_ah_it_holds_the_ingredients(self):
        t = self.t
        self.cycle()
        for o in self.bz.orders:
            o["filled"] = o["amount"]
        for pid in ("ENCHANTED_COAL", "ENCHANTED_IRON"):
            t.ledger.get(pid).buy_started -= 60
        t.ah = None
        self.cycle()
        self.assertEqual(self.bz.crafted, [])
        self.assertIsNone(self.order("SELL", "Enchanted Coal"))            # an ingredient of a running group



class MaxCommandTest(unittest.TestCase):
    def test_splits_the_purse(self):
        got = {}
        from bz import ahflip as AF, trader as TR
        with mock.patch.object(bzauto, "scoreboard_lines", return_value=["Purse: 180,000,000"]), \
                mock.patch.object(TR, "Ledger", return_value=types.SimpleNamespace(items={})), \
                mock.patch.object(AF, "Ledger", return_value=types.SimpleNamespace(tied_up=lambda: 0.0)), \
                mock.patch.object(bzauto, "cmd_trade", side_effect=lambda gui, args, dry: got.update(a=args, d=dry)):
            bzauto.cmd_max(None, ["afk"])
        self.assertEqual(got["a"], ["45.00m", "fixed", "ah", "126.00m", "afk"])    # 180m: 45m Bazaar, 95% - 45m AH
        self.assertFalse(got["d"])


if __name__ == "__main__":
    unittest.main()
