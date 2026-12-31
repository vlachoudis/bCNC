"""Headless tests for the Direction plugin (CW/CCW, climb/conventional),
Reverse and Close path."""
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

from GCode import Block, GCode  # noqa: E402
import plugins.direction as direction  # noqa: E402
from plugins.closepath import apply_close  # noqa: E402
from plugins.direction import apply_direction  # noqa: E402
from plugins.reverse import apply_reverse  # noqa: E402

CW, CCW, CONVENTIONAL, CLIMB = 1, -1, 2, -2
SQUARE_CCW = ["G0 X0 Y0", "G1 X10 Y0", "G1 X10 Y10", "G1 X0 Y10", "G1 X0 Y0"]
SQUARE_CW = ["G0 X0 Y0", "G1 X0 Y10", "G1 X10 Y10", "G1 X10 Y0", "G1 X0 Y0"]
CIRCLE_CW = ["G0 X10 Y0", "G2 X10 Y0 I-10 J0"]
OPEN_CCW = ["G0 X0 Y0", "G1 X10 Y0", "G1 X10 Y10"]  # an L turning left


def block(name, lines):
    b = Block(name)
    b.extend(lines)
    return b


def ends(path):
    return [tuple(round(v, 6) for v in s.B) for s in path]


class TestApplyDirection(unittest.TestCase):
    def setUp(self):
        self.gcode = GCode()

    def apply(self, blocks, opdir, items=None):
        self.gcode.blocks = [block(name, lines) for name, lines in blocks]
        if items is None:
            items = list(range(len(blocks)))
        return apply_direction(self.gcode, items, opdir)

    def path(self, bid=0):
        paths = self.gcode.toPath(bid)
        self.assertEqual(len(paths), 1)
        return paths[0]

    def test_closed_paths(self):
        for lines in (SQUARE_CCW, SQUARE_CW, CIRCLE_CW):
            for opdir, tag in ((CW, "cw"), (CCW, "ccw")):
                with self.subTest(lines=lines[1], opdir=opdir):
                    self.assertIsNone(self.apply([("p", lines)], opdir))
                    self.assertEqual(self.path().direction(), opdir)
                    self.assertEqual(self.gcode.blocks[0].name(),
                                     f"p [{tag}]")

    def test_reversal_keeps_shape(self):
        self.apply([("p", SQUARE_CCW)], CW)
        self.assertEqual(ends(self.path()),
                         [(0, 10), (10, 10), (10, 0), (0, 0)])
        self.apply([("p", SQUARE_CCW)], CCW)  # already CCW: untouched
        self.assertEqual(ends(self.path()),
                         [(10, 0), (10, 10), (0, 10), (0, 0)])
        self.apply([("c", CIRCLE_CW)], CCW)
        arcs = [line.split()[:5] for line in self.gcode.blocks[0]
                if line.startswith(("g2", "g3"))]
        self.assertEqual(arcs, [["g3", "x-10", "y0", "i-10", "j0"],
                                ["g3", "x10", "y0", "i10", "j0"]])

    def test_open_path(self):
        # an open path winds as if closed by a straight line
        self.apply([("l", OPEN_CCW)], CW)
        self.assertEqual(self.path()._direction(), CW)
        self.assertEqual(self.path()[0].A, (10, 10))
        self.assertEqual(ends(self.path()), [(10, 0), (0, 0)])

    def test_straight_line_has_no_direction(self):
        msg = self.apply([("l", ["G0 X0 Y0", "G1 X10 Y0"])], CW)
        self.assertEqual(msg, "Error determining direction of path!")
        self.assertEqual(self.path()[0].A, (0, 0))

    def test_climb_conventional(self):
        # inside: conventional = CW, climb = CCW; outside the opposite
        for tag, opdir, ops, winding in (
            ("in", CONVENTIONAL, "conventional,cw", CW),
            ("pocket", CONVENTIONAL, "conventional,cw", CW),
            ("out", CONVENTIONAL, "conventional,ccw", CCW),
            ("in", CLIMB, "climb,ccw", CCW),
            ("out", CLIMB, "climb,cw", CW),
        ):
            with self.subTest(tag=tag, opdir=opdir):
                self.assertIsNone(self.apply([(f"p [{tag}]", SQUARE_CCW)],
                                             opdir))
                self.assertEqual(self.gcode.blocks[0].name(),
                                 f"p [{tag},{ops}]")
                self.assertEqual(self.path().direction(), winding)

    def test_mixed_selection(self):
        # untagged (or in+out) blocks are skipped for climb, with a warning
        msg = self.apply([("Header", ["G90"]), ("a", SQUARE_CCW),
                          ("b [in,out]", SQUARE_CCW), ("c [out]", SQUARE_CCW)],
                         CLIMB)
        self.assertIn("Conventional/Climb", msg)
        self.assertEqual(list(self.gcode.blocks[0]), ["G90"])
        for bid, name in ((1, "a"), (2, "b [in,out]")):
            self.assertEqual(self.gcode.blocks[bid].name(), name)
            self.assertEqual(list(self.gcode.blocks[bid]), SQUARE_CCW)
        self.assertEqual(self.path(3).direction(), CW)

    def test_single_undo(self):
        self.apply([("a", SQUARE_CCW), ("b", SQUARE_CW)], CW)
        self.gcode.undo()
        self.assertEqual([(b.name(), list(b)) for b in self.gcode.blocks],
                         [("a", SQUARE_CCW), ("b", SQUARE_CW)])

    def test_block_with_two_paths(self):
        second = ["G0 X20 Y0", "G1 X30 Y0", "G1 X30 Y10", "G1 X20 Y0"]
        self.apply([("two", SQUARE_CCW + second)], CW)
        self.assertEqual(self.gcode.blocks[0].name(), "two [cw]")
        paths = self.gcode.toPath(0)
        self.assertEqual(len(paths), 2)
        self.assertEqual([p.direction() for p in paths], [CW, CW])


class TestApplyReverse(unittest.TestCase):
    def test_shapes_stay_apart(self):
        gcode = GCode()
        source = SQUARE_CCW + ["G0 X20 Y0", "G1 X30 Y0", "G1 X30 Y10"]
        gcode.blocks = [block("two [ccw]", source)]
        apply_reverse(gcode, [0])
        self.assertEqual(gcode.blocks[0].name(), "two [reverse,cw]")
        square, corner = gcode.toPath(0)
        self.assertEqual(square[0].A, (0, 0))
        self.assertEqual(ends(square), [(0, 10), (10, 10), (10, 0), (0, 0)])
        self.assertEqual(corner[0].A, (30, 10))
        self.assertEqual(ends(corner), [(30, 0), (20, 0)])
        gcode.undo()
        self.assertEqual(list(gcode.blocks[0]), source)

    def test_tool_changes_kept(self):
        for apply, *args in ((apply_reverse,), (apply_direction, CW)):
            with self.subTest(apply=apply.__name__):
                gcode = GCode()
                gcode.blocks = [block("two", [
                    "T1 M6", *SQUARE_CCW, "T2 M6", *CIRCLE_CW])]
                apply(gcode, [0], *args)
                self.assertEqual([p.toolChange for p in gcode.toPath(0)],
                                 [("T1 M6",), ("T2 M6",)])


class TestApplyClose(unittest.TestCase):
    def test_close(self):
        gcode = GCode()
        source = ["T1 M6", *OPEN_CCW, "T2 M6", *SQUARE_CW]
        gcode.blocks = [block("two", source)]
        apply_close(gcode, [0])
        self.assertEqual(gcode.blocks[0].name(), "two [closed]")
        corner, square = gcode.toPath(0)
        self.assertEqual(ends(corner), [(10, 0), (10, 10), (0, 0)])
        self.assertEqual(ends(square), [(0, 10), (10, 10), (10, 0), (0, 0)])
        self.assertEqual((corner.toolChange, square.toolChange),
                         (("T1 M6",), ("T2 M6",)))
        gcode.undo()
        self.assertEqual(list(gcode.blocks[0]), source)


class TestTool(unittest.TestCase):
    def cmdline(self, *args):
        tool = direction.Tool.__new__(direction.Tool)
        with mock.patch.object(direction, "run_on_selection") as run, \
                mock.patch.object(direction.messagebox, "showerror") as err:
            ret = tool.cmdline(SimpleNamespace(), ["DIRECTION", *args])
        if run.called:
            return run.call_args[0][2]
        self.assertEqual(ret, "break")
        err.assert_called_once()
        return None

    def test_cmdline(self):
        for word, opdir in (("climb", CLIMB), ("CL", CLIMB),
                            ("conv", CONVENTIONAL), ("cw", CW), ("ccw", CCW),
                            ("c", None), ("up", None)):
            with self.subTest(word=word):
                self.assertEqual(self.cmdline(word), opdir)
        self.assertIsNone(self.cmdline())

    def test_execute_sets_ccw(self):
        with mock.patch.object(direction, "run_on_selection") as run:
            direction.Tool.__new__(direction.Tool).execute("app")
        run.assert_called_once_with("app", apply_direction, CCW)


if __name__ == "__main__":
    unittest.main()
