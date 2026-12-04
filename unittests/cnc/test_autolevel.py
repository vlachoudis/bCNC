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


if __name__ == "__main__":
    unittest.main()
