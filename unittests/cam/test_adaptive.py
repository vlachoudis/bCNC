# SPDX-License-Identifier: GPL-2.0-only
# Adaptive plugin: clears the pocket with constant engagement of the tool
import math
import unittest
from unittest.mock import patch

import numpy

from test_engagement import D, measure  # sets up the imports too

try:
    import cv2
    import shapely
    from shapely.affinity import rotate
    from shapely.geometry import LinearRing, LineString, Point, box
    from shapely.ops import unary_union
except ImportError:
    raise unittest.SkipTest("adaptive needs shapely and opencv")

import plugins.adaptive as adaptive
from GCode import GCode

vars(adaptive).update(cv2=cv2, shapely=shapely)


def points(path, step=D / 20):  # the arcs as short lines
    return [path[0].A[:2]] + [s.B[:2] for s in path.linearize(step)]


def clear(region, stepover=0.15, climb=True, linking=True, progress=None):
    paths = adaptive.Clearing(region, D, stepover, climb, linking).run(
        "pocket", progress)
    return paths and [points(p) for p in paths]


class TestAdaptive(unittest.TestCase):
    # everything but what is left for finishing is cleared, nothing else
    def check(self, region, lines, uncut=0.005 * D * D):
        # in short pieces, much faster where the line crosses itself
        swept = unary_union([
            LineString(line[i:i + 9]).buffer(D / 2, 32)
            for line in lines for i in range(0, len(line) - 1, 8)])
        self.assertLess(swept.difference(region.buffer(1e-3)).area, 1e-3)
        reach = region.buffer(-0.53 * D).buffer(D / 2, 32)
        self.assertLess(reach.difference(swept.buffer(0.02 * D)).area, uncut)

    # radial engagement and length of the cuts after the entry circle
    def engagement(self, line):
        _g, e, _r = measure(
            ["g0 z5 f100", "g0 x{:.4f} y{:.4f}".format(*line[0]), "g1 z-2"]
            + ["g1 x{:.4f} y{:.4f}".format(*p) for p in line[1:]])
        p = e.pieces
        p = p[(p["line"] > 50) & (p["radial"] > 3)]
        return p["radial"], p["length"]

    def test_band(self):
        target = math.degrees(math.acos(1 - 2 * 0.15))
        for name, region in {
                "long": box(0, 0, 50, 15),
                "L": box(0, 0, 40, 14).union(box(0, 0, 14, 40)),
                "island": box(0, 0, 36, 36).difference(
                    Point(24, 18).buffer(4))}.items():
            for climb in (True, False):
                with self.subTest(shape=name, climb=climb):
                    lines = clear(region, climb=climb)
                    self.assertEqual(len(lines), 1)
                    self.check(region, lines)
                    radial, length = self.engagement(lines[0])
                    band = abs(radial - target) < 8
                    self.assertGreater(
                        length[band].sum() / length.sum(), 0.85)
                    self.assertLess(radial.max(), 1.6 * target)

    def test_direction(self):  # the first spiral, climb goes CCW
        for climb in (True, False):
            line = clear(box(0, 0, 20, 20), climb=climb)[0]
            self.assertEqual(LinearRing(line[:30]).is_ccw, climb)

    def test_narrow(self):  # hardly wider than the tool
        for width in (1.08, 1.2, 1.5):
            with self.subTest(width=width):
                region = box(0, 0, 4 * D, width * D)
                self.check(region, clear(region))

    def test_neck(self):  # two areas, the tool just fits between them
        region = unary_union([Point(0, 0).buffer(D), Point(20, 0).buffer(D),
                              box(0, -0.535 * D, 20, 0.535 * D)])
        lines = clear(region)
        self.assertEqual(len(lines), 1)
        self.check(region, lines)

    # the end of a pass is dropped where there is almost nothing to cut: it
    # has to stay in the map too
    def test_crumbs(self):
        c = adaptive.Clearing(box(0, 0, 60, 24), D, 0.4, True, True)
        c._raster(box(3.2, 3.2, 56.8, 20.8))
        c.stock[:] = 0
        x, y = c.stock.shape[1] // 2, c.stock.shape[0] // 2
        c.stock[y, x] = 255
        points = c.cut(numpy.array((x - c.R - 2, y)), 0.0, 0,
                       lambda: False)
        self.assertEqual(len(points), 1)
        self.assertEqual(c.stock[y, x], 255)

    # what is left where two passes meet: cut along, not nibbled across
    def test_thin_strip(self):
        for width in (0.3, 0.7):  # of the stepover
            with self.subTest(width=width):
                c = adaptive.Clearing(box(0, 0, 60, 24), D, 0.4, True, True)
                c._raster(box(3.2, 3.2, 56.8, 20.8))
                y, x = numpy.indices(c.stock.shape)
                x, y = x * c.h + c.origin[0], y * c.h + c.origin[1]
                c.stock[(abs(y - 12 - numpy.sin(x / 12)) > width * c.delta / 2)
                        | (abs(x - 30) > 17)] = 0
                c.update([(0, 0), c.stock.shape[::-1]])
                passes = [points for line in c._pocket(None)
                          for link, points in line if not link]
                self.assertFalse((c.stock > 128).any())
                self.assertLess(len(passes), 10)

    # passes ending at an area cleared before overlap its edge, nothing stays
    # between them
    def test_meeting_fronts(self):
        for slope, stepover in ((0, 0.75), (0.5, 0.75), (1, 0.6)):
            with self.subTest(slope=slope):
                c = adaptive.Clearing(box(0, 0, 60, 60), D, stepover, True,
                                      True)
                c._raster(box(3.2, 3.2, 56.8, 56.8))
                y, x = numpy.indices(c.stock.shape)
                x, y = x * c.h + c.origin[0], y * c.h + c.origin[1]
                c.stock[(y < 12) | (x < 22 + slope * (y - 12))] = 0
                c.update([(0, 0), c.stock.shape[::-1]])
                p = (numpy.array((56.0, 12 - D / 2)) - c.origin) / c.h
                for _i in range(5):
                    p = p + (0, c.delta / c.h)
                    points = c.cut(p, math.pi, 0, lambda: False)
                    c.update(points)
                stats = cv2.connectedComponentsWithStats(
                    (c.stock >= adaptive.CLEARED).astype(numpy.uint8))[2]
                cells = sorted(stats[1:, cv2.CC_STAT_AREA])
                self.assertLess(sum(cells[:-1]), 5)  # but the largest piece

    # A front must not be given up because the tool gets stuck at its beginning
    def test_stuck_start(self):
        cut = adaptive.Clearing.cut

        def stuck(self, p, *args):
            x, y = self.origin + p * self.h
            if abs(y) > 1.6 and 23.5 < abs(x) < 26:
                return [p]
            return cut(self, p, *args)

        region = unary_union([Point(0, 0).buffer(12), box(0, -5, 45, 5)])
        for climb in (True, False):
            with patch.object(adaptive.Clearing, "cut", stuck):
                # a sliver may stay at the place itself
                self.check(region, clear(region, 0.4, climb), 1)

    def test_slide(self):  # onto the wall from any depth, not away from it
        clearing = adaptive.Clearing(box(0, 0, 30, 30), D, 0.4, True, True)
        clearing._raster(clearing.region.buffer(-D / 2))
        x = numpy.flatnonzero(clearing.wall[200] > 0)[-1]
        depth = numpy.arange(0.5, 3, 0.1)
        q, wall = clearing.slide(
            numpy.stack((x + depth, 200 + 0 * depth), 1))
        self.assertTrue(wall.all())
        self.assertLess(numpy.ptp(q[:, 0]), 0.1)
        self.assertLess(abs(q[:, 1] - 200).max(), 0.1)

    # The raster of a large pocket is coarse. The tool may neither zigzag, with
    # the passes too close to each other, nor go through a slot along a wall.
    def test_coarse_raster(self):
        target = math.degrees(math.acos(1 - 2 * 0.75))
        region = Point(0, 0).buffer(14).union(
            rotate(box(0, -7, 70, 7), -20, origin=(0, 0)))
        with patch.object(adaptive, "GRID", 21):
            line, = clear(region, stepover=0.75)
        radial, length = self.engagement(line)
        close = (radial > 0.6 * target) & (radial < 0.93 * target)
        slot = radial > 1.3 * target
        self.assertLess(length[close].sum() / length.sum(), 0.15)
        self.assertLess(length[slot].sum() / length.sum(), 0.05)

    def test_large_stepover(self):
        region = box(0, 0, 36, 36).difference(Point(24, 18).buffer(4))
        self.check(region, clear(region, 1.0))

    def test_retract(self):
        region = box(0, 0, 40, 14)
        lines = clear(region, linking=False)
        self.assertGreater(len(lines), 5)
        self.check(region, lines)

    def test_rapid_links(self):
        region = box(0, 0, 40, 14).union(box(0, 0, 14, 40))
        blocks = []
        for rapid in (False, True):
            paths = adaptive.Clearing(
                region, D, 0.15, True, True, rapid).run("pocket")
            self.assertEqual(len(paths), 1)
            blocks.append(GCode().fromPath(paths[0]))
        feed, rapid = blocks
        # the same moves, only some of them by G0
        self.assertEqual([li[2:] for li in feed], [li[2:] for li in rapid])
        links = [li for li, old in zip(rapid, feed) if li != old]
        self.assertGreater(len(links), 10)
        self.assertEqual({li[:3] for li in links}, {"g0 "})

    def test_arcs(self):  # fewer segments, but the same path
        region = box(0, 0, 40, 40).difference(Point(26, 20).buffer(5))
        clearing = adaptive.Clearing(region, D, 0.4, True, True)
        for cut, tolerance, times in ((clearing.run, 0.01, 3),
                                      (clearing.finishing, 0.001, 5)):
            with self.subTest(cut.__name__):
                arcs = cut("x")
                with patch.object(adaptive.Path, "arcFit", lambda p, *_: p):
                    lines = cut("x")
                self.assertGreater(sum(map(len, lines)),
                                   times * sum(map(len, arcs)))
                for a, b in zip(lines, arcs):
                    self.assertLess(
                        LineString(points(a, D / 50)).hausdorff_distance(
                            LineString(points(b, D / 50))),
                        tolerance * D + 1e-3)

    def test_pins(self):  # tiny islands are not crumbs
        region = box(0, 0, 40, 30).difference(unary_union(
            [Point(x, y).buffer(0.1) for x, y in ((10, 10), (22, 17), (31, 9))]))
        for stepover in (0.2, 0.4):
            with self.subTest(stepover=stepover):
                self.check(region, clear(region, stepover))

    def test_does_not_fit(self):
        self.assertEqual(clear(box(0, 0, 30, 0.9 * D)), [])

    def test_cancel(self):
        done = []
        self.assertIsNone(clear(
            box(0, 0, 40, 40),
            progress=lambda d: done.append(d) or len(done) > 3))
        self.assertEqual(len(done), 5)  # one more after the canceled pass
        self.assertEqual(done, sorted(done))


if __name__ == "__main__":
    unittest.main()
