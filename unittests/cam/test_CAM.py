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
from plugins.inkscape import apply_inkscape
from plugins.pocket import apply_pocket
from plugins.tabs import apply_tabs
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


class TestDrillModes(unittest.TestCase):
    """Where CAM > Drill puts the holes (it took over the Driller plugin:
    vertices was its "Use anchor", spacing centered its spacing)."""

    def setUp(self):
        old = CNC.vars["surface"], CNC.vars["thickness"]
        self.addCleanup(self.restore, old)
        CNC.vars["surface"], CNC.vars["thickness"] = 0.0, 5.0

    @staticmethod
    def restore(old):
        CNC.vars["surface"], CNC.vars["thickness"] = old

    def holes(self, lines, **kwargs):
        gcode = GCode()
        block = Block("path")
        block.extend(lines)
        gcode.blocks = [block]
        err = apply_drill(gcode, [0], depth=-3.0, inplace=True, **kwargs)
        self.assertIsNone(err)
        lines = list(gcode.blocks[0])
        self.lines = lines
        return [tuple(round(float(w[1:]), 4) for w in lines[i - 1].split()[1:])
                for i, line in enumerate(lines) if line.startswith("g1 z")]

    OPEN = ["g0 x0 y0", "g1 z-1", "g1 x10", "g1 x10 y5"]  # length 15
    SQUARE = ["g0 x0 y0", "g1 z-1", "g1 x10", "g1 y10", "g1 x0",
              "g1 y0"]  # closed, length 40

    def test_center_start_vertices(self):
        self.assertEqual(self.holes(self.SQUARE), [(5, 5)])
        self.assertEqual(self.holes(self.SQUARE, mode="start"), [(0, 0)])
        # an imported path (Gerber, DXF, SVG) enters by a rapid to the
        # surface
        self.assertEqual(self.holes([
            "g0 z3", "g0 x5 y5", "g0 z0", "(entered)", "g1 x10 y5 z0 f1000",
            "g1 x10 y10 z0", "g0 z3"], mode="start"), [(5, 5)])
        # a ramp from above the surface: where it starts, once
        self.assertEqual(self.holes([
            "g0 x0 y0", "g0 z1", "g1 x5 z-1", "g1 x0 z-2", "g1 x5",
            "g0 z3"], mode="start"), [(0, 0)])
        # a spindle start is not a hole, only the laser turned on is
        self.assertEqual(self.holes(["M3 S12000", "g0 x10 y10", "g1 z-1",
                                     "g1 x20"], mode="start"), [(10, 10)])
        self.assertEqual(self.holes(self.OPEN, mode="vertices"),
                         [(0, 0), (10, 0), (10, 5)])
        # closed: the start is not drilled again at the end (#1301)
        self.assertEqual(self.holes(self.SQUARE, mode="vertices"),
                         [(0, 0), (10, 0), (10, 10), (0, 10)])

    def test_vertices_dxf_polyline(self):
        # block as created by DXF import in #1301: no hole at the origin
        self.assertEqual(self.holes([
            "g0 z3", "g0 x25 y-35", "g0 z0",
            "g1 x35 y-25 z0 f1000", "g1 x30 y-40", "g1 x35 y-35",
            "g0 z3",
        ], mode="vertices"), [(25, -35), (35, -25), (30, -40), (35, -35)])

    def test_spacing(self):
        self.assertEqual(self.holes(self.OPEN, mode="spacing", distance=5),
                         [(0, 0), (5, 0), (10, 0), (10, 5)])
        self.assertEqual(self.holes(self.OPEN, mode="spacing", distance=4),
                         [(0, 0), (4, 0), (8, 0), (10, 2)])
        # the rest of 3 split on both ends
        self.assertEqual(
            self.holes(self.OPEN, mode="spacing centered", distance=4),
            [(1.5, 0), (5.5, 0), (9.5, 0), (10, 3.5)])
        # closed: the start once
        self.assertEqual(
            len(self.holes(self.SQUARE, mode="spacing", distance=10)), 4)

    def test_count(self):
        # open: from the start to the end
        self.assertEqual(self.holes(self.OPEN, mode="count", number=4),
                         [(0, 0), (5, 0), (10, 0), (10, 5)])
        self.assertEqual(self.holes(self.OPEN, mode="count", number=1),
                         [(0, 0)])
        # closed: the start once
        self.assertEqual(self.holes(self.SQUARE, mode="count", number=4),
                         [(0, 0), (10, 0), (10, 10), (0, 10)])

    def test_peck_to_target(self):
        # pecks from the surface, the last one to the target depth
        self.holes(self.SQUARE, peck=1.0)
        self.assertEqual([line for line in self.lines
                          if line.startswith("g1 z")],
                         ["g1 z-1 f500", "g1 z-2 f500", "g1 z-3 f500"])

    def test_errors(self):
        # Spacing 0 or negative looped forever (#1406, #1411)
        gcode = GCode()
        gcode.blocks = [rect_block()]
        for distance in (None, 0.0, -5.0):
            self.assertIn("Spacing", apply_drill(
                gcode, [0], depth=-2.0, mode="spacing", distance=distance))
        self.assertIn("Invalid number", apply_drill(
            gcode, [0], depth=-2.0, mode="count", number=-3))
        self.assertIn("above", apply_drill(gcode, [0], depth=1.0))
        # a negative peck went up forever, with a stock surface above 0 it
        # was even the only one accepted
        self.assertIn("peck", apply_drill(gcode, [0], depth=-2.0, peck=-1.0))
        # deeper than the stock: drilled, the plugin only warns
        self.assertIsNone(apply_drill(gcode, [0], depth=-6.0, inplace=True))
        CNC.vars["surface"] = 10.0
        self.assertIsNone(
            apply_drill(gcode, [0], depth=7.0, peck=1.0, inplace=True))
        self.assertEqual(sum(line.startswith("g1 z") for line in
                             gcode.blocks[0]), 3)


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
        err = apply_drill(self.gcode, [0], depth=-2.0, inplace=True)
        self.assertIsNone(err)

        block = self.gcode.blocks[0]
        self.assertIn("drill", block.name())
        lines = [line.lower() for line in block]
        self.assertTrue(any("x10" in line and "y5" in line for line in lines))
        self.assertTrue(any("z-2" in line for line in lines))
        self.assertTrue(any(line.startswith("g0 z") for line in lines))

    def test_cut_multiple_depth_passes(self):
        err = apply_cut(self.gcode, [0], depth=-2.0, stepz=1.0, inplace=True)
        self.assertIsNone(err)

        block = self.gcode.blocks[0]
        self.assertIn("cut:-2", block.name())
        text = "\n".join(block)
        self.assertIn("(pass -1.000000)", text)
        self.assertIn("(pass -2.000000)", text)
        self.assertGreaterEqual(text.lower().count("z-1"), 1)
        self.assertGreaterEqual(text.lower().count("z-2"), 1)

    def test_recut_keeps_all_paths(self):
        # #1016: a cut block of separate paths read back (to cut it again)
        # gave only the first path, the passes of the others were skipped
        def paths():
            return [[(tuple(s.A), tuple(s.B)) for s in p]
                    for p in self.gcode.toPath(0)]

        def lines():
            block = Block("lines")
            block.extend(["G0 X0 Y0", "G1 X10 Y0", "G0 X0 Y5", "G1 X10 Y5",
                          "G0 X0 Y10", "G1 X10 Y10", "G1 X10 Y12"])
            return block

        self.gcode.blocks[0] = lines()
        original = paths()
        self.assertEqual(len(original), 3)
        cases = {"flat": {}, "helical": {"helix": True},
                 "helical, no bottom": {"helix": True, "helixBottom": False},
                 "spring": {"springPass": True}}
        for name, args in cases.items():
            with self.subTest(name):
                self.gcode.blocks[0] = lines()
                apply_cut(self.gcode, [0], depth=-2.0, stepz=0.5,
                          inplace=True, **args)
                self.assertEqual(paths(), original)

    def test_cut_zigzag(self):
        # Flat cut of an open path: zigzag cuts it back and forth without
        # retracting, else every pass retracts and starts at the same end
        def passes(zigzag):
            block = Block("line")
            block.extend(["G0 X0 Y0", "G1 X10 Y0"])
            self.gcode.blocks[0] = block
            apply_cut(self.gcode, [0], depth=-3.0, stepz=1.0,
                      zigzag=zigzag, inplace=True)
            lines = [line.lower().replace(" ", "")
                     for line in self.gcode.blocks[0]]
            starts = [lines[i + 1] for i, line in enumerate(lines)
                      if line.startswith("(pass")]
            return starts, sum(line.startswith("g0z") for line in lines)

        starts, raises = passes(True)
        self.assertEqual(len(starts), 3)
        self.assertNotEqual(starts[0], starts[1])  # other end
        oneway, oneraises = passes(False)
        self.assertEqual(len(oneway), 3)
        self.assertGreater(oneraises, raises)

        # a closed path ends where it starts: no retract between passes
        def closed(zigzag):
            self.gcode.blocks[0] = rect_block("square", 10, 10)
            apply_cut(self.gcode, [0], depth=-3.0, stepz=1.0,
                      zigzag=zigzag, inplace=True)
            return list(self.gcode.blocks[0])
        self.assertEqual(closed(False), closed(True))

    def test_tabs_change_height(self):
        # a tab stays a tab, an island an island, only the height changes
        for name, z, thick, expected in (
                ("part [tab,island,minz:-1]", -2.0, None,
                 "part [tab,island,minz:-2]"),
                ("part [tab,island,minz:-1,thick:3]", None, 1.5,
                 "part [tab,island,thick:1.5]"),
                ("part [island]", -2.0, None, "part [island,minz:-2]")):
            with self.subTest(name=name):
                gcode = GCode()
                gcode.blocks = [rect_block(name)]
                apply_tabs(gcode, [0], 4, 0.0, 3.0, 3.0, z, thick=thick)
                self.assertEqual([b.name() for b in gcode.blocks], [expected])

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
                        islandsCompensate=True, inplace=True)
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
