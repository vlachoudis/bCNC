# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Adaptive 2D pocket clearing: a morphed spiral
# Based on the UX of the Offset plugin (endmilloffset.py)
#
# One smooth spiral from the center of the pocket, morphing into its
# outline, with the revolutions at most a stepover apart (see Clearing).
# Islands get their own spirals. Exact geometry (pocket, islands, finishing
# pass) is done with shapely, the field with numpy/OpenCV.

import math

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import Path, Segment
from ToolsPage import Plugin

__author__ = "bCNC"
__name__ = _("Adaptive")
__version__ = "0.1"

GRID = 16  # raster cells per tool diameter
PERCENTILE = 15  # of the ring points where the revolutions may be further
#                  apart than the stepover (sharp turns of the rings)


# =============================================================================
def adaptive(selectedblocks, engagement, climb, finish, ignoreIslands,
             linking, diameter, gcode, app):
    warnings = []
    results = []
    allblocks = gcode.blocks

    def polygons(bid):
        polys = []
        for path in gcode.toPath(bid):
            if not path.isClosed():
                m = _("Path: '{}' is OPEN").format(path.name)
                if m not in warnings:
                    warnings.append(m)
            poly = _toPolygon(path, diameter / 20.0)
            if poly is not None:
                polys.append(poly)
        return polys

    regarded = {
        "Regard all islands except tabs": range(len(allblocks)),
        "Regard only selected islands": selectedblocks,
    }.get(ignoreIslands, [])
    islands = unary_union([
        poly for bid in regarded
        if allblocks[bid].operationTest("island")
        and not allblocks[bid].operationTest("tab")
        for poly in polygons(bid)])

    for bid in reversed(selectedblocks):
        block = allblocks[bid]
        if (block.name() in ("Header", "Footer")
                or block.operationTest("island")):
            continue
        # even-odd rule: outlines inside of others are holes
        region = None
        for poly in polygons(bid):
            region = poly if region is None \
                else region.symmetric_difference(poly)
        if region is None:
            continue
        region = region.difference(islands)
        status = _("Adaptive clearing") + f" - {block.name()}"
        app.setStatus(status, True)
        clearing = Clearing(region, diameter, engagement, climb, linking)
        paths = clearing.run(block.name(), lambda done, status=status: app.setStatus(
            f"{status} {done:.0%}", True))
        if finish:
            paths.extend(clearing.finishing(block.name()))
        if not paths:
            warnings.append(
                _("Block '{}': the tool doesn't fit").format(block.name()))
            continue
        results.append((bid, paths))

    undoinfo, selectedblocks[:] = gcode.addPathsUndo(results)
    gcode.addUndo(undoinfo)
    return "\n".join(warnings)


# Closed bCNC path to a valid shapely polygon (arcs linearized)
def _toPolygon(path, maxseg):
    points = [(seg.A[0], seg.A[1]) for seg in path.linearize(maxseg)]
    if len(points) < 3:
        return None
    poly = unary_union(_polygons(shapely.make_valid(Polygon(points))))
    return None if poly.is_empty else poly


# The polygons of a geometry (make_valid may return a collection of
# multipolygons and lines)
def _polygons(geom):
    if geom.geom_type == "Polygon":
        return [] if geom.is_empty else [geom]
    return [p for g in getattr(geom, "geoms", []) for p in _polygons(g)]


# =============================================================================
# Clearing of one region by a morphed spiral
#
# A "time" field u on a raster of the area the tool center may reach: 0 in
# its center (the largest inscribed circle), 1 on its boundary,
#   u = d_center / (d_center + d_wall)
# d_center the geodesic distance from the center (around the islands),
# d_wall the distance to the boundary (smoothed far from it). Rings of u
# are morphs of a circle around the center into the boundary. The levels of
# the rings are as far apart as the stepover allows, and each revolution
# of the spiral goes from one ring to the next one (its points slid along
# the field down to the level for their position along the revolution).
# Where a ring closes around an island it splits: the new loop around the
# island is cut as a spiral of its own, onto the island.
# =============================================================================
class Clearing:
    def __init__(self, region, diameter, engagement, climb, linking):
        self.region = region
        self.climb = climb
        self.linking = linking
        self.D = diameter
        self.r = diameter / 2.0
        self.delta = min(max(engagement, 0.01), 1.0) * diameter  # stepover
        self.leave = 0.03 * diameter  # left for the finishing pass

    # ------------------------------------------------------------------
    # Roughing: list of bCNC paths
    # ------------------------------------------------------------------
    def run(self, name, progress=None):
        allowed = self.region.buffer(-(self.r + self.leave))
        polys = [p for p in getattr(allowed, "geoms", [allowed])
                 if not p.is_empty and p.geom_type == "Polygon"]
        paths = []
        for i, poly in enumerate(polys):
            if progress is not None:
                progress(i / len(polys))
            for line in self._pocket(poly):
                line = LineString(self.snap(poly, line)) \
                    .simplify(0.005 * self.D)
                coords = list(line.coords)
                path = Path(name)
                for a, b in zip(coords, coords[1:]):
                    path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
                if path:
                    paths.append(path)
        return paths

    # points of the polyline outside of poly (by the inaccuracy of the
    # raster) moved onto its boundary
    def snap(self, poly, line):
        p = numpy.array(line, float)
        out = ~shapely.contains_xy(poly, p[:, 0], p[:, 1])
        if out.any():
            # the nearest points of the boundary
            near = shapely.shortest_line(poly.boundary,
                                         shapely.points(p[out]))
            p[out] = shapely.get_coordinates(near)[::2]
        return p

    # ------------------------------------------------------------------
    def _grid(self, poly):
        minx, miny, maxx, maxy = poly.bounds
        h = max(self.D / GRID, max(maxx - minx, maxy - miny) / 800.0)
        m = self.r + 3 * h  # room for the area swept by the tool
        self.h = h
        self.x0, self.y0 = minx - m, miny - m
        W = int(math.ceil((maxx - minx + 2 * m) / h)) + 1
        H = int(math.ceil((maxy - miny + 2 * m) / h)) + 1
        mask = numpy.zeros((H, W), numpy.uint8)
        rings = [numpy.round(self.topx(numpy.array(ring.coords)) * 16)
                 .astype(numpy.int32)
                 for ring in [poly.exterior] + list(poly.interiors)]
        cv2.fillPoly(mask, rings, 1, cv2.LINE_8, 4)
        return mask

    # world <-> raster coordinates (x = column, y = row)
    def topx(self, xy):
        xy = numpy.asarray(xy, float)
        return numpy.stack(((xy[..., 0] - self.x0) / self.h,
                            (xy[..., 1] - self.y0) / self.h), -1)

    def toworld(self, p):
        p = numpy.asarray(p, float)
        return numpy.stack((p[..., 0] * self.h + self.x0,
                            p[..., 1] * self.h + self.y0), -1)

    # bilinear values of img at the points p (n x 2, raster)
    def sample(self, img, p):
        p = numpy.asarray(p, numpy.float32).reshape(-1, 1, 2)
        return cv2.remap(img, p[..., 0], p[..., 1], cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE).ravel()

    # ------------------------------------------------------------------
    # Geodesic distance (raster cells) in mask from src, computed on a
    # coarse grid (16 neighbours: close to the euclidean distance)
    # ------------------------------------------------------------------
    def geodesic(self, mask, src):
        H, W = mask.shape
        k = max(1, int(math.ceil(max(H, W) / 160.0)))
        cw, ch = int(math.ceil(W / k)), int(math.ceil(H / k))
        cm = cv2.resize(mask.astype(numpy.float32), (cw, ch),
                        interpolation=cv2.INTER_AREA) > 0
        big = 1e9
        d = numpy.full((ch, cw), big, numpy.float32)
        sy, sx = min(int(src[1] / k), ch - 1), min(int(src[0] / k), cw - 1)
        cm[sy, sx] = True
        d[sy, sx] = 0.0
        steps = [(dy, dx, math.hypot(dy, dx))
                 for dy in range(-2, 3) for dx in range(-2, 3)
                 if (dy or dx) and math.gcd(abs(dy), abs(dx)) == 1]
        pad = numpy.full((ch + 4, cw + 4), big, numpy.float32)
        for _it in range(4 * (ch + cw)):
            pad[2:-2, 2:-2] = d
            n = d.copy()
            for dy, dx, c in steps:
                numpy.minimum(
                    n, pad[2 + dy:2 + dy + ch, 2 + dx:2 + dx + cw] + c, out=n)
            n[~cm] = big
            if numpy.array_equal(n, d):
                break
            d = n
        reached = d < big / 2
        d[~reached] = d[reached].max() if reached.any() else 0.0
        return cv2.resize(d, (W, H), interpolation=cv2.INTER_LINEAR) * k

    # ------------------------------------------------------------------
    # The spirals of one connected area: list of polylines (world)
    # ------------------------------------------------------------------
    def _pocket(self, poly):
        mask = self._grid(poly)
        h = self.h
        dt = cv2.distanceTransform(mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        dwall = numpy.maximum(dt - 0.5, 0.0) * h  # mm
        # center: the largest inscribed circle
        sy, sx = numpy.unravel_index(numpy.argmax(dwall), dwall.shape)
        S = numpy.array([sx, sy], float)
        room = dwall[sy, sx]
        # wall distance smoothed far from the walls, exact near them
        blur = cv2.GaussianBlur(dwall, (0, 0), 0.6 * self.r / h)
        w = numpy.clip(dwall / (1.5 * self.r), 0.0, 1.0)
        dw = (1 - w) * dwall + w * numpy.minimum(blur, dwall)
        dsrc = self.geodesic(mask, S) * h
        u = dsrc / numpy.maximum(dsrc + dw, 1e-9)
        u[mask == 0] = 1.0
        u = cv2.GaussianBlur(u.astype(numpy.float32), (0, 0), 1.0)
        u[mask == 0] = 1.0
        gy, gx = numpy.gradient(u)  # per raster cell
        self.u = u
        self.gx = gx.astype(numpy.float32)
        self.gy = gy.astype(numpy.float32)
        self.mask = mask
        self.dwall = dwall
        self.cleared = numpy.zeros_like(mask)  # area swept by the tool

        # the first level: inside of the hole of the helix in the center
        hr = max(0.0, min(0.4 * self.D, room - 0.05))
        a = numpy.linspace(0, 2 * math.pi, 64)
        rc = min(max(hr / h, 3.0), room / h - 0.5)  # loops of 3+ cells
        circ = S + rc * numpy.stack((numpy.cos(a), numpy.sin(a)), 1)
        c = float(self.sample(u, circ).min()) if rc > 0 else 0.0
        # the exact boundary for the last level
        exact = []
        opoly = shapely.geometry.polygon.orient(poly, 1.0)
        for k, ring in enumerate([opoly.exterior] + list(opoly.interiors)):
            pts = self.topx(numpy.array(ring.coords)[:-1])
            if not self.climb:
                pts = pts[::-1]
            exact.append((pts, k == 0, None if k == 0 else 0))

        # Families of loops, each one cut as one spiral. The loops of
        # u <= level grow with the level: an outer loop continues as the
        # loop around it on the next level, a loop around an island as the
        # loop inside of it. A new outer loop (u has more minima: an open
        # area behind a narrow passage) starts a family with its own entry,
        # loops merging start a family cut after all of them, a loop around
        # an island splitting or appearing starts a family cut after the
        # one it came from.
        families = []
        active = []
        loops = self.contours(c)
        while not loops and c < 1.0:  # u lowest off S (blur, coarse geodesic)
            c = min(1.0, c + 0.2 * self.delta / h * max(
                self.gradients([circ]), 1e-4))
            loops = self.contours(c) if c < 0.999 else exact
        for _k in range(100000):
            active = self.track(families, active, loops, c, S)
            if c >= 1.0 or not active:
                break
            # the next level: the rings at most a stepover apart
            g = self.gradients([f["rings"][-1][1] for f in active])
            c = min(1.0, c + 0.95 * self.delta / h * max(g, 1e-4))
            loops = None if c > 0.999 else self.contours(c)
            if not loops:
                c, loops = 1.0, exact
        if not families:
            return []

        # the families one after the other (after the ones they came from),
        # the nearest first
        out = []
        cur = []  # polyline being built (the tool stays down)
        done = set()
        todo = list(families)
        while todo:
            pos = numpy.array(cur[-1]) if cur else None
            ready = [f for f in todo
                     if all(id(p) in done for p in f["parents"])]
            if not ready:  # should not happen
                ready = todo
            if pos is None:
                f = ready[0]
            else:
                f = min(ready, key=lambda f: numpy.hypot(
                    *(self.toworld(f["rings"][0][1]) - pos).T).min())
            todo = [g for g in todo if g is not f]
            done.add(id(f))
            if not f["parents"]:
                # entry: a helix circle, in the center of the loop
                if cur:
                    out.append(cur)
                E = f["entry"]
                hr = max(0.0, min(0.4 * self.D,
                                  float(self.sample(dwall, [E])[0]) - 0.05))
                C = self.toworld(E)
                if hr > 0.05:
                    a = numpy.linspace(0, 2 * math.pi, 48)
                    sgn = 1 if self.climb else -1
                    cur = list(zip(C[0] + hr * numpy.cos(sgn * a),
                                   C[1] + hr * numpy.sin(sgn * a)))
                else:
                    cur = [tuple(C)]
                pts = self.spiralOf(f, cur[-1], True)
            else:
                pts = self.spiralOf(f, cur[-1], False)
                if not self.linkOk(pos, pts[0]):
                    out.append(cur)
                    cur = []
            start = len(cur)
            cur.extend(map(tuple, pts))
            self.sweep(cur[max(0, start - 50):])
        out.append(cur)
        clean = []
        for line in out:
            p = numpy.array(line)
            keep = numpy.concatenate(
                ([True], numpy.hypot(*numpy.diff(p, axis=0).T) > 1e-4))
            if keep.sum() > 1:
                clean.append(list(map(tuple, p[keep])))
        return clean

    # mean distance (raster) of the points of loop a from loop b
    def ringDistance(self, a, b):
        idx = numpy.linspace(0, len(a) - 1, min(len(a), 40)).astype(int)
        return float(shapely.distance(shapely.points(a[idx]),
                                      LinearRing(b)).mean())

    # the spiral of a family of loops (world)
    def spiralOf(self, f, last, entry):
        rings = f["rings"]
        res = []
        if not entry:
            # a full turn on its first loop, from the point next to the tool
            p0 = self.rotateTo(rings[0][1], self.topx(numpy.array(last)))
            res.append(numpy.vstack((p0, p0[:1])))
            last = self.toworld(p0[0])
        for (a, _ra), (b, rb) in zip(rings, rings[1:]):
            rev = self.revolution(rb, a, b, last)
            res.append(rev)
            last = self.toworld(rev[-1])
        # a full turn on the last loop
        pl = self.rotateTo(rings[-1][1], self.topx(numpy.array(last)))
        res.append(numpy.vstack((pl, pl[:1])))
        return self.toworld(numpy.vstack(res))

    # ------------------------------------------------------------------
    # Next level of the families: the loops (from contours) of level c.
    # Returns the active families.
    # ------------------------------------------------------------------
    def track(self, families, active, loops, c, S):
        polys = [Polygon(pts).buffer(1.0) for pts, _o, _p in loops]
        fam = {}  # loop index -> family continued or started by it
        # outer loops: the old ones they contain
        olds = [f for f in active if f["outer"]]
        into = {}
        for f in olds:
            fr = [self.inside(f["rings"][-1][1], polys[j]) if loops[j][1]
                  else 0.0 for j in range(len(loops))]
            if fr and max(fr) > 0.5:
                into.setdefault(int(numpy.argmax(fr)), []).append(f)
        taken = {id(g) for v in into.values() for g in v}
        left = [f for f in olds if id(f) not in taken]
        for j, (pts, outer, _p) in enumerate(loops):
            if not outer:
                continue
            m = into.get(j, [])
            if not m and left:  # lost by the inaccuracy of the loops
                d = [self.ringDistance(pts, f["rings"][-1][1]) for f in left]
                k = int(numpy.argmin(d))
                if d[k] <= 4.0 * self.delta / self.h + 3.0:
                    m = [left.pop(k)]
            if len(m) == 1:
                m[0]["rings"].append((c, pts))
                fam[j] = m[0]
                continue
            f = {"rings": [(c, pts)], "outer": True, "parents": m}
            if not m:  # a new minimum of the field
                P = Polygon(pts)
                f["entry"] = S if P.contains(shapely.Point(S)) \
                    else numpy.array(P.representative_point().coords[0])
            families.append(f)
            fam[j] = f
        # loops around islands: the old one around them
        olds = [f for f in active if not f["outer"]]
        groups = {}
        for j, (pts, outer, par) in enumerate(loops):
            if outer:
                continue
            fr = [self.inside(pts, Polygon(f["rings"][-1][1]).buffer(1.0))
                  for f in olds]
            if fr and max(fr) > 0.5:
                groups.setdefault(int(numpy.argmax(fr)), []).append(j)
            elif par in fam:  # a loop closed around an island
                f = {"rings": [(c, pts)], "outer": False,
                     "parents": [fam[par]]}
                families.append(f)
                fam[j] = f
        for k, lst in groups.items():
            f = olds[k]
            cont = max(lst, key=lambda j: len(loops[j][0]))
            f["rings"].append((c, loops[cont][0]))
            fam[cont] = f
            for j in lst:
                if j != cont:  # split: around two islands now
                    child = {"rings": [(c, loops[j][0])], "outer": False,
                             "parents": [f]}
                    families.append(child)
                    fam[j] = child
        return list({id(f): f for f in fam.values()}.values())

    # fraction of the points of the loop pts inside of the polygon P
    def inside(self, pts, P):
        idx = numpy.linspace(0, len(pts) - 1, min(len(pts), 40)).astype(int)
        return float(shapely.contains_xy(P, pts[idx, 0], pts[idx, 1]).mean())

    # mark the area swept by the tool along the polyline (world)
    def sweep(self, line):
        if len(line) < 2:
            return
        p = numpy.round(self.topx(numpy.array(line)) * 16).astype(numpy.int32)
        cv2.polylines(self.cleared, [p], False, 1,
                      max(1, int(self.D / self.h) - 1), cv2.LINE_8, 4)

    # a move between two spirals through the cleared area
    def linkOk(self, A, B):
        if not self.linking or numpy.hypot(*(B - A)) > 3 * self.D:
            return False
        dt = cv2.distanceTransform(self.cleared, cv2.DIST_L2, 3)
        seg = self.topx(numpy.linspace(A, B, 30))
        return bool((self.sample(dt, seg) >= self.r / self.h - 1.5).all())

    # ------------------------------------------------------------------
    # The loops of u == c (raster): [(points, outer loop, index of the
    # outer loop around a loop around an island)], oriented with the
    # material on the right for climb milling (outer loops CCW, loops
    # around islands CW)
    # ------------------------------------------------------------------
    def contours(self, c):
        m = ((self.u <= c) & (self.mask > 0)).astype(numpy.uint8)
        cs, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        loops = []
        index = {}
        for i, cnt in enumerate(cs):
            p = cnt[:, 0, :].astype(float)
            if len(p) < 8:
                continue
            p = self.project(p, c)
            # repair small self intersections from the projection
            parts = _polygons(shapely.make_valid(Polygon(p)))
            if not parts:
                continue
            poly = max(parts, key=lambda g: g.area)
            ring = LinearRing(poly.exterior.simplify(0.3).coords)
            if ring.length < 4:
                continue
            outer = hier[0][i][3] < 0
            pts = numpy.array(ring.coords)[:-1]
            if ring.is_ccw != (outer if self.climb else not outer):
                pts = pts[::-1]
            index[i] = len(loops)
            loops.append((pts, outer, None if outer else hier[0][i][3]))
        # outer loops by their index in loops (or None if dropped)
        return [(p, o, None if o else index.get(par))
                for p, o, par in loops]

    # move the points p (raster) along the field to the levels t
    def project(self, p, t, iters=4):
        p = p.copy()
        t = numpy.broadcast_to(numpy.asarray(t, float), (len(p),))
        for _ in range(iters):
            f = self.sample(self.u, p) - t
            gx = self.sample(self.gx, p)
            gy = self.sample(self.gy, p)
            g2 = numpy.maximum(gx * gx + gy * gy, 1e-12)
            dx = -f * gx / g2
            dy = -f * gy / g2
            s = numpy.minimum(1.0, 2.0 / numpy.maximum(numpy.hypot(dx, dy),
                                                       1e-12))
            p[:, 0] += dx * s
            p[:, 1] += dy * s
        return p

    # the gradient of the field along the loops, a low percentile
    def gradients(self, loops):
        g = numpy.concatenate([
            numpy.hypot(self.sample(self.gx, p), self.sample(self.gy, p))
            for p in loops])
        return float(numpy.percentile(g, PERCENTILE)) if len(g) else 1e-3

    # points every step along the closed polyline, with their position
    # along it (0..1)
    def resample(self, pts, step):
        closed = numpy.vstack((pts, pts[:1]))
        seg = numpy.hypot(*numpy.diff(closed, axis=0).T)
        L = numpy.concatenate(([0], numpy.cumsum(seg)))
        n = max(8, int(L[-1] / step))
        s = numpy.linspace(0, L[-1], n, endpoint=False)
        return (numpy.stack((numpy.interp(s, L, closed[:, 0]),
                             numpy.interp(s, L, closed[:, 1])), 1),
                s / L[-1])

    def rotateTo(self, pts, P):
        k = int(numpy.argmin(numpy.hypot(*(pts - P).T)))
        return numpy.roll(pts, -k, axis=0)

    # one revolution, from level a to level b, along the ring of level b
    def revolution(self, ring, a, b, last):
        pts = self.rotateTo(ring, self.topx(numpy.array(last)))
        pts, s = self.resample(pts, max(0.5, 0.25 * self.r / self.h))
        q = self.project(pts, a + s * (b - a), iters=6)
        return numpy.vstack((q, pts[:1]))

    # ------------------------------------------------------------------
    # Finishing pass along the walls, at the tool radius
    # ------------------------------------------------------------------
    def finishing(self, name):
        geom = self.region.buffer(-self.r, quad_segs=16)
        paths = []
        for poly in getattr(geom, "geoms", [geom]):
            if poly.is_empty or poly.geom_type != "Polygon":
                continue
            # exterior CCW, holes CW: the material on the right (climb)
            poly = shapely.geometry.polygon.orient(poly, 1.0)
            for ring in [poly.exterior] + list(poly.interiors):
                coords = list(ring.coords)
                if not self.climb:
                    coords.reverse()
                path = Path(name)
                for a, b in zip(coords, coords[1:]):
                    path.append(Segment(Segment.LINE, Vector(*a),
                                        Vector(*b)))
                if path:
                    paths.append(path)
        return paths


class Tool(Plugin):
    __doc__ = _("Adaptive pocket clearing with a smooth morphed spiral")

    def __init__(self, master):
        Plugin.__init__(self, master, "Adaptive")
        self.icon = "adaptive"
        self.group = "CAM"
        self.order = 90
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill")),
            (
                "Engagement",
                "float",
                10.0,
                _("Stepover (% of diameter)"),
                _("Largest distance between the revolutions of the spiral "
                  "in % of the tool diameter (in most places they are "
                  "closer). For aluminum on a light machine about 5-15 %."),
            ),
            (
                "CutDir",
                "bool",
                True,
                _("Climb milling"),
                _("Climb milling (material on the right of the tool with "
                  "M3), otherwise conventional."),
            ),
            (
                "Finish",
                "bool",
                True,
                _("Finishing pass"),
                _("Cut the walls at the end. Without it a little material "
                  "is left on the walls."),
            ),
            (
                "ignoreIslands",
                "Regard all islands except tabs,Ignore all islands,Regard only selected islands",
                "Regard all islands except tabs",
                _("Island behaviour"),
                _("Tabs are always ignored. You can select if all islands are "
                  "active, none, or only selected"),
            ),
            (
                "allowG1",
                "bool",
                True,
                _("Link segments"),
                _("Move between the spirals through the cleared area instead "
                  "of retracting, where possible"),
            ),
        ]
        self.help = """EXPERIMENTAL, NOT READY!!!!\n\nAdaptive pocket clearing with a morphed spiral: one smooth spiral from the center of the pocket, gradually changing its shape into the outline of the pocket, with a small stepover. The tool never slots and never changes its direction abruptly. That allows deep cuts with small stepover.

Selected closed shapes are pocketed (outlines inside of other ones are holes), islands are left standing: each island gets a spiral of its own, onto it. Each area starts with a helix circle in its center: use Cut with the ramp strategy to enter the material. The path is in 2D, the depth comes from Cut.

The stepover is the largest distance between the revolutions, in most places they are closer. Where the spiral turns sharply (in corners, where its parts coming around an island meet) the tool cuts more.
"""
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        # Slow to import, imported on the first use
        global cv2, shapely, LinearRing, LineString, Polygon, unary_union
        try:
            import cv2
            import shapely
            from shapely.geometry import LinearRing, LineString, Polygon
            from shapely.ops import unary_union
        except ImportError:
            messagebox.showerror(
                _("Adaptive"),
                _("The Adaptive plugin needs numpy, shapely and opencv"),
                parent=app)
            return
        if self["endmill"]:
            self.master["endmill"].makeCurrent(self["endmill"])
        endmill = app.tools["EndMill"]
        diameter = app.tools.fromMm(endmill["diameter"])
        if not diameter or diameter <= 0:
            messagebox.showerror(_("Adaptive"),
                                 _("The end mill has no diameter"),
                                 parent=app)
            return
        app.busy()
        selectedblocks = app.editor.getSelectedBlocks()
        msg = adaptive(
            selectedblocks,
            float(self["Engagement"] or 10.0) / 100.0,
            bool(self["CutDir"]),
            bool(self["Finish"]),
            self["ignoreIslands"],
            bool(self["allowG1"]),
            diameter,
            app.gcode,
            app,
        )
        if msg:
            messagebox.showwarning(_("Adaptive"), _("WARNING: {}").format(msg),
                                   parent=app)
        app.editor.fill()
        app.editor.selectBlocks(selectedblocks)
        app.draw()
        app.notBusy()
        app.setStatus(_("Adaptive clearing") + "..done")
