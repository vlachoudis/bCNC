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

    def test_keeps_decimals(self):
        # Moving code written with more decimals than CNC.digits doesn't
        # round it to CNC.digits
        gcode = self.gcode(["G0 X0.000013 Y1", "G1 X2.5 Y0.0000004"])
        gcode.moveLines(self.items, 1, 0)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X1.000013 Y1", "G1 X3.5 Y0.0000004"])

    def test_round_to_digits(self):
        # Round is the one edit meant to lose the decimals
        gcode = self.gcode(["G0 X0.000013 Y1.23456"])
        gcode.roundLines(self.items, 4)
        self.assertEqual(list(gcode.blocks[0]), ["G0 X0 Y1.2346"])

    def test_tiny_arc_not_full_circle(self):
        # An arc whose end rounds onto its start is a full circle for the
        # controller: a 30 nm arc rotated at 4 decimals became a 20 mm
        # circle. It is a line now, and the modal arc after it stays an arc.
        gcode = self.gcode(
            ["G0 X10 Y0", "G3 X10 Y0.00003 I-10 J0", "X10 Y0.0002"])
        gcode.roundLines(self.items, 4)
        self.assertEqual(
            list(gcode.blocks[0]),
            ["G0 X10 Y0", "G1 X10 Y0", "G3 X10 Y0.0002"])

    def test_tiny_arc_start_rounded_past_end(self):
        # The start of the arc, the line before, rounded past its end: a
        # nearly full circle for the controller
        gcode = self.gcode(
            ["G1 X10 Y-0.00004", "G3 X10 Y-0.00001 I-10 J0.00004"])
        gcode.roundLines(self.items, 4)
        self.assertEqual(list(gcode.blocks[0]), ["G1 X10 Y0", "G1 X10 Y0"])

    def test_nearly_full_circle_stays(self):
        # The same ends the other way around: a circle, it stays one
        gcode = self.gcode(["G0 X10 Y0", "G2 X10 Y0.00003 I-10 J0"])
        gcode.roundLines(self.items, 4)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X10 Y0", "G2 X10 Y0 I-10 J0"])

    def test_tiny_arc_modal_next_line(self):
        # The line after the tiny arc continues the arc: when it is not
        # edited it gets the G3 written (after its number), as does a line
        # with a G that is not a motion
        gcode = self.gcode(
            ["G0 X10 Y0", "G3 X10 Y0.00003 I-10 J0", "N5 X10 Y0.0002"])
        gcode.roundLines([(0, 0), (0, 1)], 4)
        self.assertEqual(
            list(gcode.blocks[0]),
            ["G0 X10 Y0", "G1 X10 Y0", "N5 G3 X10 Y0.0002"])
        gcode = self.gcode(["G0 X10 Y0", "G3", "G90 X10 Y0.00003 I-10 J0"])
        gcode.roundLines(self.items, 4)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X10 Y0", "G3", "G1 G90 X10 Y0"])

    def test_full_circle_stays(self):
        gcode = self.gcode(["G0 X10 Y0", "G2 X10 Y0 I-10 J0"])
        gcode.rotateLines(self.items, 90)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X0 Y10", "G2 X0 Y10 I0 J-10"])


if __name__ == "__main__":
    unittest.main()
