import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from GCode import Block, GCode


# Tests for GCode.modify() based editor transformations (move, rotate, ...)
class TestGCodeModify(unittest.TestCase):
    def gcode(self, lines):
        gcode = GCode()
        block = Block("test")
        for line in lines:
            block.append(line)
        gcode.blocks.append(block)
        self.items = [(0, i) for i in range(len(lines))]
        return gcode

    def test_move(self):
        gcode = self.gcode(["G0 X0 Y0", "G1 X10 Y5 F100"])
        gcode.moveLines(self.items, 1, 2)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X1 Y2", "G1 X11 Y7 F100"])

    def test_move_with_decimal_gcodes(self):
        # G38.2/G43.1 must be kept untouched and must not raise
        gcode = self.gcode(["G43.1 Z1.5", "G0 X0 Y0", "G38.2 X5 Z-10 F100"])
        gcode.moveLines(self.items, 1, 2)
        self.assertEqual(
            list(gcode.blocks[0]),
            ["G43.1 Z1.5", "G0 X1 Y2", "G38.2 X6 Z-10 F100"])

    def test_rotate_adds_missing_axis(self):
        # Rotated line must get the other axis too (#1607)
        gcode = self.gcode(["G0 X0 Y0", "G0 Y10", "G0 X10"])
        gcode.rotateLines(self.items, 90)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X0 Y0", "G0 Y0 X-10", "G0 X-10 Y10"])


if __name__ == "__main__":
    unittest.main()
