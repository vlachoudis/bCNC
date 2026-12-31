"""Headless tests for the Cut plugin: depth passes, strategies, islands."""
import math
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
from GCode import (  # noqa: E402
    CUT_HERE, HELICAL_DONE, HELICAL_START, Block, GCode)
import plugins.cut as cut  # noqa: E402
from plugins.cut import apply_cut  # noqa: E402

SQUARE = ["G0 X0 Y0", "G1 X10 Y0", "G1 X10 Y10", "G1 X0 Y10", "G1 X0 Y0"]
RECT = ["G0 X0 Y0", "G1 X20 Y0", "G1 X20 Y10", "G1 X0 Y10", "G1 X0 Y0"]
# crosses the bottom edge of RECT between x5 and x15
ISLAND = ["G0 X5 Y-2", "G1 X15 Y-2", "G1 X15 Y2", "G1 X5 Y2", "G1 X5 Y-2"]
LINE = ["G0 X0 Y0", "G1 X10 Y0"]
STOCK = dict(surface=0.0, thickness=5.0, safe=3.0, diameter=2.0,
             stepz=1.0, cutfeed=1000.0, cutfeedz=500.0)


def block(name, lines):
    b = Block(name)
    b.extend(lines)
    return b


def passes(lines):
    """[(pass comment, [lines of that pass])]"""
    out = []
    for line in lines:
        if line.startswith("(pass"):
            out.append((line, []))
        elif out:
            out[-1][1].append(line)
    return out


def moves(lines):
    """(x, y, z) of the cutting moves"""
    out = []
    for line in lines:
        if line[:2] not in ("g1", "g2", "g3"):
            continue
        w = {t[0]: float(t[1:]) for t in line.split()[1:]}
        if "x" in w:
            out.append((w["x"], w["y"], w.get("z")))
    return out


class CutTestCase(unittest.TestCase):
    def setUp(self):
        old = {k: CNC.vars[k] for k in STOCK}
        self.addCleanup(CNC.vars.update, old)
        CNC.vars.update(STOCK)
        self.gcode = GCode()

    def cut(self, lines, **kwargs):
        self.gcode.blocks = [block("path", lines)]
        kwargs.setdefault("inplace", True)
        self.assertIsNone(apply_cut(self.gcode, [0], **kwargs))
        return list(self.gcode.blocks[0])


class TestCutHere(CutTestCase):
    def test_marks_kept(self):  # splitting after the cut is the same as before
        other = [line.replace("X0", "X50") for line in SQUARE]
        for kwargs in ({}, {"helix": True}, {"helix": True, "ramp": 1}):
            with self.subTest(**kwargs):
                kwargs.update(depth=-2.0, stepz=1.0)
                parts = [self.cut(lines, **kwargs)
                         for lines in (SQUARE, other)]
                # one before the first path, or after the last one: dropped
                lines = self.cut([CUT_HERE, *SQUARE, CUT_HERE, *other,
                                  CUT_HERE], **kwargs)
                self.assertEqual(lines, parts[0] + [CUT_HERE] + parts[1])


class TestFlatCut(CutTestCase):
    def test_passes_down_to_depth(self):
        # the last pass stops at the depth, not a whole step below it
        for stepz in (1.0, -1.0):  # the sign of the step is ignored
            lines = self.cut(SQUARE, depth=-2.5, stepz=stepz)
            self.assertEqual([p for p, _ in passes(lines)],
                             ["(pass -1.000000)", "(pass -2.000000)",
                              "(pass -2.500000)"])
            for name, body in passes(lines):
                z = float(name.split()[1].rstrip(")"))
                self.assertEqual({m[2] for m in moves(body)}, {z})
        self.assertEqual(self.gcode.blocks[0].name(), "path [cut:-2.5]")

    def test_stock_defaults(self):
        # no depth/step given: whole stock thickness by the stock step
        CNC.vars.update(thickness=3.0, stepz=1.5)
        lines = self.cut(SQUARE)
        self.assertEqual([p for p, _ in passes(lines)],
                         ["(pass -1.500000)", "(pass -3.000000)"])
        self.assertEqual(self.gcode.blocks[0].name(), "path [cut]")
        self.cut(SQUARE, helix=True)
        self.assertEqual(self.gcode.blocks[0].name(), "path [helicut]")

    def test_lower_surface_defaults_to_stock_bottom(self):
        lines = self.cut(SQUARE, surface=-3.0)
        self.assertEqual([p for p, _ in passes(lines)],
                         ["(pass -4.000000)", "(pass -5.000000)"])
        self.assertEqual(self.gcode.blocks[0].name(), "path [cut]")

    def test_cut_from_top(self):
        lines = self.cut(SQUARE, depth=-2.0, stepz=1.0, cutFromTop=True)
        self.assertEqual([p for p, _ in passes(lines)],
                         ["(pass 0.000000)", "(pass -1.000000)",
                          "(pass -2.000000)"])

    def test_closed_path_single_retract_and_exit(self):
        lines = self.cut(SQUARE, depth=-3.0, stepz=1.0)
        self.assertEqual(lines.count("g0 z3"), 2)  # before first, after last
        self.assertEqual(lines.count("(exiting)"), 1)
        self.assertEqual(lines[-1], "g0 z3")

    def test_exitpoint(self):
        # thread milling: leave the path to the center (1) or away from it
        for exitpoint, expected in ((1, "g1 x5 y5"), (-1, "g1 x-5 y-5"),
                                    (None, "g0 z3")):
            with self.subTest(exitpoint=exitpoint):
                lines = self.cut(SQUARE, depth=-1.0, stepz=1.0,
                                 exitpoint=exitpoint)
                exiting = lines.index("(exiting)")
                self.assertEqual(lines[exiting + 1], expected)

    def test_spring_pass_reverses_closed_path(self):
        lines = self.cut(SQUARE, depth=-2.0, stepz=1.0, springPass=True)
        (_, last), (spring, body) = passes(lines)[-2:]
        self.assertEqual(spring, "(pass -2.000000 spring)")
        self.assertEqual(moves(body), moves(last)[::-1][1:] + [(0, 0, -2)])
        self.assertEqual(lines.count("(exiting)"), 1)
        self.assertEqual(lines[-1], "g0 z3")

    def test_spring_pass_ignored_for_open_path(self):
        lines = self.cut(LINE, depth=-2.0, stepz=1.0, springPass=True)
        self.assertEqual([p for p, _ in passes(lines)],
                         ["(pass -1.000000)", "(pass -2.000000)"])

    def test_feed_override_is_restored(self):
        lines = self.cut(SQUARE, depth=-1.0, stepz=1.0, feed=123, feedz=45)
        self.assertIn("g1 z-1 f45", lines)
        self.assertIn("g1 x10 y0 z-1 f123", lines)
        self.assertEqual(self.gcode.cnc["cutfeed"], 1000.0)
        self.assertEqual(self.gcode.cnc["cutfeedz"], 500.0)

    def test_out_of_stock_errors(self):
        self.gcode.blocks = [block("path", SQUARE)]
        self.assertIn("higher than stock surface",
                      apply_cut(self.gcode, [0], surface=1.0))
        for depth in (-6.0, 1.0):  # below the stock, above its surface
            self.assertIn("outside stock surface",
                          apply_cut(self.gcode, [0], depth=depth))
        self.assertEqual(list(self.gcode.blocks[0]), SQUARE)

    def test_tool_change_kept(self):
        for line in (";T3 M6 (flat 3mm)", "T3 M6"):
            for inplace in (True, False):
                self.gcode.blocks = [block("path", [line] + SQUARE)]
                apply_cut(self.gcode, [0], depth=-2.0, inplace=inplace)
                lines = self.gcode.blocks[-1]
                self.assertEqual(lines[0], line)
                self.assertEqual(sum("M6" in x for x in lines), 1)
                self.assertEqual(len(passes(lines)), 2)
        self.assertNotIn("M6", "".join(self.cut(SQUARE, depth=-1.0)))

    def test_tool_change_of_each_shape_kept(self):
        for separator in ([], [CUT_HERE]):
            for inplace in (True, False):
                self.gcode.blocks = [block("path", [
                    "T1 M6", *SQUARE, *LINE, *separator,
                    ";T2 M6 (z1 bit)", "T2 M6", *ISLAND])]
                apply_cut(self.gcode, [0], depth=-2.0, inplace=inplace)
                lines = self.gcode.blocks[-1]
                self.assertEqual(
                    [x if "M6" in x else "cut" for x in lines
                     if "M6" in x or x == "(exiting)"],
                    ["T1 M6", "cut", "cut", ";T2 M6 (z1 bit)", "T2 M6", "cut"])
                # changed above the stock
                self.assertEqual(
                    [x for x in lines[:lines.index("T2 M6")]
                     if x.startswith("g") and "z" in x][-1], "g0 z3")

    def test_compensated_island_keeps_tool_changes(self):
        self.gcode.blocks = [block("i [island]", [
            "T1 M6", *SQUARE, CUT_HERE, "T2 M6", *RECT])]
        apply_cut(self.gcode, [0], depth=-1.0, islandsLeave=True,
                  islandsCut=True, islandsCompensate=True, inplace=True)
        lines = self.gcode.blocks[0]
        self.assertEqual(lines[0], "T1 M6")
        self.assertEqual(lines[lines.index(CUT_HERE) + 1], "T2 M6")

    def test_commented_tool_change_keeps_outline(self):
        gcode = GCode()
        gcode.blocks = [block("a", [
            *SQUARE[:3], ";T2 M6", *SQUARE[3:], *RECT])]
        paths = gcode.toPath(0)
        self.assertEqual([p.isClosed() for p in paths], [True, True])
        self.assertEqual([p.toolChange for p in paths], [(), (";T2 M6",)])

    def test_feed_restored_on_error(self):
        self.gcode.blocks = [block("path", SQUARE)]
        apply_cut(self.gcode, [0], surface=1.0, feed=123)
        self.assertEqual(self.gcode.cnc["cutfeed"], 1000.0)

    def test_header_footer_skipped(self):
        self.gcode.blocks = [block("Header", ["G90"]), block("path", SQUARE),
                             block("Footer", ["M5"])]
        apply_cut(self.gcode, [0, 1, 2], depth=-1.0, inplace=True)
        self.assertEqual(list(self.gcode.blocks[0]), ["G90"])
        self.assertEqual(list(self.gcode.blocks[2]), ["M5"])
        self.assertEqual(len(passes(self.gcode.blocks[1])), 1)


class TestHelicalCut(CutTestCase):
    def test_helix_closed_with_bottom(self):
        lines = self.cut(SQUARE, depth=-2.0, stepz=1.0, helix=True)
        self.assertEqual(self.gcode.blocks[0].name(), "path [helicut:-2]")
        p = passes(lines)
        self.assertEqual([name for name, _ in p],
                         ["(pass 0.000000 to -1.000000)",
                          "(pass -1.000000 to -2.000000)",
                          "(pass -2.000000 bottom)"])
        # descends linearly along the whole loop
        self.assertEqual([m[2] for m in moves(p[0][1])],
                         [-0.25, -0.5, -0.75, -1.0])
        self.assertEqual({m[2] for m in moves(p[2][1])}, {-2.0})
        self.assertEqual(lines.count("(exiting)"), 1)

    def test_helix_without_bottom(self):
        lines = self.cut(SQUARE, depth=-2.0, stepz=1.0, helix=True,
                         helixBottom=False)
        p = passes(lines)
        self.assertEqual(len(p), 2)
        self.assertEqual([m[2] for m in moves(p[1][1])],
                         [-1.25, -1.5, -1.75, -2.0])
        self.assertEqual(lines[-2:], ["(exiting)", "g0 z3"])

    def test_helix_open_path_back_and_forth(self):
        lines = self.cut(LINE, depth=-1.0, stepz=1.0, helix=True)
        p = passes(lines)
        self.assertEqual([name for name, _ in p],
                         ["(pass 0.000000 to -0.500000)",
                          "(pass -0.500000 to -1.000000)",
                          "(pass -1.000000 bottom)"])
        self.assertEqual([moves(body) for _, body in p],
                         [[(10, 0, -0.5)], [(0, 0, -1.0)], [(10, 0, -1.0)]])

    def test_ramp(self):
        # a ramp of 20 mm: by its angle, or absolute when negative
        for ramp in (math.degrees(math.atan(1 / 20)), -20):
            with self.subTest(ramp=ramp):
                p = passes(self.cut(RECT, depth=-1.0, stepz=1.0, helix=True,
                                    ramp=ramp))
                self.assertEqual(moves(p[0][1]),
                                 [(20, 0, -1.0), (20, 10, -1.0),
                                  (0, 10, -1.0), (0, 0, -1.0)])
                # bottom pass only cleans the ramp, not the whole loop
                self.assertEqual(p[1][0], "(pass -1.000000 bottom)")
                bottom = moves(p[1][1])
                self.assertEqual(bottom[0], (20, 0, -1.0))
                self.assertLess(len(bottom), 4)

    def test_ramp_angle(self):  # both ways of an open path have it too
        path = ["G0 X0 Y0", *(f"G1 X{x} Y0" for x in range(1, 41))]
        lines = self.cut(path, depth=-2.0, stepz=2.0, helix=True, ramp=5)
        ends = [(0, 0, 0.0), *moves(lines)]
        slopes = {round(math.degrees(math.atan2(a[2] - b[2], abs(b[0] - a[0]))))
                  for a, b in zip(ends, ends[1:]) if a[2] - b[2] > 0.08}
        self.assertEqual(slopes, {5})

    def test_ramp_shorter_than_segment(self):
        p = passes(self.cut(SQUARE, depth=-1.0, stepz=1.0, helix=True,
                            ramp=-5))
        self.assertEqual([m[2] for m in moves(p[0][1])], [-1.0] * 4)

    def test_spring_pass_replaces_bottom(self):
        lines = self.cut(SQUARE, depth=-1.0, stepz=1.0, helix=True,
                         springPass=True)
        self.assertEqual([name for name, _ in passes(lines)],
                         ["(pass 0.000000 to -1.000000)",
                          "(pass -1.000000 spring)"])


class TestHelicalEntry(CutTestCase):
    CIRCLE = ["G3 X-2 Y0 I-2 J0", "G3 X2 Y0 I2 J0"]
    ZIGZAG = ["G1 X12 Y0", "G1 X2 Y0"]
    REST = ["G1 X30 Y0", "G1 X30 Y9"]

    def path(self, entry):
        return ["G0 X2 Y0", HELICAL_START, *entry, HELICAL_DONE, *self.REST]

    def test_repeated_down_then_flat(self):
        for entry, lap in ((self.CIRCLE, 4 * math.pi), (self.ZIGZAG, 20)):
            results = []
            for kwargs in ({}, {"helix": True}, {"helix": True, "ramp": 1}):
                lines = self.cut(self.path(entry), depth=-2.0, stepz=1.0,
                                 entryAngle=3, **kwargs)
                results.append(lines)
            self.assertEqual(results[0], results[1])  # with any strategy
            self.assertEqual(results[0], results[2])
            laps = math.ceil(1 / math.tan(math.radians(3)) / lap)
            for i, (_name, body) in enumerate(passes(lines)):
                m = moves(body)
                self.assertEqual(len(m), 2 * laps + 4)
                for k, (_x, _y, z) in enumerate(m):
                    self.assertAlmostEqual(
                        z, -i - min((k + 1) / 2 / laps, 1), places=6)
                self.assertEqual([p[:2] for p in m[-2:]], [(30, 0), (30, 9)])
                self.assertEqual(body[0], "g0 z3")  # always the same way
            # cut again: the same passes with more laps
            again, = self.gcode.toPath(0)
            self.assertEqual(len(cut.helical_entry(again)), 2 * laps + 2)

    def test_empty(self):  # nothing to cut at the start: straight down
        lines = self.cut(self.path([]), depth=-2.0, stepz=1.0, helix=True)
        self.assertEqual([moves(body) for _, body in passes(lines)],
                         [[(30, 0, z), (30, 9, z)] for z in (-1, -2)])

    def test_only_entry(self):
        path = self.path(self.CIRCLE)[:4]
        lines = self.cut(path, depth=-1.0, stepz=1.0, entryAngle=3)
        self.assertEqual(lines[-3:], [HELICAL_DONE, "(exiting)", "g0 z3"])

    def test_refused(self):
        for entry, kwargs, error in (
                (self.CIRCLE[:1], {"entryAngle": 3}, "where it starts"),
                (self.CIRCLE, {}, "ramp angle"),
                (self.CIRCLE, {"entryAngle": -20}, "ramp angle")):
            path = self.path(entry)
            self.gcode.blocks = [block("path", path)]
            self.assertIn(error, apply_cut(
                self.gcode, [0], depth=-1.0, feed=5, **kwargs))
            self.assertEqual(list(self.gcode.blocks[0]), path)
            self.assertEqual(CNC.vars["cutfeed"], 1000.0)

    def test_tab_in_entry(self):
        tab = ["G0 X-3 Y-1", "G1 X-1 Y-1", "G1 X-1 Y1", "G1 X-3 Y1",
               "G1 X-3 Y-1"]
        self.gcode.blocks = [block("path", self.path(self.CIRCLE)),
                             block("t [island,minz:-0.5]", tab)]
        self.assertIsNone(apply_cut(self.gcode, [0, 1], depth=-1.0, stepz=1.0,
                                    islandsLeave=True, inplace=True,
                                    entryAngle=3))
        z = [z for x, y, z in moves(self.gcode.blocks[0]) if x == -2]
        self.assertGreater(len(z), 1)
        self.assertGreaterEqual(min(z), -0.5)

    def test_reversed_path_has_none(self):
        self.gcode.blocks = [block("path", self.path(self.CIRCLE))]
        path, = self.gcode.toPath(0)
        path.invert()
        self.assertFalse(any(segment.marks for segment in path))


class TestIslands(CutTestCase):
    def cut_with_island(self, island, items=(0, 1), **kwargs):
        self.gcode.blocks = [block("rect", RECT), block(island, ISLAND)]
        items = list(items)
        err = apply_cut(self.gcode, items, depth=-2.0, stepz=2.0,
                        islandsLeave=True, inplace=True, **kwargs)
        self.assertIsNone(err)
        return items, list(self.gcode.blocks[0])

    def bottom_edge(self, lines):
        """the cut moves along y=0"""
        return [m for m in moves(lines) if m[1] == 0][:3]

    def test_island_minz_left_uncut(self):
        items, lines = self.cut_with_island("isl [island,minz:-1]")
        self.assertEqual(self.bottom_edge(lines),
                         [(5, 0, -2), (15, 0, -1), (20, 0, -2)])
        self.assertIn("(tab up -1.0)", lines)
        self.assertIn("(tab down -2.0)", lines)
        # islands are not cut by default: removed from the selection
        self.assertEqual(items, [0])
        self.assertEqual(list(self.gcode.blocks[1]), ISLAND)

    def test_island_thickness_and_contour_cut(self):
        items, lines = self.cut_with_island("isl [island,thick:0.5]",
                                            islandsCut=True)
        self.assertEqual(self.bottom_edge(lines)[1], (15, 0, -1.5))
        # the island contour itself is cut through, islands not applied
        self.assertEqual(items, [0, 1])
        self.assertEqual({m[2] for m in moves(self.gcode.blocks[1])}, {-2})

    def test_island_without_height_goes_to_safe_z(self):
        _, lines = self.cut_with_island("isl [island]")
        self.assertEqual(self.bottom_edge(lines)[1], (15, 0, 3))

    def test_tab_is_compensated_for_cutter_radius(self):
        _, lines = self.cut_with_island("isl [island,tab,minz:-1]")
        self.assertEqual(self.bottom_edge(lines),
                         [(4, 0, -2), (16, 0, -1), (20, 0, -2)])

    def test_unselected_island(self):
        _, lines = self.cut_with_island("isl [island,minz:-1]", items=[0])
        self.assertEqual({m[2] for m in moves(lines)}, {-2})
        _, lines = self.cut_with_island("isl [island,minz:-1]", items=[0],
                                        islandsSelectedOnly=False)
        self.assertEqual(self.bottom_edge(lines)[1], (15, 0, -1))

    def test_only_islands_selected(self):
        self.gcode.blocks = [block("isl [island]", ISLAND)]
        self.assertIn("select toolpaths along with islands",
                      apply_cut(self.gcode, [0], depth=-2.0,
                                islandsLeave=True))
        self.assertEqual(list(self.gcode.blocks[0]), ISLAND)


class FakeTool(cut.Tool):
    def __init__(self, **values):
        self.buttons = []
        cut.Tool.__init__(self, None)
        self.master = SimpleNamespace(fromMm=lambda v: v * 10)
        self.values = {var[0]: var[2] for var in self.variables}
        self.values.update(surface="", depth="", stepz="", feed="", feedz="")
        self.values.update(values)

    def __getitem__(self, name):
        return self.values[name]

    def fromMm(self, name, default=None):
        value = self.values[name]
        return default if value == "" else float(value)


class TestTool(unittest.TestCase):
    def run_tool(self, call):
        app = SimpleNamespace(setStatus=mock.Mock())
        with mock.patch.object(cut, "run_on_selection") as run:
            call(app)
        app.setStatus.assert_called_once()
        (got_app, fn, *args), kwargs = run.call_args
        self.assertIs(got_app, app)
        self.assertIs(fn, apply_cut)
        return args, kwargs

    def test_cmdline(self):
        args, _ = self.run_tool(
            lambda app: FakeTool().cmdline(app, ["CUT", "-2", "0.5", "x"]))
        self.assertEqual(args, [-2.0, 0.5, None, None, None])

    def test_execute_strategies(self):
        # strategy -> helix, helixBottom, ramp
        for values, expected in (
            (dict(strategy="flat"), (False, False, 0)),
            (dict(strategy="helical+bottom"), (True, True, 0)),
            (dict(strategy="helical"), (True, False, 0)),
            (dict(strategy="ramp", rampangle=2.5), (True, True, 2.5)),
            (dict(strategy="ramp", rampangle=-2), (True, True, -20.0)),  # in mm
        ):
            with self.subTest(**values):
                args, _ = self.run_tool(FakeTool(**values).execute)
                self.assertEqual(tuple(args[6:9]), expected)

    def test_execute_values(self):
        for exitpoint, code in (("on path", None), ("inside", 1),
                                ("outside", -1)):
            tool = FakeTool(exitpoint=exitpoint, depth="-3", stepz="0.5",
                            feed="200", zigzag=False, spring=True)
            args, kwargs = self.run_tool(tool.execute)
            # depth, step, surface, feed, feedz, cutFromTop
            self.assertEqual(args[:6], [-3.0, 0.5, None, 200.0, None, False])
            # islandsLeave, islandsCut, SelectedOnly, exitpoint, spring, comp.
            self.assertEqual(args[9:], [True, True, True, code, True, False])
            self.assertEqual(kwargs, {"zigzag": False, "entryAngle": 3.0})


if __name__ == "__main__":
    unittest.main()
