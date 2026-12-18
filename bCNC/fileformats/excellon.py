# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Excellon drill files: a block of holes for each drill size, to be
drilled to depth by CAM > Drill like the points of a DXF, and a block of
the outlines of the slots (holes that are not round) cut by each tool,
to be milled with a smaller end mill (e.g. CAM > Pocket or Profile).

The outline of a slot cut along a single line or arc is exact, of a
full circle or a route of more segments it is the merged outline (needs shapely, the
centerline is imported without it)."""

import os

import gerber
from bmath import Vector
from bpath import Path, Segment
from excellon import Excellon
from CNC import CNC
from fileformats import FileFormat, FormatError, framed
from fileformats.gerber import arcSegments, polygonPaths

KIND = {"L": Segment.LINE, "CW": Segment.CW, "CCW": Segment.CCW}


def strokeOutline(segment, r, label):
    """Outline of one line or arc cut by a tool of radius r, CCW (a hole
    in the material); None for a full circle or an arc too tight for the
    tool, merged by shapely"""
    kind, A, B, C = segment
    path = Path(label)
    if kind == "L":
        d = (B - A).unit()
        n = Vector(-d[1] * r, d[0] * r)  # left
        path.append(Segment(Segment.LINE, A - n, B - n))
        path.append(Segment(Segment.CCW, B - n, B + n, B))
        path.append(Segment(Segment.LINE, B + n, A + n))
        path.append(Segment(Segment.CCW, A + n, A - n, A))
    else:
        R = (A - C).length()
        if R <= r or A == B:  # a ring has an island, left to shapely
            return None
        fwd, back = KIND[kind], KIND["CW" if kind == "CCW" else "CCW"]
        ea, eb = (A - C).unit(), (B - C).unit()
        Ao, Ai = C + (R + r) * ea, C + (R - r) * ea
        Bo, Bi = C + (R + r) * eb, C + (R - r) * eb
        path.append(Segment(fwd, Ao, Bo, C))
        path.append(Segment(fwd, Bo, Bi, B))
        path.append(Segment(back, Bi, Ai, C))
        path.append(Segment(fwd, Ai, Ao, A))
    path.directionSet(-1)
    return path


def routeLine(route):
    """shapely line of a route, arcs as points (in mm)"""
    points = [route[0][1]]
    for kind, A, B, C in route:
        if kind == "L":
            points.append(B)
        else:
            points.extend(gerber.arcPoints(A, B, C, kind == "CW"))
    return gerber.LineString(points)


def centerline(route, label):
    path = Path(label)
    for kind, A, B, C in route:
        if kind == "L":
            path.append(Segment(Segment.LINE, A, B))
        else:
            path.extend(arcSegments(KIND[kind], A, B, C))
    return path


def slotPaths(drill, tool, label):
    """Outlines of the slots of a tool in bCNC units, or the centerlines
    of the routes that need shapely when it is missing"""
    scale = 1.0 / 25.4 if CNC.inch else 1.0
    mm = drill.to(False, 1.0)  # file units to mm

    def convert(route, f):
        return [(kind, f(A), f(B), C and f(C)) for kind, A, B, C in route]

    def vector(xy):
        return Vector(xy[0] * mm * scale, xy[1] * mm * scale)

    r = tool.diameter * mm / 2.0
    routes = []  # left to merge with shapely
    for route in tool.slots:
        outline = len(route) == 1 and strokeOutline(
            convert(route, vector)[0], r * scale, label)
        if outline:
            yield outline
        else:
            routes.append(route)
    if not routes:
        return
    if not gerber.available():
        for route in routes:
            yield centerline(convert(route, vector), f"{label} centerline")
        return
    shape = gerber.unary_union([
        routeLine(convert(route, lambda xy: (xy[0] * mm, xy[1] * mm)))
        .buffer(r, quad_segs=64) for route in routes])
    yield from polygonPaths(gerber.polygons(shape), label, scale, outside=-1)


class ExcellonFormat(FileFormat):
    name = "Excellon"
    extensions = (".drl", ".xln")
    priority = 45

    def load(self, gcode, filename):
        try:
            drill = Excellon(filename)
        except (ValueError, KeyError) as e:
            raise FormatError(f"{filename}: {e}") from e
        name = os.path.splitext(os.path.basename(filename))[0]
        gcode.filename = ""
        with framed(gcode):
            for number, tool in drill.tools.items():
                dia = drill.to(CNC.inch, tool.diameter)
                label = f"{name} T{number} D{dia:.4g}"
                if tool.holes:
                    gcode.importHoles(
                        label,
                        [(drill.to(CNC.inch, x), drill.to(CNC.inch, y))
                         for x, y in tool.holes])
                paths = [p for p in slotPaths(drill, tool, label + " slots")
                         if p]
                if paths:
                    gcode.importPath(None, paths, multiblock=False)
