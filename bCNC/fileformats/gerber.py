# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Gerber layers (e.g. KiCad copper or Edge.Cuts), needs shapely.

Copper: merged copper outlines, enabled, for the CAM tools (e.g.
        Profile), and isolation blocks, disabled, to enable the one to
        mill: the Voronoi isolation (one cut halfway between each two
        neighbouring pieces of copper, the rest left as copper, whatever
        the tool, named with the widest tool that misses the copper)
        and, with a tool diameter set, the isolation paths around the
        copper.
        Merging needs shapely, which has no arcs: arcs are fitted back
        to the merged outlines, within ARC_FIT.
Outline: the board outline drawn in the layer, its arcs kept as arcs.
"""

import os

import gerber
from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from fileformats import FileFormat, FormatError, framed

ARC_FIT = 0.005  # mm, how far a fitted arc may be from the merged outline
LINE_FIT = 0.001  # mm, lines merged before fitting arcs
VORONOI_MARGIN = 2.0  # mm, box around the copper, Voronoi cut ~halfway


def point(xy, scale):
    return Vector(xy[0] * scale, xy[1] * scale)


def polygonPaths(polygons, label, scale, outside=1):
    """Paths of the rings of shapely polygons with arcs fitted, outside CW,
    holes CCW (conventional milling as in DXF import), the other way
    round with outside=-1 (polygons of holes in the material)"""
    for polygon in polygons:
        for ring, direction in [(polygon.exterior, outside),
                                *((hole, -outside)
                                  for hole in polygon.interiors)]:
            path = Path(label)
            points = [point(xy, scale) for xy in ring.coords]
            path.extend(Segment(Segment.LINE, A, B)
                        for A, B in zip(points, points[1:]) if A != B)
            path = path.mergeLines(LINE_FIT * scale).arcFit(ARC_FIT * scale, 3)
            if path:
                path.directionSet(direction)
                yield path


def linePaths(lines, label, scale):
    """Paths of shapely LineStrings with arcs fitted"""
    for line in lines:
        path = Path(label)
        points = [point(xy, scale) for xy in line.coords]
        path.extend(Segment(Segment.LINE, A, B)
                    for A, B in zip(points, points[1:]) if A != B)
        yield path.mergeLines(LINE_FIT * scale).arcFit(ARC_FIT * scale, 3)


def voronoiPaths(geometry, label, scale, margin=VORONOI_MARGIN, step=0.05):
    """Paths of the Voronoi isolation of a geometry in mm, named with the
    widest tool that misses it"""
    from shapely.geometry import MultiLineString
    from medialaxis import voronoi

    lines = voronoi(geometry, margin, step)
    if not lines:
        return []
    widest = 2.0 * MultiLineString(lines).distance(geometry) * scale
    unit = "in" if CNC.inch else "mm"
    return list(linePaths(lines, f"{label} max D{widest:.3g}{unit}", scale))


def arcSegments(kind, A, B, C):
    """Segments of an arc, a full circle (A == B) in two halves"""
    if A == B:
        M = 2 * C - A
        return [Segment(kind, A, M, C), Segment(kind, M, B, C)]
    return [Segment(kind, A, B, C)]


def contourPath(contour, label, scale):
    """Path of a gerber.Contour, its arcs as arcs, a full circle in two
    halves; closed: outside CW, a cutout CCW"""
    path = Path(label)
    for draw in contour.draws:
        A, B = point(draw.start, scale), point(draw.end, scale)
        if draw.center is None:
            path.append(Segment(Segment.LINE, A, B))
            continue
        kind = Segment.CW if draw.cw else Segment.CCW
        path.extend(arcSegments(kind, A, B, point(draw.center, scale)))
    if contour.closed:
        path.directionSet(-1 if contour.hole else 1)
    return path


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
        unit = "in" if CNC.inch else "mm"

        def add(paths, enable=True):
            paths = [p for p in paths if p]
            if paths:
                gcode.importPath(None, paths, enable=enable, multiblock=False)

        with framed(gcode):
            if layer.isOutline():
                label = f"{name} outline"
                add(contourPath(c, label, scale) for c in layer.contours())
            else:
                copper = layer.image()
                add(polygonPaths(gerber.polygons(copper), f"{name} copper",
                                 scale))
                add(voronoiPaths(copper, f"{name} voronoi", scale),
                    enable=False)
                diameter = CNC.vars["diameter"] / scale  # in mm
                if diameter > 0.0:
                    add(polygonPaths(
                        gerber.polygons(copper.buffer(diameter / 2.0)),
                        f"{name} isolation "
                        f"D{CNC.vars['diameter']:.4g}{unit}", scale),
                        enable=False)
