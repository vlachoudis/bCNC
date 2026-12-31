# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# V-carving of closed shapes, the geometry is in lib/medialaxis.py

import math

from tkinter import messagebox

from bmath import Vector
from bpath import Path, Segment
from CNC import CNC
from GCode import CUT_HERE, Block
from ToolsPage import Plugin

__author__ = "bCNC"
__name__ = _("V-Carve")
__version__ = "0.1"


# =============================================================================
def vcarve(gcode, selected, tool, step, limit, stepdown, stock,
           endmill=0.0, cleanstep=0.0, margin=None, base=0.0, allowance=0.0,
           mirror=False, comments=(), status=lambda msg: None):
    """V-carve the closed shapes of the selected blocks, one undo step.
    tool: largest radius, slope and tip radius (see Cutter)
    The flat floor left in shapes wider than the tool cuts:
    endmill: diameter of the end mill clearing it, its outline is generated
    as a block for it (0 for none)
    cleanstep: distance of the lines to clear the rest of it (0 not to)
    margin: carve what is around all the shapes, up to a box this much larger
    comments: first lines of the blocks for the tool and for the end mill
    base: depth of the shapes (included in the limit), the walls above them
    are sloped inwards
    allowance, mirror: for the plug of an inlay, the shapes are smaller by the
    allowance and mirrored
    Returns the selection and the warnings"""
    # Slow to import, imported on the first use
    from shapely import union_all
    from shapely.affinity import scale
    from medialaxis import (
        Cutter, carve, floor, hatch, levels, region, rest)

    cutter = Cutter(*tool, base)
    warnings = []

    def warn(msg, name):
        msg = msg.format(name)
        if msg not in warnings:
            warnings.append(msg)

    def around(area):
        frame = area.envelope.buffer(margin, join_style="mitre")
        if mirror:  # in place
            area = scale(area, -1.0, 1.0)
        return frame - area.buffer(-allowance)

    tol = step / 10.0
    surface = CNC.vars["surface"]
    rmax = cutter.cut(limit) if limit else cutter.radius
    bottom = float(cutter.depth(rmax))
    # going back through a groove is worth it when faster than a retract
    link = (CNC.vars["safe"] - surface + bottom) \
        * CNC.vars["cutfeed"] / max(CNC.vars["cutfeedz"], 1e-3)

    def clean(area, name):
        """Blocks clearing the floor: before and after the V-carving"""
        left, before = area, []
        if endmill:
            left = rest(area, endmill / 2.0, tol)
            if area.buffer(-endmill / 2.0).is_empty:
                warn(_("Block '{}': the cleanup end mill doesn't fit"), name)
            else:
                before.append(_outline(gcode, area.simplify(tol), name,
                                       f"floor:{surface - bottom:g}"))
        if not cleanstep:
            if not before:
                warn(_("Block '{}': wider than the tool cuts in the largest "
                       "depth, a flat area in the middle stays uncut"), name)
            return before, []
        paths = hatch(area, left, cleanstep, tol, endmill / 2.0 or math.inf)
        block = Block(name)
        block.addOperation("cleanup")
        depth = 0.0
        while paths and depth < bottom - 1e-7:
            depth = min(depth + (stepdown or bottom), bottom)
            block.append(f"(pass {surface - depth:f})")
            for path in paths:
                block.extend(_gcode([(x, y, -depth) for x, y in path]))
        return before, [block] * bool(paths)

    regions = []  # (bids, area)
    for bid in sorted(selected):
        block = gcode.blocks[bid]
        if block.name() in ("Header", "Footer"):
            continue
        if block.operationTest("vcarve"):
            warn(_("Block '{}' is already V-carved"), block.name())
            continue
        paths = gcode.toPath(bid)
        for path in paths:
            if not path.isClosed():
                warn(_("Path: '{}' is OPEN"), path.name)
        regions.append(([bid], region(paths, step)))
    if margin is not None and regions:
        # one box around all of them
        regions = [([bid for bids, _area in regions for bid in bids],
                    around(union_all([area for _bids, area in regions])))]

    results = []  # (source index, blocks)
    sources, floors, carved = [], [], []  # blocks
    for bids, area in regions:
        source = gcode.blocks[bids[0]]
        name = source.name()
        status(_("V-carving") + f" - {name}")
        block = Block(name)
        block.color = source.color
        block.addOperation("vcarve")
        for level in levels(area):
            passes = [paths for paths in carve(
                level, cutter, step, limit, stepdown, stock, link) if paths]
            if block and passes:
                block.append(CUT_HERE)
            for paths in passes:
                z = min(path[:, 2].min() for path in paths)
                block.append(f"(pass {surface + z:f})")
                for path in paths:
                    block.extend(_gcode(path.tolist()))
        if not block:
            warn(_("Block '{}': nothing to carve"), name)
            continue
        area = floor(area, rmax, tol)
        before, after = ([], []) if area.is_empty else clean(area, name)
        for line, blocks in zip(comments, ([block, *after], before)):
            for made in blocks:
                made.insert(0, line)
        results.append((bids[0], [*before, block, *after]))
        sources += [gcode.blocks[bid] for bid in bids]
        floors += before
        carved.append(block)

    with gcode.undoGroup(_("V-carving")):
        # from the end, so the indices of the sources before stay valid
        for bid, blocks in reversed(results):
            gcode.addUndo(gcode.insBlocksUndo(bid + 1, blocks))
        gcode.addUndo(gcode.retireBlocksUndo(sources))
    # the outlines of the floors, when there are any, for the next operation
    return ([(bid, None) for bid in gcode.blockIndices(floors or carved)],
            "\n".join(warnings))


# -----------------------------------------------------------------------------
def _outline(gcode, area, name, operation):
    """Block with the outlines of an area"""
    block = Block(name)
    block.addOperation(operation)
    for poly in getattr(area, "geoms", [area]):
        for ring in (poly.exterior, *poly.interiors):
            points = [Vector(x, y) for x, y in ring.coords]
            path = Path(name)
            path.extend(Segment(Segment.LINE, a, b)
                        for a, b in zip(points[:-1], points[1:]))
            gcode.fromPath(path, block)
    return block


# -----------------------------------------------------------------------------
def _gcode(path):
    """Lines cutting a toolpath, plunging at most by the plunge feed"""
    cutfeed = CNC.vars["cutfeed"]
    surface = CNC.vars["surface"]
    x, y, z = path[0]
    lines = [CNC.grapid(x, y), CNC.zenter(surface + z)]
    feed = None
    for here, (x, y, z) in zip(path, path[1:]):
        f = cutfeed
        if z < here[2]:
            f = min(f, CNC.vars["cutfeedz"] * math.dist(here, (x, y, z))
                    / (here[2] - z))
        line = CNC.gline(x, y, surface + z)
        f = CNC.fmt("f", f)
        if f != feed:
            line += f" {f}"
            feed = f
        lines.append(line)
    lines.append(CNC.zsafe())
    return lines


# =============================================================================
# Create a V-carving toolpath
# =============================================================================
class Tool(Plugin):
    __doc__ = _("V-carve closed shapes with a V-bit or a ball end mill")

    def __init__(self, master):
        Plugin.__init__(self, master, "V-Carve")
        self.icon = "vcarve"
        self.group = "CAM"
        self.order = 50
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill")),
            (
                "mode",
                "Carve,Carve around,Raised,Inlay plug",
                "Carve",
                _("Mode"),
                _("Carve the shapes (also the pocket of an inlay), carve "
                  "what is around them (the shapes are the top, or the base "
                  "when raised), or the plug fitting to the pocket"),
            ),
            (
                "depth",
                "mm",
                0.0,
                _("Depth limit"),
                _("Largest depth of the cut, 0 for as deep as the tool fits"),
            ),
            (
                "stepz",
                "mm",
                0.0,
                _("Depth Increment"),
                _("Largest depth of one pass, 0 for a single pass"),
            ),
            (
                "stock",
                "mm",
                0.0,
                _("Finish stock"),
                _("Depth left by the passes above for a finishing pass, "
                  "0 for no finishing pass"),
            ),
            (
                "step",
                "mm",
                0.1,
                _("Resolution"),
                _("Sampling distance of the outlines, the toolpath is about "
                  "10x more accurate. Smaller is slower."),
            ),
            ("", "sep", "", _("Cleanup of the flat area")),
            (
                "flat",
                "db",
                "",
                _("Flat end mill"),
                _("End mill clearing the flat area left in the middle of "
                  "wide shapes. Its outline is generated as a [floor] block, "
                  "use Offset (full pocket) and Cut on it."),
            ),
            (
                "cleanstep",
                "mm",
                0.0,
                _("V-bit stepover"),
                _("Distance of the lines clearing with the V-bit (or ball "
                  "end mill) what the flat end mill can't reach, or all of "
                  "the flat area without one. 0 for no such cleanup."),
            ),
            ("", "sep", "", _("Carve around, raised, inlay plug")),
            (
                "margin",
                "mm",
                10.0,
                _("Box margin"),
                _("Size of the area carved around the shapes"),
            ),
            (
                "gluegap",
                "mm",
                0.5,
                _("Glue gap"),
                _("Space left between the plug and the bottom of the pocket"),
            ),
            (
                "sawgap",
                "mm",
                1.0,
                _("Saw gap"),
                _("Space left between the surfaces of both parts, "
                  "to cut the plug off"),
            ),
            (
                "allowance",
                "mm",
                0.0,
                _("Allowance"),
                _("Makes the plug smaller on every side for a looser fit, "
                  "negative for a tighter one"),
            ),
        ]
        self.help = _("""V-carving of the selected closed shapes (outlines inside of other ones are holes). The tool goes along the middle of the shape, as deep as it fits between the walls, and rises into the corners. Islands are not regarded.

The end mill needs the shape V-cutting or Ball End. The diameter of a V-bit is the largest one it cuts, the tip diameter is the one of its flat tip (0 for a sharp one), and the angle is the included one.

Where the shape is wider than the tool cuts in the largest depth, only its edges are cut and a flat area stays in the middle. To clear it, select a flat end mill and/or a V-bit stepover. That adds up to two blocks:
- [floor:depth] before the V-carving, the outline of the flat area (selected when done): use Offset (full pocket) with the flat end mill, and then Cut to the depth in its name.
- [cleanup] after it: the V-bit clears the corners the flat end mill can't reach.

Raised (V-bit only): the shapes are the base of raised letters, in the depth limit. Their walls are sloped inwards up to the surface, or to a ridge where they are narrow. Carve around keeps the shapes on the surface instead, and the walls are sloped outwards.

Inlay (V-bit only): carve the pocket with a depth limit, it is the depth of the pocket. Then carve the plug to the other material from the same shapes, with the same V-bit and depth limit, only the mode is Inlay plug. It is mirrored and all the selected shapes are on one plug. Glue it upside down to the pocket and cut off what is above the surface. Try the fit on scrap first and adjust the allowance.

The toolpath already has its depth, don't use Cut on it. Check it in the simulator.
""")
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def _db(self, n):
        return Plugin._db(self, "endmill" if n == "flat" else n)

    # ----------------------------------------------------------------------
    def execute(self, app):
        try:
            import medialaxis  # noqa: F401  slow, imported on the first use
        except ImportError:
            messagebox.showerror(
                _("V-Carve"),
                _("The V-Carve plugin needs numpy and shapely"),
                parent=app)
            return
        if self["endmill"]:
            self.master["endmill"].makeCurrent(self["endmill"])
        tools = app.tools
        endmill = tools["EndMill"]
        # the same tool the simulator uses
        params = app.canvas.millParams(str(endmill["number"]))
        error = None
        if params is None or endmill["shape"] == "Square End":
            error = _("Select a V-cutting or Ball End end mill")
        else:
            _shape, radius, slope, tip = params
            if radius <= tip:
                error = _("The V-bit has no taper: its diameter has to be "
                          "larger than the one of its flat tip")
        step = self.fromMm("step")
        if step <= 0.0:
            error = _("The resolution has to be positive")
        limit = abs(self.fromMm("depth"))
        around = {}
        if self["mode"] != "Carve":
            around["margin"] = abs(self.fromMm("margin"))
        if self["mode"] in ("Raised", "Inlay plug") and not error:
            base = limit
            if self["mode"] == "Inlay plug":
                # how deep the plug goes to the pocket
                base -= abs(self.fromMm("gluegap"))
                limit = base + abs(self.fromMm("sawgap"))
                around.update(allowance=self.fromMm("allowance"), mirror=True)
            around["base"] = base
            if not slope:
                error = _("Raised shapes and inlays need a V-cutting end mill")
            elif base <= 0.0:
                error = _("Set the depth limit to the height of the raised "
                          "shapes, or to the depth of the pocket of an inlay "
                          "(more than the glue gap)")
            elif limit > (radius - tip) * slope:
                error = _("The V-bit is too small, it needs to cut "
                          "{:g} deep").format(limit)
        flat = 0.0
        if self["flat"]:
            if endmill.get(self["flat"], "shape") in ("V-cutting", "Ball End"):
                error = _("The flat end mill has to be flat")
            flat = tools.fromMm(
                float(endmill.get(self["flat"], "diameter") or 0.0))
        if error:
            messagebox.showerror(_("V-Carve"), error, parent=app)
            return

        app.busy()
        try:
            sel, msg = vcarve(
                app.gcode,
                app.editor.getSelectedBlocks(),
                (radius, slope, tip),
                step,
                limit,
                abs(self.fromMm("stepz")),
                abs(self.fromMm("stock")),
                flat,
                abs(self.fromMm("cleanstep")),
                comments=(endmill.toolChange(endmill["number"]),
                          endmill.toolChange(self["flat"])),
                status=lambda msg: app.setStatus(msg, True),
                **around,
            )
        finally:
            app.notBusy()
        if msg:
            messagebox.showwarning(_("V-Carve"), _("WARNING: {}").format(msg),
                                   parent=app)
        app.editor.fill()
        if sel:
            app.editor.select(sel, clear=True)
        app.draw()
        app.setStatus(_("V-carving") + "..done")
