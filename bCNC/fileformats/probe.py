# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2015 @effer Filippo Rivato <f.rivato@gmail.com>
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Autolevel probe map, also saved as .xyz points or an STL mesh."""

from bstl import Binary_STL_Writer
from fileformats import FileFormat, FormatError


class ProbeFormat(FileFormat):
    name = _("Probe")
    extensions = (".probe",)
    saveExtensions = (".probe", ".xyz")  # .xyz has no header to load it
    target = "probe"
    priority = 50

    def load(self, gcode, filename):
        try:
            gcode.probe.load(filename)
        except (AssertionError, ValueError, TypeError) as e:
            raise FormatError(f"{filename}: not a probe map ({e})") from e

    def save(self, gcode, filename):
        if gcode.probe.isEmpty():
            return False
        gcode.probe.save(filename)
        return True


class StlFormat(FileFormat):
    name = "STL"
    extensions = (".stl", ".ply")
    saveExtensions = (".stl",)
    target = "probe"
    priority = 70

    def load(self, gcode, filename):
        raise FormatError(
            _("Importing of 3D mesh files in .STL and .PLY format is "
              "supported by SliceMesh plugin.\n"
              "You can find it in CAM->SliceMesh."))

    def save(self, gcode, filename):
        p = gcode.probe
        if p.isEmpty():
            return False
        with open(filename, "wb") as fp:
            writer = Binary_STL_Writer(fp)
            for j in range(p.yn - 1):
                y1 = p.ymin + p._ystep * j
                y2 = y1 + p._ystep
                for i in range(p.xn - 1):
                    x1 = p.xmin + p._xstep * i
                    x2 = x1 + p._xstep
                    writer.add_face([[x1, y1, p.matrix[j][i]],
                                     [x2, y1, p.matrix[j][i + 1]],
                                     [x2, y2, p.matrix[j + 1][i + 1]],
                                     [x1, y2, p.matrix[j + 1][i]]])
            writer.close()
        return True
