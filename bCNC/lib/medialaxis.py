# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Voronoi isolation of shapes, and V-carving: 3D toolpaths of a tapered or
# ball nose tool, as deep as it fits between the walls of a region
#
# The tool center follows the medial axis of the region (the points with two
# or more closest points on the outline), the distance r to the outline
# there is the radius the tool has to cut on the surface, which gives the
# depth. Where r is more than the tool can cut (depth limit or tool radius)
# the tool follows the outline in the distance of the largest radius, and
# leaves a flat floor uncut in the middle. An end mill clears it, and the
# same tool what the end mill can't reach (see rest and hatch).
#
# The V-carving works with arrays of edges (n, 2 ends, [x, y, r]).
# Needs numpy and shapely.

import heapq
import math

import numpy
import shapely
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polylabel

SHARP = math.radians(10)  # smaller turns of the outline are not corners


# =============================================================================
class Cutter:
    """V-bit with slope (depth per radius) and a flat tip, or a ball nose
    with slope 0. The region it carves is in the depth base, everything
    above is cut away with the slope of the cutter"""

    def __init__(self, radius, slope=0.0, tip=0.0, base=0.0):
        self.radius = radius  # the largest one
        self.slope = slope
        self.tip = tip if slope else 0.0
        self.base = base

    def depth(self, r):
        """Depth to cut a radius r in the base"""
        r = numpy.clip(r, self.tip, self.radius)
        if self.slope:
            return self.base + (r - self.tip) * self.slope
        return self.base + self.radius - numpy.sqrt(self.radius**2 - r**2)

    def cut(self, depth):
        """Radius cut in the base in a depth"""
        depth = numpy.maximum(depth - self.base, 0.0)
        if self.slope:
            return numpy.minimum(self.tip + depth / self.slope, self.radius)
        up = numpy.maximum(self.radius - depth, 0.0)
        return numpy.sqrt(self.radius**2 - up**2)


# =============================================================================
def region(paths, step):
    """Area inside of bCNC paths, their arcs linearized to step. Even-odd rule:
    outlines inside of others are holes. Open paths are closed."""
    areas = [Polygon()]
    for path in paths:
        path = path.linearize(step)
        if path and not path.isClosed():
            path.close()
        points = [seg.A[:2] for seg in path]
        if len(points) > 2:
            # buffer drops the lines make_valid may return
            areas.append(shapely.make_valid(Polygon(points)).buffer(0))
    # in pairs, one by one is slow for many paths
    while len(areas) > 1:
        areas.append(areas.pop(0).symmetric_difference(areas.pop(0)))
    return areas[0]


# =============================================================================
def levels(area):
    """The polygons of an area by the number of other ones around them, the
    most nested first: the stock holds until everything in them is cut"""
    parts = shapely.get_parts(area)
    parts = parts[shapely.area(parts) > 0]
    filled = shapely.polygons(shapely.get_exterior_ring(parts))
    depth = numpy.bincount(
        shapely.STRtree(filled).query(parts, predicate="within")[0])
    return [shapely.multipolygons(parts[depth == level])
            for level in numpy.unique(depth)[::-1]]


# =============================================================================
def carve(area, cutter, step, limit=0.0, stepdown=0.0, stock=0.0, link=0.0):
    """Toolpaths carving an area (shapely geometry).
    step      sampling distance of the outlines, a tenth of it is the tolerance
    limit     largest depth, 0 for as deep as the cutter fits
    stepdown  largest depth of one pass, 0 for a single pass
    stock     left (in depth) by the roughing passes for a finishing one
    link      go back up to this distance through a cut groove, not retracting
    Yields the passes, lists of toolpaths: arrays (n, [x, y, z]), z <= 0"""
    tol = step / 10.0
    rmax = cutter.cut(limit) if limit > 0.0 else cutter.radius
    edges = [axis(poly, step) for poly in shapely.get_parts(area)
             if poly.area]
    if not edges:
        return
    edges = numpy.concatenate(edges)
    deepest = float(cutter.depth(min(rmax, edges[..., 2].max())))
    flat = floor(area, rmax, tol)

    def toolpaths(start, stock, level):
        """The parts deeper than start, not deeper than level"""
        r = cutter.cut(start)
        deep = attach(clip(edges, r, rmax + tol), flat, rmax, step)
        for path in walk(deep, tol, link):
            path[:, 2] = -numpy.clip(cutter.depth(
                numpy.minimum(path[:, 2], rmax)) - stock, 0.0, level)
            yield simplify(path, cutter, tol)

    stock = max(stock, 0.0)
    depth = 0.0  # of the previous pass
    while (stepdown > 0.0 or stock > 0.0) and depth < deepest - stock - tol:
        level = depth + stepdown if stepdown > 0.0 else deepest
        yield list(toolpaths(depth + stock, stock, level))
        depth = level
    if stock > 0.0 or depth == 0.0:
        yield list(toolpaths(0.0, 0.0, deepest))


def floor(area, r, tol):
    """The flat area left by a cutter that cuts at most a radius r, without
    slivers narrower than the tolerance (the cut along the axis covers them)"""
    return area.buffer(-r - tol, quad_segs=32).buffer(tol)


def rest(area, radius, tol):
    """What an end mill can't reach in an area"""
    left = area - area.buffer(-radius, quad_segs=32).buffer(
        radius, quad_segs=32)
    return left.buffer(-tol).buffer(tol)


def hatch(area, left, step, tol, radius=math.inf):
    """Lines (n, 2) covering the part left of an area, along its outline
    with step between them. The outline itself is already cut.
    radius: of the end mill that left it, nothing is further from the outline"""
    near = left.buffer(step / 2.0)
    lines = []

    def add(line):
        parts = shapely.line_merge(line.intersection(near))
        lines.extend(shapely.get_coordinates(part)
                     for part in shapely.get_parts(parts)
                     if part.length > tol)

    k = 1
    while (k - 1) * step < radius:
        ring = area.buffer(-k * step, quad_segs=32).boundary.simplify(tol)
        # where two sides meet, almost two steps can be left between their
        # last lines: one more goes there, where the next one is missing
        middle = area.buffer((0.5 - k) * step, quad_segs=32).boundary
        add(middle.simplify(tol) - ring.buffer(0.75 * step))
        if ring.is_empty:
            break
        add(ring)
        k += 1

    # the next one is the nearest, joined to a path when it is a neighbour
    allowed = area.buffer(tol)
    shapely.prepare(allowed)
    paths, here = [], (0.0, 0.0)
    ends = numpy.array([line[[0, -1]] for line in lines]).reshape(-1, 2, 2)
    while lines:
        i, side = divmod(int(numpy.argmin(
            numpy.hypot(*(ends - here).reshape(-1, 2).T))), 2)
        line = lines.pop(i)[::-1 if side else 1]
        ends = numpy.delete(ends, i, axis=0)
        if (paths and math.dist(here, line[0]) < 3.0 * step
                and allowed.covers(LineString([here, line[0]]))):
            paths[-1] = numpy.concatenate([paths[-1], line])
        else:
            paths.append(line)
        here = line[-1]
    return paths


# -----------------------------------------------------------------------------
def voronoiEdges(points):
    """Voronoi edges of an array of unique points (n, 2): the edges
    (m, 2 ends, 2) and the pairs of point indices they are between (m, 2)"""
    triangles = shapely.get_coordinates(shapely.delaunay_triangles(
        MultiPoint(points))).reshape(-1, 4, 2)[:, :3]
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

    # the triangle edges, by their sample pair
    edges = numpy.concatenate([corners[:, [0, 1]], corners[:, [1, 2]],
                               corners[:, [2, 0]]])
    triangle = numpy.tile(numpy.arange(len(corners)), 3)
    edges = numpy.sort(edges, axis=1)
    order = numpy.lexsort((edges[:, 1], edges[:, 0]))
    edges, triangle = edges[order], triangle[order]
    pair = numpy.flatnonzero((edges[1:] == edges[:-1]).all(axis=1))
    segments = numpy.stack([centers[triangle[pair]],
                            centers[triangle[pair + 1]]], axis=1)
    valid = (numpy.isfinite(segments).all(axis=(1, 2))
             & (segments[:, 0] != segments[:, 1]).any(axis=1))
    return segments[valid], edges[pair[valid]]


# -----------------------------------------------------------------------------
def voronoi(geometry, margin, step=0.025):
    """Voronoi isolation of the polygons of a geometry: the lines halfway
    between each two neighbouring polygons and around them all, halfway
    to a box margin away from their bounds. Each polygon gets the area
    closer to it than to any other polygon (pcb2gcode/FlatCAM style).

    The polygon outlines are sampled every step (snapped to a grid,
    which keeps nearly collinear samples from making sliver triangles) and each
    Delaunay edge joining samples of two different polygons gives the
    Voronoi edge between the circumcenters of its two triangles.
    Returns a list of LineStrings."""
    shapes = [part for part in shapely.get_parts(geometry) if part.area]
    if not shapes:
        return []
    grid = step / 500.0
    frame = geometry.envelope.buffer(margin, join_style="mitre")
    rings, owners = shapely.get_rings([*shapes, frame], return_index=True)
    points, ring = shapely.get_coordinates(
        shapely.segmentize(rings, step), return_index=True)
    points, first = numpy.unique(numpy.round(points / grid) * grid, axis=0,
                                 return_index=True)
    owners = owners[ring[first]]
    segments, pairs = voronoiEdges(points)
    segments = segments[owners[pairs[:, 0]] != owners[pairs[:, 1]]]
    return list(shapely.get_parts(
        shapely.line_merge(shapely.multilinestrings(segments))))


# -----------------------------------------------------------------------------
def axis(poly, step):
    """Medial axis of a polygon, from the Voronoi diagram of its outline
    sampled every step"""
    tol, grid = step / 10.0, step / 1000.0
    poly = orient(poly.simplify(grid))
    points, corners, reach = [], [], []
    for ring in [poly.exterior, *poly.interiors]:
        points.append(shapely.get_coordinates(
            shapely.segmentize(ring, step))[:-1])
        # the corners turning inside
        ends = shapely.get_coordinates(ring)[:-1]
        into = ends - numpy.roll(ends, 1, axis=0)
        out = numpy.roll(ends, -1, axis=0) - ends
        turn = numpy.arctan2(into[:, 0] * out[:, 1] - into[:, 1] * out[:, 0],
                             (into * out).sum(axis=1))
        sharp = turn > SHARP
        corners.append(ends[sharp])
        reach.append(step / numpy.sin(turn[sharp] / 2.0))
    points = numpy.unique(
        numpy.round(numpy.concatenate(points) / grid) * grid, axis=0)
    corners, reach = numpy.concatenate(corners), numpy.concatenate(reach)

    segments, pairs = voronoiEdges(points)
    # the edges between neighbouring samples of a wall cross the wall
    shapely.prepare(poly)
    inside = shapely.contains_properly(poly, shapely.linestrings(segments))
    segments, pairs = segments[inside], pairs[inside]
    # split the long ones (between two corners), r is not linear along them
    coords, which = shapely.get_coordinates(shapely.segmentize(
        shapely.linestrings(segments), step), return_index=True)
    same = which[1:] == which[:-1]
    segments = numpy.stack([coords[:-1], coords[1:]], axis=1)[same]
    pairs = pairs[which[1:][same]]
    wall = poly.boundary
    shapely.prepare(wall)
    edges = numpy.dstack([segments, shapely.distance(
        shapely.points(segments), wall)])

    # Branches into rounded walls: the walls touched by the tool are close
    # to a single corner, which would be left uncut by less than tol
    r = edges[..., 2].mean(axis=1)
    half = numpy.hypot(*(points[pairs[:, 0]] - points[pairs[:, 1]]).T) / 2.0
    r = numpy.maximum(r, half)
    cos = numpy.sqrt(r * r - half * half) / r
    edges = edges[r * (1.0 - cos) > tol * cos]

    if not len(edges):  # a circle
        center = polylabel(poly, tol)
        point = (center.x, center.y, wall.distance(center))
        return numpy.array([[point, point]])

    # The axis ends about a step before the corners
    if len(corners):
        ends = edges.reshape(-1, 3)
        tree = shapely.STRtree(shapely.points(ends[:, :2]))
        corner, end = tree.query_nearest(shapely.points(corners),
                                         all_matches=False)
        ends, corners, reach = ends[end], corners[corner], reach[corner]
        near = numpy.hypot(*(ends[:, :2] - corners).T) <= reach
        near &= shapely.contains(poly, shapely.points(
            (ends[:, :2] + corners) / 2.0))
        tips = numpy.stack([ends, numpy.column_stack(
            [corners, numpy.zeros(len(corners))])], axis=1)
        edges = numpy.concatenate([edges, tips[near]])
    return edges


# -----------------------------------------------------------------------------
def clip(edges, low, high):
    """The parts of edges with the radius from low to high"""
    a, b = edges[:, 0], edges[:, 1]
    dr = b[:, 2] - a[:, 2]
    level = numpy.abs(dr) < 1e-12
    slope = numpy.where(level, 1.0, dr)
    t = numpy.stack([low - a[:, 2], high - a[:, 2]], axis=1) / slope[:, None]
    t = numpy.clip(numpy.sort(t, axis=1), 0.0, 1.0)
    t[level] = 0.0, 1.0
    r = numpy.where(level, a[:, 2], (a[:, 2] + (t.sum(axis=1) / 2.0) * dr))
    # a point (circle) has no length
    keep = (r >= low) & (r <= high) & ((t[:, 1] > t[:, 0]) | level)
    return (a[keep, None] + t[keep, :, None] * (b - a)[keep, None])


# -----------------------------------------------------------------------------
def attach(edges, area, r, step):
    """Add the outlines of an area as edges of radius r, joined to the ends
    of the axis next to them"""
    rings = shapely.get_rings(shapely.get_parts(area))
    ends = edges.reshape(-1, 3)
    ends = numpy.unique(ends[ends[:, 2] >= r], axis=0)
    points = shapely.points(ends[:, :2])
    end, owner = shapely.STRtree(rings).query_nearest(
        points, max_distance=step, all_matches=False)
    ends, points = ends[end], points[end]
    result = [edges]
    for i, ring in enumerate(rings):
        coords = shapely.get_coordinates(ring)
        at = shapely.line_locate_point(ring, points[owner == i])
        foot = shapely.get_coordinates(
            shapely.line_interpolate_point(ring, at))
        length = numpy.append(0.0, numpy.cumsum(
            numpy.hypot(*numpy.diff(coords, axis=0).T)))
        coords = numpy.concatenate([coords, foot])[numpy.argsort(
            numpy.append(length, at), kind="stable")]
        result.append(numpy.stack([ends[owner == i], numpy.column_stack(
            [foot, numpy.full(len(foot), r)])], axis=1))
        coords = numpy.column_stack([coords, numpy.full(len(coords), r)])
        result.append(numpy.stack([coords[:-1], coords[1:]], axis=1))
    return numpy.concatenate(result)


# -----------------------------------------------------------------------------
def walk(edges, tol, link):
    """Order edges to toolpaths (n, 3) going along each edge once, and back
    along them up to the distance link to continue without a retract"""
    if not len(edges):
        return
    ends = edges.reshape(-1, 3)
    _keys, first, node = numpy.unique(
        numpy.round(ends[:, :2] / (tol / 2.0)).astype(numpy.int64), axis=0,
        return_index=True, return_inverse=True)
    nodes = ends[first]
    pairs = numpy.unique(numpy.sort(node.reshape(-1, 2), axis=1), axis=0)
    # edges shorter than the tolerance, unless there is nothing else
    loop = pairs[:, 0] == pairs[:, 1]
    alone = ~numpy.isin(pairs[:, 0], pairs[~loop])
    pairs = pairs[~loop | alone]

    xyr = nodes.tolist()
    neighbours = [[] for _i in xyr]  # still to be cut
    cut = [[] for _i in xyr]
    for a, b in pairs.tolist():
        neighbours[a].append(b)
        if a != b:
            neighbours[b].append(a)
    todo = numpy.array([len(n) for n in neighbours])
    # preferably start in the ends of the axis, the shallow corners
    x = y = 0.0
    while todo.any():
        starts = numpy.flatnonzero(todo == 1)
        if not len(starts):
            starts = numpy.flatnonzero(todo)
        here = int(starts[numpy.argmin(numpy.hypot(
            nodes[starts, 0] - x, nodes[starts, 1] - y))])
        path = [here]
        while True:
            if neighbours[here]:
                # the branches into the corners first
                there = min(neighbours[here], key=lambda n: xyr[n][2])
                neighbours[here].remove(there)
                todo[here] -= 1
                if there != here:
                    neighbours[there].remove(here)
                    todo[there] -= 1
                    cut[here].append(there)
                    cut[there].append(here)
                path.append(there)
            else:
                back = _back(here, xyr, neighbours, cut, link)
                if not back:
                    break
                path.extend(back)
            here = path[-1]
        x, y, _r = xyr[here]
        yield nodes[path]


def _back(start, xyr, neighbours, cut, link):
    """The shortest way along cut edges to a node with edges to be cut"""
    previous = {}
    queue = [(0.0, start, start)]
    while queue:
        distance, node, origin = heapq.heappop(queue)
        if node in previous:
            continue
        previous[node] = origin
        if neighbours[node]:
            way = []
            while node != start:
                way.append(node)
                node = previous[node]
            return way[::-1]
        for other in cut[node]:
            if other not in previous:
                length = distance + math.dist(xyr[node][:2], xyr[other][:2])
                if length <= link:
                    heapq.heappush(queue, (length, other, node))
    return None


# -----------------------------------------------------------------------------
def simplify(path, cutter, tol):
    """Drop the points of a toolpath closer than tol to the rest of it, both
    in the position and in the radius cut there (which changes a lot with
    the depth in shallow cuts of a ball nose)"""
    cut = cutter.cut(-path[:, 2])
    keep = numpy.zeros(len(path), dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, len(path) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        inner = path[a + 1:b]
        line = path[b] - path[a]
        t = numpy.clip((inner - path[a]) @ line / ((line @ line) or 1.0),
                       0.0, 1.0)
        near = path[a] + t[:, None] * line
        off = numpy.maximum(
            numpy.sqrt(((inner - near)**2).sum(axis=1)),
            numpy.abs(cutter.cut(-near[:, 2]) - cut[a + 1:b]))
        i = int(numpy.argmax(off))
        if off[i] > tol:
            i += a + 1
            keep[i] = True
            stack += [(a, i), (i, b)]
    return path[keep]
