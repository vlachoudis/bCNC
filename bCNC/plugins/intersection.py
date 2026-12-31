# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

from copy import deepcopy
from math import (
    cos,
    sin,
)

from bpath import EPS, Path, Segment, eq
from GCode import STALE_OPS, Block
from ToolsPage import Plugin

__author__ = "@harvie Tomas Mudrunka"
# __email__  = ""

__name__ = _("Intersection")
__version__ = "0.0.1"


class Tool(Plugin):
    __doc__ = _(
        """Intersection of two shapes"""
    )  # <<< This comment will be show as tooltip for the ribbon button

    def __init__(self, master):
        Plugin.__init__(self, master, "Intersection")
        # Helical_Descent: is the name of the plugin show in the tool ribbon button
        # <<< This is the name of png file used as icon for the ribbon button. It will be search in the "icons" subfolder
        self.icon = "intersection"
        self.group = "Development"  # <<< This is the name of group that plugin belongs
        self.oneshot = True
        # Here we are creating the widgets presented to the user inside the plugin
        # Name, Type , Default value, Description
        self.variables = [  # <<< Define a list of components for the GUI
            (
                "name",
                "db",
                "",
                _("Name"),
            ),  # used to store plugin settings in the internal database
        ]
        self.buttons.append(
            "exe"
        )  # <<< This is the button added at bottom to call the execute method below

    # ----------------------------------------------------------------------
    # This method is executed when user presses the plugin execute button
    # ----------------------------------------------------------------------
    def execute(self, app):
        bids = app.editor.getSelectedBlocks()[:2]
        sources = [app.gcode.blocks[bid] for bid in bids]

        # every shape of the first block with every one of the second
        xnewislands = []
        for xbasepath in app.gcode.toPath(bids[0]):
            for xislandpath in app.gcode.toPath(bids[1]):
                xbasepath.intersectPath(xislandpath)
                xislandpath.intersectPath(xbasepath)
                xnewisland = self.pathBoolIntersection(xislandpath, xbasepath)
                if xnewisland:
                    xnewislands.append(xnewisland)
        if not xnewislands:
            app.setStatus(_("Intersect: the paths do not intersect"))
            return

        block = Block(sources[0].name())
        block.addOperation("intersect", STALE_OPS)
        block.extend(app.gcode.fromPath(xnewislands))

        active = app.activeBlock()
        self.replaceBlocks(app, sources, [block], "Intersect", active)
        app.setStatus(_("Generated: Intersect"))  # <<< feed back result

    ##############################################

    def pol2car(self, r, phi, a=[0, 0]):
        return [round(a[0] + r * cos(phi), 4), round(a[1] + r * sin(phi), 4)]

    def findSegment(self, path, A, B):  # FIXME: not used for now...
        for seg in path:
            if seg.A == A and seg.B == B:
                return seg
            elif seg.A == B and seg.B == A:
                seg.invert()
                return seg
            else:
                return Segment(1, A, B)

    def findSubpath(self, path, A, B):
        path = deepcopy(path)
        newpath = self._findSubpath(path, A, B)
        if newpath is None:
            path.invert()
            newpath = self._findSubpath(path, A, B)
        return newpath

    def _findSubpath(self, path, A, B):
        print("finding", A, B)

        sub = None
        for i in range(0, len(path) * 2):  # iterate twice with wrap around
            j = i % len(path)
            seg = path[j]

            if eq(seg.A, A):
                sub = Path("subp")
            print("seg", sub is None, seg)
            if sub is not None:
                sub.append(seg)
            if eq(seg.B, B):
                break

        print("found", sub)
        return sub

    def pathBoolIntersection(self, basepath, islandpath):
        # find first intersecting segment
        first = None
        for i, segment in enumerate(islandpath):
            if basepath.isInside(segment.midPoint()):
                first = i
        if first is None:
            print("not intersecting paths")
            return None

        # generate intersected path
        newisland = Path("new")
        A = None
        for i in range(first, 2 * len(islandpath) + first):
            j = i % len(islandpath)
            segment = islandpath[j]
            if segment.length() < EPS:
                continue  # ignore zero length segments
            if not basepath.isInside(segment.midPoint()):
                if A is None:
                    A = segment.A
            else:
                if A is not None:
                    newisland.extend(self.findSubpath(basepath, A, segment.A))
                    print("new", newisland)
                    A = None
                newisland.append(segment)
        print("new2", newisland)
        return newisland
