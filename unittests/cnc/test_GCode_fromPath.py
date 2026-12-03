import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from GCode import GCode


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


if __name__ == "__main__":
    unittest.main()
