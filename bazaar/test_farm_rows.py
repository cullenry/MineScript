"""Rows mode of \\farm (a /desk preset): lane ends and the step over a beam, on a small copy of the
Potato preset that \\farm probe map read in game (8 crop columns, then water under a wooden beam)."""
import unittest

import test_farm_sim  # noqa: F401  (sets up the fake minescript and imports farm)
import farm


def preset(x, y, z):
    """Crops in columns x 0..3 and 5..12, a beam at x 4 (planks over water); rows run along z 0..20,
    one bare dirt block at (1, 10), a cobblestone border at z -1 and 21. Farmland at y 70, crops at y 71."""
    if y == 70:
        return "minecraft:water" if x == 4 else "minecraft:farmland[moisture=7]"
    if y != 71:
        return "minecraft:air"
    if z in (-1, 21):
        return "minecraft:cobblestone"
    if not 0 <= z <= 20 or not 0 <= x <= 12:
        return "minecraft:air"
    if x == 4:
        return "minecraft:spruce_slab[type=top,waterlogged=false]"
    if (x, z) == (1, 10):
        return "minecraft:air"
    return "minecraft:potatoes[age=7]"


CROPS = farm.CROP_BLOCKS["potato"]
FEET = 70.9375                      # standing on farmland


class RowsTest(unittest.TestCase):
    def test_axes(self):
        self.assertEqual(farm.facing_axis(-90), (1, 0))            # yaw -90 faces east
        self.assertEqual(farm.facing_axis(180), (0, -1))           # north
        self.assertEqual(farm.strafe_axis(-90, "right"), (0, 1))   # facing east, right is south
        self.assertEqual(farm.strafe_axis(-90, "left"), (0, -1))
        self.assertEqual(farm.strafe_axis(0, "right"), (-1, 0))    # facing south, right is west

    def test_lane_ends_where_the_crops_stop(self):
        south = (0, 1)
        self.assertFalse(farm.row_ended(preset, (2.5, FEET, 5.5), south, CROPS))
        self.assertTrue(farm.row_ended(preset, (2.5, FEET, 20.4), south, CROPS))
        self.assertTrue(farm.row_ended(preset, (2.5, FEET, 0.4), (0, -1), CROPS))

    def test_one_missing_crop_does_not_end_the_lane(self):
        self.assertFalse(farm.row_ended(preset, (1.5, FEET, 8.9), (0, 1), CROPS))

    def test_step_inside_a_strip(self):
        self.assertEqual(farm.next_row(preset, (1.5, FEET, 20.3), (1, 0), CROPS), ((2.5, 20.5), False))

    def test_step_over_the_beam(self):
        self.assertEqual(farm.next_row(preset, (3.6, FEET, 0.4), (1, 0), CROPS), ((5.5, 0.5), True))

    def test_no_column_ahead(self):
        self.assertIsNone(farm.next_row(preset, (12.5, FEET, 3.5), (1, 0), CROPS))


def plot1():
    """Plot 1 as \\farm probe map read it: crop columns x -45..44 minus a beam every 9th (x -41, -32, ... 40),
    rows along z -143..-50, one missing crop at (0, -74)."""
    beams = set(range(-41, 41, 9))
    return {(x, z) for x in range(-45, 45) if x not in beams for z in range(-143, -49)} - {(0, -74)}


class AutoTest(unittest.TestCase):
    def test_plot1_from_the_north_west(self):
        p = farm.plan_field(plot1(), (-40, -130))
        self.assertEqual(p["lanes"], 80)
        self.assertEqual(p["along"], "z")
        self.assertEqual(p["length"], 94)
        self.assertEqual(p["start"], (-44.5, -142.5))
        self.assertEqual(p["yaw"], -90.0)                          # face east, across the rows
        self.assertEqual(p["dir"], "right")                        # first lane south
        self.assertEqual(p["end"], (44.5, -142.5))                 # 80 lanes: back at the north end
        self.assertEqual(p["span"], (-142.5, -49.5))               # first and last crop centre on a lane

    def test_plot1_from_the_south_east(self):
        p = farm.plan_field(plot1(), (40, -55))
        self.assertEqual(p["start"], (44.5, -49.5))
        self.assertEqual(p["yaw"], 90.0)                           # face west
        self.assertEqual(p["dir"], "right")                        # facing west, right is north
        self.assertEqual(p["end"], (-44.5, -49.5))

    def test_odd_lanes_end_at_the_far_end(self):
        cells = {(x, z) for x in range(0, 3) for z in range(0, 30)}
        p = farm.plan_field(cells, (0, 0))
        self.assertEqual(p["end"], (2.5, 29.5))

    def test_rows_along_x(self):
        cells = {(x, z) for x in range(0, 40) for z in range(0, 6)}
        p = farm.plan_field(cells, (0, 0))
        self.assertEqual(p["along"], "x")
        self.assertEqual(p["yaw"], 0.0)                            # face south (+z), across the rows
        self.assertEqual(farm.strafe_axis(p["yaw"], p["dir"]), (1, 0))

    def test_nothing_there(self):
        self.assertIsNone(farm.plan_field(set(), (0, 0)))


if __name__ == "__main__":
    unittest.main()
