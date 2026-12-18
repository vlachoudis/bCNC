# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Minimal Gerber (RS-274X) reader, enough for the layers KiCad writes.
#
# Reads the copper (flashed pads, drawn tracks, regions) into shapely
# geometry and the drawn lines and arcs of an outline layer (Edge.Cuts),
# chained into contours with the arcs kept as arcs. Supported:
# apertures C, R, O, P and aperture macros (primitives 1, 4, 5, 20, 21),
# D01/D02/D03, G01/G02/G03 (multi quadrant), G36/G37 regions, LPD/LPC.
# Not supported: step and repeat (%SR), block apertures (%AB), mirroring
# and rotating of apertures (%LM, %LR, %LS).
#
# All lengths are returned in mm.

import math
import re
from typing import NamedTuple

try:
    import numpy
    import shapely
    from shapely import affinity
    from shapely.geometry import (
        LineString, MultiLineString, MultiPoint, Point, Polygon, box)
    from shapely.ops import unary_union
except ImportError:  # optional dependency, see available()
    affinity = None

ARC_SEG = 0.05  # mm, maximum chord length when approximating arcs

# File extensions: generic and the Protel ones KiCad uses (top/bottom
# copper, board outline)
EXTENSIONS = (".gbr", ".ger", ".gtl", ".gbl", ".gm1", ".gko")

COORDPAT = re.compile(
    r"(?:G0?([123]))?(?:X([+-]?\d+))?(?:Y([+-]?\d+))?"
    r"(?:I([+-]?\d+))?(?:J([+-]?\d+))?(?:D0?([123]))?")
APERTUREPAT = re.compile(r"ADD(\d+)([A-Za-z_.$][\w.$\-]*),?(.*)")


# -----------------------------------------------------------------------------
def available():
    """True if shapely, needed to read Gerber files, is installed"""
    return affinity is not None


# -----------------------------------------------------------------------------
def arcPoints(start, end, center, cw):
    """Points of an arc from start to end around center, without start"""
    r = math.dist(center, start)
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    a1 = math.atan2(end[1] - center[1], end[0] - center[0])
    if cw:
        while a1 >= a0 - 1e-12:
            a1 -= 2.0 * math.pi
    else:
        while a1 <= a0 + 1e-12:
            a1 += 2.0 * math.pi
    n = max(2, int(abs(a1 - a0) * r / ARC_SEG))
    pts = [(center[0] + r * math.cos(a0 + (a1 - a0) * i / n),
            center[1] + r * math.sin(a0 + (a1 - a0) * i / n))
           for i in range(1, n)]
    pts.append(end)
    return pts


# -----------------------------------------------------------------------------
class Draw(NamedTuple):
    """A drawn line, or an arc when center is given (a full circle when
    start == end)"""
    start: tuple
    end: tuple
    center: tuple = None
    cw: bool = False

    def reversed(self):
        return Draw(self.end, self.start, self.center, not self.cw)

    def points(self):
        """Points to the end, arcs approximated by chords"""
        if self.center is None:
            return [self.end]
        return arcPoints(self.start, self.end, self.center, self.cw)


class Contour(NamedTuple):
    draws: list  # joined end to start
    closed: bool
    hole: bool  # closed, inside an odd number of others: a board cutout


# -----------------------------------------------------------------------------
def _eval(expr, args):
    """Evaluate an aperture macro expression with $n variables"""
    expr = re.sub(r"\$(\d+)", lambda m: repr(args.get(int(m.group(1)), 0.0)),
                  expr.replace(" ", ""))
    expr = expr.replace("x", "*").replace("X", "*")
    if not re.fullmatch(r"[\d.+\-*/()e]*", expr):
        raise ValueError(f"Invalid aperture macro expression: {expr}")
    return float(eval(expr, {"__builtins__": {}}))


# -----------------------------------------------------------------------------
def macroShape(body, params):
    """Shape of an aperture macro with the given parameters"""
    args = {i + 1: p for i, p in enumerate(params)}
    shape = Polygon()
    for prim in body:
        if not prim or prim[0] == "0":
            continue  # comment
        if prim[0] == "$":  # variable definition: $n=expression
            n, expr = prim[1:].split("=", 1)
            args[int(n)] = _eval(expr, args)
            continue
        v = [_eval(x, args) for x in prim.split(",")]
        code = int(v[0])
        if code == 1:  # circle: exposure, diameter, x, y [, rotation]
            s = Point(v[3], v[4]).buffer(v[2] / 2.0)
            rot = v[5] if len(v) > 5 else 0.0
        elif code == 4:  # outline: exposure, n, x0, y0, ... xn, yn, rotation
            n = int(v[2])
            s = Polygon([(v[3 + 2 * i], v[4 + 2 * i])
                         for i in range(n + 1)]).buffer(0)
            rot = v[5 + 2 * n]
        elif code == 5:  # polygon: exposure, vertices, x, y, diameter, rot.
            s = _regular(int(v[2]), v[5] / 2.0, v[6]).buffer(0)
            s = affinity.translate(s, v[3], v[4])
            rot = 0.0
        elif code == 20:  # vector line: exposure, width, x1,y1, x2,y2, rot.
            s = LineString([(v[3], v[4]), (v[5], v[6])]).buffer(
                v[2] / 2.0, cap_style="flat")
            rot = v[7]
        elif code == 21:  # center line: exposure, width, height, x, y, rot.
            s = box(v[4] - v[2] / 2.0, v[5] - v[3] / 2.0,
                    v[4] + v[2] / 2.0, v[5] + v[3] / 2.0)
            rot = v[6]
        else:
            raise ValueError(f"Unsupported aperture macro primitive {code}")
        if rot:
            s = affinity.rotate(s, rot, origin=(0, 0))
        shape = shape.union(s) if v[1] else shape.difference(s)
    return shape


# -----------------------------------------------------------------------------
def _regular(n, r, rot):
    """Regular polygon with n vertices and outer radius r"""
    return Polygon([(r * math.cos(math.radians(rot) + 2 * math.pi * i / n),
                     r * math.sin(math.radians(rot) + 2 * math.pi * i / n))
                    for i in range(n)])


# =============================================================================
class Gerber:
    def __init__(self, filename=None):
        self.function = ""  # X2 file function, e.g. "Copper,L1,Top"
        self.shapes = []  # (dark, geometry) of the image in file order
        self.draws = []  # Draw of each line and arc drawn (outline layers)
        if filename is not None:
            self.read(filename)

    # ----------------------------------------------------------------------
    def read(self, filename):
        with open(filename) as f:
            text = f.read()
        self.parse(text)

    # ----------------------------------------------------------------------
    def parse(self, text):
        raw = re.sub(r"\s", "", text).split("*")
        decimals = 6
        scale = 1.0  # file units to mm
        macros = {}
        apertures = {}
        aperture = None
        x = y = 0.0
        interpolation = "1"
        dark = True
        region = None  # list of contours while in G36 region mode
        contour = []

        def coord(value):
            return int(value) / 10.0 ** decimals * scale

        i = 0
        while i < len(raw):
            word = raw[i].lstrip("%")
            i += 1
            if not word or word.startswith(("G04", "TA", "TO", "TD")):
                continue
            if word.startswith("TF"):
                if word.startswith("TF.FileFunction,"):
                    self.function = word.split(",", 1)[1]
                continue
            if word.startswith("FS"):
                decimals = int(re.search(r"X\d(\d)", word).group(1))
                continue
            if word.startswith("MO"):
                scale = 25.4 if word == "MOIN" else 1.0
                continue
            if word.startswith("AM"):
                body = []
                while i < len(raw) and not raw[i].startswith("%"):
                    body.append(raw[i])
                    i += 1
                macros[word[2:]] = body
                continue
            m = APERTUREPAT.fullmatch(word)
            if m:
                params = [float(p) for p in m.group(3).split("X") if p]
                apertures[int(m.group(1))] = self._aperture(
                    m.group(2), params, scale, macros)
                continue
            if word.startswith("LP"):
                dark = word == "LPD"
                continue
            if word == "G36":
                region, contour = [], []
                continue
            if word == "G37":
                if len(contour) > 2:
                    region.append(contour)
                for c in region:
                    self.shapes.append((dark, Polygon(c).buffer(0)))
                region = None
                continue
            if word.startswith(("G75", "G74", "G70", "G71", "G90", "G91",
                                "M0", "IP", "OF", "SF", "IN", "LN")):
                continue
            m = re.fullmatch(r"(?:G54)?D(\d+)", word)
            if m and int(m.group(1)) >= 10:  # select aperture
                aperture = int(m.group(1))
                continue
            m = COORDPAT.fullmatch(word)
            if not m or not word:
                raise ValueError(f"Unsupported Gerber command: {word}")
            g, sx, sy, si, sj, d = m.groups()
            if g:
                interpolation = g
            nx = coord(sx) if sx else x
            ny = coord(sy) if sy else y
            if d == "1" or (d is None and (sx or sy)):
                center = None
                if interpolation != "1":
                    center = (x + coord(si or "0"), y + coord(sj or "0"))
                draw = Draw((x, y), (nx, ny), center, interpolation == "2")
                pts = draw.points()
                if region is not None:
                    if not contour:
                        contour = [(x, y)]
                    contour.extend(pts)
                else:
                    self.draws.append(draw)
                    width = apertures[aperture].bounds[2]  # round aperture
                    line = LineString([(x, y)] + pts)
                    self.shapes.append((dark, line.buffer(width)))
            elif d == "2":
                if region is not None:
                    if len(contour) > 2:
                        region.append(contour)
                    contour = []
            elif d == "3":
                self.shapes.append(
                    (dark, affinity.translate(apertures[aperture], nx, ny)))
            x, y = nx, ny

    # ----------------------------------------------------------------------
    @staticmethod
    def _aperture(kind, params, scale, macros):
        if kind == "C":
            return Point(0, 0).buffer(params[0] * scale / 2.0)
        if kind == "R":
            w, h = params[0] * scale / 2.0, params[1] * scale / 2.0
            return box(-w, -h, w, h)
        if kind == "O":
            w, h = params[0] * scale, params[1] * scale
            r = min(w, h) / 2.0
            return LineString([(-(w / 2.0 - r), -(h / 2.0 - r)),
                               (w / 2.0 - r, h / 2.0 - r)]).buffer(r)
        if kind == "P":  # diameter, vertices [, rotation]
            rot = params[2] if len(params) > 2 else 0.0
            return _regular(int(params[1]), params[0] * scale / 2.0, rot)
        if kind in macros:
            shape = macroShape(macros[kind], params)
            return affinity.scale(shape, scale, scale, origin=(0, 0))
        raise ValueError(f"Unknown aperture {kind}")

    # ----------------------------------------------------------------------
    def isOutline(self):
        """Board outline layer (Edge.Cuts), its lines are the shape"""
        if self.function:
            return self.function.startswith("Profile")
        return bool(self.draws) and len(self.draws) == len(self.shapes)

    # ----------------------------------------------------------------------
    def image(self):
        """Dark and clear shapes combined in file order"""
        result = Polygon()
        batch = []
        batchDark = True
        for dark, shape in self.shapes + [(None, None)]:
            if dark != batchDark and batch:
                union = unary_union(batch)
                if batchDark:
                    result = result.union(union)
                else:
                    result = result.difference(union)
                batch = []
            batchDark = dark
            if shape is not None:
                batch.append(shape)
        return result

    # ----------------------------------------------------------------------
    def contours(self, tol=1e-6):
        """The drawn lines and arcs joined into Contours, whatever order
        and direction they were drawn in"""
        def near(a, b):
            return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol

        chains = []
        todo = [d for d in self.draws if d.start != d.end or d.center]
        while todo:
            chain = [todo.pop(0)]
            while not near(chain[0].start, chain[-1].end):
                for k, draw in enumerate(todo):
                    if near(draw.start, chain[-1].end):
                        chain.append(todo.pop(k))
                    elif near(draw.end, chain[-1].end):
                        chain.append(todo.pop(k).reversed())
                    elif near(draw.end, chain[0].start):
                        chain.insert(0, todo.pop(k))
                    elif near(draw.start, chain[0].start):
                        chain.insert(0, todo.pop(k).reversed())
                    else:
                        continue
                    break
                else:
                    break  # nothing joins, an open contour
            chains.append(chain)

        def polygon(chain):  # arcs as chords, to tell what is inside what
            points = [chain[0].start]
            for draw in chain:
                points += draw.points()
            return Polygon(points).buffer(0)

        areas = {i: polygon(chain) for i, chain in enumerate(chains)
                 if near(chain[0].start, chain[-1].end)}

        def hole(i):  # inside an odd number of the other closed contours
            return sum(area.contains(areas[i])
                       for j, area in areas.items() if j != i) % 2 == 1

        return [Contour(chain, i in areas, i in areas and hole(i))
                for i, chain in enumerate(chains)]


# -----------------------------------------------------------------------------
def polygons(geometry):
    """List of polygons of a geometry"""
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [g for g in getattr(geometry, "geoms", []) if
            g.geom_type == "Polygon"]


# -----------------------------------------------------------------------------
def voronoi(geometry, margin, step=0.05, grid=1e-4):
    """Voronoi isolation of the polygons of a geometry: the lines halfway
    between each two neighbouring polygons and around them all, halfway
    to a box margin away from their bounds. Each polygon gets the area
    closer to it than to any other polygon (pcb2gcode/FlatCAM style).

    The polygon outlines are sampled every step (snapped to grid, which
    keeps nearly collinear samples from making sliver triangles) and each
    Delaunay edge joining samples of two different polygons gives the
    Voronoi edge between the circumcenters of its two triangles.
    Returns a list of LineStrings."""
    shapes = polygons(geometry)
    if not shapes:
        return []
    x0, y0, x1, y1 = geometry.bounds
    frame = box(x0 - margin, y0 - margin, x1 + margin, y1 + margin)
    owner = {}
    for i, shape in [*enumerate(shapes), (-1, frame)]:
        for ring in [shape.exterior, *shape.interiors]:
            for x, y in shapely.segmentize(ring, step).coords[:-1]:
                owner.setdefault((round(x / grid) * grid,
                                  round(y / grid) * grid), i)
    points = numpy.array(list(owner), dtype=float)
    owners = numpy.fromiter(owner.values(), dtype=int, count=len(owner))

    triangles = shapely.get_coordinates(shapely.delaunay_triangles(
        MultiPoint(points)).geoms).reshape(-1, 4, 2)[:, :3]
    # triangle corners back to sample indices, exact as the samples
    keys = points[:, 0] + 1j * points[:, 1]
    order = numpy.argsort(keys)
    corners = triangles[..., 0] + 1j * triangles[..., 1]
    corners = order[numpy.searchsorted(keys[order], corners)]

    a, b, c = (triangles[:, k] for k in range(3))
    d = 2.0 * (a[:, 0] * (b[:, 1] - c[:, 1]) + b[:, 0] * (c[:, 1] - a[:, 1])
               + c[:, 0] * (a[:, 1] - b[:, 1]))
    a2, b2, c2 = ((p * p).sum(axis=1) for p in (a, b, c))
    with numpy.errstate(divide="ignore", invalid="ignore"):
        centers = numpy.stack([
            a2 * (b[:, 1] - c[:, 1]) + b2 * (c[:, 1] - a[:, 1])
            + c2 * (a[:, 1] - b[:, 1]),
            a2 * (c[:, 0] - b[:, 0]) + b2 * (a[:, 0] - c[:, 0])
            + c2 * (b[:, 0] - a[:, 0])], axis=1) / d[:, None]

    # the triangle edges joining two polygons, by their sample pair
    edges = numpy.concatenate([corners[:, [0, 1]], corners[:, [1, 2]],
                               corners[:, [2, 0]]])
    triangle = numpy.tile(numpy.arange(len(corners)), 3)
    mixed = owners[edges[:, 0]] != owners[edges[:, 1]]
    edges, triangle = numpy.sort(edges[mixed], axis=1), triangle[mixed]
    order = numpy.lexsort((edges[:, 1], edges[:, 0]))
    edges, triangle = edges[order], triangle[order]
    pair = numpy.flatnonzero((edges[1:] == edges[:-1]).all(axis=1))
    segments = numpy.stack([centers[triangle[pair]],
                            centers[triangle[pair + 1]]], axis=1)
    segments = segments[numpy.isfinite(segments).all(axis=(1, 2))
                        & (segments[:, 0] != segments[:, 1]).any(axis=1)]
    if not len(segments):
        return []
    lines = shapely.line_merge(MultiLineString(list(segments)))
    return list(getattr(lines, "geoms", [lines]))


def clearance(lines, geometry):
    """Shortest distance from LineStrings to a geometry, half the widest
    tool that cuts along them without touching it"""
    if not lines or geometry.is_empty:
        return math.inf
    return MultiLineString(lines).distance(geometry)
