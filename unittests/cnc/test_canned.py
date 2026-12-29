import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import Block, GCode  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.config/bCNC


# Canned cycles expanded by bCNC (drill policy 1) in GCode.compile()
class TestCannedCycles(unittest.TestCase):
    def setUp(self):
        self.policy = CNC.drillPolicy
        CNC.drillPolicy = 1

    def tearDown(self):
        CNC.drillPolicy = self.policy

    def compile(self, lines):
        gcode = GCode()
        gcode.cnc.startup = ""
        block = Block("test")
        block.extend(["G90 G0 X0 Y0 Z5"] + lines + ["G80"])
        gcode.blocks.append(block)
        return [item for item in gcode.compile()
                if isinstance(item, str)]

    def holes(self, out):
        return [line for line in out if line.startswith("g1 z")]

    def test_l_repeats_its_block_only(self):
        # L3 drills 3 holes, the next block of the cycle one
        out = self.compile(["G91 G99 G81 X10 Z-3 R-2 F100 L3", "X10"])
        self.assertEqual(len(self.holes(out)), 4)
        self.assertIn("g0 x40 y0", out)
        self.assertNotIn("g0 x50 y0", out)

    def test_l_of_g10_not_a_repeat(self):
        # the L20 of G10 drilled 20 holes
        out = self.compile(["G10 L20 P1 X0", "G91 G99 G81 X10 Z-3 R-2 F100"])
        self.assertEqual(len(self.holes(out)), 1)

    def test_g98_incremental(self):
        # G98: retract to the initial Z5, not to R (5-2=3)
        out = self.compile(["G91 G98 G81 X10 Z-3 R-2 F100 L2"])
        self.assertEqual(out[1:], ["g0 x10 y0", "g0 z3", "g1 z0 f100",
                                   "g0 z5", "g0 x20 y0", "g0 z3",
                                   "g1 z0 f100", "g0 z5", "G80"])

    def test_g99_incremental(self):
        out = self.compile(["G91 G99 G81 X10 Z-3 R-2 F100 L2"])
        self.assertEqual(out[1:], ["g0 x10 y0", "g0 z3", "g1 z0 f100",
                                   "g0 z3", "g0 x20 y0", "g1 z0 f100",
                                   "g0 z3", "G80"])

    def test_g83_pecks(self):
        out = self.compile(["G99 G83 X10 Z-3 R1 Q2 F100"])
        self.assertEqual(self.holes(out), ["g1 z-1 f100", "g1 z-3 f100"])

    def test_g83_without_q(self):
        # pecks of no depth never got to Z: compile() did not return
        out = self.compile(["G99 G83 X10 Z-3 R1 F100"])
        self.assertEqual(self.holes(out), ["g1 z-3 f100"])

    def test_g83_negative_q(self):
        # the pecks went up, away from Z
        out = self.compile(["G99 G83 X10 Z-3 R1 Q-2 F100"])
        self.assertEqual(self.holes(out), ["g1 z-1 f100", "g1 z-3 f100"])

    def test_lines_of_a_cycle_have_its_position(self):
        # none: the progress of the run and the single step skipped them
        paths = [line.path
                 for line in self.compile(["G99 G81 X10 Z-3 R2 F100"])]
        self.assertEqual(paths[0], (0, 0))
        self.assertEqual(set(paths[1:-1]), {(0, 1)})
        self.assertEqual(paths[-1], (0, 2))

    def test_boring_moves_to_the_hole(self):
        # G85/G86/G89 left the position before the hole: the next paths
        # (preview, time) started there
        cnc = CNC()
        for line in ("G90 G0 X0 Y0 Z5", "G85 X10 Z-3 R2 F100", "X20", "G80"):
            cnc.motionStart(CNC.parseLine(line))
            cnc.motionPath()
            cnc.motionEnd()
        self.assertEqual(cnc.x, 20.0)


if __name__ == "__main__":
    unittest.main()
