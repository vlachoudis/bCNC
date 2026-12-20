import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import Block, GCode  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.config/bCNC


# M6 in the program sent to the controller (GCode.compile())
class TestToolChangeCompile(unittest.TestCase):
    def setUp(self):
        self.policy = CNC.toolPolicy

    def tearDown(self):
        CNC.toolPolicy = self.policy

    def compile(self, lines):
        gcode = GCode()
        gcode.cnc.startup = ""
        block = Block("test")
        block.extend(lines)
        gcode.blocks.append(block)
        return [item.strip() if isinstance(item, str) else item
                for item in gcode.compile()]

    def test_send_m6(self):
        # Policy "Send M6 commands": sent, the executor waits after it
        CNC.toolPolicy = 0
        out = self.compile(["G0 X1", "M6 T2", "G0 X2", "T3 M06", "G0 X3"])
        self.assertEqual(out, ["G0X1", "M6T2", "G0X2", "T3M06", "G0X3"])

    def test_skip_m6_no_wait(self):
        CNC.toolPolicy = 1  # "Ignore M6 commands"
        out = self.compile(["G0 X1", "M6 T2", "G0 X2"])
        self.assertEqual(out, ["G0X1", "G0X2"])

    def test_words_after_m6_kept(self):
        # #1393: M6 not the last M of the line was not a tool change (sent,
        # GRBL error:20), the spindle words of the line were dropped
        CNC.toolPolicy = 1
        self.assertEqual(self.compile(["T2 M6 S12000 M3", "G0 X2"]),
                         ["S12000M3", "G0X2"])
        CNC.toolPolicy = 4  # the tool change of bCNC, then the words
        out = self.compile(["T2 M6 S12000 M3", "G0 X2"])
        self.assertIn("%wait", out)
        self.assertEqual(out[-2:], ["S12000M3", "G0X2"])
        self.assertNotIn("T2M6S12000M3", out)

    # Policy "Manual Tool Change (WCS)": the work offset adjusted is the one
    # active when the tool change runs, not when the program was compiled
    def test_wcs_at_run_time(self):
        saved = dict(CNC.vars)
        self.addCleanup(lambda: (CNC.vars.clear(), CNC.vars.update(saved)))
        CNC.toolPolicy = 2
        CNC.vars.update(WCS="G54", fastprbfeed=0, prbfeed=10)
        lines = CNC().toolChange(2)
        # the job selected G55 before the M6, %state reported it
        CNC.vars.update(WCS="G55", toolheight=12.5, wx=0, wy=0, wz=0)
        out = [x() for x in lines if callable(x)]
        self.assertIn("g10l20p2z12.5", out)
        # the state of the controller asked by its plugin, not GRBL's $g
        self.assertIn("%state", lines)
        self.assertNotIn("$g", lines)


if __name__ == "__main__":
    unittest.main()
