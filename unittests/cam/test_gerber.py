import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import fileformats  # noqa: E402
import gerber  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import GCode  # noqa: E402
from bpath import Segment  # noqa: E402

# Copper layer in the format KiCad 10 writes (RoundRect macro as KiCad
# defines it), with four separate pieces of copper:
# - two round pads joined by a track (10 mm, 1 mm wide)
# - a rounded rectangle pad 2 x 1.5 mm, corner radius 0.25 mm
# - a 5 x 5 mm region (zone)
# - a half circle track (radius 5 mm, 1 mm wide) drawn as an arc
COPPER = """\
G04 test copper*
%TF.FileFunction,Copper,L1,Top*%
%FSLAX46Y46*%
%MOMM*%
%AMRoundRect*
0 Rectangle with rounded corners*
4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*
1,1,$1+$1,$2,$3*
1,1,$1+$1,$4,$5*
1,1,$1+$1,$6,$7*
1,1,$1+$1,$8,$9*
20,1,$1+$1,$2,$3,$4,$5,0*
20,1,$1+$1,$4,$5,$6,$7,0*
20,1,$1+$1,$6,$7,$8,$9,0*
20,1,$1+$1,$8,$9,$2,$3,0*%
%TA.AperFunction,SMDPad,CuDef*%
%ADD10C,1.000000*%
%ADD11RoundRect,0.250000X-0.750000X-0.500000X0.750000X-0.500000X0.750000X0.500000X-0.750000X0.500000*%
%TD*%
%LPD*%
D10*
X0Y0D03*
X10000000Y0D03*
%TO.N,GND*%
G01*
X0Y0D02*
X10000000Y0D01*
%TD*%
D11*
X20000000Y0D03*
G36*
X0Y5000000D02*
G01*
X5000000Y5000000D01*
X5000000Y10000000D01*
X0Y10000000D01*
X0Y5000000D01*
G37*
G75*
D10*
X30000000Y0D02*
G03X30000000Y10000000I0J5000000D01*
M02*
"""

# Board outline 40 x 20 mm with one rounded corner (radius 2 mm)
OUTLINE = """\
%TF.FileFunction,Profile,NP*%
%FSLAX46Y46*%
%MOMM*%
%ADD10C,0.100000*%
D10*
X0Y0D02*
G01*
X40000000Y0D01*
X40000000Y18000000D01*
G75*
G03X38000000Y20000000I-2000000J0D01*
G01*
X0Y20000000D01*
X0Y0D01*
M02*
"""


@unittest.skipUnless(gerber.available(), "shapely is not installed")
class TestGerberReader(unittest.TestCase):
    def copper(self):
        layer = gerber.Gerber()
        layer.parse(COPPER)
        return layer

    def test_copper_merged(self):
        layer = self.copper()
        self.assertEqual(layer.function, "Copper,L1,Top")
        self.assertFalse(layer.isOutline())
        pieces = sorted(gerber.polygons(layer.image()),
                        key=lambda p: p.bounds[0])
        self.assertEqual(len(pieces), 4)
        stadium, region, roundrect, arc = (
            pieces[0], pieces[1], pieces[2], pieces[3])
        # pads and track merge into one stadium shape
        self.assertAlmostEqual(stadium.area, 10 + math.pi * 0.25, delta=0.01)
        self.assertAlmostEqual(region.area, 25.0, places=6)
        self.assertAlmostEqual(roundrect.area, 3.0 - (4 - math.pi) * 0.0625,
                               delta=0.01)
        self.assertEqual([round(v, 6) for v in roundrect.bounds],
                         [19.0, -0.75, 21.0, 0.75])
        # half circle G03 from (30,0) to (30,10) around (30,5) bulges to +X
        self.assertAlmostEqual(arc.bounds[2], 35.5, places=2)
        self.assertAlmostEqual(arc.area, math.pi * 5 + math.pi * 0.25,
                               delta=0.05)

    def test_isolation(self):
        copper = self.copper().image()
        iso = gerber.polygons(copper.buffer(0.1))
        self.assertEqual(len(iso), 4)
        # a tool wider than the 4.5 mm gap merges the region and the stadium
        self.assertEqual(len(gerber.polygons(copper.buffer(2.0))), 4)
        self.assertEqual(len(gerber.polygons(copper.buffer(2.5))), 3)

    def test_voronoi(self):
        from medialaxis import voronoi
        from shapely.geometry import MultiLineString
        from shapely.ops import polygonize, unary_union
        copper = self.copper().image()
        # halfway in the narrowest gap, 4.5 mm between the stadium and
        # the region, or halfway to the box around (a margin of 4 mm)
        for margin, clearance in [(5.0, 2.25), (4.0, 2.0)]:
            lines = voronoi(copper, margin)
            self.assertAlmostEqual(MultiLineString(lines).distance(copper),
                                   clearance, delta=0.01)
        # the cuts enclose each piece of copper in a cell of its own
        cells = list(polygonize(unary_union(lines)))
        self.assertEqual(len(cells), 4)
        for piece in gerber.polygons(copper):
            self.assertEqual(sum(c.contains(piece) for c in cells), 1)
        self.assertEqual(voronoi(copper.buffer(-5), 1.0), [])

    def test_flash_hole(self):
        for aperture in ("C,4", "R,4X3", "O,3X4", "P,4X6X30"):
            with self.subTest(aperture=aperture):
                layer = gerber.Gerber()
                layer.parse("%FSLAX24Y24*%%MOMM*%"
                            f"%ADD10{aperture}X1*%D10*X20000Y-30000D03*M02*")
                pad = layer.image()
                self.assertEqual(len(pad.interiors), 1)
                self.assertEqual(pad.interiors[0].bounds,
                                 (1.5, -3.5, 2.5, -2.5))

    def test_flash_hole_leaves_existing_copper(self):
        layer = gerber.Gerber()
        layer.parse("%FSLAX24Y24*%%MOIN*%"
                    "%ADD10C,0.02*%%ADD11C,0.20X0.10*%"
                    "D10*X0Y0D03*D11*X0Y0D03*M02*")
        # The small pad should survive inside the larger pad's hole.
        pads = sorted(gerber.polygons(layer.image()), key=lambda p: p.area)
        self.assertEqual(len(pads), 2)
        self.assertAlmostEqual(pads[0].bounds[2], 0.254)
        self.assertAlmostEqual(pads[1].interiors[0].bounds[2], 1.27)

    def test_clear_polarity(self):
        layer = gerber.Gerber()
        layer.parse(COPPER.replace("M02*", "%LPC*%\nD10*\nX2500000Y7500000D03*\nM02*"))
        region = [p for p in gerber.polygons(layer.image())
                  if p.bounds[0] == 0.0 and p.bounds[1] == 5.0][0]
        self.assertEqual(len(region.interiors), 1)  # 1 mm hole in the zone

    def test_outline(self):
        layer = gerber.Gerber()
        layer.parse(OUTLINE)
        self.assertTrue(layer.isOutline())
        contours = layer.contours()
        self.assertEqual(len(contours), 1)
        board = contours[0]
        self.assertTrue(board.closed)
        self.assertFalse(board.hole)
        self.assertEqual(len(board.draws), 5)  # the corner is one arc
        arcs = [d for d in board.draws if d.center is not None]
        self.assertEqual(arcs, [gerber.Draw((40.0, 18.0), (38.0, 20.0),
                                            (38.0, 18.0), False)])

    def test_outline_chaining_and_cutouts(self):
        # a square drawn out of order and partly backwards, a square
        # cutout, a round cutout as one full circle G02, an open line
        layer = gerber.Gerber()
        layer.parse("""%FSLAX46Y46*%
%MOMM*%
%ADD10C,0.1*%
D10*
G01*
X0Y0D02*
X30000000Y0D01*
X30000000Y30000000D02*
X0Y30000000D01*
X30000000Y0D02*
X30000000Y30000000D01*
X0Y0D02*
X0Y30000000D01*
X5000000Y5000000D02*
X10000000Y5000000D01*
X10000000Y10000000D01*
X5000000Y10000000D01*
X5000000Y5000000D01*
G75*
X25000000Y20000000D02*
G02X25000000Y20000000I-3000000J0D01*
G01*
X40000000Y0D02*
X40000000Y30000000D01*
M02*
""")
        found = sorted((len(c.draws), c.closed, c.hole)
                       for c in layer.contours())
        self.assertEqual(found, [(1, False, False),  # open line
                                 (1, True, True),  # round cutout
                                 (4, True, False),  # board
                                 (4, True, True)])  # square cutout
        for contour in layer.contours():
            for a, b in zip(contour.draws, contour.draws[1:]):
                self.assertEqual(a.end, b.start)  # joined end to start

    def test_unsupported(self):
        layer = gerber.Gerber()
        with self.assertRaises(ValueError):
            layer.parse("%FSLAX46Y46*%\n%MOMM*%\n%SRX2Y2I10J10*%\nM02*")


@unittest.skipUnless(gerber.available(), "shapely is not installed")
class TestImportGerber(unittest.TestCase):
    def setUp(self):
        self.saved = CNC.inch, CNC.vars["diameter"]
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        CNC.inch, CNC.vars["diameter"] = self.saved
        self.dir.cleanup()

    def write(self, name, text):
        filename = os.path.join(self.dir.name, name)
        with open(filename, "w") as f:
            f.write(text)
        return filename

    def load(self, gcode, filename):
        fileformats.find(filename).load(gcode, filename)

    def test_copper_and_isolation(self):
        CNC.inch = False
        CNC.vars["diameter"] = 0.2
        gcode = GCode()
        self.load(gcode, self.write("board-F_Cu.gtl", COPPER))
        blocks = [(b.name(), b.enable, len(gcode.toPath(i)))
                  for i, b in enumerate(gcode.blocks)
                  if b.name() not in ("Header", "Footer")]
        self.assertEqual(blocks, [("board-F_Cu copper", True, 4),
                                  ("board-F_Cu voronoi max D2mm", False, 9),
                                  ("board-F_Cu isolation D0.2mm", False, 4)])

    def test_copper_arcs_fitted(self):
        # shapely merges the copper as polygons, the pads come back as arcs
        # within ARC_FIT of that polygon
        from shapely.geometry import Point
        CNC.inch = False
        CNC.vars["diameter"] = 0.0
        filename = self.write("board-F_Cu.gtl", COPPER)
        gcode = GCode()
        self.load(gcode, filename)
        block = [i for i, b in enumerate(gcode.blocks)
                 if b.name() == "board-F_Cu copper"][0]
        paths = gcode.toPath(block)
        arcs = [s for p in paths for s in p if s.type != Segment.LINE]
        self.assertTrue(arcs)
        shapes = gerber.polygons(gerber.Gerber(filename).image())
        polygons = sorted(shapes, key=lambda p: p.bounds)
        fitted = sorted(paths, key=lambda p: p.bbox())
        self.assertEqual(len(fitted), sum(1 + len(p.interiors)
                                          for p in polygons))
        for path in fitted:
            ring = min((r for p in polygons for r in [p.exterior, *p.interiors]),
                       key=lambda r: abs(r.length - path.length()))
            for segment in path:
                for t in range(11):
                    P = segment.distPoint(segment.length() * t / 10)
                    self.assertLess(ring.distance(Point(P[0], P[1])), 0.006)

    def test_no_diameter_no_isolation(self):
        CNC.inch = False
        CNC.vars["diameter"] = 0.0
        gcode = GCode()
        self.load(gcode, self.write("board-F_Cu.gtl", COPPER))
        names = [b.name() for b in gcode.blocks]
        self.assertIn("board-F_Cu copper", names)
        self.assertTrue(any(n.startswith("board-F_Cu voronoi max D")
                            for n in names))  # needs no tool
        self.assertFalse(any("isolation" in n for n in names))

    def test_outline_arcs_and_directions(self):
        CNC.inch = False
        gcode = GCode()
        self.load(gcode, self.write("cut-Edge_Cuts.gm1", OUTLINE.replace(
            "M02*", "G75*\nX20000000Y10000000D02*\n"
                    "G02X20000000Y10000000I-3000000J0D01*\nM02*")))
        block = [i for i, b in enumerate(gcode.blocks)
                 if b.name() == "cut-Edge_Cuts outline"][0]
        board, hole = gcode.toPath(block)
        self.assertEqual(board.direction(), 1)  # outside CW
        self.assertEqual(hole.direction(), -1)  # cutout CCW
        self.assertEqual([s.type for s in hole],
                         [Segment.CCW, Segment.CCW])  # circle, 2 halves
        xmin, ymin, xmax, ymax = hole.bbox()
        self.assertAlmostEqual(xmax - xmin, 6.0, places=3)
        self.assertEqual(sum(1 for s in board if s.type != Segment.LINE), 1)
        lines = "\n".join(gcode.blocks[block])
        self.assertIn("g2 x40 y18 i0 j-2", lines)

    def test_outline_inch(self):
        CNC.inch = True
        gcode = GCode()
        self.load(gcode, self.write("board-Edge_Cuts.gm1", OUTLINE))
        block = [i for i, b in enumerate(gcode.blocks)
                 if b.name() == "board-Edge_Cuts outline"][0]
        paths = gcode.toPath(block)
        self.assertEqual(len(paths), 1)
        xmin, ymin, xmax, ymax = paths[0].bbox()
        self.assertAlmostEqual(xmax - xmin, 40 / 25.4, places=4)
        self.assertAlmostEqual(ymax - ymin, 20 / 25.4, places=4)


if __name__ == "__main__":
    unittest.main()
