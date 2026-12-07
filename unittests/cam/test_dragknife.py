"""Regression tests for the DragKnife plugin.

They pin down what the plugin generates today, so a change elsewhere (bpath,
the plugin) that alters its output shows up here. Shapes are checked both as
the knife path and, through the plugin's own simulator, as what the blade
actually cuts.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bmath import Vector  # noqa: E402
from bpath import Path, Segment  # noqa: E402
from plugins.dragknife import dragknife  # noqa: E402

L, CW, CCW = Segment.LINE, Segment.CW, Segment.CCW
SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]


def polyline(points):
    path = Path("poly")
    for a, b in zip(points, points[1:]):
        path.append(Segment(L, Vector(*a), Vector(*b)))
    return path


def run(path, offset=1.0, angle=20, swivelz=0.0, initdir="X+", overcut=0.0,
        simulate=False, simpreci=0.5):
    """the plugin defaults, but a 1 mm offset"""
    return dragknife(path, "dragknife", offset, angle, swivelz, initdir,
                     overcut, simulate, simpreci)


def knife(points, **options):
    """the knife path generated for a polyline"""
    return ends(run(polyline(points), **options))


def cut(path, **options):
    """what the blade cuts when the knife follows path (simulator)"""
    return run(path, simulate=True, simpreci=0.1, **options)


def ends(path):
    def pt(p):
        return tuple(round(v, 4) + 0.0 for v in p)
    return [(s.type, pt(s.A), pt(s.B)) for s in path]


def nearest(path, point):
    return min((s.B - Vector(*point)).length() for s in path)


def on_square(point):
    return min(side.distance(point) for side in polyline(SQUARE))


class TestDragknife(unittest.TestCase):
    def test_square(self):
        path = run(polyline(SQUARE))
        self.assertEqual(path.name, "dragknife")
        self.assertEqual(ends(path), [
            (L, (0, 0), (11, 0)), (CCW, (11, 0), (10, 1)),
            (L, (10, 1), (10, 11)), (CCW, (10, 11), (9, 10)),
            (L, (9, 10), (-1, 10)), (CCW, (-1, 10), (0, 9)),
            (L, (0, 9), (0, -1)),
            # back to the initial X+ direction
            (CCW, (0, -1), (1, 0)),
        ])
        # each swivel turns the blade around the corner it cuts
        corners = [(10, 0), (10, 10), (0, 10), (0, 0)]
        for arc, corner in zip(path[1::2], corners):
            self.assertAlmostEqual(arc.radius, 1.0)
            self.assertEqual(tuple(round(v, 6) for v in arc.C), corner)

    def test_offset(self):
        self.assertEqual(knife([(0, 0), (10, 0), (10, 10)], offset=2), [
            (L, (0, 0), (12, 0)), (CCW, (12, 0), (10, 2)),
            (L, (10, 2), (10, 12)), (CW, (10, 12), (12, 10)),
        ])

    def test_clockwise_turn(self):
        self.assertEqual(knife([(0, 0), (10, 0), (10, -10)]), [
            (L, (0, 0), (11, 0)), (CW, (11, 0), (10, -1)),
            (L, (10, -1), (10, -11)), (CCW, (10, -11), (11, -10)),
        ])

    def test_angle_threshold(self):
        # the joint turns by about 5.7 degrees, the exit back to X+ swivels
        # past 1 degree regardless of the threshold
        shape = [(0, 0), (10, 0), (20, 1)]
        self.assertEqual([s[0] for s in knife(shape)], [L, L, CW])
        self.assertEqual([s[0] for s in knife(shape, angle=3)],
                         [L, CCW, L, CW])

    def test_initial_direction(self):
        line = [(0, 0), (10, 0)]
        self.assertEqual(knife(line, initdir="X+"), [(L, (0, 0), (11, 0))])
        self.assertEqual(knife(line, initdir="X-"), [
            (CCW, (-1, 0), (1, 0)), (L, (1, 0), (11, 0)),
            (CCW, (11, 0), (9, 0)),
        ])
        self.assertEqual(knife(line, initdir="Y+"), [
            (CW, (0, 1), (1, 0)), (L, (1, 0), (11, 0)),
            (CCW, (11, 0), (10, 1)),
        ])
        self.assertEqual(knife(line, initdir="Y-"), [
            (CCW, (0, -1), (1, 0)), (L, (1, 0), (11, 0)),
            (CW, (11, 0), (10, -1)),
        ])

    def test_no_initial_direction(self):
        # a drag along the first move aligns the blade, then the cut, then
        # a degenerate swivel from (11, 0) back onto the end (10, 0)
        path = run(polyline([(0, 0), (10, 0)]), initdir="none")
        self.assertEqual(ends(path)[:2], [
            (L, (0, 0), (1, 0)), (L, (1, 0), (11, 0)),
        ])
        self.assertEqual(ends(path)[2][1:], ((11, 0), (10, 0)))

    def test_arc_input(self):
        path = polyline([(0, 0), (10, 0)])
        path.append(Segment(CCW, Vector(10, 0), Vector(10, 10),
                            Vector(10, 5)))
        path = run(path)
        self.assertEqual(ends(path), [
            (L, (0, 0), (11, 0)), (CCW, (11, 0), (9, 10)),
            (CCW, (9, 10), (11, 10)),
        ])
        self.assertEqual(tuple(round(v, 6) for v in path[1].C), (10, 5))

    def test_swivel_height(self):
        path = run(polyline(SQUARE), swivelz=0.5)
        self.assertEqual([s._inside for s in path],
                         [[], [0.5], [], [0.5], [], [0.5], [], [0.5]])

    def test_overcut_rewalks_closed_path(self):
        self.assertEqual(knife(SQUARE, overcut=3)[-2:], [
            (CCW, (0, -1), (1, 0)), (L, (1, 0), (4, 0)),
        ])

    def test_overcut_spans_segments(self):
        # the whole first side, a swivel, 2 mm of the second side, X+
        self.assertEqual(knife(SQUARE, overcut=12)[-4:], [
            (L, (1, 0), (11, 0)), (CCW, (11, 0), (10, 1)),
            (L, (10, 1), (10, 3)), (CW, (10, 3), (11, 2)),
        ])

    def test_no_overcut_on_open_path(self):
        shape = [(0, 0), (10, 0), (10, 10)]
        self.assertEqual(knife(shape, overcut=3), knife(shape))


class TestDragknifeSimulate(unittest.TestCase):
    def test_compensated_square_cuts_the_square(self):
        blade = cut(run(polyline(SQUARE)))
        self.assertTrue(all(s.type == L for s in blade))
        # the blade starts 1 mm behind the start, facing X+
        self.assertEqual(ends(blade)[0][1], (-1, 0))
        for segment in blade:
            p = segment.B
            if p[0] < 0 and abs(p[1]) < 1e-9:
                continue  # still on the way in to the start
            self.assertAlmostEqual(on_square(p), 0.0, places=6)
        # the sharp corners are cut
        for corner in SQUARE[1:]:
            self.assertAlmostEqual(nearest(blade, corner), 0.0)

    def test_compensated_square_any_direction(self):
        for initdir in ("X+", "X-", "Y+", "Y-"):
            blade = cut(run(polyline(SQUARE), initdir=initdir),
                        initdir=initdir)
            for corner in SQUARE[1:]:
                self.assertAlmostEqual(nearest(blade, corner), 0.0,
                                       msg=initdir)

    def test_compensated_overcut_closes_the_square(self):
        blade = cut(run(polyline(SQUARE), overcut=3))
        # past the start corner again, along the first side
        self.assertAlmostEqual(nearest(blade, (3, 0)), 0.0)
        self.assertGreater(
            sum(1 for s in blade if abs(s.B[1]) < 1e-6 and 0 < s.B[0] < 3),
            20)  # first side cut twice

    def test_uncompensated_corners_get_rounded(self):
        blade = cut(polyline(SQUARE))
        for corner in SQUARE[1:4]:
            self.assertGreater(nearest(blade, corner), 0.5)


if __name__ == "__main__":
    unittest.main()
