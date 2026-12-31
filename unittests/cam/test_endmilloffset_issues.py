"""Offset plugin on the drawings attached to GitHub issues.

The files in offset/ are attached to the issues, named <issue>-<name> as
https://github.com/vlachoudis/bCNC/issues/<issue> (#N in the tests below).
Most were reported against the old Profile and Pocket tools, replaced by
Offset.
Every toolpath is checked for what a toolpath has to be, not against a
stored result:
- it stays (at least) the tool radius away from the shapes, a single
  profile exactly the tool radius,
- a pocket stays in its outline and out of the islands,
- a full pocket leaves nothing that the tool fits into uncut.
Distances are allowed the tolerance of the tiny segments the plugin
removes (2 % of the radius).
The plugin takes long on drawings of many short lines (the time grows with
the square of the segments): of those only the parts with the edge case are
used.
"""
import os
import sys
import time
import unittest
from unittest import mock
from math import ceil, cos, hypot, pi, sin

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

import fileformats
from bmath import Vector
from fileformats.dxf import groupHoles
from GCode import Block, GCode
from plugins.endmilloffset import _onceAround, pocket

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "offset")
ISLANDS = "Regard all islands except tabs"
NO_ISLANDS = "Ignore all islands"


class App:
    def setStatus(self, *args):
        pass

    def cancelled(self):
        return False


def load(name, group=lambda paths: [[path] for path in paths]):
    """The drawing, a DXF with one block per shape unless grouped as the
    import does, with the holes in the block of their outline"""
    gcode = GCode()
    filename = os.path.join(HERE, name)
    with mock.patch("fileformats.dxf.groupHoles", group):
        fileformats.find(filename).load(gcode, filename)
    return gcode


def shapeBlocks(gcode):
    """Blocks with something to cut: no Header/Footer, nothing empty"""
    return [bid for bid, block in enumerate(gcode.blocks)
            if block.name() not in ("Header", "Footer")
            and gcode.toPath(bid)]


def markIslands(gcode, bids):
    for bid in bids:
        gcode.blocks[bid].addOperation("island")


def nestedIslands(gcode):
    """Mark the shapes inside of another one as islands (the holes of
    letters, one block each in a DXF), return the others"""
    bids = shapeBlocks(gcode)
    paths = {bid: gcode.toPath(bid)[0] for bid in bids}
    boxes = {bid: path.bbox() for bid, path in paths.items()}

    def within(a, b):  # box a in box b
        return (boxes[b][0] <= boxes[a][0] and boxes[b][1] <= boxes[a][1]
                and boxes[a][2] <= boxes[b][2] and boxes[a][3] <= boxes[b][3])

    inner = [bid for bid in bids
             if any(other != bid and within(bid, other)
                    and paths[bid].isClosed() and paths[other].isClosed()
                    and paths[bid].isPathInside(paths[other]) == 1
                    for other in bids)]
    markIslands(gcode, inner)
    return [bid for bid in bids if bid not in inner]


class Result:
    """Toolpath of one run of the plugin and the shapes it was made from"""

    def __init__(self, gcode, selected, operation, side, diameter,
                 islands=ISLANDS, climb=False, additional=0.0,
                 overcut=False, count=3, link=True, stepover=0.4):
        blocks = gcode.blocks
        self.radius = diameter / 2.0 - additional
        self.outlines = {bid: gcode.toPath(bid) for bid in selected}
        regarded = {ISLANDS: range(len(blocks)),
                    "Regard only selected islands": selected}.get(islands, [])
        self.islands = [path for bid in regarded
                        if blocks[bid].operationTest("island")
                        and not blocks[bid].operationTest("tab")
                        for path in gcode.toPath(bid)]
        self.selected = list(selected)
        # the blocks that got a toolpath, those without get no new block
        generated = []
        add = gcode.addPathsUndo

        def spy(results, *args, **kwargs):
            generated.extend(sorted(bid for bid, paths in results if paths))
            return add(results, *args, **kwargs)

        start = time.process_time()  # CPU: not slower with parallel tests
        with mock.patch.object(gcode, "addPathsUndo", spy):
            self.message = pocket(self.selected, operation, side, climb,
                                  additional, overcut, count, islands, link,
                                  diameter, stepover, gcode, App())
        self.time = time.process_time() - start
        # selected became the new blocks, in the same order
        self.paths = {bid: gcode.toPath(new)
                      for bid, new in zip(generated, self.selected)}
        self.tolerance = self.radius * 0.02 + 1e-3

    def toolpath(self, bid):
        return self.paths.get(bid, [])

    def shapes(self, bid):
        return [seg for path in self.outlines[bid] + self.islands
                for seg in path]


def points(paths, step):
    """Points along the paths, at most step apart"""
    for path in paths:
        for seg in path:
            n = max(1, int(ceil(seg.length() / step)))
            for k in range(n + 1):
                yield seg.distPoint(seg.length() * k / n)


class Grid:
    """Segments hashed in square cells, for the distance to the nearest
    segment closer than a cell"""

    def __init__(self, segments, cell):
        self.cell = cell
        self.cells = {}
        for seg in segments:
            for i in range(int(seg.minx // cell), int(seg.maxx // cell) + 1):
                for j in range(int(seg.miny // cell),
                               int(seg.maxy // cell) + 1):
                    self.cells.setdefault((i, j), []).append(seg)

    def near(self, P):
        i, j = int(P[0] // self.cell), int(P[1] // self.cell)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                yield from self.cells.get((i + di, j + dj), ())

    def within(self, P, distance):
        """Is a segment closer to P than distance (<= cell)"""
        x, y = P[0], P[1]
        return any(seg.minx - x <= distance and x - seg.maxx <= distance
                   and seg.miny - y <= distance and y - seg.maxy <= distance
                   and seg.distance(P) <= distance  # its box first
                   for seg in self.near(P))

    def distance(self, P):
        """To the nearest segment, inf when farther than a cell"""
        return min((seg.distance(P) for seg in self.near(P)),
                   default=float("inf"))


class OffsetCase(unittest.TestCase):
    def assertFinished(self, result, seconds):
        self.assertLess(result.time, seconds, "took too long")

    def assertClear(self, result, bid):
        """No toolpath point closer to the shapes than the tool radius"""
        paths = result.toolpath(bid)
        self.assertTrue(paths, "no toolpath")
        limit = result.radius - result.tolerance
        shapes = Grid(result.shapes(bid), limit)
        for P in points(paths, result.radius / 2):
            self.assertFalse(shapes.within(P, limit),
                             f"toolpath at {P} cuts into the shape")

    def assertProfile(self, result, bid, contours=1):
        """A single profile: closed contours, exactly radius from shapes"""
        paths = result.toolpath(bid)
        self.assertEqual(len(paths), contours)
        shapes = Grid(result.shapes(bid), result.radius + result.tolerance)
        for path in paths:
            self.assertTrue(path.isClosed())
            for P in points([path], result.radius / 4):
                self.assertAlmostEqual(shapes.distance(P), result.radius,
                                       delta=result.tolerance,
                                       msg=f"point {P}")

    # The toolpath clear of the shapes (assertClear) cannot cross them:
    # one point tells on which side of a shape a whole toolpath is
    def assertInArea(self, result, bid):
        """Toolpath in the outline of its pocket and out of the islands"""
        outlines = result.outlines[bid]
        for path in result.toolpath(bid):
            P = path[0].A
            self.assertTrue(any(path.isInside(P) for path in outlines),
                            f"toolpath at {P} out of the pocket")
        self.assertNotInIslands(result, bid)

    def assertNotInIslands(self, result, bid):
        for path in result.toolpath(bid):
            P = path[0].A
            self.assertFalse(any(island.isInside(P)
                                 for island in result.islands),
                             f"toolpath at {P} in an island")

    def assertCleared(self, result, bid, samples=70):
        """Every place of the pocket the tool fits into is cut: a point
        farther than the radius from all shapes has the toolpath closer
        than the radius. Sampled on a grid of samples x samples"""
        r = result.radius
        outlines = result.outlines[bid]
        segs = [seg for path in result.toolpath(bid) for seg in path]
        self.assertTrue(segs, "no toolpath")
        box = [min(p.bbox()[0] for p in outlines),
               min(p.bbox()[1] for p in outlines),
               max(p.bbox()[2] for p in outlines),
               max(p.bbox()[3] for p in outlines)]
        step = max(box[2] - box[0], box[3] - box[1]) / samples
        shapes = Grid(result.shapes(bid), r + result.tolerance)
        toolpath = Grid(segs, r * 1.01)
        missed = []
        y = box[1] + step / 2
        while y < box[3]:
            x = box[0] + step / 2
            while x < box[2]:
                P = Vector(x, y)
                if (not shapes.within(P, r + result.tolerance)
                        and not toolpath.within(P, r * 1.01)
                        and any(path.isInside(P) for path in outlines)
                        and not any(island.isInside(P)
                                    for island in result.islands)):
                    missed.append(P)
                x += step
            y += step
        self.assertFalse(missed, f"{len(missed)} places left uncut, "
                                 f"e.g. {missed[:3]}")

    def assertPocket(self, result, bid):
        self.assertClear(result, bid)
        self.assertInArea(result, bid)
        self.assertCleared(result, bid)


# ----------------------------------------------------------------------------
class TestCircle(OffsetCase):
    """#126, #842: a circle of one arc, start and end in the same point"""

    def test_profiles(self):
        # #126, #842: inside and outside profile of a circle of one arc, start
        # and end in the same point: one closed contour of the right length
        for side, radius in (("inside", 50 - 1.5875), ("outside", 51.5875)):
            gcode = load("842-simple-circle.dxf")
            result = Result(gcode, [0], "Single profile", side, 3.175)
            self.assertProfile(result, 0)
            self.assertAlmostEqual(result.toolpath(0)[0].length(),
                                   2 * pi * radius, 3)

    def test_full_pocket(self):
        # #1845: a full pocket of a circle went round forever
        gcode = load("842-simple-circle.dxf")
        result = Result(gcode, [0], "Full pocket", "inside", 6.0)
        self.assertFinished(result, 10)
        self.assertPocket(result, 0)


class TestShapeTooSmall(OffsetCase):
    def test_narrow_rectangles_skipped(self):
        # #965: two rectangles 2.6 wide don't fit a 3.2 end mill, that
        # failed the whole operation instead of the others getting pockets
        gcode = load("965-plank-display.dxf")
        result = Result(gcode, [1, 2, 3, 4, 5], "Full pocket", "inside", 3.2)
        self.assertEqual(sorted(result.paths), [1, 2, 3])
        for bid in (1, 2, 3):
            self.assertPocket(result, bid)

    def test_all_rectangles(self):
        # #965: the same drawing with a tool that fits all of them
        gcode = load("965-plank-display.dxf")
        result = Result(gcode, [1, 2, 3, 4, 5], "Full pocket", "inside", 2.0)
        self.assertEqual(sorted(result.paths), [1, 2, 3, 4, 5])
        for bid in result.paths:
            self.assertPocket(result, bid)

    def test_gap_as_wide_as_the_tool(self):
        # #994: a 2 mm gap and a 2 mm end mill never finished
        for diameter in (2.0, 1.999):
            gcode = load("994-test.dxf")
            result = Result(gcode, [0, 1], "Full pocket", "inside", diameter)
            self.assertFinished(result, 10)
            for bid in (0, 1):
                self.assertPocket(result, bid)

    def test_no_room_inside_any(self):
        # #1082: the outlines are the islands offset by 3, a 6 mm end mill
        # fits nowhere between them: nothing, but no crash either
        gcode = load("1082-union_5.ngc")
        result = Result(gcode, [2, 3], "Full pocket", "inside", 6.0)
        self.assertEqual(result.paths, {})


class TestOvercut(OffsetCase):
    def test_profile_then_pocket(self):
        # #517: inside profile, offset 0.5, overcut, then a pocket of it
        # spun forever
        gcode = load("517-bugReport.dxf")
        result = Result(gcode, [0], "Single profile", "inside", 6.35,
                        additional=-0.5, overcut=True)
        self.assertClear(result, 0)
        self.assertInArea(result, 0)
        gcode = load("517-bugReport.dxf")
        result = Result(gcode, [0], "Full pocket", "inside", 6.35,
                        additional=-0.5, overcut=True)
        self.assertFinished(result, 10)
        self.assertPocket(result, 0)


class TestPocketIslands(OffsetCase):
    """#1536: pockets with islands, the test drawings of the pocket with
    islands plugin, the first shape is the outline, the others islands"""

    def full(self, name, diameter):
        gcode = load(name)
        bids = shapeBlocks(gcode)
        markIslands(gcode, bids[1:])
        result = Result(gcode, bids[:1], "Full pocket", "inside", diameter)
        self.assertFinished(result, 30)
        self.assertPocket(result, bids[0])

    def test_circles(self):
        # a circle (one arc) with a concentric circle island (one arc): the
        # ring between two shapes without corners
        self.full("1536-circles.dxf", 5.0)

    def test_islands_crossing_the_outline(self):
        # two circle islands sticking out of the circle outline: the pocket
        # is the circle without them, its edge partly the islands
        self.full("1536-intersecCircle.dxf", 10.0)

    def test_passes_of_island_and_outline_merge(self):
        # a pentagon island 17 from an irregular outline: the passes of the
        # outline and of the island meet and merge into one contour
        self.full("1536-intersectIsland.dxf", 5.0)

    def test_squares_crossing(self):
        # a square island over the bottom edge of the outline: the pocket is
        # a U, the island's offsets end on the outline
        self.full("1536-intersectSquares.dxf", 5.0)

    def test_N(self):
        # a concave island (an N): its inside corners and the notches between
        # its legs
        self.full("1536-N.dxf", 5.0)

    def test_rectangle(self):
        # a rectangle island 28 to 41 from the sides of the outline: the
        # passes meet at different depths on each side
        self.full("1536-rectangle.dxf", 5.0)

    def test_narrow_rectangle(self):
        # a 160 x 8 slot with a 5 mm end mill: one pass and a smaller last
        # one, no island
        self.full("1536-fraised8.dxf", 5.0)

    def test_triangle(self):
        # a triangle with cut corners (short edges) and a circle island
        self.full("1536-triangle.dxf", 5.0)

    def test_triangle_without_island(self):
        # the same triangle, a notch of its outline in place of the island:
        # a concave outline
        self.full("1536-triangle2.dxf", 5.0)

    def test_islands_in_and_out_of_the_outline(self):
        # a circle island in the outline and two triangle islands out of it,
        # those are no part of the pocket
        self.full("1536-triangle3.dxf", 5.0)

    def test_triangle4(self):
        # linking segments went over the islands with 2 and 5 mm end mills
        self.full("1536-triangle4.dxf", 5.0)

    def test_triangle4_small_tool(self):
        # The tips of two islands are 10 below the outline: with a 2 mm end
        # mill the 5th pass of the islands touches the one of the outline.
        # Touching, they were not found inside of it (_nesting), became
        # outlines and vanished, the next passes cut over the islands. See
        # TestOffsetIslands.test_island_touching_a_pass for the same in
        # small.
        self.full("1536-triangle4.dxf", 2.0)

    def test_triangles5(self):
        # two islands 6.7 and 7.3 from the outline, a 5 mm end mill: narrow
        # passages between the islands and the outline
        self.full("1536-triangles5.dxf", 5.0)

    def test_island_out_of_the_outline(self):
        # triangles5 and two more islands out of the outline, ignored
        self.full("1536-triangles6.dxf", 5.0)

    def test_logo(self):
        # milling into the islands, uneven stepover (0.8 mm end mill)
        for name, bid, diameter in (("1536-pocket_island_bug.ngc", 1, 1.0),
                                    ("1536-logo_spoje_islandtest.ngc", 9,
                                     0.8)):
            with self.subTest(name=name):
                result = Result(load(name), [bid], "Full pocket", "inside",
                                diameter)
                self.assertFinished(result, 30)
                self.assertPocket(result, bid)


class TestImportedHoles(OffsetCase):
    """The import puts holes in the block of their outline: no islands"""

    def test_pocket(self):
        for name, diameter in (("1536-circles.dxf", 5.0),
                               ("1536-triangles5.dxf", 5.0),
                               ("1536-01_Behenno.dxf", 1.0)):
            gcode = load(name, groupHoles)
            holes = {bid: gcode.toPath(bid)[:-1]  # the outline is the last
                     for bid in shapeBlocks(gcode)
                     if len(gcode.toPath(bid)) > 1}
            self.assertTrue(holes)
            result = Result(gcode, holes, "Full pocket", "inside", diameter)
            for bid, result.islands in holes.items():
                with self.subTest(name=name, block=bid):
                    self.assertPocket(result, bid)


class TestLetters(OffsetCase):
    """#1536: letters with a 1 mm end mill, the holes are islands. The
    "C" of Besancon failed with the old pocket tool."""

    def letters(self, name, outer=None, diameter=1.0):
        gcode = load(name)
        nested = nestedIslands(gcode)
        outer = nested if outer is None else outer
        result = Result(gcode, outer, "Full pocket", "inside", diameter)
        self.assertFinished(result, 20)
        for bid in outer:
            with self.subTest(block=bid):
                if result.outlines[bid][0].isClosed():
                    self.assertPocket(result, bid)
        return result

    def test_behenno(self):
        # letters of many short lines, their holes (two in the B, one in the e
        # and the o) as islands, 1 mm end mill
        self.letters("1536-01_Behenno.dxf")

    def test_c_cedilla(self):
        # the "c" of Besancon (block 3) and its cedilla (block 11), the
        # other letters are those of Behenno again
        self.letters("1536-02_Besancon.dxf", [3, 11])

    def test_a_climb_milling(self):
        # #1989 (comment 7460677198, the same letters in cadran_v3.dxf):
        # climb milling with a 1 mm end mill, the toolpath of the "a" of
        # Besancon (block 5) ran out of the letter, into its outline: a
        # crossing 1e-6 past the end of an arc split it into an almost
        # full circle
        for climb in (False, True):
            gcode = load("1536-02_Besancon.dxf")
            nestedIslands(gcode)
            result = Result(gcode, [5], "Full pocket", "inside", 1.0,
                            climb=climb)
            with self.subTest(climb=climb):
                self.assertPocket(result, 5)

    def test_nine_and_an_open_path(self):
        # the 9 (of 04_Numbers.dxf too) with its hole and a separate open
        # path, closed with a warning. A 3 mm end mill: a 1 mm one takes
        # 14 s, the edge cases are the same
        result = self.letters("1536-9.dxf", [0, 2], 3.0)
        self.assertIn("OPEN", result.message)
        self.assertIn(0, result.paths)


class TestProfile(OffsetCase):
    def test_arcs_not_meeting_the_lines(self):
        # #1540: arcs not quite tangent to the lines (from arcfit) left
        # tiny segments in the offset, removed with the arc next to them
        gcode = load("1536-pocket_island_bug.ngc")
        result = Result(gcode, [1], "Single profile", "outside", 5.0,
                        islands=NO_ISLANDS)
        self.assertProfile(result, 1)

    def test_slide_outline(self):
        # #801: outside profile of 1240 segments never finished
        gcode = load("801-slide.dxf")
        result = Result(gcode, [22], "Single profile", "outside", 3.175)
        self.assertFinished(result, 30)
        self.assertProfile(result, 22)

    def test_segment_as_long_as_the_radius(self):
        # #1981: segments lost where a segment is as long as the radius
        for side in ("outside", "inside"):
            with self.subTest(side=side):
                result = Result(load("1981-cut_test.dxf"), [0],
                                "Single profile", side, 0.2)
                self.assertProfile(result, 0)

    def test_rest_machining(self):
        # #1982: extra loops in the profile
        result = Result(load("1982-rest_machining_6.ngc"), [1],
                        "Single profile", "outside", 2.0)
        self.assertProfile(result, 1)

    def test_neck_between_radius_and_diameter(self):
        # #1988: where only a part of the tool fits, removing the tiny
        # segments broke the corner of the profile
        result = Result(load("1988-remove_zero_length.ngc"), [1],
                        "Single profile", "inside", 2.0)
        self.assertProfile(result, 1)


class TestPocket(OffsetCase):
    def test_tiny_end_mill(self):
        # #1046: with a 0.1 mm end mill a segment went out of the shape
        result = Result(load("1046-pocket_problem.ngc"), [1], "Full pocket",
                        "inside", 0.1)
        self.assertFinished(result, 30)
        self.assertPocket(result, 1)

    def test_tiny_end_mill_half_stepover(self):
        # #1894: 0.1 mm end mill, 50 % stepover, froze bCNC
        gcode = load("1894-problema_pocket.ngc")
        result = Result(gcode, [2, 3, 4, 5], "Full pocket", "inside", 0.1,
                        stepover=0.5)
        self.assertFinished(result, 30)
        for bid in (2, 3, 4, 5):
            with self.subTest(block=bid):
                self.assertPocket(result, bid)

    def test_overlapping_open_path(self):
        # #1805: one open path running around several rectangles, froze
        # with a 4 mm end mill; closed with a warning
        result = Result(load("1805-pocket_errors.ngc"), [2], "Full pocket",
                        "inside", 4.0)
        self.assertFinished(result, 10)
        self.assertIn("OPEN", result.message)

    def test_several_blocks_with_islands(self):
        # #1082: profile and pocket of several blocks went to wrong blocks
        gcode = load("1082-union_5.ngc")
        result = Result(gcode, [2, 3], "Full pocket", "inside", 2.0)
        for bid in (2, 3):
            with self.subTest(block=bid):
                self.assertPocket(result, bid)

    def test_outline_traced_twice(self):
        # #1047, #1052: dxf2gcode wrote every outline twice around, the
        # offsets of the two copies cancelled each other out and nothing
        # was left: once around, with a warning
        gcode = load("1047-test2noComp.ngc")
        result = Result(gcode, [1, 2], "Full pocket", "inside", 1.0)
        self.assertIn("more than once", result.message)
        for bid in (1, 2):
            # twice around a point is inside of it 0 times (even-odd)
            for path in result.outlines[bid]:
                self.assertTrue(_onceAround(path))
            self.assertPocket(result, bid)


class TestOutsideIslands(OffsetCase):
    def test_island_in_the_outline(self):
        # #1082: the outline is the island offset by 3; its outside profile
        # also cut inside of the island, an island is never to be cut
        gcode = load("1082-union_5.ngc")
        result = Result(gcode, [3], "Single profile", "outside", 6.0)
        self.assertNotInIslands(result, 3)
        # the profile of the outline (it passes 2 from the next island,
        # out of the outline: an outside profile does not go around those)
        result.islands = []
        self.assertProfile(result, 3)


# ----------------------------------------------------------------------------
# Issues without a drawing attached, the shapes described in them
# ----------------------------------------------------------------------------
def square(x0, y0, x1, y1):
    return polygon((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def polygon(*points):
    """Closed polygon through the points, in their order"""
    return ([f"g0 x{points[0][0]:g} y{points[0][1]:g}"]
            + [f"g1 x{x:g} y{y:g}" for x, y in points[1:] + points[:1]])


def lines(points):
    return ([f"g0 x{points[0][0]:.6f} y{points[0][1]:.6f}"]
            + [f"g1 x{x:.6f} y{y:.6f}" for x, y in points[1:]])


def arcs(cx, cy, r, n):
    """Circle of n arcs (one: start and end in the same point)"""
    lines = [f"g0 x{cx + r:.6f} y{cy:.6f}"]
    for k in range(1, n + 1):
        a, b = 2 * pi * (k - 1) / n, 2 * pi * k / n
        lines.append(f"g3 x{cx + r * cos(b):.6f} y{cy + r * sin(b):.6f}"
                     f" i{-r * cos(a):.6f} j{-r * sin(a):.6f}")
    return lines


def make(*blocks):
    """GCode of blocks (name, [lines of a shape, ...])"""
    gcode = GCode()
    gcode.blocks = []
    for name, shapes in blocks:
        block = Block(name)
        for shape in shapes:
            block.extend(shape)
        gcode.blocks.append(block)
    return gcode


def radii(paths, step=0.5):
    """Smallest and largest distance of each path from the origin"""
    return [(min(hypot(*P) for P in points([path], step)),
             max(hypot(*P) for P in points([path], step)))
            for path in paths]


CW, CCW = 1, -1


class TestCutDirection(OffsetCase):
    """#881, #897, #321: conventional milling (with a spindle turning
    clockwise) cuts inside of a shape clockwise, outside counterclockwise
    and around an island counterclockwise, climb milling the other way
    round, whatever the direction the shape was drawn in"""

    RECT = [(0, 0), (40, 0), (40, 30), (0, 30)]

    def directions(self, side, climb, shape, overcut=False):
        gcode = make(("rect", [shape]))
        result = Result(gcode, [0], "Single profile", side, 3.0,
                        climb=climb, overcut=overcut)
        return [path.direction() for path in result.toolpath(0)]

    def test_profiles(self):
        # a rectangle drawn both ways, with and without overcut (the overcut
        # moves must not turn the direction): inside and outside, conventional
        # and climb milling
        for side, climb, expected in (("inside", False, CW),
                                      ("inside", True, CCW),
                                      ("outside", False, CCW),
                                      ("outside", True, CW)):
            for drawn in (self.RECT, self.RECT[::-1]):
                for overcut in (False, True):
                    with self.subTest(side=side, climb=climb,
                                      drawn=drawn[1], overcut=overcut):
                        self.assertEqual(
                            self.directions(side, climb, polygon(*drawn),
                                            overcut),
                            [expected])

    def test_around_an_island(self):
        # the contour around an island runs the other way than the one along
        # the outline (the tool cuts with the same side), profile and pocket
        for climb, outline, island in ((False, CW, CCW), (True, CCW, CW)):
            for operation in ("Single profile", "Full pocket"):
                gcode = make(("pocket", [square(0, 0, 40, 30)]),
                             ("isl [island]", [square(10, 10, 20, 20)]))
                result = Result(gcode, [0], operation, "inside", 3.0,
                                climb=climb, link=False)
                paths = sorted(result.toolpath(0), key=lambda p: p.length())
                # the shortest one around the island is the first one
                # around it, the longest one along the outline
                first = next(path for path in paths
                             if path.isInside(Vector(15, 15)))
                with self.subTest(climb=climb, operation=operation):
                    self.assertEqual(paths[-1].direction(), outline)
                    self.assertEqual(first.direction(), island)


class TestAdditionalOffset(OffsetCase):
    """#1989, #822, #524, #1270: the additional offset moves the toolpath
    closer to the shapes (positive) or farther from them (negative)"""

    def test_profile(self):
        # single profile inside (with an island) and outside: exactly
        # radius - additional from the shapes
        for additional in (0.5, -0.5):
            for side in ("inside", "outside"):
                # an island in an outside profile is TestOutsideIslands
                island = [square(10, 10, 20, 20)] if side == "inside" else []
                gcode = make(("pocket", [square(0, 0, 40, 30)]),
                             ("isl [island]", island))
                result = Result(gcode, [0], "Single profile", side, 3.0,
                                additional=additional)
                with self.subTest(additional=additional, side=side):
                    self.assertProfile(result, 0, contours=1 + len(island))

    def test_pocket(self):
        # full pocket with an island: radius - additional from the outline
        # and the island, and still cleared everywhere the tool fits
        for additional in (0.5, -0.5):
            gcode = make(("pocket", [square(0, 0, 40, 30)]),
                         ("isl [island]", [square(10, 10, 20, 20)]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                            additional=additional)
            with self.subTest(additional=additional):
                self.assertPocket(result, 0)

    def test_stepover_of_the_diameter(self):
        # #1782: the passes after the first are a stepover of the tool
        # diameter apart, not of the offset
        for additional in (0.0, 0.5, -0.5):
            gcode = make(("circle", [arcs(0, 0, 20, 4)]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                            additional=additional, link=False)
            rings = sorted((r for r, _ in radii(result.toolpath(0))),
                           reverse=True)
            with self.subTest(additional=additional):
                self.assertAlmostEqual(rings[0], 20 - result.radius,
                                       delta=result.tolerance)
                self.assertAlmostEqual(rings[0] - rings[1], 0.4 * 3.0,
                                       delta=result.tolerance)

    def test_no_room_left(self):
        # #1047: an additional offset leaving no room for the tool
        gcode = make(("small", [square(0, 0, 10, 10)]))
        result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                        additional=-4.0)
        self.assertEqual(result.paths, {})


class TestStepover(OffsetCase):
    def test_passes_a_stepover_apart(self):
        # #1989, #1536 (logo_spoje): passes 0.65 and 1.28 apart, the
        # stepover is 0.4 of the diameter at most
        for stepover in (0.4, 0.25, 0.5):
            gcode = make(("circle", [arcs(0, 0, 20, 4)]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                            link=False, stepover=stepover)
            rings = radii(result.toolpath(0))
            outer = sorted((r for _, r in rings), reverse=True)
            inner = sorted((r for r, _ in rings), reverse=True)
            with self.subTest(stepover=stepover):
                for a, b in zip(inner, outer[1:]):
                    self.assertLessEqual(a - b, stepover * 3.0
                                         + result.tolerance)
                self.assertLess(outer[-1], result.radius)  # center cut

    def test_custom_offset_count(self):
        # asked for in #1536: the given number of passes, from the outline
        for count in (1, 3, 5):
            gcode = make(("circle", [arcs(0, 0, 20, 4)]))
            result = Result(gcode, [0], "Custom offset count", "inside",
                            3.0, count=count, link=False)
            rings = sorted((r for r, _ in radii(result.toolpath(0))),
                           reverse=True)
            with self.subTest(count=count):
                self.assertEqual(len(rings), count)
                for k, ring in enumerate(rings):
                    self.assertAlmostEqual(ring, 20 - 1.5 - k * 1.2,
                                           delta=result.tolerance)

    def test_custom_count_larger_than_a_pocket(self):
        # more passes than fit: it stops where the pocket is cleared
        gcode = make(("circle", [arcs(0, 0, 5, 4)]))
        result = Result(gcode, [0], "Custom offset count", "inside", 3.0,
                        count=50)
        self.assertPocket(result, 0)


class TestOvercutPocket(OffsetCase):
    """#1990, #840, #829: overcut of a pocket goes into the corners of the
    outline on the first pass only"""

    def contours(self, overcut):
        gcode = make(("pocket", [square(0, 0, 40, 30)]))
        result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                        overcut=overcut, link=False)
        return result, sorted(result.toolpath(0), key=lambda p: -p.length())

    def test_first_pass_only(self):
        # the overcut moves are on the first pass (more segments), the inner
        # passes are the same as without overcut (#1990: overcuts along the
        # bisectors of the inner passes)
        plain, without = self.contours(False)
        result, paths = self.contours(True)
        self.assertEqual(len(paths), len(without))
        self.assertGreater(len(paths[0]), len(without[0]))
        for path, other in zip(paths[1:], without[1:]):
            self.assertEqual(len(path), len(other))
            self.assertAlmostEqual(path.length(), other.length(), 6)

    def test_reaches_the_corners(self):
        # the tool reaches every inside corner of the outline: the first
        # pass comes exactly the radius close to it
        result, paths = self.contours(True)
        for corner in ((0, 0), (40, 0), (40, 30), (0, 30)):
            P = Vector(*corner)
            closest = min(seg.distance(P) for seg in paths[0])
            with self.subTest(corner=corner):
                self.assertAlmostEqual(closest, result.radius,
                                       delta=result.tolerance)

    def test_pocket_finishes(self):
        # #517: overcut and pocket hung with the old tools. The overcut moves
        # go diagonally into the corners, closer than the radius to the
        # edges (radius / sqrt 2), nothing else is
        result, paths = self.contours(True)
        self.assertFinished(result, 10)
        # the overcut moves go into the corners, the rest is a pocket
        result.radius *= 0.5 ** 0.5 * 0.99  # the corner diagonal
        self.assertClear(result, 0)


class TestIslandsSynthetic(OffsetCase):
    def test_island_on_the_outline(self):
        # #1040: an island sharing an edge (and the start) with the outline
        for island in (square(0, 10, 10, 20),
                       polygon((0, 0), (10, 0), (10, 10), (0, 10))):
            gcode = make(("pocket", [square(0, 0, 40, 30)]),
                         ("isl [island]", [island]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0)
            with self.subTest(island=island[0]):
                self.assertPocket(result, 0)

    def test_island_splits_the_pocket(self):
        # #1536, #220: a bar splits the pocket in two, both are cleared and
        # no link at the cutting depth runs across the bar
        for link in (True, False):
            gcode = make(("pocket", [square(0, 0, 40, 30)]),
                         ("bar [island]", [square(18, -5, 22, 35)]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                            link=link)
            with self.subTest(link=link):
                self.assertPocket(result, 0)

    def test_island_crossing_the_outline(self):
        # #1536: a bar island from inside out over the right edge: the pocket
        # goes around the part inside, the part outside is no matter
        gcode = make(("pocket", [square(0, 0, 40, 30)]),
                     ("bar [island]", [square(18, 10, 50, 20)]))
        result = Result(gcode, [0], "Full pocket", "inside", 3.0)
        self.assertPocket(result, 0)

    def test_empty_islands(self):
        # #1536: isSegInside() crashed on an empty island; a speck smaller
        # than the tiny segments removed is no island
        for island in (["g0 x5 y5"], ["g0 x5 y5", "g1 x5.001 y5"]):
            gcode = make(("pocket", [square(0, 0, 40, 30)]),
                         ("isl [island]", [island]))
            result = Result(gcode, [0], "Full pocket", "inside", 3.0)
            result.islands = []
            with self.subTest(island=island):
                self.assertPocket(result, 0)

    def test_islands_ignored(self):
        # "Ignore all islands": the pocket is cleared over the island too
        gcode = make(("pocket", [square(0, 0, 40, 30)]),
                     ("isl [island]", [square(10, 10, 20, 20)]))
        result = Result(gcode, [0], "Full pocket", "inside", 3.0,
                        islands=NO_ISLANDS)
        self.assertEqual(result.islands, [])
        self.assertPocket(result, 0)
        self.assertTrue(any(island.isInside(P) for island in
                            make(("i", [square(10, 10, 20, 20)])).toPath(0)
                            for P in points(result.toolpath(0), 1)))


class TestShapesSynthetic(OffsetCase):
    def test_circle_of_one_arc(self):
        # #126, #842
        for side, ring in (("inside", 8.5), ("outside", 11.5)):
            gcode = make(("circle", [arcs(0, 0, 10, 1)]))
            result = Result(gcode, [0], "Single profile", side, 3.0)
            with self.subTest(side=side):
                self.assertProfile(result, 0)
                self.assertAlmostEqual(result.toolpath(0)[0].length(),
                                       2 * pi * ring, 3)
        gcode = make(("circle", [arcs(0, 0, 10, 1)]))
        self.assertPocket(Result(gcode, [0], "Full pocket", "inside", 3.0),
                          0)

    def test_narrow_and_normal_together(self):
        # #965, #1349, #1870: a rectangle the tool does not fit in with
        # one it fits in, in one block and in two
        narrow, normal = square(0, 0, 2.6, 20), square(10, 0, 30, 20)
        for blocks, selected in (([("both", [narrow, normal])], [0]),
                                 ([("narrow", [narrow]),
                                   ("normal", [normal])], [0, 1])):
            for operation in ("Single profile", "Full pocket"):
                gcode = make(*blocks)
                result = Result(gcode, selected, operation, "inside", 3.2)
                bid = selected[-1]
                with self.subTest(blocks=len(blocks), operation=operation):
                    self.assertEqual(list(result.paths), [bid])
                    self.assertClear(result, bid)
                    for path in result.toolpath(bid):
                        self.assertGreater(path[0].A[0], 10)

    def test_slit(self):
        # #220: the outline runs to the inner contour and back along the
        # same line, a ring cut open by a slit of no width
        ring = polygon((0, 0), (40, 0), (40, 30), (0, 30), (0, 15), (10, 15),
                       (10, 20), (30, 20), (30, 10), (10, 10), (10, 15),
                       (0, 15))
        gcode = make(("ring", [ring]))
        result = Result(gcode, [0], "Full pocket", "inside", 3.0)
        self.assertFinished(result, 10)
        self.assertClear(result, 0)
        self.assertInArea(result, 0)

    STAR = [(20 + 15 * cos(pi / 2 + 4 * pi * k / 5),
             20 + 15 * sin(pi / 2 + 4 * pi * k / 5)) for k in range(6)]

    def test_star_finishes(self):
        # #220: a self intersecting star is no outline of a solid, only
        # no crash and no endless loop. Every line is offset on its own,
        # the toolpath is a self intersecting star again
        for operation, side in (("Single profile", "inside"),
                                ("Single profile", "outside"),
                                ("Full pocket", "inside")):
            gcode = make(("star", [lines(self.STAR)]))
            result = Result(gcode, [0], operation, side, 2.0)
            with self.subTest(operation=operation, side=side):
                self.assertFinished(result, 10)
                self.assertTrue(result.toolpath(0))

    def test_curve_of_many_lines_not_quite_closed(self):
        # #1643, #1894: a curve of many tiny lines (a b-spline from SVG,
        # 6164 lines in #1643, never finished), ending 1e-4 from its start,
        # is closed
        n = 500
        curve = [(4.5 * cos(2 * pi * k / n), 4.5 * sin(2 * pi * k / n))
                 for k in range(n)] + [(4.5, 1e-4)]
        for side in ("inside", "outside"):
            gcode = make(("curve", [lines(curve)]))
            result = Result(gcode, [0], "Single profile", side, 1.0)
            with self.subTest(side=side):
                self.assertIn("OPEN", result.message)
                self.assertFinished(result, 5)
                self.assertProfile(result, 0)

    def test_full_pocket_of_several_blocks(self):
        # #1082, #1767: each pocket in its own block, in its own shape
        gcode = make(("A", [square(0, 0, 20, 20)]),
                     ("B", [square(30, 0, 50, 20)]),
                     ("C", [arcs(70, 10, 10, 2)]))
        result = Result(gcode, [0, 1, 2], "Full pocket", "inside", 3.0)
        self.assertEqual(sorted(result.paths), [0, 1, 2])
        for bid in (0, 1, 2):
            with self.subTest(block=bid):
                self.assertPocket(result, bid)


if __name__ == "__main__":
    unittest.main()
