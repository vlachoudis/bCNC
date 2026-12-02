# Author: @DodoLaSaumure Pierre KLein
# Date: 9 feb 2021

from collections import namedtuple
from copy import copy

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import EPSV, Path, Segment, eq
from ToolsPage import Plugin

__author__ = "@DodoLaSaumure  (Pierre Klein)"

__name__ = _("Offset")
__version__ = "0.0.4"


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
    name,
    gcode,
    app,
):
    undoinfo = []
    msg = ""
    newblocks = []
    allblocks = gcode.blocks
    islandslist = []
    outpathslist = []
    if ignoreIslands == "Regard all islands except tabs":
        for bid, block in enumerate(allblocks):
            if block.operationTest("island") and not block.operationTest("tab"):
                islandslist.extend(gcode.toPath(bid))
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
        block = allblocks[bid]
        if block.name() in ("Header", "Footer"):
            continue
        if (ignoreIslands == "Regard only selected islands"
                and block.operationTest("island")
                and not block.operationTest("tab")):
            islandslist.extend(gcode.toPath(bid))
        for path in gcode.toPath(bid):
            if not path.isClosed():
                m = f"Path: '{path.name}' is OPEN"
                if m not in msg:
                    msg += ("\n" if msg else "") + m
                path.close()
            path.removeZeroLength(abs(diameter) / 100.0)  # tiny segments
            path.convert2Lines(abs(diameter) / 10.0)  # very small arcs
            if not block.operationTest("island"):
                outpathslist.append(path)

        # One offset pass after the other, each working on the contours left
        # by the previous one, until nothing is left to cut
        pieces = []  # (order, path, original contour or None)
        excursions = []  # (contour, point on it, gap piece) see attachGaps()
        outpaths, islands = outpathslist, islandslist
        previous = None  # contours of the previous pass
        depth = 0
        while depth < passes:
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
                        pieces.append((2 * depth - 1, path, None))
            if not step.contours:
                break
            if allowG1:
                linked = linkContours(step.contours, step.links)
            else:
                linked = [(path, path) for path in step.contours]
            pieces.extend((2 * depth, path, original)
                          for path, original in linked)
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
            newpathList = joinPaths(schedule(pieces))
        else:
            newpathList = [path for order, path, original in pieces]
        if newpathList:
            # remember length to shift all new blocks
            # the are inserted before
            before = len(newblocks)
            undoinfo.extend(
                gcode.importPath(bid + 1, newpathList, newblocks, True, False)
            )
            new = len(newblocks) - before
            for i in range(before):
                newblocks[i] += new
            allblocks[bid].enable = False
    gcode.addUndo(undoinfo)
    # return new blocks inside the blocks list
    del selectedblocks[:]
    selectedblocks.extend(newblocks)
    return msg


# One offset pass: the contours to cut, the linking segments leading to them
# from the previous contours, and the contours the next pass works on (outer
# ones and islands)
Pass = namedtuple("Pass", "contours links outer islands")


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
        opath = _offset(path, dist * offset)
        if lastPass and not opath:
            opath = _offset(path, dist * last)
        # keep the arcs: an arc flattened to a line would be offset to two
        # new arcs by the next pass, doubling the lines every pass
        opath.removeZeroLength(abs(diameter) / 100.0, abs(diameter) / 2000.0)
        if depth == 0 and overcut:
            opath.overcut(dist * offset, path)
        for seg in opath:
            seg.tag = path  # made from: tells the order of cutting
        if depth > 0 and path and opath:
            links.append(Segment(Segment.LINE, path[0].A, opath[0].A))
        return opath

    previous = outpaths + islands
    islands = [island for island in islands for path in outpaths
               if island.isPathInside(path) >= 0]
    links = []
    outer = [o for o in (offsetContour(p, 1.0, True) for p in outpaths) if o]
    islands = [offsetContour(island, -1.0, False) for island in islands]

    # split the contours where they cross each other
    for island in islands:
        for path in outer:
            path.intersectPath(island)
            island.intersectPath(path)
        for island2 in islands:
            island.intersectPath(island2)

    # keep the outer contours and the parts of the islands inside them,
    # without the parts inside of other islands
    merged = Path("path")
    for path in outer:
        merged.extend(path)
    for path in outer:
        for island in islands:
            merged.extend(seg for seg in island
                          if path.isSegInside(seg) != -1)
    clean = Path("Path")
    for path in merged.split2contours():
        clean.extend(
            seg for seg in path
            if not any(island.isSegInside(seg) == 1 and seg not in island
                       for island in islands))
    contours = clean.split2contours()

    # contours inside other ones are islands for the next pass
    inner = []
    if len(contours) > 1:
        for path in contours:
            for path2 in contours:
                if (path2.isPathInside(path) == 1
                        and not path2.isidentical(path)
                        and path2 not in inner):
                    inner.append(path2)
    # a linking segment must stay in the strip between the previous and
    # this pass, it may not cross any of their contours (e.g. an island)
    links = [link for link in links
             if all(path.isSegInside(link) != 0
                    for path in previous + contours)]
    return Pass(contours, links,
                [path for path in contours if path not in inner], inner)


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
            gaps = [all(other.distance(seg.distPoint(length * (k + 0.5) / n))
                        >= far for other in near) for k in range(n)]
            rest = copy(seg)  # shallow: keep the tag (made from) as is
            done = 0
            for k in range(1, n + 1):
                if k < n and gaps[k] == gaps[k - 1]:
                    continue
                piece = rest
                if k < n:
                    second = rest.split(rest.distPoint(
                        rest.length() * (k - done) / (n - done)))
                    if second is not None:
                        rest = second
                    done = k
                if gaps[k - 1]:
                    if current is None:
                        current = Path("Gap")
                        runs.append(current)
                    current.append(piece)
                else:
                    current = None
        # a closed path may start in the middle of a run
        if (len(runs) > 1 and path.isClosed()
                and eq(runs[-1][-1].B, runs[0][0].A, EPSV)):
            runs[-1].extend(runs[0])
            del runs[0]
        result.extend(run for run in runs if run.length() >= minlength)
    return result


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
    index = {id(original): i for i, (order, path, original) in
             enumerate(pieces) if original is not None}
    inserted = set()  # segments of the excursions already in place
    for gapOrder, source, F, piece in excursions:
        if id(source) not in index:  # contour not cut as is (overcut)
            pieces.append((gapOrder, piece, None))
            continue
        order, path, original = pieces[index[id(source)]]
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
        if second is None and eq(F, path[i].A, EPSV):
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
        if seg.distance(Q) < EPSV:
            return Q  # on the arc
    return min((seg.A, seg.B),
               key=lambda X: (X[0] - P[0]) ** 2 + (X[1] - P[1]) ** 2)


# ----------------------------------------------------------------------------
# Put the G1 linking segments of one offset pass in front of the contours
# they lead to: [(path, original contour)]
# ----------------------------------------------------------------------------
def linkContours(contours, links):
    links = list(links)
    result = []
    for path in contours:
        for link in links:
            if eq(link.B, path[0].A, EPSV):
                links.remove(link)
                linked = Path(path.name)
                linked.append(link)
                linked.extend(path)
                result.append((linked, path))
                break
        else:
            result.append((path, path))
    return result


# ----------------------------------------------------------------------------
# Order the pieces (offset passes and the half stepover gaps) to keep the
# tool moves between them short. A piece may be cut once the contours it was
# offset from (its segments are tagged with them) are cut; it doesn't have to
# wait for the whole pass on the other side of the pocket. Of those, take
# one continuing exactly where the tool is (through its linking segment from
# the contour just cut), otherwise the one starting nearest to the tool.
# ----------------------------------------------------------------------------
def schedule(pieces):
    index = {id(original): i for i, (order, path, original) in
             enumerate(pieces) if original is not None}
    after = []  # pieces to be cut before each piece
    for order, path, original in pieces:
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
                not eq(pieces[i][1][0].A, position, EPSV),
                (pieces[i][1][0].A[0] - position[0]) ** 2
                + (pieces[i][1][0].A[1] - position[1]) ** 2, i))
        result.append(pieces[i][1])
        position = pieces[i][1][-1].B
        done.add(i)
        left.discard(i)
    return result


# ----------------------------------------------------------------------------
# Join consecutive paths where one ends at the start of the next
# ----------------------------------------------------------------------------
def joinPaths(paths):
    result = []
    for path in paths:
        if result and eq(result[-1][-1].B, path[0].A, EPSV):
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
                _(
                    "Tabs are always ignored. You can select if all islands are active, none, or only selected"
                ),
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
                    "Currently there is some weird behaviour sometimes when trying to link segments of pocket internally, so it can be disabled using this option. This workaround should be fixed and removed in future."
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
        RecursiveDepth = self["RecursiveDepth"]
        ProfileDir = self["ProfileDir"]
        CutDir = self["CutDir"]
        AdditionalCut = self["AdditionalCut"]
        Overcuts = self["Overcuts"]
        CustomRecursiveDepth = self["CustomRecursiveDepth"]
        ignoreIslands = self["ignoreIslands"]
        allowG1 = self["allowG1"]
        name = self["name"]
        if name == "default" or name == "":
            name = None
        tool = app.tools["EndMill"]
        diameter = app.tools.fromMm(tool["diameter"])
        try:
            stepover = tool["stepover"] / 100.0
        except TypeError:
            stepover = 0.0
        app.busy()
        selectedblocks = app.editor.getSelectedBlocks()
        msg = pocket(
            selectedblocks,
            RecursiveDepth,
            ProfileDir,
            CutDir,
            AdditionalCut,
            Overcuts,
            CustomRecursiveDepth,
            ignoreIslands,
            bool(allowG1),
            diameter,
            stepover,
            name,
            app.gcode,
            app,
        )
        if msg:
            messagebox.showwarning(
                _("Open paths"), _("WARNING: {}").format(msg), parent=app
            )
        app.editor.fill()
        app.editor.selectBlocks(selectedblocks)
        app.draw()
        app.notBusy()
        app.setStatus(_("Generate pocket path") + "..done")


##############################################
