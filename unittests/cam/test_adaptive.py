# SPDX-License-Identifier: GPL-2.0-only
# Adaptive plugin: clears the pocket with constant engagement of the tool
import itertools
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
from GCode import HELICAL_DONE, HELICAL_START, GCode

vars(adaptive).update(cv2=cv2, shapely=shapely)


def points(path, step=D / 20):  # the arcs as short lines
    return [path[0].A[:2]] + [s.B[:2] for s in path.linearize(step)]


def drawn(paths, step=D / 20):
    return unary_union([LineString(points(p, step)) for p in paths])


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
                    # the arcs of the links enter the material gradually
                    self.assertGreater(
                        length[band].sum() / length.sum(), 0.8)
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

    # a closed entry of each pocket, the other paths start in the cleared area
    def test_marks(self):
        pocket = box(0, 0, 20, 16)
        narrow = box(30, 0, 60, 1.1 * D)
        for climb in (True, False):
            c = adaptive.Clearing(pocket.union(narrow), D, 0.5, climb, False)
            paths = c.run("x")
            self.assertGreater(len(paths), 3)
            for path in paths:
                self.assertEqual(path[0].marks, (HELICAL_START,)
                                 if path.cutHere else adaptive.CLEARED_START)
            wide, thin = sorted((p for p in paths if p.cutHere),
                                key=lambda p: p[0].A[0])
            for path, types in ((wide, {3 if climb else 2}), (thin, {1})):
                self.assertEqual({s.type for s in path[:2]}, types)
                self.assertEqual(path[0].A, path[1].B)
                self.assertGreater(path[0].length(), 0.5 * D)
                if len(path) > 2:
                    self.assertEqual(path[2].marks, (HELICAL_DONE,))
            # the finishing pass goes down in the material of the narrow one
            self.assertEqual(sorted(p[0].marks for p in c.finishing("x")),
                             [(), adaptive.CLEARED_START])

    def test_leaving_the_walls(self):
        # not late, in a corner deeper in the material
        path, = adaptive.Clearing(
            box(0, 0, 40, 25), D, 0.25, True, True).run("pocket")
        report = measure(["g0 z5"], GCode().fromPath(path, z=-2),
                         stepover=0.25)[2]
        report.judge("radial", 0.35)  # 71 degrees instead of 60
        # the helix and the first turns around it are a slot
        self.assertEqual([k for k in report.worst() if k[1] > 12], [])

    def test_rapid_links(self):
        region = box(0, 0, 40, 14).union(box(0, 0, 14, 40))
        blocks = []
        for rapid in (False, True):
            with patch.object(adaptive.Clearing, "round"), patch.object(
                    adaptive.Clearing, "curve", return_value=None):  # not G0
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
            with self.subTest(cut.__name__), patch.object(
                    adaptive.Clearing, "enter", lambda self, path, *_: path), \
                    patch.object(adaptive.Clearing, "round"):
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

    def test_spiral_is_tangent(self):  # to the entry circle, where it starts
        with patch.object(adaptive.Clearing, "starts", return_value=[]):
            for stepover, climb in itertools.product(
                    (0.05, 0.15, 0.25, 0.4, 0.6, 0.75), (True, False)):
                with self.subTest(stepover=stepover, climb=climb):
                    path, = adaptive.Clearing(
                        box(0, 0, 30, 20), D, stepover, climb, True).run("x")
                    circle, spiral = path[1:3]
                    self.assertEqual(circle.type, 3 if climb else 2)
                    self.assertEqual(spiral.marks, (HELICAL_DONE,))
                    self.assertEqual(circle.B, spiral.A)
                    a, b = circle.tangentEnd(), spiral.tangentStart()
                    self.assertAlmostEqual(math.degrees(math.atan2(
                        a.cross(b), a.dot(b))), 0.0, delta=0.5 if
                        spiral.type == spiral.LINE else 1e-3)
                    # outwards, not back over the circle
                    self.assertGreater(
                        min(math.dist(p, circle.C) for p in points(path)[3:]),
                        circle.radius - 1e-3)

    def test_clean_walls(self):  # no cusps between the ends of the passes
        for name, region in {
                "box": rotate(box(0, 0, 42, 26), 23),
                "T": box(0, 0, 45, 16).union(box(15, 0, 31, 36)),
                "ring": Point(0, 0).buffer(20, 64).difference(
                    Point(4, 0).buffer(6, 64))}.items():
            centers = region.buffer(-0.53 * D, 64)
            wall = centers.buffer(D / 2, 64).boundary
            # the tool doesn't get into the sharp corners exactly
            corners = shapely.MultiPoint([
                p for p in centers.simplify(1e-3).exterior.coords
                if name != "ring"])
            for stepover in (0.25, 0.4, 0.55):
                with self.subTest(shape=name, stepover=stepover):
                    path = drawn(adaptive.Clearing(
                        region, D, stepover, True, True).run("x"), D / 50)
                    left = [
                        path.distance(p) - D / 2 for p in map(
                            wall.interpolate,
                            numpy.arange(0, wall.length, D / 20))
                        if corners.is_empty or corners.distance(p) > 0.7 * D]
                    self.assertGreater(len(left), 100)
                    self.assertLess(max(left), 0.01 * D)

    def test_rounding(self):  # of the corners, close to the same path
        def corners(path):
            return sum(0.5 < math.acos(a.tangentEnd().dot(
                b.tangentStart())) < 2.5 for a, b in zip(path, path[1:]))

        def turns(path):  # sharp ones: corners and tiny arcs
            return corners(path) + sum(
                s.type != s.LINE and s.radius < 0.05 * D and s.sweep() > 0.8
                for s in path)

        region = box(0, 0, 36, 36).difference(Point(24, 18).buffer(4))
        for climb in (True, False):
            with self.subTest(climb=climb):
                c = adaptive.Clearing(region, D, 0.15, climb, True)
                smooth, = c.run("x")
                with patch.object(adaptive.Clearing, "curve",
                                  return_value=None):  # straight links
                    path, = c.run("x")
                    with patch.object(adaptive.Clearing, "round"):
                        sharp, = c.run("x")
                # the links on arcs
                self.assertLess(turns(smooth), 0.2 * turns(path))
                self.check(region, [points(smooth)])
                self.assertGreater(corners(sharp), 100)
                self.assertLess(corners(path), 0.15 * corners(sharp))
                self.assertLess(
                    LineString(points(path, D / 50)).hausdorff_distance(
                        LineString(points(sharp, D / 50))), 0.025 * D)
                for a, b in zip(path, path[1:]):
                    self.assertEqual(a.B, b.A)
                self.check(region, [points(path)])

    def test_finishing_stock(self):
        region = box(0, 0, 20, 16)
        for leave, left in ((0, 0.02), (0.1, 0.1), (0.5, 0.25)):
            with self.subTest(leave=leave):
                paths = adaptive.Clearing(
                    region, D, 0.5, True, True, leave=leave).run("pocket")
                x0, y0, x1, y1 = drawn(paths).bounds
                for wall in (x0, y0, 20 - x1, 16 - y1):
                    self.assertAlmostEqual(wall / D, 0.5 + left, delta=0.011)

    # the finishing pass goes down in the cleared area, not into the material
    def test_entry(self):
        square = box(0, 0, 40, 40)
        for (name, region), climb, leave in itertools.product({
                "island": square.difference(Point(24, 20).buffer(6, 32)),
                "circle": Point(0, 0).buffer(1.2 * D, 64),
                "L": box(0, 0, 40, 1.5 * D).union(box(0, 0, 1.5 * D, 40)),
                "slot": box(0, 0, 14, 14).union(box(0, 0, 60, 1.02 * D)),
                }.items(), (True, False), (0.03, 0.15)):
            with self.subTest(shape=name, climb=climb, leave=leave):
                c = adaptive.Clearing(
                    region, D, 0.2, climb, True, leave=leave)
                walls = region.buffer(-D / 2, quad_segs=16).boundary
                paths = c.finishing("x", True)
                self.assertEqual(
                    len(paths), len(shapely.get_parts(walls)))
                for path in paths:
                    self.assertTrue(path.isClosed())
                    for a, b in zip(path, path[1:]):
                        self.assertLess((a.B - b.A).length(), 1e-6)
                    self.assertGreater(
                        region.boundary.distance(Point(path[0].A[:2])),
                        (0.5 + leave) * D)
                    # tangential at both ends
                    for a, b in (path[:2], path[-3:-1]):
                        self.assertGreater(
                            a.tangentEnd() * b.tangentStart(), 0.999)
                cut = drawn(paths, D / 100)
                self.assertLess(
                    walls.difference(cut.buffer(0.01)).length, 1e-3)
                with patch.object(c, "enter", lambda p, *_: p):
                    swept = drawn(c.finishing("x", True), D / 100)
                self.assertLess(cut.buffer(D / 2, 32).difference(
                    region.union(swept.buffer(D / 2 + 0.02, 32))).area,
                    1e-3)

    # A mark on the wall is less visible near a corner: as close to an inside
    # one as the arc fits, right at the edge of an outside one
    def test_entry_corner(self):
        region = box(0, 0, 60, 60).difference(box(20, 20, 40, 40))
        for climb in (True, False):
            with self.subTest(climb=climb):
                paths = adaptive.Clearing(
                    region, D, 0.2, climb, True).finishing("x")
                for path, ring, far in zip(
                        paths, (region.exterior, *region.interiors),
                        (math.hypot(D, D / 2), D / 2)):
                    corners = shapely.MultiPoint(ring.coords)
                    self.assertAlmostEqual(
                        corners.distance(Point(path[1].A[:2])), far, places=3)

    # cut-here before each pocket and each finishing contour
    def test_split(self):
        c = adaptive.Clearing(box(0, 0, 24, 24).difference(
            box(10, 10, 14, 14)), D, 0.5, True, True)
        two = adaptive.Clearing(box(0, 0, 20, 20).union(
            box(30, 0, 50, 20)), D, 0.5, True, False)  # with retracts
        finish = c.finishing("x")
        rough = two.run("x")
        self.assertGreater(len(rough), 2)
        for paths, parts in ((c.run("x") + finish, 3), (finish, 2),
                             (rough + two.finishing("x"), 4)):
            gcode = GCode()
            gcode.importPath(None, paths, multiblock=False)
            self.assertEqual(len(gcode.toPath(0)), len(paths))
            _undo, bids = gcode.splitBlocksUndo([0])
            self.assertEqual(len(bids), parts)
            self.assertEqual([len(gcode.toPath(bid)) for bid in bids[-2:]],
                             [1, 1])

    def test_entry_narrow(self):  # no room for it
        path, = adaptive.Clearing(
            box(0, 0, 40, 1.05 * D), D, 0.2, True, True).finishing("x")
        self.assertTrue(path.isClosed())
        self.assertEqual(len(path), 4)

    def test_overcut(self):  # sharp inside corners only, of holes too
        region = box(0, 0, 40, 40).difference(  # 4 corners, the hole has 1
            box(12, 12, 28, 28).difference(box(20, 20, 28, 28)))
        for climb in (True, False):
            with self.subTest(climb=climb):
                c = adaptive.Clearing(region, D, 0.2, climb, True)
                plain, cut = (drawn(c.finishing("x", overcut))
                              for overcut in (False, True))
                self.assertAlmostEqual(cut.difference(plain).length,
                                       5 * D * (0.5 ** 0.5 - 0.5), places=2)
                for corner in ((0, 0), (40, 0), (40, 40), (0, 40), (20, 20)):
                    self.assertAlmostEqual(cut.distance(Point(corner)), D / 2,
                                           places=2)
                c.region = box(0, 0, 40, 40).buffer(-4).buffer(4, 32)
                self.assertEqual(*(
                    [len(p) for p in c.finishing("x", overcut)]
                    for overcut in (False, True)))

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
