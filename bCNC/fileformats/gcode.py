"""bCNC G-code, and cleaned G-code for other senders."""

from CNC import CNC
from fileformats import FileFormat


class GCodeFormat(FileFormat):
    name = _("G-Code")
    extensions = (".ngc", ".cnc", ".nc", ".tap", ".gcode")
    native = True
    priority = 0

    def load(self, gcode, filename):
        if not gcode.load(filename):
            raise OSError(f"{filename}: cannot be read")

    def save(self, gcode, filename):
        return gcode.save(filename)


class CleanFormat(FileFormat):
    """Enabled blocks only, uppercase, no bCNC metadata or comments."""
    name = _("G-Code clean")
    extensions = (".txt",)
    priority = 10

    def load(self, gcode, filename):
        gcode.load(filename)

    def save(self, gcode, filename):
        with open(filename, "w") as f:
            for block in gcode.blocks:
                if block.enable:
                    f.writelines(f"{line.upper()}\n" for line in block
                                 if CNC.parseLine(line) is not None)
        return True
