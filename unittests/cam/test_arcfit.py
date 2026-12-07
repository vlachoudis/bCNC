"""Tests for the arcfit plugin: line merging followed by arc fitting."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bmath import Vector  # noqa: E402
from bpath import Path, Segment  # noqa: E402


def polyline(points):
    path = Path("poly")
    for a, b in zip(points, points[1:]):
        path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
    return path


def arcfit(path, preci, linpreci, numseg):
    """what the ArcFit plugin does to a path"""
    return path.mergeLines(linpreci).arcFit(preci, numseg)


def ends(path):
    return [(tuple(round(v, 6) for v in s.A),
             tuple(round(v, 6) for v in s.B)) for s in path]


class TestMergeLines(unittest.TestCase):
    def test_collinear_lines_merge(self):
        path = polyline([(i, 0) for i in range(11)]).mergeLines(0.001)
        self.assertEqual(ends(path), [((0, 0), (10, 0))])

    def test_within_precision_merges(self):
        path = polyline([(0, 0), (1, 0.05), (2, 0)]).mergeLines(0.1)
        self.assertEqual(ends(path), [((0, 0), (2, 0))])

    def test_beyond_precision_is_kept(self):
        path = polyline([(0, 0), (1, 0.2), (2, 0)]).mergeLines(0.1)
        self.assertEqual(ends(path), [((0, 0), (1, 0.2)), ((1, 0.2), (2, 0))])

    def test_gap_stops_merging(self):
        path = polyline([(0, 0), (1, 0)])
        path.extend(polyline([(1.5, 0), (2, 0)]))
        self.assertEqual(ends(path.mergeLines(0.1)),
                         [((0, 0), (1, 0)), ((1.5, 0), (2, 0))])

    def test_arcs_are_kept(self):
        path = polyline([(-2, 0), (-1, 0), (0, 0)])
        path.append(Segment(Segment.CCW, Vector(0, 0), Vector(2, 0),
                            Vector(1, 0)))
        merged = path.mergeLines(0.1)
        self.assertEqual([s.type for s in merged],
                         [Segment.LINE, Segment.CCW])


class TestArcFitPlugin(unittest.TestCase):
    def slot(self):
        # a line, a half circle and a line
        path = Path("slot")
        path.append(Segment(Segment.LINE, Vector(-5, 0), Vector(0, 0)))
        path.append(Segment(Segment.CCW, Vector(0, 0), Vector(10, 0),
                            Vector(5, 0)))
        path.append(Segment(Segment.LINE, Vector(10, 0), Vector(15, 0)))
        return path

    def test_reverses_linearize(self):
        linear = self.slot().linearize(0.2, True)
        self.assertGreater(len(linear), 100)
        path = arcfit(linear, 0.01, 0.001, 3)
        self.assertEqual([s.type for s in path],
                         [Segment.LINE, Segment.CCW, Segment.LINE])
        self.assertEqual(ends(path)[0], ((-5, 0), (0, 0)))
        self.assertEqual(ends(path)[2], ((10, 0), (15, 0)))
        self.assertAlmostEqual(path[1].radius, 5.0)
        self.assertEqual(tuple(round(v, 6) for v in path[1].C), (5, 0))

    def test_merging_comes_first(self):
        # arcFit alone leaves the split straight lines as they are
        linear = self.slot().linearize(0.2, True)
        self.assertGreater(len(linear.arcFit(0.01, 3)), 3)
        self.assertEqual(len(arcfit(linear, 0.01, 0.001, 3)), 3)

    def test_split_square_stays_square(self):
        points = ([(i, 0) for i in range(11)]
                  + [(10, i) for i in range(1, 11)]
                  + [(10 - i, 10) for i in range(1, 11)]
                  + [(0, 10 - i) for i in range(1, 11)])
        path = arcfit(polyline(points), 0.5, 0.001, 3)
        self.assertEqual(ends(path), [
            ((0, 0), (10, 0)), ((10, 0), (10, 10)),
            ((10, 10), (0, 10)), ((0, 10), (0, 0)),
        ])


if __name__ == "__main__":
    unittest.main()
