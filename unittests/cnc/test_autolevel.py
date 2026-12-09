import queue
import re
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from GCode import Block, GCode  # noqa: E402


# Autoleveling (GCode.compile() with a probe map)
class TestAutolevel(unittest.TestCase):
    def gcode(self, tilt=0.5):
        """GCode with a 0..20 x -10..10 probe map: z = tilt * x"""
        gcode = GCode()
        gcode.cnc.startup = ""
        probe = gcode.probe
        probe.xmin, probe.xmax, probe.ymin, probe.ymax = 0, 20, -10, 10
        probe.xn = probe.yn = 5
        probe.xstep()
        probe.ystep()
        probe.makeMatrix()
        for j in range(probe.yn):
            for i in range(probe.xn):
                probe.matrix[j][i] = tilt * (probe.xmin + i * probe._xstep)
        return gcode

    def compile(self, gcode, lines):
        block = Block("test")
        block.extend(lines)
        gcode.blocks.append(block)
        q = queue.Queue()
        gcode.compile(q)
        out = []
        while not q.empty():
            item = q.get()
            if isinstance(item, str):
                out.append(item.strip())
        return out

    @staticmethod
    def zvalues(lines):
        return [float(m) for line in lines
                for m in re.findall(r"Z(-?[\d.]+)", line)]

    def test_extrapolation_uses_edge(self):
        # Outside of the probed area the edge height is used, not the slope
        # of the edge cell extended without limit (#954)
        probe = self.gcode(tilt=0.1).probe
        self.assertAlmostEqual(probe.interpolate(10, 0), 1.0)
        self.assertAlmostEqual(probe.interpolate(100, 50), 2.0)
        self.assertAlmostEqual(probe.interpolate(-50, -50), 0.0)

    def test_repeated_point_not_uncorrected(self):
        # A move to the current position must not send its raw Z (#953)
        out = self.compile(self.gcode(), [
            "G0 X15 Y0 Z1", "G1 Z-1 F100", "G1 X15 Y0 Z-1", "G1 X18 Y0 Z-1"])
        self.assertNotIn(-1.0, self.zvalues(out))
        self.assertIn("G1", out)  # the motion mode is kept
        # tilt 0.5 at X15 and X18: corrected depths 6.5 and 8
        self.assertEqual(self.zvalues(out)[-2:], [6.5, 8.0])

    def test_editor_autolevel_as_compile(self):
        # Edit > Autolevel rewrites the block like compile() sends it
        lines = ["G0 X15 Y0 Z1", "G1 Z-1 F100", "G1 X15 Y0 Z-1",
                 "G1 X18 Y0 Z-1", "G53 G0 Z-2", "(comment)"]
        gcode = self.gcode()
        gcode.initPath()
        block = Block("test")
        block.extend(lines)
        block = gcode.autolevelBlock(block)
        self.assertEqual(self.zvalues(block),
                         self.zvalues(self.compile(self.gcode(), lines)))
        self.assertIn("G53 G0 Z-2", block)  # machine coordinates unchanged
        self.assertIn("(comment)", block)

    def test_relative_moves(self):
        # G91 moves are sent as absolute points in G90, then back (#1475)
        out = self.compile(self.gcode(), [
            "G90 G0 X10 Y0 Z1", "G91 G1 X4 Z-2 F100", "G1 Y1"])
        # tilt 0.5 at X14: Z-1 + 7
        self.assertEqual(out[-6:], ["G90", "G1X14Y0Z6F100", "G91",
                                    "G90", "G1X14Y1Z6", "G91"])

    def test_relative_from_uncorrected(self):
        # The correction applies from a position not autoleveled (#1475)
        out = self.compile(self.gcode(), [
            "G53 G0 Z-1", "G0 X10 Y0", "G91 G1 Z-6 F100"])
        # Z-1 - 6 + 5 at X10 (no work offset: G53 Z-1 is Z-1)
        self.assertEqual(out[-3:], ["G90", "G1X10Y0Z-2F100", "G91"])

    def test_modal_words_kept(self):
        # The modal words of a line are kept, only the motion is replaced
        out = self.compile(self.gcode(), ["G0 X0 Y0 Z1", "G54 G21 G0 X1"])
        self.assertIn("G0X1Y0Z1.5G54G21", out)

    def test_z_of_g53_kept(self):
        # A move keeping the Z of a G53 move is not autoleveled (#1475)
        lines = ["G0 X15 Y0 Z1", "G53 G0 Z-5", "G0 X5 Y0", "G0 Z1"]
        gcode = self.gcode()
        gcode.initPath()
        block = gcode.autolevelBlock(lines)
        self.assertEqual(block[-3:], ["G53 G0 Z-5", "G0 X5 Y0",
                                      "G0X5Y0Z3.5"])  # autoleveled again


if __name__ == "__main__":
    unittest.main()
