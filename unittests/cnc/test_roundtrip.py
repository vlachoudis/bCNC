import unittest

import os
import random
import sys
from math import cos, pi, sin

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from GCode import Block, GCode

SEED = 903
PATHS = 60


# A closed path around (cx, cy), its edges lines and arcs, some of them
# tiny (down to 1e-6) or nearly flat: what rounding turns into a full
# circle or a gap
def randomPath(rnd, cx, cy):
    points = []
    n = rnd.randint(3, 9)
    for angle in sorted(rnd.uniform(0, 2 * pi) for _ in range(n)):
        r = rnd.uniform(5, 50)
        points.append(Vector(cx + r * cos(angle), cy + r * sin(angle)))
        if rnd.random() < 0.3:  # a tiny edge after it
            d = 10 ** rnd.uniform(-6, -2)
            points.append(points[-1] + Vector(d, d * rnd.uniform(-1, 1)))
    path = Path("random")
    for A, B in zip(points, points[1:] + points[:1]):
        AB = B - A
        chord = AB.length()
        if rnd.random() < 0.5 or chord < 2e-5:  # shorter is a full circle
            path.append(Segment(Segment.LINE, A, B))
            continue
        # an arc bulging h from the chord, down to nearly flat
        h = chord * 10 ** rnd.uniform(-9, -0.5)
        radius = (chord ** 2 / 4 + h ** 2) / (2 * h)
        normal = Vector(-AB[1] / chord, AB[0] / chord)
        C = (A + B) * 0.5 + normal * (radius - h)
        path.append(Segment(Segment.CCW, A, B, C))
    return path


class TestRoundTrip(unittest.TestCase):
    # Path -> G-code -> rotate, move, round -> path: the same closed path,
    # no full circle appears, no gap opens
    def setUp(self):
        self.digits = CNC.digits

    def tearDown(self):
        CNC.digits = self.digits

    def roundtrip(self, path, edit):
        gcode = GCode()
        block = Block("random")
        block.extend(gcode.fromPath(path))
        gcode.blocks.append(block)
        items = [(0, i) for i in range(len(block))]
        edit(gcode, items)
        return gcode.toPath(0)

    def check(self, edit, tolerance):
        rnd = random.Random(SEED)
        for n in range(PATHS):
            far = rnd.choice((0.0, 1000.0, -9000.0))
            path = randomPath(rnd, far + rnd.uniform(-50, 50),
                              far + rnd.uniform(-50, 50))
            with self.subTest(path=n, far=far):
                back = self.roundtrip(path, edit)
                self.assertEqual(len(back), 1)
                self.assertTrue(back[0].isClosed())
                self.assertAlmostEqual(back[0].length(), path.length(),
                                       delta=tolerance * len(path))

    def test_written(self):
        self.check(lambda gcode, items: None, 1e-6)

    def test_rotated_and_moved(self):
        def edit(gcode, items):
            gcode.rotateLines(items, 17.0, 3.0, -2.0)
            gcode.moveLines(items, 0.1234567, -7.0)
        self.check(edit, 1e-6)

    def test_rounded(self):
        # 4 decimals: the ends move up to 7e-5, an arc's center more
        self.check(lambda gcode, items: gcode.roundLines(items, 4), 1e-3)


if __name__ == "__main__":
    unittest.main()
