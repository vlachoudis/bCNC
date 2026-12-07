"""Offset plugin: the toolpath keeps the tool radius away from all shapes."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from bpath import Path
from GCode import Block, GCode
from plugins.endmilloffset import _onceAround, pocket

ISLANDS = "Regard all islands except tabs"


class App:
    def setStatus(self, *args):
        pass

    def cancelled(self):
        return False


def square(x0, y0, x1, y1):
    return [f"g0 x{x0:g} y{y0:g}", f"g1 x{x1:g} y{y0:g}",
            f"g1 x{x1:g} y{y1:g}", f"g1 x{x0:g} y{y1:g}",
            f"g1 x{x0:g} y{y0:g}"]


def circle(cx, cy, r, n):
    """Circle of n arcs, starting on the right"""
    from math import cos, pi, sin
    lines = [f"g0 x{cx + r:.6f} y{cy:.6f}"]
    for k in range(1, n + 1):
        a, b = 2 * pi * (k - 1) / n, 2 * pi * k / n
        lines.append(f"g3 x{cx + r * cos(b):.6f} y{cy + r * sin(b):.6f}"
                     f" i{-r * cos(a):.6f} j{-r * sin(a):.6f}")
    return lines


def block(name, *shapes):
    b = Block(name)
    for lines in shapes:
        b.extend(lines)
    return b


def run(blocks, selected, side, diameter, operation="Single profile",
        islands=ISLANDS):
    gcode = GCode()
    gcode.blocks = blocks
    sources = [[path for path in gcode.toPath(bid)]
               for bid in range(len(blocks))]
    sel = list(selected)
    pocket(sel, operation, side, False, 0.0, False, 3, islands, True,
           diameter, 0.4, gcode, App())
    return gcode, sel, [seg for paths in sources for path in paths
                        for seg in path]


def closest(paths, segments):
    """Closest distance of the toolpath to the shapes"""
    return min(seg.distance(P) for path in paths for s in path
               for P in (s.A, s.midPoint(), s.B) for seg in segments)


class TestOffsetOutside(unittest.TestCase):
    def test_pieces_offset_together(self):
        # pads closer than the tool: one contour around all of them,
        # not an offset of every pad running over its neighbours
        pads = [square(5 * i, 0, 5 * i + 4, 4) for i in range(3)]
        gcode, sel, shapes = run([block("pads", *pads)], [0], "outside", 3.0)
        paths = gcode.toPath(sel[0])
        self.assertEqual(len(paths), 1)
        self.assertAlmostEqual(closest(paths, shapes), 1.5, 3)

    def test_hole_in_copper(self):
        # the hole of a ring is cut from inside of it, it doesn't grow
        ring = block("ring", square(0, 0, 40, 30), square(10, 10, 30, 20))
        gcode, sel, shapes = run([ring], [0], "outside", 3.0)
        paths = gcode.toPath(sel[0])
        self.assertEqual(len(paths), 2)
        self.assertAlmostEqual(closest(paths, shapes), 1.5, 3)
        hole = min(paths, key=lambda p: p.length())
        self.assertAlmostEqual(hole.length(), 2 * (17 + 7), 3)

    def test_small_arcs_kept(self):
        # small arcs flattened to lines would move the offset closer
        circles = [circle(0, 0, 0.5, 8), circle(10, 0, 0.3, 8)]
        gcode, sel, shapes = run([block("pins", *circles)], [0], "outside",
                                 3.175)
        self.assertAlmostEqual(closest(gcode.toPath(sel[0]), shapes),
                               3.175 / 2, 3)


class TestOffsetIslands(unittest.TestCase):
    def test_island_not_quite_closed(self):
        # the circle ends 5e-6 from its start: only selected islands were
        # closed, the unselected one was offset as an open path
        island = block("pads [island]",
                       square(8.65848, 2.74515, 12.3135, 3.35221),
                       square(0.30535, 6.49695, 2.13957, 7.75505),
                       ["g0 x5.94708 y0.348489"]
                       + circle(5.065399, 0.348489, 0.881676, 2)[1:])
        blocks = [block("pocket", square(-10, -10, 25, 25)), island]
        gcode, sel, shapes = run(blocks, [0], "inside", 3.0)
        self.assertAlmostEqual(closest(gcode.toPath(sel[0]), shapes), 1.5, 3)

    def test_islands_offset_together(self):
        # pads as an island in a pocket (offsets of the island crossing
        # each other, not only those of different islands)
        pads = [square(5 * i, 0, 5 * i + 4, 4) for i in range(3)]
        pads.append(square(0, 5, 14, 9))
        blocks = [block("pocket", square(-10, -10, 25, 20)),
                  block("pads [island]", *pads)]
        gcode, sel, shapes = run(blocks, [0], "inside", 3.0)
        paths = gcode.toPath(sel[0])
        self.assertEqual(len(paths), 2)
        self.assertAlmostEqual(closest(paths, shapes), 1.5, 3)

    def test_not_intersected_with_itself(self):
        # an offset touching itself got split there, which broke its inside
        # test: on midi-io-F_Cu.gtl as an island a toolpath crossed copper
        itself = []
        intersect = Path.intersectPath

        def spy(path, other, *args):
            itself.append(path is other)
            return intersect(path, other, *args)

        pads = [square(5 * i, 0, 5 * i + 4, 4) for i in range(3)]
        blocks = [block("pocket", square(-10, -10, 25, 20)),
                  block("pads [island]", *pads)]
        with mock.patch.object(Path, "intersectPath", spy):
            run(blocks, [0], "inside", 3.0)
        self.assertIn(False, itself)
        self.assertNotIn(True, itself)

    def test_hole_is_island_inside(self):
        ring = block("ring", square(0, 0, 40, 30), square(10, 10, 30, 20))
        gcode, sel, shapes = run([ring], [0], "inside", 3.0)
        paths = gcode.toPath(sel[0])
        self.assertEqual(len(paths), 2)
        self.assertAlmostEqual(closest(paths, shapes), 1.5, 3)
        for path in paths:  # in the ring, none in the hole
            P = path[0].A
            self.assertFalse(10 < P[0] < 30 and 10 < P[1] < 20)

    def test_selected_islands_in_any_order(self):
        for selected in ([0, 1], [1, 0]):
            blocks = [block("pocket", square(0, 0, 40, 30)),
                      block("isl [island]", square(10, 10, 30, 20))]
            gcode, sel, shapes = run(
                blocks, selected, "inside", 3.0,
                islands="Regard only selected islands")
            # only the pocket gets a toolpath, around the island
            self.assertEqual(len(sel), 1)
            self.assertEqual(len(gcode.toPath(sel[0])), 2)
            self.assertAlmostEqual(
                closest(gcode.toPath(sel[0]), shapes), 1.5, 3)

    def test_open_contour_ends_full_pocket(self):
        # an offset left open (a geometry problem, cadran_v3.dxf in #1989)
        # has no inside: it was offset by 0 into itself again and again
        calls = []
        remove = Path.removeExcluded

        def opening(path, *args):
            calls.append(path)
            self.assertLess(len(calls), 50, "full pocket does not end")
            remove(path, *args)
            if len(calls) == 1:  # the first pass only
                del path[-1]

        with mock.patch.object(Path, "removeExcluded", opening):
            run([block("pocket", square(0, 0, 20, 20))], [0], "inside", 3.0,
                operation="Full pocket")

    def test_island_touching_a_pass(self):
        # the tip of the island is 10 below the outline: with a 2 mm end
        # mill (0.8 stepover) the 5th passes of both touch, 1 + 4 * 0.8 from
        # each. Touching, the island was not found inside of the outline,
        # it became an outline of its own and the next passes ran over it
        # (triangle4.dxf of #1536)
        island = ["g0 x20 y30", "g1 x10 y15", "g1 x30 y15", "g1 x20 y30"]
        blocks = [block("pocket", square(0, 0, 40, 40)),
                  block("tip [island]", island)]
        gcode, sel, shapes = run(blocks, [0], "inside", 2.0,
                                 operation="Full pocket")
        self.assertGreater(closest(gcode.toPath(sel[0]), shapes), 0.99)

    def test_speck_is_ignored(self):
        # a shape smaller than removeTiny() keeps (project-X-2.dxf) crashed
        speck = block("speck", ["g0 x0 y0", "g1 x0.0026 y0"])
        gcode, sel, shapes = run([speck, block("A", square(0, 0, 20, 20))],
                                 [0, 1], "inside", 3.0)
        self.assertEqual(len(sel), 1)

    def test_blocks_separately(self):
        # each block gets its own toolpath only
        blocks = [block("A", square(0, 0, 20, 20)),
                  block("B", square(30, 0, 50, 20))]
        gcode, sel, shapes = run(blocks, [0, 1], "inside", 3.0)
        self.assertEqual(len(sel), 2)
        for bid in sel:
            self.assertEqual(len(gcode.toPath(bid)), 1)


class TestOnceAround(unittest.TestCase):
    """#1047: dxf2gcode traced every outline twice around"""

    def path(self, *shapes):
        gcode = GCode()
        gcode.blocks = [block("b", ["g0 x0 y0"] + [
            line for shape in shapes for line in shape[1:]])]
        return gcode.toPath(0)[0]

    def test_twice_and_three_times(self):
        # the same square repeated: cut to once around, its length too
        for times in (2, 3):
            path = self.path(*[square(0, 0, 10, 10)] * times)
            self.assertEqual(len(path), 4 * times)
            self.assertTrue(_onceAround(path))
            self.assertEqual(len(path), 4)
            self.assertAlmostEqual(path.length(), 40)

    def test_two_loops_stay(self):
        # a figure 8 comes back to its start, but it is no repeat
        path = self.path(square(0, 0, 10, 10), square(0, 0, -10, -10))
        self.assertFalse(_onceAround(path))
        self.assertEqual(len(path), 8)

    def test_once_around_stays(self):
        # a plain closed path is left as it is
        path = self.path(square(0, 0, 10, 10))
        self.assertFalse(_onceAround(path))
        self.assertEqual(len(path), 4)

    def test_warned(self):
        # the plugin cuts it, warns, and pockets the square
        blocks = [block("twice", square(0, 0, 20, 20),
                        square(0, 0, 20, 20)[1:])]
        gcode = GCode()
        gcode.blocks = blocks
        sel = [0]
        message = pocket(sel, "Full pocket", "inside", False, 0.0, False, 3,
                         ISLANDS, True, 3.0, 0.4, gcode, App())
        self.assertIn("more than once", message)
        self.assertTrue(gcode.toPath(sel[0]))


if __name__ == "__main__":
    unittest.main()
