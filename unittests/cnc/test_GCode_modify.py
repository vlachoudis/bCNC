import math
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from CNC import CNC
from GCode import CUT_HERE, Block, GCode


# Points of the path of the lines, the arcs in segments
def toolPath(lines):
    cnc = CNC()
    cnc.initPath(0.0, 0.0, 0.0)
    points = []
    for line in lines:
        cmds = CNC.parseLine(line)
        if cmds is None:
            continue
        cnc.motionStart(cmds)
        points.extend(cnc.motionPath() or [])
        cnc.motionEnd()
    return points


# Part of the program of #650: arcs in the YZ (G19 with J or K) and XZ
# (G18 with I and K, also without X, modal) plane around XY (G17) ones
ISSUE650 = [
    "G90 G94", "G17", "G21",
    "G0 X107.396 Y79.7", "G1 Z1.4 F1000",
    "G19 G2 Y79.3 Z1 J-0.4", "G1 Y78.9",
    "G17 G3 X107.796 Y78.5 I0.4", "G1 X110.5 Z0.906",
    "Y81.204 F1000", "G3 X110.1 Y81.604 I-0.4", "G1 X109.7",
    "G18 G3 X109.3 Z-7.1 K0.4",
    "G0 Z5", "X108.2 Y95.104", "G1 Z1.4 F1000",
    "G3 X107.8 Z1 I-0.4", "G1 X107.4",
    "G17 G3 X107 Y94.704 J-0.4", "G1 Y94 Z0.975",
    "G0 Z5", "X39.5 Y18.59", "G1 Z1.4 F1000",
    "G19 G2 Y18.5 Z1.147 J-0.4",
    "G18 G2 X39.796 Z1 I0.31 K0.253",
    "G1 X51.5 Z0.591",
    "G19 G3 Y95.2 Z-7.1 K0.4", "G0 Z5", "G17",
]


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

    def assertPath(self, lines, gcode, transform):
        # The path of the modified code is the transformed path of the code
        expected = [transform(*xyz) for xyz in toolPath(lines)]
        modified = toolPath(gcode.blocks[0])
        del expected[0], modified[0]  # the start, before the code
        self.assertEqual(len(modified), len(expected))
        for a, b in zip(modified, expected):
            self.assertLess(math.dist(a, b), 1e-6)
        return list(gcode.blocks[0])

    def assertRotated(self, lines, ang, x0=0.0, y0=0.0):
        gcode = self.gcode(lines)
        self.assertIsNone(gcode.rotateLines(self.items, ang, x0, y0))
        c = math.cos(math.radians(ang))
        s = math.sin(math.radians(ang))
        return self.assertPath(lines, gcode, lambda x, y, z: (
            c * (x - x0) - s * (y - y0) + x0,
            s * (x - x0) + c * (y - y0) + y0, z))

    def test_rotate_xy_arc(self):
        # The arc with only I gets its J (#648)
        lines = ["G01 Y100 F100", "G02 X100 Y100 I50", "G01 Y0"]
        self.assertEqual(self.assertRotated(lines, 90), [
            "G1 Y0 F100 X-100", "G2 X-100 Y100 I0 J50", "G1 Y100 X0"])
        self.assertRotated(lines, 30, 10.0, -5.0)

    def test_orient(self):
        # Orient rotates the arcs in the planes as rotate does
        lines = ["G0 X1 Y2 Z0", "G19 G3 Y4 Z0 J1", "G18 G2 X3 Z0 I1",
                 "G17 G2 X5 Y4 I1"]
        gcode = self.gcode(lines)
        gcode.orient.phi = math.pi / 2
        gcode.orient.xo, gcode.orient.yo = 10.0, 20.0
        gcode.orient.valid = True
        self.assertIsNone(gcode.orientLines(self.items))
        self.assertEqual(self.assertPath(
            lines, gcode, lambda x, y, z: (10.0 - y, 20.0 + x, z)), [
            "G0 X8 Y21 Z0", "G18 G3 Y21 Z0 X6 I-1", "G19 G3 X6 Z0 Y23 J1",
            "G17 G2 X6 Y25 I0 J1"])
        gcode = self.gcode(lines)
        gcode.orient.phi = 0.3
        gcode.orient.valid = True
        self.assertIsInstance(gcode.orientLines(self.items), str)
        self.assertEqual(list(gcode.blocks[0]), lines)

    def test_move_planes(self):
        # Moving keeps the planes and the offsets of their arcs
        gcode = self.gcode(ISSUE650)
        gcode.moveLines(self.items, 1.5, -2.0)
        self.assertPath(ISSUE650, gcode, lambda x, y, z: (x + 1.5, y - 2.0, z))

    def test_rotate_yz_arc(self):
        # A G19 arc rotated by 90 degrees is a G18 one, its J offset is
        # the I one: it was left G19 with J0, error 33 in grbl (#1962)
        lines = [
            "G0 X30.635 Y-25.715", "G1 Z-0.365 F100",
            "G19 G3 Y-25.08 Z-1 J0.635 K0 F100", "G1 Y-24.445",
            "G17 G3 X30 Y-23.81 I-0.635 J0"]
        self.assertEqual(self.assertRotated(lines, 90), [
            "G0 X25.715 Y30.635", "G1 Z-0.365 F100",
            "G18 G3 Y30.635 Z-1 K0 F100 X25.08 I-0.635",
            "G1 Y30.635 X24.445", "G17 G3 X23.81 Y30 I0 J-0.635"])
        # by 180 degrees it is the G19 one seen from the other side
        self.assertEqual(self.assertRotated(lines, 180)[2],
                         "G19 G2 Y25.08 Z-1 J-0.635 K0 F100 X-30.635")
        for ang in (270, -90):
            self.assertRotated(lines, ang, 3.0, -2.0)

    def test_rotate_issue650(self):
        # G18/G19 arcs rotated by right angles: paths and the offsets
        # of their planes only, grbl rejects the other one
        for ang in (90, 180, 270):
            rotated = self.assertRotated(ISSUE650, ang, 10.0, 20.0)
            plane = None
            for line in rotated:
                words = line.split()
                for word in words:
                    if word in ("G17", "G18", "G19"):
                        plane = word
                if any(w[0] in "IJK" for w in words):
                    self.assertNotIn(
                        {"G18": "J", "G19": "I"}.get(plane),
                        [w[0] for w in words], line)

    def test_rotate_plane_word_alone(self):
        # The plane word in a line of its own and the modal arcs after it
        lines = ["G0 X0 Y0 Z0", "G19", "G2 Y2 Z0 J1", "Y4 J1",
                 "G17", "X2 Y6 I1"]
        self.assertEqual(self.assertRotated(lines, 90), [
            "G0 X0 Y0 Z0", "G18", "G2 Y0 Z0 X-2 I-1", "Y0 X-4 I-1",
            "G17", "X-6 Y2 I0 J1"])

    def test_rotate_tilted_arc_refused(self):
        # By another angle a G18/G19 arc is in a tilted plane: nothing done
        for lines in (ISSUE650, ["G0 X0 Y0", "G18 G2 X2 Z0 I1"]):
            gcode = self.gcode(lines)
            self.assertIsInstance(gcode.rotateLines(self.items, 30), str)
            self.assertEqual(list(gcode.blocks[0]), lines)
        # in the XY plane, or lines only in the other ones, it is rotated
        self.assertRotated(
            ["G0 X0 Y0", "G19 G1 Y1 Z1", "G17 G2 X2 Y0 I1"], 30)

    def test_full_circle_stays(self):
        gcode = self.gcode(["G0 X10 Y0", "G2 X10 Y0 I-10 J0"])
        gcode.rotateLines(self.items, 90)
        self.assertEqual(
            list(gcode.blocks[0]), ["G0 X0 Y10", "G2 X0 Y10 I0 J-10"])

    def test_scale(self):
        # Only the coordinates are scaled, the rest kept as written (#1200),
        # the relative moves without the center
        lines = ["G0 X1 Y1 Z1", "M4 S1000", "G1 Z0 F400",
                 "G2 X3 Y1 Z-1 I1", "M5", "G91", "G0 X1 Y-1", "G90"]
        gcode = self.gcode(lines)
        self.assertIsNone(gcode.scaleLines(self.items, 2, 2, 3, 1, 1))
        self.assertEqual(list(gcode.blocks[0]), [
            "G0 X1 Y1 Z3", "M4 S1000", "G1 Z0 F400",
            "G2 X5 Y1 Z-3 I2", "M5", "G91", "G0 X2 Y-2", "G90"])
        # an arc to an ellipse: nothing done
        gcode = self.gcode(lines)
        self.assertIsInstance(gcode.scaleLines(self.items, 2, 1), str)
        self.assertEqual(list(gcode.blocks[0]), lines)

    def test_mirror_planes(self):
        # Mirror is scaling by -1: G2<->G3 only for the arcs in the plane
        # of the mirrored axis, a G19 one was flipped by the X mirror too
        for sx, sy in ((-1, 1), (1, -1)):
            gcode = self.gcode(ISSUE650)
            self.assertIsNone(gcode.scaleLines(self.items, sx, sy))
            self.assertPath(
                ISSUE650, gcode, lambda x, y, z: (sx * x, sy * y, z))



# Join and Split of the editor (#1083)
class TestJoinSplit(unittest.TestCase):
    def gcode(self, *names):
        gcode = GCode()
        for name in names:
            block = Block(name)
            block.append(f"G0 X{name}")
            gcode.blocks.append(block)
        return gcode

    @staticmethod
    def lines(gcode):
        return [list(block) for block in gcode.blocks]

    def test_split_keeps_order(self):
        # the parts are in their order, where the block was
        gcode = self.gcode("1", "2", "3", "4")
        undoinfo, bid = gcode.joinBlocksUndo([1, 2, 3])
        gcode.addUndo(undoinfo)
        self.assertEqual(bid, 1)
        self.assertEqual(self.lines(gcode), [
            ["G0 X1"], ["G0 X2", CUT_HERE, "G0 X3", CUT_HERE, "G0 X4"]])
        undoinfo, selection = gcode.splitBlocksUndo([1])
        gcode.addUndo(undoinfo)
        self.assertEqual(selection, [1, 2, 3])
        self.assertEqual(self.lines(gcode),
                         [["G0 X1"], ["G0 X2"], ["G0 X3"], ["G0 X4"]])
        self.assertEqual([b.name() for b in gcode.blocks],
                         ["1", "2", "2", "2"])

    def test_split_several_blocks(self):
        gcode = self.gcode("a", "b", "c", "d", "e")
        gcode.addUndo(gcode.joinBlocksUndo([3, 4])[0])
        gcode.addUndo(gcode.joinBlocksUndo([0, 1])[0])
        self.assertEqual(len(gcode.blocks), 3)
        undoinfo, selection = gcode.splitBlocksUndo([0, 1, 2])
        gcode.addUndo(undoinfo)
        self.assertEqual(selection, [0, 1, 2, 3, 4])
        self.assertEqual(self.lines(gcode), [
            ["G0 Xa"], ["G0 Xb"], ["G0 Xc"], ["G0 Xd"], ["G0 Xe"]])

    def test_undo_redo(self):
        # join and split are undone in one step each
        gcode = self.gcode("1", "2", "3")
        gcode.blocks[1].enable = False
        original = self.lines(gcode)
        gcode.addUndo(gcode.joinBlocksUndo([1, 2])[0])
        joined = self.lines(gcode)
        gcode.addUndo(gcode.splitBlocksUndo([1])[0])
        self.assertEqual(self.lines(gcode), original)
        self.assertFalse(gcode.blocks[1].enable)  # kept from the block
        gcode.undo()
        self.assertEqual(self.lines(gcode), joined)
        gcode.undo()
        self.assertEqual(self.lines(gcode), original)
        gcode.redo()
        self.assertEqual(self.lines(gcode), joined)


if __name__ == "__main__":
    unittest.main()
