# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka
#
# Tool engagement: mills the program in a height map of the stock and measures
# how much of the tool is in the material on every line of the g-code
#
# The tool moves in steps of 1/16 of its diameter. The cells it removes in a
# step tell its engagement: radial from the position of the cells across the
# direction of the move, axial and volumetric from their depth.

import colorsys
import copy
import math
import os
import re
import time
from collections import namedtuple
from tkinter import (
    BOTH, BOTTOM, END, LEFT, RIGHT, TOP, X, YES, BooleanVar, Button, Canvas,
    Checkbutton, Frame, Label, Radiobutton, Spinbox, StringVar, Toplevel,
    messagebox)

import numpy

import bFileDialog
import tkExtra
import Utils
from CNC import CNC
from GCode import Block
from ToolsPage import Plugin

__author__ = "bCNC"
__name__ = _("Engagement")
__version__ = "0.1"

MAX_CELLS = 36e6  # of the height map (4 bytes each)
SIDE = 0.05  # cells cut less than this part of the depth are not radial
TURN = math.cos(math.radians(30))  # sharper corners start a new row of steps
SPEEDUP = 1.0  # mm, about what a machine needs to get to speed, or to stop
STEEP = 0.25  # XY part of the length of a move, less is a plunge
NOTE = re.compile(r"\s*\(E: [^()]*\)$")
SUMMARY = "Engagement"  # name of the block added by the export

# A line of the program that moves the tool
Line = namedtuple("Line", "bid lid text tool")

# Lengths of the parts of the moves with the same engagement: line, length,
# rapid, plunge, radial (deg), width, depth, volume per length, cut part of
# the face of the tool, the worst turn on the whole line
PIECE = numpy.dtype([
    ("line", int), ("length", float), ("rapid", bool), ("plunge", bool),
    ("radial", float), ("width", float), ("depth", float), ("volume", float),
    ("face", float), ("turn", float)])


# =============================================================================
# Value not exceeded in this part of the length
def percentile(values, length, part):
    if not len(values):
        return 0.0
    order = numpy.argsort(values)
    total = numpy.cumsum(length[order])
    return values[order[numpy.searchsorted(total, part * total[-1])]]


# =============================================================================
class Engagement:
    def __init__(self, gcode, tool, diameter, top=0.0, margin=None,
                 resolution=128, changes=True):
        """tool: T number (str) used before the first M6 (with changes),
        diameter: function returning the diameter of a T number"""
        self.top = top
        self.lines = []
        self._parse(gcode, tool, changes)
        self.diameters = {t: diameter(t) for t in self.tools()}
        self.pieces = numpy.zeros(0, PIECE)

        # The stock: a box around the cuts
        cut = ~self.rapid & (numpy.minimum(self.A[:, 2], self.B[:, 2]) < top)
        self.empty = not cut.any()
        if self.empty:
            return
        points = numpy.vstack((self.A[cut], self.B[cut]))[:, :2]
        if margin is None:
            margin = max(self.diameters.values()) / 2.0
        self.origin = points.min(axis=0) - margin
        size = points.max(axis=0) + margin - self.origin
        self.h = max(min(self.diameters.values()) / max(resolution, 16),
                     math.sqrt(size[0] * size[1] / MAX_CELLS))
        W, H = (int(math.ceil(s / self.h)) + 1 for s in size)
        self.stock = numpy.full((H, W), top, numpy.float32)

    # ----------------------------------------------------------------------
    def tools(self):
        return sorted({line.tool for line in self.lines})

    # ----------------------------------------------------------------------
    # The moves of the enabled blocks: arrays of segments from A to B
    # ----------------------------------------------------------------------
    def _parse(self, gcode, tool, changes):
        cnc = copy.copy(gcode.cnc)  # CNC() would reset the margins
        # On the lines used to draw an arc, the engagement goes up and down
        cnc.accuracy = 1e-4
        cnc.initPath(z=max(self.top, CNC.vars["wz"] or 0))
        scope = gcode.previewScope()
        segs = []
        for bid, block in enumerate(gcode.blocks):
            if not block.enable:
                continue
            for lid, text in enumerate(block):
                cmds = gcode.previewLine(text, scope)
                if cmds is None:
                    continue
                cnc.motionStart(cmds)
                xyz = cnc.motionPath()
                gcmd = cnc.gcmd
                cnc.motionEnd()
                if cnc.m6 and changes:
                    tool = str(cnc.tool)
                if len(xyz) < 2:
                    continue
                for a, b in zip(xyz, xyz[1:]):
                    # canned cycles feed only down
                    rapid = gcmd == 0 or gcmd > 3 and b[2] >= a[2]
                    segs.append((*a, *b, len(self.lines), rapid))
                self.lines.append(Line(bid, lid, str(text), tool))
        segs = numpy.array(segs, float).reshape((-1, 8))
        segs = segs[(segs[:, :3] != segs[:, 3:6]).any(axis=1)]
        self.A, self.B = segs[:, :3], segs[:, 3:6]
        self.line = segs[:, 6].astype(int)
        self.rapid = segs[:, 7] != 0.0

    # ----------------------------------------------------------------------
    # Mill the program. progress(done 0..1) returns True to cancel.
    # ----------------------------------------------------------------------
    def run(self, progress=None):
        """Returns False when cancelled"""
        if self.empty:
            return True
        d = self.B - self.A
        length = numpy.linalg.norm(d, axis=1)
        plunge = numpy.hypot(d[:, 0], d[:, 1]) < STEEP * length
        tool = numpy.array([self.lines[i].tool for i in self.line])
        u = d / length[:, None]
        # Rows of moves without a sharp corner
        new = (
            ((u[1:] * u[:-1]).sum(axis=1) < TURN)
            | (self.rapid[1:] != self.rapid[:-1])
            | (plunge[1:] != plunge[:-1])
            | (tool[1:] != tool[:-1])
            | (numpy.abs(self.A[1:] - self.B[:-1]).max(axis=1) > 1e-6))
        starts = numpy.concatenate(
            ([0], numpy.flatnonzero(new) + 1, [len(length)]))
        total = length.sum()
        done = 0.0
        self._tick = time.monotonic() + 0.2
        pieces = []
        for i, j in zip(starts[:-1], starts[1:]):
            points = numpy.vstack((self.A[i:i + 1], self.B[i:j]))
            cum = numpy.concatenate(([0.0], numpy.cumsum(length[i:j])))
            line = self.line[i:j]
            # the ends of the lines, not of the pieces of arcs
            stops = cum[1:][numpy.append(line[1:] != line[:-1], True)]
            row = self._row(
                points, cum, stops, self.diameters[tool[i]], plunge[i],
                self.rapid[i],
                progress and (lambda s, done=done: progress(
                    (done + s) / total)))
            if row is None:
                return False
            s, values = row
            # Split the steps at the ends of the lines
            ends = numpy.union1d(s, stops)
            part = numpy.zeros(len(ends) - 1, PIECE)
            mid = (ends[1:] + ends[:-1]) / 2.0
            part["length"] = numpy.diff(ends)
            part["line"] = line[numpy.searchsorted(cum, mid) - 1]
            part["rapid"], part["plunge"] = self.rapid[i], plunge[i]
            step = numpy.searchsorted(s, mid) - 1
            for k, name in enumerate(PIECE.names[4:-1]):
                part[name] = values[step, k]
            pieces.append(part)
            done += cum[-1]
        self.pieces = numpy.concatenate(pieces)
        self.pieces["turn"] = self._turns(
            u, length, plunge)[self.pieces["line"]]
        return True

    # ----------------------------------------------------------------------
    # The worst turn on every line, for the machine: 1 is 90 degrees or more in
    # a corner after (or before) a run long enough to get to speed. Less for a
    # smaller angle, a turn along some distance, and between other turns, where
    # the machine is slow already. Arcs and curves made of short lines are the
    # same. A corner belongs to the lines on both sides, a longer turn to the
    # one in the middle of it. u: directions of the moves, skip: moves to ignore
    # ----------------------------------------------------------------------
    def _turns(self, u, length, skip):
        angle = 2.0 * numpy.arcsin(numpy.minimum(
            numpy.linalg.norm(u[1:] - u[:-1], axis=1) / 2.0, 1.0))
        angle = numpy.concatenate(([0.0], numpy.cumsum(angle)))
        scale = SPEEDUP / 25.4 if CNC.inch else SPEEDUP
        pos = numpy.concatenate(([0.0], numpy.cumsum(length))) / scale
        # moves following each other
        row = numpy.cumsum(numpy.concatenate(([0], (
            skip[1:] | skip[:-1]
            | (numpy.abs(self.A[1:] - self.B[:-1]).max(axis=1) > 1e-6)))))
        # Runs before the end and after the start of each move: up to where
        # the path turns by 45 degrees
        bend = math.pi / 4.0 - 1e-6
        before = pos[1:] - numpy.maximum(
            pos[numpy.searchsorted(angle, angle - bend, "right")],
            pos[numpy.searchsorted(row, row)])
        end = numpy.searchsorted(row, row, "right")
        after = numpy.minimum(
            pos[numpy.searchsorted(angle, angle + bend)], pos[end]) - pos[:-1]
        sharp = numpy.zeros(len(u))
        i = numpy.arange(len(u))  # turns from the end of the move i
        k = 0  # up to the end of the move i + k
        while len(i):
            i = i[i + k + 1 < end[i]]
            turn = (angle[i + k + 1] - angle[i]) / (math.pi / 2.0)
            distance = pos[i + k + 1] - pos[i + 1]
            run = numpy.maximum(before[i], after[i + k + 1])
            value = (numpy.minimum(turn, 1.0) / (1.0 + distance)
                     * numpy.sqrt(numpy.minimum(run, 1.0)))
            for middle in (i + (k + 1) // 2, i + k // 2 + 1):
                sharp[middle] = numpy.maximum(sharp[middle], value)
            i = i[(turn < 1.0) & (distance < 10.0)]  # further it is < 0.1
            k += 1
        res = numpy.zeros(len(self.lines))
        numpy.maximum.at(res, self.line, sharp)
        return res

    # ----------------------------------------------------------------------
    # One row of moves: the ends of the steps and what was cut in each
    # ----------------------------------------------------------------------
    def _row(self, points, cum, stops, D, plunge, rapid, progress):
        h, R = self.h, D / 2.0
        low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
        H, W = self.stock.shape
        size = numpy.array((W, H)) * h
        if (points[:, 2].min() >= self.top or (high + R < self.origin).any()
                or (low - R > self.origin + size).any()):
            return cum[[0, -1]], numpy.zeros((1, 5))  # over or off the stock

        # The steps end with the lines: one going over a corner would give
        # its engagement to both of them. Only very short lines share a step.
        s = [0.0]
        for end in stops:
            n = int(round((end - s[-1]) / max(D / 16.0, 4.0 * h)))
            if n:
                s.extend(numpy.linspace(s[-1], end, n + 1)[1:])
        s = numpy.array((s[:-1] or s) + [cum[-1]])
        n = len(s) - 1
        x, y, z = (numpy.interp(s, cum, points[:, k]) for k in range(3))
        # in cells, their centers at whole numbers
        x = (x - self.origin[0]) / h - 0.5
        y = (y - self.origin[1]) / h - 0.5
        r = R / h
        values = numpy.zeros((n, 5))
        tol = 1e-4 * D
        for i in range(1, n + 1):
            if progress and time.monotonic() >= self._tick:
                if progress(s[i]):
                    return None
                self._tick = time.monotonic() + 0.2
            x0, x1 = max(0, math.ceil(x[i] - r)), min(W, int(x[i] + r) + 1)
            y0, y1 = max(0, math.ceil(y[i] - r)), min(H, int(y[i] + r) + 1)
            if x0 >= x1 or y0 >= y1:
                continue
            window = self.stock[y0:y1, x0:x1]
            cut = window > z[i] + tol
            if not cut.any():
                continue
            # faster than nonzero() of the 2D array
            cy, cx = divmod(numpy.flatnonzero(cut), cut.shape[1])
            dx, dy = cx + x0 - x[i], cy + y0 - y[i]
            inside = dx * dx + dy * dy <= r * r
            if not inside.any():
                continue
            cy, cx, dx, dy = (a[inside] for a in (cy, cx, dx, dy))
            old = window[cy, cx].astype(float) - z[i]
            window[cy, cx] = z[i]
            mx, my = x[i] - x[i - 1], y[i] - y[i - 1]
            move = math.hypot(mx, my)
            # A strip thinner than a cell is only inaccuracy of the height map
            strip = int(2.0 * r if plunge else max(move, 2.0))
            if rapid and len(old) <= strip:
                continue
            step = s[i] - s[i - 1]
            depth = (numpy.partition(old, -strip - 1)[-strip - 1]
                     if len(old) > strip else 0.0)
            volume = old.sum() * h * h / step
            face = min(1.0, len(old) / (math.pi * r * r))
            if plunge:
                # depth is the part of the step in the material
                values[i - 1] = 0.0, 0.0, min(1.0, depth / step), volume, face
                continue
            # The side of the tool: without the floor cut by going down
            side = old > max(z[i - 1] - z[i], 0.0) + max(SIDE * depth, tol)
            across = (dy[side] * mx - dx[side] * my) / move
            move = max(move, 2.0)  # shorter than cells: don't overestimate
            values[i - 1] = (
                math.degrees(self._angle(across[across > 0.0], move, r)
                             + self._angle(-across[across <= 0.0], move, r)),
                min(D, len(across) / move * h), depth, volume, face)
        return s, values

    # ----------------------------------------------------------------------
    # Angle in contact on one side of the tool, of the cells removed there
    # (their distances across the move). Their number and mean distance tell
    # the width and position of the contact, the edge of the tool is too
    # steep to use the single cells.
    # ----------------------------------------------------------------------
    @staticmethod
    def _angle(across, move, r):
        width = min(r, len(across) / move)
        if width == 0.0:
            return 0.0
        end = across.mean() + width / 2.0
        if end > r - 1.5:
            end = r
        return math.asin(end / r) - math.asin(max(0.0, end - width) / r)

    # ----------------------------------------------------------------------
    # Statistics of some pieces (an index of self.pieces)
    # ----------------------------------------------------------------------
    def stats(self, index):
        p = self.pieces[index]
        cut = p[~p["rapid"] & ~p["plunge"]]
        weight = cut["length"]
        res = {"pieces": index, "length": weight.sum()}
        total = res["length"] or 1.0
        for name in ("radial", "width", "depth", "volume"):
            res[name] = (cut[name] * weight).sum() / total
            res[name + "Max"] = cut[name].max(initial=0.0)
        res["radial95"] = percentile(cut["radial"], weight, 0.95)
        down = p[~p["rapid"] & p["plunge"] & (p["volume"] > 0.0)]
        res["plunge"] = (down["depth"] * down["length"]).sum()
        res["face"] = 100.0 * down["face"].max(initial=0.0)
        res["rapidVolume"] = p["volume"][p["rapid"]].max(initial=0.0)
        return res

    # ----------------------------------------------------------------------
    # Pieces of every line, they are in the order of the program
    # ----------------------------------------------------------------------
    def lineSlices(self):
        ends = numpy.searchsorted(
            self.pieces["line"], numpy.arange(len(self.lines) + 1))
        return [slice(a, b) for a, b in zip(ends[:-1], ends[1:])]


# =============================================================================
# The results for lines, blocks and tools
# =============================================================================
class Report:
    def __init__(self, engagement, length, bids=None, stepover=0.0,
                 tolerance=0.2, depth=0.0):
        """length: function returning the cutting length of a T number,
        bids: report only these blocks, stepover, depth: the expected ones
        (stepover as part of the diameter), 0 to use the typical engagement"""
        self.engagement = e = engagement
        self.stepover = min(stepover, 1.0)
        self.depth = depth
        self.lines = {}  # (block, line): stats
        blocks, tools = {}, {}
        for line, index in zip(e.lines, e.lineSlices()):
            if bids and line.bid not in bids or index.start == index.stop:
                continue
            self.lines[line.bid, line.lid] = dict(
                e.stats(index), tool=line.tool, text=line.text)
            pieces = numpy.arange(index.start, index.stop)
            blocks.setdefault((line.bid, line.tool), []).append(pieces)
            tools.setdefault(line.tool, []).append(pieces)
        self.blocks, self.tools = (
            {key: dict(e.stats(numpy.concatenate(pieces)),
                       tool=key[1] if group is blocks else key)
             for key, pieces in group.items()} for group in (blocks, tools))
        self.length = {tool: length(tool) for tool in self.tools}
        self.judge("radial", tolerance)

    # ----------------------------------------------------------------------
    # Find what is over the typical value of the tool by more than the
    # tolerance. what: radial, depth, volume or turn. The radial engagement is
    # compared as the stepover, the angle is not proportional to it. The turns
    # are compared to a corner of 90 degrees, rapids are the same as feeds.
    # ----------------------------------------------------------------------
    def judge(self, what, tolerance):
        self.what, self.tolerance = what, tolerance
        e = self.engagement
        # The last pass is often shallower: the typical depth is the one of
        # the deep passes, even when they are less than a half of the cut
        part = 0.5 if what == "radial" else 0.9
        p = e.pieces
        counted = (what == "turn") | ~(p["rapid"] | p["plunge"])
        value = numpy.where(counted, p[what], 0.0)
        length = p["length"] * counted
        if what == "radial":
            value = (1.0 - numpy.cos(numpy.radians(value))) / 2.0
        self.typical = {}
        for tool, s in self.tools.items():
            k = s["pieces"][value[s["pieces"]] > 0.0]
            expected = {
                "radial": self.stepover, "depth": self.depth,
                "volume": e.diameters[tool] * self.stepover * self.depth,
                "turn": 1.0}[what]
            self.typical[tool] = expected or percentile(
                value[k], p["length"][k], part)
        limits = numpy.array([self.limit(line.tool) for line in e.lines])
        high = length * (value > limits[p["line"]])
        for group in (self.lines, self.blocks, self.tools):
            for s in group.values():
                s["largest"] = value[s["pieces"]].max()
                s["high"] = 100.0 * high[s["pieces"]].sum() \
                    / (length[s["pieces"]].sum() or 1.0)
                s["over"] = bool(
                    s["high"] > 0.0 or what != "turn" and (
                        s["rapidVolume"] > 0.0
                        or s["depthMax"] > self.length[s["tool"]] > 0.0))

    # ----------------------------------------------------------------------
    def limit(self, tool):
        if self.what == "turn":
            return 0.9
        return self.typical.get(tool, math.inf) * (1.0 + self.tolerance)

    # ----------------------------------------------------------------------
    # Largest value compared to the typical one
    # ----------------------------------------------------------------------
    def ratio(self, s):
        typical = self.typical[s["tool"]]
        return s["largest"] / typical if typical > 0.0 else 0.0

    # ----------------------------------------------------------------------
    # What was found, a line of text for every tool
    # ----------------------------------------------------------------------
    def summary(self, unit="mm"):
        def show(value):
            if self.what != "radial":
                return f"{value:.2f}"
            value = min(value, 1.0)
            return _("{:.0f}° (stepover {:.1f} %)").format(
                math.degrees(math.acos(1.0 - 2.0 * value)), 100.0 * value)

        def distance(tool):
            value = self.typical[tool] * self.tolerance
            if self.what == "radial":
                value *= self.engagement.diameters[tool]
            per = f"3/{unit}" if self.what == "volume" else ""
            return f"{value:.3g} {unit}{per}"

        if self.what == "turn":
            return "\n".join(
                _("T{}: lines with an abrupt turn: {}").format(
                    tool, sum(line["over"] for line in self.lines.values()
                              if line["tool"] == tool))
                for tool in self.tools)
        return "\n".join(
            _("T{}: typical {}, tolerance {}, limit {}, largest {}. Lines "
              "over the limit: {}, {:.2f} % of the cut").format(
                tool, show(self.typical[tool]), distance(tool),
                show(self.limit(tool)), show(s["largest"]),
                sum(line["over"] for line in self.lines.values()
                    if line["tool"] == tool), s["high"])
            for tool, s in self.tools.items())

    # ----------------------------------------------------------------------
    # Lines over the limit, the worst first
    # ----------------------------------------------------------------------
    def worst(self):
        levels = self.levels()
        return sorted(
            (key for key, s in self.lines.items() if s["over"]),
            key=lambda key: (-levels[key], -self.ratio(self.lines[key])))

    # ----------------------------------------------------------------------
    # {(block, line): level} to color the lines by: 0.5 is typical, 1 over the
    # limit, 2 a rapid in the stock, -1 a rapid in the air. Turns: 0.5 is
    # straight, 1 a corner of 90 degrees
    # ----------------------------------------------------------------------
    def levels(self):
        res = {}
        for key, s in self.lines.items():
            ratio = self.ratio(s)
            if self.what == "turn":
                res[key] = 0.5 + ratio / 2.0
            elif s["rapidVolume"] > 0.0:
                res[key] = 2.0
            elif s["length"] == 0.0:
                if self.engagement.pieces["rapid"][s["pieces"]].all():
                    res[key] = -1.0
            elif s["over"]:
                res[key] = 1.0
            elif ratio <= 1.0:
                res[key] = ratio / 2.0
            else:  # squared: small differences are only noise
                res[key] = 0.5 + ((ratio - 1.0) / self.tolerance) ** 2 / 2.0
        return res

    # ----------------------------------------------------------------------
    @staticmethod
    def note(s):
        if s["rapidVolume"] > 0.0:
            return f"RAPID IN STOCK vol={s['rapidVolume']:.2f}"
        words = []
        if s["length"] > 0.0:
            words.append(f"rad={s['radialMax']:.0f} ap={s['depthMax']:.2f} "
                         f"vol={s['volumeMax']:.2f}")
        if s["plunge"] > 0.0:
            words.append(f"plunge={s['plunge']:.2f} face={s['face']:.0f}")
        if words and s["over"]:
            words.append("HIGH")
        return " ".join(words)

    # ----------------------------------------------------------------------
    # The program with the results in a comment on every line
    # ----------------------------------------------------------------------
    def annotated(self, gcode, unit="mm"):
        res = []
        for bid, src in enumerate(gcode.blocks):
            if src.name() == SUMMARY:
                continue
            block = Block(src)
            for lid, line in enumerate(src):
                s = self.lines.get((bid, lid))
                note = s and self.note(s)
                block[lid] = NOTE.sub("", line) + (
                    f" (E: {note})" if note else "")
            res.append(block.text())
        block = Block(SUMMARY)
        block.extend((
            "(Largest values on the line: rad = radial engagement in degrees,"
            f" ap = depth in {unit})",
            f"(vol = volume in {unit}3 per {unit} of the move, plunge = depth"
            " drilled, face = its % of the tool face)"))
        for tool, s in self.tools.items():
            block.append(
                f"(T{tool} D{self.engagement.diameters[tool]:g}: rad mean "
                f"{s['radial']:.0f} 95% {s['radial95']:.0f} max "
                f"{s['radialMax']:.0f}, ap max {s['depthMax']:.2f}, vol mean "
                f"{s['volume']:.2f} max {s['volumeMax']:.2f})")
        res.append(block.text())
        return "".join(res)


# =============================================================================
# 0 blue .. 0.5 green .. 1 and more red, -1 light blue
def color(level):
    if level < 0.0:
        return 0x80C0FF
    hue = (1.0 - min(level, 1.0)) * 0.66
    r, g, b = (int(c * 255) for c in colorsys.hsv_to_rgb(hue, 1.0, 0.9))
    return (r << 16) + (g << 8) + b


# =============================================================================
class Results(Toplevel):
    COLUMNS = (
        (_("Line"), 8), (_("Name"), 26), (_("Tool"), 5),
        (_("Radial ° mean"), 12), (_("95 %"), 5), (_("max"), 5),
        (_("Width max"), 9), (_("Axial mean"), 10), (_("max"), 6),
        (_("Volume mean"), 12), (_("max"), 7), (_("% of typical"), 10),
        (_("Over limit %"), 10), (_("Plunge"), 7), (_("Face %"), 7))

    def __init__(self, app, report, message):
        Toplevel.__init__(self, app)
        self.transient(app)
        self.title(_("Tool engagement"))
        self.app = app
        self.report = report
        self.blocks = [Block(block) for block in app.gcode.blocks]
        self.view = StringVar(value="blocks")
        self.over = BooleanVar(value=True)
        self.colored = BooleanVar(value=True)
        self.what = StringVar(value=report.what)
        self.tolerance = StringVar(value=f"{100 * report.tolerance:g}")
        self.summary = StringVar()

        frame = Frame(self)
        frame.pack(side=TOP, fill=X, padx=5, pady=2)
        for value, text in (("blocks", _("Blocks")), ("tools", _("Tools")),
                            ("lines", _("Lines"))):
            Radiobutton(frame, text=text, value=value, variable=self.view,
                        command=self.fill).pack(side=LEFT)
        Checkbutton(frame, text=_("Only lines over the limit"),
                    variable=self.over, command=self.fill).pack(side=LEFT)

        legend = Canvas(frame, width=120, height=12, highlightthickness=0)
        for x in range(120):
            legend.create_line(x, 0, x, 12, fill=f"#{color(x / 119):06x}")
        legend.pack(side=RIGHT, padx=5)
        tkExtra.Balloon.set(legend, _(
            "Blue: hardly cuts, green: typical, red: over the limit. Rapid "
            "moves are light blue, red in the stock. Turns: green is straight, "
            "red a corner of 90° or more after a long run, for rapids too"))
        for value, text in (("turn", _("Turns")),
                            ("volume", _("Volumetric")),
                            ("depth", _("Axial")), ("radial", _("Radial"))):
            Radiobutton(frame, text=text, value=value, variable=self.what,
                        command=self.judge).pack(side=RIGHT)
        Checkbutton(frame, text=_("Color toolpath"), variable=self.colored,
                    command=self.paint).pack(side=RIGHT)

        frame = Frame(self)
        frame.pack(side=TOP, fill=X, padx=5, pady=2)
        Label(frame, textvariable=self.summary, justify=LEFT).pack(side=LEFT)
        spin = Spinbox(frame, from_=5, to=500, increment=5, width=5,
                       textvariable=self.tolerance, command=self.judge)
        spin.bind("<Return>", lambda e: self.judge())
        spin.bind("<KP_Enter>", lambda e: self.judge())
        spin.pack(side=RIGHT)
        tkExtra.Balloon.set(spin, _(
            "How much over the typical value is still fine. The toolpath is "
            "not measured again"))
        Label(frame, text=_("Tolerance (%)")).pack(side=RIGHT)

        frame = Frame(self)
        frame.pack(side=BOTTOM, fill=X, padx=5, pady=5)
        for text, command in (
                (_("Previous"), lambda: self.step(-1)),
                (_("Next worst"), lambda: self.step(1)),
                (_("Copy as CSV"), self.copy),
                (_("Export annotated g-code"), self.export)):
            Button(frame, text=text, command=command).pack(side=LEFT)
        Button(frame, text=_("Close"), command=self.close).pack(side=RIGHT)
        Label(self, text=message, justify=LEFT, anchor="w").pack(
            side=BOTTOM, fill=X, padx=5)

        self.list = tkExtra.ColorMultiListbox(
            self, [(text, width, None) for text, width in self.COLUMNS],
            height=16)
        self.list.pack(side=TOP, fill=BOTH, expand=YES, padx=5)
        self.list.bind("<<ListboxSelect>>", self.clicked)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        self.judge()
        app.canvas.clearSelection()  # its highlight would hide the colors

    # ----------------------------------------------------------------------
    def judge(self):
        try:
            tolerance = max(0.0, float(self.tolerance.get()) / 100.0)
        except ValueError:
            return
        self.report.judge(self.what.get(), tolerance)
        self.worst = self.report.worst()
        self.position = -1
        self.summary.set(self.report.summary("in" if CNC.inch else "mm"))
        self.fill()
        self.paint()

    # ----------------------------------------------------------------------
    # {text of the first column: ((block, line or None) or None, row)}
    # ----------------------------------------------------------------------
    def rows(self):
        r = self.report
        view = self.view.get()
        res = {}
        for key, s in getattr(r, view).items():
            if view == "lines":
                if self.over.get() and not s["over"]:
                    continue
                item, text, name = key, f"{key[0]}:{key[1]}", s["text"]
            elif view == "blocks":
                item, name = (key[0], None), self.blocks[key[0]].name()
                text = str(key[0]) if str(key[0]) not in res \
                    else f"{key[0]} T{key[1]}"
            else:
                item, text = None, f"T{key}"
                name = self.app.tools["EndMill"].label(key)
            res[text] = item, s["over"], (
                text, name, s["tool"], f"{s['radial']:.0f}",
                f"{s['radial95']:.0f}", f"{s['radialMax']:.0f}",
                f"{s['widthMax']:.2f}", f"{s['depth']:.2f}",
                f"{s['depthMax']:.2f}", f"{s['volume']:.2f}",
                f"{s['volumeMax']:.2f}", f"{100 * r.ratio(s):.0f}",
                f"{s['high']:.1f}", f"{s['plunge']:.2f}", f"{s['face']:.0f}")
        return res

    # ----------------------------------------------------------------------
    def fill(self):
        self.list.delete(0, END)
        self.shown = self.rows()
        for _item, over, row in self.shown.values():
            self.list.insert(END, row)
            if over:
                self.list.itemconfig(END, foreground="red")

    # ----------------------------------------------------------------------
    def clicked(self, event=None):
        sel = self.list.curselection()
        if sel:
            item = self.shown[self.list.listbox(0).get(sel[0])][0]
            if item is not None:
                self.goto(item)

    # ----------------------------------------------------------------------
    # The program is still the measured one?
    # ----------------------------------------------------------------------
    def valid(self):
        ok = self.app.gcode.blocks == self.blocks  # the same lines
        if not ok:
            self.app.setStatus(
                _("The program was changed, run Engagement again"))
        return ok

    # ----------------------------------------------------------------------
    def goto(self, item):
        if not self.valid():
            return
        block = self.app.gcode.blocks[item[0]]
        if item[1] is not None and not block.expand:
            block.expand = True
            self.app.editor.fill()
        self.app.select([item], False, True)

    # ----------------------------------------------------------------------
    def step(self, by):
        if not self.worst:
            self.app.setStatus(_("No line is over the limit"))
            return
        self.position = max(0, self.position + by) % len(self.worst)
        key = self.worst[self.position]
        self.goto(key)
        self.app.setStatus(
            f"{self.position + 1}/{len(self.worst)}: "
            + self.report.note(self.report.lines[key]))

    # ----------------------------------------------------------------------
    def paint(self):
        if not self.valid():
            return
        levels = self.report.levels() if self.colored.get() else {}
        # The worst on top: overcuts return over the same line in the air
        self.app.canvas.setColors({
            self.app.gcode.blocks[bid].path(lid): color(levels[bid, lid])
            for bid, lid in sorted(levels, key=levels.get)})

    # ----------------------------------------------------------------------
    def copy(self):
        rows = [[text for text, _width in self.COLUMNS]]
        rows += [row for _item, _over, row in self.shown.values()]
        self.clipboard_clear()
        self.clipboard_append("\n".join(
            ",".join('"' + str(c).replace('"', '""') + '"' for c in row)
            for row in rows))

    # ----------------------------------------------------------------------
    def export(self):
        if not self.valid():
            return
        name = os.path.splitext(
            os.path.basename(self.app.gcode.filename or "program"))[0]
        filename = bFileDialog.asksaveasfilename(
            master=self,
            title=_("Export annotated g-code"),
            initialfile=os.path.join(
                Utils.getUtf("File", "dir"), name + "-engagement.ngc"),
            filetypes=[(_("G-Code"), "*.ngc"), (_("All"), "*")])
        if not filename:
            return
        try:
            with open(filename, "w", encoding="utf-8") as f:
                f.write(self.report.annotated(
                    self.app.gcode, "in" if CNC.inch else "mm"))
        except OSError as e:
            messagebox.showerror(_("Engagement"), str(e), parent=self)
            return
        self.app.setStatus(_("Saved {}").format(filename))

    # ----------------------------------------------------------------------
    def close(self):
        self.destroy()
        self.app.canvas.setColors({})


# =============================================================================
class Tool(Plugin):
    __doc__ = _("Measure the engagement of the tool on every line")

    def __init__(self, master):
        Plugin.__init__(self, master, "Engagement")
        self.icon = "stats"
        self.group = "CAM"
        self.order = 210
        self.window = None
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill"),
             _("Used for the whole program, or before the first tool change "
               "when they are enabled")),
            ("ToolChange", "bool", False, _("Enable M6 toolchange"),
             _("Switch to the end mill with the number in T<n> M6. The tool "
               "numbers in the program must be the ones of your end mills")),
            ("StockTop", "mm", 0.0, _("Stock top Z")),
            ("Stepover", "float", "", _("Expected stepover (% of diameter)"),
             _("The typical one is found in the toolpath when empty")),
            ("Depth", "mm", "", _("Expected depth of cut"),
             _("The typical one is found in the toolpath when empty. With the "
               "stepover it gives the expected volume too")),
            ("Tolerance", "float", 20.0, _("Tolerance (%)"),
             _("Stepover, depth or volume higher than expected by more than "
               "this is over the limit: 10 % allows 27.5 % stepover instead "
               "of 25 %. Can be changed in the results too")),
            ("Resolution", "int", 128, _("Resolution"),
             _("Cells per diameter of the smallest tool. More is slower and "
               "more accurate")),
        ]
        self.help = _("""Mills the program in a virtual stock and measures how much of the tool is in the material, for every line, block and tool. The program is not changed.

* Radial: angle of the tool in the material
* Axial: depth of the cut
* Volumetric: material removed per length of the move
* Turns: where the machine has to slow down or may ring because the toolpath changes its direction abruptly, whatever is cut there. A corner of 90 degrees or more next to a run of at least 1 mm is red. Smaller angles, turns along an arc and corners shortly after each other are less: yellow is 45 degrees in a corner, or 90 degrees along 1 mm. Straight lines and large arcs are green. A corner colors the lines on both sides. Rapid moves are the same as the other ones. Turns from and to plunges and retracts are not counted. It is only the shape of the toolpath, the feed and the parameters of the machine are not used. The tolerance is not used either, and "% of typical" is how bad the turn is
* Plunges are listed separately, by their depth and the part of the tool face which cuts

There is nothing to set up for a toolpath with constant engagement: the typical value of each tool is found in the toolpath, and the lines over it by more than the tolerance are listed. The toolpath is green where the engagement is typical, blue where the tool hardly cuts and red over the limit. Rapid moves are light blue, and red when they go through the material by more than a cell of the height map, whatever the tolerance.

Check that the typical stepover and depth shown in the results are the ones you wanted. If the tool is used for different kinds of cuts, select the blocks of one of them, or set the expected stepover and depth.

A helical entry is a full slot, so it is over the radial limit. But it is shallow after Cut: Volumetric tells how much it really loads the tool.

All enabled blocks are milled. If some blocks are selected, only those are reported. The results can be exported as g-code with a comment on every line.

All tools are measured as flat end mills. There is material everywhere the tool reaches below the stock top. Where the real stock ends sooner, the engagement is lower than shown. To measure that, add a block before the toolpath which mills away what is not there, and select only the other blocks. Don't forget to disable it before running the program.
""")
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        if self["endmill"]:
            self.master["endmill"].makeCurrent(self["endmill"])
        endmill = app.tools["EndMill"]
        current = str(endmill["number"])
        warnings = []

        def size(tool, field):
            try:
                return self.master.fromMm(float(endmill.get(tool, field)))
            except ValueError:
                return 0.0

        def diameter(tool):
            if endmill.get(tool, "shape") not in ("", "Square End"):
                warnings.append(_("T{} is measured as a flat end mill")
                                .format(tool))
            d = size(tool, "diameter")
            if d <= 0.0:
                warnings.append(_("T{} has no diameter, T{} is used instead")
                                .format(tool, current))
                d = size(current, "diameter")
            return d

        def progress(done):
            app.statusbar.setProgress(100.0 * done)
            return app.cancelled()

        if size(current, "diameter") <= 0.0:
            messagebox.showerror(_("Engagement"),
                                 _("The end mill has no diameter"), parent=app)
            return
        if self.window is not None and self.window.winfo_exists():
            self.window.close()

        app.busy()
        try:
            engagement = Engagement(
                app.gcode, current, diameter, self.fromMm("StockTop"),
                resolution=int(self["Resolution"] or 128),
                changes=self["ToolChange"])
            if engagement.empty:
                messagebox.showwarning(
                    _("Engagement"),
                    _("Nothing is cut: no toolpath is below the stock top"),
                    parent=app)
                return
            app.setCancellable(True)
            app.statusbar.setLimits(0, 100)
            app.setStatus(_("Measuring tool engagement"), True)
            try:
                finished = engagement.run(progress)
            finally:
                app.statusbar.clear()
                app.setCancellable(False)
            if not finished:
                app.setStatus(_("Engagement cancelled"))
                return
            # up to 200 MB, not used any more
            engagement.stock = engagement.A = engagement.B = None
            selected = {li.bid for li in engagement.lines}.intersection(
                app.editor.getSelectedBlocks())
            report = Report(
                engagement, lambda tool: size(tool, "length"), selected,
                float(self["Stepover"] or 0.0) / 100.0,
                float(self["Tolerance"] or 0.0) / 100.0,
                abs(self.fromMm("Depth")))
        finally:
            app.notBusy()
        if selected:
            warnings.append(_("Only the selected blocks are listed"))
        smallest = min(engagement.diameters.values())
        if engagement.h > 1.01 * smallest / 32:
            warnings.append(_("The stock is large, only {:.0f} cells per tool "
                              "diameter: inaccurate")
                            .format(smallest / engagement.h))
        app.setStatus(_("Engagement: {} lines over the limit").format(
            len(report.worst())))
        self.window = Results(app, report, "\n".join(warnings))
