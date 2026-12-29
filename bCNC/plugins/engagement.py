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
    Checkbutton, Frame, Label, Radiobutton, StringVar, Toplevel, messagebox)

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
STEEP = 0.25  # XY part of the length of a move, less is a plunge
NOTE = re.compile(r"\s*\(E: [^()]*\)$")
SUMMARY = "Engagement"  # name of the block added by the export

# A line of the program that moves the tool
Line = namedtuple("Line", "bid lid text tool")

# Lengths of the parts of the moves with the same engagement: line, length,
# rapid, plunge, radial (deg), width, depth, volume per length, cut part of
# the face of the tool
PIECE = numpy.dtype([
    ("line", int), ("length", float), ("rapid", bool), ("plunge", bool),
    ("radial", float), ("width", float), ("depth", float), ("volume", float),
    ("face", float)])


# =============================================================================
class Engagement:
    def __init__(self, gcode, tool, diameter, top=0.0, margin=None,
                 resolution=64):
        """tool: T number (str) used before the first M6, diameter: function
        returning the diameter of a T number"""
        self.top = top
        self.lines = []
        self._parse(gcode, tool)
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
    def _parse(self, gcode, tool):
        cnc = copy.copy(gcode.cnc)  # CNC() would reset the margins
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
                if cnc.m6:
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
        # Rows of moves without a sharp corner, stepped as one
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
            row = self._row(
                points, cum, self.diameters[tool[i]], plunge[i],
                progress and (lambda s, done=done: progress(
                    (done + s) / total)))
            if row is None:
                return False
            s, values = row
            # Split the steps at the ends of the lines
            ends = numpy.union1d(s, cum)
            part = numpy.zeros(len(ends) - 1, PIECE)
            mid = (ends[1:] + ends[:-1]) / 2.0
            part["length"] = numpy.diff(ends)
            part["line"] = self.line[i:j][numpy.searchsorted(cum, mid) - 1]
            part["rapid"], part["plunge"] = self.rapid[i], plunge[i]
            step = numpy.searchsorted(s, mid) - 1
            for k, name in enumerate(PIECE.names[4:]):
                part[name] = values[step, k]
            pieces.append(part)
            done += cum[-1]
        self.pieces = numpy.concatenate(pieces)
        return True

    # ----------------------------------------------------------------------
    # One row of moves: the ends of the steps and what was cut in each
    # ----------------------------------------------------------------------
    def _row(self, points, cum, D, plunge, progress):
        h, R = self.h, D / 2.0
        low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
        H, W = self.stock.shape
        size = numpy.array((W, H)) * h
        if (points[:, 2].min() >= self.top or (high + R < self.origin).any()
                or (low - R > self.origin + size).any()):
            return cum[[0, -1]], numpy.zeros((1, 5))  # over or off the stock

        n = max(1, int(math.ceil(cum[-1] / max(D / 16.0, 4.0 * h))))
        s = numpy.linspace(0.0, cum[-1], n + 1)
        x, y, z = (numpy.interp(s, cum, points[:, k]) for k in range(3))
        # in cells, their centers at whole numbers
        x = (x - self.origin[0]) / h - 0.5
        y = (y - self.origin[1]) / h - 0.5
        r = R / h
        step = cum[-1] / n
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
            cy, cx = numpy.nonzero(cut)
            dx, dy = cx + x0 - x[i], cy + y0 - y[i]
            inside = dx * dx + dy * dy <= r * r
            if not inside.any():
                continue
            cy, cx, dx, dy = (a[inside] for a in (cy, cx, dx, dy))
            old = window[cy, cx].astype(float) - z[i]
            window[cy, cx] = z[i]
            depth = old.max()
            volume = old.sum() * h * h / step
            face = min(1.0, len(old) / (math.pi * r * r))
            if plunge:
                # depth is the part of the step in the material
                values[i - 1] = 0.0, 0.0, min(1.0, depth / step), volume, face
                continue
            # The side of the tool: without the floor cut by going down
            side = old > max(z[i - 1] - z[i], 0.0) + max(SIDE * depth, tol)
            mx, my = x[i] - x[i - 1], y[i] - y[i - 1]
            move = math.hypot(mx, my)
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
    def stats(self, index, low, high):
        p = self.pieces[index]
        cut = p[~p["rapid"] & ~p["plunge"]]
        radial, weight = cut["radial"], cut["length"]
        res = {"length": weight.sum()}
        total = res["length"] or 1.0
        for name in ("radial", "width", "depth", "volume"):
            res[name] = (cut[name] * weight).sum() / total
            res[name + "Max"] = cut[name].max(initial=0.0)
        order = numpy.argsort(radial)
        k = numpy.searchsorted(numpy.cumsum(weight[order]), 0.95 * total)
        res["radial95"] = radial[order[min(k, len(order) - 1)]] \
            if len(order) else 0.0
        res["low"] = 100.0 * weight[radial < low].sum() / total
        res["high"] = 100.0 * weight[radial > high].sum() / total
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
    def __init__(self, engagement, low, high, reference, length, bids=None):
        """length: function returning the cutting length of a T number,
        bids: report only these blocks"""
        self.engagement = e = engagement
        self.high = high
        self.reference = reference
        self.lines = {}  # (block, line): stats
        blocks, tools, over = {}, {}, set()
        for i, (line, index) in enumerate(zip(e.lines, e.lineSlices())):
            if bids and line.bid not in bids or index.start == index.stop:
                continue
            s = e.stats(index, low, high)
            s.update(tool=line.tool, text=line.text)
            s["over"] = bool(
                s["radialMax"] > high or s["rapidVolume"] > 0.0
                or s["depthMax"] > length(line.tool) > 0.0)
            self.lines[line.bid, line.lid] = s
            pieces = numpy.arange(index.start, index.stop)
            blocks.setdefault((line.bid, line.tool), []).append(pieces)
            tools.setdefault(line.tool, []).append(pieces)
            if s["over"]:
                over |= {(line.bid, line.tool), line.tool}
        self.blocks, self.tools = (
            {key: dict(e.stats(numpy.concatenate(pieces), low, high),
                       tool=key[1] if group is blocks else key,
                       over=key in over)
             for key, pieces in group.items()} for group in (blocks, tools))

    # ----------------------------------------------------------------------
    # Part of a full slot at the reference depth
    # ----------------------------------------------------------------------
    def load(self, s):
        slot = self.engagement.diameters[s["tool"]] * self.reference
        return s["volumeMax"] / slot if slot > 0.0 else 0.0

    # ----------------------------------------------------------------------
    # Lines over the limits, the worst first
    # ----------------------------------------------------------------------
    def worst(self):
        return sorted(
            (key for key, s in self.lines.items() if s["over"]),
            key=lambda key: (self.lines[key]["rapidVolume"] == 0.0,
                             -self.lines[key]["radialMax"]))

    # ----------------------------------------------------------------------
    # {(block, line): 0..1} to color the lines by, 2 is a rapid in the stock
    # ----------------------------------------------------------------------
    def levels(self, what):
        res = {}
        for key, s in self.lines.items():
            if s["rapidVolume"] > 0.0:
                res[key] = 2.0
            elif s["length"] > 0.0:
                res[key] = min(1.0, {
                    "radial": s["radialMax"] / max(self.high, 1.0),
                    "axial": s["depthMax"] / (self.reference or 1.0),
                    "volumetric": self.load(s)}[what])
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
# 0 blue .. 1 red, more is magenta
def color(level):
    hue = 0.83 if level > 1.0 else (1.0 - level) * 0.66
    r, g, b = (int(c * 255) for c in colorsys.hsv_to_rgb(hue, 1.0, 0.9))
    return (r << 16) + (g << 8) + b


# =============================================================================
class Results(Toplevel):
    COLUMNS = (
        (_("Line"), 8), (_("Name"), 26), (_("Tool"), 5),
        (_("Radial ° mean"), 12), (_("95 %"), 5), (_("max"), 5),
        (_("Width max"), 9), (_("Axial mean"), 10), (_("max"), 6),
        (_("Volume mean"), 12), (_("max"), 7), (_("% of slot"), 8),
        (_("Low %"), 6), (_("High %"), 6), (_("Plunge"), 7),
        (_("Face %"), 7))

    def __init__(self, app, report, message):
        Toplevel.__init__(self, app)
        self.transient(app)
        self.title(_("Tool engagement"))
        self.app = app
        self.report = report
        self.blocks = [Block(block) for block in app.gcode.blocks]
        self.worst = report.worst()
        self.position = -1
        self.view = StringVar(value="blocks")
        self.over = BooleanVar(value=True)
        self.colored = BooleanVar(value=True)
        self.what = StringVar(value="radial")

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
            "From nothing to the radial limit, the reference depth or a full "
            "slot at that depth. Magenta: rapid move in the stock"))
        for value, text in (("volumetric", _("Volumetric")),
                            ("axial", _("Axial")), ("radial", _("Radial"))):
            Radiobutton(frame, text=text, value=value, variable=self.what,
                        command=self.paint).pack(side=RIGHT)
        Checkbutton(frame, text=_("Color toolpath"), variable=self.colored,
                    command=self.paint).pack(side=RIGHT)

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
        self.fill()
        self.paint()
        app.canvas.clearSelection()  # its highlight would hide the colors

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
                f"{s['volumeMax']:.2f}", f"{100 * r.load(s):.0f}",
                f"{s['low']:.0f}", f"{s['high']:.1f}", f"{s['plunge']:.2f}",
                f"{s['face']:.0f}")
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
        levels = self.report.levels(self.what.get()) \
            if self.colored.get() else {}
        self.app.canvas.setColors({
            self.app.gcode.blocks[bid].path(lid): color(level)
            for (bid, lid), level in levels.items()})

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
        self.group = "Development"
        self.window = None
        self.variables = [
            ("name", "db", "", _("Name")),
            ("endmill", "db", "", _("End Mill"),
             _("Used before the first tool change (T<n> M6)")),
            ("StockTop", "mm", 0.0, _("Stock top Z")),
            ("Margin", "mm", "", _("Stock margin"),
             _("Stock around the toolpath, the tool radius when empty")),
            ("RefDepth", "mm", "", _("Reference depth"),
             _("The volume is compared to a full slot this deep. Depth "
               "Increment of the material when empty")),
            ("MaxRadial", "float", 60.0, _("Largest radial engagement (deg)"),
             _("180 is a slot, 90 half of the tool diameter, 37 is 10 % of "
               "it")),
            ("MinRadial", "float", 10.0,
             _("Smallest radial engagement (deg)")),
            ("Resolution", "int", 64, _("Resolution"),
             _("Cells per diameter of the smallest tool. More is slower and "
               "more accurate")),
        ]
        self.help = _("""Mills the program in a virtual stock and measures how much of the tool is in the material, for every line, block and tool. The program is not changed.

* Radial: angle of the tool in the material
* Axial: depth of the cut
* Volumetric: material removed per length of the move
* Plunges are listed separately, by their depth and the part of the tool face which cuts

All enabled blocks are milled. If some blocks are selected, only those are reported. The results can be exported as g-code with a comment on every line.

All tools are measured as flat end mills. The stock is a box around the toolpath.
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
                self.fromMm("Margin", None),
                int(self["Resolution"] or 64))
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
            engagement.stock = None  # up to 144 MB, not used any more
            selected = {li.bid for li in engagement.lines}.intersection(
                app.editor.getSelectedBlocks())
            report = Report(
                engagement, float(self["MinRadial"] or 0.0),
                float(self["MaxRadial"] or 180.0),
                self.fromMm("RefDepth") or CNC.vars["stepz"],
                lambda tool: size(tool, "length"), selected)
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
