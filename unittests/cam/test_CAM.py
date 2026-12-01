"""Basic headless CAM tests for bcam + document apply_* (no Tk / serial)."""
import unittest

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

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

from GCode import Block, GCode
from bmath import Vector
from bpath import Path, Segment
from camProfile import apply_profile
from cut import apply_cut
from drill import apply_drill
from inkscape import apply_inkscape
from pocket import apply_pocket


def rect_block(name="rect", width=20.0, height=10.0):
    block = Block(name)
    block.extend(
        [
            "G0 X0 Y0",
            f"G1 X{width:g} Y0",
            f"G1 X{width:g} Y{height:g}",
            f"G1 X0 Y{height:g}",
            "G1 X0 Y0",
        ]
    )
    return block


def square_path(size=10.0, name="sq"):
    path = Path(name)
    pts = [
        Vector(0.0, 0.0),
        Vector(size, 0.0),
        Vector(size, size),
        Vector(0.0, size),
        Vector(0.0, 0.0),
    ]
    for start, end in zip(pts, pts[1:]):
        path.append(Segment(Segment.LINE, start, end))
    return path


class TestPathOffset(unittest.TestCase):
    def test_offset_clean_insets_closed_square(self):
        path = square_path(10.0)
        self.assertTrue(path.isClosed())
        self.assertAlmostEqual(path.length(), 40.0)

        result = path.offsetClean(-1.0)
        self.assertEqual(len(result), 1)
        inset = result[0]
        self.assertTrue(inset.isClosed())
        # 8x8 square perimeter
        self.assertAlmostEqual(inset.length(), 32.0, places=5)


class TestOffsetIssue903(unittest.TestCase):
    """Profiling twice used to drop or duplicate segments (issue #903)."""

    def test_overcut_corners_survive_second_profile(self):
        # vertex-on-edge crossings must be marked by intersectSelf()
        rect = square_path(10.0)
        rect.directionSet(1)
        inner = rect.offsetClean(-1.0, overcut=True)[0]
        inner.directionSet(-1)
        result = inner.offsetClean(1.0)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        # 4 edges of 10 - 2*sqrt(2) plus 4 half circles of radius 1
        expected = 4 * (10.0 - 2 * 2**0.5) + 4 * 3.141592653589793
        self.assertAlmostEqual(result[0].length(), expected, places=4)

    def test_tiny_arc_does_not_become_full_circle(self):
        # shape from the issue: line meets arc at a slight angle, which
        # leaves tiny segments for removeZeroLength() to clean up
        V = Vector
        path = Path("shape")
        path.append(Segment(Segment.LINE, V(5.257, 8.5573), V(7.2021, -13.2064)))
        path.append(Segment(Segment.LINE, V(7.2021, -13.2064), V(-8.4555, 0.1244)))
        path.append(Segment(Segment.CW, V(-8.4555, 0.1244), V(-4.7178, 9.2661),
                            V(-5.0862, 4.0818)))
        path.append(Segment(Segment.LINE, V(-4.7178, 9.2661), V(-2.7228, 9.1244)))
        path.append(Segment(Segment.CCW, V(-2.7228, 9.1244), V(1.2671, 8.8409),
                            V(-0.7278, 8.9826)))
        path.append(Segment(Segment.LINE, V(1.2671, 8.8409), V(5.257, 8.5573)))
        perimeter = path.length()
        path.directionSet(-1)
        result = path.offsetClean(1.0)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        # outward offset of a closed shape adds exactly 2*pi*offset
        self.assertAlmostEqual(result[0].length(),
                               perimeter + 2 * 3.141592653589793, places=3)


class TestGCodeCAM(unittest.TestCase):
    def setUp(self):
        self.gcode = GCode()
        self.gcode.blocks = [rect_block()]

    def test_profile_inside_offset(self):
        blocks = [0]
        apply_profile(self.gcode, blocks, offset=-1.5)

        self.assertEqual(blocks, [1])
        self.assertFalse(self.gcode.blocks[0].enable)
        self.assertTrue(self.gcode.blocks[1].enable)
        self.assertIn("in", self.gcode.blocks[1].name())

        paths = self.gcode.toPath(1)
        self.assertEqual(len(paths), 1)
        # 20x10 inset by 1.5 → 17x7 → perimeter 48
        self.assertAlmostEqual(paths[0].length(), 48.0, places=5)

    def test_pocket_generates_longer_toolpath(self):
        blocks = [0]
        apply_pocket(self.gcode, blocks, diameter=3.0, stepover=0.4)

        self.assertEqual(len(blocks), 1)
        pocket = self.gcode.blocks[blocks[0]]
        self.assertTrue(pocket.enable)
        self.assertTrue(pocket.operationTest("pocket"))

        paths = self.gcode.toPath(blocks[0])
        total = sum(p.length() for p in paths)
        # Nested offsets should exceed the original 60-unit outline
        self.assertGreater(total, 60.0)
        self.assertGreater(len(pocket), len(self.gcode.blocks[0]))

    def test_drill_center(self):
        err = apply_drill(self.gcode, [0], depth=-2.0, center=True)
        self.assertIsNone(err)

        block = self.gcode.blocks[0]
        self.assertIn("drill", block.name())
        lines = [line.lower() for line in block]
        self.assertTrue(any("x10" in line and "y5" in line for line in lines))
        self.assertTrue(any("z-2" in line for line in lines))
        self.assertTrue(any(line.startswith("g0 z") for line in lines))

    def test_cut_multiple_depth_passes(self):
        err = apply_cut(self.gcode, [0], depth=-2.0, stepz=1.0)
        self.assertIsNone(err)

        block = self.gcode.blocks[0]
        self.assertIn("cut:-2", block.name())
        text = "\n".join(block)
        self.assertIn("(pass -1.000000)", text)
        self.assertIn("(pass -2.000000)", text)
        self.assertGreaterEqual(text.lower().count("z-1"), 1)
        self.assertGreaterEqual(text.lower().count("z-2"), 1)


class TestInkscapeCleanup(unittest.TestCase):
    """Raise/plunge cleanup for Z=0 plotting and classic Z<0 cuts (PR #1506)."""

    def _lines(self, gcode):
        return list(gcode.lines())

    def test_comments_noop_raise_plunge_at_z0(self):
        gcode = GCode()
        header = Block("Header")
        header.extend(["M3 S1000", "G0 Z10"])
        a = Block("a")
        a.extend(["G0 X0 Y0 Z5", "G1 Z0", "G1 X10 Y0", "G0 Z5"])
        # Next segment starts at same XY — raise/plunge is pointless.
        b = Block("b")
        b.extend(["G0 Z5", "G0 X10 Y0", "G0 Z0", "G1 X20 Y0", "G0 Z5"])
        gcode.blocks = [header, a, b]

        apply_inkscape(gcode, None)
        out = self._lines(gcode)

        self.assertIn("M3 S1000", out)
        self.assertIn("G0 Z10", out)
        self.assertIn("G1 X10 Y0", out)
        self.assertIn("(G0 Z5)", out)
        self.assertIn("(G0 X10 Y0)", out)
        self.assertIn("(G0 Z0)", out)
        self.assertIn("G1 X20 Y0", out)

    def test_keeps_safe_z_travel_between_distant_segments(self):
        gcode = GCode()
        a = Block("a")
        a.extend(["G0 X0 Y0 Z5", "G1 Z0", "G1 X10 Y0", "G0 Z5"])
        b = Block("b")
        b.extend(["G0 Z5", "G0 X100 Y100", "G0 Z0", "G1 X110 Y100", "G0 Z5"])
        gcode.blocks = [a, b]

        apply_inkscape(gcode, None)
        out = self._lines(gcode)

        self.assertIn("G0 Z5", out)
        self.assertIn("G0 X100 Y100", out)
        self.assertIn("G0 Z0", out)
        self.assertNotIn("(G0 X100 Y100)", out)

    def test_classic_negative_z_raise_plunge(self):
        gcode = GCode()
        block = Block("cut")
        block.extend(
            [
                "G0 X0 Y0 Z5",
                "G1 Z-1",
                "G1 X10 Y0",
                "G0 Z5",
                "G0 Z5",
                "G0 X10 Y0",
                "G0 Z-1",
                "G1 X20 Y0",
                "G0 Z5",
            ]
        )
        gcode.blocks = [block]

        apply_inkscape(gcode, None)
        out = self._lines(gcode)

        self.assertIn("(G0 Z5)", out)
        self.assertIn("(G0 X10 Y0)", out)
        self.assertIn("(G0 Z-1)", out)
        self.assertIn("G1 X20 Y0", out)


if __name__ == "__main__":
    unittest.main()
