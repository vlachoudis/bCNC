# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

from tkinter import messagebox

import bcam
from GCode import Block
from ToolsPage import Plugin, run_on_selection
from Utils import N_

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"


def apply_tabs(gcode, items, ntabs, dtabs, dx, dy, z, circ=True, thick=None):
    """Insert holding-tab island blocks after the last selected path."""
    if ntabs == 0 and dtabs == 0:
        return

    # tab height tags: absolute z and/or thickness above the cut depth
    ops = (f",minz:{z:g}" if z is not None else "") + (
        f",thick:{thick:g}" if thick is not None else "")

    tablocks = []
    for bid in items:
        block = gcode.blocks[bid]
        if block.name() in ("Header", "Footer"):
            continue

        # update minz for selected islands/tabs rather than doing
        # tabs of tabs
        if block.operationTest("island"):
            block.addOperation(f"island{ops}", ("minz", "thick"))
            continue

        tablock = Block(f"{block.nameNop()} [tab,island{ops}]")
        # tablock.color = "#FF0000"
        tablock.color = "orange"
        tablock.enable = False  # Prevent tabs from being cut as path

        for path in gcode.toPath(bid):
            length = path.length()
            d = max(length / ntabs, dtabs) if ntabs else dtabs
            s = d / 2.0  # start from half distance to add first tab

            while s <= length:
                P = path.distPoint(s)
                s += d
                tablock.extend(
                    gcode.fromPath(
                        bcam.tab_path(P[0], P[1], dx, dy, circ),
                        None,
                        None,
                        False,
                        False,
                        False,
                        None,
                        None,
                        False,
                    )
                )
                tablock.append("( ---------- cut-here ---------- )")

        del tablock[-1]  # remove last cut-here
        tablocks.append(tablock)
    gcode.insBlocks(bid + 1, tablocks, "Tabs created")


def run_tabs(app, *args, **kwargs):
    return run_on_selection(app, apply_tabs, *args, **kwargs)


class Tool(Plugin):
    __doc__ = _("Insert holding tabs")

    def __init__(self, master):
        Plugin.__init__(self, master, N_("Tabs"))
        self.icon = "tab"
        self.group = "CAM-core"
        self.order = 10
        self.variables = [
            ("name", "db", "", _("Name")),
            ("ntabs", "int", 6, _("Number of tabs"),
             _("Tabs spread evenly along each path. "
               "0 = use only the distance below.")),
            ("dtabs", "mm", 20.0, _("Min. Distance of tabs"),
             _("Minimal spacing of tabs along the path, so short paths get "
               "fewer tabs. 0 = use only the number above.")),
            ("dx", "mm", 3.0, "Width",
             _("Diameter of the tab left on the part. Cut compensates it "
               "for endmill radius.")),
            ("z", "mm", "", _("Depth"),
             _("Absolute Z of the tab top. Empty = not used. If both Depth "
               "and Thickness are set, the higher one is used.")),
            ("thick", "mm", 1.0, _("Thickness"),
             _("Tab top above the depth of the cut, so it follows partial "
               "depth cuts. Empty = not used.")),
        ]
        self.buttons.append("exe")
        self.commands = {"TABS": (self.cmdline, 3)}
        self.help = "\n".join([
            "Create tabs, which will be left uncut to hold the part in place "
            + "after cutting.",
            "",
            "Tabs after creation:",
            "#tabs-created",
            "",
            "Tabs after cutting the path they're attached to:",
            "#tabs-cut",
            "",
            "Tab shows the size of material, which will be left in place "
            + "after cutting. It's compensated for endmill diameter during "
            + "cut operation.",
            "",
            "Note that tabs used to be square, but if there was a diagonal "
            + "segment crossing such tab, it resulted in larger tab without "
            + "any reason. If we use circular tabs, the tab size is always "
            + "the same, no matter the angle of segment.",
            "",
            "You can move selected tabs using \"Move\" feature in \"Editor\". "
            + "If you want to modify individual tabs, you have to first use "
            + "\"Split\" feature to break the block into individual tabs. "
            + "After moving them, you can \"Join\" them back together.",
        ])

    # TAB*S [ntabs] [dtabs] [dx] [dy] [z] [circular] [thick]
    def cmdline(self, app, args, oline=None):
        def i(n, d):
            try:
                return int(args[n])
            except Exception:
                return d

        def f(n, d):
            try:
                return float(args[n])
            except Exception:
                return d

        dx = f(3, self.fromMm("dx"))
        run_tabs(app, i(1, int(self["ntabs"])),
            f(2, self.fromMm("dtabs")),
            dx,
            f(4, dx),  # dy defaults to dx (same as GUI)
            f(5, self.fromMm("z", None)),
            bool(args[6]) if len(args) > 6 else True,
            f(7, self.fromMm("thick", None)),
        )

    def execute(self, app):
        try:
            ntabs = int(self["ntabs"])
        except Exception:
            ntabs = 0

        dtabs = self.fromMm("dtabs", 0.0)
        dx = self.fromMm("dx", self.master.fromMm(1.0))
        dy = dx
        z = self.fromMm("z", None)
        thick = self.fromMm("thick", None)

        if ntabs < 0:
            ntabs = 0
        if dtabs < 0.0:
            dtabs = 0

        if ntabs == 0 and dtabs == 0:
            messagebox.showerror(
                _("Tabs error"),
                _("You cannot have both the number of tabs or distance equal "
                  + "to zero"),
            )
            return

        run_tabs(app, ntabs, dtabs, dx, dy, z, True, thick)
        app.setStatus(_("Create tabs on blocks"))
