# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2019 @MARIOBASZ Mario Basz <mariob_1960@yahoo.com.ar>
#
# A special thanks to Vasilis Viachoudis, Filippo Rivato and Buschhardt

from tkinter import messagebox

from bpath import Path
from GCode import Block
from ToolsPage import Plugin

__author__ = "Mario S Basz"
__email__ = "mariob_1960@yaho.com.ar"

__name__ = _("Scaling")
__version__ = "0.7"


# =============================================================================
# Scaling selected block
# =============================================================================
class Tool(Plugin):
    __doc__ = _("Scaling the selected block")

    def __init__(self, master):
        Plugin.__init__(self, master, "Scaling")
        self.icon = "scale"
        self.group = "CAM"
        self.order = 140

        self.variables = [
            ("name", "db", "", _("Name")),
            ("xscale", "float", "", _("X Scale")),
            ("yscale", "float", "", _("Y Scale")),
            ("zscale", "float", "", _("Z Scale")),
            ("centered", "bool", 0, _("X Y Center")),
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    # Scale the coordinates of copies of the selected blocks, all the rest
    # of their g-code (spindle, laser, feed...) is kept as it is
    # ----------------------------------------------------------------------
    def execute(self, app):
        gcode = app.gcode
        bids = [bid for bid in app.editor.getSelectedBlocks()
                if gcode[bid].name() not in ("Header", "Footer")]
        if not bids:
            app.setStatus(_("Scaling abort: Please select some path"))
            return
        scale = [self[n] or 1.0 for n in ("xscale", "yscale", "zscale")]

        x0 = y0 = 0.0
        if self["centered"]:  # of the cutting paths
            path = Path("")
            for bid in bids:
                path.extend(s for p in gcode.toPath(bid) for s in p)
            if path:
                x0, y0 = path.center()

        sources = [gcode[bid] for bid in bids]
        blocks = [Block(Block.operationName(s.name(), "scale"))
                  for s in sources]
        for block, source in zip(blocks, sources):
            block.extend(source)
        pos = app.activeBlock() + 1 if len(bids) == 1 else None
        with gcode.undoGroup("scale "):
            new = gcode.replaceBlocks(sources, blocks, "scale ", pos)
            error = gcode.scaleLines([(bid, None) for bid in new],
                                     *scale, x0, y0)
        if error:
            app.undo()
            messagebox.showerror(_("Scaling error"), error, parent=app)
            return
        app.editor.fill()
        app.editor.selectBlocks(new)
        app.draw()
        app.setStatus(_("Scaling Generated"))
