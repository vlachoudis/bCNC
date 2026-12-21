import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNC import CNC  # noqa: E402
from controllers import GRBL1  # noqa: E402
from mocks import MockSender  # noqa: E402


class TestGRBL1Branches(unittest.TestCase):
    def setUp(self):
        saved = dict(CNC.vars)
        self.addCleanup(lambda: (CNC.vars.clear(), CNC.vars.update(saved)))
        self.sender = MockSender()
        self.controller = self.sender.attach(GRBL1.Controller(self.sender))
        CNC.vars.update(state="", wcox=0.0, wcoy=0.0, wcoz=0.0,
                        _OvFeed=100, OvFeed=100, _OvRapid=100, OvRapid=100,
                        _OvSpindle=100, OvSpindle=100)

    def test_override_rapid_steps(self):
        for target, cmd in ((100, GRBL1.OV_RAPID_100), (50, GRBL1.OV_RAPID_50),
                            (25, GRBL1.OV_RAPID_25)):
            with self.subTest(target=target):
                self.sender.written.clear()
                self.controller._ovWait = (None, 0)
                CNC.vars.update(_OvRapid=target, OvRapid=75)
                self.controller.overrideSet()
                self.assertEqual(self.sender.written, [cmd])
                # rapid has a single step: nothing left to wait for
                self.assertFalse(CNC.vars["_OvChanged"])

    def test_override_spindle_reset_and_decrease(self):
        CNC.vars.update(_OvSpindle=100, OvSpindle=130)
        self.controller.overrideSet()
        self.assertEqual(self.sender.written, [GRBL1.OV_SPINDLE_100])
        self.sender.written.clear()
        self.controller._ovWait = (None, 0)
        CNC.vars.update(_OvSpindle=77, OvSpindle=100)
        self.controller.overrideSet()
        self.assertEqual(self.sender.written,
                         [GRBL1.OV_SPINDLE_d10 * 2 + GRBL1.OV_SPINDLE_d1 * 3])
        self.assertTrue(CNC.vars["_OvChanged"])

    def test_jog_stop(self):
        self.controller.jogStop()
        self.assertEqual(self.sender.written, [GRBL1.JOG_CANCEL])

    def test_status_feed_only(self):
        # GRBL without variable spindle reports F instead of FS
        CNC.vars["curfeed"] = 0
        self.controller.parseBracketAngle("<Run|MPos:1.000,2.000,3.000|F:250>")
        self.assertEqual(CNC.vars["curfeed"], 250.0)
        self.assertEqual(CNC.vars["state"], "Run")

    def test_status_garbage(self):
        CNC.vars.update(mx=7.0, my=7.0, mz=7.0)
        for status in ("<Idle|MPos:1.000,abc,3.000>",  # ValueError
                       "<Idle|MPos:1.000,2.000,3.000|FS:100>"):  # IndexError
            with self.subTest(status=status):
                self.controller.parseBracketAngle(status)
                self.assertTrue(CNC.vars["state"].startswith(
                    "Garbage receive"), CNC.vars["state"])
                self.assertIn(status, CNC.vars["state"])
                # the position of a broken report is not taken
                self.assertEqual(CNC.vars["mx"], 7.0)
                self.assertEqual(self.sender.log.get_nowait(),
                                 (self.sender.MSG_RECEIVE, CNC.vars["state"]))

    def test_g92_extra_axes(self):
        self.assertTrue(self.controller.parseBracketSquare(
            "[G92:1.000,2.000,3.000,4.000,5.000,6.000]"))
        self.assertEqual([CNC.vars["G92" + a] for a in "XYZABC"],
                         [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        self.assertTrue(self.sender._gUpdate)

    def test_bracket_square_garbage(self):
        for line in ("[G92:1.000,x,3.000]", "[G28:1.000]", "[PRB:1.0,x,3.0:1]",
                     "[PRB:1.0:1]"):
            with self.subTest(line=line):
                self.assertFalse(self.controller.parseBracketSquare(line))
        self.assertEqual(self.sender.gcode.probe.points, [])


if __name__ == "__main__":
    unittest.main()
