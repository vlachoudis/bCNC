# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2021 @LittlePierre @DodoLaSaumure Pierre Klein <klein.pierre25@gmail.com>
# SPDX-FileCopyrightText: 2021-2027 @harvie Tomas Mudrunka

from collections import namedtuple
from copy import copy
from itertools import permutations

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import EPS, Path, Segment, eq, nesting, overlap
from ToolsPage import Plugin

__author__ = "@DodoLaSaumure  (Pierre Klein)"

__name__ = _("Offset")
__version__ = "0.0.5"


# =============================================================================
def pocket(
    selectedblocks,
    RecursiveDepth,
    ProfileDir,
    CutDir,
    AdditionalCut,
    Overcuts,
    CustomRecursiveDepth,
    ignoreIslands,
    allowG1,
    diameter,
    stepover,
    gcode,
    app,
    comment="",  # first line of the new blocks
):
    warnings = []
    results = []  # (bid, paths)
    allblocks = gcode.blocks

    def prepare(bid):
        paths = gcode.toPath(bid)
        for path in paths:
            if not path.isClosed():
                m = _("Path: '{}' is OPEN").format(path.name)
                if m not in warnings:
                    warnings.append(m)
                path.close()
            if _onceAround(path):
                m = _("Path: '{}' goes around more than once").format(
                    path.name)
                if m not in warnings:
                    warnings.append(m)
            _removeTiny(path, diameter)
        # a speck (e.g. a single segment of 3 um) leaves nothing
        return [path for path in paths if path]

    # all islands first, the selected ones hold for every selected block
    regarded = {
        "Regard all islands except tabs": range(len(allblocks)),
        "Regard only selected islands": selectedblocks,
    }.get(ignoreIslands, [])
    islandslist = [
        path for bid in regarded
        if allblocks[bid].operationTest("island")
        and not allblocks[bid].operationTest("tab")
        for path in prepare(bid)]

    fullPocket = RecursiveDepth == "Full pocket"
    passes = {
        "Single profile": 1,
        "Custom offset count": int(CustomRecursiveDepth),
        # until nothing is left, the limit only guards against a geometry
        # problem that never converges
        "Full pocket": 100000,
    }.get(RecursiveDepth, 1)
    options = dict(
        diameter=diameter,
        additional=float(AdditionalCut),
        # a full pocket is always inside
        profiledir=1.0 if fullPocket or ProfileDir != "outside" else -1.0,
        cutdir=-1.0 if CutDir else 1.0,
    )
    for bid in reversed(selectedblocks):
        if app.cancelled():
            return None
        block = allblocks[bid]
        if (block.name() in ("Header", "Footer")
                or block.operationTest("island")):
            continue
        # outlines inside of other ones are holes (e.g. in a copper pour),
        # islands of the outlines around them
        outpaths, holes = _nesting(prepare(bid))

        # One offset pass after the other, each working on the contours left
        # by the previous one, until nothing is left to cut
        pieces = []  # (order, path): passes 0, 2, 4.. their gaps 1, 3..
        excursions = []  # (order, contour, point on it, gap piece)
        # outside, the islands are in the material the tool goes around
        # (issue #1082), only its own holes are cut (e.g. of a copper pour)
        islands = (islandslist if options["profiledir"] > 0 else []) + holes
        # the most nested first, the stock holds until the outlines around
        # them are cut. An area is pocketed along with the islands in it
        for path, level in zip(outpaths + islands,
                               nesting(outpaths + islands)):
            path.level = level // 2 if fullPocket else level
        previous = None  # contours of the previous pass
        depth = 0
        while depth < passes:
            if app.cancelled():
                return None
            app.setStatus(_("Generate pocket path") + f" - depth:{depth + 1}",
                          True)
            step = offsetPass(outpaths, islands, depth, stepover, Overcuts,
                              **options)
            if previous and fullPocket:
                # Where two fronts met, their offsets cancelled each other
                # out and left a gap up to two stepovers wide between the
                # previous contours: clear it with the same pass at half
                # the stepover, where the full one is missing
                half = offsetPass(outpaths, islands, depth, stepover / 2.0,
                                  False, **options)
                for path in halfPassGaps(half.contours, step.contours,
                                         diameter * stepover, diameter):
                    tie = gapTie(path, previous, step.contours) \
                        if allowG1 else None
                    if tie:
                        excursions.append((2 * depth - 1,) + tie)
                    else:
                        pieces.append((2 * depth - 1, path))
            if not step.contours:
                break
            pieces.extend((2 * depth, path) for path in step.contours)
            if depth == 0 and Overcuts:
                # Overcut moves (only on the first pass) must not be offset
                # into the next passes, continue from the plain contours
                step = offsetPass(outpaths, islands, depth, stepover, False,
                                  **options)
            previous = step.contours
            outpaths, islands = step.outer, step.islands
            depth += 1

        if allowG1:
            attachGaps(pieces, excursions)
            newpathList = joinPaths([
                path for level in sorted({p.level for _, p in pieces})[::-1]
                for path in schedule([p for p in pieces
                                      if p[1].level == level])])
        else:
            newpathList = sorted((path for order, path in pieces),
                                 key=lambda path: -path.level)
        results.append((bid, newpathList))

    # return new blocks inside the blocks list
    inside = options["profiledir"] > 0
    operation = ",".join((
        "pocket" if fullPocket else "in" if inside else "out",
        "climb" if CutDir else "conventional",
        "ccw" if inside == bool(CutDir) else "cw"))
    undoinfo, selectedblocks[:] = gcode.addPathsUndo(results, operation)
    if comment:
        for bid in selectedblocks:
            gcode.blocks[bid].insert(0, comment)
    gcode.addUndo(undoinfo)
    return "\n".join(warnings)


# One offset pass: the contours to cut (each with its linking segment from
# the previous contours, contour.link or None) and the contours the next pass
# works on (outer ones and islands)
Pass = namedtuple("Pass", "contours outer islands")


# ----------------------------------------------------------------------------
# Offset the outer contours inwards and the islands outwards by one stepover
# (the first pass by the tool radius), merge where they overlap and split
# the result into the outer contours and the islands of the next pass.
# ----------------------------------------------------------------------------
def offsetPass(outpaths, islands, depth, stepover, overcut,
               diameter, additional, profiledir, cutdir):
    if depth == 0:
        offset = last = -diameter / 2.0 + additional
    else:
        offset = -diameter * stepover
        # when nothing is left after a full stepover: a last, smaller one
        last = -min(diameter * stepover / 2.0, diameter * 0.49)

    def offsetContour(path, sign, lastPass):
        if depth == 0:
            path.directionSet(sign * cutdir * profiledir)
        dist = sign * profiledir * float(path.direction())
        if not dist:
            # an open contour (a geometry problem) has no inside: its offset
            # by 0 would be the same contour again, pass after pass
            return Path(path.name)
        opath = _offset(path, dist * offset)
        if lastPass and not opath:
            opath = _offset(path, dist * last)
        _removeTiny(opath, diameter)
        if depth == 0 and overcut:
            opath.overcut(dist * offset, path)
        for seg in opath:
            seg.tag = path  # made from: tells the order of cutting
        if depth > 0 and path and opath:
            links.append(Segment(Segment.LINE, path[0].A, opath[0].A))
        return opath

    previous = outpaths + islands
    links = []
    # the islands in (or crossing) an outer contour are holes in its area
    holes = [[k for k, island in enumerate(islands)
              if island.isPathInside(path) >= 0] for path in outpaths]
    outer = [offsetContour(path, 1.0, True) for path in outpaths]
    offsets = {k: offsetContour(islands[k], -1.0, False)
               for k in sorted({k for own in holes for k in own})}
    # the area left to cut: the outer contours without their holes
    areas = [(path, [offsets[k] for k in own if offsets[k]])
             for path, own in zip(outer, holes) if path]
    contours = [path for path, own in areas] \
        + [path for path in offsets.values() if path]

    # split the contours where they cross each other
    boxes = {id(path): path.bbox() for path in contours}
    for path, other in permutations(contours, 2):
        if overlap(boxes[id(path)], boxes[id(other)]):
            path.intersectPath(other)

    def side(path, seg):  # 1 inside, -1 outside, 0 on the path
        box = boxes[id(path)]
        if not overlap(box, (seg.minx, seg.miny, seg.maxx, seg.maxy)):
            return -1
        return path.isSegInside(seg)

    # keep the boundary of the area: segments on the edge of an outer
    # contour without its holes, but not inside of any
    def boundary(seg):
        edge = False
        for path, own in areas:
            sides = [side(path, seg)] + [-side(hole, seg) for hole in own]
            if -1 in sides:
                continue  # outside of this one
            if all(s == 1 for s in sides):
                return False  # inside
            edge = True
        return edge

    clean = Path("Path")
    for path in contours:
        clean.extend(seg for seg in path if boundary(seg))
    # without loops enclosing nothing (e.g. offset of a vanishing island)
    contours = [path for path in clean.split2contours()
                if path.direction() or not path.isClosed()]
    for path in contours:  # the lowest one of those it was made from
        path.level = min((seg.tag.level for seg in path if seg.tag), default=0)

    # a linking segment must stay in the strip between the previous and
    # this pass, it may not cross any of their contours (e.g. an island)
    links = [link for link in links
             if all(path.isSegInside(link) != 0
                    for path in previous + contours)]
    for path in contours:
        path.link = next((link for link in links
                          if eq(link.B, path[0].A)), None)
        if path.link:
            links.remove(path.link)
    # contours inside of other ones are the islands of the next pass
    return Pass(contours, *_nesting(contours, _touchingInside))


# Split the paths to the outer ones and the holes in them: inside of an odd
# number of the other ones
def _nesting(paths, *inside):
    outer, holes = [], []
    for path, depth in zip(paths, nesting(paths, *inside)):
        (holes if depth % 2 else outer).append(path)
    return outer, holes


# Is the path inside of the other one, the contours of the boundary of an
# area: they don't cross, but they touch where an island touches the outline
# (isPathInside() can't tell then, the island was lost, issue #1536). One
# point of the path not on the other one tells.
def _touchingInside(path, other):
    for seg in path:
        P = seg.midPoint()
        if all(oseg.distance(P) > EPS for oseg in other):
            return other.isInside(P)
    return False  # the same contour


# A path going around its loop more than once (dxf2gcode traced every
# outline twice, issue #1047) is cut to once around: twice around, its
# offsets cancel each other out and nothing is left. Only the same
# segments repeated, a path coming back to its start otherwise stays.
# @return True if it was cut
def _onceAround(path):
    n = len(path)
    for h in range(1, n // 2 + 1):
        if (n % h == 0 and eq(path[h - 1].B, path[0].A)
                and all(path[k].equals(path[k % h]) for k in range(h, n))):
            del path[h:]
            path._length = None
            return True
    return False


# Remove tiny segments, but keep the arcs: an arc flattened to a line would
# move the offset into the material, and offset again by the next pass it
# would turn into two new arcs, doubling the segments every pass
def _removeTiny(path, diameter):
    path.removeZeroLength(abs(diameter) / 100.0, abs(diameter) / 2000.0)


def _offset(path, distance):
    opath = path.offset(distance)
    opath.intersectSelf()
    if opath:
        opath.removeExcluded(path, abs(distance))
    return opath


# ----------------------------------------------------------------------------
# Parts of the half stepover pass farther than 3/4 of a stepover from the
# next full pass: there the full offsets of two fronts cancelled each other
# out. Exact distances to the segments of the next pass; the half pass is
# split into pieces of at most half a stepover (arcs stay arcs) to decide.
# ----------------------------------------------------------------------------
def halfPassGaps(half, nextContours, step, minlength):
    far = 0.75 * step
    segments = [seg for path in nextContours for seg in path]
    boxes = numpy.array([_box(seg) for seg in segments]).reshape(-1, 4)

    result = []
    for path in half:
        runs = []
        current = None
        for seg in path:
            # the segments of the next pass that may come within far
            x0, x1, y0, y1 = _box(seg)
            near = [segments[k] for k in numpy.flatnonzero(
                (boxes[:, 0] < x1 + far) & (boxes[:, 1] > x0 - far)
                & (boxes[:, 2] < y1 + far) & (boxes[:, 3] > y0 - far))]
            # decide in the middle of pieces of at most half a stepover,
            # split only where the decision changes
            length = seg.length()
            n = max(1, int(length / (step / 2.0)) + 1)
            gaps = []
            for k in range(n):
                P = seg.distPoint(length * (k + 0.5) / n)
                gaps.append(all(other.distance(P) >= far for other in near))
            cuts = [k for k in range(1, n) if gaps[k] != gaps[k - 1]]
            for piece, gap in zip(_splitAt(seg, cuts, n),
                                  [gaps[k] for k in [0] + cuts]):
                if not gap:
                    current = None
                    continue
                if current is None:
                    current = Path("Gap")
                    current.level = path.level
                    runs.append(current)
                current.append(piece)
        # a closed path may start in the middle of a run
        if (len(runs) > 1 and path.isClosed()
                and eq(runs[-1][-1].B, runs[0][0].A)):
            runs[-1].extend(runs[0])
            del runs[0]
        result.extend(run for run in runs if run.length() >= minlength)
    return result


# Split a segment into n equal parts, at the parts in cuts
def _splitAt(seg, cuts, n):
    rest = copy(seg)  # shallow: keep the tag (made from) as is
    done = 0
    for k in cuts:
        second = rest.split(
            rest.distPoint(rest.length() * (k - done) / (n - done)))
        if second is not None:
            yield rest
            rest = second
            done = k
    yield rest


# Bounding box of a segment: x0, x1, y0, y1
def _box(seg):
    if seg.type == Segment.LINE:
        return (min(seg.A[0], seg.B[0]), max(seg.A[0], seg.B[0]),
                min(seg.A[1], seg.B[1]), max(seg.A[1], seg.B[1]))
    return (seg.C[0] - seg.radius, seg.C[0] + seg.radius,
            seg.C[1] - seg.radius, seg.C[1] + seg.radius)


# ----------------------------------------------------------------------------
# A gap piece of the half stepover pass runs along the contour it was offset
# from, half a stepover inside. Instead of a retract, cut it as an excursion
# from that contour: when the contour gets to the point next to the end of
# the piece, tie over to it, cut the piece backwards, come back along it and
# tie back to continue the contour. The contour next to the whole piece is
# cut by then, so the piece cuts no more than a stepover.
# @return (contour, point on it, piece) or None when the tie isn't safe
# ----------------------------------------------------------------------------
def gapTie(piece, contours, nextContours):
    E = piece[-1].B
    source = piece[-1].tag
    if not any(source is path for path in contours):
        return None
    F = min((_nearestPoint(seg, E) for seg in source),
            key=lambda P: (P[0] - E[0]) ** 2 + (P[1] - E[1]) ** 2)
    tie = Segment(Segment.LINE, F, E)
    # it may not cross other contours, like the linking segments
    if not all(path.isSegInside(tie) != 0 for path in contours + nextContours):
        return None
    return source, F, piece


# Splice the excursions into the paths of the contours they start from
def attachGaps(pieces, excursions):
    index = {id(path): i for i, (order, path) in enumerate(pieces)}
    inserted = set()  # segments of the excursions already in place
    for gapOrder, source, F, piece in excursions:
        if id(source) not in index:  # contour not cut as is (overcut)
            pieces.append((gapOrder, piece))
            continue
        path = source
        i = min((i for i, seg in enumerate(path) if id(seg) not in inserted),
                key=lambda i: path[i].distance(F))
        seg = copy(path[i])
        second = seg.split(F)
        back = [copy(s) for s in reversed(piece)]
        for s in back:
            s.invert()
        excursion = ([Segment(Segment.LINE, F, piece[-1].B)] + back
                     + list(piece) + [Segment(Segment.LINE, piece[-1].B, F)])
        inserted.update(id(s) for s in excursion)
        if second is None and eq(F, path[i].A):
            path[i:i] = excursion  # F at the start of the segment
        elif second is None:
            path[i + 1:i + 1] = excursion  # F at its end
        else:
            path[i:i + 1] = [seg] + excursion + [second]


# Nearest point of a segment to P
def _nearestPoint(seg, P):
    if seg.type == Segment.LINE:
        AB = seg.B - seg.A
        t = ((P[0] - seg.A[0]) * AB[0] + (P[1] - seg.A[1]) * AB[1]) \
            / max(AB[0] ** 2 + AB[1] ** 2, 1e-30)
        return seg.A + AB * min(1.0, max(0.0, t))
    CP = Vector(P[0] - seg.C[0], P[1] - seg.C[1])
    if CP.length() > 1e-12:
        Q = seg.C + CP * (seg.radius / CP.length())
        if seg.distance(Q) < EPS:
            return Q  # on the arc
    return min((seg.A, seg.B),
               key=lambda X: (X[0] - P[0]) ** 2 + (X[1] - P[1]) ** 2)


# ----------------------------------------------------------------------------
# Order the pieces (offset passes and the half stepover gaps) to keep the
# tool moves between them short. A piece may be cut once the contours it was
# offset from (its segments are tagged with them) are cut; it doesn't have to
# wait for the whole pass on the other side of the pocket. Of those, take
# one continuing exactly where the tool is (through its linking segment from
# the contour just cut), otherwise the one starting nearest to the tool.
# ----------------------------------------------------------------------------
def schedule(pieces):
    index = {id(path): i for i, (order, path) in enumerate(pieces)}
    after = []  # pieces to be cut before each piece
    for order, path in pieces:
        deps = set()
        for seg in path:
            if seg.tag is not None:
                i = index.get(id(seg.tag))
                if i is None:  # made from a contour that wasn't cut as is
                    deps.update(k for k, p in enumerate(pieces)
                                if p[0] < order)
                elif pieces[i][0] < order:
                    deps.add(i)
        after.append(deps)

    # with the linking segment in front, where there is one
    paths = []
    for order, path in pieces:
        link = getattr(path, "link", None)
        if link:
            linked = Path(path.name)
            linked.append(link)
            linked.extend(path)
            path = linked
        paths.append(path)

    done = set()
    result = []
    left = set(range(len(pieces)))
    position = None
    while left:
        ready = [i for i in left if after[i] <= done]
        if position is None:
            i = min(ready, key=lambda i: (pieces[i][0], i))
        else:
            i = min(ready, key=lambda i: (
                not eq(paths[i][0].A, position),
                (paths[i][0].A[0] - position[0]) ** 2
                + (paths[i][0].A[1] - position[1]) ** 2, i))
        result.append(paths[i])
        position = paths[i][-1].B
        done.add(i)
        left.discard(i)
    return result


# ----------------------------------------------------------------------------
# Join consecutive paths where one ends at the start of the next
# ----------------------------------------------------------------------------
def joinPaths(paths):
    result = []
    for path in paths:
        if result and eq(result[-1][-1].B, path[0].A):
            result[-1].extend(path)
        else:
            result.append(Path(path.name))
            result[-1].extend(path)
    return result


class Tool(Plugin):
    __doc__ = _("Generate a pocket or profile for selected shape (regarding islands)")

    def __init__(self, master):
        Plugin.__init__(self, master, "Offset")
        self.icon = "offset"
        self.group = "CAM-core-big"
        self.order = 20
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill")),
            (
                "RecursiveDepth",
                "Single profile,Full pocket,Custom offset count",
                "Single profile",
                _("Operation"),
                _(
                    "indicates the number of profile passes (single,custom number,full pocket)"
                ),
            ),
            (
                "CustomRecursiveDepth",
                "int",
                2,
                _("Custom offset count"),
                _(
                    "Number of contours (Custom offset count) : indicates the number of contours if custom selected."
                ),
            ),
            (
                "ProfileDir",
                "inside,outside",
                "inside",
                _("Offset side"),
                _("indicates the direction (inside / outside) for making profiles"),
            ),
            (
                "CutDir",
                "bool",
                False,
                _("Climb milling"),
                _(
                    "This can be used to switch between Conventional and Climb milling. If unsure use Convetional (default)."
                ),
            ),
            (
                "AdditionalCut",
                "mm",
                0.0,
                _("Additional offset (mm)"),
                _("acts like a tool corrector inside the profile"),
            ),
            (
                "Overcuts",
                "bool",
                False,
                _("Overcut corners"),
                _("Move into sharp inside corners until the tool reaches them"),
            ),
            (
                "ignoreIslands",
                "Regard all islands except tabs,Ignore all islands,Regard only selected islands",
                "Regard all islands except tabs",
                _("Island behaviour"),
                _(
                    "Tabs are always ignored. You can select if all islands are active, none, or only selected"
                ),
            ),
            (
                "allowG1",
                "bool",
                True,
                _("Link segments"),
                _(
                    "Connect the passes with cutting moves where safe instead of retracting"
                ),
            ),
        ]
        self.help = """This plugin offsets shapes to create toolpaths for profiling and pocketing operation.
Shape needs to be offset by the radius of endmill to get cut correctly.

Currently we have two modes.

Without overcut:
#overcut-without

And with overcut:
#overcut-with

Blue is the original shape from CAD
Turquoise is the generated toolpath
Grey is simulation of how part will look after machining
        """
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        if self["endmill"]:
            self.master["endmill"].makeCurrent(self["endmill"])
        endmill = app.tools["EndMill"]
        try:
            stepover = endmill["stepover"] / 100.0
        except TypeError:
            stepover = 0.0
        app.busy()
        selectedblocks = app.editor.getSelectedBlocks()
        app.setCancellable(True)
        try:
            msg = pocket(
                selectedblocks,
                self["RecursiveDepth"],
                self["ProfileDir"],
                self["CutDir"],
                self["AdditionalCut"],
                self["Overcuts"],
                self["CustomRecursiveDepth"],
                self["ignoreIslands"],
                bool(self["allowG1"]),
                endmill.cutDiameter(),
                stepover,
                app.gcode,
                app,
                endmill.toolChange(endmill["number"]),
            )
        finally:
            app.setCancellable(False)
            app.notBusy()
        if msg is None:
            app.setStatus(_("Cancelled"))
            return
        if msg:
            messagebox.showwarning(
                _("Open paths"), _("WARNING: {}").format(msg), parent=app
            )
        app.editor.fill()
        app.editor.selectBlocks(selectedblocks)
        app.draw()
        app.setStatus(_("Generate pocket path") + "..done")


##############################################
