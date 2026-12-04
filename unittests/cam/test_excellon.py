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
from plugins import driller  # noqa: E402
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


class TestImportedHoles(unittest.TestCase):
    """An Excellon file opened in bCNC is blocks of holes, one per drill
    size, that CAM > Drill and the Driller plugin drill to depth."""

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
        for kwargs in ({"center": True}, {"center": False},
                       {"center": False, "distance": 5.0}):
            self.load()
            self.assertIsNone(apply_drill(self.gcode, self.bids,
                                          depth=-1.6, **kwargs))
            self.assertEqual(
                self.drilled(self.gcode.blocks[self.bids[0]]),
                ["g0 x61.341 y-32.004", "g0 x61.341 y-34.544"], kwargs)
            self.assertEqual(
                self.drilled(self.gcode.blocks[self.bids[1]]),
                ["g0 x77.8 y-32.2"], kwargs)

    def test_drill_laser(self):
        # laser cutter mode: the holes import as M3/M5 pulses in place,
        # drilling them adds the dwell
        CNC.lasercutter = True
        self.load()
        self.assertIsNone(apply_drill(self.gcode, self.bids[:1], depth=-1.6,
                                      dwell=0.2))
        self.assertEqual(list(self.gcode.blocks[self.bids[0]]), [
            "g0 x61.341 y-32.004", "m3", "g4 p0.2", "m5",
            "g0 x61.341 y-34.544", "m3", "g4 p0.2", "m5"])

    def test_driller(self):
        # the Driller plugin drills them too, a block per drill size
        gcode = self.gcode
        got = []

        class App:
            class editor:
                def getSelectedBlocks():
                    return list(range(len(gcode.blocks)))

            def __init__(self):
                self.gcode = gcode

            def activeBlock(self):
                return len(gcode.blocks) - 1

            def refresh(self):
                pass

            def setStatus(self, text):
                got.append(text)

        # the plugin's own methods on a stand-in: test_CAM may have
        # replaced ToolsPage.Plugin with a bare stub
        class Holes:
            execute = driller.Tool.execute
            create_block = driller.Tool.create_block
            finish_blocks = driller.Tool.finish_blocks
            values = {"name": "Holes", "HolesDistance": 10.0,
                      "TargetDepth": -1.6, "Peck": 0.0, "Dwell": 0.0,
                      "useAnchor": False, "useCustom": False, "rFeed": 1,
                      "spinMin": 1, "spinMax": 2}

            def __getitem__(self, name):
                return self.values[name]

            def fromMm(self, name):
                return self.values[name]

        Holes().execute(App())
        new = [b for b in gcode.blocks if b.name().startswith("Holes")]
        self.assertEqual([b.name() for b in new],
                         ["Holes (board T1 D1)", "Holes (board T2 D3.2)"])
        self.assertEqual(self.drilled(new[1]), ["g0 x77.8 y-32.2"])
        self.assertEqual(len(self.drilled(new[0])), 2)
        self.assertIn("3 holes", got[-1])


if __name__ == "__main__":
    unittest.main()
