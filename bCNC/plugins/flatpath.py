# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

from GCode import Block
from ToolsPage import Plugin

__author__ = "@harvie Tomas Mudrunka"
# __email__  = ""

__name__ = _("FlatPath")
__version__ = "0.2"


class Tool(Plugin):
    __doc__ = _(
        """Flatten the path"""
    )  # <<< This comment will be show as tooltip for the ribbon button

    def __init__(self, master):
        Plugin.__init__(self, master, "FlatPath")
        # <<< This is the name of file used as icon for the ribbon button. It will be search in the "icons" subfolder
        self.icon = "flatpath"
        self.group = "CAM"  # <<< This is the name of group that plugin belongs
        self.order = 130
        self.oneshot = True

    # ----------------------------------------------------------------------
    # This method is executed when user presses the plugin execute button
    # ----------------------------------------------------------------------
    def execute(self, app):
        blocks = []
        sources = []
        for bid in app.editor.getSelectedBlocks():
            paths = app.gcode.toPath(bid)
            if not paths:
                continue

            eblock = Block(app.gcode[bid].name())
            eblock.addOperation("flat")
            eblock.extend(app.gcode.fromPath(paths))
            blocks.append(eblock)
            sources.append(app.gcode.blocks[bid])

        self.replaceBlocks(app, sources, blocks, "Shape flattened")
        app.setStatus(_("Generated: Flat"))  # <<< feed back result
