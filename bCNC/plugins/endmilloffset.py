# Author: @DodoLaSaumure Pierre KLein
# Date: 9 feb 2021

from copy import copy, deepcopy

import numpy
from tkinter import messagebox

from bmath import Vector
from bpath import EPSV, Path, Segment, eq
from ToolsPage import Plugin

__author__ = "@DodoLaSaumure  (Pierre Klein)"

__name__ = _("Offset")
__version__ = "0.0.3"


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
        def offsetPass(outpaths, islands, depth, overcuts, step=stepover):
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
                step,
                depth,
                app,
                islands,
            )

        # One offset pass per PocketIsland, each working on the paths and
        # islands left by the previous one, until nothing is left to cut
        pieces = []  # (order, path, original contour or None)
        depth = 0
        outpaths, islands = outpathslist, islandslist
        previous = None  # contours of the previous pass
        while True:
            MyPocket = offsetPass(outpaths, islands, depth, Overcuts)
            level = MyPocket.getfullpath()
            contours = [p for p in getattr(MyPocket, "CleanPath", [])
                        if p.name != "SegPath"]
            if previous and RecursiveDepth == "Full pocket":
                # Where two fronts met, their offsets cancelled each other
                # out and left a gap up to two stepovers wide between the
                # previous contours: clear it with the same pass at half
                # the stepover, where the full one is missing
                half = offsetPass(outpaths, islands, depth, False,
                                  stepover / 2.0)
                pieces.extend(
                    (2 * depth - 1, path, None)
                    for path in halfPassGaps(
                        [p for p in getattr(half, "CleanPath", [])
                         if p.name != "SegPath"],
                        contours, diameter * stepover, diameter))
            if not level:
                break
            pieces.extend(
                (2 * depth, path, original)
                for path, original in (linkLevel(level) if allowG1 else
                                       [(p, p) for p in level]))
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


# ----------------------------------------------------------------------------
# Parts of the half stepover pass farther than 3/4 of a stepover from the
# next full pass: there the full offsets of two fronts cancelled each other
# out. Exact distances to the segments of the next pass; the half pass is
# split into pieces of at most half a stepover (arcs stay arcs) to decide.
# ----------------------------------------------------------------------------
def halfPassGaps(half, nextContours, step, minlength):
    far = 0.75 * step
    segments = [seg for path in nextContours for seg in path]
    boxes = numpy.array([
        (min(seg.A[0], seg.B[0]), max(seg.A[0], seg.B[0]),
         min(seg.A[1], seg.B[1]), max(seg.A[1], seg.B[1]))
        if seg.type == Segment.LINE else
        (seg.C[0] - seg.radius, seg.C[0] + seg.radius,
         seg.C[1] - seg.radius, seg.C[1] + seg.radius)
        for seg in segments]).reshape(-1, 4)

    def isFar(P):
        near = numpy.flatnonzero(
            (boxes[:, 0] - far < P[0]) & (P[0] < boxes[:, 1] + far)
            & (boxes[:, 2] - far < P[1]) & (P[1] < boxes[:, 3] + far))
        return all(segments[k].distance(P) >= far for k in near)

    result = []
    for path in half:
        runs = []
        current = None
        for seg in path:
            for piece in _splitSegment(seg, step / 2.0):
                if isFar(piece.midPoint()):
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


# Split a segment into equal pieces of at most maxlen
def _splitSegment(seg, maxlen):
    n = max(1, int(seg.length() / maxlen) + 1)
    rest = copy(seg)  # shallow: keep the tag (made from) as is
    for k in range(n, 1, -1):
        second = rest.split(rest.distPoint(rest.length() / k))
        if second is None:
            break
        yield rest
        rest = second
    yield rest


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
        original = path
        for link in links:
            if eq(link.B, path[0].A, EPSV):
                linked = Path(path.name)
                linked.append(link)
                linked.extend(path)
                path = linked
                links.remove(link)
                break
        result.append((path, original))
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
            for seg in opath:
                seg.tag = path  # made from: tells the order of cutting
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
            for seg in offIsl:
                seg.tag = island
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
