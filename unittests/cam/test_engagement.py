"""Engagement plugin: cuts with a known engagement."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNC import CNC  # noqa: E402
from GCode import Block, GCode  # noqa: E402
from plugins.engagement import Engagement, Report, color  # noqa: E402

D = 6.0


def measure(*blocks, diameters=None, progress=None, length=0.0, bids=None,
            **kw):
    gcode = GCode()
    gcode.blocks = []
    for i, lines in enumerate(blocks):
        block = Block(f"block{i}")
        block.extend(lines)
        gcode.blocks.append(block)
    e = Engagement(gcode, "1", lambda t: (diameters or {}).get(t, D),
                   **kw)
    done = e.run(progress)
    return gcode, e, done and Report(e, 10.0, 60.0, 2.0, lambda t: length,
                                     bids)


def slotAndSide(stepover, depth=2.0, angle=0.0, resolution=64):
    """A slot, then a cut next to it"""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def xy(x, y):
        return f"x{c * x - s * y:.5f} y{s * x + c * y:.5f}"
    w = stepover * D
    return measure([
        "g0 z5", f"g0 {xy(0, 0)}", f"g1 z{-depth} f100", f"g1 {xy(40, 0)}",
        "g0 z5", f"g0 {xy(0, w)}", f"g1 z{-depth}", f"g1 {xy(40, w)}"],
        resolution=resolution)[2].lines


class TestEngagement(unittest.TestCase):
    def test_radial(self):
        for stepover in (0.05, 0.1, 0.25, 0.5, 0.75):
            for angle in (0, 17, 45):
                with self.subTest(stepover=stepover, angle=angle):
                    s = slotAndSide(stepover, angle=angle)[0, 7]
                    self.assertAlmostEqual(
                        s["radial"],
                        math.degrees(math.acos(1 - 2 * stepover)), delta=3)
                    self.assertAlmostEqual(s["width"], stepover * D, delta=.1)

    def test_slot(self):
        s = slotAndSide(0.1, angle=17)[0, 3]
        self.assertGreater(s["radial"], 170)
        self.assertAlmostEqual(s["width"], D, delta=0.15)
        self.assertAlmostEqual(s["depthMax"], 2.0, 4)
        self.assertAlmostEqual(s["volume"], 2.0 * D, delta=0.3)
        self.assertTrue(s["over"])

    def test_wall_in_the_middle(self):
        # 2 mm left between two slots, cut by the middle of the tool
        lines = measure([
            "g0 z5", "g0 x-9 y-4", "g1 z-2 f100", "g1 x49", "g0 z5",
            "g0 x-9 y4", "g1 z-2", "g1 x49", "g0 z5",
            "g0 x0 y0", "g1 z-2", "g1 x40"])[2].lines
        s = lines[0, 11]
        self.assertAlmostEqual(s["width"], 2.0, delta=0.15)
        self.assertAlmostEqual(
            s["radialMax"], math.degrees(2 * math.asin(1 / 3.0)), delta=3)

    def test_volume(self):
        # everything removed is counted once, whatever the shape of the path
        _g, e, _r = measure([
            "g0 z5", "g0 x0 y0", "g1 z-1 f100", "g1 x20", "g2 x30 y10 r10",
            "g3 x20 y20 i-10", "g1 x0 y3 z-2", "g1 x9"])
        removed = (e.top - e.stock.astype(float)).sum() * e.h ** 2
        p = e.pieces
        self.assertAlmostEqual(
            (p["volume"] * p["length"]).sum() / removed, 1.0, 3)
        self.assertAlmostEqual(
            p["length"].sum(), sum(math.dist(a, b) for a, b in zip(e.A, e.B)), 6)

    def test_thin_floor_is_not_radial(self):
        # 0.05 mm of the floor under a cut 10 % wide
        lines = measure([
            "g0 z5", "g0 x0 y0", "g1 z-1.95 f100", "g1 x40", "g0 z5",
            "g0 x0 y0.6", "g1 z-2", "g1 x40"])[2].lines
        s = lines[0, 7]
        self.assertAlmostEqual(s["radial"], 36.9, delta=3)
        self.assertAlmostEqual(s["depthMax"], 2.0, 4)

    def test_plunge_and_ramp(self):
        lines = measure(["g0 z5", "g0 x0 y0", "g1 z-3 f100", "g1 x40 z-5"],
                        )[2].lines
        s = lines[0, 2]
        self.assertEqual(s["length"], 0.0)  # no radial engagement
        self.assertAlmostEqual(s["plunge"], 3.0, 3)
        self.assertAlmostEqual(s["face"], 100, delta=2)
        s = lines[0, 3]
        self.assertAlmostEqual(s["depthMax"], 5.0, delta=0.05)
        self.assertGreater(s["radial"], 165)

    def test_rapid_in_stock(self):
        report = measure(["g0 z5", "g0 x0 y0", "g1 z-1 f100", "g0 x40",
                          "g1 y10"])[2]
        self.assertGreater(report.lines[0, 3]["rapidVolume"], 0.0)
        self.assertEqual(report.worst()[0], (0, 3))
        self.assertIn("RAPID IN STOCK", report.note(report.lines[0, 3]))
        self.assertEqual(report.levels("radial")[0, 3], 2.0)

    def test_tool_change_and_disabled(self):
        cut = ["g0 z5", "g0 x0 y0", "g1 z-1 f100", "g1 x40"]
        report = measure(["g0 z5"], ["t2 m6"] + cut,
                         diameters={"2": 3.0})[2]
        self.assertAlmostEqual(report.tools["2"]["widthMax"], 3.0, delta=0.15)
        gcode = GCode()
        first, second = Block("a"), Block("b")
        first.extend(cut)
        second.extend(cut)
        first.enable = False
        gcode.blocks = [first, second]
        e = Engagement(gcode, "1", lambda t: D)
        e.run()
        self.assertEqual({line.bid for line in e.lines}, {1})

    def test_selected_blocks_and_length(self):
        cut = ["g0 z5", "g0 x0 y0", "g1 z-3 f100", "g1 x40"]
        report = measure(cut, cut, bids={1}, length=2.0)[2]
        self.assertEqual({bid for bid, _lid in report.lines}, {1})
        # already cut by the first block, which isn't listed
        self.assertEqual(report.lines[1, 3]["radialMax"], 0.0)
        self.assertEqual(report.worst(), [])
        # deeper than the tool cuts
        self.assertTrue(measure(cut, length=2.0)[2].lines[0, 3]["over"])

    def test_nothing_cut_and_cancel(self):
        self.assertTrue(measure(["g0 z5", "g1 x10 f100"])[1].empty)
        many = ["g0 x0 y0", "g1 z-1 f100"] + [
            f"g1 x{400 * (i % 2)} y{i}" for i in range(1, 60)]
        self.assertFalse(measure(many, progress=lambda done: True)[2])

    def test_global_state_kept(self):
        gcode = GCode()
        block = Block("a")
        block.extend(["g1 x10 y10 z-1 f100"])
        gcode.blocks = [block]
        CNC.vars["xmin"] = -123.0
        self.assertTrue(Engagement(gcode, "1", lambda t: D).run())
        self.assertEqual(CNC.vars["xmin"], -123.0)

    def test_annotated(self):
        source = ["g0 z5", "g0 x0 y0 (start)", "g1 z-2 f100",
                  "g1 x40 ; slot", "m5"]
        gcode, e, report = measure(source)
        text = report.annotated(gcode)
        self.assertEqual(gcode.blocks[0], source)  # untouched
        self.assertRegex(text, r"g1 x40 ; slot \(E: rad=1\d\d ap=2\.00 "
                               r"vol=\d+\.\d\d HIGH\)\n")
        self.assertRegex(text, r"g1 z-2 f100 \(E: plunge=")
        self.assertIn("\nm5\n", text)
        # reads back as the same program, annotated again the same
        again = GCode()
        again.blocks = []
        for line in text.splitlines():
            again._addLine(line)
        e2 = Engagement(again, "1", lambda t: D)
        e2.run()
        self.assertTrue((e2.pieces["radial"] == e.pieces["radial"]).all())
        report2 = Report(e2, 10.0, 60.0, 2.0, lambda t: 0.0)
        self.assertEqual(report2.annotated(again), text)

    def test_color(self):
        self.assertEqual(color(1.0), 0xE50000)
        self.assertEqual(color(0.0) & 0xFF, 0xE5)

    def test_adaptive(self):
        try:
            import cv2
            import shapely
            from shapely.geometry import LinearRing, LineString, Polygon, box
            from shapely.ops import unary_union
        except ImportError:
            self.skipTest("adaptive needs shapely and opencv")
        import plugins.adaptive as adaptive
        vars(adaptive).update(
            cv2=cv2, shapely=shapely, LinearRing=LinearRing,
            LineString=LineString, Polygon=Polygon, unary_union=unary_union)
        path, = adaptive.Clearing(
            box(0, 0, 30, 30), D, 0.1, True, True).run("square")
        lines = ["g0 z5", f"g0 x{path[0].A[0]:.4f} y{path[0].A[1]:.4f}",
                 "g1 z-2 f100"]
        lines += [f"g1 x{s.B[0]:.4f} y{s.B[1]:.4f}" for s in path]
        _g, _e, report = measure(["g0 z5"], lines)
        # without the helix at the start, a slot here
        spiral = [s for (_b, lid), s in report.lines.items() if lid > 60]
        self.assertGreater(len(spiral), 100)
        self.assertLess(max(s["radialMax"] for s in spiral), 120)


if __name__ == "__main__":
    unittest.main()
