# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

from CNC import CNC
from GCode import Block
from ToolsPage import Plugin

__author__ = "@harvie Tomas Mudrunka"
# __email__  = ""

__name__ = _("Center")
__version__ = "0.1"


class Tool(Plugin):
    __doc__ = _(
        """Find center of bounding box"""
    )  # <<< This comment will be show as tooltip for the ribbon button

    def __init__(self, master):
        Plugin.__init__(self, master, "Center")
        # Helical_Descent: is the name of the plugin show in the tool ribbon button
        # <<< This is the name of file used as icon for the ribbon button. It will be search in the "icons" subfolder
        self.icon = "centerpoint"
        self.group = "CAM"  # <<< This is the name of group that plugin belongs
        self.order = 160
        self.oneshot = True
        # Here we are creating the widgets presented to the user inside the plugin
        # Name, Type , Default value, Description
        self.variables = [  # <<< Define a list of components for the GUI
            (
                "name",
                "db",
                "",
                _("Name"),
            )  # used to store plugin settings in the internal database
        ]
        self.buttons.append(
            "exe"
        )  # <<< This is the button added at bottom to call the execute method below

    # ----------------------------------------------------------------------
    # This method is executed when user presses the plugin execute button
    # ----------------------------------------------------------------------
    def execute(self, app):
        blocks = []
        for bid in app.editor.getSelectedBlocks():
            paths = app.gcode.toPath(bid)
            if not paths:
                continue
            eblock = Block(app.gcode[bid].name())
            eblock.addOperation("center")
            for path in paths:
                x, y = path.center()
                eblock.append("G0 x"
                              + str(round(x, CNC.digits))
                              + " y"
                              + str(round(y, CNC.digits))
                              )
                eblock.append("G1 Z0 F200")
                eblock.append("G0 Z10")
            blocks.append(eblock)

        app.gcode.insBlocks(app.gcode.endBlockPos(), blocks, "Center created")
        app.refresh()  # <<< refresh editor
        app.setStatus(_("Generated: Center"))  # <<< feed back result
