import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from GCode import Block, GCode


# Tests for GCode.fromPath() entering and leaving the material
class TestGCodeFromPath(unittest.TestCase):
    def setUp(self):
        self.laser = (CNC.lasercutter, CNC.laseradaptive)
        self.path = Path("square")
        pts = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
        for a, b in zip(pts, pts[1:]):
            self.path.append(
                Segment(Segment.LINE, Vector(*a), Vector(*b)))

    def tearDown(self):
        CNC.lasercutter, CNC.laseradaptive = self.laser

    def test_mill_rapids_to_z(self):
        CNC.lasercutter = False
        block = GCode().fromPath(self.path)
        self.assertIn("g0 z0", block)
        self.assertNotIn("m3", block)

    def test_laser_on_and_off_every_path(self):
        # Laser must be started for each path, not only stopped (#1887)
        CNC.lasercutter = True
        CNC.laseradaptive = False
        block = GCode().fromPath([self.path, self.path])
        self.assertEqual(block.count("m3"), 2)
        self.assertEqual(block.count("m5"), 2)
        self.assertNotIn("g0 z0", block)
        self.assertLess(block.index("m3"), block.index("m5"))

    def test_laser_dwell_after_start(self):
        CNC.lasercutter = True
        CNC.laseradaptive = False
        block = GCode().fromPath(self.path, dwell=0.5)
        i = block.index("m3")
        self.assertEqual(block[i + 1], "g4 p0.5")


    def test_flat_arc_is_line(self):
        # An arc bulging less than EPS is written as a line: its angle is
        # too small for GRBL to tell from 0 (a full circle), its ends could
        # be written the same.
        A, C = Vector(1000, 0), Vector(0, 0)
        flat = Path("flat")
        flat.append(Segment(Segment.CCW, A, Vector(1000, 4e-4), C))
        self.assertIn("g1 x1000 y0.0004 z0 f1000", GCode().fromPath(flat))

    def test_full_circle_in_halves(self):
        # GRBL can take a full circle for a tiny arc by rounding: a helix
        # would go straight down
        circle = Path("circle")
        circle.append(Segment(Segment.CCW, Vector(3, 4), Vector(3, 4),
                              Vector(0, 0)))
        lines = GCode().fromPath(circle, z=-2, zstart=0)
        self.assertEqual([li for li in lines if li.startswith("g3")], [
            "g3 x-3 y-4 i-3 j-4 z-1 f1000", "g3 x3 y4 i3 j4 z-2"])
        self.assertEqual(len(circle), 1)  # not changed

    def test_closed_ends_at_start(self):
        # A closed path ends where it starts, also when rounding of the two
        # (equal up to float noise) points would differ
        path = Path("closed")
        pts = [(0.00000005, 0), (10, 0), (10, 10), (0.00000004999, 0)]
        for a, b in zip(pts, pts[1:]):
            path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
        block = GCode().fromPath(path)
        start = [line for line in block if line.startswith("g0 x")][0]
        self.assertEqual(block[block.index("(exiting)") - 1][3:],
                         start[3:] + " z0")



class TestGCodeToPath(unittest.TestCase):
    def paths(self, lines):
        gcode = GCode()
        block = Block("test")
        block.extend(lines)
        gcode.blocks.append(block)
        return gcode.toPath(0)

    def test_tiny_arc_is_not_a_circle(self):
        # Ends closer than EPS are a full circle for bpath. A G-code arc
        # with ends written different, a 1 um arc, is not.
        path = self.paths(["G0 X10 Y0", "G3 X10 Y0.000001 I-10 J0"])[0]
        self.assertLess(path.length(), 1e-5)
        circle = self.paths(["G0 X10 Y0", "G3 X10 Y0 I-10 J0"])[0]
        self.assertAlmostEqual(circle.length(), 20 * 3.141592653589793)

    def test_nearly_full_circle_is_a_circle(self):
        # The same ends the other way around: all of the circle
        circle = self.paths(["G0 X10 Y0", "G2 X10 Y0.000001 I-10 J0"])[0]
        self.assertAlmostEqual(circle.length(), 20 * 3.141592653589793, 4)


if __name__ == "__main__":
    unittest.main()
