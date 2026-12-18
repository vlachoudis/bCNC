# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Orient markers: machine and work position pairs."""

from fileformats import FileFormat


class OrientFormat(FileFormat):
    name = _("Orient")
    extensions = (".orient",)
    target = "orient"
    priority = 60

    def load(self, gcode, filename):
        gcode.orient.load(filename)

    def save(self, gcode, filename):
        gcode.orient.save(filename)
        return True
