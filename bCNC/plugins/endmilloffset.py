# Author: @DodoLaSaumure Pierre KLein
# Date: 9 feb 2021

from copy import deepcopy

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import EPSV, Path, Segment, eq
from ToolsPage import Plugin

__author__ = "@DodoLaSaumure  (Pierre Klein)"

__name__ = _("Offset")
__version__ = "0.0.2"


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
    ignoreIslandschoicedict = {
        "Regard all islands except tabs": 0,
        "Ignore all islands": 1,
        "Regard only selected islands": 2,
    }
    ignoreIslandschoice = ignoreIslandschoicedict.get(ignoreIslands, 0)
    for bid, block in enumerate(allblocks):  # all blocks
        if block.operationTest("island") and not block.operationTest("tab"):
            if ignoreIslandschoice == 0:
                for islandPath in gcode.toPath(bid):
                    islandslist.append(islandPath)
    for bid in reversed(selectedblocks):  # selected blocks
        if allblocks[bid].name() in ("Header", "Footer"):
            continue
        block = allblocks[bid]
        if (
            block.operationTest("island")
            and not block.operationTest("tab")
            and ignoreIslandschoice == 2
        ):
            for islandPath in gcode.toPath(bid):
                islandslist.append(islandPath)
        for path in gcode.toPath(bid):
            if not path.isClosed():
                m = f"Path: '{path.name}' is OPEN"
                if m not in msg:
                    if msg:
                        msg += "\n"
                    msg += m
                path.close()
            # Remove tiny segments
            path.removeZeroLength(abs(diameter) / 100.0)
            # Convert very small arcs to lines
            path.convert2Lines(abs(diameter) / 10.0)
            if not block.operationTest("island"):
                outpathslist.append(path)
        def offsetPass(outpaths, islands, depth, overcuts):
            return PocketIsland(
                outpaths,
                RecursiveDepth,
                ProfileDir,
                CutDir,
                AdditionalCut,
                overcuts,
                CustomRecursiveDepth,
                ignoreIslands,
                allowG1,
                diameter,
                stepover,
                depth,
                app,
                islands,
            )

        # One offset pass per PocketIsland, each working on the paths and
        # islands left by the previous one, until nothing is left to cut
        pieces = []  # (order, path): passes 0, 2, 4.. medial lines between
        depth = 0
        outpaths, islands = outpathslist, islandslist
        previous = None  # contours of the previous pass
        while True:
            MyPocket = offsetPass(outpaths, islands, depth, Overcuts)
            level = MyPocket.getfullpath()
            contours = [p for p in getattr(MyPocket, "CleanPath", [])
                        if p.name != "SegPath"]
            if previous and RecursiveDepth == "Full pocket":
                # Where fronts met, the offsets cancelled each other out
                # between the previous contours: clear the gap left there
                # with a line along its middle, before the next pass
                pieces.extend(
                    (2 * depth - 1, path)
                    for path in medialLines(previous, contours,
                                            diameter * stepover, diameter))
            if not level:
                break
            pieces.extend(
                (2 * depth, path)
                for path in (linkLevel(level) if allowG1 else level))
            if depth == 0 and Overcuts:
                # Overcut moves (only on the first pass) must not be offset
                # into the next passes, continue from the plain contour
                MyPocket = offsetPass(outpaths, islands, depth, False)
                contours = [p for p in MyPocket.CleanPath
                            if p.name != "SegPath"]
            previous = contours
            outpaths = MyPocket.childrenOutpath
            islands = MyPocket.childrenIslands
            depth += 1
        if allowG1:
            newpathList = joinPaths(
                schedule(pieces, diameter * stepover),
                outpathslist + islandslist,
                diameter / 2.0 - float(AdditionalCut),
                diameter * stepover,
            )
        else:
            newpathList = [path for order, path in pieces]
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


# ----------------------------------------------------------------------------
# Lines along the middle of the gaps left between two fronts of contours.
#
# When two fronts of offset contours approach each other (from two islands,
# or an island and the outer profile), their next offsets overlap and
# cancel each other out, leaving a gap up to two stepovers wide without any
# pass in it. Find the points of the contours that the next pass does not
# come within a stepover of, pair each with the nearest point across the gap
# on the opposite front and cut along the midpoints (an approximation of the
# medial axis / Voronoi line of the gap).
# ----------------------------------------------------------------------------
def medialLines(contours, nextContours, step, minlength):
    h = step / 4.0  # sampling distance
    P, cid, pos, L = _samplePaths(contours, h)
    if len(P) < 2:
        return []

    # points of the contours not reached by the next pass
    far = step * 1.05
    Q = _samplePaths(nextContours, h)[0]
    gap = _nearestDistance(P, Q, far) > far
    idx = numpy.flatnonzero(gap)
    if not len(idx):
        return []

    # pair them with the nearest point across the gap, take the midpoint
    width = 2.0 * step * 1.05
    grid = _Grid(P, width / 2.0)
    mids = []
    for n, near in grid.query(P[idx], 2):
        i = idx[n]
        d = numpy.hypot(*(P[near] - P[i]).T)
        # exclude the neighbourhood on the same contour (corners)
        along = numpy.abs(pos[near] - pos[i])
        along = numpy.minimum(along, L[cid[near]] - along)
        d[(cid[near] == cid[i]) & (along <= 2.0 * d)] = numpy.inf
        if len(d) and d.min() < width:
            mids.append((P[i] + P[near[numpy.argmin(d)]]) / 2.0)
    if not mids:
        return []
    M = numpy.array(mids)
    M = M[_inside(M, [P[cid == k] for k in range(len(L))])]  # safe for tool

    # drop the duplicates from the other side of the gap
    grid = _Grid(M, h)
    keep = numpy.ones(len(M), bool)
    for n, near in grid.query(M, 1):
        if keep[n]:
            close = near[(near > n)
                         & (numpy.hypot(*(M[near] - M[n]).T) < 0.7 * h)]
            keep[close] = False
    M = M[keep]

    # chain the points into lines, starting from line ends
    grid = _Grid(M, 2.5 * h)
    neighbours = [near[(near != n)
                       & (numpy.hypot(*(M[near] - M[n]).T) < 2.5 * h)]
                  for n, near in grid.query(M, 1)]
    left = numpy.ones(len(M), bool)
    paths = []
    while left.any():
        free = numpy.flatnonzero(left)
        n = free[numpy.argmin([left[neighbours[k]].sum() for k in free])]
        line = [n]
        left[n] = False
        while True:
            near = neighbours[line[-1]]
            near = near[left[near]]
            if not len(near):
                break
            n = near[numpy.argmin(numpy.hypot(*(M[near] - M[line[-1]]).T))]
            line.append(n)
            left[n] = False
        if len(line) < 2:
            continue
        path = Path("Medial")
        for a, b in zip(line, line[1:]):
            path.append(Segment(Segment.LINE, Vector(*M[a]), Vector(*M[b])))
        if path.length() >= minlength:  # ignore tiny bits
            paths.append(path.mergeLines(h / 10.0))
    return paths


# Sample closed paths every h: points, path index, position along the path
# and the path lengths
def _samplePaths(paths, h):
    pts, cid, pos, lens = [], [], [], []
    for k, path in enumerate(paths):
        s = 0.0
        for seg in path:
            length = seg.length()
            n = max(1, int(length / h))
            t = numpy.arange(n) / n
            if seg.type == Segment.LINE:
                x = seg.A[0] + (seg.B[0] - seg.A[0]) * t
                y = seg.A[1] + (seg.B[1] - seg.A[1]) * t
            else:
                phi = seg.startPhi + (seg.endPhi - seg.startPhi) * t
                x = seg.C[0] + seg.radius * numpy.cos(phi)
                y = seg.C[1] + seg.radius * numpy.sin(phi)
            pts.append(numpy.c_[x, y])
            cid.append(numpy.full(n, k))
            pos.append(s + length * t)
            s += length
        lens.append(s)
    if not pts:
        return numpy.empty((0, 2)), None, None, None
    return (numpy.concatenate(pts), numpy.concatenate(cid),
            numpy.concatenate(pos), numpy.array(lens))


# Even-odd point in polygons test for an array of points
def _inside(M, polygons):
    count = numpy.zeros(len(M), int)
    for poly in polygons:
        if len(poly) < 3:
            continue
        A, B = poly, numpy.roll(poly, -1, axis=0)
        for i in range(0, len(M), 256):
            X, Y = M[i:i + 256, :1], M[i:i + 256, 1:]
            cross = (A[:, 1] > Y) != (B[:, 1] > Y)
            with numpy.errstate(divide="ignore", invalid="ignore"):
                x = A[:, 0] + (Y - A[:, 1]) * (B[:, 0] - A[:, 0]) \
                    / (B[:, 1] - A[:, 1])
            count[i:i + 256] += numpy.count_nonzero(cross & (x > X), 1)
    return count % 2 == 1


# Group point indices by square cells: {cell: indices}
def _cells(points, cell):
    if not len(points):
        return {}
    keys = numpy.floor(points / cell).astype(int)
    unique, inverse = numpy.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.ravel()
    sort = numpy.argsort(inverse, kind="stable")
    bounds = numpy.searchsorted(inverse[sort], numpy.arange(len(unique) + 1))
    return {key: sort[bounds[n]:bounds[n + 1]]
            for n, key in enumerate(map(tuple, unique))}


# Distance from each of the points P to the nearest of the points Q, for the
# ones closer than cell (inf for the others)
def _nearestDistance(P, Q, cell, qcells=None):
    result = numpy.full(len(P), numpy.inf)
    if qcells is None:
        qcells = _cells(Q, cell)
    for key, mine in _cells(P, cell).items():
        near = [qcells.get((key[0] + dx, key[1] + dy))
                for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        near = [n for n in near if n is not None]
        if near:
            near = Q[numpy.concatenate(near)]
            d2 = ((P[mine][:, None, :] - near[None, :, :]) ** 2).sum(-1)
            result[mine] = numpy.sqrt(d2.min(1))
    return result


# Points bucketed in square cells, to find the near ones quickly
class _Grid:
    def __init__(self, points, cell):
        self.cell = cell
        self.cells = {}
        for n, key in enumerate(map(tuple, numpy.floor(points / cell).astype(int))):
            self.cells.setdefault(key, []).append(n)

    # yield (index, indices of points in the cells up to r cells around)
    def query(self, points, r):
        for n, (x, y) in enumerate(numpy.floor(points / self.cell).astype(int)):
            near = [k for dx in range(-r, r + 1) for dy in range(-r, r + 1)
                    for k in self.cells.get((x + dx, y + dy), ())]
            yield n, numpy.array(near, int)


# ----------------------------------------------------------------------------
# Put the G1 linking segments of one offset pass in front of the contours
# they lead to. The passes must stay in their order (and the contours in
# their direction): a contour cut before the passes outside of it would cut
# a full slot.
# ----------------------------------------------------------------------------
def linkLevel(paths):
    links = [p[0] for p in paths if p.name == "SegPath"]
    result = []
    for path in paths:
        if path.name == "SegPath":
            continue
        for link in links:
            if eq(link.B, path[0].A, EPSV):
                linked = Path(path.name)
                linked.append(link)
                linked.extend(path)
                path = linked
                links.remove(link)
                break
        result.append(path)
    return result


# ----------------------------------------------------------------------------
# Order the pieces (offset passes and medial lines) to keep the tool moves
# between them short. A piece may be cut once the pieces of the earlier
# passes next to it (within a stepover, the ones it was offset from) are
# cut, it doesn't have to wait for the whole pass on the other side of the
# pocket. Of the pieces that may be cut, take the one starting nearest to
# the tool.
# ----------------------------------------------------------------------------
def schedule(pieces, step):
    reach = step * 1.1
    points = [_samplePaths([path], step / 2.0)[0] for order, path in pieces]
    P = numpy.concatenate([pts for pts in points if len(pts)] or
                          [numpy.empty((0, 2))])
    owner = numpy.concatenate([numpy.full(len(pts), i)
                               for i, pts in enumerate(points)] or [[]])
    owner = owner.astype(int)
    order = numpy.array([o for o, path in pieces])
    cells = _cells(P, reach)
    after = [set() for p in pieces]  # pieces to be cut before each piece
    for key, mine in cells.items():
        near = [cells.get((key[0] + dx, key[1] + dy))
                for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        near = numpy.concatenate([n for n in near if n is not None])
        for i in numpy.unique(owner[mine]):
            cand = near[order[owner[near]] < order[i]]
            if not len(cand):
                continue
            pts = P[mine[owner[mine] == i]]
            d2 = ((pts[:, None, :] - P[cand][None, :, :]) ** 2).sum(-1)
            after[i].update(owner[cand[(d2 <= reach * reach).any(0)]].tolist())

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
                (pieces[i][1][0].A[0] - position[0]) ** 2
                + (pieces[i][1][0].A[1] - position[1]) ** 2, i))
        result.append(pieces[i][1])
        position = pieces[i][1][-1].B
        done.add(i)
        left.discard(i)
    return result


# ----------------------------------------------------------------------------
# Join consecutive paths: directly where one ends at the start of the next,
# otherwise with a straight cutting move instead of a retract, when that
# move is safe: it keeps the tool clearance from the walls (the original
# outer paths and islands) and runs through material already cleared
# (within a stepover of the toolpath cut so far), so it cuts no more than
# a normal pass.
# ----------------------------------------------------------------------------
def joinPaths(paths, walls, clearance, step):
    h = step / 4.0
    W = _samplePaths(walls, h / 2.0)[0]
    # coarse polygons are enough: near the walls the clearance check decides
    polygons = [_samplePaths([w], clearance / 2.0)[0] for w in walls]
    wallCells = _cells(W, clearance)
    cut = {}  # cells of the toolpath cut so far: list of point arrays

    def addCut(path):
        P = _samplePaths([path], step / 2.0)[0]
        keys, inverse = numpy.unique(numpy.floor(P / step).astype(int),
                                     axis=0, return_inverse=True)
        for n, key in enumerate(map(tuple, keys)):
            cut.setdefault(key, []).append(P[inverse.ravel() == n])

    def nearCut(x, y):
        cx, cy = int(x // step), int(y // step)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for C in cut.get((cx + dx, cy + dy), ()):
                    if numpy.min((C[:, 0] - x) ** 2 + (C[:, 1] - y) ** 2) \
                            <= (step * 1.05) ** 2:
                        return True
        return False

    def safeMove(A, B):
        n = max(2, int(numpy.hypot(B[0] - A[0], B[1] - A[1]) / h) + 1)
        t = numpy.linspace(0.0, 1.0, n)[:, None]
        X = numpy.array(A[:2]) + (numpy.array(B[:2]) - numpy.array(A[:2])) * t
        if not all(nearCut(x, y) for x, y in X):
            return False
        if not len(W):
            return True
        if not (_nearestDistance(X, W, clearance, wallCells)
                >= clearance * (1.0 - 1e-3)).all():
            return False
        return _inside(X, polygons).all()

    result = []
    for path in paths:
        if result and eq(result[-1][-1].B, path[0].A, EPSV):
            result[-1].extend(path)
        elif result and safeMove(result[-1][-1].B, path[0].A):
            result[-1].append(
                Segment(Segment.LINE, result[-1][-1].B, path[0].A))
            result[-1].extend(path)
        else:
            result.append(Path(path.name))
            result[-1].extend(path)
        addCut(path)
    return result


class PocketIsland:
    def __init__(
        self,
        pathlist,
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
        depth,
        app,
        islandslist=[],
    ):
        self.outpaths = pathlist
        self.islands = islandslist
        self.diameter = diameter
        self.stepover = stepover
        self.RecursiveDepth = RecursiveDepth
        self.ProfileDir = ProfileDir
        self.CutDir = CutDir
        self.AdditionalCut = float(AdditionalCut)
        self.Overcuts = bool(Overcuts)
        self.CustomRecursiveDepth = CustomRecursiveDepth
        self.childrenIslands = []
        self.childrenOutpath = []
        self.fullpath = []
        self.depth = depth
        self.islandG1SegList = Path("islandG1SegList")
        self.outPathG1SegList = Path("outPathG1SegList")
        self.ignoreIslands = ignoreIslands
        self.allowG1 = allowG1
        self.app = app
        maxdepthchoice = {
            "Single profile": 0,
            "Custom offset count": int(self.CustomRecursiveDepth - 1),
            # until nothing is left, the limit only guards against a
            # geometry problem that never converges
            "Full pocket": 100000,
        }
        profileDirChoice = {"inside": 1.0, "outside": -1.0}
        cutDirChoice = {False: 1.0, True: -1.0}
        self.selectCutDir = cutDirChoice.get(self.CutDir, 1.0)
        self.profiledir = profileDirChoice.get(self.ProfileDir, 1.0)
        if self.RecursiveDepth == "Full pocket":
            # to avoid making full pockets, with full recursive depth,
            # outside the path
            self.profiledir = 1.0
        maxdepth = maxdepthchoice.get(self.RecursiveDepth, 0)
        if depth > maxdepth:
            return None
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> eliminateOutsideIslands",
            True,
        )
        self.eliminateOutsideIslands()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> inoutprofile",
            True,
        )
        self.inoutprofile()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> removeOutofProfileLinkingSegs",
            True,
        )
        self.removeOutofProfileLinkingSegs()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> intersect",
            True,
        )
        self.intersect()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> removeOutOfProfile",
            True,
        )
        self.removeOutOfProfile()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> removeInsideIslands",
            True,
        )
        self.removeInsideIslands()
        self.app.setStatus(
            _("Generate pocket path")
            + " - depth:"
            + str(self.depth + 1)
            + " -> getNewPathAndIslands",
            True,
        )
        self.getNewPathAndIslands()
        self.getPaths()

    def eliminateOutsideIslands(self):
        self.insideIslandList = []
        for island in self.islands:
            for path in self.outpaths:
                if island.isPathInside(path) >= 0:
                    self.insideIslandList.append(island)

    def inoutprofile(self):
        if self.depth == 0:
            self.offset = -self.diameter / 2.0 + self.AdditionalCut
            self.offsetLastPass = self.offset
        else:
            self.offset = -self.diameter * self.stepover
            self.offsetLastPass = -min(
                self.diameter * self.stepover / 2.0, self.diameter * 0.49
            )
        self.OutOffsetPathList = []
        for path in self.outpaths:
            p1 = p2 = None
            if len(path) > 0:
                p1 = path[0].A
            if self.depth == 0:
                path.directionSet(self.selectCutDir * float(self.profiledir))
            direct = path.direction()
            opathCopy = path.offset(self.profiledir
                                    * self.offset
                                    * float(direct))
            opathCopy.intersectSelf()
            opathCopy.removeExcluded(path, abs(self.offset))
            if (
                len(opathCopy) > 0
            ):  # there remains some path after full offset : not the last pass
                opath = path.offset(self.profiledir
                                    * self.offset
                                    * float(direct))
                offset = self.offset
            # nothing remaining after the last pass => apply offsetLastPass
            else:
                opath = path.offset(
                    self.profiledir * self.offsetLastPass * float(direct)
                )
                offset = self.offsetLastPass
            opath.intersectSelf()
            if len(opath) > 0:
                opath.removeExcluded(path, abs(offset))
            # keep the arcs: an arc flattened to a line would be offset to
            # two new arcs by the next pass, doubling the lines every pass
            opath.removeZeroLength(abs(self.diameter) / 100.0,
                                   abs(self.diameter) / 2000.0)
            if self.depth == 0 and self.Overcuts:
                opath.overcut(self.profiledir * self.offset * float(direct),
                              path)
            if len(opath) > 0:
                p2 = opath[0].A
                self.OutOffsetPathList.append(opath)
                if self.depth > 0 and p1 is not None:
                    self.outPathG1SegList.append(Segment(Segment.LINE, p1, p2))
        self.islandOffPaths = []
        for island in self.insideIslandList:
            p3 = p4 = None
            if len(island) > 0:
                p3 = island[0].A
            if self.depth == 0:
                island.directionSet(-self.selectCutDir
                                    * float(self.profiledir))
            direct = island.direction()
            offIsl = island.offset(-self.profiledir
                                   * self.offset
                                   * float(direct))
            offIsl.intersectSelf()
            if len(offIsl) > 0:
                offIsl.removeExcluded(island, abs(self.offset))
            offIsl.removeZeroLength(abs(self.diameter) / 100.0,
                                    abs(self.diameter) / 2000.0)
            if len(offIsl) > 0:
                p4 = offIsl[0].A
            if self.depth > 0 and p3 is not None and p4 is not None:
                self.islandG1SegList.append(Segment(Segment.LINE, p3, p4))
            if self.depth == 0 and self.Overcuts:
                offIsl.overcut(-self.profiledir * self.offset * float(direct),
                               island)
            self.islandOffPaths.append(offIsl)

    def removeOutofProfileLinkingSegs(self):
        self.tmpoutG1 = deepcopy(self.outPathG1SegList)
        self.tmpinG1 = deepcopy(self.islandG1SegList)
        for i, seg in enumerate(self.outPathG1SegList):
            for path in self.islandOffPaths:
                # outseg inside offsetislands =>pop
                inside = path.isSegInside(seg) == 1
                if inside and seg in self.tmpoutG1:
                    self.tmpoutG1.remove(seg)
        for i, seg in enumerate(self.islandG1SegList):
            for path in self.OutOffsetPathList:
                outside = (
                    path.isSegInside(seg) < 1
                )  # inseg outside offsetOutpaths => pop
                if outside and seg in self.tmpinG1:
                    self.tmpinG1.remove(seg)
        self.outPathG1SegList = self.tmpoutG1
        self.islandG1SegList = self.tmpinG1

    def intersect(self):
        self.IntersectedIslands = []
        for island in self.islandOffPaths:
            for path in self.OutOffsetPathList:
                path.intersectPath(island)
                island.intersectPath(path)
            for island2 in self.islandOffPaths:
                island.intersectPath(island2)
            self.IntersectedIslands.append(island)

    def removeOutOfProfile(self):
        self.NewPaths = []
        newoutpath = Path("path")
        for path in self.OutOffsetPathList:
            for seg in path:
                newoutpath.append(seg)
        for OutoffsetPath in self.OutOffsetPathList:
            for path in self.IntersectedIslands:
                for seg in path:
                    inside = not OutoffsetPath.isSegInside(seg) == -1
                    if inside:
                        newoutpath.append(seg)
        purgednewoutpath = newoutpath.split2contours()  # list of paths
        self.NewPaths.extend(purgednewoutpath)

    def removeInsideIslands(self):
        self.CleanPath = []
        cleanpath = Path("Path")
        for path in self.NewPaths:
            for seg in path:
                inside = False
                for island in self.IntersectedIslands:
                    issegin = island.isSegInside(seg) == 1
                    if issegin:
                        if seg not in island:
                            inside = True
                            break
                if not inside:
                    cleanpath.append(seg)
        cleanpath = cleanpath.split2contours()
        self.CleanPath.extend(cleanpath)

    def getNewPathAndIslands(self):
        if len(self.CleanPath) == 1:
            self.childrenOutpath = self.CleanPath
        else:
            for elt in self.CleanPath:  # List of paths
                for elt2 in self.CleanPath:
                    ins = elt2.isPathInside(elt) == 1
                    ident = elt2.isidentical(elt)
                    addedelt2 = elt2 in self.childrenIslands
                    if ins and not ident and not addedelt2:
                        self.childrenIslands.append(elt2)
            for elt in self.CleanPath:  # List of paths
                for elt2 in self.CleanPath:
                    if (
                        elt2 not in self.childrenIslands
                        and elt2 not in self.childrenOutpath
                    ):
                        self.childrenOutpath.append(elt2)

    def getPaths(self):
        if len(self.CleanPath) > 0:
            if len(self.islandG1SegList) > 0:
                self.outPathG1SegList.extend(self.islandG1SegList)
            if self.allowG1 and len(self.outPathG1SegList) > 0:
                for seg in self.outPathG1SegList:
                    path = Path("SegPath")
                    path.append(seg)
                    self.CleanPath.append(path)
            self.fullpath.extend(self.CleanPath)
        return self.CleanPath

    def getfullpath(self):
        return self.fullpath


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
