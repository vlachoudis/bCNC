# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

import math

from CNC import CNC
from ToolsPage import Plugin, run_on_selection
from Utils import N_

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"

__name__ = _("Drill")
__version__ = "0.3"

# Where the holes go, the "Holes at" choices
MODES = ("center", "start", "vertices", "spacing", "spacing centered",
         "count")
EPS = 1e-7


# ----------------------------------------------------------------------
# Distances along a path of length to drill at. A closed path ends where
# it starts, the end is never drilled again.
# ----------------------------------------------------------------------
def distances(mode, length, closed, distance=None, number=0):
    if mode == "count":
        # evenly spaced, open path: from the start to the end
        step = length / (number if closed else max(number - 1, 1))
        return [i * step for i in range(number)]
    # spacing: from the start, or centered, the rest split on both ends
    s = math.fmod(length, distance) / 2.0 if mode == "spacing centered" \
        else 0.0
    end = length - EPS if closed else length + EPS
    result = []
    while s < end:
        result.append(s)
        s += distance
    return result


# ----------------------------------------------------------------------
# (x, y) of the holes along a path
# ----------------------------------------------------------------------
def pathHoles(path, mode, distance=None, number=0):
    if mode == "center":
        return [path.center()]
    if mode == "vertices":
        points = [segment.A for segment in path]
        if not path.isClosed():
            points.append(path[-1].B)
    else:
        points = [path.distPoint(s) for s in distances(
            mode, path.length(), path.isClosed(), distance, number)]
    return [(P[0], P[1]) for P in points]


# ----------------------------------------------------------------------
# Drill the selected blocks, in place. mode is one of MODES; blocks of
# holes only (Excellon, DXF points) are drilled at their holes in any
# mode. In laser cutter mode each hole is a laser pulse of power (S, the
# current one if None) for dwell seconds.
# ----------------------------------------------------------------------
def apply_drill(
    gcode,
    items,
    depth=None,
    peck=None,
    dwell=None,
    mode="center",
    distance=None,
    number=0,
    power=None,
    inplace=None,  # see GCode.operationLinesUndo
):
    surface = gcode.cnc["surface"]
    bottom = surface - gcode.cnc["thickness"]
    if depth is None:
        depth = bottom
    if depth > surface:
        return _(
            "ERROR: Drill depth {:g} above the stock surface {:g}.\n"
            "Please change stock surface in Tools->Stock or drill depth."
        ).format(depth, surface)
    if abs(depth - bottom) < EPS:
        opname = "drill"
    else:
        opname = f"drill:{depth:g}"
    if mode not in MODES:
        return _("Unknown drill mode {}").format(mode)
    # pecks go down from the surface, a negative one never got deeper
    if peck is not None and peck < 0.0:
        return _("Invalid peck depth value of {:g}, it should be greater "
                 "than zero.").format(peck)
    # 0 or less never advanced along the path and froze bCNC (#1406, #1411)
    if mode.startswith("spacing") and not (distance and distance > 0.0):
        return _("Spacing of the holes must be greater than zero.")
    number = number or 0
    if mode == "count" and number < 1:
        return _("Invalid number of holes {}, it should be positive.").format(
            number)

    def drillHole(lines):
        if CNC.lasercutter:
            # A laser pulse in place. GRBL laser mode fires only in G1/2/3
            # (zero power in G0 and with M4 at standstill), and turns it on
            # without a move when M3 comes with G1
            on = "g1 m3"
            if power:
                on += f" {gcode.fmt('s', power)}"
            lines.append(on)
            if dwell:
                lines.append(f"g4 {gcode.fmt('p', dwell)}")
            lines.append("m5")
            return
        # pecks from the surface, the last one to depth; no peck: one pass
        z = surface
        while True:
            z = max(z - peck, depth) if peck else depth
            lines.append(CNC.zenter(z))
            if dwell:  # at the bottom
                lines.append(f"g4 {gcode.fmt('p', dwell)}")
            lines.append(CNC.zsafe())
            if dwell and peck:  # at lifted height
                lines.append(f"g4 {gcode.fmt('p', dwell)}")
            if z <= depth:
                break

    results = []
    for bid in items:
        block = gcode.blocks[bid]
        if block.name() in ("Header", "Footer"):
            continue
        paths = gcode.toPath(bid)
        if mode == "start" or not paths:
            # where the block enters the material; for holes only
            # (Excellon, DXF points) in any mode
            holes = gcode.plungePoints(bid)
        else:
            holes = [P for path in paths
                     for P in pathHoles(path, mode, distance, number)]

        lines = []
        for x, y in holes:
            lines.append(f"g0 {gcode.fmt('x', x)} {gcode.fmt('y', y)}")
            drillHole(lines)
        results.append((bid, lines))

    undoinfo, selection = gcode.operationLinesUndo(results, opname, inplace)
    gcode.addUndo(undoinfo)
    return selection


def run_drill(app, *args, **kwargs):
    return run_on_selection(app, apply_drill, *args, **kwargs)


class Tool(Plugin):
    __doc__ = _("Insert a drill cycle on current objects/location")

    def __init__(self, master):
        Plugin.__init__(self, master, N_("Drill"))
        self.icon = "drill"
        self.group = "CAM-core-big"
        self.order = 30
        self.variables = [
            ("name", "db", "", _("Name")),
            ("", "sep", "", _("Placement")),
            ("mode", ",".join(MODES), "center", _("Holes at")),
            ("distance", "mm", "", _("Spacing")),
            ("number", "int", "", _("Count")),
            ("", "sep", "", _("Drilling")),
            ("depth", "mm", "", _("Target Depth")),
            ("peck", "mm", "", _("Peck depth")),
            ("dwell", "float", "", _("Dwell (s)")),
            ("", "sep", "", _("Laser")),
            ("power", "int", "", _("Laser power (S)")),
        ]
        self.help = "\n".join([
            "Drill holes in the selected blocks: in the center of each "
            + "path, where it starts, at its vertices or along it.",
            "",
            "Blocks of holes only, as imported from Excellon drill files or "
            + "DXF points, are drilled at each hole in any mode.",
            "",
            "MODULE PARAMETERS:",
            "",
            "* Holes at:",
            "    center: one hole in the center of each path.",
            "    start: where the block enters the material.",
            "    vertices: at the start and end of every segment.",
            "    spacing: every Spacing along the path, from its start.",
            "    spacing centered: every Spacing, the rest split evenly "
            + "on both ends.",
            "    count: Count holes evenly spaced, an open path from its "
            + "start to its end. A closed path is not drilled twice where "
            + "it starts and ends.",
            "",
            "* Target Depth: if not provided, the stock thickness. Deeper "
            + "than the stock (e.g. through a PCB into the spoilboard) only "
            + "warns.",
            "",
            "* Peck depth: if provided, drill with peck depth steps, "
            + "raising the drill to the safe height. If not provided, one "
            + "pass.",
            "",
            "* Dwell: dwell time at the bottom. If pecking is defined, "
            + "dwell also at lifted height. In laser mode the length of the "
            + "laser pulse.",
            "",
            "* Laser power: in laser cutter mode each hole is a laser pulse "
            + "(G1 M3 S<power>, dwell, M5) with this power, or the current "
            + "one if blank.",
        ])
        self.buttons.append("exe")
        self.commands = {"DRILL": (self.cmdline, 3)}

    # DRI*LL [depth] [peck]
    def cmdline(self, app, args, oline=None):
        p = []
        for i in range(1, 3):
            try:
                p.append(float(args[i]))
            except Exception:
                p.append(None)
        run_drill(app, *p)

    def execute(self, app):
        depth = self.fromMm("depth", None)
        try:
            number = int(self["number"])
        except Exception:
            number = 0
        if run_drill(app, depth, self.fromMm("peck", None),
                     self["dwell"] or None, self["mode"] or "center",
                     self.fromMm("distance", None), number,
                     self["power"] or None) is not None:
            return
        bottom = CNC.vars["surface"] - CNC.vars["thickness"]
        if depth is not None and depth < bottom - EPS:
            app.setStatus(_("DRILL: depth {:g} is below the stock bottom "
                            "{:g}").format(depth, bottom))
        else:
            app.setStatus(_("DRILL selected points"))
