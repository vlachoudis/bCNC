import collections
import glob
import io
import os
import re
import tokenize
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "bCNC")

# The geometry has one tolerance, bpath.EPS: a distance, the same
# everywhere. Its own small numbers in different places (1e-7 here, 1e-6
# relative there, an angle elsewhere) disagreed about which points are the
# same, and that is where the precision bugs came from. Compare with EPS
# (EPS**2, EPS / radius, ...) instead of writing a new number. The numbers
# left are no tolerances of the geometry: each is listed with the reason.
FILES = ["lib/bpath.py", "lib/bmath.py", "GCode.py", "CNC.py", "lib/dxf.py",
         "lib/gerber.py", "plugins/endmilloffset.py", "fileformats/*.py"]
ALLOWED = {
    "lib/bpath.py": {"1e-5": "EPS itself"},
    "lib/bmath.py": {
        "1e-15": "Vector ==, exact up to float noise",
        "1e-20": "matrix inversion, float guard"},
    "GCode.py": {
        "1e-7": "orientation angle snapped to 0",
        "1e-10": "autolevel: a direction along an axis, float guard"},
    "CNC.py": {"1e-10": "drawing a G-code arc: a full circle, float guard"},
    "lib/dxf.py": {
        "0.000001": "ordering of entities in the file units (joined later "
                    "by fileformats/dxf.py)",
        "1e-9": "extrusion direction, a unit vector",
        "1e-6": "equal scale x and y of a block, a ratio",
        "25.4e-6": "unit", "25.4e-3": "unit", "1e-7": "unit",
        "1e-3": "unit"},
    "lib/gerber.py": {
        "1e-12": "arc angle normalization, float guard",
        "1e-6": "joining draws on the gerber grid (integer coordinates)",
        "1e-4": "Voronoi sample grid"},
    "plugins/endmilloffset.py": {
        "1e-30": "division by zero guard",
        "1e-12": "point at the center of an arc, float guard"},
    "fileformats/dxf.py": {
        "1e-10": "DXF export of an arc: a full circle, float guard"},
    "fileformats/svg.py": {
        "1e-9": "circle or ellipse, and the large arc flag, float guards",
        "1e-5": "svgelements length accuracy"},
}
SMALL = re.compile(r"^(\d*\.?\d+[eE]-\d+|0\.0{3,}\d+)$")


class TestTolerances(unittest.TestCase):
    def test_no_new_tolerances(self):
        for pattern in FILES:
            for filename in sorted(glob.glob(os.path.join(ROOT, pattern))):
                name = os.path.relpath(filename, ROOT).replace(os.sep, "/")
                with open(filename) as f:
                    tokens = tokenize.generate_tokens(
                        io.StringIO(f.read()).readline)
                    found = collections.Counter(
                        tok.string for tok in tokens
                        if tok.type == tokenize.NUMBER
                        and SMALL.match(tok.string))
                new = set(found) - set(ALLOWED.get(name, {}))
                self.assertFalse(
                    new, f"{name}: {sorted(new)}, use bpath.EPS "
                         "(see unittests/cnc/test_tolerances.py)")


if __name__ == "__main__":
    unittest.main()
