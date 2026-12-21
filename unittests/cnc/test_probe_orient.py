import math
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNC import CNC  # noqa: E402
from GCode import Block, GCode, Orient, Probe  # noqa: E402


def grid(xmax=10.0, ymax=10.0, xn=3, yn=3, z=lambda x, y: x + 2 * y):
    """Probe 0..xmax x 0..ymax of xn x yn points at heights z(x, y)"""
    probe = Probe()
    probe.xmin, probe.xmax, probe.xn = 0.0, xmax, xn
    probe.ymin, probe.ymax, probe.yn = 0.0, ymax, yn
    probe.xstep()
    probe.ystep()
    probe.makeMatrix()
    for j in range(yn):
        for i in range(xn):
            probe.matrix[j][i] = z(i * probe._xstep, j * probe._ystep)
    return probe


class TestProbe(unittest.TestCase):
    def test_scan_snakes_over_the_grid(self):
        probe = grid(10, 5, 3, 2)
        probe.zmin, probe.zmax = -2.0, 1.0
        lines = probe.scan()
        self.assertTrue(probe.start)
        self.assertEqual(lines[0], f"G0Z{CNC.vars['safe']:.4f}")
        moves = [line for line in lines[1:] if line.startswith("G0X")]
        self.assertEqual(moves, [
            "G0X0.0000Y0.0000",
            "G0X0.0000Y0.0000", "G0X5.0000Y0.0000", "G0X10.0000Y0.0000",
            "G0X10.0000Y5.0000", "G0X5.0000Y5.0000", "G0X0.0000Y5.0000",
            "G0X0.0000Y0.0000"])
        probes = [line for line in lines if line.startswith(CNC.vars["prbcmd"])]
        self.assertEqual(len(probes), 6)
        self.assertEqual(probes[0], f"{CNC.vars['prbcmd']}Z-2.0000"
                                    f"F{CNC.vars['prbfeed']:g}")
        self.assertEqual(lines.count("G0Z1.0000"), 7)

    def test_add_fills_the_matrix(self):
        probe = grid(10, 5, 3, 2)
        probe.add(5.0, 0.0, 1.0)  # not scanning: ignored
        probe.scan()
        probe.add(2.5, 0.0, 9.0)  # between the grid points
        probe.add(20.0, 0.0, 9.0)  # outside
        probe.add(0.0, 5.6, 9.0)  # too far from the grid point
        self.assertEqual(probe.points, [])
        for j, y in enumerate((0.0, 5.0)):
            for i, x in enumerate((10.0, 5.0, 0.0)):
                probe.add(x + 0.01, y - 0.01, 10 * j + i)
        self.assertFalse(probe.start)  # all points probed
        self.assertEqual(probe.matrix, [[2, 1, 0], [12, 11, 10]])
        self.assertEqual(len(probe.points), 6)

    def test_set_zero(self):
        probe = grid()
        probe.setZero(5.0, 2.5)  # height 10 there
        self.assertTrue(probe.zeroed)
        self.assertEqual(probe.matrix[0], [-10.0, -5.0, 0.0])
        self.assertEqual(probe.points[-1], [10.0, 10.0, 20.0])
        self.assertAlmostEqual(probe.interpolate(5.0, 2.5), 0.0)

        empty = Probe()
        empty.zeroed = True
        empty.setZero(0, 0)
        self.assertFalse(empty.zeroed)

    def assertSegments(self, segments, expected):
        self.assertEqual(len(segments), len(expected))
        for got, exp in zip(segments, expected):
            for a, b in zip(got, exp):
                self.assertAlmostEqual(a, b)

    def test_split_line_at_the_cells(self):
        # z = x + 2y is linear: the bilinear interpolation is exact
        probe = grid()  # cells of 5 x 5
        # backwards in X
        self.assertSegments(probe.splitLine(9, 8, -1, 1, 8, -1),
                            [(5, 8, 20), (1, 8, 16)])
        # backwards in Y, descending
        self.assertSegments(probe.splitLine(2, 9, 0, 2, 1, -8),
                            [(2, 5, 8), (2, 1, -4)])
        # through the corner of the cells: one point, not two
        self.assertSegments(probe.splitLine(9, 9, 0, 1, 1, 0),
                            [(5, 5, 15), (1, 1, 3)])
        # across a column and a row at different places
        self.assertSegments(probe.splitLine(1, 4, 0, 9, 8, 0),
                            [(3, 5, 13), (5, 6, 17), (9, 8, 25)])
        # plunge only
        self.assertSegments(probe.splitLine(3, 3, 0, 3, 3, -1),
                            [(3, 3, 8)])


class TestOrient(unittest.TestCase):
    def setUp(self):
        self.phi, self.xo, self.yo = math.radians(30), 5.0, -3.0
        c, s = math.cos(self.phi), math.sin(self.phi)
        self.orient = Orient()
        for x, y in ((0, 0), (10, 0), (0, 10), (7, 4)):
            self.orient.add(c * x - s * y + self.xo, s * x + c * y + self.yo,
                            x, y)

    def test_solve_recovers_rotation_and_offset(self):
        phi, xo, yo = self.orient.solve()
        self.assertTrue(self.orient.valid)
        self.assertAlmostEqual(phi, self.phi)
        self.assertAlmostEqual(xo, self.xo)
        self.assertAlmostEqual(yo, self.yo)
        for err in self.orient.error():
            self.assertAlmostEqual(err, 0.0)

    def test_conversions_are_inverse(self):
        self.orient.solve()
        xm, ym = self.orient.gcode2machine(10, 0)
        self.assertAlmostEqual(xm, self.orient[1][0])
        self.assertAlmostEqual(ym, self.orient[1][1])
        x, y = self.orient.machine2gcode(xm, ym)
        self.assertAlmostEqual(x, 10)
        self.assertAlmostEqual(y, 0)

    def test_error_of_a_misplaced_marker(self):
        xm, ym, x, y = self.orient.markers[3]
        self.orient.markers[3] = (xm + 0.4, ym, x, y)
        self.orient.solve()
        minerr, avgerr, maxerr = self.orient.error()
        self.assertGreater(minerr, 0.0)
        self.assertLess(minerr, avgerr)
        self.assertLess(avgerr, maxerr)
        self.assertLess(maxerr, 0.4)  # least squares spread it
        self.assertEqual(self.orient.errors.index(maxerr), 3)

    def test_unsolvable(self):
        orient = Orient()
        orient.add(1, 1, 0, 0)
        self.assertRaisesRegex(Exception, "Too few", orient.solve)
        orient.add(20, 1, 10, 0)  # scaled by 2
        self.assertRaisesRegex(Exception, "skew", orient.solve)
        self.assertFalse(orient.valid)
        orient = Orient()
        orient.add(1, 1, 0, 0)
        orient.add(1, 1, 0, 0)  # the same point twice
        self.assertRaisesRegex(Exception, "Unable", orient.solve)

    def test_orient_lines(self):
        gcode = GCode()
        gcode.orient = self.orient
        block = Block("cut")
        block.extend(["G0 X0 Y0", "G1 X10 Y0"])
        gcode.blocks.append(block)
        self.assertIsNotNone(gcode.orientLines([(0, 0), (0, 1)]))  # invalid
        self.orient.solve()
        gcode.orientLines([(0, 0), (0, 1)])
        self.assertEqual(gcode.blocks[0][1], "G1 X13.660254 Y2")


class TestAutolevelBlocks(unittest.TestCase):
    def test_autolevel_selected_blocks(self):
        gcode = GCode()
        gcode.probe = grid(z=lambda x, y: 0.1 * x)
        for name, enable in (("Header", True), ("cut", True), ("off", False)):
            block = Block(name)
            block.enable = enable
            block.extend(["G0 X0 Y0 Z1", "G1 X10 Z-1 F100"])
            gcode.blocks.append(block)
        before = [list(block) for block in gcode.blocks]
        gcode.autolevel([0, 1, 2])
        self.assertEqual(gcode.blocks[1].name(), "cut [autolevel]")
        self.assertEqual(gcode.blocks[1],
                         ["G0X0Y0Z1", "G1X5Y0Z0.5F100", "G1X10Y0Z0"])
        self.assertEqual(gcode.blocks[0], before[0])
        self.assertEqual(gcode.blocks[2], before[2])
        gcode.undo()
        self.assertEqual(gcode.blocks[1].name(), "cut")
        self.assertEqual(gcode.blocks[1], before[1])


if __name__ == "__main__":
    unittest.main()
