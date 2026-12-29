"""V-Carve plugin: the tool touches the walls, but never cuts them."""
import math
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import gerber  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import GCode  # noqa: E402
from plugins.endmilloffset import pocket  # noqa: E402
from plugins.vcarve import vcarve  # noqa: E402
from test_endmilloffset import App, block, square  # noqa: E402

if gerber.available():
    import numpy
    import shapely
    from shapely.geometry import LineString, Point, Polygon, box
    from medialaxis import Cutter, carve, floor, region

STEP = 0.1
TOL = 0.02
# largest circle between the corners of squares 5 mm apart
CORNER = 5 * math.sqrt(2) / (1 + math.sqrt(2))
SLOPE = 1.0 / math.tan(math.radians(30))  # 60 degrees


def cone(paths, cutter):
    """Area cut on the surface by toolpaths"""
    discs = []
    for path in paths:
        for a, b in zip(path[:-1], path[1:]):
            n = max(int(math.dist(a, b) / 0.05), 1)
            t = numpy.linspace(0.0, 1.0, n + 1)[:, None]
            for x, y, z in a + t * (b - a):
                discs.append(Point(x, y).buffer(cutter.cut(-z), quad_segs=32))
    return shapely.union_all(discs)


@unittest.skipUnless(gerber.available(), "shapely is not installed")
class TestCarve(unittest.TestCase):
    def shapes(self):
        ring = Point(0, 0).buffer(6, 64) - Point(1, 0).buffer(3, 64)
        star = Polygon([((8 if i % 2 else 3) * math.cos(i * math.pi / 5),
                         (8 if i % 2 else 3) * math.sin(i * math.pi / 5))
                        for i in range(10)])
        return {
            "rectangle": box(0, 0, 20, 4),
            "square": box(0, 0, 5, 5),
            "circle": Point(3, 3).buffer(3, 64),
            "ring": ring,
            "star": star,
            "L": box(0, 0, 12, 3) | box(0, 0, 3, 12),
            "slot": LineString([(0, 0), (9, 5)]).buffer(1.5, 32),
            "two": box(0, 0, 4, 2) | box(6, 0, 9, 7),
            "wedge": Polygon([(0, 0), (30, 1), (30, -1)]),
        }

    def cutters(self):
        return {"v": Cutter(10.0, SLOPE), "tip": Cutter(10.0, SLOPE, 0.2),
                "ball": Cutter(10.0)}

    def check(self, region, cutter, limit=0.0, coverage=0.985, **kw):
        passes = list(carve(region, cutter, STEP, limit, **kw))
        paths = passes[-1]
        cut = cone(paths, cutter)
        self.assertTrue(region.buffer(TOL).covers(cut),
                        cut.difference(region.buffer(TOL)).area)
        rmax = cutter.cut(limit) if limit else cutter.radius
        area = region.difference(floor(region, rmax, STEP / 10))
        # a flat tip doesn't fit to the corners
        reach = area.buffer(-cutter.tip).buffer(cutter.tip)
        self.assertGreater(cut.intersection(reach).area / reach.area, coverage)
        return passes

    def test_shapes(self):
        for shape, region in self.shapes().items():
            for name, cutter in self.cutters().items():
                with self.subTest(shape=shape, cutter=name):
                    self.check(region, cutter)

    def test_region_open_paths(self):  # closed from the last point
        g = GCode()
        for lines, area in (
                (["g0 x0 y0", "g1 x10", "g1 y10", "g1 x0"], 100),
                (["g0 x0 y0", "g1 x10", "g1 y10"], 50),
                (["g0 x5 y0", "g3 x-5 y0 i-5 j0"], 12.5 * math.pi),
                (["g0 x0 y0", "g1 x10"], 0),
                (["g0 x0 y0", "g1 x10", "g1 y10", "g1 x0", "g1 y0"], 100)):
            with self.subTest(lines=lines):
                g.blocks = [block("open", lines)]
                paths = g.toPath(0)
                before = len(paths[0])
                self.assertAlmostEqual(region(paths, 0.01).area, area, 3)
                self.assertEqual(len(paths[0]), before)

    def test_limit(self):
        for shape, region in self.shapes().items():
            for name, cutter in self.cutters().items():
                with self.subTest(shape=shape, cutter=name):
                    passes = self.check(region, cutter, 0.8)
                    deepest = min(p[:, 2].min() for p in passes[-1])
                    self.assertGreaterEqual(deepest, -0.8 - 1e-9)

    def test_corners_reached(self):
        paths = list(carve(box(0, 0, 20, 4), Cutter(10.0, SLOPE), STEP,
                           link=100))[-1]
        points = numpy.concatenate(paths)
        for corner in ((0, 0), (20, 0), (20, 4), (0, 4)):
            off = numpy.hypot(*(points[:, :2] - corner).T)
            i = off.argmin()
            self.assertLess(off[i], 1e-6)
            self.assertAlmostEqual(points[i, 2], 0.0)
        self.assertAlmostEqual(points[:, 2].min(), -2 * SLOPE, 2)
        # straight walls need few points, and one path is enough
        self.assertEqual(len(paths), 1)
        self.assertLess(len(points), 20)

    def test_stroke_as_wide_as_the_tool(self):
        # no floor of the width of the rounding errors
        for width in (4.0, 4.01, 3.99):
            paths = list(carve(box(0, 0, 20, width), Cutter(2.0, SLOPE),
                               STEP, link=100))[-1]
            self.assertEqual(len(paths), 1)
            self.assertLess(len(paths[0]), 40)

    def test_passes(self):
        region = box(0, 0, 20, 4)
        cutter = Cutter(10.0, SLOPE)
        for limit, stepdown, stock, count in (
                (0.0, 1.0, 0.0, 4), (0.0, 1.0, 0.2, 5), (2.0, 1.0, 0.0, 2),
                (2.0, 0.0, 0.3, 2), (2.0, 5.0, 0.0, 1), (0.0, 0.0, 9.0, 1)):
            with self.subTest(limit=limit, stepdown=stepdown, stock=stock):
                passes = list(carve(region, cutter, STEP, limit, stepdown,
                                    stock))
                self.assertEqual(len(passes), count)
                for i, paths in enumerate(passes[:len(passes) - bool(stock)]):
                    z = min(p[:, 2].min() for p in paths)
                    if stepdown:
                        self.assertGreaterEqual(z, -(i + 1) * stepdown - 1e-9)
                    # the stock stays everywhere
                    if stock:
                        for x, y, z in numpy.concatenate(paths):
                            r = region.boundary.distance(Point(x, y))
                            self.assertGreaterEqual(
                                z, -cutter.depth(r) + stock - TOL)
                cut = shapely.union_all(
                    [cone(paths, cutter) for paths in passes])
                left = region - floor(region, cutter.cut(limit) if limit
                                      else 10.0, STEP / 10)
                self.assertGreater(cut.intersection(left).area / left.area,
                                   0.99)

    def test_link(self):
        # going back along the cut grooves needs less retracts
        region = self.shapes()["star"]
        cutter = Cutter(10.0, SLOPE)
        self.assertEqual(len(next(carve(region, cutter, STEP, link=100))), 1)
        self.assertGreater(len(next(carve(region, cutter, STEP))), 1)


@unittest.skipUnless(gerber.available(), "shapely is not installed")
class TestPlugin(unittest.TestCase):
    def square(self, a, b):
        return square(a, a, b, b)

    def run_(self, blocks, selected=(0,), inplace=False, **kw):
        gcode = GCode()
        gcode.replaceOriginal = inplace
        gcode.blocks = [block(*args) for args in blocks]
        args = dict(tool=(10.0, SLOPE, 0.0), step=STEP, limit=0.0,
                    stepdown=0.0, stock=0.0)
        args.update(kw)
        sel, msg = vcarve(gcode, list(selected), **args)
        return gcode, sel, msg

    def moves(self, lines):
        """(from, to, feed) of the cutting moves"""
        here, feed = numpy.zeros(3), None
        for line in lines:
            if line[0] != "g":
                continue
            w = {a[0]: float(a[1:]) for a in line.split()}
            there = numpy.array([w.get(axis, old)
                                 for axis, old in zip("xyz", here)])
            feed = w.get("f", feed)
            if w["g"] == 1:
                yield here, there, feed
            here = there

    def cut(self, lines):
        """Points of the toolpath below the surface"""
        return [there for _here, there, _feed in self.moves(lines)]

    def test_hole(self):
        gcode, sel, msg = self.run_(
            [("a", self.square(0, 20), self.square(5, 15))])
        self.assertEqual(msg, "")
        carved = gcode.blocks[sel[0][0]]
        self.assertTrue(carved.operationTest("vcarve"))
        points = self.cut(carved)
        self.assertAlmostEqual(min(p[2] for p in points), -CORNER * SLOPE, 2)
        # nothing in the hole
        self.assertFalse(any(5.1 < x < 14.9 and 5.1 < y < 14.9
                             for x, y, z in points))
        gcode.undo()
        self.assertEqual(len(gcode.blocks), 1)

    def test_cleanup(self):
        source = [("a", self.square(0, 20), self.square(8, 12)),
                  ("b", self.square(30, 33))]
        cutter = Cutter(10.0, SLOPE)
        area = box(0, 0, 20, 20) - box(8, 8, 12, 12)
        flat = floor(area, cutter.cut(1.0), STEP / 10)
        for endmill in (2.0, 0.0):
            gcode, sel, msg = self.run_(source, (0, 1), limit=1.0,
                                        stepdown=0.5, endmill=endmill,
                                        cleanstep=0.2,
                                        comments=(";T1 M6 (V)", ";T2 M6 (F)"))
            for b in gcode.blocks:
                if "[" in b.name():
                    self.assertEqual(b[0], ";T2 M6 (F)" if "floor" in b.name()
                                     else ";T1 M6 (V)")
            names = [b.name() for b in gcode.blocks if b.enable]
            self.assertEqual(names[:3 if endmill else 2], [
                "a [floor:-1]", "a [vcarve]", "a [cleanup]"
            ][0 if endmill else 1:])
            cleared = []
            if endmill:
                self.assertEqual(gcode.blocks[sel[0][0]].name(), names[0])
                # Offset pockets the floor, with its hole
                bids = [sel[0][0]]
                with mock.patch.object(CNC, "vars", dict(CNC.vars)):
                    pocket(bids, "Full pocket", "inside", False, 0.0, False,
                           3, "Ignore all islands", True, endmill, 0.4, gcode,
                           App(), ";T4 M6 (O)")
                lines = gcode.blocks[bids[0]]
                self.assertEqual([line for line in lines if "M6" in line],
                                 [";T4 M6 (O)"])
                self.assertEqual(lines[0], ";T4 M6 (O)")
                for path in gcode.toPath(bids[0]):
                    points = [seg.A[:2] for seg in path] + [path[-1].B[:2]]
                    cleared.append(LineString(points).buffer(endmill / 2))
                self.assertLess(
                    (shapely.union_all(cleared) - flat.buffer(TOL)).area, 1e-3)
            cleanup = next(b for b in gcode.blocks
                           if b.name() == "a [cleanup]")
            points = self.cut(cleanup)
            self.assertAlmostEqual(min(p[2] for p in points), -1.0)
            # on the floor only, so the walls are not cut
            for x, y, z in points:
                self.assertTrue(flat.buffer(TOL).covers(Point(x, y)))
            # the lines are at most a step apart, and next to the carved walls
            lines = [flat.boundary.buffer(0.11)]
            lines += [LineString([here[:2], there[:2]]).buffer(0.11)
                      for here, there, _feed in self.moves(cleanup)]
            left = flat - shapely.union_all(lines + cleared)
            self.assertLess(left.buffer(-0.02).area, 1e-3)
            gcode.undo()
            if endmill:
                gcode.undo()
            self.assertEqual([b.name() for b in gcode.blocks], ["a", "b"])

    def test_cleanup_endmill_too_large(self):
        gcode, _sel, msg = self.run_([("a", self.square(0, 5))], limit=1.0,
                                     endmill=6.0, cleanstep=0.5)
        self.assertIn("doesn't fit", msg)
        self.assertEqual([b.name() for b in gcode.blocks if b.enable],
                         ["a [vcarve]", "a [cleanup]"])

    def test_in_place(self):
        gcode, _sel, _msg = self.run_([("a", self.square(0, 20))], inplace=True,
                                      limit=1.0, endmill=2.0, cleanstep=0.2)
        self.assertEqual([b.name() for b in gcode.blocks],
                         ["a [floor:-1]", "a [vcarve]", "a [cleanup]"])
        gcode.undo()
        self.assertEqual([b.name() for b in gcode.blocks], ["a"])

    def surface(self, blocks, grid):
        """Depth cut by a sharp V-bit in the grid points"""
        depth = numpy.zeros(len(grid))
        for block_ in blocks:
            for here, there, _feed in self.moves(block_):
                n = int(numpy.linalg.norm(there - here) / 0.1) + 1
                points = here + numpy.linspace(0, 1, n + 1)[:, None] * (
                    there - here)
                off = numpy.hypot(grid[:, None, 0] - points[None, :, 0],
                                  grid[:, None, 1] - points[None, :, 1])
                z = points[None, :, 2] + off * SLOPE
                depth = numpy.minimum(depth, z.min(axis=1))
        return depth

    def test_raised(self):
        # an L (not symmetrical): one leg is a ridge, the other has a flat top
        outline = [(0, 0), (12, 0), (12, 1.5), (7, 1.5), (7, 9), (0, 9), (0, 0)]
        shape = Polygon(outline)
        lines = [f"g{int(i > 0)} x{x} y{y}" for i, (x, y) in enumerate(outline)]
        height = 2.0
        gcode, _sel, _msg = self.run_([("a", lines)], limit=height,
                                      base=height, margin=4.0, cleanstep=0.2)
        x, y = numpy.meshgrid(numpy.arange(-3, 15, 0.37),
                              numpy.arange(-3, 12, 0.37))
        grid = numpy.column_stack([x.ravel(), y.ravel()])
        z = self.surface([b for b in gcode.blocks if b.enable], grid)
        points = shapely.points(grid)
        inside = shapely.contains(shape, points)
        # not mirrored: sloped up from the outline, all around is cut away
        walls = shapely.distance(shape.exterior, points) * SLOPE - height
        left = (z - numpy.minimum(walls, 0.0))[inside]
        self.assertGreater(left.min(), -TOL * SLOPE)
        # surface() samples the path by 0.1, up to a half of it is left
        self.assertLess(left.max(), (0.05 + TOL) * SLOPE)
        self.assertGreater(z[~inside].min(), -height - TOL)
        self.assertLess(z[~inside].max(), -height + 0.1 * SLOPE + TOL)

    def test_inlay(self):
        # an L (not symmetrical) with a narrow end and a hole, and a square
        shape = ["g0 x0 y0", "g1 x12 y0", "g1 x12 y1.5", "g1 x7 y3",
                 "g1 x7 y9", "g1 x0 y9", "g1 x0 y0"]
        blocks = [("a", shape, self.square(2, 4)),
                  ("b", [line.replace("x", "x1") for line in
                         self.square(3, 7)])]
        pocket_, base, limit, allowance = 2.0, 1.5, 2.5, 0.05
        gcode, sel, _msg = self.run_(blocks, (0, 1), limit=pocket_,
                                     cleanstep=0.2, stepdown=1.0)
        cut = [b for b in gcode.blocks if b.enable]
        for a in (0.0, allowance):
            gcode, sel, _msg = self.run_(
                blocks, (0, 1), limit=limit, base=base, margin=4.0,
                allowance=a, mirror=True, cleanstep=0.2, stepdown=1.0)
            plug = [b for b in gcode.blocks if b.enable]
            self.assertEqual([b.name() for b in plug],
                             ["a [vcarve]", "a [cleanup]"])
            x, y = numpy.meshgrid(numpy.arange(-3, 20, 0.37),
                                  numpy.arange(-3, 12, 0.37))
            grid = numpy.column_stack([x.ravel(), y.ravel()])
            hole = self.surface(cut, grid)
            # flipped over the middle of the shapes
            x0, x1 = 0.0, 17.0
            grid[:, 0] = x0 + x1 - grid[:, 0]
            part = -base - self.surface(plug, grid)
            gap = part - hole
            self.assertGreater(gap.min(), -TOL * SLOPE)
            # it touches all of the walls
            wall = (hole < -0.1) & (part < -0.1) & (hole > -base + 0.1)
            self.assertGreater(wall.sum(), 100)
            self.assertLess(gap[wall].max(), (a + 2 * TOL) * SLOPE)
            self.assertGreater(gap[wall].min(), (a - TOL) * SLOPE)
            # the glue gap, the saw gap
            self.assertAlmostEqual(part.min(), -base, 2)
            self.assertAlmostEqual(gap[hole > -0.01].max(), limit - base, 1)
            gcode.undo()
            self.assertTrue(all(b.enable for b in gcode.blocks))
            self.assertEqual(len(gcode.blocks), 2)

    def test_warnings(self):
        _gcode, _sel, msg = self.run_([("a", self.square(0, 20))], limit=1.0)
        self.assertIn("uncut", msg)
        gcode, sel, msg = self.run_([("a [vcarve]", self.square(0, 20))])
        self.assertIn("already", msg)
        self.assertEqual((len(gcode.blocks), sel), (1, []))

    def test_plunge_feed(self):
        gcode, sel, _msg = self.run_([("a", self.square(0, 4))])
        for here, there, feed in self.moves(gcode.blocks[sel[0][0]]):
            down = here[2] - there[2]
            if down > 0.01:
                self.assertLess(feed * down / math.dist(here, there),
                                CNC.vars["cutfeedz"] * 1.02)


if __name__ == "__main__":
    unittest.main()
