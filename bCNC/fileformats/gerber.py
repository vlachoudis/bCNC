"""Gerber layers (e.g. KiCad copper or Edge.Cuts), needs shapely.

Copper: merged copper outlines as a disabled reference block and,
        with a tool diameter set, the isolation paths around them.
Outline: the board outline drawn in the layer.
"""

import os

import gerber
from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from fileformats import FileFormat, FormatError, framed


class GerberFormat(FileFormat):
    name = "Gerber"
    extensions = tuple(gerber.EXTENSIONS)
    priority = 40

    def load(self, gcode, filename):
        if not gerber.available():
            raise FormatError(_("Gerber import needs the shapely python "
                                "module (pip install shapely)"))
        try:
            self.loadLayer(gcode, gerber.Gerber(filename), filename)
        except ValueError as e:
            raise FormatError(str(e)) from e

    def loadLayer(self, gcode, layer, filename):
        name = os.path.splitext(os.path.basename(filename))[0]
        gcode.filename = ""
        scale = 1.0 / 25.4 if CNC.inch else 1.0

        def ringPath(ring, cw, label):
            path = Path(label)
            pts = [Vector(x * scale, y * scale) for x, y in ring.coords]
            for A, B in zip(pts, pts[1:]):
                if A != B:
                    path.append(Segment(Segment.LINE, A, B))
            if ring.is_closed and path:
                path.directionSet(1 if cw else -1)
            return path

        def add(rings, label, enable=True):
            paths = [p for ring, cw in rings if (p := ringPath(ring, cw, label))]
            if paths:
                gcode.importPath(None, paths, enable=enable, multiblock=False)

        def rings(polygons):
            # outside CW, holes CCW (conventional milling as in DXF import)
            for polygon in polygons:
                yield polygon.exterior, True
                yield from ((hole, False) for hole in polygon.interiors)

        with framed(gcode):
            if layer.isOutline():
                polygons, lines = layer.outline()
                add([*rings(polygons), *((line, True) for line in lines)],
                    f"{name} outline")
            else:
                copper = layer.image()
                add(rings(gerber.polygons(copper)), f"{name} copper", False)
                diameter = CNC.vars["diameter"] / scale  # in mm
                if diameter > 0.0:
                    add(rings(gerber.polygons(copper.buffer(diameter / 2.0))),
                        f"{name} isolation D{CNC.vars['diameter']:.4g}")
