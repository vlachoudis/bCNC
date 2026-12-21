"""Headless tests for the LaserCut plugin: block cleanup and repetition."""
import os
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

# Stub ToolsPage so plugin modules can be imported without Tk GUI
if "ToolsPage" not in sys.modules:
    _tp = types.ModuleType("ToolsPage")

    class _Plugin:
        def __init__(self, *a, **k):
            pass

    def _run_on_selection(app, apply_fn, *args, **kwargs):
        return apply_fn(app.gcode, app.editor.getSelectedBlocks(), *args, **kwargs)

    _tp.Plugin = _Plugin
    _tp.run_on_selection = _run_on_selection
    sys.modules["ToolsPage"] = _tp

from CNC import CNC  # noqa: E402
from GCode import Block, GCode  # noqa: E402
import plugins.LaserCut as LaserCut  # noqa: E402

SQUARE = ["G0 X0 Y0", "G1 X10 Y0 F100", "G1 X10 Y10", "G1 X0 Y0"]
TAG = "(-- LaserCut --)"


def block(name, lines):
    b = Block(name)
    b.extend(lines)
    return b


class FakeTool(LaserCut.Tool):
    """the plugin with its form values in a dict"""

    def __init__(self, **values):
        self.buttons = []
        LaserCut.Tool.__init__(self, None)
        self.values = {var[0]: var[2] for var in self.variables}
        self.values.update(values)

    def __getitem__(self, name):
        return self.values[name]


class Editor:
    def __init__(self, selection):
        self.selection = selection
        self.selected = []

    def getSelectedBlocks(self):
        return list(self.selection)

    def selectClear(self):
        self.selected = []

    def selectBlock(self, bid):
        self.selected.append(bid)


class TestPrepareBlock(unittest.TestCase):
    def prepare(self, lines, mode="M3"):
        old = getattr(LaserCut, "userLaserMode", None)
        self.addCleanup(setattr, LaserCut, "userLaserMode", old)
        LaserCut.userLaserMode = mode
        b = block("b", lines)
        FakeTool().Prepare_Block(b)
        return list(b)

    def test_line_cleanup(self):
        for line, expected in (
            ("G0 X0 Y0 Z5 F100", ["G0 X0 Y0"]),
            ("G1 X10 Y0 Z-1 F200 S500", ["G1 X10 Y0"]),
            ("g1 x1 y1 f300", ["G1 X1 Y1"]),  # upper cased
            ("G1 Z-1.5 F50 X3", ["G1 X3"]),
            ("G1 X1 Y2 S12.5", ["G1 X1 Y2"]),
            ("G0Z5 X1", ["G0X1"]),
            ("G91 Z5", ["G91"]),
            ("G0 Z3", []),  # nothing but Z: line dropped
            ("M3 S1000", []),  # laser on/off commands are rewritten later
            ("M4", []),
            ("G90", ["G90"]),
        ):
            with self.subTest(line=line):
                self.assertEqual(self.prepare([line]), expected)

    def test_comments_and_passes(self):
        self.assertEqual(
            self.prepare(["(pass -1.000000)", "  ", "; note", "(entered)",
                          "G1 X1 Y1"]),
            ["; note", "(entered)", "G1 X1 Y1"])

    def test_tab_up(self):
        # bCNC tab: laser off over it, rapid across
        self.assertEqual(
            self.prepare(["(tab up -1.0)", "g0 z-1", "g1 x15 y0 z-1 f1000"]),
            ["(laser off)", "M5", "G0 X15 Y0"])
        self.assertEqual(  # laser mode cut, already has M5
            self.prepare(["(tab up -1.0)", "m5", "g1 x15 y0"]),
            ["(laser off)", "M5", "G0 X15 Y0"])

    def test_tab_down(self):
        # laser back on in the chosen mode, inserted when missing
        self.assertEqual(
            self.prepare(["(tab down -2.0)", "g1 z-2 f500", "g1 x20 y0"],
                         "M4"),
            ["(laser on)", "M4", "G1 X20 Y0"])
        self.assertEqual(
            self.prepare(["(tab down -2.0)", "m3", "g1 x20 y0"], "M4"),
            ["(laser on)", "M4", "G1 X20 Y0"])

    def test_compact_gcode(self):
        self.assertEqual(self.prepare(["G1X10Y5F1000"]), ["G1X10Y5"])
        self.assertEqual(self.prepare(["G1 X15Z5"]), ["G1 X15"])

    def test_program_end_kept(self):
        self.assertEqual(self.prepare(["M30"]), ["M30"])
        self.assertEqual(self.prepare(["G0 X0 Y0 M30"]), ["G0 X0 Y0 M30"])

    def test_inline_comment_kept(self):
        self.assertEqual(self.prepare(["G1 X1 F100 (feed)"]),
                         ["G1 X1 (FEED)"])


class TestExecute(unittest.TestCase):
    def setUp(self):
        old = CNC.lasercutter, CNC.laseradaptive
        self.addCleanup(self.restore, old)
        CNC.lasercutter, CNC.laseradaptive = True, False
        self.gcode = GCode()
        self.gcode.blocks = [block("Header", ["G90", "M3 S12000"]),
                             block("sq", SQUARE),
                             block("Footer", ["G0 Z10", "M5"])]
        self.status = []
        self.app = SimpleNamespace(
            gcode=self.gcode, editor=Editor([1]), setStatus=self.status.append,
            addUndo=self.gcode.addUndo, refresh=lambda: None)

    @staticmethod
    def restore(old):
        CNC.lasercutter, CNC.laseradaptive = old

    def execute(self, **values):
        values = dict(dict(Feed=800, Power=300, Mode="M3", BlockCount=3,
                           ZStart=1.5, ZDownStep=0.5), **values)
        FakeTool(**values).execute(self.app)
        return [(b.name(), b.enable, list(b)) for b in self.gcode.blocks]

    def test_repeated_passes(self):
        body = ["G0 X0 Y0", "G1 X10 Y0", "G1 X10 Y10", "G1 X0 Y0"]
        name = "sq [lc:m3 f800 s300]"
        self.assertEqual(self.execute(), [
            ("Header", True, ["G90", "M3 S0"]),
            (name, True, [TAG, "G0 Z1.5 M3 F800 S300"] + body),
            (name, True, [TAG, "M3 F800 S300", "G91 G0 Z-0.5", "G90"] + body),
            (name, True, [TAG, "M3 F800 S300", "G91 G0 Z-0.5", "G90"] + body
             + ["G0 Z1.5"]),
            ("sq", False, SQUARE),  # backup of the original
            ("Footer", True, ["M5"]),
        ])
        self.assertEqual(self.app.editor.selected, [1, 2, 3])
        self.assertEqual(self.status[-1], "3 block(s) updated.")

    def test_update_tagged_blocks(self):
        self.execute()
        self.app.editor.selection = [1, 2, 3]
        CNC.laseradaptive = True  # Auto mode: M4
        blocks = self.execute(Mode="Auto", Feed=600, ZStart=2,
                              ZDownStep=0.25)
        self.assertEqual(len(blocks), 6)  # tagged blocks are not repeated
        self.assertEqual(blocks[0][2], ["G90", "M4 S0"])
        self.assertEqual([b[0] for b in blocks[1:4]],
                         ["sq [lc:m4 f600 s300]"] * 3)
        self.assertEqual([b[2][1:3] for b in blocks[1:4]],
                         [["G0 Z2 M4 F600 S300", "G0 X0 Y0"],
                          ["M4 F600 S300", "G91 G0 Z-0.25"],
                          ["M4 F600 S300", "G91 G0 Z-0.25"]])
        self.assertEqual(blocks[3][2][-1], "G0 Z2")

    def test_no_backup(self):
        blocks = self.execute(BlockCount=1, BackupBlock=False)
        self.assertEqual([b[0] for b in blocks],
                         ["Header", "sq [lc:m3 f800 s300]", "Footer"])
        self.assertEqual(blocks[1][2][:2], [TAG, "G0 Z1.5 M3 F800 S300"])

    def test_skips_disabled_and_empty_blocks(self):
        self.gcode.blocks[1].enable = False
        self.gcode.blocks.insert(2, block("note", ["(nothing)"]))
        self.app.editor.selection = [1, 2]
        before = [list(b) for b in self.gcode.blocks]
        with mock.patch.object(LaserCut.messagebox, "showerror") as err:
            self.execute()
        err.assert_called_once()
        self.assertEqual([list(b) for b in self.gcode.blocks], before)

    def test_footer_gets_m5(self):
        self.gcode.blocks[-1] = block("Footer", ["G0 Z10", "M2"])
        self.assertEqual(self.execute(BlockCount=1)[-1][2], ["M2", "M5"])

    def test_requires_laser_cutter(self):
        CNC.lasercutter = False
        with mock.patch.object(LaserCut.messagebox, "showerror") as err:
            self.assertEqual(self.execute()[1], ("sq", True, SQUARE))
        err.assert_called_once()

    def test_header_footer_without_commands_left(self):
        self.gcode.blocks[0] = block("Header", ["M3 S1000"])
        self.gcode.blocks[-1] = block("Footer", ["G0 Z10"])
        blocks = self.execute(BlockCount=1)
        self.assertEqual(blocks[0][2], ["M3 S0"])
        self.assertEqual(blocks[-1][2], ["M5"])

    # Bug: the block is prepared in place without undo information, undo
    # deletes the backup copy and leaves the laser block
    @unittest.expectedFailure
    def test_undo_restores_original(self):
        before = [(b.name(), b.enable, list(b)) for b in self.gcode.blocks]
        self.execute(BlockCount=1)
        while self.gcode.canUndo():
            self.gcode.undo()
        self.assertEqual(
            [(b.name(), b.enable, list(b)) for b in self.gcode.blocks],
            before)


if __name__ == "__main__":
    unittest.main()
