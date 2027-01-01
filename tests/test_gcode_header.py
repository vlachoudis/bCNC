"""Regression test for #1997: startup M3/G4 must stay in the Header block."""

import os
import tempfile
import unittest

from GCode import GCode


class TestGCodeHeader(unittest.TestCase):
    def test_flatcam_disabling_first_cut_keeps_startup(self):
        lines = [
            "G21", "G90", "G0 Z3", "M03 S500", "G4 P1",
            "G0 X1 Y1", "G1 Z-0.1 F100", "G1 X2", "G0 Z3",
            "G0 X4 Y4", "G1 Z-0.2 F100", "G1 X5",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "flatcam.nc")
            with open(src, "w") as fh:
                fh.write("\n".join(lines) + "\n")
            gcode = GCode()
            self.assertTrue(gcode.load(src))
            self.assertEqual(gcode.blocks[0].name(), "Header")
            self.assertEqual([list(b) for b in gcode.blocks], [
                ["G21", "G90", "G0 Z3", "M03 S500", "G4 P1"],
                ["G0 X1 Y1", "G1 Z-0.1 F100", "G1 X2", "G0 Z3"],
                ["G0 X4 Y4", "G1 Z-0.2 F100", "G1 X5"],
            ])
            gcode.blocks[1].enable = False
            out = os.path.join(tmp, "out.txt")
            self.assertTrue(gcode.saveTXT(out))
            with open(out) as fh:
                saved = fh.read()
            self.assertIn("M03 S500", saved)
            self.assertIn("G4 P1", saved)


if __name__ == "__main__":
    unittest.main()
