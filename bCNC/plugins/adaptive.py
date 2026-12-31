# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Adaptive 2D pocket clearing with constant tool engagement
# Based on the UX of the Offset plugin (endmilloffset.py)
#
# The tool is steered step by step in a map of the material, so that the part
# of its edge in the material stays the same (see Clearing). Exact geometry
# (pocket, islands, finishing pass) is done with shapely, the map with
# numpy/OpenCV. The Engagement plugin can check the result.

import heapq
import itertools
import math
from copy import copy

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import Path, Segment
from GCode import HELICAL_DONE, HELICAL_START
from ToolsPage import Plugin

__author__ = "bCNC"
__name__ = _("Adaptive")
__version__ = "0.8"

GRID = 64  # raster cells per tool diameter
MAX_CELLS = 16e6  # of the raster, coarser for large pockets
STEPS = 8  # steps of the tool per its radius
MAX_STEPOVER = 0.75  # of the diameter, there is nothing to steer by in a slot
LEAVE = 0.02, 0.25  # of the diameter for finishing: inaccuracy of the roughing,
#                     and too much of the pocket would be left to a full slot
CLEARED = 12  # of 255, less is no material but inaccuracy of the raster
CUTS = 2.0  # degrees of contact, less is inaccuracy of the raster
GROWN = 1.2  # cells, the raster of the area is larger by this than the area
CLEARED_START = HELICAL_START, HELICAL_DONE  # Cut goes straight down there
ALONG = 3  # steps of overlap of the passes along the walls
ROUNDING = 0.02  # of the diameter, how far from a corner the path may pass
RAISE = 1.25  # times the stepover, each time the tool is stuck at a place


# =============================================================================
def adaptive(selectedblocks, engagement, climb, leave, finish, overcut,
             ignoreIslands, linking, rapid, diameter, gcode, app):
    from medialaxis import region as area

    warnings = []
    results = []
    allblocks = gcode.blocks

    def toPath(bid):
        paths = gcode.toPath(bid)
        for path in paths:
            if not path.isClosed():
                m = _("Path: '{}' is OPEN").format(path.name)
                if m not in warnings:
                    warnings.append(m)
        return paths

    regarded = {
        "Regard all islands except tabs": range(len(allblocks)),
        "Regard only selected islands": selectedblocks,
    }.get(ignoreIslands, [])
    islands = shapely.union_all([
        area([path], diameter / 20.0) for bid in regarded
        if allblocks[bid].operationTest("island")
        and not allblocks[bid].operationTest("tab")
        for path in toPath(bid)])

    for bid in reversed(selectedblocks):
        block = allblocks[bid]
        if (block.name() in ("Header", "Footer")
                or block.operationTest("island")):
            continue
        region = area(toPath(bid), diameter / 20.0)
        if region.is_empty:
            continue
        region = region.difference(islands)
        status = _("Adaptive clearing") + f" - {block.name()}"
        app.setStatus(status, True)
        clearing = Clearing(region, diameter, engagement, climb, linking,
                            rapid, leave)

        def progress(done, status=status):
            app.setStatus(f"{status} {done:.0%}", True)
            return app.cancelled()

        paths = clearing.run(block.name(), progress)
        if paths is None:
            return None
        if finish:
            paths.extend(clearing.finishing(block.name(), overcut))
        if not paths:
            warnings.append(
                _("Block '{}': the tool doesn't fit").format(block.name()))
            continue
        results.append((bid, paths))

    undoinfo, selectedblocks[:] = gcode.addPathsUndo(results)
    gcode.addUndo(undoinfo)
    return "\n".join(warnings)


def _polygons(geom):
    return [poly for poly in shapely.get_parts(geom) if poly.area]


# =============================================================================
# Clearing of one region with constant engagement
#
# The tool moves in small steps in a raster of the material. For each step it
# reads how much of its edge would be in the material in several directions,
# and takes the one with the most of it within the limit, the material is on its
# right. That gives a spiral from the entry hole on. The tool slides along the
# walls. A pass ends when there is nothing to cut next to it, the next one
# starts where the nearest edge of the material leaves a wall.
#
# Conventional milling is climb milling of the mirrored region.
# =============================================================================
class Clearing:
    def __init__(self, region, diameter, engagement, climb, linking,
                 rapid=False, leave=0.03):
        self.region = region
        self.climb = climb
        self.linking = linking
        self.rapid = rapid  # returns between the passes by G0
        self.D = diameter
        self.r = diameter / 2.0
        self.delta = min(max(engagement, 0.01), MAX_STEPOVER) * diameter
        # left for the finishing pass
        self.leave = min(max(leave, LEAVE[0]), LEAVE[1]) * diameter

    # ------------------------------------------------------------------
    # Roughing: list of bCNC paths. progress(done 0..1) returns True to
    # cancel, the result is None then.
    # ------------------------------------------------------------------
    def run(self, name, progress=None):
        mirror = numpy.array((1.0 if self.climb else -1.0, 1.0))
        polys = _polygons(shapely.transform(
            self.region.buffer(-(self.r + self.leave)), lambda p: p * mirror))
        paths = []
        for i, poly in enumerate(polys):
            first = len(paths)
            self._raster(poly)
            lines = self._pocket(progress and (
                lambda done, i=i: progress((i + done) / len(polys))))
            if lines is None:
                return None
            for line in lines:
                path = Path(name)
                for link, points in line:
                    points = self.snap(
                        self.origin + numpy.array(points) * self.h) * mirror
                    path.extend(
                        self.entry(points) if link is None else self.fit(
                            name, points, max(0.01 * self.D, 0.3 * self.h),
                            link and self.rapid))
                if path:
                    if line[0][0] is not None:
                        path[0].marks = CLEARED_START
                    elif path[0].marks and path[2:]:
                        circle, seg = path[1:3]
                        if circle.type == seg.type != Segment.LINE:
                            # exactly tangent, its center gets corrected
                            seg.setCenter(circle.C)
                        seg.marks = (HELICAL_DONE,)
                    self.round(path, mirror)
                    path.cutHere = len(paths) == first
                    paths.append(path)
        return paths

    # helical entry: two half circles, or there and back
    def entry(self, points):
        A, B = Vector(*points[0]), Vector(*points[24])
        if A.eq(B, 0.1 * self.D):
            return []  # no room, the strategy of Cut has to do
        kind = (Segment.LINE if self.zigzag
                else Segment.CCW if self.climb else Segment.CW)
        C = (A + B) * 0.5
        res = [Segment(kind, A, B, C), Segment(kind, B, A, C)]
        res[0].marks = (HELICAL_START,)
        return res

    # path along the points: arcs within the tolerance, or a rapid link of lines
    def fit(self, name, points, tolerance, rapid=False):
        coords = shapely.LineString(points).simplify(
            0.3 * tolerance, preserve_topology=False).coords
        path = Path(name)
        for a, b in zip(coords, coords[1:]):
            if a != b:
                path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
                path[-1].rapid = rapid
        return path if rapid else path.arcFit(tolerance, 3)

    # Corners of the path replaced by arcs on their inner side, for the machine
    # not to stop there. Not the sharpest ones, the arc would be too small.
    def round(self, path, mirror):
        res = path[:1]
        for seg in path[1:]:
            last = res[-1]
            u, v = last.tangentEnd(), seg.tangentStart()
            turn = math.atan2(u.cross(v), u.dot(v))
            if (0.35 < abs(turn) < 2.6
                    and not (seg.marks or seg.rapid or last.rapid)):
                d = min(ROUNDING * self.D / math.tan(abs(turn) / 4),
                        0.1 * self.D, last.length() / 2, seg.length() / 2,
                        # almost straight up to there
                        *(s.radius / 3 for s in (last, seg)
                          if s.type != Segment.LINE))
                P = last.extrapolatePoint(-d, True)
                Q = seg.extrapolatePoint(d)
                # around an island it is closer to it
                if self.room.covers(shapely.LineString(
                        numpy.array((P, Q)) * mirror)):
                    last.setEnd(P)
                    C = P + last.orthogonalEnd() * (d / math.tan(turn / 2))
                    seg.setStart(Q)
                    res.append(Segment(
                        Segment.CCW if turn > 0 else Segment.CW, P, Q, C))
            res.append(seg)
        path[:] = res

    # points outside of the area (by the inaccuracy of the raster) moved onto
    # its boundary
    def snap(self, points):
        out = ~shapely.contains_xy(self.poly, points[:, 0], points[:, 1])
        near = shapely.shortest_line(self.outline,
                                     shapely.points(points[out]))
        points[out] = shapely.get_coordinates(near)[::2]
        return points

    # ------------------------------------------------------------------
    # The area of the tool centers in the raster: list of continuous lines, each
    # a list of (True for a return between passes, None for the entry, points
    # in the raster)
    # ------------------------------------------------------------------
    def _pocket(self, progress):
        # entry: a helix circle in the widest place
        y, x = numpy.unravel_index(numpy.argmax(self.wall), self.wall.shape)
        hr = min(0.8 * self.R, self.wall[y, x] - 1.5)
        a = numpy.linspace(0, 2 * math.pi, 49)
        self.zigzag = hr < 0.2 * self.R
        if self.zigzag:  # too narrow: there and back, where it is the longest
            t = numpy.arange(1, 2 * self.R)[:, None]
            n = numpy.cumprod(self.sample(
                self.wall, x + t * numpy.cos(a), y + t * numpy.sin(a)) > 0.5,
                axis=0).sum(axis=0)
            hr = n.max() * (1 - abs(numpy.linspace(-1, 1, 49)))
            a = a[n.argmax()]
        points = list(numpy.stack((x + hr * numpy.cos(a),
                                   y + hr * numpy.sin(a)), 1))
        self.mill(self.stock, points)
        self.update(points)
        lines = [[(None, points)]]
        self.stuck = {}  # start: how many times it didn't get anywhere
        total = max(1, numpy.count_nonzero(self.wall[::2, ::2] > 0))

        def cancelled():
            return progress and progress(
                min(1.0, numpy.count_nonzero(self.free) / total))

        if not self.zigzag:  # the spiral goes on from the circle
            points = self.cut(points[-1], math.pi / 2, 0, cancelled, True)
            if len(points) > 1:
                self.update(points)
                lines[0].append((False, points))

        while not cancelled():
            pos = lines[-1][-1][1][-1]
            starts = []
            for P, heading in self.starts(pos):
                key = self.key(P)
                # behind a corner counts as further away
                d = math.dist(P, pos) * (1 if self.straight(pos, P) else 2)
                starts.append((self.stuck.get(key, 0), d, key, P, heading))
            if not starts:
                return lines
            level, _d, key, P, heading = min(starts, key=lambda s: s[:3])
            points = self.cut(P, heading, level, cancelled)
            if len(points) < 2:
                self.stuck[key] = level + 1
                continue
            link = self.curve(lines[-1][-1][1], points)
            if link is None:
                link = self.link(pos, points[0])
            if not self.update(points):
                self.stuck[key] = level + 1
            if link is None:
                lines.append([])
            else:
                lines[-1].append((True, [pos, *link, points[0]]))
            lines[-1].append((False, points))
        return None

    def key(self, P):
        return tuple(numpy.round(P / (self.R / 4)).astype(int))

    def hopeless(self, P):
        return self.stuck.get(self.key(P), 0) >= len(self.limits)

    # ------------------------------------------------------------------
    # stock: the material (255, antialiased), wall: distance from the walls
    # (negative behind them), free: where the tool center may be without
    # cutting anything (a half of the resolution)
    # ------------------------------------------------------------------
    def _raster(self, poly):
        x0, y0, x1, y1 = poly.bounds
        m = 1.3 * self.r  # room for the area swept by the tool
        size = numpy.array((x1 - x0, y1 - y0)) + 2 * m
        self.h = h = max(self.D / GRID, math.sqrt(size.prod() / MAX_CELLS))
        self.origin = numpy.array((x0 - m, y0 - m))
        W, H = (2 * int(s / h / 2 + 2) for s in size)
        # A little larger, else the narrow places would get lost between
        # the cells. The path is snapped back at the end.
        rings = [numpy.round((numpy.array(ring.coords) - self.origin) / h * 16)
                 .astype(numpy.int32)
                 for g in _polygons(poly.buffer(GROWN * h, join_style="mitre"))
                 for ring in (g.exterior, *g.interiors)]
        mask = numpy.zeros((H, W), numpy.uint8)
        cv2.fillPoly(mask, rings, 1, cv2.LINE_8, 4)
        self.poly, self.outline = poly, poly.boundary
        self.room = poly.buffer(0.02 * self.D)  # for the links, exact
        shapely.prepare((self.room, self.outline))
        self.wall = self.distance(mask) - self.distance(1 - mask)
        self.wall -= numpy.sign(self.wall) / 2  # no jump at the wall
        self.inside = (self.wall[::2, ::2] > 0).astype(numpy.uint8)
        self.stock = numpy.full((H, W), 255, numpy.uint8)
        self.free = numpy.zeros((H // 2, W // 2), numpy.uint8)
        self.R = self.r / h
        self.step = self.R / STEPS
        # points of the edge of the tool by its direction in degrees: of the
        # front half, and of the part to the left of a straight cut
        a = numpy.radians(numpy.arange(360))
        edge = ((self.R - 0.25) * numpy.stack(
            (numpy.cos(a), numpy.sin(a)))).astype(numpy.float32)
        left = int(math.degrees(math.acos(1 - 2 * self.delta / self.D)) - 70)
        self.front, self.left = (
            edge[:, (numpy.arange(360)[:, None]
                     + numpy.arange(start, 101, 3)) % 360]
            for start in (-100, left))
        # contact allowed: raised up to a slot where the tool is stuck
        limits = self.limits = [self.reading(self.delta)]
        while limits[-1] < 360.0:
            limits.append(self.reading(self.delta * RAISE ** len(limits)))

    @staticmethod
    def distance(mask):
        return cv2.distanceTransform(mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)

    # bilinear values of img
    @staticmethod
    def sample(img, x, y):
        return cv2.remap(img, x.astype(numpy.float32), y.astype(numpy.float32),
                         cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    # remove the material under the tool
    def mill(self, stock, points):
        for x, y in points:
            cv2.circle(stock, (round(x * 16), round(y * 16)),
                       round((self.R - 0.4) * 16), 0, -1, cv2.LINE_AA, 4)

    # update the free area around milled points, returns if it has grown
    def update(self, points):
        p = numpy.array(points) / 2
        k = int(self.R / 2) + 2
        H, W = self.free.shape
        x0, y0 = numpy.maximum(p.min(axis=0).astype(int) - 2 * k, 0)
        x1, y1 = numpy.minimum(p.max(axis=0).astype(int) + 2 * k + 1, (W, H))
        # the distance needs the material around
        X, Y = max(0, x0 - k), max(0, y0 - k)
        stock = self.stock[2 * Y:2 * (y1 + k), 2 * X:2 * (x1 + k)]
        # the most of 2x2 cells, not to miss slivers
        cleared = cv2.dilate(stock, numpy.ones((2, 2), numpy.uint8),
                             anchor=(0, 0))[::2, ::2] < CLEARED
        free = self.distance(cleared.astype(numpy.uint8)) > self.R / 2 - 1.3
        free = free[y0 - Y:y1 - Y, x0 - X:x1 - X]
        area = numpy.s_[y0:y1, x0:x1]
        free &= self.wall[::2, ::2][area] > 0
        grown = (free > self.free[area]).any()
        self.free[area] = free
        self.ways = cv2.dilate(self.free, None)  # for clear()
        return grown

    # ------------------------------------------------------------------
    # Where a pass can start: [(point, heading)]. The outline of the free
    # area consists of walls and edges of the material, a pass starts at the
    # beginning of an edge, or further along it if the tool got stuck there.
    # ------------------------------------------------------------------
    def starts(self, pos):
        material = cv2.dilate(cv2.subtract(self.inside, self.free), None)
        contours, hier = cv2.findContours(self.free, cv2.RETR_CCOMP,
                                          cv2.CHAIN_APPROX_NONE)
        res = []
        for contour, (_n, _p, _c, parent) in zip(
                contours, hier[0] if contours else ()):
            c = contour[:, 0, :]
            n = len(c)
            if n < 4:
                continue
            # with the material on the right
            if (cv2.contourArea(contour, True) > 0) != (parent < 0):
                c = c[::-1]
            edge = material[c[:, 1], c[:, 0]] > 0
            p = c * 2.0
            if edge.all():
                for k in numpy.argsort(numpy.hypot(*(p - pos).T)):
                    if not self.hopeless(p[k]):
                        res.append((p[k], p[(k + 6) % n] - p[k]))
                        break
                continue
            first = numpy.flatnonzero(edge & ~numpy.roll(edge, 1))
            for k in first[edge[(first + 1) % n]]:
                while self.hopeless(p[k - 1]) and edge[(k + 1) % n]:
                    k = (k + 1) % n
                ahead = 1
                while ahead < 6 and edge[(k + ahead + 1) % n]:
                    ahead += 1
                res.append((p[k - 1], p[(k + ahead) % n] - p[k]))
        return [(P, math.atan2(d[1], d[0])) for P, d in res
                if not self.hopeless(P)]

    # ------------------------------------------------------------------
    # The part of the edge (degrees) in the material, for the tool at the
    # points q going in the directions (radians)
    # ------------------------------------------------------------------
    def contact(self, stock, q, directions, edge=None):
        edge = self.front if edge is None else edge
        x, y = edge[:, numpy.degrees(directions).round().astype(int)]
        return self.sample(stock, q[:, :1] + x,
                           q[:, 1:] + y).sum(axis=1) * (3 / 255)

    # The contact read in a straight cut. It is less than the real one: the
    # edge next to the last step can't be told from the cleared area.
    def reading(self, delta):
        delta /= self.h
        if delta >= 2 * self.R:
            return 360.0
        n = int(2 * self.R) + 8
        res = []
        for f in numpy.arange(0, 1, 0.125):  # positions within a cell
            x, y = n + f, n / 2 + f
            rows = numpy.clip(y - self.R + delta + 0.5 - numpy.arange(n), 0, 1)
            stock = numpy.repeat(numpy.round(255 * rows).astype(numpy.uint8),
                                 2 * n).reshape(n, 2 * n)
            self.mill(stock, [(x - k * self.step, y) for k in range(12, 0, -1)])
            res.append(self.contact(stock, numpy.array([[x, y]]),
                                    numpy.zeros(1))[0])
        return float(numpy.mean(res))

    # Points behind the walls moved onto them, returns them and which ones. The
    # real walls, not the ones of the raster: moving the path there at the end
    # would make it leave the wall late, in a corner deeper in the material.
    def slide(self, q):
        x, y = q[:, 0], q[:, 1]
        behind = self.sample(self.wall, x, y).ravel() < GROWN
        if behind.any():
            for _i in range(2):
                gx, gy = (
                    (self.sample(self.wall, x + dx, y + dy)
                     - self.sample(self.wall, x - dx, y - dy)).ravel()
                    for dx, dy in ((1, 0), (0, 1)))
                move = numpy.minimum(
                    self.sample(self.wall, x, y).ravel() - GROWN, 0.0) \
                    / numpy.maximum(numpy.hypot(gx, gy), 1e-3)
                x, y = x - gx * move, y - gy * move
        return numpy.stack((x, y), 1), behind

    # ------------------------------------------------------------------
    # One pass from the point p: its points. The level (of the limits) of a
    # stuck tool is only for the first radius of the way. The first step can go
    # anywhere. A smooth pass goes on in the heading instead, and doesn't turn
    # right for the first two radii: it takes a while to get to the limit.
    # ------------------------------------------------------------------
    TURNS = [numpy.radians(a) for a in (
        numpy.concatenate((numpy.arange(165, 15, -10),
                           numpy.arange(15, -16, -3))),
        numpy.arange(170, -171, -10))]  # the first step

    def cut(self, p, heading, level, cancelled, smooth=False):
        points = [p]
        idle = 0  # last steps, without cutting: not milled, dropped at the end
        while idle < 5 and (len(points) % 500 or not cancelled()):
            if len(points) > STEPS:
                level = 0
            limit = self.limits[level]
            turns = self.TURNS[len(points) == 1 and not smooth]
            if smooth and len(points) <= 2 * STEPS:
                turns = turns[turns >= 0]
            a = heading + turns
            q, wall = self.slide(p + self.step * numpy.stack(
                (numpy.cos(a), numpy.sin(a)), 1))
            d = q - p
            directions = numpy.arctan2(d[:, 1], d[:, 0])
            contact = self.contact(self.stock, q, directions)
            # Short steps along a wall could zigzag through a slot, each of
            # them cutting just a part of it
            ok = ((contact <= limit)
                  & (numpy.hypot(d[:, 0], d[:, 1]) > 0.7 * self.step))
            i = int(numpy.argmin(abs(turns)))  # straight on
            if level:  # where there is the most to cut
                i = int(numpy.argmax(numpy.where(ok, contact, -1.0)))
                i = i if ok[i] else -1
            elif ok[i]:
                # to the right as long as there is more to cut, up to the
                # limit or a wall
                while (i + 1 < len(a) and ok[i + 1] and not wall[i]
                       and contact[i + 1] > contact[i]):
                    i += 1
                # Nothing may stay on the left: where the material ends at an
                # area cleared before, or is a strip thinner than the stepover
                left = self.contact(self.stock, q, directions, self.left)
                while (i > 0 and ok[i - 1] and left[i] > CUTS
                       and not wall[i]):
                    i -= 1
            else:  # too much, to the left
                while i >= 0 and not ok[i]:
                    i -= 1
            if i < 0:
                break
            new = q[i].copy()  # a view would keep all of q in the memory
            if (not level and i + 1 < len(a) and contact[i + 1] > limit
                    and not wall[i] and not wall[i + 1]):
                # the limit is between the two directions
                b = a[i] + (a[i + 1] - a[i]) * (limit - contact[i]) \
                    / (contact[i + 1] - contact[i])
                new = p + self.step * numpy.array((math.cos(b), math.sin(b)))
            heading = math.atan2(new[1] - p[1], new[0] - p[0])
            p = new
            points.append(p)
            idle += 1
            # A stuck tool also cleans up crumbs. Turning right as much as
            # possible for a little contact is not for cutting: the material
            # ended, and turning around its tip would be sharp.
            if contact[i] >= (0.1 if level else CUTS) and (
                    level or wall[i] or i < len(a) - 1
                    or contact[i] > 0.25 * limit):
                self.mill(self.stock, points[-idle:])
                idle = 0
        del points[len(points) - idle:]
        # Straight on and a bit over the edge of the area cleared before, else
        # cusps would stay between the ends of the passes.
        if len(points) > STEPS:
            step = points[-1] - points[-2]
            step *= self.step / math.hypot(*step)
            q, wall = self.slide(
                points[-1] + step * numpy.arange(1, 4 * STEPS)[:, None])
            contact = self.contact(self.stock, q,
                                   numpy.arctan2(step[1:], step[:1]))
            n = int(numpy.argmax(contact < 0.1))  # 0: none, or already out
            n = n and n + 2
            if n and not wall[:n].any() and contact[:n].max() <= limit:
                points.extend(q[:n])
                self.mill(self.stock, q[:n])
        if len(points) > 1:
            points += self.along(*points[-2:], -1)
            if not smooth:
                points[:0] = self.along(points[1], points[0], 1)[::-1]
        return points

    # Some more steps along the wall from the end q of a pass, coming from p.
    # Between the ends of the passes there would be cusps on the wall, too thin
    # for the raster. side: where the wall is, 1 left, -1 right
    def along(self, p, q, side):
        res = []
        heading = math.atan2(q[1] - p[1], q[0] - p[0])
        for _i in range(ALONG):
            a = heading + side * 0.15  # not to leave a wall which bends away
            (new,), _wall = self.slide(
                q[None] + self.step * numpy.array((math.cos(a), math.sin(a))))
            a = math.atan2(new[1] - q[1], new[0] - q[0])
            if (math.cos(a - heading) < 0.9
                    or self.sample(self.wall, *new[:, None]) > GROWN + 1
                    or self.contact(self.stock, new[None],
                                    numpy.array([a])) > CUTS):
                break
            res.append(new)
            q, heading = new, a
        return res

    # if the way along the points q is free, a line between the corners
    def clear(self, q, corners):
        x, y = numpy.round(q / 2).astype(int).T
        return self.ways[y, x].all() and self.room.covers(
            shapely.LineString(self.snap(self.origin + q[corners] * self.h)))

    # if the straight way from a to b is free
    def straight(self, a, b):
        return self.clear(numpy.linspace(a, b, int(math.dist(a, b) / 2) + 2),
                          [0, -1])

    # ------------------------------------------------------------------
    # The way between two passes on arcs: an arc from the end of the last one,
    # a line and an arc to the start of the next one. Returns the points
    # between them, None if there is no room for it in the free area. Passes
    # often end a bit towards a wall: a small corner has to stay there.
    # ------------------------------------------------------------------
    CURVES = sorted((  # radius (of R) and the corners, the best first
        (r, a, b) for r in (0.5, 0.25, 0.12)
        for a in (0, 15, 30, 45) for b in (0, 15, 30, 45)),
        key=lambda c: math.log2(0.5 / c[0]) + (c[1] + c[2]) / 30)

    def curve(self, last, points):
        if not self.linking or self.rapid:
            return None

        def arc(C, side, heading, sweep):
            a = heading + side * numpy.linspace(0, sweep, int(r * sweep) + 2)
            return C + side * r * numpy.stack((numpy.sin(a), -numpy.cos(a)), 1)

        a, b = last[-1], points[0]
        out, into = (math.atan2(q[1] - p[1], q[0] - p[0])
                     for p, q in (last[-2:], points[:2]))
        for r, left, right in self.CURVES:
            r *= self.R
            start = out + math.radians(left)  # away from the material
            end = into - math.radians(right)
            ways = []
            for s, t in itertools.product((1, -1), repeat=2):  # to the left: 1
                A = a + s * r * numpy.array((-math.sin(start),
                                             math.cos(start)))
                B = b + t * r * numpy.array((-math.sin(end), math.cos(end)))
                d = math.dist(A, B)
                if s != t and d < 2 * r:
                    continue
                h = math.atan2(B[1] - A[1], B[0] - A[0])
                if s != t:
                    h += s * math.asin(2 * r / d)
                S, T = ((v + 1e-6) % (2 * math.pi)
                        for v in (s * (h - start), t * (end - h)))
                if S + T < 7:  # not in circles, a turn back twice is 2 pi
                    ways.append((d + r * (S + T),
                                 (A, s, start, S), (B, t, h, T)))
            for _d, p, q in sorted(ways, key=lambda w: w[0]):
                p = arc(*p)
                x, y = numpy.round(p / 2).astype(int).T
                if not self.ways[y, x].all():  # faster than the whole way
                    continue
                q = arc(*q)
                q = numpy.concatenate((p, numpy.linspace(
                    p[-1], q[0], int(math.dist(p[-1], q[0]) / 2) + 2), q))
                if self.clear(q, slice(None)):
                    return q[1:-1]
        return None

    # ------------------------------------------------------------------
    # The way from a to b through the free area: the points between them,
    # None to retract
    # ------------------------------------------------------------------
    def link(self, a, b, k=None):
        if not self.linking:
            return None
        if self.straight(a, b):
            return []
        # A* on a grid of each k-th point, on a finer one where that fails
        k = k or max(2, int(self.R / 8))
        grid = [row.tobytes() for row in self.free[::k, ::k]]
        start, end = (tuple(int(round(v / 2 / k)) for v in p) for p in (a, b))
        came = {start: None}
        cost = {start: 0.0}
        heap = [(0.0, start)]
        while heap:
            u = heapq.heappop(heap)[1]
            if u == end:
                break
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1),
                           (1, 1), (1, -1), (-1, 1), (-1, -1)):
                v = x, y = u[0] + dx, u[1] + dy
                if not grid[y][x] and v != end:
                    continue
                c = cost[u] + math.hypot(dx, dy)
                if c < cost.get(v, math.inf):
                    cost[v] = c
                    came[v] = u
                    heapq.heappush(heap, (c + math.dist(v, end), v))
        else:
            return self.link(a, b, k // 2) if k > 1 else None
        way = [b]
        u = came[end]
        while u not in (None, start):
            way.append(numpy.array(u) * 2.0 * k)
            u = came[u]
        way.append(a)
        way.reverse()
        # skip the points that are not needed
        res = []
        i = 0
        while i < len(way) - 1:
            j, last = i + 1, len(way) - 1
            while j < last:
                middle = (j + last + 1) // 2
                if self.straight(way[i], way[middle]):
                    j = middle
                else:
                    last = middle - 1
            # neighbours in the grid can still have a corner between them
            step = self.link(way[i], way[j], k // 2) if k > 1 else []
            if step is None:
                return None
            res += [*step, way[j]]
            i = j
        return res[:-1]

    # ------------------------------------------------------------------
    # Finishing pass along the walls, at the tool radius
    # ------------------------------------------------------------------
    def finishing(self, name, overcut=False):
        paths = []
        walls = overcut and [
            seg for ring in shapely.get_rings(_polygons(self.region))
            for seg in self.fit(name, ring.coords, 0.001 * self.D)]
        # where the tool can go down, a bit further from what is left
        cleared = self.region.buffer(-self.r - self.leave - 0.02 * self.D)
        shapely.prepare(cleared)
        for poly in _polygons(self.region.buffer(-self.r, quad_segs=16)):
            # exterior CCW, holes CW: the material on the right (climb)
            poly = shapely.geometry.polygon.orient(
                poly, 1.0 if self.climb else -1.0)
            area = poly.buffer(0.002 * self.D)  # tolerance of the path
            shapely.prepare(area)
            for ring in shapely.get_rings(poly):
                path = self.fit(name, ring.coords, 0.001 * self.D)
                if overcut:
                    path.overcut(self.r if self.climb else -self.r, walls)
                path.cutHere = True
                paths.append(self.enter(path, area, cleared))
        return paths

    # ------------------------------------------------------------------
    # The closed path entered on an arc from the cleared area, left on another
    # one a bit after its start, and back to where the tool went down. That is
    # in the longest segment with room for it, as close to its start as
    # possible: a mark on the wall is less visible near a corner. If there is
    # no room anywhere, the path stays as it is.
    # ------------------------------------------------------------------
    def enter(self, path, area, cleared):
        # quarter of a circle between the path at P and the cleared area
        def arc(P, radius, out):
            normal = seg._orthogonal(P) * radius  # to the left
            C = P + normal if self.climb else P - normal
            back = normal.orthogonal()  # against the way of the path
            ends = (P, C - back) if out else (C + back, P)
            return Segment(Segment.CCW if self.climb else Segment.CW, *ends, C)

        if not area.intersects(cleared):
            return path
        for i, seg in sorted(enumerate(path), key=lambda s: -s[1].length()):
            length = seg.length()
            if length < 0.02 * self.D:
                break
            for room, start in itertools.product(
                    (0.3, 0.1, 0.05), (0, 0.25, 0.5, 1, 2, math.inf)):
                radius = self.leave + room * self.D
                start = min(start * self.D, length / 2)
                P = seg.extrapolatePoint(start)
                Q = seg.extrapolatePoint(
                    start + min(length / 4, 0.1 * self.D))
                enter = arc(P, radius, False)
                leave = arc(Q, radius, True)
                back = Segment(Segment.LINE, leave.B, enter.A)
                if (cleared.covers(shapely.LineString((back.A, back.B)))
                        and area.covers(shapely.LineString([Q] + [
                            s.B for part in (leave, back, enter)
                            for s in part.linearize(self.D / 50)]))):
                    first = seg.split(P) or seg  # None at the start of seg
                    path[:] = [enter, first, first.split(Q), *path[i + 1:],
                               *path[:i], *([seg] if start else []),
                               copy(first), leave, back]
                    enter.marks = CLEARED_START
                    return path
        return path


class Tool(Plugin):
    __doc__ = _("Adaptive pocket clearing with constant tool engagement")

    def __init__(self, master):
        Plugin.__init__(self, master, "Adaptive")
        self.icon = "adaptive"
        self.group = "CAM"
        self.order = 60
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill")),
            (
                "Engagement",
                "float",
                10.0,
                _("Stepover (% of diameter)"),
                _("Distance between the passes in % of the tool diameter, on "
                  "a straight cut. Elsewhere it changes to keep the same "
                  "part of the tool in the material. At most 75 %. For "
                  "aluminum on a light machine about 5-15 %."),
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
                "FinishStock",
                "float",
                3.0,
                _("Finishing stock (% of diameter)"),
                _("Material left on the walls for the finishing pass in % of "
                  "the tool diameter, 2-25 %. Should not be more than the "
                  "stepover. Places narrower than the tool with this on both "
                  "sides are cut only by the finishing pass, as a slot."),
            ),
            (
                "Overcuts",
                "bool",
                False,
                _("Overcut corners"),
                _("Move into sharp inside corners in the finishing pass until "
                  "the tool reaches them"),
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
                _("Move between the passes through the cleared area instead "
                  "of retracting"),
            ),
            (
                "RapidLinks",
                "bool",
                False,
                _("Rapid links"),
                _("Use G0 instead of G1 for the moves between the linked "
                  "passes. Not recommended for anything other than debug."),
            ),
        ]
        self.help = """EXPERIMENTAL, NOT READY!!!!\n\nAdaptive pocket clearing: the tool is steered so that the part of its edge in the material stays the same. That allows deep cuts with small radial stepover.

#radial-depth

Selected closed shapes are pocketed (outlines inside of other ones are holes), islands are left standing. The path is in 2D, the depth comes from Cut.

Each area starts with a circle in its widest place, marked as a helical entry (a short line there and back where there is no room for the circle). Cut goes down in a helix there at its ramp angle, with any strategy selected. Passes starting in the cleared area are marked with an empty helical entry: Cut goes straight down there.

From the helix the tool goes in a spiral. Where it runs into a wall the pass ends, and the tool returns through the cleared area to the start of the next one, on arcs where there is room for them. These returns hardly cut anything. The engagement gets higher only in places hardly wider than the tool, and in the sharp corners of the finishing pass.

The finishing pass enters the wall and leaves it on an arc from the cleared area, so the tool doesn't go down into the material. It does that close to a corner, where a mark is less visible. Only where there is no room for that it goes down at the wall, without the mark: use the ramp strategy of Cut for such places.

There is a cut-here mark before each separate pocket and before each contour of the finishing pass. Split the block there to use another feed or tool for some of them, before Cut or after it.

Finishing stock is what stays on the walls for the finishing pass (or for another tool, when the finishing pass is off). About 3-10 % is good: with as much as the stepover, the finishing pass has the same engagement on straight walls as the rest. More of it means more engagement, mostly in the corners, and wider places where only the finishing pass fits, which is a full slot there: up to 1.2 of the tool diameter with 10 %, 1.5 with 25 %.

Overcut corners makes room for a part with sharp corners. The tool gets up to a half of its edge into the material there, for a short while. In hard materials it is better to draw larger reliefs in the corners, with a radius clearly over the one of the tool, so that most of it is cleared before the finishing pass.

Rapid links make these returns G0 instead of G1, to tell them from the cuts. This is NOT RECOMMENDED for anything other than debug: G0 goes at full speed at the cutting depth, close to the walls and to the remaining material, and some machines don't move straight on G0. Cut takes each pass as a separate path then, so it retracts and enters the material again for each of them.

Large pockets take a while, Escape cancels. Use the Engagement plugin on the result of Cut to see how much of the tool is in the material.
"""
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        # Slow to import, imported on the first use
        global cv2, shapely
        try:
            import cv2
            import shapely
        except ImportError:
            messagebox.showerror(
                _("Adaptive"),
                _("The Adaptive plugin needs numpy, shapely and opencv"),
                parent=app)
            return
        if self["endmill"]:
            self.master["endmill"].makeCurrent(self["endmill"])
        endmill = app.tools["EndMill"]
        diameter = endmill.cutDiameter()
        if not diameter or diameter <= 0:
            messagebox.showerror(_("Adaptive"),
                                 _("The end mill has no diameter"),
                                 parent=app)
            return
        app.busy()
        app.setCancellable(True)
        selectedblocks = app.editor.getSelectedBlocks()
        try:
            msg = adaptive(
                selectedblocks,
                float(self["Engagement"] or 10.0) / 100.0,
                bool(self["CutDir"]),
                float(self["FinishStock"] or 0.0) / 100.0,
                bool(self["Finish"]),
                bool(self["Overcuts"]),
                self["ignoreIslands"],
                bool(self["allowG1"]),
                bool(self["RapidLinks"]),
                diameter,
                app.gcode,
                app,
            )
        finally:
            app.setCancellable(False)
            app.notBusy()
        if msg is None:
            app.setStatus(_("Adaptive clearing cancelled"))
            return
        if msg:
            messagebox.showwarning(_("Adaptive"), _("WARNING: {}").format(msg),
                                   parent=app)
        app.editor.fill()
        app.editor.selectBlocks(selectedblocks)
        app.draw()
        app.setStatus(_("Adaptive clearing") + "..done")
