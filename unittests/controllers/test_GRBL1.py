import unittest
from unittest import mock

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from controllers import GRBL1
import Utils
from CNC import CNC
from mocks import MockSender


class TestGRBL1(unittest.TestCase):
    def setUp(self):
        self.sender = MockSender()
        self.controller = GRBL1.Controller(self.sender)
        # Typical work offset so wx = mx - wcox
        CNC.vars["wcox"] = 40.0
        CNC.vars["wcoy"] = -1.333
        CNC.vars["wcoz"] = -0.041
        CNC.vars["state"] = ""

    def test_status_parsing(self):
        status = (
            "<Idle|MPos:0.000,-1.333,2.001|WCO:40.000,-1.333,-0.041|"
            "FS:120.5,8000|Ov:100,100,100|Bf:15,128>"
        )
        self.controller.parseBracketAngle(status, [])

        self.assertEqual(CNC.vars["state"], "Idle")
        self.assertEqual(CNC.vars["mx"], 0.000)
        self.assertEqual(CNC.vars["my"], -1.333)
        self.assertEqual(CNC.vars["mz"], 2.001)
        self.assertEqual(CNC.vars["wcox"], 40.000)
        self.assertEqual(CNC.vars["wcoy"], -1.333)
        self.assertEqual(CNC.vars["wcoz"], -0.041)
        self.assertEqual(CNC.vars["wx"], round(0.000 - 40.000, CNC.digits))
        self.assertEqual(CNC.vars["wy"], round(-1.333 - (-1.333), CNC.digits))
        self.assertEqual(CNC.vars["wz"], round(2.001 - (-0.041), CNC.digits))
        self.assertEqual(CNC.vars["curfeed"], 120.5)
        self.assertEqual(CNC.vars["curspindle"], 8000.0)
        self.assertEqual(CNC.vars["OvFeed"], 100)
        self.assertEqual(CNC.vars["OvRapid"], 100)
        self.assertEqual(CNC.vars["OvSpindle"], 100)
        self.assertEqual(CNC.vars["planner"], 15)
        self.assertEqual(CNC.vars["rxbytes"], 128)
        self.assertTrue(self.sender._posUpdate)

    def test_status_hold_and_pins(self):
        status = "<Hold:1|MPos:1.000,2.000,3.000|Pn:XYZ>"
        self.controller.parseBracketAngle(status, [])

        self.assertEqual(CNC.vars["state"], "Hold:1")
        self.assertEqual(CNC.vars["mx"], 1.0)
        self.assertEqual(CNC.vars["my"], 2.0)
        self.assertEqual(CNC.vars["mz"], 3.0)
        self.assertEqual(CNC.vars["pins"], "XYZ")

    def test_params_parsing(self):
        params_lines = [
            "[G54:10.000,-7.000,-9.000]",
            "[G92:1.000,2.000,3.000]",
            "[G28:0.000,0.000,0.000]",
            "[G30:4.000,5.000,6.000]",
            "[TLO:1.234]",
            "[PRB:3.000,4.000,-0.500:1]",
            "[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]",
        ]
        for line in params_lines:
            self.assertTrue(self.controller.parseBracketSquare(line), line)

        self.assertEqual(CNC.vars["G54"], ["10.000", "-7.000", "-9.000"])
        self.assertEqual(CNC.vars["G92X"], 1.0)
        self.assertEqual(CNC.vars["G92Y"], 2.0)
        self.assertEqual(CNC.vars["G92Z"], 3.0)
        self.assertEqual(CNC.vars["G28X"], 0.0)
        self.assertEqual(CNC.vars["G28Y"], 0.0)
        self.assertEqual(CNC.vars["G28Z"], 0.0)
        self.assertEqual(CNC.vars["G30X"], 4.0)
        self.assertEqual(CNC.vars["G30Y"], 5.0)
        self.assertEqual(CNC.vars["G30Z"], 6.0)
        self.assertEqual(CNC.vars["TLO"], "1.234")
        self.assertEqual(CNC.vars["prbx"], 3.0)
        self.assertEqual(CNC.vars["prby"], 4.0)
        self.assertEqual(CNC.vars["prbz"], -0.5)
        self.assertEqual(
            CNC.vars["PRB"], ["3.000", "4.000", "-0.500", "1"]
        )
        self.assertIn("G0", CNC.vars["G"])
        self.assertIn("G54", CNC.vars["G"])

    def test_tlo_single_value(self):
        self.assertTrue(self.controller.parseBracketSquare("[TLO:1.500]"))
        self.assertEqual(CNC.vars["TLO"], "1.500")

    def test_tlo_grblhal_xyz(self):
        # grblHAL reports TLO for all axes, Z is the last one (#1753)
        self.assertTrue(
            self.controller.parseBracketSquare("[TLO:0.100,0.200,1.500]"))
        self.assertEqual(CNC.vars["TLO"], "1.500")

    # Startup banner, controller autodetection between GRBL0 and GRBL1
    def parseBanner(self, banner, controller):
        selected = []
        self.sender.controller = controller
        self.sender.controllerSet = selected.append
        self.sender._stop = False
        self.assertTrue(self.controller.parseLine(banner, [], []))
        return selected

    def test_banner_grbl1(self):
        self.assertEqual(
            self.parseBanner("Grbl 1.1h ['$' for help]", "GRBL0"), ["GRBL1"])

    def test_banner_grbl0(self):
        self.assertEqual(
            self.parseBanner("Grbl 0.9j ['$' for help]", "GRBL1"), ["GRBL0"])

    def test_banner_without_version(self):
        # Must not crash and must keep the selected controller (#1892)
        self.assertEqual(
            self.parseBanner("Grbl for ARM32 V1.1f.20170801", "GRBL1"), [])

    def test_override_set_feed_100(self):
        CNC.vars["_OvFeed"] = 100
        CNC.vars["OvFeed"] = 90
        CNC.vars["_OvRapid"] = 100
        CNC.vars["OvRapid"] = 100
        CNC.vars["_OvSpindle"] = 100
        CNC.vars["OvSpindle"] = 100

        self.controller.overrideSet()

        self.assertEqual(self.sender.written, [GRBL1.OV_FEED_100])

    def test_jog(self):
        self.controller.jog("X10")
        self.assertEqual(self.sender.written, ["$J=G91 X10 F100000"])

    def test_jog_rate(self):
        # Jog feed rate from the configuration (#1491)
        Utils.addSection("Control")
        Utils.config.set("Control", "jograte", "1500.5")
        try:
            self.controller.jog("Y-1")
        finally:
            Utils.config.remove_option("Control", "jograte")
        self.assertEqual(self.sender.written, ["$J=G91 Y-1 F1500.5"])

    def test_failed_probe_ignored(self):
        # Stale position of a failed probe, e.g. from $# after an alarm,
        # must not count as a probe result (#1216)
        CNC.vars["prbx"] = CNC.vars["prby"] = CNC.vars["prbz"] = 7.0
        self.sender._probeUpdate = False
        self.assertTrue(
            self.controller.parseBracketSquare("[PRB:0.000,0.000,0.000:0]"))
        self.assertFalse(self.sender._probeUpdate)
        self.assertEqual(self.sender.gcode.probe.points, [])
        self.assertEqual(CNC.vars["prbx"], 7.0)
        self.assertEqual(CNC.vars["prbz"], 7.0)

    def test_purge_restores_modes(self):
        # After the reset the feed is 0, so a restore line with G38.2 or G1
        # fails with error:22 and loses the WCS and units too (#1208)
        self.controller.parseBracketSquare(
            "[GC:G38.2 G55 G18 G20 G91 G94 M5 M9 T0 F0 S0]")
        CNC.vars["TLO"] = 1.5

        class Serial:
            def flush(self):
                pass

        self.sender.serial = Serial()
        for name in ("stopProbe", "runEnded"):
            setattr(self.sender, name, lambda: None)
        self.sender.unlock = lambda clearAlarm=True: None
        with mock.patch("time.sleep"):
            self.controller.purgeController()
        self.assertIn("G55 G18 G20 G91 G94", self.sender.written)
        self.assertIn("G43.1Z1.5", self.sender.written)
        for line in self.sender.written:
            self.assertNotIn("G38", str(line))
