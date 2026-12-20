"""Headless tests for portable bcam strategies (no Tk / serial)."""
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

import bcam
from bmath import Vector
from bpath import Path, Segment


def square_path(size=10.0, name="sq"):
    path = Path(name)
    pts = [
        Vector(0.0, 0.0),
        Vector(size, 0.0),
        Vector(size, size),
        Vector(0.0, size),
        Vector(0.0, 0.0),
    ]
    for start, end in zip(pts, pts[1:]):
        path.append(Segment(Segment.LINE, start, end))
    return path


class TestBcamProfile(unittest.TestCase):
    def test_profile_paths_insets_square(self):
        path = square_path(10.0)
        path.directionSet(1)
        result = bcam.profile_paths(path, offset=-1.0, overcut=False, name="in")
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].isClosed())
        self.assertAlmostEqual(result[0].length(), 32.0, places=5)


class TestBcamPocket(unittest.TestCase):
    def test_pocket_paths_longer_than_outline(self):
        path = square_path(20.0)
        result = bcam.pocket_paths(path, diameter=3.0, stepover=0.4)
        self.assertGreater(len(result), 0)
        total = sum(p.length() for p in result)
        self.assertGreater(total, 80.0)

    @staticmethod
    def polygon(points):
        path = Path("poly")
        for a, b in zip(points, points[1:] + points[:1]):
            path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
        return path

    def assertInside(self, points, result, diameter):
        """The tool center stays inside, a tool radius from the walls"""
        outline = self.polygon(points)
        for path in result:
            for segment in path:
                if segment.type != Segment.LINE:
                    continue
                for k in range(21):
                    P = segment.A + (segment.B - segment.A) * (k / 20)
                    self.assertTrue(outline.isInside(P), P)
                    self.assertGreater(outline.distance(P),
                                       diameter / 2 - 1e-3, P)

    def test_ring_shrunk_to_line(self):
        # The innermost ring of 30x20 is 10x0 (2 mm, 50%) or 10x0.001: the
        # rings offset from it went around it, growing up to y=-9981
        for height in (20.0, 20.001):
            points = [(0, 0), (30, 0), (30, height), (0, height)]
            result = bcam.pocket_paths(self.polygon(points), 2.0, 0.5)
            self.assertLess(sum(len(p) for p in result), 100)
            self.assertInside(points, result, 2.0)
            # the line in the middle is cut
            self.assertTrue(any(abs(s.A[1] - height / 2) < 1e-3
                                and abs(s.B[1] - height / 2) < 1e-3
                                for p in result for s in p))

    def test_join_stays_inside(self):
        # Joining the rings by a straight line from the end of the inner
        # one to the start of the outer one cut 1.65 mm into the comb
        points = [(0, 0), (50, 0), (50, 30), (42, 30), (42, 8), (34, 8),
                  (34, 30), (26, 30), (26, 8), (18, 8), (18, 30), (10, 30),
                  (10, 8), (4, 8), (4, 30), (0, 30)][::-1]
        result = bcam.pocket_paths(self.polygon(points), 4.0, 0.5)
        self.assertInside(points, result, 4.0)


if __name__ == "__main__":
    unittest.main()
