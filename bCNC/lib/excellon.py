# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Excellon drill files (KiCad, Eagle, Altium... .drl): tools and holes.

    drill = Excellon(filename)
    drill.inch                      # units of the file
    drill.to(inch, value)           # a value in inch or mm
    for number, tool in drill.tools.items():
        tool.diameter, tool.holes   # holes: [(x, y), ...]
        tool.slots                  # routes the tool cut: [[segment...]...]

A segment is (kind, start, end, center): kind "L" (center None), "CW"
or "CCW", points (x, y). Slots are the canned G85 slots (X..Y..G85X..Y..)
and the routes cut in route mode: G00 to the start, M15 tool down,
G01/G02/G03 (arcs with I J from the start or the radius A), M16/M17 tool
up, G05 back to drilling.

Coordinates may be decimal or with suppressed zeros (LZ/TZ and a format
like METRIC,LZ,000.000), absolute (G90) or incremental (G91, ICI), with
X or Y left out when unchanged.
"""

import math
import re

WORD = re.compile(r"([A-Z])([-+]?[\d.]*)")


class Tool:
    def __init__(self, diameter):
        self.diameter = diameter
        self.holes = []
        self.slots = []  # routed slots, lists of segments


class Excellon:
    def __init__(self, filename=None):
        self.inch = True
        self.tools = {}
        self._digits = None  # integer digits for numbers without a dot
        self._decimals = None  # fractional digits for TZ coordinates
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
        decimals = self._decimals
        if decimals is None:
            decimals = 4 if self.inch else 3
        return sign * int(digits) / 10 ** decimals

    # ----------------------------------------------------------------------
    def units(self, line):
        inch = line.startswith(("INCH", "M72"))
        if inch != self.inch:
            self._digits = self._decimals = None
        self.inch = inch
        for part in line.partition(";")[0].split(",")[1:]:
            part = part.strip()
            if part in ("LZ", "TZ"):
                self._lz = part == "LZ"
            elif "." in part:  # format 000.000
                whole, _, fraction = part.partition(".")
                self._digits = len(whole)
                self._decimals = len(fraction)

    # ----------------------------------------------------------------------
    def parse(self, text):
        self._header = False
        self._absolute = True
        self._tool = None
        self._route = False  # route mode (G00), else drilling (G05)
        self._down = None  # segments of the route cut, M15...M16
        self._motion = "G01"
        self._x = self._y = 0.0
        for line in text.splitlines():
            line = line.strip().upper()
            if line and not line.startswith(";"):
                self.statement(line)
        self.up()

    # ----------------------------------------------------------------------
    def statement(self, line):
        if line == "M48":
            self._header = True
        elif line in ("%", "M95"):
            self._header = False
        elif line.startswith(("INCH", "METRIC", "M71", "M72")):
            self.units(line)
        elif line in ("G90", "G91", "ICI", "ICI,ON", "ICI,OFF"):
            self._absolute = line in ("G90", "ICI,OFF")
        elif line.startswith("T"):
            words = dict(WORD.findall(line))
            number = int(words["T"] or 0)
            if "C" in words:  # definition, in the header or inline
                self.tools[number] = Tool(float(words["C"]))
            if not self._header:
                self.up()
                self._tool = self.tools.get(number)
        elif self._header:
            pass
        elif "G85" in line:  # canned slot
            first, second = line.split("G85", 1)
            start = self.move(dict(WORD.findall(first)))
            end = self.move(dict(WORD.findall(second)))
            if start == end:  # a slot of no length
                self.hole(end)
            else:
                self.slot([("L", start, end, None)])
        elif line.startswith("M15"):
            self._down = []
        elif line.startswith(("M16", "M17")):
            self.up()
        elif line.startswith("G05"):
            self.up()
            self._route = False
        else:
            words = WORD.findall(line)
            codes = [f"G{int(v):02d}" for c, v in words if c == "G" and v]
            words = dict(words)
            if set(codes) - {"G00", "G01", "G02", "G03"}:
                return  # e.g. G93 zero set
            if "G00" in codes:
                self.up()
                self._route = True
            elif any(c in ("G01", "G02", "G03") for c in codes):
                self._motion = codes[-1]
            if "X" not in words and "Y" not in words:
                return
            start = (self._x, self._y)
            end = self.move(words)
            if self._down is not None and "G00" not in codes:
                self.cut(start, end, words)
            elif not self._route:
                self.hole(end)

    # ----------------------------------------------------------------------
    def move(self, words):
        """go to the X and Y of words, return the (x, y)"""
        dx = self.number(words["X"]) if "X" in words else None
        dy = self.number(words["Y"]) if "Y" in words else None
        if self._absolute:
            self._x = self._x if dx is None else dx
            self._y = self._y if dy is None else dy
        else:
            self._x += dx or 0.0
            self._y += dy or 0.0
        return self._x, self._y

    # ----------------------------------------------------------------------
    def cut(self, start, end, words):
        """a segment of the route cut with the tool down"""
        arc = self._motion != "G01" and any(k in words for k in "AIJ")
        if not arc:
            if start != end:
                self._down.append(("L", start, end, None))
            return
        kind = "CW" if self._motion == "G02" else "CCW"
        if "A" in words:
            center = arcCenter(start, end, float(words["A"]), kind == "CW")
        else:
            center = (start[0] + self.number(words.get("I", "0")),
                      start[1] + self.number(words.get("J", "0")))
        self._down.append((kind, start, end, center))

    # ----------------------------------------------------------------------
    def up(self):
        """tool up, the route cut so far is a slot"""
        if self._down:
            self.slot(self._down)
        self._down = None

    # ----------------------------------------------------------------------
    def hole(self, xy):
        if self._tool is not None:
            self._tool.holes.append(xy)

    # ----------------------------------------------------------------------
    def slot(self, segments):
        if self._tool is not None:
            self._tool.slots.append(segments)


# -----------------------------------------------------------------------------
def arcCenter(start, end, radius, cw):
    """center of the arc of radius from start to end, the shorter one,
    the longer one for a negative radius (as R in G-code)"""
    mx, my = (start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0
    dx, dy = end[0] - start[0], end[1] - start[1]
    half = math.hypot(dx, dy) / 2.0
    if half == 0.0:
        raise ValueError("arc by radius with the same start and end")
    h = math.sqrt(max(radius * radius - half * half, 0.0))
    # the center is right of start->end for a short CW arc
    if cw != (radius < 0.0):
        h = -h
    return mx - dy / (2.0 * half) * h, my + dx / (2.0 * half) * h
