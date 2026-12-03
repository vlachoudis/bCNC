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
