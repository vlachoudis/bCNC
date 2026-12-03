"""DXF drawings: layers become blocks, POINT entities become drill blocks."""

import math

import Utils
from bpath import Path
from dxf import DXF
from CNC import CNC
from GCode import Block
from fileformats import FileFormat, framed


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
                self.loadPoints(gcode, entities, name, enable, layer.color())
                path = Path(name)
                path.fromDxf(dxf, entities, units)
                path.removeZeroLength()
                if path.color is None:
                    path.color = layer.color()
                if path.color == "#FFFFFF":
                    path.color = None
                # low accuracy, arcs and lines of DXF do not meet exactly
                opath = path.split2contours(0.0001)
                while opath:
                    longest = opath.pop(max(range(len(opath)),
                                            key=lambda i: opath[i].length()))
                    longest.directionSet(1)  # CW, conventional milling outside
                    if loopMerge:  # can be time consuming
                        longest.mergeLoops(opath)
                    gcode.importPath(None, longest, None, enable)
                gcode.importPath(None, opath, None, enable)

    @staticmethod
    def loadPoints(gcode, entities, name, enable, color):
        """A drill block for each POINT entity, removed from entities."""
        for entity in [e for e in entities if e.type == "POINT"]:
            entities.remove(entity)
            block = Block(f"{name} [P]")
            block.enable = enable
            block.color = entity.color()
            if block.color is None:
                block.color = color
            x, y = entity.start()
            block.append(f"g0 {gcode.fmt('x', x, 7)} {gcode.fmt('y', y, 7)}")
            block.append(CNC.zenter(gcode.cnc["surface"]))
            block.append(CNC.zsafe())
            gcode.addBlockUndo(None, block)

    def save(self, gcode, filename):
        cnc = gcode.cnc
        dxf = DXF(filename, "w")
        dxf.units = DXF.INCHES if CNC.inch else DXF.MILLIMETERS
        dxf.writeHeader()
        for block in gcode.blocks:
            name = block.name().split(":")[0]
            for line in block:
                cmds = CNC.parseLine(line)
                if cmds is None:
                    continue
                cnc.motionStart(cmds)
                if cnc.gcmd == 1:
                    dxf.line(cnc.x, cnc.y, cnc.xval, cnc.yval, name)
                elif cnc.gcmd in (2, 3):
                    xc, yc = cnc.motionCenter()
                    sphi = math.atan2(cnc.y - yc, cnc.x - xc)
                    ephi = math.atan2(cnc.yval - yc, cnc.xval - xc)
                    if ephi <= sphi + 1e-10:
                        ephi += 2.0 * math.pi
                    if cnc.gcmd == 2:  # DXF arcs go CCW
                        sphi, ephi = ephi, sphi
                    dxf.arc(xc, yc, cnc.rval, math.degrees(sphi),
                            math.degrees(ephi), name)
                cnc.motionEnd()
        dxf.writeEOF()
        dxf.close()
        return True
