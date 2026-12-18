# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2019-2020 @LittlePierre Pierre Klein <klein.pierre25@gmail.com>

from tkinter import messagebox

from ToolsPage import Plugin
from Utils import N_

__author__ = "DodoLaSaumure"
__email__ = ""


# =============================================================================
# Create a simple Rotate
# =============================================================================
class Tool(Plugin):
    __doc__ = _("Rotates a block to a new position")

    def __init__(self, master):
        Plugin.__init__(self, master, N_("SimpleRotate"))
        self.icon = "SimpleRotate"
        self.group = "Generator"
        self.variables = [
            ("xcenter", "float", 10.0, _("x center")),
            ("ycenter", "float", 10.0, _("y center")),
            ("alpha", "float", 90.0, _("angle step (degrees)")),
            ("nbrepeat", "int", 2, _("nb repeat including original")),
            ("keep", "bool", True, _("Keep original yes/no")),
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        xcenter = self["xcenter"]
        ycenter = self["ycenter"]
        alpha = self["alpha"]
        nbrepeat = self["nbrepeat"]
        if nbrepeat == 1:
            nbrepeat = 2
        keep = self["keep"]
        blocks = app.editor.getSelectedBlocks()
        if not blocks:
            app.editor.selectAll()
            blocks = app.editor.getSelectedBlocks()
        if not blocks:
            messagebox.showerror(_("Tile error"),
                                 _("No g-code blocks selected"))
            return
        pos = blocks[-1]  # insert position
        alpha_current = alpha
        pos += 1
        for index in range(int(nbrepeat - 1)):
            # clone selected blocks
            undoinfo = []
            newblocks = []
            for bid in blocks:
                undoinfo.append(app.gcode.cloneBlockUndo(bid, pos))
                newblocks.append((pos, None))
                pos += 1
            app.addUndo(undoinfo)
            error = app.gcode.rotateLines(
                newblocks, alpha_current, xcenter, ycenter)
            if error:
                app.undo()  # the copies
                messagebox.showerror(_("Rotate error"), error)
                return
            alpha_current += alpha
        if not keep:
            app.editor.deleteBlock()
        app.refresh()
        app.setStatus(_("Rotated selected blocks"))


if __name__ == "__main__":
    pass
