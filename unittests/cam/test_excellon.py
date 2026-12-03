import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from excellon import Excellon  # noqa: E402
from CNC import CNC  # noqa: E402
from plugins import driller  # noqa: E402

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

    def test_slots_are_skipped(self):
        drill = parse("M48\nMETRIC\nT1C1.0\n%\nT1\nX1.0Y1.0\n"
                      "X2.0Y2.0G85X3.0Y2.0\n"
                      "G00X5.0Y5.0\nM15\nG01X6.0Y5.0\nM16\nM17\n"
                      "X7.0Y7.0\nM30\n")
        self.assertEqual(holes(drill), {1: [(1, 1), (7, 7)]})
        self.assertEqual((drill.skipped, drill.tools[1].skipped), (2, 2))

    def test_units_conversion(self):
        drill = parse(KICAD)
        self.assertEqual(drill.to(False, 3.2), 3.2)
        self.assertAlmostEqual(drill.to(True, 25.4), 1.0)
        self.assertAlmostEqual(parse("M48\nINCH\n%\n").to(False, 1.0), 25.4)


class TestDriller(unittest.TestCase):
    """The Driller plugin reads its Excellon file with the same parser."""

    def setUp(self):
        self.saved = CNC.inch
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        CNC.inch = self.saved
        self.dir.cleanup()

    def test_blocks(self):
        CNC.inch = False
        filename = os.path.join(self.dir.name, "board.drl")
        with open(filename, "w") as f:
            f.write(KICAD)

        # the plugin's own methods on a stand-in: test_CAM may have
        # replaced ToolsPage.Plugin with a bare stub
        class Holes:
            excellonimport = driller.Tool.excellonimport
            create_block = driller.Tool.create_block
            useCustom = False
            values = {"name": "Holes", "TargetDepth": -1.6, "Peck": 0.0,
                      "Dwell": 0.0}

            def __getitem__(self, name):
                return self.values[name]

            def fromMm(self, name):
                return self.values[name]

            def finish_blocks(self, app, blocks, n):
                got.append((blocks, n))

        got = []
        tool = Holes()
        tool.excellonimport(filename, None)
        blocks, count = got[0]
        self.assertEqual(count, 3)
        self.assertEqual([b.name() for b in blocks],
                         ["Holes (1.0 mm)", "Holes (3.2 mm)"])
        self.assertIn("g0 x77.8 y-32.2", blocks[1])
        self.assertIn("g1 z-1.6 f500", blocks[1])


if __name__ == "__main__":
    unittest.main()
