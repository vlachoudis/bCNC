# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import re
from copy import copy
from itertools import takewhile
from math import ceil, radians, tan

from bmath import Vector
from bpath import eq
from CNC import CNC
from GCode import CUT_HERE, HELICAL_DONE, HELICAL_START, Block
from ToolsPage import Plugin, run_on_selection

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"


# T3 M6, also commented out
TOOLCHANGE = re.compile(r"[;\s]*T\d+\s*M0*6(?![\d.])", re.I)


# Segments of the marked helical entry of the path, None without the marks
def helical_entry(path):
    if HELICAL_START in path[0].marks:
        return list(takewhile(lambda s: HELICAL_DONE not in s.marks, path))


def cut_path(
    gcode,
    newblock,
    path,
    z,
    depth,
    stepz,
    helix=False,
    helixBottom=True,
    ramp=0,
    islandPaths=[],
    exitpoint=None,
    springPass=False,
    zigzag=True,
    entryAngle=0,
):
    closed = path.isClosed()
    entry = True
    exit_ = False

    # Calculate ramp
    if ramp > 0:
        # angle, an open path descends a half of the step in each direction
        ramp = (stepz if closed else stepz / 2) / tan(radians(ramp))
    if ramp < 0:
        ramp = abs(ramp)  # absolute
    if ramp == 0:
        ramp = None  # No ramp

    # Marked helical entry: repeated down to the pass, then once more flat
    laps = helical_entry(path)
    if laps is not None:
        helix = zigzag = False
    if laps:
        closed = False  # each pass has to start above the material
        lap = sum(segment.length() for segment in laps)
        count = ceil(stepz / tan(radians(entryAngle)) / lap)
        ramp = count * lap
        path[0].marks = ()
        path[:0] = [copy(segment) for _i in range(count) for segment in laps]
        path[0].marks = (HELICAL_START,)

    # Calculate exit point for thread milling
    centr = Vector(path.center())
    if exitpoint == 1:
        exitpoint = centr
    elif exitpoint == -1:
        exitpoint = path[-1].B + (path[-1].B - centr)
    else:
        exitpoint = None

    # Mark in which island we are inside
    if islandPaths:
        for island in reversed(islandPaths):
            path.intersectPath(island)
        for island in reversed(islandPaths):
            path.markInside(island, island._inside)

    # Decide if doing additional "appendix" passes after loop
    # (eg.: spring pass or helixbottom)
    appendix = False
    if (springPass and closed) or (helix and helixBottom):
        appendix = True

    # iterate over depth passes:
    retract = True
    while (z - depth) > 1e-7:
        # Go one step lower
        z = max(z - stepz, depth)

        # Detect last pass of loop
        if abs(z - depth) < 1e-7 and not appendix:
            exit_ = True

        # Flat cuts:
        if not helix:
            newblock.append(f"(pass {z:f})")
            if zigzag or closed:  # a closed path ends where it starts
                gcode.fromPath(
                    path,
                    newblock,
                    z,
                    retract,
                    True,
                    exit_,
                    exitpoint=exitpoint
                )
                if not closed:
                    path.invert()
            else:
                gcode.fromPath(
                    path,
                    newblock,
                    z,
                    True,
                    True,
                    exit_,
                    z + stepz if laps else z,
                    ramp,
                    exitpoint=exitpoint
                )

        # Helical/Ramp cuts:
        else:
            if helixBottom:
                exit_ = False

            if closed:
                newblock.append(
                    f"(pass {z + stepz:f} to {z:f})")
                gcode.fromPath(
                    path,
                    newblock,
                    z,
                    retract,
                    entry,
                    exit_,
                    z + stepz,
                    ramp,
                    exitpoint=exitpoint,
                )
            else:
                # Cut open path back and forth while descending
                newblock.append(
                    f"(pass {z + stepz:f} to {z + stepz / 2:f})")
                gcode.fromPath(
                    path,
                    newblock,
                    z + stepz / 2,
                    retract,
                    entry,
                    False,
                    z + stepz,
                    ramp,
                    exitpoint=exitpoint,
                )
                path.invert()
                newblock.append(f"(pass {z + stepz / 2:f} to {z:f})")
                gcode.fromPath(
                    path,
                    newblock,
                    z,
                    False,
                    False,
                    exit_,
                    z + stepz / 2,
                    ramp,
                    exitpoint=exitpoint,
                )
                path.invert()

        retract = False
        entry = False

    # Do appendix passes like spring pass or helixbottom
    if appendix:
        if springPass and closed:
            ramp = None  # Do not truncate pass when inverting direction
            path.invert()
            if not closed:
                retract = True
                entry = True
            newblock.append(f"(pass {z:f} spring)")
        else:
            newblock.append(f"(pass {z:f} bottom)")

        gcode.fromPath(
            path,
            newblock,
            z,
            retract,
            entry,
            True,
            exitpoint=exitpoint,
            truncate=ramp,
        )

    return newblock


def apply_cut(
    gcode,
    items,
    depth=None,
    stepz=None,
    surface=None,
    feed=None,
    feedz=None,
    cutFromTop=False,
    helix=False,
    helixBottom=True,
    ramp=0,
    islandsLeave=False,
    islandsCut=False,
    islandsSelectedOnly=True,
    exitpoint=None,
    springPass=False,
    islandsCompensate=False,
    zigzag=True,
    entryAngle=0,  # degrees, of the marked helical entries
    inplace=None,  # see GCode.operationLinesUndo
):
    if surface is None:
        surface = gcode.cnc["surface"]
    if stepz is None:
        stepz = gcode.cnc["stepz"]
    if depth is None:  # the bottom of the stock
        depth = gcode.cnc["surface"] - gcode.cnc["thickness"]

    # Test if cutting within stock boundaries
    if surface > gcode.cnc["surface"]:
        return _(
            "ERROR: Starting cut height is higher than stock surface. "
            "Please change stock surface in Tools->Stock or cut depth."
        )
    if (
        depth < gcode.cnc["surface"] - gcode.cnc["thickness"]
        or depth > gcode.cnc["surface"]
    ):
        return _(
            "ERROR: Cut depth {:g} outside stock surface: {:g} .. {:g}\n"
            "Please change stock surface in Tools->Stock or cut depth."
        ).format(depth, gcode.cnc["surface"],
                 gcode.cnc["surface"] - gcode.cnc["thickness"])

    # Determine operation block name
    if abs(depth - (gcode.cnc["surface"] - gcode.cnc["thickness"])) < 1e-7:
        opname = "cut"
        if helix:
            opname = "helicut"
    else:
        opname = f"cut:{depth:g}"
        if helix:
            opname = f"helicut:{depth:g}"

    stepz = abs(stepz)

    # Get list of islands and remove them from items
    islands = []
    islandPaths = []
    compensated = []  # islands to offset for cutter radius

    # Paths of block, offset for cutter radius in case of compensated island,
    # so the same path is left uncut around and cut as island contour
    def blockPaths(bid):
        paths = gcode.toPath(bid)
        if bid in compensated:
            paths = [p.offsetClean(CNC.vars["diameter"] / 2)[0] for p in paths]
        return paths

    if islandsLeave:
        for bid, block in enumerate(gcode.blocks):
            if islandsSelectedOnly and bid not in items:
                continue
            if block.operationTest("island"):
                islands.append(bid)
                # determine island height, the higher of minz and
                # thick above the cut depth
                heights = []
                if block.operationGet("minz") is not None:
                    heights.append(float(block.operationGet("minz")))
                if block.operationGet("thick") is not None:
                    heights.append(depth + float(block.operationGet("thick")))
                islz = max(heights, default=gcode.cnc["safe"])
                # determine if we should offset island
                # (tabs are always offset)
                if islandsCompensate or block.operationTest("tab"):
                    compensated.append(bid)
                # load island paths
                for islandPath in blockPaths(bid):
                    islandPath._inside = islz
                    islandPaths.append(islandPath)

    # Remove islands from paths to cut if not requested
    # TODO: maybe also remove all islands with "tab" tag
    if not islandsCut and islands:
        for island in islands:
            if island in items:
                items.remove(island)
    # Check if there are any paths left
    if not items:
        return _("You must select toolpaths along with islands!")

    items = [bid for bid in items
             if gcode.blocks[bid].name() not in ("Header", "Footer")]
    paths = {bid: blockPaths(bid) for bid in items}
    for bid in items:
        for entry in filter(None, map(helical_entry, paths[bid])):
            if not eq(entry[0].A, entry[-1].B):
                return _("ERROR: Block '{}': the helical entry has to end "
                         "where it starts").format(gcode.blocks[bid].name())
            if not entryAngle > 0:
                return _("ERROR: Block '{}' has a helical entry, please set "
                         "the ramp angle of Cut above 0"
                         ).format(gcode.blocks[bid].name())

    # override temporarily the feed if needed
    if feed is not None:  # swap feed with cnc[cutfeed]
        gcode.cnc["cutfeed"], feed = feed, gcode.cnc["cutfeed"]
    if feedz is not None:
        gcode.cnc["cutfeedz"], feedz = feedz, gcode.cnc["cutfeedz"]

    results = []
    for bid in items:
        block = gcode.blocks[bid]
        newblock = Block(block.name())

        # Do not apply islands on islands:
        islandPathsClean = islandPaths
        if bid in items and bid in islands:
            islandPathsClean = []

        for path in paths[bid]:
            if newblock and path.cutHere:
                newblock.append(CUT_HERE)
            z0 = surface + stepz if cutFromTop else surface
            cut_path(
                gcode,
                newblock,
                path,
                z0,
                depth,
                stepz,
                helix,
                helixBottom,
                ramp,
                islandPathsClean,
                exitpoint,
                springPass,
                zigzag,
                entryAngle,
            )
        if newblock and TOOLCHANGE.match(block[0]):
            newblock.insert(0, block[0])
        results.append((bid, newblock))

    undoinfo, selection = gcode.operationLinesUndo(results, opname, inplace)
    gcode.addUndo(undoinfo)

    # restore feed
    if feed is not None:
        gcode.cnc["cutfeed"] = feed
    if feedz is not None:
        gcode.cnc["cutfeedz"] = feedz

    return selection



# -----------------------------------------------------------------------------
def run_cut(app, *args, **kwargs):
    return run_on_selection(app, apply_cut, *args, **kwargs)


class Tool(Plugin):
    __doc__ = _("Cut for the full stock thickness selected code")

    def __init__(self, master):
        Plugin.__init__(self, master, "Cut")
        self.icon = "milling"
        self.group = "CAM-core-big"
        self.order = 10
        self.variables = [
            ("name", "db", "", _("Name")),
            ("", "sep", "", _("Depth")),
            ("surface", "mm", "", _("Surface Z")),
            ("depth", "mm", "", _("Target Depth")),
            ("stepz", "mm", "", _("Depth Increment")),
            ("", "sep", "", _("Feeds")),
            ("feed", "mm", "", _("Feed")),
            ("feedz", "mm", "", _("Plunge Feed")),
            ("", "sep", "", _("Strategy")),
            (
                "strategy",
                "flat,helical+bottom,helical,ramp",
                "helical+bottom",
                _("Cutting strategy"),
            ),
            (
                "zigzag",
                "bool",
                True,
                _("Zigzag"),
                _(
                    "Flat strategy: cut open paths back and forth without "
                    + "retracting. Unchecked, every pass of an open path "
                    + "retracts and cuts in the same direction (keeps climb "
                    + "or conventional milling)."
                ),
            ),
            (
                "rampangle",
                "float",
                3.0,
                _("Ramp angle"),
                _(
                    "Descent angle in degrees (about 1 to 5 for metals, see "
                    + "the datasheet of the tool). Used by the ramp strategy, "
                    + "and by paths with a marked helical entry (from "
                    + "Adaptive) with any strategy. "
                    + "Negative = absolute ramp length (you probably don't "
                    + "need this). The ramp is at most one loop of the path "
                    + "long, and not shorter than its first segment."
                ),
            ),
            ("cutFromTop", "bool", False, _("First cut at surface height")),
            (
                "spring",
                "bool",
                False,
                _("Spring pass"),
                _(
                    "Do the last cut once more in opposite direction. "
                    + "Helix bottom is disabled in such case."
                ),
            ),
            (
                "exitpoint",
                "on path,inside,outside",
                "on path",
                _("Exit strategy (useful for threads)"),
                _(
                    "You should probably always use 'on path', unless "
                    + "you are threadmilling!"
                ),
            ),
            ("", "sep", "", _("Islands")),
            ("islandsLeave", "bool", True, _("Leave islands uncut")),
            (
                "islandsSelectedOnly",
                "bool",
                True,
                _("Only leave selected islands uncut"),
            ),
            (
                "islandsCompensate",
                "bool",
                False,
                _("Compensate islands for cutter radius"),
                _(
                    "Add additional margin/offset around islands to "
                    + "compensate for endmill radius. This is automatically "
                    + "done for all islands if they are marked as tabs."
                ),
            ),
            ("islandsCut", "bool", True, _("Cut contours of selected islands")),
        ]
        self.buttons.append("exe")
        self.commands = {"CUT": self.cmdline}
        self.help = "\n".join([
            "Cut selected toolpath into Z depth of stock material.",
            "",
            "For short paths, you should probably use helical cut with "
            + "bottom.",
            "For long toolpaths and pocketing you should use ramp cut "
            + "(angle around 3).",
            "Also there's classic flat cuting strategy, but that will lead to "
            + "plunging straight down to material, which is not really "
            + "desirable (especially when milling harder materials).",
            "",
            "Paths with a marked helical entry (from Adaptive) don't use the "
            + "strategy: in each pass the entry is repeated down to the "
            + "depth at the ramp angle, then the whole path is cut flat.",
            "",
            "If you have generated tabs and want them to be left uncut, you "
            + "should check \"leave islands\" and uncheck "
            + "\"cut contours of islands\"",
            "If you want islands to get finishing pass, cou can use "
            + "\"cut contours of selected islands\" or cut them "
            + "individually afterwards.",
        ])

    # CUT [depth] [step] [surface] [feed] [feedz]
    def cmdline(self, app, args, oline=None):
        p = []
        for i in range(1, 6):
            try:
                p.append(float(args[i]))
            except Exception:
                p.append(None)
        run_cut(app, *p, entryAngle=self["rampangle"] or 0)
        app.setStatus(_("CUT selected paths"))

    def execute(self, app):
        surface = self.fromMm("surface", None)
        depth = self.fromMm("depth", None)
        step = self.fromMm("stepz", None)

        try:
            feed = self.fromMm("feed", None)
        except Exception:
            feed = None
        try:
            feedz = self.fromMm("feedz", None)
        except Exception:
            feedz = None

        strategy = self["strategy"]
        cutFromTop = self["cutFromTop"]
        springPass = self["spring"]

        islandsLeave = self["islandsLeave"]
        islandsCut = self["islandsCut"]
        islandsSelectedOnly = self["islandsSelectedOnly"]
        islandsCompensate = self["islandsCompensate"]

        helix = strategy in ["helical+bottom", "helical", "ramp+bottom", "ramp"]

        entryAngle = self["rampangle"] or 0
        ramp = entryAngle if strategy in ["ramp+bottom", "ramp"] else 0
        if ramp < 0:
            ramp = self.master.fromMm(ramp)

        helixBottom = strategy in ["helical+bottom", "ramp+bottom", "ramp"]

        exitpoint = self["exitpoint"]
        if exitpoint == "inside":
            exitpoint = 1
        elif exitpoint == "outside":
            exitpoint = -1
        else:
            exitpoint = None

        run_cut(
            app,
            depth,
            step,
            surface,
            feed,
            feedz,
            cutFromTop,
            helix,
            helixBottom,
            ramp,
            islandsLeave,
            islandsCut,
            islandsSelectedOnly,
            exitpoint,
            springPass,
            islandsCompensate,
            zigzag=self["zigzag"],
            entryAngle=entryAngle,
        )
        app.setStatus(_("CUT selected paths"))
