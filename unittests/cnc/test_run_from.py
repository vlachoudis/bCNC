import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import Block, GCode  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.config/bCNC


# Run from a line (GCode.compileFrom(), #805)
class TestRunFrom(unittest.TestCase):
    def setUp(self):
        self.vars = CNC.vars.copy()
        CNC.vars.update(wz=0.0, safe=3.0, cutfeedz=100.0, WCS="G54")

    def tearDown(self):
        CNC.vars.clear()
        CNC.vars.update(self.vars)
        CNC.lasercutter = False

    # lines before the start, then the ones from it on
    def run_from(self, before, after):
        gcode = GCode()
        gcode.cnc.startup = "G90"
        block = Block("test")
        block.extend(before + after)
        gcode.blocks.append(block)
        above, down, job, tool = gcode.compileFrom((0, len(before)))
        return above, down, [str(line) for line in job], tool

    def test_mill(self):
        above, down, job, tool = self.run_from(
            ["%", "(Tool #2)", "G21 G17", "T2 M6", "S1000 M03", "M8",
             "G0 X0 Y0 Z8", "G1 Z-1 F50", "G01 X10 F300", "%wait"],
            ["Y5", "X0"])
        self.assertEqual(above, ["G90", "G21", "G17", "S1000", "M3", "M8",
                                 "G90", "G0Z8", "G0X10Y0"])
        self.assertEqual(down, ["G1Z-1F100", "G90", "F300"])
        self.assertEqual(job, ["G1Y5", "X0"])
        self.assertEqual(tool, 2)

    def test_height(self):
        lines = ["G0 X0 Y0 Z1"], ["G1 Z-1 F50"]
        self.assertIn("G0Z3", self.run_from(*lines)[0])
        CNC.vars["wz"] = 20.0
        self.assertIn("G0Z20", self.run_from(*lines)[0])

    def test_modal_arc_relative_inch(self):
        above, down, job, _ = self.run_from(
            ["G20 G90", "G0 X1 Y0 Z1", "G91", "G1 Z-1.5 F10",
             "G2 X1 Y1 I1"], ["M8", "X1 Y-1 J-1"])
        self.assertEqual(above[-2:], ["G0Z1", "G0X2Y1"])
        self.assertEqual(down, ["G1Z-0.5F3.937", "G91", "F10"])
        self.assertEqual(job, ["M8", "G2X1Y-1J-1"])

    def test_motion_word(self):
        before = ["G0 X0 Y0 Z5", "G2 X1 Y1 I1 F9"]
        for line, sent in (("G91 X2 I1", "G2G91X2I1"), ("G01 X2", "G01X2"),
                           ("G28 X0", "G28X0"), ("G92 X0", "G92X0"),
                           ("G53 G0 Z0", "G53G0Z0")):
            self.assertEqual(self.run_from(before, [line])[2], [sent])

    def test_laser(self):
        CNC.lasercutter = True
        above, down, job, _ = self.run_from(
            ["G0 X0 Y0", "M4 S500", "G1 X5 F100"], ["X9"])
        self.assertEqual(above, ["G90", "S500", "G90", "G0X5Y0"])
        self.assertEqual(down, ["G90", "M4", "F100"])
        self.assertEqual(job, ["G1X9"])

    def test_refused(self):
        known = "G0 X0 Y0 Z5"
        for before in (["G0 X0 Y0"], ["G91", known], [known, "G28"],
                       [known, "G53 G0 Z0"], [known, "G38.2 Z-5 F10"],
                       [known, "G92 X0"], [known, "G10 L20 P1 X0"],
                       [known, "G43.1 Z1"], [known, "#a=1"], [known, "$H"],
                       [known, "%x=1"], [known, "G55"], [known, "G1 A9"]):
            with self.assertRaises(ValueError, msg=before):
                self.run_from(before, ["G1 X1 F10"])
        for between in ("G28", "G53 G0 Z0", "G38.2 Z-5 F10"):
            self.run_from([between, known], ["G1 X1 F10"])


if __name__ == "__main__":
    unittest.main()
