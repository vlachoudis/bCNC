# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2018 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

"""Document layer: Block, Probe, Orient, and GCode file operations.

CAM strategies live in ``bcam`` / plugins (``apply_*``); this module handles
``toPath``/``fromPath``/``importPath``, undo, load/save of bCNC G-code, and
editor transforms. Other file formats live in the ``fileformats`` package.
"""

import copy
import math
import os
import re
import sys
from collections import ChainMap
from contextlib import contextmanager
from itertools import chain

import Interpreter
import undo
import Unicode
from bmath import (
    solveOverDetermined,
    sqrt,
    atan2,
    cos,
    sin,
    Matrix,
    Vector,
)
from bpath import EPS, Path, Segment, eq
import bcam

from CNC import CNC, ERROR_HANDLING, MODAL_MODES, SKIP, XY, XZ, YZ

IDPAT = re.compile(r".*\bid:\s*(.*?)\)")
OPPAT = re.compile(r"(.*)\[(.*)\]")
# operations not valid anymore for new paths generated from a block
STALE_OPS = ("cut", "helicut", "reverse", "climb", "conventional", "cw",
             "ccw", "in", "out", "pocket", "island", "tab")
BLOCKPAT = re.compile(r"^\(Block-([A-Za-z]+):\s*(.*)\)")
# brackets of a disabled line: a comment cannot have parentheses inside
COMMENTED = str.maketrans({"(": "[", ")": "]", "[": r"\[", "]": r"\]"})
UNCOMMENTED = {"[": "(", "]": ")", r"\[": "[", r"\]": "]"}
UNCOMMENT = re.compile(r"\\?[\[\]]")

TOLERANCE = 1e-7
# decimals of the coordinates bCNC writes, far below EPS: the code is the
# geometry as it was, not rounded (Round is what rounds it, to CNC.digits)
DECIMALS = 7
MOTION = re.compile(r"G0*[0-3]$", re.IGNORECASE)  # G0 G1 G2 G3
PLANE = re.compile(r"G0*1[7-9]$", re.IGNORECASE)  # G17 G18 G19
# Words a run from a line can not go over: offsets, inverse time feed, rotary
UNSKIPPABLE = re.compile(r"[ABC]|G(10|43|52|92|93)(\.|$)")
PLANE_WORD = {XY: "G17", XZ: "G18", YZ: "G19"}
LINENUMBER = re.compile(r"^\s*(N\d+\s*)?", re.IGNORECASE)
CUT_HERE = "( ---------- cut-here ---------- )"  # Join/Split marker
# T3 M6, also commented out
TOOLCHANGE = re.compile(r"[;\s]*T\d+\s*M0*6(?![\d.])", re.I)
# Around the closed start of a path: Cut repeats it down to the depth of each
# pass. With nothing between them there is no material at the start.
HELICAL_START = "(helical-entry-start)"
HELICAL_DONE = "(helical-entry-done)"


# the line with the motion G<g> written first (after its number)
def withMotion(line, g):
    return LINENUMBER.sub(lambda m: f"{m.group(0)}G{g} ", line, count=1)


# -----------------------------------------------------------------------------
# Return a value combined from two dictionaries new/old
# -----------------------------------------------------------------------------
def getValue(name, new, old, default=0.0):
    try:
        return new[name]
    except Exception:
        try:
            return old[name]
        except Exception:
            return default


# =============================================================================
# Probing class and linear interpolation
# =============================================================================
class Probe:
    def __init__(self):
        self.init()

    # ----------------------------------------------------------------------
    def init(self):
        self.filename = ""
        self.xmin = 0.0
        self.ymin = 0.0
        self.zmin = -10.0

        self.xmax = 10.0
        self.ymax = 10.0
        self.zmax = 3.0

        self._xstep = 1.0
        self._ystep = 1.0

        self.xn = 5
        self.yn = 5

        self.points = []  # probe points
        self.matrix = []  # 2D matrix with Z coordinates
        self.zeroed = False  # if probe was zeroed at any location
        self.start = False  # start collecting probes
        self.saved = False

    # ----------------------------------------------------------------------
    def clear(self):
        del self.points[:]
        del self.matrix[:]
        self.zeroed = False
        self.start = False
        self.saved = False

    # ----------------------------------------------------------------------
    def isEmpty(self):
        return len(self.matrix) == 0

    # ----------------------------------------------------------------------
    def makeMatrix(self):
        del self.matrix[:]
        for j in range(self.yn):
            self.matrix.append([0.0] * (self.xn))

    # ----------------------------------------------------------------------
    # Load autolevel information from file
    # ----------------------------------------------------------------------
    def load(self, filename=None):
        if filename is not None:
            self.filename = filename
        self.clear()
        self.saved = True

        def read(f):
            while True:
                line = f.readline()
                assert line, "Read an empty line, please check file IO settings"
                line = line.strip()
                if line:
                    return map(float, line.split())

        f = open(self.filename)
        self.xmin, self.xmax, self.xn = read(f)
        self.ymin, self.ymax, self.yn = read(f)
        self.zmin, self.zmax, feed = read(f)
        CNC.vars["prbfeed"] = feed

        self.xn = max(2, int(self.xn))
        self.yn = max(2, int(self.yn))

        self.makeMatrix()
        self.xstep()
        self.ystep()

        self.start = True
        try:
            for j in range(self.yn):
                for i in range(self.xn):
                    self.add(*read(f))
        except Exception:
            raise
        f.close()

    # ----------------------------------------------------------------------
    # Save level information to file
    # ----------------------------------------------------------------------
    def save(self, filename=None):
        if filename is None:
            filename = self.filename

        fn, ext = os.path.splitext(filename)
        ext = ext.lower()

        f = open(filename, "w")
        if ext != ".xyz":
            self.filename = filename
            f.write(f"{self.xmin:g} {self.xmax:g} {int(self.xn)}\n")
            f.write(f"{self.ymin:g} {self.ymax:g} {int(self.yn)}\n")
            f.write(f"{self.zmin:g} {self.zmax:g} {CNC.vars['prbfeed']:g}\n")
            f.write("\n\n")
        for j in range(self.yn):
            y = self.ymin + self._ystep * j
            for i in range(self.xn):
                x = self.xmin + self._xstep * i
                f.write(f"{x:g} {y:g} {self.matrix[j][i]:g}\n")
            f.write("\n")
        f.close()
        self.saved = True

    # ----------------------------------------------------------------------
    # Return step
    # ----------------------------------------------------------------------
    def xstep(self):
        self._xstep = (self.xmax - self.xmin) / float(self.xn - 1)
        return self._xstep

    # ----------------------------------------------------------------------
    def ystep(self):
        self._ystep = (self.ymax - self.ymin) / float(self.yn - 1)
        return self._ystep

    # ----------------------------------------------------------------------
    # Return the code needed to scan margins for autoleveling
    # ----------------------------------------------------------------------
    def scanMargins(self):
        lines = []
        lines.append(f"G0 X{self.xmin:.4f} Y{self.ymin:.4f}")
        lines.append(f"G0 X{self.xmin:.4f} Y{self.ymax:.4f}")
        lines.append(f"G0 X{self.xmax:.4f} Y{self.ymax:.4f}")
        lines.append(f"G0 X{self.xmax:.4f} Y{self.ymin:.4f}")
        lines.append(f"G0 X{self.xmin:.4f} Y{self.ymin:.4f}")
        return lines

    # ----------------------------------------------------------------------
    # Return the code needed to scan for autoleveling
    # ----------------------------------------------------------------------
    def scan(self):
        self.clear()
        self.start = True
        self.makeMatrix()
        x = self.xmin
        xstep = self._xstep
        lines = [
            f"G0Z{CNC.vars['safe']:.4f}",
            f"G0X{self.xmin:.4f}Y{self.ymin:.4f}",
        ]
        for j in range(self.yn):
            y = self.ymin + self._ystep * j
            for i in range(self.xn):
                lines.append(f"G0Z{self.zmax:.4f}")
                lines.append(f"G0X{x:.4f}Y{y:.4f}")
                lines.append("%wait")  # added for smoothie
                lines.append(
                    f"{CNC.vars['prbcmd']}Z{self.zmin:.4f}"
                    f"F{CNC.vars['prbfeed']:g}"
                )
                lines.append("%wait")  # added for smoothie
                x += xstep
            x -= xstep
            xstep = -xstep
        lines.append(f"G0Z{self.zmax:.4f}")
        lines.append(f"G0X{self.xmin:.4f}Y{self.ymin:.4f}")
        return lines

    # ----------------------------------------------------------------------
    # Add a probed point to the list and the 3D matrix
    # ----------------------------------------------------------------------
    def add(self, x, y, z):
        if not self.start:
            return
        i = int(round((x - self.xmin) / self._xstep))
        j = int(round((y - self.ymin) / self._ystep))
        if not (0 <= i < self.xn and 0 <= j < self.yn):
            return

        rem = abs(x - (i * self._xstep + self.xmin))
        if rem > self._xstep / 10.0:
            return

        rem = abs(y - (j * self._ystep + self.ymin))
        if rem > self._ystep / 10.0:
            return

        self.matrix[j][i] = z
        self.points.append([x, y, z])

        if len(self.points) >= self.xn * self.yn:
            self.start = False

    # ----------------------------------------------------------------------
    # Make z-level relative to the location of (x,y,0)
    # ----------------------------------------------------------------------
    def setZero(self, x, y):
        del self.points[:]
        if self.isEmpty():
            self.zeroed = False
            return
        zero = self.interpolate(x, y)
        self.xstep()
        self.ystep()
        for j, row in enumerate(self.matrix):
            y = self.ymin + self._ystep * j
            for i in range(len(row)):
                x = self.xmin + self._xstep * i
                row[i] -= zero
                self.points.append([x, y, row[i]])
        self.zeroed = True

    # ----------------------------------------------------------------------
    def interpolate(self, x, y):
        # Outside of the probed area use the height of the nearest edge,
        # extrapolating the slope of the edge cell grows without limit (#954)
        ix = min(max((x - self.xmin) / self._xstep, 0.0), self.xn - 1)
        jy = min(max((y - self.ymin) / self._ystep, 0.0), self.yn - 1)
        i = int(math.floor(ix))
        j = int(math.floor(jy))

        if i < 0:
            i = 0
        elif i >= self.xn - 1:
            i = self.xn - 2

        if j < 0:
            j = 0
        elif j >= self.yn - 1:
            j = self.yn - 2

        a = ix - i
        b = jy - j
        a1 = 1.0 - a
        b1 = 1.0 - b

        return (
            a1 * b1 * self.matrix[j][i]
            + a1 * b * self.matrix[j + 1][i]
            + a * b1 * self.matrix[j][i + 1]
            + a * b * self.matrix[j + 1][i + 1]
        )

    # ----------------------------------------------------------------------
    # Split line into multiple segments correcting for Z if needed
    # return only end points
    # ----------------------------------------------------------------------
    def splitLine(self, x1, y1, z1, x2, y2, z2):
        dx = x2 - x1
        dy = y2 - y1
        dz = z2 - z1

        if abs(dx) < 1e-10:
            dx = 0.0
        if abs(dy) < 1e-10:
            dy = 0.0
        if abs(dz) < 1e-10:
            dz = 0.0

        if dx == 0.0 and dy == 0.0:
            return [(x2, y2, z2 + self.interpolate(x2, y2))]

        # Length along projection on X-Y plane
        rxy = math.sqrt(dx * dx + dy * dy)
        dx /= rxy  # direction cosines along XY plane
        dy /= rxy
        dz /= rxy  # add correction for the slope in Z, versus the travel in XY

        i = int(math.floor((x1 - self.xmin) / self._xstep))
        j = int(math.floor((y1 - self.ymin) / self._ystep))
        if dx > 1e-10:
            tx = (
                float(i + 1) * self._xstep + self.xmin - x1
            ) / dx  # distance to next cell
            tdx = self._xstep / dx
        elif dx < -1e-10:
            # distance to next cell
            tx = (float(i) * self._xstep + self.xmin - x1) / dx
            tdx = -self._xstep / dx
        else:
            tx = 1e10
            tdx = 0.0

        if dy > 1e-10:
            ty = (
                float(j + 1) * self._ystep + self.ymin - y1
            ) / dy  # distance to next cell
            tdy = self._ystep / dy
        elif dy < -1e-10:
            # distance to next cell
            ty = (float(j) * self._ystep + self.ymin - y1) / dy
            tdy = -self._ystep / dy
        else:
            ty = 1e10
            tdy = 0.0

        segments = []
        rxy *= 0.999999999  # just reduce a bit to avoid precision errors
        while tx < rxy or ty < rxy:
            if tx == ty:
                t = tx
                tx += tdx
                ty += tdy
            elif tx < ty:
                t = tx
                tx += tdx
            else:
                t = ty
                ty += tdy
            x = x1 + t * dx
            y = y1 + t * dy
            z = z1 + t * dz
            segments.append((x, y, z + self.interpolate(x, y)))

        segments.append((x2, y2, z2 + self.interpolate(x2, y2)))
        return segments


# =============================================================================
# contains a list of machine points vs position in the gcode
# calculates the transformation matrix (rotation + translation) needed
# to adjust the gcode to match the workpiece on the machine
# =============================================================================
class Orient:
    # -----------------------------------------------------------------------
    def __init__(self):
        self.markers = []  # list of points pairs (xm, ym, x, y)
        self.paths = []
        self.errors = []
        self.filename = ""
        self.clear()

    # -----------------------------------------------------------------------
    def clear(self, item=None):
        if item is None:
            self.clearPaths()
            del self.markers[:]
        else:
            del self.paths[item]
            del self.markers[item]

        self.phi = 0.0
        self.xo = 0.0
        self.yo = 0.0
        self.valid = False
        self.saved = False

    # -----------------------------------------------------------------------
    def clearPaths(self):
        del self.paths[:]

    # -----------------------------------------------------------------------
    def add(self, xm, ym, x, y):
        self.markers.append((xm, ym, x, y))
        self.valid = False
        self.saved = False

    # -----------------------------------------------------------------------
    def addPath(self, path):
        self.paths.append(path)

    # -----------------------------------------------------------------------
    def __getitem__(self, i):
        return self.markers[i]

    # -----------------------------------------------------------------------
    def __len__(self):
        return len(self.markers)

    # -----------------------------------------------------------------------
    # Return the rotation angle phi in radians and the offset (xo,yo)
    # or none on failure
    # Transformation equation is the following
    #
    #    Xm = R * X + T
    #
    #    Xm = [xm ym]^t
    #    X  = [x y]^t
    #
    #
    #       / cosf  -sinf \   / c  -s \
    #   R = |             | = |       |
    #       \ sinf   cosf /   \ s   c /
    #
    # Assuming that the machine is squared. We could even solve it for
    # a skewed machine, but then the arcs have to be converted to
    # ellipses...
    #
    #   T = [xo yo]^t
    #
    # The overdetermined system (equations) to solve are the following
    #      c*x + s*(-y) + xo      = xm
    #      s*x + c*y    + yo      = ym
    #  <=> c*y + s*y         + yo = ym
    #
    # We are solving for the unknowns c,s,xo,yo
    #
    #       /  x1  -y1  1 0 \ / c  \    / xm1 \
    #       |  y1   x1  0 1 | | s  |    | ym1 |
    #       |  x2  -y2  1 0 | | xo |    | xm2 |
    #       |  y2   x2  0 1 | \ yo /  = | ym2 |
    #          ...                   ..
    #       |  xn  -yn  1 0 |           | xmn |
    #       \  yn   xn  0 1 /           \ ymn /
    #
    #               A            X    =    B
    #
    # Constraints:
    #   1. orthogonal system   c^2 + s^2 = 1
    #   2. no aspect ratio
    #
    # -----------------------------------------------------------------------
    def solve(self):
        self.valid = False
        if len(self.markers) < 2:
            raise Exception("Too few markers")
        A = []
        B = []
        for xm, ym, x, y in self.markers:
            A.append([x, -y, 1.0, 0.0])
            B.append([xm])
            A.append([y, x, 0.0, 1.0])
            B.append([ym])

        # The solution of the overdetermined system A X = B
        try:
            c, s, self.xo, self.yo = solveOverDetermined(Matrix(A), Matrix(B))
        except Exception:
            raise Exception("Unable to solve system")

        # Normalize the coefficients
        r = sqrt(c * c + s * s)  # length should be 1.0
        if abs(r - 1.0) > 0.1:
            raise Exception("Resulting system is too skew")

        self.phi = atan2(s, c)

        if abs(self.phi) < TOLERANCE:
            self.phi = 0.0  # rotation

        self.valid = True
        return self.phi, self.xo, self.yo

    # -----------------------------------------------------------------------
    # @return minimum, average and maximum error
    # -----------------------------------------------------------------------
    def error(self):
        # Type errors
        minerr = 1e9
        maxerr = 0.0
        sumerr = 0.0

        c = cos(self.phi)
        s = sin(self.phi)

        del self.errors[:]

        for i, (xm, ym, x, y) in enumerate(self.markers):
            dx = c * x - s * y + self.xo - xm
            dy = s * x + c * y + self.yo - ym
            err = sqrt(dx**2 + dy**2)
            self.errors.append(err)

            minerr = min(minerr, err)
            maxerr = max(maxerr, err)
            sumerr += err

        return minerr, sumerr / float(len(self.markers)), maxerr

    # -----------------------------------------------------------------------
    # Convert gcode to machine coordinates
    # -----------------------------------------------------------------------
    def gcode2machine(self, x, y):
        c = cos(self.phi)
        s = sin(self.phi)
        return c * x - s * y + self.xo, s * x + c * y + self.yo

    # -----------------------------------------------------------------------
    # Convert machine to gcode coordinates
    # -----------------------------------------------------------------------
    def machine2gcode(self, x, y):
        c = cos(self.phi)
        s = sin(self.phi)
        x -= self.xo
        y -= self.yo
        return c * x + s * y, -s * x + c * y

    # ----------------------------------------------------------------------
    # Load orient information from file
    # ----------------------------------------------------------------------
    def load(self, filename=None):
        if filename is not None:
            self.filename = filename
        self.clear()
        self.saved = True

        f = open(self.filename)
        for line in f:
            self.add(*map(float, line.split()))
        f.close()

    # ----------------------------------------------------------------------
    # Save orient information to file
    # ----------------------------------------------------------------------
    def save(self, filename=None):
        if filename is not None:
            self.filename = filename
        f = open(self.filename, "w")
        for xm, ym, x, y in self.markers:
            f.write(f"{xm:g} {ym:g} {x:g} {y:g}\n")
        f.close()
        self.saved = True


# =============================================================================
# Block of g-code commands. A gcode file is represented as a list of blocks
# - Commands are grouped as (non motion commands Mxxx)
# - Basic shape from the first rapid move command to the last rapid z raise
#   above the working surface
#
# Inherits from list and contains:
#   - a list list of gcode lines
#   - (imported shape)
# =============================================================================
class Block(list):
    def __init__(self, name=None):
        # Copy constructor
        if isinstance(name, Block):
            self.copy(name)
            return
        self._name = name
        self.enable = True  # Enabled/Visible in drawing
        self.expand = False  # Expand in editor
        self.color = None  # Custom color for path
        self._path = []  # canvas drawing paths
        self.sx = self.sy = self.sz = 0  # start  coordinates
        # (entry point first non rapid motion)
        self.ex = self.ey = self.ez = 0  # ending coordinates
        self.resetPath()

    # ----------------------------------------------------------------------
    def copy(self, src):
        self._name = src._name
        self.enable = src.enable
        self.expand = src.expand
        self.color = src.color
        self[:] = src[:]
        self._path = []
        self.sx = src.sx
        self.sy = src.sy
        self.sz = src.sz
        self.ex = src.ex
        self.ey = src.ey
        self.ez = src.ez

    # ----------------------------------------------------------------------
    def name(self):
        return self._name is None and "block" or self._name

    # ----------------------------------------------------------------------
    # @return name without the operation
    # ----------------------------------------------------------------------
    def nameNop(self):
        name = self.name()
        pat = OPPAT.match(name)
        if pat is None:
            return name
        else:
            return pat.group(1).strip()

    # ----------------------------------------------------------------------
    # Tests if block contains operation type
    # ----------------------------------------------------------------------
    def operationTest(self, op, name=None):
        if name is None:
            name = self.name()
        pat = OPPAT.match(name)
        if pat is not None:
            ops = pat.group(2)
            ops = re.split(r"\W+", ops)
            if op in ops:
                return True
        return False

    # ----------------------------------------------------------------------
    # Get block operation value
    # ----------------------------------------------------------------------
    def operationGet(self, op, name=None):
        if name is None:
            name = self.name()
        pat = OPPAT.match(name)
        if pat is not None:
            ops = pat.group(2)
            ops = re.split(",", ops)
            for opp in ops:
                t = re.split(":", opp)
                if t[0] == op:
                    return t[1]
        return None

    # ----------------------------------------------------------------------
    # Tests if block contains operation on inside of the part (-1),
    #      outside (1), or can't decide (0)
    # ----------------------------------------------------------------------
    def operationSide(self, name=None):
        if self.operationTest("pocket", name):
            return -1
        if (self.operationTest("in", name)
                and not self.operationTest("out", name)):
            return -1
        if (self.operationTest("out", name)
                and not self.operationTest("in", name)):
            return 1
        return 0

    # ----------------------------------------------------------------------
    # @return the new name with an operation (static)
    # ----------------------------------------------------------------------
    @staticmethod
    def operationName(name, operation, remove=None):
        pat = OPPAT.match(name)
        ops = []
        if pat is not None:
            name = pat.group(1).strip()
            ops = pat.group(2).split(",")
        new = operation.split(",")
        # an operation done again replaces its previous tag
        drop = {op.split(":")[0] for op in new}.union(remove or ())
        ops = [op for op in ops if op.split(":")[0] not in drop] + new
        ops = ",".join(filter(None, ops))
        return f"{name} [{ops}]" if ops else name

    # ----------------------------------------------------------------------
    # Add a new operation to the block's name
    # ----------------------------------------------------------------------
    def addOperation(self, operation, remove=None):
        self._name = Block.operationName(self.name(), operation, remove)

    # ----------------------------------------------------------------------
    def header(self):
        e = (
            self.expand
            and Unicode.BLACK_DOWN_POINTING_TRIANGLE
            or Unicode.BLACK_RIGHT_POINTING_TRIANGLE
        )
        v = self.enable and Unicode.BALLOT_BOX_WITH_X or Unicode.BALLOT_BOX
        return f"{e} {v} {self.name()} - [{len(self)}]"

    # ----------------------------------------------------------------------
    def write_header(self):
        header = ""
        header += f"(Block-name: {self.name()})\n"
        header += f"(Block-expand: {int(self.expand)})\n"
        header += f"(Block-enable: {int(self.enable)})\n"
        if self.color:
            header += f"(Block-color: {self.color})\n"
        return header

    def text(self):
        lines = self if self.enable else (
            f"(Block-X: {line.translate(COMMENTED)})" for line in self)
        return self.write_header() + "".join(f"{line}\n" for line in lines)

    def write(self, f):
        f.write(self.text())

    # ----------------------------------------------------------------------
    # Return a dump object for pickler
    # ----------------------------------------------------------------------
    def dump(self):
        return self.name(), self.enable, self.expand, self.color, self

    # ----------------------------------------------------------------------
    # Create a block from a dump object from unpickler
    # ----------------------------------------------------------------------
    @staticmethod
    def load(obj):
        name, enable, expand, color, code = obj
        block = Block(name)
        block.enable = enable
        block.expand = expand
        block.color = color
        block.extend(code)
        return block

    # ----------------------------------------------------------------------
    def append(self, line):
        if line.startswith("(Block-"):
            pat = BLOCKPAT.match(line)
            if pat:
                name, value = pat.groups()
                value = value.strip()
                if name == "name":
                    self._name = value
                    return
                elif name == "expand":
                    self.expand = bool(int(value))
                    return
                elif name == "enable":
                    self.enable = bool(int(value))
                    return
                elif name == "tab":
                    # Handled elsewhere
                    return
                elif name == "color":
                    self.color = value
                    return
                elif name == "X":  # uncomment
                    list.append(self, UNCOMMENT.sub(
                        lambda m: UNCOMMENTED[m.group()], value))
                    return
        if self._name is None and ("id:" in line) and ("End" not in line):
            pat = IDPAT.match(line)
            if pat:
                self._name = pat.group(1)
        list.append(self, line)

    # ----------------------------------------------------------------------
    def resetPath(self):
        del self._path[:]
        self.xmin = self.ymin = self.zmin = 1000000.0
        self.xmax = self.ymax = self.zmax = -1000000.0
        self.length = 0.0  # cut length
        self.rapid = 0.0  # rapid length
        self.time = 0.0

    # ----------------------------------------------------------------------
    def hasPath(self):
        return bool(self._path)

    # ----------------------------------------------------------------------
    def addPath(self, p):
        self._path.append(p)

    # ----------------------------------------------------------------------
    def path(self, item):
        try:
            return self._path[item]
        except Exception:
            return None

    # ----------------------------------------------------------------------
    def startPath(self, x, y, z):
        self.sx = x
        self.sy = y
        self.sz = z

    # ----------------------------------------------------------------------
    def endPath(self, x, y, z):
        self.ex = x
        self.ey = y
        self.ez = z

    # ----------------------------------------------------------------------
    def pathMargins(self, xyz):
        self.xmin = min(self.xmin, min(i[0] for i in xyz))
        self.ymin = min(self.ymin, min(i[1] for i in xyz))
        self.zmin = min(self.zmin, min(i[2] for i in xyz))
        self.xmax = max(self.xmax, max(i[0] for i in xyz))
        self.ymax = max(self.ymax, max(i[1] for i in xyz))
        self.zmax = max(self.zmax, max(i[2] for i in xyz))


class Line(str):
    """A line of the job, path = (block, line) in the editor"""

    def __new__(cls, text, path):
        line = super().__new__(cls, text)
        line.path = path
        return line


# =============================================================================
# Gcode file
# =============================================================================
class GCode:

    # ----------------------------------------------------------------------
    def __init__(self):
        self.cnc = CNC()
        self.header = ""
        self.footer = ""
        self.undoredo = undo.UndoRedo()
        self._undoGroup = None  # collects addUndo() inside undoGroup()
        # CAM operations delete their source blocks instead of disabling them
        self.replaceOriginal = False
        self.probe = Probe()
        self.orient = Orient()
        self.vars = {}  # local variables
        self._previewVars = {}
        self.init()

    # ----------------------------------------------------------------------
    def init(self):
        self.filename = ""
        self.blocks = []  # list of blocks
        self.vars.clear()
        self.undoredo.reset()
        self._lastModified = 0
        self._modified = False
        self.blockHeaders = True  # file has the block headers, as saved
        self.done = (-1, -1)  # last (block, line) acknowledged in the run

    # ----------------------------------------------------------------------
    # Recalculate enabled path margins
    # ----------------------------------------------------------------------
    def calculateEnableMargins(self):
        self.cnc.resetEnableMargins()
        for block in self.blocks:
            if block.enable:
                CNC.vars["xmin"] = min(CNC.vars["xmin"], block.xmin)
                CNC.vars["ymin"] = min(CNC.vars["ymin"], block.ymin)
                CNC.vars["zmin"] = min(CNC.vars["zmin"], block.zmin)
                CNC.vars["xmax"] = max(CNC.vars["xmax"], block.xmax)
                CNC.vars["ymax"] = max(CNC.vars["ymax"], block.ymax)
                CNC.vars["zmax"] = max(CNC.vars["zmax"], block.zmax)

    # ----------------------------------------------------------------------
    def isModified(self):
        return self._modified

    # ----------------------------------------------------------------------
    def resetModified(self):
        self._modified = False

    # ----------------------------------------------------------------------
    def __getitem__(self, item):
        return self.blocks[item]

    # ----------------------------------------------------------------------
    def __setitem__(self, item, value):
        self.blocks[item] = value

    # ----------------------------------------------------------------------
    # Words of a plain G-code line, None for the lines interpreted when sent
    # (python, expressions, raw controller lines) and for comments
    # ----------------------------------------------------------------------
    @staticmethod
    def words(line):
        if (line.lstrip()[:1] in ("%", "$", "{", "@")
                or "[" in line or "#" in line):
            return None
        text = Interpreter.COMMENTPAT.sub("", line).replace(" ", "")
        return CNC.breakLine(text) if text else None

    # ----------------------------------------------------------------------
    # Variables of a preview: its own layer on the session (SCRIPTING.md),
    # new for each drawing, kept for extractSegments() like the paths
    # ----------------------------------------------------------------------
    def previewScope(self, new=True):
        if new:
            self._previewVars = {}
        return ChainMap(self._previewVars, self.vars, CNC.vars)

    # ----------------------------------------------------------------------
    # Words of a line to draw, None if none. Only #x= and [expr] are
    # evaluated, in the sandbox; python and commands are skipped (#2013).
    # ----------------------------------------------------------------------
    def previewLine(self, line, scope):
        try:
            text = Interpreter.interpret(line, scope)
        except Interpreter.Refused:
            return None
        return CNC.breakLine(text) if isinstance(text, str) else None

    # ----------------------------------------------------------------------
    # add new line to list create block if necessary
    # ----------------------------------------------------------------------
    def _addLine(self, line):
        if line.startswith("(Block-name:"):
            self._blocksExist = True
            pat = BLOCKPAT.match(line)
            if pat:
                value = pat.group(2).strip()
                if not self.blocks or len(self.blocks[-1]):
                    self.blocks.append(Block(value))
                else:
                    self.blocks[-1]._name = value
                return

        # FIXME: Code to import legacy tabs can be probably removed in year
        # 2020 or so:
        if line.startswith("(Block-tab:"):
            pat = BLOCKPAT.match(line)
            if pat:
                value = pat.group(2).strip()
                items = list(map(float, value.split()))
                tablock = Block(f"legacy [tab,island,minz:{items[4]:f}]")
                tablock.color = "orange"
                tablock.extend(
                    self.fromPath(
                        bcam.tab_path(
                            items[0], items[1], items[2], items[3],
                            circ=True if len(items) < 6 else bool(items[5]),
                        ),
                        None, None, False, False, False, None, None, False,
                    )
                )
                # before the block of the tab, its lines follow
                self.blocks[-1:-1] = [tablock]
                print(
                    "WARNING: Converted legacy tabs loaded from file to new "
                    f"g-code island tabs: {tablock._name}"
                )

        if not self.blocks:
            self.blocks.append(Block("Header"))

        cmds = CNC.parseLine(line)
        if cmds is None:
            self.blocks[-1].append(line)
            return

        self.cnc.motionStart(cmds)

        # rapid move up = end of block
        if self._blocksExist:
            self.blocks[-1].append(line)
        elif self.cnc.gcmd == 0 and self.cnc.dz > 0.0:
            self.blocks[-1].append(line)
            self.blocks.append(Block())
        elif self.cnc.gcmd == 0 and len(self.blocks) == 1:
            self.blocks.append(Block())
            self.blocks[-1].append(line)
        else:
            self.blocks[-1].append(line)

        self.cnc.motionEnd()

    # ----------------------------------------------------------------------
    # Lines of a UTF-8 file. Other files are read in the encoding of the
    # system, the one bCNC used to save in on Windows
    # ----------------------------------------------------------------------
    @staticmethod
    def _readLines(filename):
        try:
            with open(filename, encoding="utf-8-sig") as f:
                return f.readlines()
        except UnicodeDecodeError:
            # the default is always UTF-8 since Python 3.15
            encoding = "locale" if sys.version_info >= (3, 10) else None
            with open(filename, encoding=encoding) as f:
                return f.readlines()

    # ----------------------------------------------------------------------
    # Load a file into editor
    # ----------------------------------------------------------------------
    def load(self, filename=None):
        if filename is None:
            filename = self.filename
        self.init()
        self.filename = filename
        try:
            self._lastModified = os.stat(self.filename).st_mtime
            lines = self._readLines(self.filename)
        except Exception:
            return False
        self.cnc.initPath()
        self.cnc.resetAllMargins()
        self._blocksExist = False
        for line in lines:
            # the last line may have no newline
            self._addLine(line.rstrip("\n").replace("\x0d", ""))
        self._trim()
        self.blockHeaders = self._blocksExist
        return True

    # ----------------------------------------------------------------------
    # Line in the file of the header and of the first line of each block, and
    # the number of lines of the file
    # ----------------------------------------------------------------------
    def fileLines(self):
        first = []
        n = 0
        for block in self.blocks:
            # saved with the block headers?
            h = self.blockHeaders and block.write_header().count("\n")
            first.append((n + 1, n + 1 + h))
            n += h + len(block)
        return first, n

    # ----------------------------------------------------------------------
    # Save to a file
    # ----------------------------------------------------------------------
    def save(self, filename=None):
        if filename is not None:
            self.filename = filename
        try:
            f = open(self.filename, "w", encoding="utf-8")
        except Exception:
            return False

        for block in self.blocks:
            block.write(f)
        f.close()
        self._lastModified = os.stat(self.filename).st_mtime
        self._modified = False
        self.blockHeaders = True
        return True

    # ----------------------------------------------------------------------
    def addBlockFromString(self, name, text):
        if not text:
            return
        block = Block(name)
        block.extend(text.splitlines())
        self.blocks.append(block)

    # ----------------------------------------------------------------------
    # If empty insert a header and a footer
    # ----------------------------------------------------------------------
    def headerFooter(self):
        if not self.blocks:
            self.addBlockFromString("Header", self.header)
            self.addBlockFromString("Footer", self.footer)
            return True
        return False

    # ----------------------------------------------------------------------
    # Position to add blocks at the end of the program: before the footer,
    # which ends it (e.g. stops the spindle)
    # ----------------------------------------------------------------------
    def endBlockPos(self):
        if self.blocks and self.blocks[-1].name() == "Footer":
            return len(self.blocks) - 1
        return len(self.blocks)

    # ----------------------------------------------------------------------
    # get document margins
    # ----------------------------------------------------------------------
    def getMargins(self):
        # Get bounding box of document
        minx, miny, maxx, maxy = 0, 0, 0, 0
        for i, block in enumerate(self.blocks):
            paths = self.toPath(i)
            for path in paths:
                minx2, miny2, maxx2, maxy2 = path.bbox()
                minx, miny, maxx, maxy = (
                    min(minx, minx2),
                    min(miny, miny2),
                    max(maxx, maxx2),
                    max(maxy, maxy2),
                )
        return minx, miny, maxx, maxy

    # ----------------------------------------------------------------------
    # convert a block to path
    # ----------------------------------------------------------------------
    def toPath(self, bid):
        block = self.blocks[bid]
        paths = []
        path = Path(block.name())
        self.initPath(bid)
        start = Vector(self.cnc.x, self.cnc.y)

        # get only first path that enters the surface
        # ignore the deeper ones
        passno = 0
        marks = ()
        toolChange = ()
        for line in block:
            if TOOLCHANGE.match(line):  # belongs to the path after it
                toolChange += (line,)
                if path and not line.lstrip().startswith(";"):
                    paths.append(path)
                    path = Path(block.name())

            # flatten helical paths
            line = re.sub(r"\s?z-?[0-9\.]+", "", line)

            # break after first depth pass
            if line == CUT_HERE:
                passno = 0
                if path:
                    paths.append(path)
                    path = Path(block.name())
                path.cutHere = True
            elif line == "(exiting)":
                # the last pass of a path ends with it, the next path
                # starts with its first pass (#1016)
                passno = 0
            if line[:5] == "(pass":
                passno += 1
            if passno > 1:
                continue
            if line == HELICAL_START:
                marks = (line,)
            elif line == HELICAL_DONE:
                marks += (line,)

            count = len(path)
            cmds = CNC.parseLine(line)
            if cmds is None:
                continue
            self.cnc.motionStart(cmds)
            end = Vector(self.cnc.xval, self.cnc.yval)
            if not self.cnc.g92:
                if self.cnc.gcmd == 0:  # rapid move (new block)
                    if path:
                        paths.append(path)
                        path = Path(block.name())
                elif self.cnc.gcmd == 1:  # line
                    if self.cnc.dx != 0.0 or self.cnc.dy != 0.0:
                        path.append(Segment(1, start, end))
                elif self.cnc.gcmd in (2, 3):  # arc
                    xc, yc = self.cnc.motionCenter()
                    path.append(Segment(self.cnc.gcmd, start, end,
                                        Vector(xc, yc)))
            if len(path) > count:
                path[-1].marks, marks = marks, ()
                if not count:
                    path.toolChange, toolChange = toolChange, ()
            self.cnc.motionEnd()
            start = end
        if path:
            paths.append(path)
        return paths

    # ----------------------------------------------------------------------
    # create a block from Path
    # @param z      I       ending depth
    # @param zstart I       starting depth
    # ----------------------------------------------------------------------
    def fromPath(
        self,
        path,
        block=None,
        z=None,
        retract=True,
        entry=False,
        exit_=True,
        zstart=None,
        ramp=None,
        comments=True,
        exitpoint=None,
        truncate=None,
        dwell=None
    ):
        # Recursion for multiple paths
        if not isinstance(path, Path):
            block = Block("new")
            for p in path:
                block.extend(p.toolChange)
                block.extend(
                    self.fromPath(
                        p,
                        None,
                        z,
                        retract,
                        entry,
                        exit_,
                        zstart,
                        ramp,
                        comments,
                        exitpoint,
                        truncate,
                        dwell,
                    )
                )
                block.append(CUT_HERE)
            del block[-1]  # remove trailing cut-here
            return block

        if z is None:
            z = self.cnc["surface"]
        if zstart is None:
            zstart = z

        # Calculate helix step
        zstep = abs(z - zstart)

        # Preprocess ramp
        if ramp is None:
            ramp = 0
        if ramp == 0:
            ramp = path.length()  # full helix (default)
        ramp = min(ramp, path.length())  # Never ramp longer than single pass!

        # Calculate helical feedrate
        helixfeed = self.cnc["cutfeed"]
        if zstep > 0:
            # Compensate helix feed, so we never plunge too fast on
            # short/steep paths
            # FIXME: Add UI to disable this feature??? Not
            # sure if that's needed.
            rampratio = zstep / min(path.length(), ramp)
            helixfeed2 = round(self.cnc["cutfeedz"] / rampratio)
            helixfeed = min(self.cnc["cutfeed"], helixfeed2)

        #
        if block is None:
            if isinstance(path, Path):
                block = Block(path.name)
            else:
                block = Block(path[0].name)

        # Generate g-code for single path segment, ending at end
        def addSegment(segment, end, z=None):
            words = [self.fmt("x", end[0], DECIMALS),
                     self.fmt("y", end[1], DECIMALS)]
            g = 0 if segment.rapid else 1
            # An arc bulging less than EPS from its chord is a line. Its
            # ends could be written the same, or (on GRBL) its angle be too
            # small to tell from 0: a controller cuts both as full circles.
            if segment.sagitta() >= EPS:
                g = int(segment.type)
                ij = segment.C - segment.A
                words += [self.fmt("i", ij[0], DECIMALS),
                          self.fmt("j", ij[1], DECIMALS)]
            if z is not None:
                words.append(self.fmt("z", z, DECIMALS))
            block.append(f"g{g} " + " ".join(words))

        # Get island height of segment
        def getSegmentZTab(segment, altz=float("-inf")):
            if segment._inside:
                return max(segment._inside)
            else:
                return altz

        # Generate block from path
        if isinstance(path, Path):
            x, y = path[0].A

            # decide if flat or ramp/helical:
            if z == zstart:
                zh = z
            elif zstart is not None:
                zh = zstart

            # test if not starting in tab/island!
            ztab = getSegmentZTab(path[0], z)

            # Retract to zsafe
            if retract:
                block.append(f"g0 {self.fmt('z', CNC.vars['safe'], DECIMALS)}")
                if dwell:
                    block.append(f"g4 {self.fmt('p', float(dwell))}")

            # Rapid to beginning of the path
            block.append(f"g0 {self.fmt('x', x, DECIMALS)} "
                         f"{self.fmt('y', y, DECIMALS)}")

            # Descend to pass (plunge to the beginning of path)
            if entry or CNC.lasercutter:
                # if entry feed to Z, in laser mode start the laser
                block.append(CNC.zenter(max(zh, ztab), DECIMALS))
            else:
                # without entry just rapid to Z
                block.append(f"g0 {self.fmt('z', max(zh, ztab), DECIMALS)}")
            if dwell and not entry:
                block.append(f"g4 {self.fmt('p', float(dwell))}")

            # Begin pass
            if comments:
                block.append("(entered)")

            # Loop over segments, a closed path ends exactly where it starts
            closed = path.isClosed()
            setfeed = True
            ztabprev = float("-inf")
            ramping = True
            # A full circle is written as two halves: rounding in GRBL can
            # make a tiny arc of it, so a helix would go straight down
            segments = []
            for segment in path:
                if segment.sagitta() >= EPS and eq(segment.A, segment.B):
                    segments.append(copy.copy(segment))
                    segment = segments[-1].split(segment.midPoint())
                segments.append(segment)
            for sid, segment in enumerate(segments):
                block.extend(segment.marks)
                zhprev = zh

                # Ramp down
                zh -= (segment.length() / ramp) * zstep  # ramp
                zh = max(zh, z)  # Never cut deeper than z!

                # Reset feedrate if not ramping anymore
                if zh == zhprev and ramping:
                    helixfeed = self.cnc["cutfeed"]
                    setfeed = True
                    ramping = False

                # Get tab height
                ztab = getSegmentZTab(segment)

                # Retract over tabs
                # has tab height changed? tab boundary crossed?
                if ztab != ztabprev:
                    # if we need to enter the toolpath after done
                    # clearing the tab
                    if (ztab == float("-inf") or ztab < ztabprev) and (
                        zh < ztabprev or zhprev < ztabprev
                    ):
                        if comments:
                            block.append(
                                "(tab down " + str(max(zhprev, ztab)) + ")")
                        block.append(CNC.zenter(max(zhprev, ztab), DECIMALS))
                        setfeed = True
                    elif (
                        zh < ztab or zhprev < ztab
                    ):  # if we need to go higher in order to clear the tab
                        if comments:
                            block.append("(tab up " + str(max(zh, ztab)) + ")")
                        block.append(CNC.zexit(max(zh, ztab), DECIMALS))
                        setfeed = True
                ztabprev = ztab

                # Cut next segment of toolpath
                # Never cut deeper than tabs!
                last = closed and sid == len(segments) - 1
                addSegment(segment, path[0].A if last else segment.B,
                           max(zh, ztab))

                # Set feed if needed
                if setfeed:
                    block[-1] += f" {self.fmt('f', round(helixfeed))}"
                    setfeed = False

                # Truncate
                if truncate is not None:
                    truncate -= segment.length()
                    if truncate <= -EPS:
                        break

            if HELICAL_START in path[0].marks and not any(
                    HELICAL_DONE in segment.marks for segment in path):
                block.append(HELICAL_DONE)

            # Exit toolpath
            if exit_:
                if comments:
                    block.append("(exiting)")
                if exitpoint is not None:
                    block.append(
                        f"g1 {self.fmt('x', exitpoint[0])} "
                        f"{self.fmt('y', exitpoint[1])}"
                    )
                block.append(CNC.zsafe())
                if dwell:
                    block.append(f"g4 {self.fmt('p', float(dwell))}")

        return block

    # ----------------------------------------------------------------------
    # Import holes as a block plunging to the surface at each (x, y),
    # for CAM > Drill to drill to depth. Return the block.
    # ----------------------------------------------------------------------
    def importHoles(self, name, points, enable=True, color=None):
        block = Block(name)
        block.enable = enable
        block.color = color
        for x, y in points:
            block.append(f"g0 {self.fmt('x', x, DECIMALS)} "
                         f"{self.fmt('y', y, DECIMALS)}")
            block.append(CNC.zenter(self.cnc["surface"]))
            block.append(CNC.zsafe())
        self.addBlockUndo(None, block)
        return block

    # ----------------------------------------------------------------------
    # The (x, y) where a block enters the material, once each: where it
    # goes from above the stock surface to it or below (straight or
    # ramped, by feed or by the rapid to the surface of imported paths),
    # or turns the laser on (M3/M4 in laser mode). The holes of
    # importHoles(). Travel above the surface (g0 z3) is not an entry,
    # deeper passes at the same place are the same hole.
    # ----------------------------------------------------------------------
    def plungePoints(self, bid):
        points = {}
        surface = CNC.vars["surface"] + EPS
        self.initPath(bid)
        self.cnc.z = self.cnc.zval = 1000.0
        for line in self.blocks[bid]:
            cmds = CNC.parseLine(line)
            if cmds is None:
                continue
            self.cnc.motionStart(cmds)
            entry = (self.cnc.x, self.cnc.y)
            enters = (not self.cnc.g92
                      and self.cnc.z > surface >= self.cnc.zval)
            laser = CNC.lasercutter and self.cnc.mval in (3, 4)
            if enters or laser:
                points.setdefault((round(entry[0], 6), round(entry[1], 6)),
                                  entry)
            self.cnc.motionEnd()
        return list(points.values())

    # ----------------------------------------------------------------------
    # Import paths as block
    # return ids of blocks added in newblocks list if declared
    # ----------------------------------------------------------------------
    def importPath(
            self, pos, paths, newblocks=None, enable=True, multiblock=True):
        undoinfo = []
        if isinstance(paths, Path):
            block = self.fromPath(paths)
            block.enable = enable
            block.color = paths.color
            undoinfo.append(self.addBlockUndo(pos, block))
            if newblocks is not None:
                newblocks.append(pos)
        else:
            block = None
            for path in paths:
                if block is None:
                    block = Block(path.name)
                    block.color = path.color
                elif path.cutHere:
                    block.append(CUT_HERE)
                block = self.fromPath(path, block)
                if multiblock:
                    block.enable = enable
                    undoinfo.append(self.addBlockUndo(pos, block))
                    if newblocks is not None:
                        newblocks.append(pos)
                    if pos is not None:
                        pos += 1
                    block = None
            if not multiblock:
                block.enable = enable
                undoinfo.append(self.addBlockUndo(pos, block))
                if newblocks is not None:
                    newblocks.append(pos)
        return undoinfo

    # ----------------------------------------------------------------------
    # sync file timestamp
    # ----------------------------------------------------------------------
    def syncFileTime(self):
        try:
            self._lastModified = os.stat(self.filename).st_mtime
        except Exception:
            return False

    # ----------------------------------------------------------------------
    # Check if a new version exists
    # ----------------------------------------------------------------------
    def checkFile(self):
        try:
            return os.stat(self.filename).st_mtime > self._lastModified
        except Exception:
            return False

    # ----------------------------------------------------------------------
    def fmt(self, c, v, d=None):
        return self.cnc.fmt(c, v, d)

    # ----------------------------------------------------------------------
    def _trim(self):
        if not self.blocks:
            return
        # Delete last block if empty
        last = self.blocks[-1]
        if len(last) == 1 and len(last[0]) == 0:
            del last[0]
        if len(self.blocks[-1]) == 0:
            self.blocks.pop()

    # ----------------------------------------------------------------------
    # Undo/Redo operations
    # ----------------------------------------------------------------------
    # @return the editor state saved with the entry, see UndoRedo.undo()
    def undo(self):
        return self.undoredo.undo()

    # ----------------------------------------------------------------------
    def redo(self):
        return self.undoredo.redo()

    # ----------------------------------------------------------------------
    def addUndo(self, undoinfo, msg=None):
        if not undoinfo:
            return
        if self._undoGroup is not None:
            self._undoGroup.append(undoinfo)
            return
        self.undoredo.add(undoinfo, msg)
        self._modified = True

    # ----------------------------------------------------------------------
    # Merge all addUndo() calls made inside the block into a single undo
    # entry, so an operation composed of several steps is undone at once:
    #   with gcode.undoGroup(_("Profile")):
    #       ...
    # ----------------------------------------------------------------------
    @contextmanager
    def undoGroup(self, msg=None):
        if self._undoGroup is not None:  # nested: the outer one adds it
            yield
            return
        self._undoGroup = []
        try:
            yield
        finally:
            group, self._undoGroup = self._undoGroup, None
            self.addUndo(group, msg)

    # ----------------------------------------------------------------------
    def canUndo(self):
        return self.undoredo.canUndo()

    # ----------------------------------------------------------------------
    def canRedo(self):
        return self.undoredo.canRedo()

    # ----------------------------------------------------------------------
    # Change all lines in editor
    # ----------------------------------------------------------------------
    def setLinesUndo(self, lines):
        undoinfo = (self.setLinesUndo, list(self.lines()))
        # Delete all blocks and create new ones
        del self.blocks[:]
        self.cnc.initPath()
        self._blocksExist = False
        for line in lines:
            self._addLine(line)
        self._trim()
        return undoinfo

    # ----------------------------------------------------------------------
    def setAllBlocksUndo(self, blocks=[]):
        undoinfo = [self.setAllBlocksUndo, self.blocks]
        self.blocks = blocks
        return undoinfo

    # ----------------------------------------------------------------------
    # Change a single line in a block
    # ----------------------------------------------------------------------
    def setLineUndo(self, bid, lid, line):
        undoinfo = (self.setLineUndo, bid, lid, self.blocks[bid][lid])
        self.blocks[bid][lid] = line
        return undoinfo

    # ----------------------------------------------------------------------
    # Insert a new line into block
    # ----------------------------------------------------------------------
    def insLineUndo(self, bid, lid, line):
        undoinfo = (self.delLineUndo, bid, lid)
        block = self.blocks[bid]
        if lid >= len(block):
            block.append(line)
        else:
            block.insert(lid, line)
        return undoinfo

    # ----------------------------------------------------------------------
    # Clone line inside a block
    # ----------------------------------------------------------------------
    def cloneLineUndo(self, bid, lid):
        return self.insLineUndo(bid, lid, self.blocks[bid][lid])

    # ----------------------------------------------------------------------
    # Delete line from block
    # ----------------------------------------------------------------------
    def delLineUndo(self, bid, lid):
        block = self.blocks[bid]
        undoinfo = (self.insLineUndo, bid, lid, block[lid])
        del block[lid]
        return undoinfo

    # ----------------------------------------------------------------------
    # Add a block
    # ----------------------------------------------------------------------
    def addBlockUndo(self, bid, block):
        if bid is None:
            bid = len(self.blocks)
        if bid >= len(self.blocks):
            undoinfo = (self.delBlockUndo, len(self.blocks))
            self.blocks.append(block)
        else:
            undoinfo = (self.delBlockUndo, bid)
            self.blocks.insert(bid, block)
        return undoinfo

    # ----------------------------------------------------------------------
    # Current indices of block objects (by identity, as Blocks compare like
    # lists), skipping the ones not in the document
    # ----------------------------------------------------------------------
    def blockIndices(self, blocks):
        index = {id(b): i for i, b in enumerate(self.blocks)}
        return [index[id(b)] for b in blocks if id(b) in index]

    # ----------------------------------------------------------------------
    # Retire the source blocks of a CAM operation: delete them when
    # replaceOriginal is set, otherwise just disable them. Islands and tabs
    # are only disabled, as the tools find them by their tags.
    # Blocks are given as objects, since the operation shifted the indices.
    # @return undoinfo
    # ----------------------------------------------------------------------
    def retireBlocksUndo(self, blocks):
        undoinfo = []
        for bid in sorted(self.blockIndices(blocks), reverse=True):
            if (self.replaceOriginal
                    and not self.blocks[bid].operationTest("island")):
                undoinfo.append(self.delBlockUndo(bid))
            else:
                undoinfo.append(self.setBlockEnableUndo(bid, False))
        return undoinfo

    # ----------------------------------------------------------------------
    # Add the paths an operation generated from each source block as one
    # block next to it (after, or before with before=True) and retire the
    # sources (see retireBlocksUndo), unless retire=False
    # The new block is named by its source, with the operation tag added
    # results: [(source block index, paths), ...]
    # @return undoinfo, indices of the generated blocks
    # ----------------------------------------------------------------------
    def addPathsUndo(self, results, operation, remove=STALE_OPS,
                     before=False, retire=True):
        undoinfo, sources, generated = [], [], []
        # from the end, so the indices of the sources before stay valid
        for bid, paths in sorted(results, key=lambda r: r[0], reverse=True):
            if not paths:
                continue
            sources.append(self.blocks[bid])
            pos = bid if before else bid + 1
            undoinfo.extend(self.importPath(pos, paths, None, True, False))
            block = self.blocks[pos]
            block._name = sources[-1].name()
            block.addOperation(operation, remove)
            generated.append(block)
        if retire:
            undoinfo.extend(self.retireBlocksUndo(sources))
        return undoinfo, sorted(self.blockIndices(generated))

    # ----------------------------------------------------------------------
    # Store the toolpaths an operation generated from blocks: in place the
    # block gets the lines and the operation tag, otherwise they go to a new
    # block right after it and the source is retired (see retireBlocksUndo).
    # Empty toolpaths leave their block untouched.
    # results: [(block index, lines), ...]
    # inplace: None follows replaceOriginal
    # @return undoinfo, selection of the new blocks (None in place)
    # ----------------------------------------------------------------------
    def operationLinesUndo(self, results, operation, inplace=None):
        if inplace is None:
            inplace = self.replaceOriginal
        results = [(bid, lines) for bid, lines in results if lines]
        undoinfo = []
        if inplace:
            for bid, lines in results:
                undoinfo.append(self.setBlockEnableUndo(bid, True))
                undoinfo.append(self.addBlockOperationUndo(bid, operation))
                undoinfo.append(self.setBlockLinesUndo(bid, lines))
            return undoinfo, None

        sources, generated = [], []
        # from the end, so the indices of the sources before stay valid
        for bid, lines in sorted(results, key=lambda r: r[0], reverse=True):
            source = self.blocks[bid]
            block = Block(source.name())
            block.color = source.color
            block.addOperation(operation)
            block.extend(lines)
            undoinfo.append(self.addBlockUndo(bid + 1, block))
            sources.append(source)
            generated.append(block)
        undoinfo.extend(self.retireBlocksUndo(sources))
        return undoinfo, [(bid, None)
                          for bid in sorted(self.blockIndices(generated))]

    # ----------------------------------------------------------------------
    # Insert the blocks generated from the source blocks at pos (default at
    # the end of the program) and retire the sources (see retireBlocksUndo)
    # as a single undo step. Nothing generated leaves the sources untouched.
    # @return indices of the inserted blocks
    # ----------------------------------------------------------------------
    def replaceBlocks(self, sources, blocks, msg="", pos=None):
        if not blocks:
            return []
        if pos is None:
            pos = self.endBlockPos()
        with self.undoGroup(msg):
            self.insBlocks(pos, blocks, msg)
            self.addUndo(self.retireBlocksUndo(sources))
        return self.blockIndices(blocks)

    # ----------------------------------------------------------------------
    # Clone a block, optionally add an operation tag to the clone
    # ----------------------------------------------------------------------
    def cloneBlockUndo(self, bid, pos=None, operation=None):
        if pos is None:
            pos = bid
        block = Block(self.blocks[bid])
        if operation and block.name() not in ("Header", "Footer"):
            block.addOperation(operation)
        return self.addBlockUndo(pos, block)

    # ----------------------------------------------------------------------
    # Delete a whole block
    # ----------------------------------------------------------------------
    def delBlockUndo(self, bid):
        block = self.blocks.pop(bid)
        undoinfo = (self.addBlockUndo, bid, block)
        return undoinfo

    # ----------------------------------------------------------------------
    # Insert a list of other blocks from another gcode file probably
    # ----------------------------------------------------------------------
    def insBlocksUndo(self, bid, blocks):
        if bid is None or bid >= len(self.blocks):
            bid = len(self.blocks)
        elif bid < 0:  # from the end like a list, the undo needs the index
            bid = max(0, len(self.blocks) + bid)
        undoinfo = (
            "Insert blocks", self.delBlocksUndo, bid, bid + len(blocks))
        self.blocks[bid:bid] = blocks
        return undoinfo

    # ----------------------------------------------------------------------
    # Delete a range of blocks
    # ----------------------------------------------------------------------
    def delBlocksUndo(self, from_, to_):
        blocks = self.blocks[from_:to_]
        undoinfo = ("Delete blocks", self.insBlocksUndo, from_, blocks)
        del self.blocks[from_:to_]
        return undoinfo

    # ----------------------------------------------------------------------
    # Insert blocks and push the undo info
    # ----------------------------------------------------------------------
    def insBlocks(self, bid, blocks, msg=""):
        if self.headerFooter():  # just in case
            bid = 1
        self.addUndo(self.insBlocksUndo(bid, blocks), msg)

    # ----------------------------------------------------------------------
    # Set block expand
    # ----------------------------------------------------------------------
    def setBlockExpandUndo(self, bid, expand):
        undoinfo = (self.setBlockExpandUndo, bid, self.blocks[bid].expand)
        self.blocks[bid].expand = expand
        return undoinfo

    # ----------------------------------------------------------------------
    # Set block state
    # ----------------------------------------------------------------------
    def setBlockEnableUndo(self, bid, enable):
        undoinfo = (self.setBlockEnableUndo, bid, self.blocks[bid].enable)
        self.blocks[bid].enable = enable
        return undoinfo

    # ----------------------------------------------------------------------
    # Set block color
    # ----------------------------------------------------------------------
    def setBlockColorUndo(self, bid, color):
        undoinfo = (self.setBlockColorUndo, bid, self.blocks[bid].color)
        self.blocks[bid].color = color
        return undoinfo

    # ----------------------------------------------------------------------
    # Swap two blocks
    # ----------------------------------------------------------------------
    def swapBlockUndo(self, a, b):
        undoinfo = (self.swapBlockUndo, a, b)
        tmp = self.blocks[a]
        self.blocks[a] = self.blocks[b]
        self.blocks[b] = tmp
        return undoinfo

    # ----------------------------------------------------------------------
    # Move block from location src to location dst
    # ----------------------------------------------------------------------
    def moveBlockUndo(self, src, dst):
        if src == dst:
            return None
        undoinfo = (self.moveBlockUndo, dst, src)
        if dst > src:
            self.blocks.insert(dst - 1, self.blocks.pop(src))
        else:
            self.blocks.insert(dst, self.blocks.pop(src))
        return undoinfo

    # ----------------------------------------------------------------------
    # Join the blocks into one, in their order, at the place of the first,
    # with a cut-here marker between them (#1083)
    # @return undoinfo, index of the joined block
    # ----------------------------------------------------------------------
    def joinBlocksUndo(self, bids):
        bids = sorted(bids)
        first = self.blocks[bids[0]]
        joined = Block(first.name())
        joined.enable = first.enable
        joined.color = first.color
        for i, bid in enumerate(bids):
            if i:
                joined.append(CUT_HERE)
            joined.extend(self.blocks[bid])
        undoinfo = [self.delBlockUndo(bid) for bid in reversed(bids)]
        undoinfo.append(self.addBlockUndo(bids[0], joined))
        return undoinfo, bids[0]

    # ----------------------------------------------------------------------
    # Split the blocks at their cut-here markers, the parts in their order
    # at the place of the block (#1083)
    # @return undoinfo, indices of the parts
    # ----------------------------------------------------------------------
    def splitBlocksUndo(self, bids):
        undoinfo = []
        parts = []  # (bid, parts), in reverse block order
        for bid in sorted(bids, reverse=True):
            block = self.blocks[bid]
            pieces = [Block(block.name())]
            for line in block:
                if line == CUT_HERE:
                    pieces.append(Block(block.name()))
                else:
                    pieces[-1].append(line)
            for piece in pieces:
                piece.enable = block.enable
                piece.color = block.color
            undoinfo.append(self.delBlockUndo(bid))
            undoinfo.append(self.insBlocksUndo(bid, pieces))
            parts.append((bid, len(pieces)))
        # indices after all insertions, the earlier blocks are not moved
        selection = []
        shift = 0
        for bid, n in reversed(parts):
            selection.extend(range(bid + shift, bid + shift + n))
            shift += n - 1
        return undoinfo, selection

    # ----------------------------------------------------------------------
    # Invert selected blocks
    # ----------------------------------------------------------------------
    def invertBlocksUndo(self, blocks):
        undoinfo = []
        first = 0
        last = len(blocks) - 1
        while first < last:
            undoinfo.append(self.swapBlockUndo(blocks[first], blocks[last]))
            first += 1
            last -= 1
        return undoinfo

    # ----------------------------------------------------------------------
    # Move block upwards
    # ----------------------------------------------------------------------
    def orderUpBlockUndo(self, bid):
        if bid == 0:
            return None
        undoinfo = (self.orderDownBlockUndo, bid - 1)
        # swap with the block above
        before = self.blocks[bid - 1]
        self.blocks[bid - 1] = self.blocks[bid]
        self.blocks[bid] = before
        return undoinfo

    # ----------------------------------------------------------------------
    # Move block downwards
    # ----------------------------------------------------------------------
    def orderDownBlockUndo(self, bid):
        if bid >= len(self.blocks) - 1:
            return None
        undoinfo = (self.orderUpBlockUndo, bid + 1)
        # swap with the block below
        after = self[bid + 1]
        self[bid + 1] = self[bid]
        self[bid] = after
        return undoinfo

    # ----------------------------------------------------------------------
    # Insert block lines
    # ----------------------------------------------------------------------
    def insBlockLinesUndo(self, bid, lines):
        undoinfo = (self.delBlockLinesUndo, bid)
        block = Block()
        for line in lines:
            block.append(line)
        self.blocks.insert(bid, block)
        return undoinfo

    # ----------------------------------------------------------------------
    # Delete a whole block lines
    # ----------------------------------------------------------------------
    def delBlockLinesUndo(self, bid):
        lines = [x for x in self.blocks[bid]]
        undoinfo = (self.insBlockLinesUndo, bid, lines)
        del self.blocks[bid]
        return undoinfo

    # ----------------------------------------------------------------------
    # Set Block name
    # ----------------------------------------------------------------------
    def setBlockNameUndo(self, bid, name):
        undoinfo = (self.setBlockNameUndo, bid, self.blocks[bid]._name)
        self.blocks[bid]._name = name
        return undoinfo

    # ----------------------------------------------------------------------
    # Add an operation code in the name as [drill, cut, in/out...]
    # ----------------------------------------------------------------------
    def addBlockOperationUndo(self, bid, operation, remove=None):
        undoinfo = (self.setBlockNameUndo, bid, self.blocks[bid]._name)
        self.blocks[bid].addOperation(operation, remove)
        return undoinfo

    # ----------------------------------------------------------------------
    # Replace the lines of a block
    # ----------------------------------------------------------------------
    def setBlockLinesUndo(self, bid, lines):
        block = self.blocks[bid]
        undoinfo = (self.setBlockLinesUndo, bid, block[:])
        del block[:]
        block.extend(lines)
        return undoinfo

    # ----------------------------------------------------------------------
    # Move line upwards
    # ----------------------------------------------------------------------
    def orderUpLineUndo(self, bid, lid):
        if lid == 0:
            return None
        block = self.blocks[bid]
        undoinfo = (self.orderDownLineUndo, bid, lid - 1)
        block.insert(lid - 1, block.pop(lid))
        return undoinfo

    # ----------------------------------------------------------------------
    # Move line downwards
    # ----------------------------------------------------------------------
    def orderDownLineUndo(self, bid, lid):
        block = self.blocks[bid]
        if lid >= len(block) - 1:
            return None
        undoinfo = (self.orderUpLineUndo, bid, lid + 1)
        block.insert(lid + 1, block.pop(lid))
        return undoinfo

    # ----------------------------------------------------------------------
    # Expand block with autolevel information
    # ----------------------------------------------------------------------
    def autolevelBlock(self, block):
        new = []
        autolevel = not self.probe.isEmpty()
        for line in block:
            cmds = self.words(line)
            if cmds is None:  # comment, python, ...
                new.append(line)
                continue
            self.cnc.motionStart(cmds)
            lines = self.autolevelLines(cmds) if autolevel else None
            self.cnc.motionEnd()
            new.extend([line] if lines is None else lines)
        return new

    # ----------------------------------------------------------------------
    # Lines of the motion just started by cnc.motionStart(cmds), following
    # the probe map. None when the motion is not autoleveled.
    # ----------------------------------------------------------------------
    def autolevelLines(self, cmds):
        # G53 moves are in machine coordinates, never autolevel them, nor
        # the moves keeping their Z (G53 Z-5 then X0 Y0) (#1475)
        if (self.cnc.gcmd not in (0, 1, 2, 3) or self.cnc.mval != 0
                or self.cnc.g53 or self.cnc.g53z):
            return None
        xyz = self.cnc.motionPath()
        if not xyz:
            # No movement (e.g. a repeated point): keep the other words
            # like the feed, but not the axes. Their Z is not corrected
            # and would plunge to the raw depth.
            words = "".join(c for c in cmds if c[0].upper() not in "XYZIJKR")
            return [words] if words else []
        # The points are absolute, in G91 they are sent in G90 (#1475)
        relative = not self.cnc.absolute
        # words other than the motion and the axes (G21, G54, F, ...) go
        # on the first line
        extra = "".join(c for c in cmds if c[0].upper() not in "XYZIJKR"
                        and not MOTION.match(c)
                        and not (relative and c.upper() == "G91"))
        g = 0 if self.cnc.gcmd == 0 else 1
        lines = ["G90"] if relative else []
        x1, y1, z1 = xyz[0]
        for x2, y2, z2 in xyz[1:]:
            for x, y, z in self.probe.splitLine(x1, y1, z1, x2, y2, z2):
                lines.append(f"G{g}{self.fmt('X', x / self.cnc.unit)}"
                             f"{self.fmt('Y', y / self.cnc.unit)}"
                             f"{self.fmt('Z', z / self.cnc.unit)}{extra}")
                extra = ""
            x1, y1, z1 = x2, y2, z2
        if relative:
            lines.append("G91")
        return lines

    # ----------------------------------------------------------------------
    # Execute autolevel on selected blocks
    # ----------------------------------------------------------------------
    def autolevel(self, items):
        undoinfo = []
        operation = "autolevel"
        for bid in items:
            block = self.blocks[bid]
            if block.name() in ("Header", "Footer"):
                continue
            if not block.enable:
                continue
            lines = self.autolevelBlock(block)
            undoinfo.append(self.addBlockOperationUndo(bid, operation))
            undoinfo.append(self.setBlockLinesUndo(bid, lines))
        if undoinfo:
            self.addUndo(undoinfo)

    # ----------------------------------------------------------------------
    # Return string representation of whole file
    # ----------------------------------------------------------------------
    def __repr__(self):
        return "\n".join(list(self.lines()))

    # ----------------------------------------------------------------------
    # Iterate over the items
    # ----------------------------------------------------------------------
    def iterate(self, items):
        for bid, lid in items:
            if lid is None:
                block = self.blocks[bid]
                for i in range(len(block)):
                    yield bid, i
            else:
                yield bid, lid

    # ----------------------------------------------------------------------
    # Iterate over all lines
    # ----------------------------------------------------------------------
    def lines(self):
        for block in self.blocks:
            yield from block

    # ----------------------------------------------------------------------
    # initialize cnc path based on block bid
    # ----------------------------------------------------------------------
    def initPath(self, bid=0):
        if bid == 0:
            self.cnc.initPath()
        else:
            # Use the ending point of the previous block
            # since the starting (sxyz is after the rapid motion)
            block = self.blocks[bid - 1]
            self.cnc.initPath(block.ex, block.ey, block.ez)

    # ----------------------------------------------------------------------
    # Extract motion subsegments from selected blocks.
    # Each item is [start, end, exclude, length].
    # ----------------------------------------------------------------------
    def extractSegments(self, bids, exclude_rapid=True, disable=False):
        allSegments = []
        scope = self.previewScope(False)
        for bid in bids:
            bidSegments = []
            block = self.blocks[bid]
            if block.name() in ("Header", "Footer"):
                continue
            self.initPath(bid)
            for line in block:
                try:
                    cmd = self.previewLine(line, scope)
                except Exception:
                    cmd = None
                if not cmd:
                    continue

                self.cnc.motionStart(cmd)
                xyz = self.cnc.motionPath()
                self.cnc.motionEnd()
                if not xyz or len(xyz) < 2:
                    continue

                exclude = (
                    xyz[0][0] == xyz[1][0] and xyz[0][1] == xyz[1][1]
                ) or (exclude_rapid and self.cnc.gcmd == 0)

                for i in range(len(xyz) - 1):
                    A, B = xyz[i], xyz[i + 1]
                    length = math.sqrt(
                        (B[0] - A[0]) ** 2
                        + (B[1] - A[1]) ** 2
                        + (B[2] - A[2]) ** 2
                    )
                    bidSegments.append([A, B, exclude, length])
            allSegments.append(bidSegments)

            if disable:
                block.enable = False

        return allSegments

    # ----------------------------------------------------------------------
    # Move blocks/lines up
    # ----------------------------------------------------------------------
    def orderUp(self, items):
        sel = []  # new selection
        undoinfo = []
        for bid, lid in items:
            if isinstance(lid, int):
                undoinfo.append(self.orderUpLineUndo(bid, lid))
                sel.append((bid, lid - 1))
            elif lid is None:
                undoinfo.append(self.orderUpBlockUndo(bid))
                if bid == 0:
                    return items
                else:
                    sel.append((bid - 1, None))
        self.addUndo(undoinfo, "Move Up")
        return sel

    # ----------------------------------------------------------------------
    # Move blocks/lines down
    # ----------------------------------------------------------------------
    def orderDown(self, items):
        sel = []  # new selection
        undoinfo = []
        for bid, lid in reversed(items):
            if isinstance(lid, int):
                undoinfo.append(self.orderDownLineUndo(bid, lid))
                sel.append((bid, lid + 1))
            elif lid is None:
                undoinfo.append(self.orderDownBlockUndo(bid))
                if bid >= len(self.blocks) - 1:
                    return items
                else:
                    sel.append((bid + 1, None))
        self.addUndo(undoinfo, "Move Down")
        sel.reverse()
        return sel

    # ----------------------------------------------------------------------
    # Return information for a block
    # ----------------------------------------------------------------------
    def info(self, bid):
        paths = self.toPath(bid)
        if not paths:
            return None, 1
        if len(paths) > 1:
            return len(paths), paths[0]._direction()
        return int(paths[0].isClosed()), paths[0]._direction()

    # ----------------------------------------------------------------------
    # Modify the lines according to the supplied function and arguments
    # ----------------------------------------------------------------------
    def modify(self, items, func, tabFunc, *args, digits=DECIMALS):
        undoinfo = []
        old = {}  # Motion commands: Last value
        new = {}  # Motion commands: New value
        relative = False

        for bid, lid in self.iterate(items):
            block = self.blocks[bid]

            if isinstance(lid, int):
                cmds = CNC.parseLine(block[lid])
                if cmds is None:
                    continue
                self.cnc.motionStart(cmds)

                # Collect all values
                new.clear()
                for cmd in cmds:
                    if cmd.upper() == "G91":
                        relative = True
                    if cmd.upper() == "G90":
                        relative = False
                    c = cmd[0].upper()
                    # record only coordinates commands
                    if c not in "XYZIJKR":
                        continue
                    try:
                        new[c] = old[c] = float(cmd[1:]) * self.cnc.unit
                    except Exception:
                        new[c] = old[c] = 0.0

                # Modify values with func, which may change the plane of
                # the line: its plane word is replaced. A ValueError of it
                # is the error of the operation, the code is left as it was
                plane = self.cnc.plane
                try:
                    changed = func(new, old, relative, *args)
                except ValueError as error:
                    for undo, *undoargs in reversed(undoinfo):
                        undo(*undoargs)
                    return str(error)
                if changed:
                    # Rounding moves the ends of a line up to a step: those
                    # of a tiny arc onto each other (a full circle for the
                    # controller) or past (nearly one). It is a line now.
                    gcmd = self.cnc.gcmd
                    if gcmd in (2, 3) and not relative and \
                            self.cnc.motionTinyArc(
                                2 * 10**-digits * self.cnc.unit):
                        gcmd = 1

                    # Reconstruct new line
                    newcmd = []
                    present = ""
                    for cmd in cmds:
                        c = cmd[0].upper()
                        if c in "XYZIJKR":  # Coordinates
                            if gcmd == 1 and c in "IJKR" or c not in new:
                                continue
                            newcmd.append(
                                self.fmt(c, new[c] / self.cnc.unit, digits))
                        # Motion
                        elif MOTION.match(cmd):
                            newcmd.append(f"G{int(gcmd)}")
                        elif PLANE.match(cmd):
                            newcmd.append(PLANE_WORD[self.cnc.plane])
                        else:  # the rest leave unchanged
                            newcmd.append(cmd)
                        present += c
                    # Append axes added by func, which are missing in line
                    check = "XYZ"
                    if gcmd != 1 and ("I" in new or "J" in new or "K" in new):
                        check += "IJK"
                    for c in check:
                        if c not in present and c in new:
                            newcmd.append(
                                self.fmt(c, new[c] / self.cnc.unit, digits))
                    line = " ".join(newcmd)
                    if gcmd != self.cnc.gcmd:
                        if not any(MOTION.match(cmd) for cmd in cmds):
                            line = withMotion(line, gcmd)
                        undoinfo.extend(
                            self.continueMotion(bid, lid, self.cnc.gcmd))
                    undoinfo.append(self.setLineUndo(bid, lid, line))
                self.cnc.plane = plane
                self.cnc.motionEnd()
                # reset arc offsets
                for i in "IJK":
                    if i in old:
                        old[i] = 0.0

        self.addUndo(undoinfo)

    # ----------------------------------------------------------------------
    # Line lid is not an arc any more: the next line continuing its arc
    # without a motion of its own gets G<g> written
    # ----------------------------------------------------------------------
    def continueMotion(self, bid, lid, g):
        for b in range(bid, len(self.blocks)):
            block = self.blocks[b]
            for i in range(lid + 1 if b == bid else 0, len(block)):
                cmds = CNC.parseLine(block[i]) or []
                if any(MOTION.match(cmd) for cmd in cmds):
                    return []
                if any(cmd[0].upper() in "XYZIJKR" for cmd in cmds):
                    return [self.setLineUndo(b, i, withMotion(block[i], g))]
        return []

    # ----------------------------------------------------------------------
    # Move position by dx,dy,dz
    # ----------------------------------------------------------------------
    def moveFunc(self, new, old, relative, dx, dy, dz):
        if relative:
            return False
        changed = False
        if "X" in new:
            changed = True
            new["X"] += dx
        if "Y" in new:
            changed = True
            new["Y"] += dy
        if "Z" in new:
            changed = True
            new["Z"] += dz
        return changed

    # ----------------------------------------------------------------------
    # Move position by dx,dy,dz
    # ----------------------------------------------------------------------
    def moveLines(self, items, dx, dy, dz=0.0):
        return self.modify(items, self.moveFunc, None, dx, dy, dz)

    # ----------------------------------------------------------------------
    # Rotate position by c(osine), s(ine) of an angle around center (x0,y0)
    # ----------------------------------------------------------------------
    def rotateFunc(self, new, old, relative, c, s, x0, y0):
        return self.transformFunc(new, old, relative, c, s,
                                  x0 - c * x0 + s * y0, y0 - s * x0 - c * y0)

    # ----------------------------------------------------------------------
    # Transform (rototranslate) position with the following function:
    #   xn = c*x - s*y + xo
    #   yn = s*x + c*y + yo
    # it is like the rotate but the rotation center is not defined.
    # An arc in the XZ/YZ plane rotated by a right angle is in the YZ/XZ
    # one, or the same seen from the other side (G2<->G3); by another angle
    # in a tilted one, no G code for it
    # ----------------------------------------------------------------------
    def transformFunc(self, new, old, relative, c, s, xo, yo):
        changed = False
        if self.cnc.plane != XY and min(abs(c), abs(s)) < TOLERANCE:
            # rotated normal of the plane, the side its arcs are seen from
            nx, ny = (c, s) if self.cnc.plane == YZ else (-s, c)
            plane = YZ if abs(nx) > 0.5 else XZ
            changed = plane != self.cnc.plane
            self.cnc.plane = plane
            if nx + ny < 0.0 and self.cnc.gcmd in (2, 3):
                self.cnc.gcmd = 5 - self.cnc.gcmd
                changed = True
        elif self.cnc.plane != XY and self.cnc.gcmd in (2, 3):
            raise ValueError(_("Arcs in the XZ or YZ plane (G18/G19) can be "
                               "rotated only by a multiple of 90 degrees"))

        if "I" in new or "J" in new:
            i = getValue("I", new, old)
            j = getValue("J", new, old)
            new["I"] = c * i - s * j
            new["J"] = s * i + c * j
            # the offset along the normal is not a word of the plane
            new.pop({XZ: "J", YZ: "I"}.get(self.cnc.plane), None)
            changed = True

        if "X" not in new and "Y" not in new:
            return changed
        x = getValue("X", new, old)
        y = getValue("Y", new, old)
        new["X"] = c * x - s * y + xo
        new["Y"] = s * x + c * y + yo
        return True

    # ----------------------------------------------------------------------
    # Rotate items around optional center (on XY plane)
    # ang in degrees (counter-clockwise)
    # ----------------------------------------------------------------------
    def rotateLines(self, items, ang, x0=0.0, y0=0.0):
        a = math.radians(ang)
        c = math.cos(a)
        s = math.sin(a)
        if ang in (0.0, 90.0, 180.0, 270.0, -90.0, -180.0, -270.0):
            c = round(c)  # round numbers to avoid nasty extra digits
            s = round(s)
        return self.modify(items, self.rotateFunc, None, c, s, x0, y0)

    # ----------------------------------------------------------------------
    # Use the orientation information to orient selected code
    # ----------------------------------------------------------------------
    def orientLines(self, items):
        if not self.orient.valid:
            return _("ERROR: Orientation information is not valid")
        c = math.cos(self.orient.phi)
        s = math.sin(self.orient.phi)
        return self.modify(
            items,
            self.transformFunc,
            None,
            c,
            s,
            self.orient.xo,
            self.orient.yo
        )

    # ----------------------------------------------------------------------
    # Scale position by sx,sy,sz around center (x0,y0), mirror by -1.
    # An arc needs the same factor on both axes of its plane (no ellipse
    # in G code), a negative one sees it from the other side (G2<->G3)
    # ----------------------------------------------------------------------
    def scaleFunc(self, new, old, relative, sx, sy, sz, x0, y0):
        s = dict(zip("XYZIJK", (sx, sy, sz) * 2))
        a, b = ("XY", "XZ", "YZ")[self.cnc.plane]
        s["R"] = abs(s[a])
        arc = self.cnc.gcmd in (2, 3)
        if arc and new and abs(s[a]) != abs(s[b]):
            raise ValueError(_("Arcs can be scaled only by the same factor "
                               "on both axes of their plane, linearize "
                               "them first"))
        flip = arc and s[a] * s[b] < 0
        if flip:
            self.cnc.gcmd = 5 - self.cnc.gcmd
        center = {} if relative else {"X": x0, "Y": y0}
        for c in new:
            new[c] = new[c] * s[c] + center.get(c, 0.0) * (1.0 - s[c])
        return bool(new) or flip

    # ----------------------------------------------------------------------
    def scaleLines(self, items, sx, sy, sz=1.0, x0=0.0, y0=0.0):
        return self.modify(items, self.scaleFunc, None, sx, sy, sz, x0, y0)

    # ----------------------------------------------------------------------
    # Round all digits with accuracy
    # ----------------------------------------------------------------------
    def roundFunc(self, new, old, relative):
        return bool(new)  # written with CNC.digits

    # ----------------------------------------------------------------------
    # Round line by the amount of digits
    # ----------------------------------------------------------------------
    def roundLines(self, items, acc=None):
        if acc is not None:
            CNC.digits = acc
        return self.modify(items, self.roundFunc, None, digits=CNC.digits)

    # ----------------------------------------------------------------------
    # Remove the line number for lines
    # ----------------------------------------------------------------------
    def removeNlines(self, items):
        pass

    # ----------------------------------------------------------------------
    # Re-arrange using genetic algorithms a set of blocks to minimize
    # rapid movements.
    # ----------------------------------------------------------------------
    def optimize(self, items):
        n = len(items)

        matrix = []
        for i in range(n):
            matrix.append([0.0] * n)

        # Find distances between blocks (end to start)
        for i in range(n):
            block = self.blocks[items[i]]
            x1 = block.ex
            y1 = block.ey
            for j in range(n):
                if i == j:
                    continue
                block = self.blocks[items[j]]
                x2 = block.sx
                y2 = block.sy
                dx = x1 - x2
                dy = y1 - y2
                # Compensate for machines, which have different
                # speed of X and Y:
                dx /= CNC.feedmax_x
                dy /= CNC.feedmax_y
                matrix[i][j] = sqrt(dx * dx + dy * dy)

        best = [0]
        unvisited = list(range(1, n))
        while unvisited:
            last = best[-1]
            row = matrix[last]
            # from all the unvisited places search the closest one
            mindist = 1e30
            for i, u in enumerate(unvisited):
                d = row[u]
                if d < mindist:
                    mindist = d
                    si = i
            best.append(unvisited.pop(si))

        undoinfo = []
        for i in range(len(best)):
            b = best[i]
            if i == b:
                continue
            ptr = best.index(i)
            undoinfo.append(self.swapBlockUndo(items[i], items[b]))
            best[i], best[ptr] = best[ptr], best[i]
        self.addUndo(undoinfo, "Optimize")

    # ----------------------------------------------------------------------
    # Lines of the job, for submit(): generated when fed, on a parser state
    # of its own (the preview may redraw meanwhile). Autolevel, canned
    # cycles, tool change policy. Lines with python or expressions are
    # interpreted by the executor.
    # ----------------------------------------------------------------------
    def compile(self):
        job = copy.copy(self)
        job.cnc = copy.copy(self.cnc)
        job.initPath()
        return chain(self.cnc.startup.splitlines(), job._compile())

    # ----------------------------------------------------------------------
    # The job from the line start = (block, line) on (#805): the lines to
    # move above the end of the line before it and restore the modes, the
    # ones to go straight down there (the tool was there, so it is free), the
    # rest of the job, the tool needed. ValueError if a line can not be skipped.
    # ----------------------------------------------------------------------
    def compileFrom(self, start):
        job = copy.copy(self)
        job.cnc = c = copy.copy(self.cnc)
        c.initPath(math.nan, math.nan, math.nan)  # not known yet
        modes = {}
        top = max(CNC.vars["wz"], CNC.vars["safe"])
        for line in (line for i, block in enumerate(self.blocks)
                     if block.enable for j, line in enumerate(block)
                     if (i, j) < start):
            text = Interpreter.COMMENTPAT.sub("", line).strip()
            if text in ("", "%") or Interpreter.AUXPAT.match(text):
                continue
            cmds = self.words(text)
            words = [re.sub(r"^([GM])0+(?=\d)", r"\1", w.upper())
                     for w in cmds or () if w[0] not in "XYZF"]
            for w in words:
                group = "S" if w[0] == "S" else MODAL_MODES.get(w)
                if group not in (None, "motion", "program", "tlo"):
                    modes[group] = w
            if not cmds or any(map(UNSKIPPABLE.match, words)) or \
                    modes.pop("WCS", CNC.vars["WCS"]) != CNC.vars["WCS"]:
                raise ValueError(_("Can not skip the line: {}").format(line))
            c.motionStart(cmds)
            c.motionEnd()
            if c.g53 or c.gcmd not in (None, 0, 1, 2, 3,
                                       81, 82, 83, 85, 86, 89):
                c.x = c.y = c.z = c.xval = c.yval = c.zval = math.nan
            if c.m6:
                c._lastTool = c.tool
            top = max(top, c.z)

        laser = CNC.lasercutter  # may have no Z, beam on only when there
        if math.isnan(c.x + c.y + (0 if laser else c.z)):
            raise ValueError(_("The start position of the line is unknown"))
        z = c.z if self.probe.isEmpty() else \
            c.z + self.probe.interpolate(c.x, c.y)
        distance = modes.pop("distance", "G90")
        if laser:
            height = [] if math.isnan(z) else [self.fmt("G0Z", z / c.unit)]
            down = [distance, modes.pop("spindle", "M5")]
        else:
            height = [self.fmt("G0Z", top / c.unit)]
            down = [self.fmt("G1Z", z / c.unit)
                    + self.fmt("F", CNC.vars["cutfeedz"] / c.unit), distance]
        if c.feed:
            down.append(self.fmt("F", c.feed / c.unit))
        above = [*c.startup.splitlines(), *modes.values(), "G90", *height,
                 self.fmt("G0X", c.x / c.unit) + self.fmt("Y", c.y / c.unit)]
        return above, down, job._compile(start), c._lastTool

    def _compile(self, start=(0, 0)):
        motion = self.cnc.gcmd  # G of the first move if it has none
        autolevel = not self.probe.isEmpty()
        for i, block in enumerate(self.blocks):
            if not block.enable:
                continue
            for j, line in enumerate(block):
                if (i, j) < start:
                    continue
                cmds = self.words(line)
                if cmds is None:
                    yield Line(line, (i, j))  # interpreted when fed
                    continue
                if motion is not None and any(c[0] in "XYZxyz" for c in cmds):
                    if all(MODAL_MODES.get(c.upper(), "motion") != "motion"
                           for c in cmds if c[0] in "Gg"):
                        cmds.insert(0, f"G{motion}")
                    motion = None
                newcmd = []
                skip = False
                expand = None
                self.cnc.motionStart(cmds)

                # FIXME append feed on cut commands. It will be obsolete
                # in grbl v1.0
                if CNC.appendFeed and self.cnc.gcmd in (1, 2, 3):
                    # Check is not existing in cmds
                    for c in cmds:
                        if c[0] in ("f", "F"):
                            break
                    else:
                        cmds.append(
                            self.fmt("F", self.cnc.feed / self.cnc.unit))

                lines = self.autolevelLines(cmds) if autolevel else None
                if lines is not None:
                    for x in lines:
                        yield Line(x, (i, j))
                    self.cnc.motionEnd()
                    continue

                # FIXME expansion policy here variable needed
                # Canned cycles
                if (CNC.drillPolicy == 1
                        and self.cnc.gcmd in (81, 82, 83, 85, 86, 89)):
                    expand = self.cnc.macroGroupG8X()
                # Tool change: sent (policy 0, the executor waits after it),
                # ignored (1) or the one of bCNC, then the other words of the
                # line (S12000 M3)
                elif self.cnc.m6 and CNC.toolPolicy:
                    if CNC.toolPolicy >= 2:
                        comment = Interpreter.COMMENTPAT.search(line)
                        yield from self.cnc.toolChange(
                            comment=comment and comment[0].strip("(); "))
                    cmds = [c for c in cmds if c[0].upper() != "T"
                            and c.upper() not in ("M6", "M06")]
                    skip = not cmds
                self.cnc.motionEnd()

                if expand is not None:
                    for x in expand:
                        yield Line(x, (i, j))
                    expand = None
                    continue
                elif skip:
                    skip = False
                    continue

                for cmd in cmds:
                    c = cmd[0]
                    try:
                        value = float(cmd[1:])
                    except Exception:
                        value = 0.0
                    if c.upper() in ("F", "X", "Y", "Z",
                                     "I", "J", "K", "R", "P"):
                        cmd = self.fmt(c, value)
                    else:
                        opt = ERROR_HANDLING.get(cmd.upper(), 0)
                        if opt == SKIP:
                            cmd = None
                    if cmd is not None:
                        newcmd.append(cmd)

                yield Line("".join(newcmd), (i, j))
