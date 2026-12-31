# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018 @sfinexer <proggi@yandex.ru>

import random

from ToolsPage import Plugin
from tkinter import messagebox

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"

__name__ = _("Random")


# =============================================================================
# Tile replicas of the selected blocks
# =============================================================================
class Tool(Plugin):
    __doc__ = _("Generate replicas of selected code")

    def __init__(self, master):
        Plugin.__init__(self, master, "Random")
        self.icon = "randomize"
        self.group = "CAM"
        self.order = 150
        self.variables = [
            ("name", "db", "", _("Name")),
            ("randx", "mm", 5.0, "Rand x"),
            ("randy", "mm", 5.0, "Rand y"),
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        # Get selected blocks from editor
        blocks = app.editor.getSelectedBlocks()
        if not blocks:
            app.editor.selectAll()
            blocks = app.editor.getSelectedBlocks()

        if not blocks:
            messagebox.showerror(_("Tile error"),
                                 _("No g-code blocks selected"))
            return

        try:
            dx = self.fromMm("randx")
        except Exception:
            dx = 0.0

        try:
            dy = self.fromMm("randy")
        except Exception:
            dy = 0.0

        pos = blocks[-1]  # insert position

        pos += 1
        with app.gcode.undoGroup(_("Random")):
            # clone selected blocks
            for bid in blocks:
                app.addUndo(app.gcode.cloneBlockUndo(bid, pos, "random"))
                x = random.uniform(-dx, dx)
                y = random.uniform(-dy, dy)
                app.gcode.moveLines([(pos, None)], x, y)
                pos += 1

            allBlocks = app.gcode.blocks
            for bid in blocks:
                if allBlocks[bid].name() not in ("Header", "Footer"):
                    app.addUndo(app.gcode.setBlockEnableUndo(bid, False))
        app.refresh()
        app.setStatus(_("Randomized selected blocks"))
