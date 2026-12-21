"""End-to-end tests of the MARLIN and RepRapFW controllers: headless Sender <->
tests/fake/fake-marlin.py over a pty (see test_streaming.py).

The fake executes one command per line like Marlin, so the lines bCNC
sends with several (jog, probe) must arrive split.

The Marlin tests can run against a real Marlin, built for the host by
tests/host/build-marlin-sim.sh:

    MARLIN_SIM="stdbuf -oL /path/to/marlin" python -m unittest \
        discover -s unittests/integration -p test_marlin.py -v

or against Marlin on an Arduino Mega 2560 with nothing connected, built
and flashed by tests/firmware/build-marlin-mega.sh (it resets on every
connect):

    MARLIN_PORT=/dev/ttyUSB0 python -m unittest \
        discover -s unittests/integration -p test_marlin.py -k MarlinTest -v
"""
import os
import shlex
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_streaming import (  # noqa: E402
    REPO, HeadlessSender, SimulatorTestCase)

from CNC import CNC  # noqa: E402

FAKE_MARLIN = (
    f"{shlex.quote(sys.executable)} "
    f"{shlex.quote(os.path.join(REPO, 'tests', 'fake', 'fake-marlin.py'))}")
MARLIN_SIM = os.environ.get("MARLIN_SIM")
MARLIN_PORT = os.environ.get("MARLIN_PORT")
TIMEOUT = 60


class OkProtocolTests:
    """Tests of both controllers, mixed in a SimulatorTestCase"""

    ARGS = ""
    # Long enough for several reports of the position: the fake reports
    # (and moves) 10 times faster than the feed and the firmware say
    FEED = 3000

    def simulator(self):
        return FAKE_MARLIN + self.ARGS

    def connect(self):
        super().connect()
        # Home: a real Marlin starts anywhere (X0 Y0 Z0 for the fake, X0
        # Y0 Z5 for Marlin raising Z after homing)
        self.s.runLines(["G28"])
        self.wait_run()
        self.wait_idle()
        self.assertEqual(self.s.errors, [])

    def program(self, squares=5):
        """Ends at work X0 Y0 Z6, with lines of several commands"""
        lines = ["G21", "G90 G0 Z5", "G0 X0 Y0"]
        for _ in range(squares):
            lines += ["G1 X10 Y0 F3000", "G1 X10 Y10", "G1 X0 Y10",
                      "G1 X0 Y0"]
        lines += ["G91 G0 Z1", "G90"]
        return lines

    def wait_run(self):
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, TIMEOUT),
                        f"run did not end, acked={self.s._acked}"
                        f" rx={self.s.received[-5:]}")

    def wait_idle(self):
        self.assertTrue(self.s.waitFor(
            lambda: not self.s.cleanAfter and CNC.vars["state"] == "Idle",
            TIMEOUT), CNC.vars["state"])

    def work_position(self, expect=None):
        """After a fresh position report (every second from Marlin with
        AUTO_REPORT_POSITION), or once it is the one expected"""
        def pos():
            return CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"]
        self.s.waitFor(lambda: pos() == expect, 1.5)
        return pos()

    def test_connect(self):
        self.connect()
        self.assertIn(self.FIRMWARE, CNC.vars["version"])

    def test_stream_program(self):
        self.connect()
        self.s.runLines(self.program())
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.wait_idle()
        self.assertEqual(self.work_position((0.0, 0.0, 6.0)), (0.0, 0.0, 6.0))

    def test_position_does_not_jump_back_while_streaming(self):
        # M114 tells the end of the moves planned, the live report (M154
        # of Marlin, the object model of RRF) where the tool is: showing
        # both made the position jump back and forth
        self.connect()
        shown = []
        control = self.s.mcontrol
        for name in ("position", "objectModel"):
            parse = getattr(control, name, None)
            if parse is None:
                continue

            def wrapper(*args, parse=parse):
                parse(*args)
                shown.append(CNC.vars["wy"])

            setattr(control, name, wrapper)
        # the homed position shown, not the one of the test before
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["wy"] == 0, 5))
        shown.clear()
        # Y only goes up, 40 moves: 8 s at F300, the fake 0.8 s at F3000
        self.s.runLines(["G21", "G90", f"G1 X0 Y0 F{self.FEED}"]
                        + [f"G1 X{10 * (i % 2)} Y{i}" for i in range(40)])
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.assertGreater(len(shown), 2)
        self.assertEqual(shown, sorted(shown))

    def test_jog(self):
        self.connect()
        self.s.mcontrol.jog("X10")
        self.s.mcontrol.jog("Y5")
        self.assertTrue(self.s.waitFor(
            lambda: (CNC.vars["wx"], CNC.vars["wy"]) == (10.0, 5.0), 10),
            (CNC.vars["wx"], CNC.vars["wy"]))

    # Z where the probe from Z5 down triggers: the Z min endstop, where both
    # the fake and the simulator trigger after homing
    PROBE_Z = 0.0
    PROBE_SETUP = []

    def test_probe(self):
        self.connect()
        CNC.vars["prbz"] = 99.0
        self.s.runLines(["G21", "G90", "G0 Z5"] + self.PROBE_SETUP
                        + ["G91 G38.2 Z-10 F600", "G90"])
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.assertAlmostEqual(CNC.vars["prbz"], self.PROBE_Z, delta=0.05)

    def test_failed_probe_ends_run(self):
        self.connect()
        CNC.vars["prbz"] = 99.0
        # Stops above the probe
        self.s.runLines(["G21", "G90", "G0 Z5", "G38.2 Z3 F600"]
                        + [f"G0 X{i}" for i in range(100)])
        self.wait_run()
        self.assertTrue(self.s.errors, "no error reported")
        self.assertEqual(CNC.vars["prbz"], 99.0)  # no probe point

    def test_error_ends_run_and_next_run_works(self):
        self.connect()
        self.s.runLines(["G21", "M1234"] + [f"G0 X{i}" for i in range(100)])
        self.wait_run()
        self.assertTrue(self.s.errors, "no error reported")
        # The ok after the error kept the bookkeeping right
        self.s.errors.clear()
        self.wait_idle()
        self.s.runLines(self.program(2))
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.wait_idle()
        self.assertEqual(self.work_position((0.0, 0.0, 6.0)), (0.0, 0.0, 6.0))


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class MarlinTest(OkProtocolTests, SimulatorTestCase):
    CONTROLLER = "MARLIN"
    FIRMWARE = "Marlin"

    def simulator(self):
        return MARLIN_SIM or super().simulator()

    def setUp(self):
        if not MARLIN_PORT:
            super().setUp()
            return
        self.s = HeadlessSender()
        self.s.controllerSet(self.CONTROLLER)
        self.s.open(MARLIN_PORT, 115200)

    def tearDown(self):
        if not MARLIN_PORT:
            super().tearDown()
            return
        self.s.close()

    if MARLIN_SIM or MARLIN_PORT:
        FEED = 300
    if MARLIN_PORT:
        # Nothing connected: the probe pin, an output low, is hit at once
        PROBE_SETUP = ["M42 P32 I1 S0"]
        PROBE_Z = 5.0

    def test_hold_resume(self):
        self.connect()
        self.s.runLines(self.program(20))
        self.assertTrue(self.s.waitFor(lambda: self.s._acked > 20, 10))
        self.s.pause()
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Hold", 5), CNC.vars["state"])
        # Without the emergency parser Marlin still does (and acknowledges)
        # the lines it got: nothing more is sent
        self.s.waitFor(lambda: False, 0.5)
        held = len(self.s.sent)
        self.s.waitFor(lambda: False, 1)
        self.assertEqual(len(self.s.sent), held, "lines sent while held")
        self.s.resume()
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.wait_idle()
        self.assertEqual(self.work_position((0.0, 0.0, 6.0)), (0.0, 0.0, 6.0))

    def test_stop_and_run_again(self):
        self.connect()
        self.s.runLines(self.program(20))
        self.assertTrue(self.s.waitFor(lambda: self.s._acked > 20, 10))
        self.s.stopRun()  # the run ends with the purge
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 15))
        self.wait_idle()
        stopped = self.work_position()
        self.assertEqual(self.work_position(), stopped, "moved after stop")
        self.assertEqual(self.s.errors, [])

        self.s.runLines(self.program(2))  # and the next run works
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.wait_idle()
        self.assertEqual(self.work_position((0.0, 0.0, 6.0)), (0.0, 0.0, 6.0))

    # Marlin bug: the arc being planned when M410 comes (by the emergency
    # parser) is planned a second later from where it stopped, the lines
    # after it are done too (M410 waits for the second inside the planning)
    @unittest.expectedFailure
    @unittest.skipUnless(MARLIN_SIM or MARLIN_PORT, "arcs: a real Marlin")
    def test_stop_before_arc(self):
        # 16 moves fill the planner, the arc waits for room
        self.connect()
        self.s.runLines(["G21", "G90", "G0 X0 Y0 F3000"]
                        + [f"G1 X{20 * (i % 2 == 0)} Y0 F600"
                           for i in range(16)]
                        + ["G2 X40 Y0 I20 J0", "G1 X40 Y10"])
        self.s.waitFor(lambda: False, 3)
        self.s.stopRun()
        self.wait_idle()
        # After the purge of the end of the run (M410 and its dwell): M114
        # tells where the moves dropped would have ended, until a stop
        self.s.waitFor(lambda: False, 3)
        x, y, _z = self.work_position()
        # Stopped on the line, not at (or on) the arc
        self.assertEqual(y, 0.0)
        self.assertLessEqual(x, 20.0)
        self.assertEqual(self.work_position()[:2], (x, y), "moved after")
        self.assertEqual(self.s.errors, [])


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class RRFTest(OkProtocolTests, SimulatorTestCase):
    CONTROLLER = "RepRapFW"
    FIRMWARE = "RepRapFirmware"
    ARGS = " --rrf"

    def test_machine_position(self):
        self.connect()
        self.s.sendGCode("G0 X10 Y20")
        self.s.sendGCode("G10 L20 P1 X0 Y0")
        self.assertTrue(self.s.waitFor(
            lambda: (CNC.vars["mx"], CNC.vars["wx"], CNC.vars["wcoy"])
            == (10.0, 0.0, 20.0), 5),
            (CNC.vars["mx"], CNC.vars["wx"], CNC.vars["wcoy"]))

    def test_spindle_after_the_moves(self):
        # M3/M5 act when received over USB: M400 before them
        self.connect()
        self.s.runLines(["G21", "M3 S1000"] + self.program(3) + ["M5"])
        self.wait_run()
        self.assertEqual(self.s.errors, [])
        self.assertFalse([x for x in self.s.received if "queued" in x],
                         self.s.received)

    def test_live_position_while_streaming(self):
        # The object model every 2 s while a line waits, not logged
        self.connect()
        reports = []
        parse = self.s.mcontrol.objectModel

        def objectModel(model):
            parse(model)
            reports.append((model["move"]["axes"][0]["machinePosition"],
                            CNC.vars["mx"]))

        self.s.mcontrol.objectModel = objectModel
        # 40 moves: 0.8 s (see FEED)
        self.s.runLines(["G21", "G90", f"G1 X0 Y0 F{self.FEED}"]
                        + [f"G1 X{10 * (i % 2)} Y{i}" for i in range(40)])
        self.wait_run()
        self.assertGreater(len(reports), 2)
        # The live machine position shown
        self.assertTrue(all(r == m for r, m in reports), reports)
        self.assertFalse([x for x in self.s.received if x.startswith("{")])

    def test_work_offset_g59(self):
        self.connect()
        self.s.sendGCode("G59")
        self.s.sendGCode("G0 X10 Y20")
        CNC.vars["WCS"] = "G59"
        self.s.event_generate = lambda *args, **kwargs: None
        self.s.wcsSet(1, 2)
        self.assertTrue(self.s.waitFor(
            lambda: (CNC.vars["wx"], CNC.vars["wy"], CNC.vars["mx"])
            == (1.0, 2.0, 10.0), 5),
            (CNC.vars["wx"], CNC.vars["wy"], CNC.vars["mx"]))

    def test_stop_is_emergency_stop(self):
        self.connect()
        self.s.runLines(self.program(20))
        self.assertTrue(self.s.waitFor(lambda: self.s._acked > 20, 10))
        self.s.stopRun()  # the run ends with the purge
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 15))
        # M112 + M999: the board resets and the port is gone
        self.assertTrue(self.s.waitFor(lambda: self.s.serial is None, 10),
                        "still connected")


if __name__ == "__main__":
    unittest.main()
