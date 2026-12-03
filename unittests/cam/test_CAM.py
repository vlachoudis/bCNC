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

from CNC import CNC
from GCode import Block, GCode
from bmath import Vector
from bpath import Path, Segment
from plugins.camProfile import apply_profile
from plugins.cut import apply_cut
from plugins.drill import apply_drill
from plugins import driller
from plugins.driller import anchor_holes
from plugins.inkscape import apply_inkscape
from plugins.pocket import apply_pocket
import bcam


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


class TestProfileIssue1982(unittest.TestCase):
    """Profile added extra loops or left the toolpath open (issue #1982).

    Shapes are taken from the files attached to the issue. Every point of
    a correct profile lies exactly one tool radius from the original shape.
    """

    # cut_test2.dxf, profiled with 2 mm tool
    CUT_TEST2 = [
        ("L", (-31, 13.9), (-25.196152, 13.9)),
        ("CW", (-25.196152, 13.9), (-23.55074, 12.949979),
         (-25.1962, 12.00000068)),
        ("CCW", (-23.55074, 12.949979), (-15.9, 15),
         (-20.00001923, 14.99998868)),
        ("L", (-15.9, 15), (-15.9, 16)),
        ("CW", (-15.9, 16), (-14, 17.9), (-14, 16)),
        ("L", (-14, 17.9), (14, 17.9)),
        ("CW", (14, 17.9), (15.9, 16), (14, 16)),
        ("L", (15.9, 16), (15.9, 15)),
        ("CCW", (15.9, 15), (23.550704, 12.95), (19.99999993, 15)),
        ("CW", (23.550704, 12.95), (25.196152, 13.900005),
         (25.19610046, 12.00009974)),
        ("L", (25.196152, 13.900005), (31, 13.9)),
        ("CW", (31, 13.9), (32.9, 12), (31, 12)),
        ("L", (32.9, 12), (32.9, -12)),
        ("CW", (32.9, -12), (31, -13.9), (31, -12)),
        ("L", (31, -13.9), (25.196152, -13.9)),
        ("CW", (25.196152, -13.9), (23.550653, -12.950029),
         (25.1962, -11.99979998)),
        ("CCW", (23.550653, -12.950029), (15.9, -15),
         (19.99997261, -15.00001537)),
        ("L", (15.9, -15), (15.9, -16)),
        ("CW", (15.9, -16), (14, -17.9), (14, -16)),
        ("L", (14, -17.9), (-14, -17.9)),
        ("CW", (-14, -17.9), (-15.9, -16), (-14, -16)),
        ("L", (-15.9, -16), (-15.9, -15)),
        ("CCW", (-15.9, -15), (-23.550704, -12.95), (-19.99999993, -15)),
        ("CW", (-23.550704, -12.95), (-25.196152, -13.900041),
         (-25.19619942, -12.00000034)),
        ("L", (-25.196152, -13.900041), (-31, -13.9)),
        ("CW", (-31, -13.9), (-32.9, -12), (-31, -12)),
        ("L", (-32.9, -12), (-32.9, 12)),
        ("CW", (-32.9, 12), (-31, 13.9), (-31, 12)),
    ]

    # cut_test_BIT_0.20_OUT.dxf, profiled outside with 0.2 mm tool
    CUT_TEST_ROUNDED = [
        (0, 0.5), (0.3, 0.5), (0.3, 0.6), (0.31903, 0.695671),
        (0.373223, 0.776777), (0.454329, 0.83097), (0.55, 0.85),
        (1.45, 0.85), (1.545671, 0.83097), (1.626777, 0.776777),
        (1.68097, 0.695671), (1.7, 0.6), (1.7, 0.5), (2, 0.5), (2, 0),
        (0, 0), (0, 0.5),
    ]

    # cut_test3.ngc, profiled outside with 0.2 mm tool
    CUT_TEST3 = [
        (0, 0.5), (0.3, 0.5), (0.3, 0.6), (1.7, 0.6), (1.7, 0.5),
        (2, 0.5), (2, 0), (0, 0), (0, 0.5),
    ]

    # REST MACHINING_4.ngc, profiled outside with 2 mm tool
    REST_MACHINING = [
        (-10, -20), (-10, 0), (-1, 0), (0, 0), (0, 1), (0, 20),
        (10, 20), (10, -20), (-10, -20),
    ]

    @staticmethod
    def segments_path(segs):
        types = {"L": Segment.LINE, "CW": Segment.CW, "CCW": Segment.CCW}
        path = Path("shape")
        for seg in segs:
            t, a, b = seg[:3]
            c = Vector(*seg[3]) if len(seg) > 3 else None
            path.append(Segment(types[t], Vector(*a), Vector(*b), c))
        return path

    @staticmethod
    def polyline_path(pts):
        path = Path("shape")
        for a, b in zip(pts, pts[1:]):
            path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
        return path

    def check_profile(self, make_path, diameter, outside):
        r = diameter / 2.0
        orig = make_path()
        path = make_path()
        path.directionSet(-1 if outside else 1)
        result = bcam.profile_paths(path, r if outside else -r, False, "p")
        self.assertEqual(len(result), 1)
        profile = result[0]
        self.assertTrue(profile.isClosed())
        length = profile.length()
        steps = max(200, int(length / (r / 4)))
        tol = r * 0.02 + 1e-3
        for k in range(steps):
            P = profile.distPoint(length * k / steps)
            self.assertAlmostEqual(orig.distance(P), r, delta=tol,
                                   msg=f"point {P} at {k}/{steps}")

    def test_cut_test2_inside(self):
        self.check_profile(
            lambda: self.segments_path(self.CUT_TEST2), 2.0, False)

    def test_cut_test2_outside(self):
        self.check_profile(
            lambda: self.segments_path(self.CUT_TEST2), 2.0, True)

    def test_small_tool_rounded_notch_outside(self):
        self.check_profile(
            lambda: self.polyline_path(self.CUT_TEST_ROUNDED), 0.2, True)

    def test_small_tool_square_notch_outside(self):
        self.check_profile(
            lambda: self.polyline_path(self.CUT_TEST3), 0.2, True)

    def test_short_collinear_segment_outside(self):
        self.check_profile(
            lambda: self.polyline_path(self.REST_MACHINING), 2.0, True)


class TestDrillerAnchorIssue1301(unittest.TestCase):
    """Driller "Use anchor" put a hole at the origin, drilled the first
    point twice and could miss the last one (issue #1301)."""

    def holes(self, lines):
        gcode = GCode()
        block = Block("polyline")
        block.extend(lines)
        gcode.blocks = [block]
        segments = gcode.extractSegments([0])[0]
        return [(round(x, 4), round(y, 4)) for x, y, z in
                anchor_holes(segments)]

    def test_open_polyline(self):
        # block as created by DXF import in the issue
        holes = self.holes([
            "g0 z3", "g0 x25 y-35", "g0 z0",
            "g1 x35 y-25 z0 f1000", "g1 x30 y-40", "g1 x35 y-35",
            "g0 z3",
        ])
        self.assertEqual(holes, [(25, -35), (35, -25), (30, -40),
                                 (35, -35)])

    def test_axis_aligned_and_no_retract(self):
        # last point must be drilled even without final retract
        holes = self.holes([
            "g0 x0 y0", "g1 z-1", "g1 x10", "g1 y10", "g1 x0", "g1 y0",
        ])
        self.assertEqual(holes, [(0, 0), (10, 0), (10, 10), (0, 10)])


class TestDrillerPeck(unittest.TestCase):
    """Driller pecks went below the target depth by the Z of the hole,
    twice as deep for Excellon holes."""

    class Driller(driller.Tool):
        def __init__(self, **values):
            self.values = values
            self.useCustom = False

        def __getitem__(self, name):
            return self.values.get(name, "")

        def fromMm(self, name, default=0.0):
            return float(self.values.get(name, default))

    def depths(self, peck, hole_z):
        tool = self.Driller(TargetDepth=-3.0, Peck=peck, Dwell=0.0)
        block, count = tool.create_block([[(10.0, 5.0, hole_z)]], "holes")
        self.assertEqual(count, 1)
        return [float(line.split("z")[1].split()[0]) for line in block
                if line.startswith("g1 z")]

    def test_peck_to_target(self):
        old = CNC.vars["surface"]
        self.addCleanup(CNC.vars.__setitem__, "surface", old)
        CNC.vars["surface"] = 0.0
        # hole Z 0 (flat path), -2 (cut path), -3 (Excellon: target depth)
        for hole_z in (0.0, -2.0, -3.0):
            self.assertEqual(self.depths(1.0, hole_z), [-1.0, -2.0, -3.0])
        self.assertEqual(self.depths(0.0, -3.0), [-3.0])  # no pecking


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

    def test_drill_bad_spacing(self):
        # Distance 0 or negative looped forever (#1406, #1411): drill at the
        # path start instead, like an empty distance
        for distance in (0.0, -5.0):
            block = rect_block()
            block.insert(1, "G1 Z-1")  # plunge = path start to drill
            self.gcode.blocks = [block]
            err = apply_drill(self.gcode, [0], depth=-2.0, distance=distance,
                              center=False)
            self.assertIsNone(err)
            lines = [line.lower() for line in self.gcode.blocks[0]]
            self.assertEqual(sum("z-2" in line for line in lines), 1)

        err = apply_drill(self.gcode, [0], depth=-2.0, number=-3,
                          center=False)
        self.assertIn("Invalid number", err)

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

    def test_cut_island_contour_compensated(self):
        # 10x6 island contour cut with 2 mm tool must run 1 mm around it
        old = CNC.vars["diameter"]
        self.addCleanup(CNC.vars.__setitem__, "diameter", old)
        CNC.vars["diameter"] = 2.0
        island = Block("isl [island]")
        island.extend(["G0 X5 Y2", "G1 X15 Y2", "G1 X15 Y8", "G1 X5 Y8",
                       "G1 X5 Y2"])
        self.gcode.blocks.append(island)
        err = apply_cut(self.gcode, [0, 1], depth=-2.0, stepz=2.0,
                        islandsLeave=True, islandsCut=True,
                        islandsCompensate=True)
        self.assertIsNone(err)
        paths = self.gcode.toPath(1)
        self.assertEqual(len(paths), 1)
        # 10x6 rectangle offset by 1: 32 + 2*pi
        self.assertAlmostEqual(paths[0].length(), 32 + 2 * 3.14159265, places=3)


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
