"""bzauto anti-AFK: varied moves, never wandering far from where it faces, and the AFK-mode disconnect."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import test_bzauto_sim  # noqa: F401  (installs the fake minescript/java modules)
import bzauto


class FidgetTest(unittest.TestCase):
    def test_varied_and_stays_near_home(self):
        rot = [100.0, 10.0]
        pressed = []
        M = bzauto.m
        saved = {k: getattr(M, k, None) for k in ("player_orientation", "player_press_sneak", "player_press_jump",
                                                  "player_press_left", "player_press_right", "player_press_forward",
                                                  "player_press_backward", "player", "entities")}
        try:
            M.player_orientation = lambda: tuple(rot)
            for k in saved:
                if k.startswith("player_press"):
                    setattr(M, k, lambda on, k=k: pressed.append((k, on)))
            M.player = lambda: types.SimpleNamespace(name="me", position=(0.0, 70.0, 0.0))
            M.entities = lambda **kw: [types.SimpleNamespace(name="bob", position=(5.0, 70.0, 5.0))]
            t = bzauto.Trader.__new__(bzauto.Trader)
            t.home_look = None
            t.sleep = lambda s: None
            turns = []

            def turn_to(y, p):
                turns.append((y, p))
                rot[0], rot[1] = y, p
            t.turn_to = turn_to
            for _ in range(400):
                t.fidget()
            yaws = [y for y, _ in turns]
            self.assertTrue(all(abs(((y - 100 + 180) % 360) - 180) <= 55.01 for y in yaws))
            self.assertTrue(all(-35 <= p <= 50 for _, p in turns))
            self.assertGreater(len({round(y) for y in yaws}), 50, "looks somewhere different each time")
            kinds = {k for k, on in pressed if on}
            self.assertTrue({"player_press_sneak", "player_press_jump"} <= kinds)
            self.assertEqual(sum(1 for _, on in pressed if on), sum(1 for _, on in pressed if not on),
                             "every key it presses is released")
        finally:
            for k, v in saved.items():
                if v is not None:
                    setattr(M, k, v)


if __name__ == "__main__":
    unittest.main()
