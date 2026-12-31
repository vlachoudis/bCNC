# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Voronoi isolation of closed shapes, as the Gerber import makes it for copper

from tkinter import messagebox

from CNC import CNC
from GCode import STALE_OPS, Block
from ToolsPage import Plugin, run_on_selection

__author__ = "@harvie Tomas Mudrunka"

__name__ = _("Voronoi")
__version__ = "0.1"


# =============================================================================
def isolate(gcode, items, margin, step):
    """Paths halfway between the closed shapes of the blocks, margin and step
    are in mm. Returns the selection, or an error message"""
    # Slow to import, imported on the first use
    from shapely import union_all
    from shapely.affinity import scale
    from fileformats.gerber import voronoiPaths
    from medialaxis import region

    items = [bid for bid in items
             if gcode.blocks[bid].name() not in ("Header", "Footer")]
    unit = 1.0 / 25.4 if CNC.inch else 1.0
    shapes = scale(
        union_all([region(gcode.toPath(bid), step * unit) for bid in items]),
        1.0 / unit, 1.0 / unit, origin=(0, 0))
    paths = voronoiPaths(shapes, "voronoi,maxdia:", unit, margin, step)
    if not paths:
        return _("Select blocks with closed shapes")
    block = Block(gcode.blocks[items[0]].name())
    block.addOperation(paths[0].name, STALE_OPS)
    for path in paths:
        gcode.fromPath(path, block)
    return [(bid, None) for bid in gcode.replaceBlocks(
        [gcode.blocks[bid] for bid in items], [block], _("Voronoi"),
        items[-1] + 1)]


# =============================================================================
class Tool(Plugin):
    __doc__ = _("Isolate closed shapes by cuts halfway between them")

    def __init__(self, master):
        Plugin.__init__(self, master, "Voronoi")
        self.icon = "voronoi"
        self.group = "CAM"
        self.order = 70
        self.variables = [
            ("name", "db", "", _("Name")),
            (
                "margin",
                "mm",
                2.0,
                _("Box margin"),
                _("Size of the box around all the shapes, the outer cut is "
                  "halfway to it"),
            ),
            (
                "step",
                "mm",
                0.025,
                _("Resolution"),
                _("Sampling distance of the outlines. Smaller is slower."),
            ),
        ]
        self.help = _("""Voronoi isolation of the selected closed shapes (e.g. copper of a circuit board): one cut halfway between each two neighbouring shapes, and around all of them. Shapes touching each other are one shape, outlines inside of other ones in the same block are holes.

The Gerber import makes the same path for the copper of a board. The name of the block tells the diameter of the widest tool that doesn't touch the shapes.

The path is in 2D, use Cut for the depth.
""")
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        try:
            import medialaxis  # noqa: F401  slow, imported on the first use
        except ImportError:
            messagebox.showerror(
                _("Voronoi"),
                _("The Voronoi plugin needs numpy and shapely"),
                parent=app)
            return
        margin, step = abs(self["margin"]), abs(self["step"])
        if not margin or not step:
            messagebox.showerror(
                _("Voronoi"),
                _("The margin and the resolution have to be positive"),
                parent=app)
            return
        run_on_selection(app, isolate, margin, step)
        app.setStatus(_("Generated: Voronoi"))
