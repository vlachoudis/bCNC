"""Tests for the DXF reader."""
import unittest

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

import spline
from dxf import DXF


def read_entities(pairs):
    """Read DXF with ENTITIES section made of (tag, value) pairs"""
    pairs = [(0, "SECTION"), (2, "ENTITIES")] + pairs \
        + [(0, "ENDSEC"), (0, "EOF")]
    fd, name = tempfile.mkstemp(suffix=".dxf")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("".join(f"{tag}\n{value}\n" for tag, value in pairs))
        dxf = DXF(name, "r")
        dxf.readFile()
        dxf.close()
    finally:
        os.unlink(name)
    return dxf


class TestDXFPolyline(unittest.TestCase):
    def test_r2000_seqend_with_handle(self):
        # issue #1097: R13+ SEQEND carries handle/owner/subclass before the
        # layer, the handle used to be read as a bogus entity type ("E0")
        pairs = [(0, "POLYLINE"), (5, "DF"), (330, "1F"),
                 (100, "AcDbEntity"), (8, "L"), (100, "AcDb2dPolyline"),
                 (66, 1), (10, 0.0), (20, 0.0), (30, 0.0), (70, 1)]
        for i, (x, y) in enumerate([(0, 0), (10, 0), (10, 10), (0, 10)]):
            pairs += [(0, "VERTEX"), (5, f"{0xD0 + i:X}"), (330, "DF"),
                      (100, "AcDbEntity"), (8, "L"), (100, "AcDbVertex"),
                      (100, "AcDb2dVertex"), (10, x), (20, y), (30, 0.0)]
        pairs += [(0, "SEQEND"), (5, "E0"), (330, "DF"),
                  (100, "AcDbEntity"), (8, "L"),
                  (0, "LINE"), (5, "E1"), (330, "1F"), (100, "AcDbEntity"),
                  (8, "L"), (100, "AcDbLine"), (10, 20.0), (20, 0.0),
                  (30, 0.0), (11, 30.0), (21, 0.0), (31, 0.0)]
        dxf = read_entities(pairs)

        types = [e.type for e in dxf.layers["L"].entities]
        self.assertEqual(types, ["POLYLINE", "LINE"])
        poly = dxf.layers["L"].entities[0]
        self.assertEqual(poly[10], [0.0, 10.0, 10.0, 0.0])
        self.assertEqual(poly[20], [0.0, 0.0, 10.0, 10.0])


class TestDXFExtrusion(unittest.TestCase):
    def test_arc_with_negative_extrusion_is_mirrored(self):
        # OCS with extrusion (0,0,-1) has mirrored X axis
        dxf = read_entities([
            (0, "ARC"), (8, "L"), (10, -100.0), (20, 50.0), (30, 0.0),
            (40, 10.0), (210, 0.0), (220, 0.0), (230, -1.0),
            (50, 0.0), (51, 90.0)])
        arc = dxf.layers["L"].entities[0]
        self.assertAlmostEqual(arc.center()[0], 100.0)
        self.assertAlmostEqual(arc.center()[1], 50.0)
        # OCS arc (110,50)->(100,60) becomes WCS (90,50)<-(100,60), CCW
        self.assertAlmostEqual(arc.start()[0], 100.0)
        self.assertAlmostEqual(arc.start()[1], 60.0)
        self.assertAlmostEqual(arc.end()[0], 90.0)
        self.assertAlmostEqual(arc.end()[1], 50.0)

    def test_circle_with_negative_extrusion_is_mirrored(self):
        dxf = read_entities([
            (0, "CIRCLE"), (8, "L"), (10, -780.0), (20, -675.0), (30, 0.0),
            (40, 2.5), (210, 0.0), (220, 0.0), (230, -1.0)])
        self.assertAlmostEqual(dxf.layers["L"].entities[0].center()[0], 780.0)

    def test_3d_polyline_is_not_mirrored(self):
        # 3D polylines are in WCS, extrusion doesn't apply to them
        dxf = read_entities([
            (0, "POLYLINE"), (8, "L"), (66, 1), (70, 8), (230, -1.0),
            (0, "VERTEX"), (8, "L"), (10, 5.0), (20, 0.0), (30, 0.0),
            (0, "VERTEX"), (8, "L"), (10, 7.0), (20, 1.0), (30, 0.0),
            (0, "SEQEND")])
        self.assertEqual(dxf.layers["L"].entities[0][10], [5.0, 7.0])


class TestSpline(unittest.TestCase):
    # quarter circle as rational quadratic Bezier, knots not starting at 0
    CTRL = [(10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0)]
    KNOTS = [700.0, 700.0, 700.0, 715.7, 715.7, 715.7]
    W = [1.0, math.sqrt(0.5), 1.0]

    def test_knots_not_starting_at_zero(self):
        x, y, z = spline.spline2Polyline(
            list(self.CTRL), 2, False, 8, list(self.KNOTS))
        self.assertAlmostEqual(x[0], 10.0)
        self.assertAlmostEqual(y[0], 0.0)
        self.assertAlmostEqual(x[-1], 0.0)
        self.assertAlmostEqual(y[-1], 10.0)

    def test_rational_weights(self):
        x, y, z = spline.spline2Polyline(
            list(self.CTRL), 2, False, 8, list(self.KNOTS), self.W)
        for px, py in zip(x, y):
            self.assertAlmostEqual(math.hypot(px, py), 10.0)

    def test_dxf_reads_all_weights(self):
        pairs = [(0, "SPLINE"), (8, "L"), (70, 12), (71, 2), (72, 6),
                 (73, 3), (74, 0)]
        pairs += [(40, k) for k in self.KNOTS]
        pairs += [(41, w) for w in self.W]
        for cx, cy, cz in self.CTRL:
            pairs += [(10, cx), (20, cy), (30, cz)]
        dxf = read_entities(pairs)
        entity = dxf.layers["L"].entities[0]
        self.assertEqual(len(entity[41]), 3)
        entity.convert2Polyline(8)
        for px, py in zip(entity[10], entity[20]):
            self.assertAlmostEqual(math.hypot(px, py), 10.0)


def read_insunits(units):
    """Read DXF with only a HEADER section setting $INSUNITS"""
    pairs = [(0, "SECTION"), (2, "HEADER"), (9, "$INSUNITS"), (70, units),
             (0, "ENDSEC"), (0, "EOF")]
    fd, name = tempfile.mkstemp(suffix=".dxf")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("".join(f"{tag}\n{value}\n" for tag, value in pairs))
        dxf = DXF(name, "r")
        dxf.readFile()
        dxf.close()
    finally:
        os.unlink(name)
    return dxf


class TestDXFUnits(unittest.TestCase):
    def test_to_mm(self):
        for units, mm in ((DXF.INCHES, 25.4), (DXF.YARDS, 914.4),
                          (DXF.MICRONS, 0.001), (DXF.NANOMETERS, 1e-6)):
            dxf = read_insunits(units)
            self.assertAlmostEqual(
                dxf.convert(1.0, DXF.MILLIMETERS), mm, msg=units)

    def test_unknown_units(self):
        # 21-24 are US survey units, not in the table: treat as unitless
        dxf = read_insunits(21)
        self.assertEqual(dxf.convert(1.0, DXF.MILLIMETERS), 1.0)


if __name__ == "__main__":
    unittest.main()
