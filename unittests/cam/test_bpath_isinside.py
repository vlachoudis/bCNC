"""Regression tests for Path.isInside() (issue #933)."""
import unittest

import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from bmath import Vector
from bpath import Path, Segment


def polygon(points):
    """Closed path of line segments through the given (x, y) points."""
    path = Path("poly")
    for a, b in zip(points, points[1:] + points[:1]):
        path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
    return path


def reference_inside(points, P):
    """Textbook even-odd crossing test, for polygons only."""
    x, y = P
    inside = False
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


class TestIsInsidePolygon(unittest.TestCase):
    def test_square(self):
        sq = polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
        self.assertTrue(sq.isInside(Vector(5, 5)))
        self.assertFalse(sq.isInside(Vector(15, 5)))
        self.assertFalse(sq.isInside(Vector(-5, 5)))

    def test_vertices_level_with_point(self):
        # Any ray cast from P along x or y runs through vertices
        # and along edges, the cases that used to be miscounted.
        stairs = polygon([(0, 0), (10, 0), (10, 5), (20, 5),
                          (20, 10), (0, 10)])
        self.assertTrue(stairs.isInside(Vector(5, 5)))
        self.assertFalse(stairs.isInside(Vector(15, 0)))
        self.assertTrue(stairs.isInside(Vector(15, 7)))

    def test_vertex_grazing_point_level(self):
        # notch whose tip (5, 5) is level with P: crossing count must stay odd
        notch = polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 7),
                         (5, 5), (0, 3)])
        self.assertTrue(notch.isInside(Vector(7, 5)))
        self.assertFalse(notch.isInside(Vector(2, 5)))

    def test_vertex_at_path_start(self):
        # same polygon, path starting at the vertex level with P
        pts = [(5, 5), (0, 3), (0, 0), (10, 0), (10, 10), (0, 10), (0, 7)]
        self.assertTrue(polygon(pts).isInside(Vector(7, 5)))

    def test_tall_shape_at_negative_x(self):
        rect = polygon([(-100, 0), (-10, 0), (-10, 3000), (-100, 3000)])
        self.assertTrue(rect.isInside(Vector(-50, 10)))
        self.assertFalse(rect.isInside(Vector(-5, 10)))

    def test_orientation_does_not_matter(self):
        pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(polygon(pts[::-1]).isInside(Vector(5, 5)))

    def test_self_intersecting_uses_even_odd(self):
        # two overlapping squares drawn as one loop: overlap is "outside"
        loop = polygon([(0, 0), (10, 0), (10, 10), (5, 10), (5, 5),
                        (15, 5), (15, 15), (0, 15)])
        # overlap region [5,10]x[5,10] is wound twice
        self.assertFalse(loop.isInside(Vector(7, 7)))
        self.assertTrue(loop.isInside(Vector(2, 2)))

    def test_random_grid_polygons_match_reference(self):
        # coarse integer grid -> many points level with vertices and edges
        rnd = random.Random(933)
        for _ in range(500):
            pts = [(rnd.randint(-5, 5), rnd.randint(-5, 5)) for _ in range(6)]
            path = polygon(pts)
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
        self.assertEqual(polygon(self.C).isSegInside(seg), expected, (a, b))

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


if __name__ == "__main__":
    unittest.main()
