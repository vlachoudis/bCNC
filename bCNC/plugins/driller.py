# $Id$
#
# Author: Filippo Rivato
# Date: 9 November 2015
# A special thanks to Vasilis for his patient explanations

from collections import OrderedDict

import Utils
from CNC import CNC
from GCode import Block
from ToolsPage import Plugin

__author__ = "Filippo Rivato"
__email__ = "f.rivato@gmail.com"

__name__ = _("Driller")
__version__ = "0.0.11"


# =============================================================================
# Driller class
# =============================================================================
class Driller:
    def __init__(self, name="Driller"):
        self.name = name


# -----------------------------------------------------------------------------
# Hole at every start and end point of cutting (non-rapid) segments.
# Rapids and Z-only moves are skipped, so no hole at the origin or other
# travel positions, and holes are deduplicated by XY only.
# -----------------------------------------------------------------------------
def anchor_holes(segments):
    holes = []
    seen = set()
    for A, B, exclude, _length in segments:
        if exclude:
            continue
        for P in (A, B):
            key = (round(P[0], 6), round(P[1], 6))
            if key not in seen:
                seen.add(key)
                holes.append((P[0], P[1], P[2]))
    return holes


# =============================================================================
# Create holes along selected blocks
# =============================================================================
class Tool(Plugin):
    __doc__ = _("Create holes along selected blocks")

    def __init__(self, master):
        Plugin.__init__(self, master, "Driller")
        self.icon = "driller"
        self.group = "CAM"

        self.variables = [
            ("name", "db", "", _("Name")),
            ("HolesDistance", "mm", 10.0, _("Distance between holes")),
            ("TargetDepth", "mm", 0.0, _("Target Depth")),
            ("Peck", "mm", 0.0, _("Peck, 0 means None")),
            ("Dwell", "float", 0.0, _("Dwell time, 0 means None")),
            ("useAnchor", "bool", False, _("Use anchor")),
            ("useCustom", "bool", False, _("M3 for laser (settings below)")),
            (
                "rFeed",
                "int",
                "",
                _("Feed rapid G0"),
                "Defaults from config, if blank",
            ),
            (
                "spinMin",
                "int",
                "",
                _("Laser power minimum"),
                "Defaults from config, if blank",
            ),
            (
                "spinMax",
                "int",
                "",
                _("Laser power maximum"),
                "Defaults from config, if blank",
            ),
        ]
        self.buttons.append("exe")
        self.help = "\n".join([
            "Create drill holes along the selected blocks (all blocks if "
            + "nothing is selected).",
            "",
            "Blocks of holes only, as imported from Excellon drill files or "
            + "DXF points, are drilled at their holes, one block each, so "
            + "each drill size stays a block of its own.",
            "",
            "MODULE PARAMETERS:",
            "",
            "* Distance between holes: holes are spread evenly along the "
            + "path with this spacing (holes falling on rapid moves are "
            + "skipped).",
            "",
            "* Target Depth: depth of the holes.",
            "",
            "* Peck: peck step depth, 0 drills in one pass.",
            "",
            "* Dwell: dwell time at the bottom of each hole (laser pulse "
            + "length in laser mode), 0 for none.",
            "",
            "* Use anchor: instead of spacing holes by distance, drill one "
            + "hole at the start and end point of every cutting segment.",
            "",
            "* M3 for laser: generate laser pulses with M3 and the power "
            + "settings below instead of Z drilling moves.",
        ])

    # ----------------------------------------------------------------------
    def execute(self, app):
        # Get inputs
        holesDistance = self.fromMm("HolesDistance")
        peck = self.fromMm("Peck")
        dwell = self["Dwell"]
        useAnchor = self["useAnchor"]

        # ------------------------------------------------------------------
        # Custom for laser in M3 mode
        self.useCustom = self["useCustom"]

        # blank: defaults from the config
        self.rFeed = self["rFeed"] or int(min(CNC.feedmax_x, CNC.feedmax_y))
        self.spinMin = (self["spinMin"]
                        or Utils.config.get("CNC", "spindlemin"))
        self.spinMax = (self["spinMax"]
                        or Utils.config.get("CNC", "spindlemax"))
        # ------------------------------------------------------------------

        # Check inputs
        if holesDistance <= 0 and useAnchor is False:
            app.setStatus(_("Driller abort: Distance must be > 0"))
            return

        if peck < 0:
            app.setStatus(_("Driller abort: Peck must be >= 0"))
            return

        if dwell < 0:
            app.setStatus(
                _("Driller abort: Dwell time >= 0, here time runs only forward!")
            )
            return

        # Get selected blocks from editor
        selBlocks = app.editor.getSelectedBlocks()
        if not selBlocks:
            app.editor.selectAll()
            selBlocks = app.editor.getSelectedBlocks()

        if not selBlocks:
            app.setStatus(_("Driller abort: Please select some path"))
            return

        # Create holes locations
        allHoles = []
        holeBlocks = []  # (name, holes) of the blocks of holes only
        for bid in selBlocks:
            segments = app.gcode.extractSegments([bid], disable=True)
            if not segments:  # Header, Footer
                continue
            bidSegment = segments[0]
            if all(s[2] for s in bidSegment):
                # no cutting moves: holes (Excellon, DXF points) or nothing
                holes = app.gcode.plungePoints(bid)
                if holes:
                    holeBlocks.append((app.gcode.blocks[bid].name(),
                                       [(x, y, 0.0) for x, y in holes]))
                continue

            if useAnchor is True:
                bidHoles = anchor_holes(bidSegment)
            else:
                # Sum all path length
                fullPathLength = 0.0
                for s in bidSegment:
                    fullPathLength += s[3]

                # Calc rest
                holes = fullPathLength // holesDistance
                rest = fullPathLength - (holesDistance * (holes))
                # Travel along the path
                elapsedLength = rest / 2.0  # Equally distribute rest, as option???
                bidHoles = []
                while elapsedLength <= fullPathLength:
                    # Search best segment to apply line interpolation
                    bestSegment = bidSegment[0]
                    segmentsSum = 0.0
                    perc = 0.0
                    for s in bidSegment:
                        bestSegment = s
                        segmentLength = bestSegment[3]
                        perc = (elapsedLength - segmentsSum) / segmentLength
                        segmentsSum += segmentLength
                        if segmentsSum > elapsedLength:
                            break

                    # Fist point
                    x1 = bestSegment[0][0]
                    y1 = bestSegment[0][1]
                    z1 = bestSegment[0][2]
                    # Last point
                    x2 = bestSegment[1][0]
                    y2 = bestSegment[1][1]
                    z2 = bestSegment[1][2]

                    # Check if segment is not excluded
                    if not bestSegment[2]:
                        newHolePoint = (
                            x1 + perc * (x2 - x1),
                            y1 + perc * (y2 - y1),
                            z1 + perc * (z2 - z1),
                        )
                        bidHoles.append(newHolePoint)

                    # Go to next hole
                    elapsedLength += holesDistance
            # Remove duplicates
            bidHoles = list(OrderedDict.fromkeys(bidHoles))
            # Add bidHoles to allHoles
            allHoles.append(bidHoles)

        # Write gcommands from allSegments to the drill block
        blocks = []
        n = self["name"]
        if not n or n == "default":
            n = "Driller"
        if self.useCustom:
            n += "-laser-mode"
        holesCount = 0
        if allHoles or not holeBlocks:  # paths: all holes in one block
            block, holesCount = self.create_block(allHoles, n)
            blocks.append(block)
        for name, holes in holeBlocks:
            block, count = self.create_block([holes], f"{n} ({name})")
            blocks.append(block)
            holesCount += count
        self.finish_blocks(app, blocks, holesCount)

    # Write gcommands from allHoles to the drill block
    def create_block(self, holes, name):
        targetDepth = self.fromMm("TargetDepth")
        peck = self.fromMm("Peck")
        dwell = self["Dwell"]
        block = Block(name)
        holesCount = 0

        if self.useCustom:
            block.append("M3 S0")
        else:
            block.append(CNC.zsafe())

        for bid in holes:
            for xH, yH, zH in bid:
                holesCount += 1

                if self.useCustom:
                    block.append(CNC.grapid(x=xH, y=yH) + CNC.fmt(" F", self.rFeed))
                else:
                    block.append(CNC.grapid(xH, yH))

                if peck != 0:
                    if self.useCustom:
                        block.append(
                            "( --- WARNING! Peck is not setup for laser mode --- )"
                        )
                    else:
                        # Pecks from the stock surface, the last pass to
                        # the target depth follows below
                        z = CNC.vars["surface"]
                        while z - peck > targetDepth:
                            z -= peck
                            block.append(CNC.zenter(z))
                            block.append(CNC.zsafe())

                if self.useCustom:
                    block.append(f"G1 S{self.spinMax}")
                    block.append(CNC.gline(x=xH, y=yH))
                else:
                    block.append(CNC.zenter(targetDepth))

                # Dwell time only on last pass
                if dwell != 0:
                    block.append(CNC.gformat(4, [("P", dwell)]))

                if self.useCustom:
                    block.append(f"G1 S{self.spinMin}")
                else:
                    block.append(CNC.zsafe())

        # Gcode Zsafe on finish
        if self.useCustom:
            block.append("M5")
        else:
            block.append(CNC.zsafe())
        return (block, holesCount)

    # Insert created blocks
    def finish_blocks(self, app, blocks, numberholes):
        active = app.activeBlock()
        if active == 0:
            active = 1
        app.gcode.insBlocks(active, blocks, "Driller")
        app.refresh()
        app.setStatus(_("Generated Driller: {} holes").format(numberholes))
