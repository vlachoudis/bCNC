import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from excellon import Excellon  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import GCode  # noqa: E402
from fileformats.excellon import ExcellonFormat  # noqa: E402
from plugins.drill import apply_drill  # noqa: E402

KICAD = """M48
; DRILL file KiCad 10.0.8
; FORMAT={-:-/ absolute / metric / decimal}
FMAT,2
METRIC
T1C1.000
T2C3.200
%
G90
G05
T1
X61.341Y-32.004
X61.341Y-34.544
T2
X77.8Y-32.2
M30
"""


def parse(text):
    drill = Excellon()
    drill.parse(text)
    return drill


def holes(drill):
    return {n: [(round(x, 6), round(y, 6)) for x, y in t.holes]
            for n, t in drill.tools.items()}


class TestParser(unittest.TestCase):
    def test_kicad(self):
        drill = parse(KICAD)
        self.assertFalse(drill.inch)
        self.assertEqual({n: t.diameter for n, t in drill.tools.items()},
                         {1: 1.0, 2: 3.2})
        self.assertEqual(holes(drill), {1: [(61.341, -32.004),
                                            (61.341, -34.544)],
                                        2: [(77.8, -32.2)]})

    def test_inch_trailing_zeros(self):
        # TZ: trailing zeros kept, inch 2.4
        drill = parse("M48\nINCH,TZ\nT01C0.035\n%\nT01\nX01000Y-02500\nM30\n")
        self.assertTrue(drill.inch)
        self.assertEqual(holes(drill), {1: [(0.1, -0.25)]})

    def test_metric_leading_zeros_format(self):
        # LZ with format 000.000: leading zeros kept
        drill = parse("M48\nMETRIC,LZ,000.000\nT2C1.0\n%\nT2\n"
                      "X012345Y-0015\nM30\n")
        self.assertEqual(holes(drill), {2: [(12.345, -1.5)]})

    def test_trailing_zeros_with_explicit_format(self):
        for units, expected in (("METRIC,TZ,00.0000", (1.2345, -0.005)),
                                ("INCH,TZ,00.000", (12.345, -0.05))):
            with self.subTest(units=units):
                drill = parse(f"M48\n{units}\nT1C0.5\n%\nT1\n"
                              "X12345Y-050\nX1.25Y-0.5\nM30\n")
                self.assertEqual(holes(drill), {1: [expected, (1.25, -0.5)]})

    def test_unit_change_uses_default_fractional_digits(self):
        drill = Excellon()
        drill.units("METRIC,TZ,00.00 ; format")
        self.assertEqual(drill.number("125"), 1.25)
        drill.units("M72")
        self.assertEqual(drill.number("125"), 0.0125)

    def test_default_units(self):
        # no units line: inch with leading zeros, 2.4
        drill = parse("M48\nT1C0.04\n%\nT1\nX015Y0225\nM30\n")
        self.assertTrue(drill.inch)
        self.assertEqual(holes(drill), {1: [(1.5, 2.25)]})

    def test_modal_and_incremental(self):
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT1\nX1.0Y2.0\nY3.0\nX4.0\n"
                      "G91\nX0.5\nY-1.0\nM30\n")
        self.assertEqual(holes(drill), {1: [(1, 2), (1, 3), (4, 3),
                                            (4.5, 3), (4.5, 2)]})

    def test_tool_numbers_and_inline_definition(self):
        # T01 selects T1; a body tool with C is defined there
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT01\nX1.0Y1.0\nT3C0.5\n"
                      "X2.0Y2.0\nM30\n")
        self.assertEqual(holes(drill), {1: [(1, 1)], 3: [(2, 2)]})
        self.assertEqual(drill.tools[3].diameter, 0.5)

    def test_slots(self):
        # canned G85 slot and a routed one, holes before and after
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT1\nX1.0Y1.0\n"
                      "X2.0Y2.0G85X3.0Y2.0\n"
                      "G00X5.0Y5.0\nM15\nG01X6.0Y5.0\nY6.0\nM16\nG05\n"
                      "X7.0Y7.0\nM30\n")
        self.assertEqual(holes(drill), {1: [(1, 1), (7, 7)]})
        self.assertEqual(drill.tools[1].slots, [
            [("L", (2, 2), (3, 2), None)],
            [("L", (5, 5), (6, 5), None), ("L", (6, 5), (6, 6), None)]])

    def test_slot_arcs(self):
        # I J from the start, A the radius: the shorter arc, negative
        # the longer one
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT1\nG00X0Y0\nM15\n"
                      "G02X2.0Y0I1.0J0\nG03X4.0Y0A2.0\nG02X6.0Y0A-2.0\n"
                      "M16\nM30\n")
        (route,) = drill.tools[1].slots
        self.assertEqual([s[0] for s in route], ["CW", "CCW", "CW"])
        self.assertEqual(route[0][3], (1, 0))
        self.assertAlmostEqual(route[1][3][0], 3.0)
        self.assertAlmostEqual(route[1][3][1], 3.0 ** 0.5)
        self.assertAlmostEqual(route[2][3][0], 5.0)
        self.assertAlmostEqual(route[2][3][1], 3.0 ** 0.5)

    def test_slot_of_no_length_is_hole(self):
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT1\nX2.0Y2.0G85X2.0Y2.0\n"
                      "G93X0Y0\nM30\n")
        self.assertEqual(holes(drill), {1: [(2, 2)]})
        self.assertEqual(drill.tools[1].slots, [])

    def test_units_conversion(self):
        drill = parse(KICAD)
        self.assertEqual(drill.to(False, 3.2), 3.2)
        self.assertAlmostEqual(drill.to(True, 25.4), 1.0)
        self.assertAlmostEqual(parse("M48\nINCH\n%\n").to(False, 1.0), 25.4)


class TestImportedSlots(unittest.TestCase):
    """Slots import as a block of their outlines for each tool"""

    def setUp(self):
        self.saved = CNC.inch
        CNC.inch = False

    def tearDown(self):
        CNC.inch = self.saved

    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            filename = os.path.join(tmp, "board.drl")
            with open(filename, "w") as f:
                f.write(text)
            gcode = GCode()
            ExcellonFormat().load(gcode, filename)
        return {b.name(): b for b in gcode.blocks
                if b.name().startswith("board T")}

    def test_g85_outline(self):
        blocks = self.load("M48\nMETRIC\nT1C1.0\n%\nT1\n"
                           "X2.0Y2.0G85X6.0Y2.0\nM30\n")
        self.assertEqual(list(blocks), ["board T1 D1 slots"])
        cuts = [line for line in blocks["board T1 D1 slots"]
                if line.startswith(("g1", "g2", "g3"))]
        # the stadium, counterclockwise
        self.assertEqual([c.split(" z")[0] for c in cuts], [
            "g1 x6 y1.5", "g3 x6 y2.5 i0 j0.5", "g1 x2 y2.5",
            "g3 x2 y1.5 i0 j-0.5"])

    def test_inch_file(self):
        blocks = self.load("M48\nINCH\nT1C0.1\n%\nT1\n"
                           "X0.0Y0.0G85X1.0Y0.0\nM30\n")
        cuts = [line for line in blocks["board T1 D2.54 slots"]
                if line.startswith("g1 ")]
        self.assertEqual(cuts[0].split(" z")[0], "g1 x25.4 y-1.27")


class TestImportedHoles(unittest.TestCase):
    """An Excellon file opened in bCNC is blocks of holes, one per drill
    size, that CAM > Drill drills to depth."""

    def setUp(self):
        self.saved = (CNC.inch, CNC.lasercutter, CNC.vars["surface"])
        CNC.inch = False
        CNC.lasercutter = False
        CNC.vars["surface"] = 0.0
        self.load()

    def load(self):
        with tempfile.TemporaryDirectory() as tmp:
            filename = os.path.join(tmp, "board.drl")
            with open(filename, "w") as f:
                f.write(KICAD)
            self.gcode = GCode()
            ExcellonFormat().load(self.gcode, filename)
        self.bids = [i for i, b in enumerate(self.gcode.blocks)
                     if b.name().startswith("board T")]
        self.assertEqual(len(self.bids), 2)

    def tearDown(self):
        CNC.inch, CNC.lasercutter, CNC.vars["surface"] = self.saved

    def drilled(self, block, depth="z-1.6"):
        """(x, y) of the moves before each plunge to depth"""
        lines = [line.lower() for line in block]
        return [lines[i - 1] for i, line in enumerate(lines)
                if line.startswith(f"g1 {depth} ")]

    def test_plunge_points(self):
        self.assertEqual(self.gcode.plungePoints(self.bids[0]),
                         [(61.341, -32.004), (61.341, -34.544)])
        # a rapid down to the safe height is travel, not a hole
        self.gcode.blocks[self.bids[0]][0:0] = ["g0 z3"]
        self.assertEqual(len(self.gcode.plungePoints(self.bids[0])), 2)

    def test_drill_any_mode(self):
        # "Drill in center only" (the default) emptied the blocks: holes
        # have no path to take the center of
        for kwargs in ({"mode": "center"}, {"mode": "start"},
                       {"mode": "spacing", "distance": 5.0},
                       {"mode": "count", "number": 3}):
            self.load()
            self.assertIsNone(apply_drill(self.gcode, self.bids, depth=-1.6,
                                          inplace=True, **kwargs))
            self.assertEqual(
                self.drilled(self.gcode.blocks[self.bids[0]]),
                ["g0 x61.341 y-32.004", "g0 x61.341 y-34.544"], kwargs)
            self.assertEqual(
                self.drilled(self.gcode.blocks[self.bids[1]]),
                ["g0 x77.8 y-32.2"], kwargs)

    def test_drill_laser(self):
        # laser cutter mode: the holes import as M3/M5 in place, drilled
        # as pulses GRBL laser mode fires standing still: M3 with G1
        CNC.lasercutter = True
        self.load()
        self.assertIsNone(apply_drill(self.gcode, self.bids[:1], depth=-1.6,
                                      dwell=0.2, power=800, inplace=True))
        self.assertEqual(list(self.gcode.blocks[self.bids[0]]), [
            "g0 x61.341 y-32.004", "g1 m3 s800", "g4 p0.2", "m5",
            "g0 x61.341 y-34.544", "g1 m3 s800", "g4 p0.2", "m5"])


if __name__ == "__main__":
    unittest.main()
