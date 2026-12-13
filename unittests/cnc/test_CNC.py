import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from CNC import CNC, MSG, UPDATE, WAIT
from GCode import Block


class TestCNCParseLine(unittest.TestCase):
    def test_strips_comments_and_splits_commands(self):
        self.assertEqual(
            CNC.parseLine("G0 X10 Y20 (rapid move)"),
            ["G0", "X10", "Y20"],
        )

    def test_semicolon_comment(self):
        self.assertEqual(CNC.parseLine("G1 X1 ; feed"), ["G1", "X1"])

    def test_empty_and_comment_only(self):
        self.assertIsNone(CNC.parseLine(""))
        self.assertIsNone(CNC.parseLine("(comment only)"))
        self.assertIsNone(CNC.parseLine("; comment"))
        self.assertIsNone(CNC.parseLine("%"))


class TestCNCCompileLine(unittest.TestCase):
    def test_plain_gcode(self):
        self.assertEqual(CNC.compileLine("G0 X10 Y20"), "G0X10Y20")

    def test_special_commands(self):
        self.assertEqual(CNC.compileLine("%wait"), (WAIT,))
        self.assertEqual(CNC.compileLine("%msg hello"), (MSG, "hello"))
        self.assertEqual(CNC.compileLine("%update dro"), (UPDATE, "dro"))

    def test_semicolon_sets_comment(self):
        CNC.comment = ""
        self.assertIsNone(CNC.compileLine("; tool change"))
        self.assertEqual(CNC.comment, "tool change")

    def test_expression_compiles(self):
        result = CNC.compileLine("G0 X[1+2]")
        self.assertIsInstance(result, list)
        self.assertEqual(result[0], "G0X")
        self.assertEqual(eval(result[1]), 3)

    def test_assignment_compiles(self):
        code = CNC.compileLine("#100=1+2")
        self.assertIsNotNone(code)
        namespace = {"_100": 0}
        exec(code, {}, namespace)
        self.assertEqual(namespace["_100"], 3)

    def test_assignment_with_comment(self):
        namespace = {}
        exec(CNC.compileLine("#103=300.0 (feed)"), {}, namespace)
        exec(CNC.compileLine("#104=5 ; depth"), {}, namespace)
        self.assertEqual(namespace, {"_103": 300.0, "_104": 5})

    def test_parameter_word_value(self):
        # G1 X#104 F#103 is equivalent to G1 X[#104] F[#103]
        result = CNC.compileLine("G1 X#104 F #103")
        namespace = {"_103": 300.0, "_104": 5}
        self.assertEqual(
            [r if isinstance(r, str) else eval(r, {}, namespace)
             for r in result],
            ["G1X", 5, "F", 300.0])

    def test_negative_parameter_word_value(self):
        result = CNC.compileLine("G1 X-#104")
        self.assertEqual(result[0], "G1X")
        self.assertEqual(eval(result[1], {}, {"_104": 5}), -5)

    def test_assignment_with_brackets(self):
        namespace = {"_1": 5}
        exec(CNC.compileLine("#2=[#1+1]*2"), {}, namespace)
        self.assertEqual(namespace["_2"], 12)


class TestCNCFmt(unittest.TestCase):
    def test_fmt_trims_zeros(self):
        self.assertEqual(CNC.fmt("X", 10.0), "X10")
        self.assertEqual(CNC.fmt("Y", 1.25, 2), "Y1.25")
        self.assertEqual(CNC.fmt("Z", -0.00001), "Z0")  # not "Z-0"
        self.assertEqual(CNC.fmt("X", 10.0, 0), "X10")  # not "X1"


class TestCNCMotionCenter(unittest.TestCase):
    def arc(self, line):
        cnc = CNC()
        cnc.motionStart(CNC.parseLine("G0 X0 Y0"))
        cnc.motionEnd()
        cnc.motionStart(CNC.parseLine(line))
        return [round(v, 6) for v in cnc.motionCenter()], cnc.rval

    def test_radius(self):
        # R arc of less than half a circle: center on its side of the chord
        self.assertEqual(self.arc("G2 X8 Y0 R5"), ([4, -3], 5))
        self.assertEqual(self.arc("G3 X8 Y0 R5"), ([4, 3], 5))

    def test_negative_radius(self):
        # A negative R is an arc of more than half a circle, with the center
        # on the other side. It was taken as a center at the start point.
        self.assertEqual(self.arc("G2 X8 Y0 R-5"), ([4, 3], 5))
        self.assertEqual(self.arc("G3 X8 Y0 R-5"), ([4, -3], 5))


class TestCNCMotionTinyArc(unittest.TestCase):
    def tiny(self, plane, line, d=10.0):
        cnc = CNC()
        for start in (plane, "G0 X0 Y0 Z0"):
            cnc.motionStart(CNC.parseLine(start))
            cnc.motionEnd()
        cnc.motionStart(CNC.parseLine(line))
        return cnc.motionTinyArc(d)

    def test_planes(self):
        # A quarter of a circle turns less than half, three quarters (the
        # other way around) not. The XZ plane is mirrored: G3 is X to Z.
        for plane, line, g in (("G17", "X5 Y5 I5", "G2"),
                               ("G18", "X5 Z5 I5", "G3"),
                               ("G19", "Y5 Z5 J5", "G2")):
            other = {"G2": "G3", "G3": "G2"}[g]
            with self.subTest(plane=plane):
                self.assertTrue(self.tiny(plane, f"{g} {line}"))
                self.assertFalse(self.tiny(plane, f"{other} {line}"))
                self.assertFalse(self.tiny(plane, f"{g} {line}", d=7.0))

    def test_nearly_full_circle(self):
        # Ends 1 nm apart: a tiny arc one way, a full circle the other
        self.assertTrue(self.tiny("G17", "G2 X0 Y0.000001 I10"))
        self.assertFalse(self.tiny("G17", "G3 X0 Y0.000001 I10"))
        self.assertFalse(self.tiny("G17", "G2 X0 Y0 I10"))


class TestCNCPathLength(unittest.TestCase):
    def measure(self, lines):
        cnc = CNC()
        block = Block("test")
        for line in lines:
            cnc.motionStart(CNC.breakLine(CNC.compileLine(line)))
            xyz = cnc.motionPath()
            cnc.motionEnd()
            if xyz:
                cnc.pathLength(block, xyz)
        return block

    def test_cut_and_rapid_length(self):
        # Cutting moves with a feed rate count as length (used by
        # Editor > Statistics), rapids as rapid
        block = self.measure(
            ["G0 X0 Y0 Z0", "G1 X10 F100", "G1 Y10", "G0 X0 Y0"])
        self.assertAlmostEqual(block.length, 20.0)
        self.assertAlmostEqual(block.rapid, 200 ** 0.5)
        self.assertAlmostEqual(
            block.time, 20.0 / 100 + block.rapid / CNC().feedmax_x)


class TestCNCMachineCoordinates(unittest.TestCase):
    def track(self, lines):
        cnc = CNC()
        ends = []
        for line in lines:
            cnc.motionStart(CNC.breakLine(CNC.compileLine(line)))
            cnc.motionEnd()
            ends.append((cnc.x, cnc.y, cnc.z))
        return ends

    def setUp(self):
        self.wco = [CNC.vars[f"wco{a}"] for a in "xyz"]
        for a, v in zip("xyz", (-290.0, -175.0, -30.0)):
            CNC.vars[f"wco{a}"] = v

    def tearDown(self):
        for a, v in zip("xyz", self.wco):
            CNC.vars[f"wco{a}"] = v

    def test_g53_is_machine_position(self):
        # #1485: work = machine - WCO, only in the G53 block
        ends = self.track(["G0 X0 Y0 Z0", "G53 G0 Z-1",
                           "G0 X-300 Y-180 G53", "G1 X5"])
        self.assertEqual(ends[1], (0.0, 0.0, 29.0))
        self.assertEqual(ends[2], (-10.0, -5.0, 29.0))
        self.assertEqual(ends[3], (5.0, -5.0, 29.0))

    def test_g53_ignores_incremental(self):
        ends = self.track(["G91", "G0 X1", "G53 G0 X-280"])
        self.assertEqual(ends[2][0], 10.0)

    def test_wcs_select_keeps_motion_mode(self):
        ends = self.track(["G1 X1 F100", "G54", "X7"])
        self.assertEqual(ends[2][0], 7.0)


class TestCNCG92AndExtraAxes(unittest.TestCase):
    def run_lines(self, lines):
        cnc = CNC()
        cnc.initPath(0.0, 0.0, 0.0)
        paths = []
        for line in lines:
            cmds = CNC.parseLine(line)
            if cmds is None:
                continue
            cnc.motionStart(cmds)
            xyz = cnc.motionPath()
            cnc.motionEnd()
            if xyz:
                paths.append(xyz)
        return cnc, paths

    def test_g92_without_xyz_keeps_position(self):
        # G92 E0 (or any G92 without XYZ) must not jump the preview to 0
        cnc, paths = self.run_lines([
            "G0 X10 Y20 Z1",
            "G92 E0",
            "G1 X12 Y20 E5 F1200",
        ])
        self.assertEqual((cnc.x, cnc.y, cnc.z), (12.0, 20.0, 1.0))
        self.assertEqual(paths[1], [(10.0, 20.0, 1.0), (12.0, 20.0, 1.0)])

    def test_g92_xy_sets_preview_origin(self):
        cnc, paths = self.run_lines([
            "G0 X10 Y20 Z1",
            "G92 X0 Y0",
            "G1 X1 Y0",
        ])
        self.assertEqual((cnc.x, cnc.y, cnc.z), (1.0, 0.0, 1.0))
        self.assertEqual(paths[-1], [(0.0, 0.0, 1.0), (1.0, 0.0, 1.0)])

    def test_m_code_xyz_is_not_a_position(self):
        # M205 X8 Y8 used to become the target of the next G1 Z50
        cnc, paths = self.run_lines([
            "M205 X8.00 Y8.00 Z0.40 E5.00",
            "G28",
            "G1 Z50 F240",
        ])
        self.assertEqual(paths[-1], [(0.0, 0.0, 0.0), (0.0, 0.0, 50.0)])
        self.assertEqual((cnc.x, cnc.y, cnc.z), (0.0, 0.0, 50.0))
