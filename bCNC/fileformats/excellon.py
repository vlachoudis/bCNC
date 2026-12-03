"""Excellon drill files: a block of holes for each drill size, to be
drilled to depth by CAM > Drill like the points of a DXF."""

import os

from excellon import Excellon
from CNC import CNC
from fileformats import FileFormat, FormatError, framed


class ExcellonFormat(FileFormat):
    name = "Excellon"
    extensions = (".drl", ".xln")
    priority = 45

    def load(self, gcode, filename):
        try:
            drill = Excellon(filename)
        except (ValueError, KeyError) as e:
            raise FormatError(f"{filename}: {e}") from e
        name = os.path.splitext(os.path.basename(filename))[0]
        gcode.filename = ""
        with framed(gcode):
            for number, tool in drill.tools.items():
                if not tool.holes and not tool.skipped:
                    continue
                dia = drill.to(CNC.inch, tool.diameter)
                block = gcode.importHoles(
                    f"{name} T{number} D{dia:.4g}",
                    [(drill.to(CNC.inch, x), drill.to(CNC.inch, y))
                     for x, y in tool.holes])
                if tool.skipped:
                    block.insert(0, f"(routed slots not imported: "
                                    f"{tool.skipped})")
