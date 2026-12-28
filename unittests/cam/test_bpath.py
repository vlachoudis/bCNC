"""Tests for bpath geometry: inside tests, intersections, offsets."""
import unittest

import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from bmath import Vector
from bpath import Path, Segment


def polyline(points, closed=True):
    path = Path("poly")
    if closed:
        points = points + points[:1]
    for a, b in zip(points, points[1:]):
        path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
    return path


class TestBBox(unittest.TestCase):
    def box(self, segment):
        return [round(v, 4) for v in
                (segment.minx, segment.miny, segment.maxx, segment.maxy)]

    def test_arc(self):
        # An arc's box is the box of the arc, not of its whole circle
        # (a nearly flat arc of a large radius had a huge box)
        C = Vector(0, 0)
        quarter = Segment(Segment.CCW, Vector(10, 0), Vector(0, 10), C)
        self.assertEqual(self.box(quarter), [0, 0, 10, 10])
        over = Segment(Segment.CCW, Vector(0, 10), Vector(10, 0), C)
        self.assertEqual(self.box(over), [-10, -10, 10, 10])
        cw = Segment(Segment.CW, Vector(0, 10), Vector(10, 0), C)
        self.assertEqual(self.box(cw), [0, 0, 10, 10])
        flat = Segment(Segment.CW, Vector(-1, 999.9995), Vector(1, 999.9995),
                       C)
        self.assertEqual(self.box(flat), [-1, 999.9995, 1, 1000])
        circle = Segment(Segment.CW, Vector(0, 10), Vector(0, 10), C)
        self.assertEqual(self.box(circle), [-10, -10, 10, 10])


# Library API not used by bCNC itself, for plugins
class TestSegmentAPI(unittest.TestCase):
    def setUp(self):
        self.line = Segment(Segment.LINE, Vector(0, 0), Vector(10, 0))
        # a quarter of a circle of radius 10, CCW from (10, 0) to (0, 10)
        self.arc = Segment(Segment.CCW, Vector(10, 0), Vector(0, 10),
                           Vector(0, 0))

    def test_equals(self):
        same = Segment(Segment.LINE, Vector(1e-7, 0), Vector(10, 0))
        self.assertTrue(self.line.equals(same))
        self.assertFalse(self.line.equals(
            Segment(Segment.LINE, Vector(10, 0), Vector(0, 0))))
        self.assertFalse(self.arc.equals(Segment(
            Segment.CW, Vector(10, 0), Vector(0, 10), Vector(10, 10))))
        path = Path("p")
        path.extend([self.line, self.arc])
        other = Path("o")
        other.extend([same, self.arc])
        self.assertTrue(path.hasSeg(same))
        self.assertTrue(path.isidentical(other))
        self.assertFalse(path.isidentical(other[:1]))

    def test_suffix(self):
        suffix = self.line.suffixSegment(5)
        self.assertEqual((list(suffix.A), list(suffix.B)), ([10, 0], [15, 0]))
        suffix = self.arc.suffixSegment(10 * math.pi / 2)  # next quarter
        self.assertAlmostEqual(suffix.B[0], -10)
        self.assertAlmostEqual(suffix.B[1], 0)
        self.assertEqual(suffix.type, Segment.CCW)

    def test_shortened(self):
        rest = self.line.shortenedSegment(4)
        self.assertEqual((list(rest.A), list(rest.B)), ([4, 0], [10, 0]))
        rest = self.arc.shortenedSegment(10 * math.pi / 4)  # half of it
        self.assertAlmostEqual(rest.length(), 10 * math.pi / 4)
        # all of it cut: a point at the end, not a full circle
        rest = self.arc.shortenedSegment(100)
        self.assertEqual(rest.length(), 0.0)
        self.assertEqual(list(rest.A), [0, 10])


class TestTolerance(unittest.TestCase):
    # One tolerance EPS, a distance, the same everywhere

    def test_eq_same_everywhere(self):
        # eq() was relative to the coordinates: 1e-4 apart was the same
        # point at x=1000 but not at the origin. A part moved on the table
        # could get another toolpath.
        from bpath import EPS, eq
        for x in (0.0, 1.0, 1000.0, -5000.0):
            P = Vector(x, x)
            self.assertTrue(eq(P, P + Vector(EPS / 2, 0)), x)
            self.assertFalse(eq(P, P + Vector(EPS * 2, 0)), x)

    def test_tiny_arc_not_full_circle(self):
        # A 0.1 um arc on a large radius, its ends a bit either side of the
        # angle 0: both angles were snapped to 0 (compared with EPS as an
        # angle) and the arc became a full circle
        C = Vector(0, 0)
        A, B = Vector(1000, -5e-5), Vector(1000, 5e-5)
        arc = Segment(Segment.CCW, A, B, C)
        self.assertAlmostEqual(arc.length(), 1e-4, places=6)

    def test_full_circle(self):
        # ends closer than EPS are one point: a full circle
        C = Vector(0, 0)
        arc = Segment(Segment.CW, Vector(10, 0), Vector(10, 1e-9), C)
        self.assertAlmostEqual(arc.length(), 20 * math.pi)
        # unless the arc goes the short way: then it is a tiny arc
        arc = Segment(Segment.CCW, Vector(10, 0), Vector(10, 1e-9), C)
        self.assertAlmostEqual(arc.length(), 1e-9)

    def test_distance_past_arc(self):
        # Past its end a CW arc measured the distance to its start
        arc = Segment(Segment.CW, Vector(0, 10), Vector(10, 0), Vector(0, 0))
        self.assertAlmostEqual(arc.distance(Vector(10, -1)), 1.0)
        self.assertAlmostEqual(arc.distance(Vector(-1, 10)), 1.0)


class TestSplitArc(unittest.TestCase):
    """A crossing found a bit out of an arc (1e-6 by rounding, more than
    EPS) is at its nearer end: it wrapped around to an almost full circle
    (the "a" of Besancon, issue #1989)"""

    def arcs(self):
        # quarter circles from (10, 0) to (0, 10), both ways
        return (Segment(Segment.CCW, Vector(10, 0), Vector(0, 10),
                        Vector(0, 0)),
                Segment(Segment.CW, Vector(0, 10), Vector(10, 0),
                        Vector(0, 0)))

    def test_past_the_end(self):
        # 1e-6 past the end: the end, no split, the crossing is marked there
        for arc in self.arcs():
            past = arc.B + (arc.B - arc.A).unit() * 1e-6
            with self.subTest(arc=arc.type):
                self.assertAlmostEqual(arc.order(past), math.pi / 2, 5)
                self.assertIsNone(arc.split(past))
                self.assertTrue(arc._cross)
                self.assertAlmostEqual(arc.length(), 5 * math.pi, 9)

    def test_before_the_start(self):
        # 1e-6 before the start: the start (the end of the previous segment)
        for arc in self.arcs():
            before = arc.A + (arc.A - arc.B).unit() * 1e-6
            with self.subTest(arc=arc.type):
                self.assertEqual(arc.order(before), 0.0)
                self.assertTrue(arc.atStart(before))
                self.assertIsNone(arc.split(before))
                self.assertAlmostEqual(arc.length(), 5 * math.pi, 9)

    def test_in_the_arc(self):
        # a point in the arc still splits it into two parts of the same length
        for arc in self.arcs():
            P = Vector(10 * math.cos(0.3), 10 * math.sin(0.3))
            if arc.type == Segment.CW:
                P = Vector(P[1], P[0])
            with self.subTest(arc=arc.type):
                self.assertAlmostEqual(arc.order(P), 0.3, 9)
                second = arc.split(P)
                self.assertAlmostEqual(arc.length() + second.length(),
                                       5 * math.pi, 9)

    def test_full_circle(self):
        # a full circle (start = end) has no point out of it
        circle = Segment(Segment.CCW, Vector(10, 0), Vector(10, 0),
                         Vector(0, 0))
        P = Vector(-10, 0)
        self.assertAlmostEqual(circle.order(P), math.pi, 9)
        self.assertFalse(circle.atStart(P))


class TestIntersectSelf(unittest.TestCase):
    def test_last_two_segments_are_checked(self):
        # the only crossing is between the last two segments: the final
        # line starts inside the half circle and leaves through it
        path = polyline([(0, 0), (10, 0), (10, 10)], closed=False)
        path.append(Segment(Segment.CCW, Vector(10, 10), Vector(0, 10),
                            Vector(5, 10)))
        path.append(Segment(Segment.LINE, Vector(0, 10), Vector(8, 16)))
        self.assertEqual(len(path.intersectSelf()), 2)  # once per segment

    def test_simple_shape_has_no_crossings(self):
        path = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        self.assertEqual(path.intersectSelf(), [])
        self.assertEqual(len(path), 4)


class TestIntersectPath(unittest.TestCase):
    def test_crossing_at_vertex_is_marked(self):
        square = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        diagonal = polyline([(-5, -5), (15, 15)], closed=False)
        square.intersectPath(diagonal)
        # crossings at vertices (10, 10) and (0, 0): no split, only marks
        self.assertEqual(len(square), 4)
        self.assertEqual([s._cross for s in square],
                         [False, True, False, True])

    def test_crossing_inside_segment_splits_it(self):
        square = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        line = polyline([(5, -5), (5, 15)], closed=False)
        square.intersectPath(line)
        self.assertEqual(len(square), 6)
        self.assertEqual(sum(s._cross for s in square), 2)

    def test_marks_kept_by_next_intersection(self):
        # A line across two overlapping islands, marked inside each one
        # right after intersecting it: the pieces split off by the second
        # island lost the mark of the first one
        line = polyline([(0, 5), (30, 5)], closed=False)
        first = polyline([(5, 0), (20, 0), (20, 10), (5, 10)])
        second = polyline([(10, 0), (25, 0), (25, 10), (10, 10)])
        line.intersectPath(first, 1.0)
        line.intersectPath(second, 2.0)
        marks = [(round(s.A[0]), round(s.B[0]), s._inside) for s in line]
        self.assertEqual(marks, [(0, 5, []), (5, 10, [1.0]),
                                 (10, 20, [1.0, 2.0]), (20, 25, [2.0]),
                                 (25, 30, [])])


class TestIsPathInside(unittest.TestCase):
    big = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])

    def test_inside_and_outside(self):
        small = polyline([(2, 2), (4, 2), (4, 4)])
        far = polyline([(20, 20), (24, 20), (24, 24)])
        self.assertEqual(small.isPathInside(self.big), 1)
        self.assertEqual(self.big.isPathInside(small), -1)
        self.assertEqual(far.isPathInside(self.big), -1)

    def test_touching_is_ambiguous_both_ways(self):
        # vertex of one path on a vertex or an edge of the other
        for pts in ([(0, 0), (4, 2), (2, 4)], [(5, 0), (6, 3), (4, 3)]):
            touching = polyline(pts)
            self.assertEqual(touching.isPathInside(self.big), 0)
            self.assertEqual(self.big.isPathInside(touching), 0)


class TestRemoveZeroLength(unittest.TestCase):
    def test_open_path_far_from_origin_stays_open(self):
        # ends 2.8 mm apart used to be joined when far from origin
        path = polyline([(100, 100), (130, 100), (130, 130), (102, 130),
                         (102, 102)], closed=False)
        path.removeZeroLength(0.01)
        self.assertFalse(path.isClosed())

    def test_curve_made_of_tiny_segments_is_kept(self):
        # quarter circle of 300 segments, each shorter than eps
        n = 300
        arc = [(math.cos(math.pi / 2 * k / n), math.sin(math.pi / 2 * k / n))
               for k in range(n + 1)]
        for points in ([(0, 0)] + arc, arc + [(0, 0)]):  # curve in middle/start
            path = polyline(points)
            path.removeZeroLength(0.01)
            self.assertTrue(path.isClosed())
            self.assertGreater(len(path), 100)  # merged, not deleted
            self.assertAlmostEqual(path.length(), 2 + math.pi / 2, places=3)

    def test_tiny_segment_at_path_end_is_removed(self):
        path = polyline([(100, 100), (130, 100), (130, 130),
                         (100.001, 100.001)], closed=False)
        path.append(Segment(Segment.LINE, Vector(100.001, 100.001),
                            Vector(100, 100)))
        path.removeZeroLength(0.01)
        self.assertEqual(len(path), 3)
        self.assertTrue(path.isClosed())

    def test_sagitta_tolerance(self):
        # 10 degree arc, radius 10: sagitta 0.038 mm
        def arc():
            path = Path("arc")
            path.append(Segment(Segment.CCW, Vector(10, 0),
                                Vector(10 * math.cos(math.radians(10)),
                                       10 * math.sin(math.radians(10))),
                                Vector(0, 0)))
            return path
        path = arc()
        path.removeZeroLength(0.01)  # default: flatter than 0.05 mm
        self.assertEqual(path[0].type, Segment.LINE)
        path = arc()
        path.removeZeroLength(0.01, 0.001)
        self.assertEqual(path[0].type, Segment.CCW)

    def test_tiny_segment_at_chain_end_keeps_next_chain(self):
        # after removeExcluded() a path can hold several separate chains;
        # a tiny segment ending one must not move the start of the next
        path = polyline([(0, 0), (10, 0), (10.001, 0)], closed=False)
        path.extend(polyline([(20, 0), (30, 0), (30, 10)], closed=False))
        path.removeZeroLength(0.01)
        self.assertEqual(len(path), 3)
        self.assertEqual(tuple(path[0].B), (10.001, 0))  # chain end kept
        self.assertEqual(tuple(path[1].A), (20, 0))  # next chain untouched


def reference_inside(points, P):
    """Textbook even-odd crossing test, for polygons only."""
    x, y = P
    inside = False
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


class TestRemoveExcluded(unittest.TestCase):
    def test_nothing_left(self):
        # inside offset of a shape smaller than the tool: all is excluded
        path = polyline([(0, 0), (1, 0), (1, 1), (0, 1)])
        opath = path.offset(1.0)
        opath.intersectSelf()
        opath.removeExcluded(path, 1.0)
        self.assertEqual(len(opath), 0)

    def test_rounding_keeps_the_run(self):
        # small offset, the run is decided by a segment just 1e-8 closer:
        # rounding (e.g. a tiny joint at a corner) dropped the whole run
        path = polyline([(0, 0), (1, 0), (1, 1), (0, 1)])
        d = 0.04
        opath = polyline([(-d, -d + 1e-8), (1 + d, -d + 1e-8),
                          (1 + d, 1 + d), (-d, 1 + d)])
        opath[-1]._cross = True  # the run starts with the first segment
        opath.removeExcluded(path, d)
        self.assertEqual(len(opath), 4)

    def test_tiny_joint_does_not_decide_the_run(self):
        # a corner rounded by the tool radius shrinks to an arc of a few
        # nm, its middle 3e-5 closer than the offset (the line before the
        # arc is not quite tangent): it must not drop the whole run
        path = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        d = 0.5
        opath = polyline([(5, -d + 6e-5), (5 + 1e-6, -d), (10 + d, -d),
                          (10 + d, 10 + d), (-d, 10 + d), (-d, -d)])
        opath[-1]._cross = True  # the run starts with the tiny joint
        opath.removeExcluded(path, d)
        self.assertEqual(len(opath), 6)


class TestIsInsidePolygon(unittest.TestCase):
    def test_square(self):
        sq = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        self.assertTrue(sq.isInside(Vector(5, 5)))
        self.assertFalse(sq.isInside(Vector(15, 5)))
        self.assertFalse(sq.isInside(Vector(-5, 5)))

    def test_vertices_level_with_point(self):
        # Any ray cast from P along x or y runs through vertices
        # and along edges, the cases that used to be miscounted.
        stairs = polyline([(0, 0), (10, 0), (10, 5), (20, 5),
                           (20, 10), (0, 10)])
        self.assertTrue(stairs.isInside(Vector(5, 5)))
        self.assertFalse(stairs.isInside(Vector(15, 0)))
        self.assertTrue(stairs.isInside(Vector(15, 7)))

    def test_vertex_grazing_point_level(self):
        # notch whose tip (5, 5) is level with P: crossing count must stay odd
        notch = polyline([(0, 0), (10, 0), (10, 10), (0, 10), (0, 7),
                          (5, 5), (0, 3)])
        self.assertTrue(notch.isInside(Vector(7, 5)))
        self.assertFalse(notch.isInside(Vector(2, 5)))

    def test_vertex_at_path_start(self):
        # same polygon, path starting at the vertex level with P
        pts = [(5, 5), (0, 3), (0, 0), (10, 0), (10, 10), (0, 10), (0, 7)]
        self.assertTrue(polyline(pts).isInside(Vector(7, 5)))

    def test_tall_shape_at_negative_x(self):
        rect = polyline([(-100, 0), (-10, 0), (-10, 3000), (-100, 3000)])
        self.assertTrue(rect.isInside(Vector(-50, 10)))
        self.assertFalse(rect.isInside(Vector(-5, 10)))

    def test_orientation_does_not_matter(self):
        pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(polyline(pts[::-1]).isInside(Vector(5, 5)))

    def test_self_intersecting_uses_even_odd(self):
        # two overlapping squares drawn as one loop: overlap is "outside"
        loop = polyline([(0, 0), (10, 0), (10, 10), (5, 10), (5, 5),
                         (15, 5), (15, 15), (0, 15)])
        # overlap region [5,10]x[5,10] is wound twice
        self.assertFalse(loop.isInside(Vector(7, 7)))
        self.assertTrue(loop.isInside(Vector(2, 2)))

    def test_random_grid_polygons_match_reference(self):
        # coarse integer grid -> many points level with vertices and edges
        rnd = random.Random(933)
        for _ in range(500):
            pts = [(rnd.randint(-5, 5), rnd.randint(-5, 5)) for _ in range(6)]
            path = polyline(pts)
            for _ in range(10):
                P = (rnd.randint(-12, 12) / 2 + 0.25, rnd.randint(-6, 6))
                if any(seg.distance(Vector(*P)) < 1e-6 for seg in path):
                    continue  # on the boundary: undefined
                self.assertEqual(path.isInside(Vector(*P)),
                                 reference_inside(pts, P), (pts, P))


class TestIsInsideArcs(unittest.TestCase):
    def test_full_circle(self):
        for kind in (Segment.CW, Segment.CCW):
            path = Path("circle")
            path.append(Segment(kind, Vector(10, 0), Vector(10, 0),
                                Vector(0, 0)))
            self.assertTrue(path.isInside(Vector(0, 0)))
            self.assertTrue(path.isInside(Vector(9, 0)))
            self.assertFalse(path.isInside(Vector(11, 0)))

    def test_rounded_slot(self):
        # stadium: two half circles joined by lines
        path = Path("slot")
        path.append(Segment(Segment.LINE, Vector(0, -5), Vector(20, -5)))
        path.append(Segment(Segment.CCW, Vector(20, -5), Vector(20, 5),
                            Vector(20, 0)))
        path.append(Segment(Segment.LINE, Vector(20, 5), Vector(0, 5)))
        path.append(Segment(Segment.CCW, Vector(0, 5), Vector(0, -5),
                            Vector(0, 0)))
        self.assertTrue(path.isInside(Vector(10, 0)))
        self.assertTrue(path.isInside(Vector(24, 0)))   # inside right cap
        self.assertTrue(path.isInside(Vector(-4, 0)))   # inside left cap
        self.assertFalse(path.isInside(Vector(26, 0)))
        self.assertFalse(path.isInside(Vector(23, 4.5)))  # cap corner
        self.assertFalse(path.isInside(Vector(10, 5.5)))  # tangent level

    def test_point_inside_circle_but_outside_arc_path(self):
        # D shape: point inside the arc's full circle, but outside the path
        path = Path("D")
        path.append(Segment(Segment.LINE, Vector(0, -10), Vector(0, 10)))
        path.append(Segment(Segment.CW, Vector(0, 10), Vector(0, -10),
                            Vector(0, 0)))
        self.assertTrue(path.isInside(Vector(5, 0)))
        self.assertFalse(path.isInside(Vector(-5, 0)))


class TestIsSegInside(unittest.TestCase):
    # C shape: notch [4,10]x[4,7] is cut out of square [0,10]x[0,10]
    C = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 7), (10, 7), (10, 10), (0, 10)]

    def check(self, a, b, expected):
        seg = Segment(Segment.LINE, Vector(*a), Vector(*b))
        self.assertEqual(polyline(self.C).isSegInside(seg), expected, (a, b))

    def test_empty_path(self):
        seg = Segment(Segment.LINE, Vector(0, 0), Vector(1, 1))
        self.assertEqual(Path("empty").isSegInside(seg), 2)

    def test_fully_inside_or_outside(self):
        self.check((1, 1), (3, 9), 1)
        self.check((5, 5), (9, 6), -1)  # in the notch
        self.check((-2, -2), (12, -2), -1)

    def test_end_points_on_path(self):
        self.check((0, 5), (3, 5), 1)
        self.check((4, 5), (10, 5), -1)  # across the notch opening
        self.check((0, 0), (4, 4), 1)  # vertex to vertex chord

    def test_crossing_is_ambiguous(self):
        self.check((2, 5), (8, 5), 0)  # crosses once
        self.check((-2, 5), (12, 5), 0)  # crosses three times
        self.check((12, 0), (0, 10), 0)

    def test_along_the_path_is_ambiguous(self):
        self.check((0, 0), (10, 0), 0)  # path segment itself
        self.check((4, 4), (10, 4), 0)  # notch edge
        self.check((2, 0), (6, 0), 0)  # part of a path segment


class TestOffsetIssue903(unittest.TestCase):
    """Profiling twice used to drop or duplicate segments (issue #903)."""

    def test_overcut_corners_survive_second_profile(self):
        # vertex-on-edge crossings must be marked by intersectSelf()
        rect = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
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


class TestOvercut(unittest.TestCase):
    """Overcut only as far as the original corner needs (issue #853)."""

    R = 1.5  # tool radius

    def overcuts(self, fillet):
        # 20x20 square, corners rounded by fillet radius
        s, f, V = 20, fillet, Vector
        path = Path("square")
        for a, b, c in [  # start, end, fillet center (None for lines)
            ((f, 0), (s - f, 0), None),
            ((s - f, 0), (s, f), (s - f, f)),
            ((s, f), (s, s - f), None),
            ((s, s - f), (s - f, s), (s - f, s - f)),
            ((s - f, s), (f, s), None),
            ((f, s), (0, s - f), (f, s - f)),
            ((0, s - f), (0, f), None),
            ((0, f), (f, 0), (f, f)),
        ]:
            if c is None:
                path.append(Segment(Segment.LINE, V(*a), V(*b)))
            elif f > 0:
                path.append(Segment(Segment.CCW, V(*a), V(*b), V(*c)))
        result = path.offsetClean(-self.R, overcut=True)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        # overcut = line out and the same line back
        p = result[0]
        return [p[i].length() for i in range(len(p) - 1)
                if p[i].type == p[i + 1].type == Segment.LINE
                and (p[i].A - p[i + 1].B).length() < 1e-9]

    def test_sharp_corner(self):
        # tool edge reaches the corner
        lengths = self.overcuts(0)
        self.assertEqual(len(lengths), 4)
        for length in lengths:
            self.assertAlmostEqual(length, self.R * (math.sqrt(2) - 1))

    def test_fillet_smaller_than_tool(self):
        # tool edge reaches the middle of the fillet only
        lengths = self.overcuts(1.0)
        self.assertEqual(len(lengths), 4)
        for length in lengths:
            self.assertAlmostEqual(length, (self.R - 1.0) * (math.sqrt(2) - 1))

    def test_fillet_like_tool_needs_none(self):
        for fillet in (self.R - 0.001, self.R + 0.001, 2.0):
            self.assertEqual(self.overcuts(fillet), [], fillet)

    def bulge(self, s, h):
        # line to an arc, its middle moved h to the right
        if h:
            a = s.length() / 2
            C = s.midPoint() + s.orthogonalStart() * (
                (a * a - h * h) / (2 * h))
            s.type = Segment.CCW if h > 0 else Segment.CW
            s.setCenter(C)

    def square_with_arcs(self, *bulges):
        path = polyline([(0, 0), (20, 0), (20, 20), (0, 20)])
        for s, h in zip(path, bulges):
            self.bulge(s, h)
        return path

    def test_corners_with_arcs(self):
        # the tool edge exactly reaches corners of arcs bulging out and in
        for bulges in ((3, 0, 3, 0), (-3, 0, -3, 0), (3, -3, 3, -3),
                       (-3, -3, -3, -3)):
            for inverted in (False, True):
                path = self.square_with_arcs(*bulges)
                if inverted:
                    path.invert()
                result = path.offsetClean(-self.R, overcut=True)
                self.assertEqual(len(result), 1)
                self.assertTrue(result[0].isClosed())
                for P in [s.A for s in path]:
                    with self.subTest(bulges=bulges, inverted=inverted, P=P):
                        self.assertAlmostEqual(
                            result[0].distance(P), self.R, 4)

    def test_narrow_neck_is_not_a_corner(self):
        # walls (lines, or arcs bulging 1 inside) narrowing to a neck 2 wide:
        # the tool must not be moved in, where they would meet behind it
        for bulge in (0, -1):
            path = polyline([(0, 0), (20, 9), (20, 0), (30, 0),
                             (30, 20), (20, 20), (20, 11), (0, 20)])
            self.bulge(path[0], bulge)
            self.bulge(path[6], bulge)
            result = path.offsetClean(-self.R, overcut=True)
            with self.subTest(bulge=bulge):
                self.assertEqual(len(result), 2)
                for P in (Vector(20, 9), Vector(20, 11)):
                    self.assertGreater(
                        min(p.distance(P) for p in result), self.R - 1e-4)

    def test_curved_wall_in_the_way(self):
        # the corners are behind the arcs, moving straight towards them would
        # only cut into the arcs
        shape = (-8.6, 0, -8.6, 0)
        result = self.square_with_arcs(*shape).offsetClean(-self.R, True)
        plain = self.square_with_arcs(*shape).offsetClean(-self.R)
        self.assertEqual(list(map(len, result)), list(map(len, plain)))


class TestOffsetCusp(unittest.TestCase):
    """Heart shaped island: two arcs meet in a cusp, where the path turns
    back. Its junk loop starts at the path start and used to be removed only
    partially, leaving an open island and cutting inside it."""

    def heart(self):
        V = Vector
        path = Path("heart")
        path.append(Segment(Segment.CW, V(20, 70), V(40, 70), V(30, 70)))
        for a, b in [((40, 70), (37, 60)), ((37, 60), (20, 40)),
                     ((20, 40), (3, 60)), ((3, 60), (0, 70))]:
            path.append(Segment(Segment.LINE, V(*a), V(*b)))
        path.append(Segment(Segment.CW, V(0, 70), V(20, 70), V(10, 70)))
        return path

    def test_outward_offset_is_one_closed_contour(self):
        heart = self.heart()
        result = self.heart().offsetClean(3.0)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        # nothing is left closer to the heart than the offset (junk loop);
        # small corner arcs may be straightened by up to 5*offset/100
        for seg in result[0]:
            dist = min(h.distance(seg.midPoint()) for h in heart)
            self.assertGreater(dist, 3.0 - 0.15)
        # whole heart is inside, including the cusp
        self.assertTrue(result[0].isInside(Vector(20, 69)))


def u_shape():
    """Thick 'U' with short legs (issue #1198): outer half circle R10 at the
    bottom, inner half circle R8 split in two quarter arcs. Treating the arcs
    as chords gives a polygon with the opposite winding: the inner chords
    form a big clockwise triangle below the outer arc chord.
    Traversed counter-clockwise."""
    C = Vector(0, 0)
    path = Path("U")
    path.append(Segment(Segment.CCW, Vector(-10, 0), Vector(10, 0), C))
    path.append(Segment(Segment.LINE, Vector(10, 0), Vector(10, 2)))
    path.append(Segment(Segment.LINE, Vector(10, 2), Vector(8, 2)))
    path.append(Segment(Segment.LINE, Vector(8, 2), Vector(8, 0)))
    path.append(Segment(Segment.CW, Vector(8, 0), Vector(0, -8), C))
    path.append(Segment(Segment.CW, Vector(0, -8), Vector(-8, 0), C))
    path.append(Segment(Segment.LINE, Vector(-8, 0), Vector(-8, 2)))
    path.append(Segment(Segment.LINE, Vector(-8, 2), Vector(-10, 2)))
    path.append(Segment(Segment.LINE, Vector(-10, 2), Vector(-10, 0)))
    return path


class TestDirection(unittest.TestCase):
    def test_square(self):
        ccw = polyline([(0, 0), (10, 0), (10, 10), (0, 10)])
        cw = polyline([(0, 0), (0, 10), (10, 10), (10, 0)])
        self.assertEqual(ccw.direction(), -1)
        self.assertEqual(cw.direction(), 1)

    def test_circle(self):
        C = Vector(0, 0)
        path = Path("circle")
        path.append(Segment(Segment.CCW, Vector(5, 0), Vector(5, 0), C))
        self.assertEqual(path.direction(), -1)
        path.invert()
        self.assertEqual(path.direction(), 1)

    def test_u_shape_arcs_are_not_chords(self):
        path = u_shape()
        self.assertEqual(path.direction(), -1)
        path.invert()
        self.assertEqual(path.direction(), 1)

    def test_u_shape_inside_offset_stays_inside(self):
        path = u_shape()
        xmin, ymin, xmax, ymax = path.bbox()
        result = path.offsetClean(-0.5)
        self.assertTrue(result)
        for p in result:
            pxmin, pymin, pxmax, pymax = p.bbox()
            self.assertGreater(pxmin, xmin)
            self.assertGreater(pymin, ymin)
            self.assertLess(pxmax, xmax)
            self.assertLess(pymax, ymax)


def shuffled_circle(cx, cy, r, n, seed):
    """Closed n-gon as segments in random order and orientation"""
    rnd = random.Random(seed)
    pts = [Vector(cx + r * math.cos(2 * math.pi * k / n),
                  cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    path = Path("circle")
    for k in range(n):
        segment = Segment(Segment.LINE, pts[k], pts[(k + 1) % n])
        if rnd.random() < 0.5:
            segment.invert()
        path.append(segment)
    rnd.shuffle(path)
    return path


class TestSplit2Contours(unittest.TestCase):
    def test_gaps_closed(self):
        # Ends joined within acc (DXF entities don't meet exactly) are made
        # one point: the G-code went over the gap with the next move, and
        # an arc after it had its center off the start. A path ending
        # within acc of its start is closed.
        gap = 5e-4
        path = Path("square")
        path.append(Segment(Segment.LINE, Vector(0, 0), Vector(10, 0)))
        path.append(Segment(Segment.CCW, Vector(10, gap), Vector(10, 10),
                            Vector(10, 5)))
        path.append(Segment(Segment.LINE, Vector(10, 10), Vector(0, 10)))
        path.append(Segment(Segment.LINE, Vector(0, 10), Vector(0, gap)))
        contours = path.split2contours(1e-3)
        self.assertEqual(len(contours), 1)
        contour = contours[0]
        for prev, seg in zip(contour, contour[1:]):
            self.assertIs(seg.A, prev.B)
        self.assertIs(contour[-1].B, contour[0].A)
        arc = [seg for seg in contour if seg.type != Segment.LINE][0]
        self.assertAlmostEqual((arc.A - arc.C).length(),
                               (arc.B - arc.C).length())

    def assertSingleClosedContour(self, result, n):
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        self.assertEqual(len(result[0]), n)
        for a, b in zip(result[0], result[0][1:]):
            self.assertAlmostEqual((a.B - b.A).length(), 0.0, places=9)

    def test_shuffled_inverted_segments(self):
        path = shuffled_circle(0, 0, 1, 50, seed=1)
        self.assertSingleClosedContour(path.split2contours(), 50)

    def test_fine_segments_far_from_origin(self):
        # eq() tolerance is relative to coordinates, far from origin it
        # can exceed the length of finely subdivided segments (splines)
        path = shuffled_circle(700, -900, 5, 200, seed=2)
        self.assertSingleClosedContour(path.split2contours(0.0001), 200)


def polygonPath(points):
    path = Path("poly")
    for A, B in zip(points, points[1:]):
        path.append(Segment(Segment.LINE, Vector(*A), Vector(*B)))
    return path


class TestArcFit(unittest.TestCase):
    def circle(self, r=1.0, n=64, cx=3.0, cy=2.0):
        return [(cx + r * math.cos(2 * math.pi * i / n),
                 cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]

    def test_full_circle(self):
        # a closed round ring: arcs grew until they closed on their start
        # and divided by zero, then stopped at a half circle, which
        # rounding could make a 64-gon miss (two arcs of 31 lines, two
        # lines left, as a Gerber pad): two half circles
        for d, cx, cy in [(1, 3.0, 2.0), (-1, 83.312, -44.704)]:
            points = [(cx + math.cos(d * math.pi * i / 32),
                       cy + math.sin(d * math.pi * i / 32))
                      for i in range(65)]
            path = polygonPath(points).arcFit(0.005, 3)
            self.assertTrue(path.isClosed())
            kind = Segment.CCW if d > 0 else Segment.CW
            self.assertEqual([s.type for s in path], [kind] * 2)
            for segment in path:
                self.assertAlmostEqual(segment.length(), math.pi, places=2)
                self.assertAlmostEqual(segment.radius, 1.0, places=3)
                self.assertAlmostEqual(segment.C[0], cx, places=3)
                self.assertAlmostEqual(segment.C[1], cy, places=3)

    def test_arc_over_half_circle(self):
        points = self.circle()[:49]  # three quarters
        path = polygonPath(points).arcFit(0.005, 3)
        self.assertEqual([s.type for s in path], [Segment.CCW])
        self.assertAlmostEqual(path[0].length(), 1.5 * math.pi, places=2)

    def test_closed_run_is_no_arc(self):
        # the circle through a triangle's corners is 0.35 off its sides
        triangle = [(0, 0), (1, 0), (0.5, 1), (0, 0)]
        path = polygonPath(triangle).arcFit(0.1, 3)
        self.assertEqual([s.type for s in path], [Segment.LINE] * 3)

    def test_half_circle_and_lines(self):
        points = [(0, 0), (2, 0)] + [
            (1 + math.cos(math.pi * i / 32), math.sin(math.pi * i / 32))
            for i in range(1, 33)]
        path = polygonPath(points).arcFit(0.005, 3)
        self.assertEqual(path[0].type, Segment.LINE)
        self.assertEqual(sum(1 for s in path if s.type != Segment.LINE), 1)


if __name__ == "__main__":
    unittest.main()
