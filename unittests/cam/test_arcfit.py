"""Tests for the arcfit plugin: line merging followed by arc fitting."""
import math
import os
import random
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


def samples(path, step=0.05):
    for s in path:
        n = max(2, int(s.length() / step))
        for k in range(n + 1):
            yield s.distPoint(s.length() * k / n)


def distances(path, points):
    """path.distance(p) of each point: the segments whose box is closer
    than the nearest one so far, from the nearest one of the point before"""
    nearest = path[0]
    for p in points:
        x, y = p[0], p[1]
        d = nearest.distance(p)
        for s in path:
            if (s.minx - x < d and x - s.maxx < d
                    and s.miny - y < d and y - s.maxy < d):
                e = s.distance(p)
                if e < d:
                    d, nearest = e, s
        yield d


def hausdorff(a, b):
    """the furthest any point of one path is from the other path"""
    return max(max(distances(b, samples(a))), max(distances(a, samples(b))))


def arc(C, r, a0, a1, n):
    return [(C[0] + r * math.cos(a0 + (a1 - a0) * i / n),
             C[1] + r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


class TestArcFit(unittest.TestCase):
    def test_within_precision(self):
        # noisy linearized chains of lines and arcs: the result never
        # leaves the precision band around the lines and the other way
        rnd = random.Random(1)
        for _ in range(10):
            path = Path("chain")
            A, heading = Vector(0, 0), 0.0
            for _ in range(rnd.randint(2, 5)):
                if rnd.random() < 0.4:
                    B = A + Vector(math.cos(heading),
                                   math.sin(heading)) * rnd.uniform(1, 10)
                    path.append(Segment(Segment.LINE, A, B))
                else:
                    r = rnd.uniform(0.5, 20)
                    d = rnd.choice([1, -1])
                    sweep = d * rnd.uniform(0.3, 3)
                    C = A + Vector(-math.sin(heading),
                                   math.cos(heading)) * (r * d)
                    a = math.atan2(A[1] - C[1], A[0] - C[0]) + sweep
                    B = C + Vector(math.cos(a), math.sin(a)) * r
                    path.append(Segment(Segment.CCW if d > 0 else Segment.CW,
                                        A, B, C))
                    heading += sweep
                A = path[-1].B
            points = [path[0].A] + [s.B for s in
                                    path.linearize(rnd.uniform(0.05, 0.5), True)]
            noisy = polyline([(x + rnd.gauss(0, 0.003), y + rnd.gauss(0, 0.003))
                              for x, y in points])
            prec = rnd.choice([0.01, 0.05, 0.2])
            fitted = noisy.arcFit(prec, 3)
            self.assertLess(len(fitted), len(noisy))
            self.assertLessEqual(hausdorff(noisy, fitted), prec * 1.001)

    def test_axis_aligned_lines(self):
        # part of a 16-gon whose first side is vertical, last horizontal
        a = math.pi / 16
        path = polyline(arc((3, 2), 2, -a, 9 * a, 5)).arcFit(0.2, 3)
        self.assertEqual([s.type for s in path], [Segment.CCW])
        self.assertAlmostEqual(path[0].C[0], 3)
        self.assertAlmostEqual(path[0].C[1], 2)
        self.assertAlmostEqual(path[0].radius, 2)

    def test_gap_is_not_bridged(self):
        path = polyline(arc((0, 0), 5, 0, 1, 10))
        path.extend(polyline(arc((0, 0), 5, 1.05, 2, 10)))
        fitted = path.arcFit(0.01, 3)
        self.assertEqual([s.type for s in fitted], [Segment.CCW] * 2)
        self.assertEqual(ends(fitted)[0][1], ends(path)[9][1])

    def test_straight_lines_stay_lines(self):
        # collinear but rotated: rounding must not make a huge arc
        d = Vector(math.cos(0.3), math.sin(0.3))
        path = polyline([tuple(d * (i * 0.7)) for i in range(20)])
        fitted = path.arcFit(0.1, 3)
        self.assertTrue(all(s.type == Segment.LINE for s in fitted))

    def test_noisy_shallow_arc(self):
        # short lines zigzagging along an arc or a line: the noise must not
        # look like a small radius, nor like a huge one
        for r in (5, 50, 1e6):
            with self.subTest(r=r):
                points = [(x, r - math.sqrt(r * r - x * x) + 0.01 * (-1) ** i)
                          for i, x in enumerate(i * 0.4 for i in range(12))]
                fitted = polyline(points).arcFit(0.03, 3)
                self.assertEqual(len(fitted), 1)
                self.assertEqual(fitted[0].type,
                                 Segment.LINE if r > 1e3 else Segment.CCW)

    def test_zigzag_is_no_arc(self):
        # vertices on a circle, but the lines go back and forth on it
        points = arc((0, 0), 5, 0, 1, 10)
        points[4], points[5] = points[5], points[4]
        fitted = polyline(points).arcFit(0.5, 10)
        self.assertTrue(all(s.type == Segment.LINE for s in fitted))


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
