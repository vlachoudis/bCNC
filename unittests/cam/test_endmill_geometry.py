"""Geometry of the end mills in the database (see images/endmills.png)."""
import importlib.util
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from CNCCanvas import MILL_TYPES, CNCCanvas
from imageToGcode import vee_common

# Other tests replace ToolsPage in sys.modules by a stub
_spec = importlib.util.spec_from_file_location(
    "realToolsPage", os.path.join(pathfix.PRGPATH, "ToolsPage.py"))
_toolsPage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_toolsPage)
EndMill = _toolsPage.EndMill


class Tools(dict):
    def __init__(self, inches=False, **values):
        self.inches = inches
        self.digits = 4
        self["EndMill"] = mill = EndMill(self)
        mill.n, mill.current = 1, 0
        for name, value in {"number": 1, **values}.items():
            mill.values[name + ".0"] = value

    def fromMm(self, value):
        return value / 25.4 if self.inches else value


def cutDiameter(**values):
    return Tools(**values)["EndMill"].cutDiameter()


def millParams(**values):
    canvas = SimpleNamespace(app=SimpleNamespace(tools=Tools(**values)))
    return CNCCanvas.millParams(canvas, "1")


class TestEndMillGeometry(unittest.TestCase):
    def test_cut_diameter(self):
        vbit = {"shape": "V-cutting", "diameter": 6.0}
        self.assertEqual(cutDiameter(tip=0.2, **vbit), 0.2)
        for unset in ({}, {"tip": ""}, {"tip": 0.0}):
            self.assertEqual(cutDiameter(**unset, **vbit), 6.0)
        self.assertAlmostEqual(
            cutDiameter(inches=True, tip=2.54, **vbit), 0.1)
        # the radius of the corners, not a diameter
        self.assertEqual(
            cutDiameter(shape="Radiused", diameter=6.0, tip=1.0), 6.0)

    def test_label(self):
        mill = Tools(name="Bit", shape="V-cutting", diameter=6.0,
                     tip=0.2)["EndMill"]
        self.assertEqual(mill.label(), "[T01] Bit (6mm, tip 0.2mm)")
        self.assertEqual(mill.toolChange("1"), ";T1 M6 (Bit 6mm, tip 0.2mm)")
        mill["tip"] = ""
        self.assertEqual(mill.label(), "[T01] Bit (6mm)")

    def test_mill_params(self):
        vbit = {"shape": "V-cutting", "diameter": 6.0, "angle": 90.0,
                "axis": 12.0}  # the shank is not a part of the geometry
        for tip, radius in ((0.2, 0.1), ("", 0.0), (8.0, 3.0)):
            kind, largest, slope, tipRadius = millParams(tip=tip, **vbit)
            self.assertEqual((kind, largest, tipRadius),
                             (MILL_TYPES["V-cutting"], 3.0, radius))
            self.assertAlmostEqual(slope, 1.0)
        self.assertEqual(
            millParams(shape="Ball End", diameter=6.0, tip=1.0),
            (MILL_TYPES["Ball End"], 3.0, 0.0, 0.0))

    def test_heightmap_vbit(self):
        height = vee_common(90.0, tip=1.0)
        self.assertEqual(height(0.4, 3.0), 0.0)
        self.assertAlmostEqual(height(2.5, 3.0), 2.0)


if __name__ == "__main__":
    unittest.main()
