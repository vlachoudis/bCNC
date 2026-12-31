"""Voronoi plugin: cuts halfway between the shapes, in mm and in inches."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import gerber  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import GCode  # noqa: E402
from plugins.voronoi import isolate  # noqa: E402
from test_endmilloffset import block, closest, square  # noqa: E402


@unittest.skipUnless(gerber.available(), "shapely is not installed")
class TestVoronoi(unittest.TestCase):
    def run_(self, k, *blocks):
        gcode = GCode()
        gcode.blocks = [
            block(name, *(square(*(v * k for v in s)) for s in shapes))
            for name, *shapes in blocks]
        shapes = [seg for bid in range(len(blocks))
                  for path in gcode.toPath(bid) for seg in path]
        return gcode, isolate(gcode, range(len(blocks)), 4.0, 0.05), shapes

    def test_isolate(self):
        # squares 2 mm apart in two blocks, one with a hole
        blocks = [("a", (0, 0, 8, 8), (2, 2, 6, 6)), ("b", (10, 0, 18, 8))]
        for inch, k, name in ((False, 1.0, "a [voronoi,maxdia:2mm]"),
                              (True, 1 / 25.4, "a [voronoi,maxdia:0.0787in]")):
            with self.subTest(inch=inch), mock.patch.object(CNC, "inch", inch):
                gcode, sel, shapes = self.run_(k, *blocks)
                self.assertEqual(sel, [(2, None)])
                self.assertEqual(gcode.blocks[2].name(), name)
                self.assertEqual([b.enable for b in gcode.blocks],
                                 [False, False, True])
                paths = gcode.toPath(2)
                self.assertAlmostEqual(closest(paths, shapes) / k, 1.0, 2)
                points = [(p[0] / k, p[1] / k) for path in paths
                          for seg in path for p in (seg.A, seg.B)]
                xs = [x for x, _y in points]
                self.assertAlmostEqual(min(xs), -2.0, 2)
                self.assertAlmostEqual(max(xs), 20.0, 2)
                self.assertTrue(any(abs(x - 9.0) < 0.01 for x in xs))
                # no cut in the hole
                self.assertFalse(any(0 < x < 8 and 0 < y < 8
                                     for x, y in points))
                gcode.undo()
                self.assertEqual([b.name() for b in gcode.blocks], ["a", "b"])
                self.assertTrue(all(b.enable for b in gcode.blocks))

    def test_nothing(self):
        gcode, error, _shapes = self.run_(1.0, ("a",))
        self.assertIsInstance(error, str)
        self.assertEqual(len(gcode.blocks), 1)


if __name__ == "__main__":
    unittest.main()
