"""Excellon drill files (KiCad, Eagle, Altium... .drl): tools and holes.

    drill = Excellon(filename)
    drill.inch                      # units of the file
    drill.to(inch, value)           # a value in inch or mm
    for number, tool in drill.tools.items():
        tool.diameter, tool.holes   # holes: [(x, y), ...]
        tool.skipped                # routed slots, not in holes

Coordinates may be decimal or with suppressed zeros (LZ/TZ and a format
like METRIC,LZ,000.000), absolute (G90) or incremental (G91, ICI), with
X or Y left out when unchanged. Routed slots (G85, M15...M17) are not
holes, they are counted in skipped.
"""

import re

WORD = re.compile(r"([A-Z])([-+]?[\d.]*)")


class Tool:
    def __init__(self, diameter):
        self.diameter = diameter
        self.holes = []
        self.skipped = 0  # routed slots


class Excellon:
    def __init__(self, filename=None):
        self.inch = True
        self.tools = {}
        self.skipped = 0
        self._digits = None  # integer digits for numbers without a dot
        self._lz = True  # leading zeros kept, the trailing ones suppressed
        if filename is not None:
            with open(filename) as f:
                self.parse(f.read())

    # ----------------------------------------------------------------------
    def to(self, inch, value):
        """value of the file in inch or mm"""
        if self.inch == inch:
            return value
        return value * 25.4 if self.inch else value / 25.4

    # ----------------------------------------------------------------------
    def number(self, text):
        if "." in text or not text.lstrip("+-"):
            return float(text or 0)
        sign = -1.0 if text.startswith("-") else 1.0
        digits = text.lstrip("+-")
        whole = self._digits or (2 if self.inch else 3)
        if self._lz:
            return sign * int(digits) / 10 ** (len(digits) - whole)
        return sign * int(digits) / 10 ** (4 if self.inch else 3)

    # ----------------------------------------------------------------------
    def units(self, line):
        self.inch = line.startswith(("INCH", "M72"))
        for part in line.split(",")[1:]:
            if part in ("LZ", "TZ"):
                self._lz = part == "LZ"
            elif "." in part:  # format 000.000
                self._digits = part.index(".")

    # ----------------------------------------------------------------------
    def parse(self, text):
        header = False
        absolute = True
        tool = None
        routing = False
        x = y = 0.0
        for line in text.splitlines():
            line = line.strip().upper()
            if not line or line.startswith(";"):
                continue
            if line == "M48":
                header = True
            elif line in ("%", "M95"):
                header = False
            elif line.startswith(("INCH", "METRIC", "M71", "M72")):
                self.units(line)
            elif line in ("G90", "G91", "ICI", "ICI,ON", "ICI,OFF"):
                absolute = line in ("G90", "ICI,OFF")
            elif line in ("M15", "M16", "M17") or line.startswith("G00"):
                routing = line == "M15" or line.startswith("G00")
                if line.startswith("G00"):
                    self.skip(tool)
            elif line.startswith("T"):
                words = dict(WORD.findall(line))
                number = int(words["T"] or 0)
                if "C" in words:  # definition, in the header or inline
                    self.tools[number] = Tool(float(words["C"]))
                if not header:
                    tool = self.tools.get(number)
            elif line[0] in "XY" and not header:
                words = dict(WORD.findall(line.split("G85")[0]))
                dx = self.number(words["X"]) if "X" in words else None
                dy = self.number(words["Y"]) if "Y" in words else None
                if absolute:
                    x = x if dx is None else dx
                    y = y if dy is None else dy
                else:
                    x += dx or 0.0
                    y += dy or 0.0
                if "G85" in line or routing or tool is None:
                    self.skip(tool)
                else:
                    tool.holes.append((x, y))

    # ----------------------------------------------------------------------
    def skip(self, tool):
        self.skipped += 1
        if tool is not None:
            tool.skipped += 1
