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
        self.controller = self.sender.attach(GRBL1.Controller(self.sender))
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
        self.controller.parseBracketAngle(status)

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
        self.controller.parseBracketAngle(status)

        self.assertEqual(CNC.vars["state"], "Hold:1")
        self.assertEqual(CNC.vars["mx"], 1.0)
        self.assertEqual(CNC.vars["my"], 2.0)
        self.assertEqual(CNC.vars["mz"], 3.0)
        self.assertEqual(CNC.vars["pins"], "XYZ")

    def test_cycle_start_pin(self):
        # Once per press, not when held (or floating) since the connection
        idle = "<Idle|MPos:0.000,0.000,0.000|FS:0,0>"
        pressed = "<Idle|MPos:0.000,0.000,0.000|FS:0,0|Pn:S>"
        runs = []
        for line in (pressed, pressed, idle, pressed, pressed, idle):
            self.sender._cycleStartRun = False
            self.controller.parseBracketAngle(line)
            runs.append(self.sender._cycleStartRun)
        self.assertEqual(runs, [False, False, False, True, False, False])
        # not while a program runs
        self.sender.running = True
        self.controller.parseBracketAngle(pressed)
        self.assertFalse(self.sender._cycleStartRun)

    def test_status_wpos(self):
        # $10=0 or 2 reports the work position (#1687)
        self.sender._posUpdate = False
        self.controller.parseBracketAngle("<Idle|WPos:1.000,2.000,3.000>")

        self.assertEqual(CNC.vars["state"], "Idle")
        self.assertEqual(CNC.vars["wx"], 1.0)
        self.assertEqual(CNC.vars["mx"], 41.0)
        self.assertEqual(CNC.vars["mz"], round(3.0 - 0.041, CNC.digits))
        self.assertTrue(self.sender._posUpdate)

    def test_status_wco_after_mpos(self):
        # The new offset of the same report applies to its position
        self.controller.parseBracketAngle(
            "<Idle|MPos:10.000,0.000,0.000|WCO:4.000,0.000,0.000>")
        self.assertEqual(CNC.vars["wx"], 6.0)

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
        # grblHAL reports TLO for all axes (#1753)
        self.assertTrue(
            self.controller.parseBracketSquare("[TLO:0.100,0.200,1.500]"))
        self.assertEqual(CNC.vars["TLO"], "1.500")
        # more axes: Z is the third one, not the last
        self.controller.parseBracketSquare(
            "[TLO:0.000,0.000,2.500,0.000,0.000,0.000]")
        self.assertEqual(CNC.vars["TLO"], "2.500")

    # Startup banner, controller autodetection between GRBL0 and GRBL1
    def parseBanner(self, banner, controller):
        selected = []
        self.sender.controller = controller
        self.sender.controllerSet = selected.append
        self.sender._stop = False
        self.assertTrue(self.controller.parseLine(banner))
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

    def test_startup_block_is_not_an_ack(self):
        # #1809: ">G20:ok" after the banner acknowledges no line of bCNC
        sline = self.sender.sline
        sline[:] = ["G0X1"]
        for line in (">G20:ok", ">G4P-1:error:3"):
            self.controller.parseLine(line)
        self.assertEqual(sline, ["G0X1"])
        self.assertFalse(self.sender._alarm)

    def test_override_set_feed_100(self):
        CNC.vars["_OvFeed"] = 100
        CNC.vars["OvFeed"] = 90
        CNC.vars["_OvRapid"] = 100
        CNC.vars["OvRapid"] = 100
        CNC.vars["_OvSpindle"] = 100
        CNC.vars["OvSpindle"] = 100

        self.controller.overrideSet()

        self.assertEqual(self.sender.written, [GRBL1.OV_FEED_100])

    def test_blocks_receive_eeprom_writes(self):
        # GRBL can't receive while it writes the EEPROM
        for line in ("G10 L2 P1 X0\n", "g10l20p1z0\n", "G90 G10 L20 P2 X1\n",
                     "G28.1\n", "G30.1\n", "$120=500\n", "$N0=G21\n",
                     "$I=my machine\n", "$RST=#\n"):
            with self.subTest(line=line):
                self.assertTrue(self.controller.blocksReceive(line))
        for line in ("G1 X10\n", "G28\n", "G30\n", "G100\n", "G10.1\n",
                     "$G\n", "$#\n", "$$\n", "$X\n", "$I\n",
                     "$J=G91 X1 F100\n", "G1 X1 F10\n"):
            with self.subTest(line=line):
                self.assertFalse(self.controller.blocksReceive(line))

    def test_override_waits_for_report(self):
        # The next step only once the status report shows the last one:
        # from a stale Ov it was sent twice, 160% instead of 150%
        CNC.vars.update(_OvFeed=150, OvFeed=100, _OvRapid=100, OvRapid=100,
                        _OvSpindle=100, OvSpindle=100)
        self.controller.overrideSet()  # all the steps at once
        self.controller.overrideSet()  # Ov not reported yet
        self.assertEqual(self.sender.written, [GRBL1.OV_FEED_i10 * 5])
        self.assertTrue(CNC.vars["_OvChanged"])  # still to be reached
        CNC.vars["OvFeed"] = 130  # the firmware merged 2 of them
        self.controller.overrideSet()
        self.assertEqual(self.sender.written[-1], GRBL1.OV_FEED_i10 * 2)
        CNC.vars["OvFeed"] = 150
        self.controller.overrideSet()
        self.assertEqual(len(self.sender.written), 2)
        self.assertFalse(CNC.vars["_OvChanged"])  # 150% reached
        # a new target is applied at once, without waiting for a report
        CNC.vars["_OvFeed"] = 160
        self.controller.overrideSet()
        self.assertEqual(self.sender.written[-1], GRBL1.OV_FEED_i10)

    def test_override_steps_at_once(self):
        CNC.vars.update(_OvFeed=37, OvFeed=100, _OvRapid=100, OvRapid=100,
                        _OvSpindle=113, OvSpindle=100)
        self.controller.overrideSet()
        self.assertEqual(self.sender.written, [
            GRBL1.OV_FEED_d10 * 6 + GRBL1.OV_FEED_d1 * 3,
            GRBL1.OV_SPINDLE_i10 + GRBL1.OV_SPINDLE_i1 * 3])

    def test_override_retried_without_report(self):
        # A firmware reporting Ov rarely (FluidNC): next step after 5s
        CNC.vars.update(_OvFeed=120, OvFeed=100, _OvRapid=100, OvRapid=100,
                        _OvSpindle=100, OvSpindle=100)
        with mock.patch("time.time", return_value=1000.0):
            self.controller.overrideSet()
        with mock.patch("time.time", return_value=1004.0):
            self.controller.overrideSet()
        self.assertEqual(len(self.sender.written), 1)
        with mock.patch("time.time", return_value=1006.0):
            self.controller.overrideSet()
        self.assertEqual(len(self.sender.written), 2)

    def test_rx_buffer_size_from_status(self):
        # grblHAL has a buffer of 1024 bytes, reported free when empty
        status = "<Idle|MPos:0.000,0.000,0.000|Bf:100,1023>"
        self.sender.sline[:] = ["G0 X1\n"]  # line in flight
        self.controller.parseBracketAngle(status)
        self.assertEqual(self.controller.rx_buffer_size, 128)
        self.sender.sline.clear()
        self.controller.parseBracketAngle(status)
        self.assertEqual(self.controller.rx_buffer_size, 1023)
        # GRBL on AVR: 128
        self.controller.parseBracketAngle(
            "<Idle|MPos:0.000,0.000,0.000|Bf:15,128>")
        self.assertEqual(self.controller.rx_buffer_size, 128)
        # back to the default when connecting (maybe another board)
        self.controller.parseBracketAngle(status)
        with mock.patch("Utils.getStr", return_value=""):
            self.controller.initController()
        self.assertEqual(self.controller.rx_buffer_size, 128)

    def test_work_offset(self):
        self.assertEqual(self.controller.wcsCommand(1, {"X": 1.0, "Z": 0.0}),
                         "G21G10L20P2X1Z0")
        self.assertEqual(self.controller.wcsCommand(8, {"Y": -2.5}),
                         "G92Y-2.5")

    def test_jog(self):
        self.controller.jog("X10")
        self.assertEqual(self.sender.written, ["$J=G91 G21 X10 F100000"])

    def test_moves_in_bcnc_units(self):
        # #1812: the controller can be in G20 of a program or startup block
        self.addCleanup(setattr, CNC, "inch", CNC.inch)
        CNC.inch = True
        self.controller.jog("X1")
        self.controller.goto(1, 2)
        self.assertEqual(self.sender.written,
                         ["$J=G91 G20 X1 F100000", "G90G20G0X1Y2"])

    def test_jog_rate(self):
        # Jog feed rate from the configuration (#1491)
        Utils.addSection("Control")
        Utils.config.set("Control", "jograte", "1500.5")
        try:
            self.controller.jog("Y-1")
        finally:
            Utils.config.remove_option("Control", "jograte")
        self.assertEqual(self.sender.written, ["$J=G91 G21 Y-1 F1500.5"])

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
        self.controller.parseBracketSquare("[G92:10.000,0.000,0.000]")
        CNC.vars["TLO"] = 1.5
        CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"] = 5, 6, -1

        class Serial:
            def flush(self):
                pass

        self.sender.serial = Serial()
        for name in ("stopProbe", "runEnded"):
            setattr(self.sender, name, lambda: None)
        with mock.patch.object(self.controller, "wait",
                               lambda *a: iter(())):
            self.sender.purgeController()
        # The reset clears G92; TLO and G92 are in mm, as reported, and
        # the units of the program come back after them, after $X
        self.assertEqual(self.sender.written[-7:-5], [
            "$X", "G55 G18 G20 G91 G94"])
        self.assertEqual(self.sender.written[-5:-2], [
            "G21G43.1Z1.5", "G21G92X5Y6Z-1", "G55 G18 G20 G91 G94"])
        for line in self.sender.written:
            self.assertNotIn("G38", str(line))

    # grblHAL manual tool change protocol (#1602)
    TOOL = "<Tool|MPos:10.000,0.000,0.000|Bf:100,1023|FS:0,0|A:|T:4>"
    IDLE = "<Idle|MPos:10.000,0.000,0.000|Bf:100,1023|FS:0,0|T:5>"

    def test_tool_state(self):
        self.controller.parseBracketAngle(self.TOOL)
        self.assertEqual(CNC.vars["state"], "Tool")
        self.assertTrue(self.sender._toolChange)
        self.assertEqual(CNC.vars["mx"], 10.0)
        self.controller.parseBracketAngle(self.IDLE)
        self.assertFalse(self.sender._toolChange)

    def test_jog_during_tool_change(self):
        # Jogging of the user (or its feed hold) during the tool change is
        # still the tool change, it ends with the cycle start or a reset
        self.controller.parseBracketAngle(self.TOOL)
        for state in ("Jog", "Hold:0", "Hold:1", "Jog"):
            self.controller.parseBracketAngle(
                f"<{state}|MPos:12.000,0.000,0.000|FS:0,0>")
            self.assertTrue(self.sender._toolChange, state)
        self.controller.parseBracketAngle(self.TOOL)
        self.assertTrue(self.sender._toolChange)
        self.controller.parseBracketAngle(
            "<Run|MPos:10.000,0.000,0.000|FS:500,0>")
        self.assertFalse(self.sender._toolChange)
        # a Jog or Hold outside of a tool change is no tool change
        for state in ("Jog", "Hold:0"):
            self.controller.parseBracketAngle(
                f"<{state}|MPos:12.000,0.000,0.000|FS:0,0>")
            self.assertFalse(self.sender._toolChange, state)

    def test_alarm_ends_tool_change(self):
        self.controller.parseBracketAngle(self.TOOL)
        self.controller.parseBracketAngle(
            "<Alarm|MPos:10.000,0.000,0.000|FS:0,0>")
        self.assertFalse(self.sender._toolChange)

    def test_message_during_tool_change(self):
        # Shown to the user: grblHAL refuses the cycle start before the
        # touch off
        self.sender._toolChange = True
        self.assertTrue(self.controller.parseBracketSquare(
            "[MSG:Warning: Perform a probe with $TPW first!]"))
        self.assertEqual(self.sender._msg,
                         "Warning: Perform a probe with $TPW first!")
        # other messages are not shown there
        self.sender._toolChange = False
        self.sender._msg = None
        self.controller.parseBracketSquare("[MSG:Caution: Unlocked]")
        self.assertIsNone(self.sender._msg)

    def test_wait_lasts_until_tool_changed(self):
        # %wait (and the WAIT after M6) ends when the tool change is done,
        # not already in the Tool state with an empty buffer
        self.sender.sio_wait = True
        self.controller.parseBracketAngle(self.TOOL)
        self.assertTrue(self.sender.sio_wait)
        self.controller.parseBracketAngle(self.IDLE)
        self.assertFalse(self.sender.sio_wait)

    def test_tool_change_ack(self):
        # acknowledged once on the Tool state, also after a jog of the user
        self.sender._msg = "Insert the 3 mm end mill"  # %msg of the program
        for state in (self.TOOL, "<Jog|MPos:12.000,0.000,0.000|FS:0,0>",
                      self.TOOL):
            self.controller.parseBracketAngle(state)
        self.assertEqual(self.sender.written, [b"\xa3"])
        self.assertEqual(self.sender._msg, "Insert the 3 mm end mill")

    def test_error_during_tool_change_keeps_program(self):
        # error of a command of the user (jog beyond the limits...) while
        # the program waits for the tool change: it must not be stopped
        self.sender.running = True
        self.sender._toolChange = True
        self.sender.sline[:] = ["$J=G91 X9999 F100\n"]
        self.controller.parseLine("error:15")
        self.assertFalse(self.sender._stop)
        # but an alarm stops it
        self.controller.parseLine("ALARM:4")
        self.assertTrue(self.sender._stop)

    def test_error_outside_tool_change_stops_program(self):
        self.sender.running = True
        self.sender.sline[:] = ["M100\n"]
        self.controller.parseLine("error:20")
        self.assertTrue(self.sender._stop)

    def test_parse_error_does_not_replace_hw_state(self):
        # error:N is stored for the DRO; status reports still set state
        for hw in ("Idle", "Check", "Run"):
            CNC.vars["errline"] = ""
            CNC.vars["errcode"] = ""
            CNC.vars["state"] = hw
            self.sender.sline[:] = ["M100\n"]
            self.controller.parseLine("error:20")
            self.assertEqual(CNC.vars["errcode"], "error:20")
            self.assertEqual(CNC.vars["errline"], "M100")
            self.assertEqual(CNC.vars["state"], hw)
            self.controller.parseBracketAngle(
                f"<{hw}|MPos:0.000,0.000,0.000|FS:0,0>")
            self.assertEqual(CNC.vars["state"], hw)

    def test_errline_is_first_error_of_run(self):
        # grblHAL answers the lines in its buffer after an error with the
        # same error: the failed line is the first one, also for the errors
        # arriving after the run ended, until the purge of the job (cleanAfter)
        self.sender.cleanAfter = True
        CNC.vars["errline"] = ""  # cleared when the run starts
        self.sender.sline[:] = ["G1 X1 Q5\n", "G1 X2\n", "G1 X3\n"]
        for _ in range(3):
            self.controller.parseLine("error:36")
        self.assertEqual(CNC.vars["errline"], "G1 X1 Q5")
        # outside of a run the last error is shown
        self.sender.cleanAfter = False
        self.sender.sline[:] = ["M100\n"]
        self.controller.parseLine("error:20")
        self.assertEqual(CNC.vars["errline"], "M100")

    def test_pause_button_resumes_tool_change(self):
        # Pause/resume button: cycle start (~) in the Tool state, the
        # feed hold (!) of a running program otherwise
        class Serial:
            def flush(self):
                pass

        self.sender.serial = Serial()
        self.sender._pause = False
        resumed = []
        self.sender.resume = lambda: resumed.append(True)
        self.sender.feedHold = lambda: resumed.append(False)
        self.sender._toolChange = True
        self.sender.pause()
        self.sender._toolChange = False
        self.sender.pause()
        self.assertEqual(resumed, [True, False])
