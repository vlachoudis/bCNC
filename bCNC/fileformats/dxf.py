# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015-2017 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""DXF drawings: every outline of a layer becomes a block with its holes,
POINT entities become drill blocks."""

import math
import re
import unicodedata

import Utils
from bpath import EPS, Path, overlap
from dxf import DXF
from CNC import CNC
from fileformats import FileFormat, framed

# ends of entities closer than this (mm) are joined: the lines and arcs of
# drawings miss each other, by up to 5e-4 in those of the tests and issues,
# more in other exports
JOIN = 0.01


def groupHoles(contours):
    """Lists of contours, a block each: an outline after the holes directly
    in it, cut before the part gets loose. A shape in a hole is an outline
    again. Open contours stay alone, and so do holes touching or crossing
    each other (or drawn twice): together they are no holes. The most nested
    blocks are the first, otherwise the order is kept."""
    boxes = [path.bbox() for path in contours]

    def inside(i, k):
        a, b = boxes[i], boxes[k]
        return (b[0] + EPS < a[0] and b[1] + EPS < a[1]
                and a[2] + EPS < b[2] and a[3] + EPS < b[3]
                and contours[i].isPathInside(contours[k]) == 1)

    def touching(i, k):
        a, b = boxes[i], boxes[k]
        return (overlap(a, b)
                and (all(abs(p - q) < EPS for p, q in zip(a, b))
                     or contours[i].isPathInside(contours[k]) == 0))

    closed = [i for i, path in enumerate(contours) if path.isClosed()]
    around = [{k for k in closed if inside(i, k)}
              for i in range(len(contours))]
    holes = {}  # outline -> the holes directly in it
    for k in closed:
        if len(around[k]) % 2 == 0:
            outer = around[k] | {k}
            own = [i for i in closed if around[i] == outer]
            holes[k] = [i for i in own
                        if not any(touching(i, j) for j in own if j != i)]
    joined = {i for own in holes.values() for i in own}
    return [[contours[i] for i in (*holes.get(k, ()), k)]
            for k in sorted(range(len(contours)),
                            key=lambda k: -len(around[k]))
            if k not in joined]


class DxfFormat(FileFormat):
    name = "DXF"
    extensions = (".dxf",)
    priority = 20

    def load(self, gcode, filename):
        dxf = DXF(filename, "r")
        dxf.readFile()
        dxf.close()
        dxf.sort()
        dxf.convert2Polylines()
        dxf.expandBlocks()
        gcode.filename = ""
        units = DXF.INCHES if CNC.inch else DXF.MILLIMETERS
        loopMerge = Utils.getBool("File", "dxfloopmerge")

        with framed(gcode):
            for name, layer in dxf.layers.items():
                enable = not layer.isFrozen()
                entities = dxf.entities(name)
                if not entities:
                    continue
                self.loadPoints(gcode, dxf, entities, name, enable,
                                layer.color(), units)
                path = Path(name)
                path.fromDxf(dxf, entities, units)
                path.removeZeroLength()
                if path.color is None:
                    path.color = layer.color()
                if path.color == "#FFFFFF":
                    path.color = None
                opath = path.split2contours(
                    JOIN / 25.4 if CNC.inch else JOIN)
                contours = []  # the longest first
                while opath:
                    longest = opath.pop(max(range(len(opath)),
                                            key=lambda i: opath[i].length()))
                    longest.directionSet(1)  # CW, conventional milling outside
                    if loopMerge:  # can be time consuming
                        longest.mergeLoops(opath)
                    longest.cutHere = True  # Split takes them apart
                    contours.append(longest)
                for paths in groupHoles(contours):
                    gcode.importPath(None, paths, None, enable, False)
        return _("DXF units: {}, scaled ×{:g}").format(
            next(k for k, v in vars(DXF).items() if v == dxf.units).lower(),
            dxf.convert(1.0, units))

    @staticmethod
    def loadPoints(gcode, dxf, entities, name, enable, color, units):
        """One drill block of the POINT entities of a layer, one per color
        when they differ, the points removed from entities."""
        holes = {}  # color -> points
        for entity in [e for e in entities if e.type == "POINT"]:
            entities.remove(entity)
            holes.setdefault(entity.color() or color, []).append(
                dxf.convert(entity.start(), units))
        for c, points in holes.items():
            gcode.importHoles(f"{name} [P]", points, enable, c)

    @staticmethod
    def layerName(name, used):
        """A valid R12 layer name, unique among the used ones: letters,
        digits, $ and _ only (accents dropped, others become _), at most
        31 characters. R12 allows - too, but LibreCAD splits layer names
        at - into a tree of sublayers."""
        name = unicodedata.normalize("NFKD", name)
        name = name.encode("ascii", "ignore").decode()
        name = re.sub(r"[^A-Za-z0-9$_]+", "_", name)[:31] or "0"
        unique, n = name, 1
        while unique in used:
            n += 1
            suffix = f"_{n}"
            unique = name[:31 - len(suffix)] + suffix
        return unique

    def save(self, gcode, filename):
        """Lines and arcs of the G1-G3 moves in XY, a layer per block name
        (up to the first :), frozen when all its blocks are disabled.
        A block without moves in XY, like a drill block, gives a POINT
        where it enters the material, and goes back to the layer it was
        imported from (without the [P]). Empty layers are left out."""
        cnc = gcode.cnc
        layers = {}  # block name -> [layer name, frozen, used]
        entities = []  # (method, args), written after the layer table
        for bid, block in enumerate(gcode.blocks):
            key = block.name().split(":")[0]
            if key.endswith(" [P]"):
                key = key[:-4]
            if key not in layers:
                used = {layer[0] for layer in layers.values()}
                layers[key] = [self.layerName(key, used), True, False]
            layer = layers[key]
            layer[1] &= not block.enable
            name = layer[0]
            count = len(entities)
            for line in block:
                cmds = CNC.parseLine(line)
                if cmds is None:
                    continue
                cnc.motionStart(cmds)
                if cnc.gcmd == 1 and (cnc.x, cnc.y) != (cnc.xval, cnc.yval):
                    entities.append((DXF.line, (cnc.x, cnc.y, cnc.xval,
                                                cnc.yval, name)))
                elif cnc.gcmd in (2, 3):
                    xc, yc = cnc.motionCenter()
                    sphi = math.atan2(cnc.y - yc, cnc.x - xc)
                    ephi = math.atan2(cnc.yval - yc, cnc.xval - xc)
                    if ephi <= sphi + 1e-10:
                        ephi += 2.0 * math.pi
                    if cnc.gcmd == 2:  # DXF arcs go CCW
                        sphi, ephi = ephi, sphi
                    entities.append((DXF.arc, (xc, yc, cnc.rval,
                                               math.degrees(sphi),
                                               math.degrees(ephi), name)))
                cnc.motionEnd()
            if len(entities) == count:  # nothing in XY, holes
                entities.extend((DXF.point, (x, y, name))
                                for x, y in gcode.plungePoints(bid))
            layer[2] |= len(entities) > count

        dxf = DXF(filename, "w")
        dxf.units = DXF.INCHES if CNC.inch else DXF.MILLIMETERS
        dxf.writeHeader([(name, frozen)
                         for name, frozen, used in layers.values() if used])
        for method, args in entities:
            method(dxf, *args)
        dxf.writeEOF()
        dxf.close()
        return True
