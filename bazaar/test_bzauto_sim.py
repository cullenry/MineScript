"""Offline simulation of scripts/bzauto.py against a fake Bazaar GUI (no game needed).
Catches flow bugs (wrong button, missing waits, ledger mistakes). The menu texts mirror what the real
Hypixel GUI shows; keep them in sync with bzauto.L when the labels change. Run from bazaar/: python -m unittest -v
"""
import os
import queue
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

# ---- fake minescript / java modules (must exist before bzgui/bzauto import)
fake_m = types.ModuleType("minescript")
fake_m.EventType = types.SimpleNamespace(KEY="key", CHAT="chat")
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

    def get(self, block=True):
        return self.q.get(block=False)


fake_m.EventQueue = FakeEQ
sys.modules.setdefault("minescript", fake_m)
sys.modules.setdefault("java", types.ModuleType("java"))
sys.path.insert(0, SCRIPTS)
import bzgui   # noqa: E402
import bzauto  # noqa: E402
from bz import data, trader  # noqa: E402

S = bzgui.Slot


class FakeBazaar:
    """A tiny model of Hypixel's /bz menus with one product."""
    NAME = "Enchanted Coal"

    def __init__(self, bid, ask):
        self.bid, self.ask = bid, ask
        self.screen_ = None
        self.orders = []              # dicts: side, amount, filled, price, claimed
        self.inv = []                 # list of (name, count)
        self.chat = []
        self.pending = {}

    # --- screens
    def main(self):
        return bzgui.Screen("container", "x", "Bazaar ➜ Mining", 1, [
            S(45, "Search", 1, ""), S(50, "Manage Orders", 1, "")])

    def product(self):
        return bzgui.Screen("container", "x", f"Coal ➜ {self.NAME}", 2, [
            S(10, "Buy Instantly", 1, ""), S(11, "Sell Instantly", 1, ""),
            S(15, "Create Buy Order", 1, ""), S(16, "Create Sell Offer", 1, ""),
            S(31, "Go Back", 1, "", ["To Bazaar"]), S(32, "Manage Orders", 1, "")])

    def manage(self):
        slots = []
        for i, o in enumerate(self.orders):
            lore = [f"Order amount: {o['amount']}x", f"Filled: {o['filled']}/{o['amount']}",
                    f"Price per unit: {o['price']:,.1f} coins"]
            if o["filled"] > o["claimed"]:
                lore.append("Click to claim!")
            slots.append(S(10 + i, f"{o['side']} {self.NAME}", 1, "", lore + ["", "By: [VIP] me"]))
        slots.append(S(30, "Go Back", 1, "", ["To Bazaar"]))
        return bzgui.Screen("container", "x", "Co-op Bazaar Orders", 3, slots)

    # --- gui API used by bzauto
    def screen(self):
        return self.screen_

    def inventory(self):
        return [S(9 + i, n, c, "ENCHANTED_COAL") for i, (n, c) in enumerate(self.inv)]

    def key_down(self, code):
        return False

    def close(self):
        self.screen_ = None

    def wait_for(self, pred, timeout=5.0, poll=0.1):
        s = self.screen_
        return s if pred(s) else None

    def wait_change(self, before, timeout=5.0):
        return self.screen_

    def fill_sign(self, text):
        kind = self.pending.pop("sign")
        if kind == "amount":
            self.pending["amount"] = int(text)
            self.screen_ = bzgui.Screen("container", "x", "How much do you want to pay?", 5, [
                S(10, "Same as Top Order", 1, ""), S(12, "Top Order +0.1", 1, ""), S(16, "Custom Price", 1, "")])

    def execute(self, cmd):
        self.screen_ = self.product() if cmd.startswith("/bz ") else self.main()

    def click(self, idx, button=0, shift=False):
        s = self.screen_
        name = next(sl.name for sl in s.slots if sl.index == idx)
        if name == "Go Back":
            self.screen_ = self.main()
        elif name == "Manage Orders":
            self.screen_ = self.manage()
        elif name == "Create Buy Order":
            self.screen_ = bzgui.Screen("container", "x", "How many do you want?", 4, [
                S(10, "Buy a stack!", 1, ""), S(16, "Custom Amount", 1, "")])
        elif name == "Custom Amount":
            self.pending["sign"] = "amount"
            self.screen_ = bzgui.Screen("sign", "x", "")
        elif name == "Top Order +0.1":
            p = round(self.bid + 0.1, 1)
            self.pending["price"] = p
            self.screen_ = bzgui.Screen("container", "x", "Confirm Buy Order", 6, [
                S(13, "Buy Order", 1, "", [f"Price per unit: {p:,.1f} coins", f"Order: {self.pending['amount']}x"])])
        elif name == "Buy Order":
            self.orders.append(dict(side="BUY", amount=self.pending["amount"], filled=0,
                                    price=self.pending["price"], claimed=0))
            self.chat.append(f"[Bazaar] Buy Order Setup! {self.pending['amount']}x {self.NAME} for 1 coins.")
            self.screen_ = None
        elif name == "Create Sell Offer":
            self.screen_ = bzgui.Screen("container", "x", "At what price are you selling?", 7, [
                S(10, "Same as Best Offer", 1, ""), S(12, "Best Offer -0.1", 1, "")])
        elif name == "Best Offer -0.1":
            p = round(self.ask - 0.1, 1)
            self.pending["price"] = p
            self.screen_ = bzgui.Screen("container", "x", "Confirm Sell Offer", 8, [
                S(13, "Sell Offer", 1, "", [f"Price per unit: {p:,.1f} coins"])])
        elif name == "Sell Offer":
            qty = sum(c for n, c in self.inv)
            self.inv = []
            self.orders.append(dict(side="SELL", amount=qty, filled=0, price=self.pending["price"], claimed=0))
            self.chat.append(f"[Bazaar] Sell Offer Setup! {qty}x {self.NAME} for 1 coins.")
            self.screen_ = None
        elif name.startswith(("BUY ", "SELL ")):
            o = self.orders[idx - 10]
            new = o["filled"] - o["claimed"]
            if new > 0:
                o["claimed"] = o["filled"]
                if o["side"] == "BUY":
                    self.inv.append((self.NAME, new))
                    self.chat.append(f"[Bazaar] Claimed {new}x {self.NAME} worth {new * o['price']:,.1f} coins "
                                     f"bought for {o['price']} each!")
                else:
                    self.chat.append(f"[Bazaar] Claimed {new * o['price'] * 0.9875:,.1f} coins from selling "
                                     f"{new}x {self.NAME} at {o['price']} each!")
                if o["claimed"] >= o["amount"]:
                    self.orders.remove(o)
                self.screen_ = self.manage()
            else:
                self.screen_ = bzgui.Screen("container", "x", "Order options", 9, [S(13, "Cancel Order", 1, "")])
                self.pending["opt"] = o
        elif name == "Cancel Order":
            o = self.pending.pop("opt")
            self.orders.remove(o)
            self.chat.append("[Bazaar] Cancelled! Refunded 100 coins from cancelling Buy Order!")
            self.screen_ = self.manage()


def make_trader(bz, tmp, dry=False):
    prods = data.parse_bazaar({"success": True, "products": {"ENCHANTED_COAL": {
        "sell_summary": [{"amount": 5000, "pricePerUnit": bz.bid, "orders": 2}],
        "buy_summary": [{"amount": 5000, "pricePerUnit": bz.ask, "orders": 2}],
        "quick_status": {"sellOrders": 2, "buyOrders": 2, "sellMovingWeek": 5_000_000, "buyMovingWeek": 5_000_000}}}})
    names = data.NameMap({"ENCHANTED_COAL": FakeBazaar.NAME})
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

    def test_outbid_buy_is_relisted(self):
        bz = FakeBazaar(bid=100.0, ask=120.0)
        self.exec.side_effect = bz.execute
        t = make_trader(bz, self.tmp)
        t.place_buy("ENCHANTED_COAL", 100, 100.1)
        bz.bid = 101.0                                     # someone outbids us
        t.products["ENCHANTED_COAL"].bid = 101.0
        t.pick_flips = lambda cap, free: []
        t.cycle()
        flush(t, bz)
        self.assertEqual(len(bz.orders), 1)
        self.assertEqual(bz.orders[0]["price"], 101.1)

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


if __name__ == "__main__":
    unittest.main()
