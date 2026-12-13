"""End-to-end tests: headless Sender <-> simulated GRBL over a pty.

The simulator is any program that speaks GRBL on stdin/stdout. It is exposed
on a pseudo-terminal and bCNC opens its slave side as a serial port.
By default it is tests/fake-grbl.py (simple, but with positions, states,
feed hold, reset, jogging and parser state). A real simulator can be used:

    GRBL_SIM="/path/to/grbl_sim.exe -n" python -m unittest \
        discover -s unittests/integration -v
"""
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import tty
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC, WAIT  # noqa: E402
from Sender import Sender  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.bCNC

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FAKE_GRBL = (f"{shlex.quote(sys.executable)} "
             f"{shlex.quote(os.path.join(REPO, 'tests', 'fake-grbl.py'))}")
SIM_CMD = os.environ.get("GRBL_SIM")
RUN_TIMEOUT = float(os.environ.get("GRBL_SIM_TIMEOUT", "120"))


class HeadlessSender(Sender):
    """Sender without Tk. Replicates the non-GUI parts of Application."""

    def __init__(self):
        super().__init__()
        self.received = []
        self.errors = []
        self.sent = []
        self.oks = 0
        self.toolAcks = 0  # 0xA3 written

    def serial_write(self, data):
        if data == b"\xa3":
            self.toolAcks += 1
        return super().serial_write(data)

    # GUI hooks used by Sender
    def disable(self):
        pass

    def enable(self):
        pass

    def setStatus(self, msg, force_update=False):
        pass

    def checkStop(self):
        return self._stop

    def _startRun(self):
        self.cleanAfter = True
        self.clearError()
        self.initRun()
        self._runLines = sys.maxsize
        self._gcount = 0
        CNC.vars["running"] = True
        CNC.vars["_OvChanged"] = True

    # Non-GUI core of Application.run() of the loaded program (Start)
    def runProgram(self):
        self._startRun()
        self._paths = self.gcode.compile(self.queue, self.checkStop)
        if self._paths is None:
            self.compileAborted()
            return
        self._runLines = len(self._paths) + 1  # plus the wait
        self.queue.put((WAIT,))

    # Non-GUI core of Application.run(lines=...)
    def runLines(self, lines):
        self._startRun()
        n = 1  # including the final WAIT
        for line in CNC.compile(lines):
            if line is not None:
                self.queue.put(line + "\n" if isinstance(line, str) else line)
                n += 1
        self._runLines = n
        self.queue.put((WAIT,))

    # Non-GUI part of Application.monitorSerial()
    def pump(self):
        while not self.log.empty():
            msg, line = self.log.get_nowait()
            if msg == Sender.MSG_BUFFER:
                self.sent.append(line.strip())
            elif msg == Sender.MSG_OK:
                self.oks += 1
            elif msg == Sender.MSG_ERROR:
                self.errors.append(line)
            elif msg == Sender.MSG_RECEIVE:
                self.received.append(line)
                if line.lower().startswith(("error", "alarm")):
                    self.errors.append(line)
        if self._jobDonePending:
            self._jobDonePending = False
            self.jobDone()
        if self.running and self._gcount >= self._runLines:
            self.runEnded()

    def waitFor(self, cond, timeout):
        end = time.time() + timeout
        while time.time() < end:
            self.pump()
            if cond():
                return True
            time.sleep(0.05)
        self.pump()
        return False



class SimulatorTestCase(unittest.TestCase):
    """Headless sender connected to a simulated controller"""

    CONTROLLER = "GRBL1"

    def simulator(self):
        return SIM_CMD or FAKE_GRBL

    def connect(self):
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10),
            f"never Idle, state={CNC.vars['state']} rx={self.s.received[-5:]}")
        self.s._alarm = False

    def load_program(self, lines):
        """Open a program, like File > Open"""
        filename = os.path.join(self.dir.name, "job.nc")
        with open(filename, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.s.load(filename)
        self.assertTrue(self.s.gcode.blocks)

    def machine_position(self):
        self.s.mcontrol.viewStatusReport()
        self.s.waitFor(lambda: False, 0.3)
        return CNC.vars["mx"], CNC.vars["my"], CNC.vars["mz"]

    def motions(self):
        """G0/G1 lines sent (not G10...), without spaces"""
        lines = [ln.upper().replace(" ", "") for ln in self.s.sent]
        return [ln for ln in lines if re.match(r"G[01](?!\d)", ln)]

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        cmd = self.simulator()
        # Simulator talks on the pty master, bCNC opens the slave like a
        # real serial port. Raw mode: no echo, no CR/LF translation.
        master, slave = os.openpty()
        tty.setraw(slave)
        self.sim = subprocess.Popen(
            cmd, shell=True, stdin=master, stdout=master,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
        os.close(master)
        self.slave = slave
        self.s = HeadlessSender()
        self.s.controllerSet(self.CONTROLLER)
        self.s.open(os.ttyname(slave), 115200)

    def tearDown(self):
        self.s.close()
        os.close(self.slave)
        try:
            os.killpg(self.sim.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.sim.wait(timeout=5)
        except subprocess.TimeoutExpired:
            # e.g. the grblHAL simulator ignores SIGTERM (^F quits it)
            os.killpg(self.sim.pid, signal.SIGKILL)
            self.sim.wait(timeout=5)
        self.dir.cleanup()


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class StreamingTest(SimulatorTestCase):
    def test_connect_and_status(self):
        self.connect()

    def test_stream_program(self):
        self.connect()
        program = ["G21", "G90", "G0 X0 Y0 Z5"]
        # Lots of short moves to keep the 128 byte RX buffer saturated
        for i in range(60):
            program.append(f"G1 X{i % 10 + 1:.3f} Y{i // 10:.3f} Z-0.1 F3000")
        program.append("G0 X10 Y5 Z2")

        self.s.runLines(program)
        done = self.s.waitFor(lambda: not self.s.running, RUN_TIMEOUT)
        self.assertTrue(done, f"run did not finish, gcount={self.s._gcount}"
                              f"/{self.s._runLines} rx={self.s.received[-5:]}")
        self.assertEqual(self.s.errors, [])
        motion = [ln for ln in self.s.sent if ln.upper().startswith(("G0", "G1"))]
        self.assertEqual(len(motion), 62, self.s.sent)

        self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10)
        self.s.mcontrol.viewStatusReport()
        self.s.waitFor(lambda: False, 1)
        self.assertAlmostEqual(CNC.vars["wx"], 10.0, places=2)
        self.assertAlmostEqual(CNC.vars["wy"], 5.0, places=2)
        self.assertAlmostEqual(CNC.vars["wz"], 2.0, places=2)



# A run stopped by the controller (error, alarm) must end, so bCNC accepts
# commands again: before, only Stop or a hard reset recovered (#642)
@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class RunErrorTest(SimulatorTestCase):
    def simulator(self):
        return FAKE_GRBL  # its failing probe and M100 error are needed

    def start(self, program):
        self.connect()
        # Many lines after the failing one, so the queue still holds lines
        # when the error arrives and the run can't just finish by itself
        self.s.runLines(program + [f"G0 X{i}" for i in range(200)])
        return self.s.waitFor(lambda: not self.s.running, 10)

    def test_failed_probe_ends_run(self):
        self.assertTrue(self.start(["G21", "G38.2 Z-5 F100"]),
                        "run did not end")
        self.assertEqual(CNC.vars["state"], "ALARM:5")
        # Unlock is accepted now and the controller gets Idle again
        self.s.mcontrol.unlock()
        self.assertTrue(
            self.s.waitFor(lambda: "$X" in self.s.sent, 5), self.s.sent)
        self.s.mcontrol.viewStatusReport()
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 5),
            CNC.vars["state"])

    def test_error_ends_run(self):
        self.assertTrue(self.start(["G21", "M100"]), "run did not end")
        self.assertEqual(self.s.errors[0], "error:20")
        self.s.mcontrol.viewStatusReport()
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 5),
            CNC.vars["state"])
        self.assertEqual(self.s.statusText(), "error:20")
        self.s.clearError()
        self.assertEqual(self.s.statusText(), "Idle")

    def test_check_mode_error_stays_in_check(self):
        # Error while compiling a job in $C: a purge/reset would drop GRBL
        # to Idle with no error on the DRO
        self.connect()
        self.s.sendGCode("$C")
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Check", 5),
            CNC.vars["state"])
        self.load_program(
            ["G21 G90", "G0 X0", "M100"]
            + [f"G0 X{i}" for i in range(1, 400)])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 10),
                        "run did not end")
        self.assertTrue(
            self.s.errors and self.s.errors[0] == "error:20", self.s.errors)
        self.assertEqual(CNC.vars["state"], "Check")
        self.assertEqual(self.s.statusText(), "error:20")
        self.assertFalse(
            any("Grbl 1.1h" in ln for ln in self.s.received[1:]),
            self.s.received[-8:])

    def test_m6_unsupported(self):
        # GRBL 1.1 has no tool change: with the tool policy "Send M6
        # commands" it refuses M6 with error:20. The run ends there and
        # nothing after M6 is sent (the WAIT after it, #1602)
        self.addCleanup(setattr, CNC, "toolPolicy", CNC.toolPolicy)
        CNC.toolPolicy = 0
        self.connect()
        self.load_program(["G21 G90", "G0 X1", "M6 T2"]
                          + [f"G0 X{i}" for i in range(2, 200)])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 10),
                        "run did not end")
        self.assertEqual(self.s.errors[0], "error:20")
        self.assertEqual(self.motions(), ["G0X1"])
        self.assertFalse(self.s._toolChange)
        self.assertEqual(self.s.toolAcks, 0)

    def test_scan_margins_beyond_travel(self):
        # #1260: Scan margins (with no G-code loaded) of an autolevel area
        # beyond the machine travel: soft limit, a critical alarm GRBL only
        # leaves with a reset. bCNC stayed "running" and nothing helped.
        self.connect()
        self.assertEqual(self.s.gcode.blocks, [])
        probe = self.s.gcode.probe
        probe.xmin, probe.xmax, probe.ymin, probe.ymax = 0, 2000, 0, 10
        self.s.runLines(probe.scanMargins())  # what Scan margins runs
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 10),
                        "run did not end")
        self.assertEqual(CNC.vars["state"], "ALARM:2")

        self.s.mcontrol.softReset()  # Reset, then Unlock
        self.s.waitFor(lambda: False, 1)
        self.s.mcontrol.unlock()
        self.s.mcontrol.viewStatusReport()
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 5),
            CNC.vars["state"])

        probe.xmax = 10  # and a scan inside of the travel works again
        self.s.runLines(probe.scanMargins())
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 10))
        self.s.mcontrol.viewStatusReport()
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 5),
            CNC.vars["state"])


# What a user does every day: open a program, start it, pause, resume,
# stop, jog. Against the default fake controller, or GRBL_SIM.
@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class EverydaySessionTest(SimulatorTestCase):
    G55 = (100.0, 50.0, 0.0)  # work offset of the program

    def setUp(self):
        super().setUp()
        self.connect()
        self.s.sendGCode("G10 L2 P2 X{} Y{} Z{}".format(*self.G55))
        self.s.waitFor(lambda: False, 0.5)

    def open_program(self, squares=10):
        """Open a program in G55: squares of 10 mm, ending at X0 Y0 Z5"""
        lines = ["(everyday test job)", "G21 G90 G55", "G0 Z5",
                 "G0 X0 Y0", "G1 Z-1 F500"]
        for _ in range(squares):
            lines += ["G1 X10 Y0", "G1 X10 Y10", "G1 X0 Y10", "G1 X0 Y0"]
        lines += ["G0 Z5", "M5"]
        self.load_program(lines)
        return 4 + 4 * squares + 1  # motion lines

    def wait_idle_after_run(self):
        self.assertTrue(self.s.waitFor(lambda: not self.s.running,
                                       RUN_TIMEOUT), "run did not end")
        # end of job cleanup (purge) and the controller back in Idle
        self.assertTrue(self.s.waitFor(
            lambda: not self.s.cleanAfter and CNC.vars["state"] == "Idle",
            RUN_TIMEOUT), CNC.vars["state"])

    def assert_wcs_g55(self):
        # the controller itself still is in G55 after the reset bCNC does
        # at the end or on stop (#1208)
        CNC.vars["G"] = []  # wait for a fresh $G report
        self.s.mcontrol.viewState()
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["G"], 5))
        self.assertIn("G55", CNC.vars["G"])

    def test_run_pause_resume(self):
        motions = self.open_program()
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: self.s._gcount > 20, 10))

        self.s.pause()  # feed hold
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"].startswith("Hold"), 5),
            CNC.vars["state"])
        held = self.machine_position()
        self.s.waitFor(lambda: False, 0.5)
        self.assertEqual(self.machine_position(), held, "moved while held")

        self.s.resume()
        self.wait_idle_after_run()
        self.assertEqual(self.s.errors, [])
        sent = [ln for ln in self.s.sent if ln.upper().startswith(("G0", "G1"))]
        self.assertEqual(len(sent), motions, sent)
        # program ends at work X0 Y0 Z5
        for value, expected in zip(self.machine_position(),
                                   (self.G55[0], self.G55[1], 5.0)):
            self.assertAlmostEqual(value, expected, places=3)
        self.assert_wcs_g55()

    def test_jog(self):
        start = self.machine_position()
        self.s.mcontrol.jog("X10")
        self.s.mcontrol.jog("Y-5")
        self.assertTrue(self.s.waitFor(
            lambda: self.machine_position()[:2] == (start[0] + 10,
                                                    start[1] - 5), 5),
            self.machine_position())
        self.assertTrue(any(ln.startswith("$J=G91") for ln in self.s.sent))

    def test_jog_stop(self):
        # #1458: a jog key held down (Application.jogKey) repeats the jog
        # when the lines sent before are planned, released the controller
        # cancels them: the jogs piled up and ran on
        start = self.machine_position()[0]
        with unittest.mock.patch("Utils.getFloat", return_value=60):
            end = time.time() + 1
            while time.time() < end:  # key repeat
                if not self.s.sline:
                    self.s.mcontrol.jog("X1")  # 10 mm/s in the fake
                self.s.waitFor(lambda: False, 0.03)
        self.assertEqual(CNC.vars["state"], "Jog")
        self.s.mcontrol.jogStop()
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Idle", 1), CNC.vars["state"])
        moved = self.machine_position()[0] - start
        self.s.waitFor(lambda: False, 1)
        self.assertEqual(self.machine_position()[0] - start, moved)
        self.assertLess(moved, 12)
        self.assertEqual(self.s.errors, [])

    def test_eeprom_write_waits_for_ok(self):
        # GRBL loses what arrives while it writes the EEPROM: the next
        # line only after the ok of G10 or $x= (garbled lines otherwise)
        for i in range(5):
            self.s.sendGCode("G10 L20 P1 X0 Y0 Z0")
            self.s.sendGCode("$#")
            self.s.sendGCode("G10 L2 P1 X0 Y0 Z0")
            self.s.sendGCode(f"G90 G0 X{i + 1} Y2 Z0")
            self.s.sendGCode("$120=500")
            self.s.sendGCode(f"G90 G0 X{i + 2} Y3 Z0")
        self.assertTrue(self.s.waitFor(
            lambda: self.machine_position() == (6.0, 3.0, 0.0), 10),
            self.machine_position())
        self.assertEqual(self.s.errors, [])

    def test_line_longer_than_buffer(self):
        # Would never fit in the 128 bytes of the buffer: sent alone instead
        # of blocking the sender (GRBL doesn't count its comment)
        self.s.sendGCode("G90 G0 X5 Y1 ;" + "x" * 140)
        self.s.sendGCode("G0 X6")
        self.assertTrue(self.s.waitFor(
            lambda: self.machine_position()[:2] == (6.0, 1.0), 10),
            self.machine_position())
        self.assertEqual(self.s.errors, [])

    def test_stop_and_run_again(self):
        self.open_program()
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: self.s._gcount > 20, 10))
        self.s.stopRun()
        self.assertFalse(self.s.running)
        # stopped with a feed hold first, so no position lost (no alarm)
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Idle", 5), CNC.vars["state"])
        self.assertEqual(self.s.errors, [])
        self.assert_wcs_g55()

        self.s.runProgram()  # and the next run works
        self.wait_idle_after_run()
        self.assertEqual(self.s.errors, [])

    def test_stop_purges_once(self):
        # The stop purges the controller, jobDone() must not purge it
        # again once Idle (a second reset wiping what was sent meanwhile)
        self.open_program()
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: self.s._gcount > 20, 10))
        purges = []
        purge = self.s.purgeController
        self.s.purgeController = lambda: (purges.append(1), purge())
        self.s.stopRun()
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Idle", 5), CNC.vars["state"])
        self.s.waitFor(lambda: False, 3)
        self.assertEqual(len(purges), 1)


# grblHAL manual tool change (#1602): on M6 the controller waits in the
# Tool state, bCNC acknowledges it (0xA3), holds the program and lets the
# user jog and touch off until the cycle start. Against the fake controller
# or the grblHAL simulator (GRBL_SIM), configured here for $341=1.
@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class ToolChangeTest(SimulatorTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, CNC, "toolPolicy", CNC.toolPolicy)
        CNC.toolPolicy = 0  # Send M6 commands
        self.connect()
        # grblHAL: manual tool change, homing without switches, so $H
        # only sets the position (the change needs a homed Z)
        for line in ("$341=1", "$22=33", "$44=0", "$45=0", "$46=0", "$H",
                     "G10 L20 P1 X0 Y0 Z0", "G21 G90 G54"):
            self.s.sendGCode(line)
        self.assertTrue(self.s.waitFor(
            lambda: self.s.queue.empty() and CNC.vars["state"] == "Idle", 10))
        self.s.waitFor(lambda: False, 0.5)
        self.s.pump()
        self.s.errors.clear()
        self.s.sent.clear()

    def wait_tool_change(self):
        self.assertTrue(self.s.waitFor(
            lambda: self.s._toolChange and CNC.vars["state"] == "Tool", 10),
            f"no tool change, state={CNC.vars['state']} sent={self.s.sent}")
        self.assertTrue(self.s.running)
        self.s.waitFor(lambda: False, 1)  # time to send more, if it would

    def touch_off_and_resume(self):
        # touch off: set Z of the work offset (DRO), grblHAL refuses the
        # cycle start before
        self.s.sendGCode("G10 L20 P1 Z0")
        self.assertTrue(self.s.waitFor(
            lambda: "G10 L20 P1 Z0" in self.s.sent, 5), self.s.sent)
        self.s.waitFor(lambda: False, 0.5)
        self.s.pause()  # the Pause/Resume button: cycle start
        self.assertTrue(self.s.waitFor(lambda: not self.s.running,
                                       RUN_TIMEOUT), "run did not end")
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Idle", 10), CNC.vars["state"])
        self.assertFalse(self.s._toolChange)

    def test_program_waits_for_tool_change(self):
        self.load_program(["G21 G90 G54", "G0 X10", "M6 T2",
                           "G0 X20", "G0 X30"])
        self.s.runProgram()
        self.wait_tool_change()
        self.assertEqual(self.motions(), ["G0X10"])  # nothing after M6
        self.assertEqual(self.s.errors, [])
        self.assertEqual(self.s.toolAcks, 1)
        # the answers to the commands of the user are not lines of the
        # program: they must not end the run before its last lines
        gcount = self.s._gcount

        # the user can jog
        start = self.machine_position()
        self.s.mcontrol.jog("X5")
        self.assertTrue(self.s.waitFor(
            lambda: self.machine_position()[0] == start[0] + 5, 10),
            self.machine_position())

        # a move of G-code is refused, it does not stop the program
        self.s.sendGCode("G0 X0")
        self.assertTrue(self.s.waitFor(
            lambda: "error:40" in self.s.errors, 5), self.s.errors)
        self.assertTrue(self.s.running)
        self.assertTrue(self.s.waitFor(  # error shown till the next status
            lambda: CNC.vars["state"] == "Tool", 5), CNC.vars["state"])
        self.assertTrue(self.s._toolChange)
        # still the same tool change, after the Jog state too
        self.assertEqual(self.s.toolAcks, 1)
        self.assertEqual(self.s._gcount, gcount)

        self.touch_off_and_resume()
        self.assertEqual(self.motions(), ["G0X10", "G0X0", "G0X20", "G0X30"])
        self.assertEqual(self.s.errors, ["error:40"])
        self.assertAlmostEqual(self.machine_position()[0], 30.0, places=3)

    def test_lines_sent_before_the_tool_state(self):
        # Without the WAIT of a compiled program (e.g. a macro), lines after
        # M6 are sent before the Tool state: the controller keeps them aside
        # and executes them after the tool change
        self.s.runLines(["G21 G90 G54", "G0 X10", "M6 T3", "G0 X20",
                         "G0 X30"])
        self.wait_tool_change()
        self.assertEqual(self.machine_position()[0], 10.0)
        self.touch_off_and_resume()
        self.assertEqual(self.s.errors, [])
        self.assertAlmostEqual(self.machine_position()[0], 30.0, places=3)

    def test_stop_during_tool_change(self):
        self.load_program(["G21 G90 G54", "G0 X10", "M6 T4",
                           "G0 X20", "G0 X30"])
        self.s.runProgram()
        self.wait_tool_change()
        self.s.stopRun()
        self.assertFalse(self.s.running)
        self.assertTrue(self.s.waitFor(
            lambda: not self.s._toolChange
            and CNC.vars["state"] in ("Idle", "Alarm"), 10),
            CNC.vars["state"])
        self.s.waitFor(lambda: False, 1)
        self.assertEqual(self.motions(), ["G0X10"])
        self.assertEqual(self.machine_position()[0], 10.0)

    def test_m6_from_mdi(self):
        # Not running: M6 typed by the user, jog, cycle start
        self.s.sendGCode("M6 T5")
        self.assertTrue(self.s.waitFor(
            lambda: self.s._toolChange and CNC.vars["state"] == "Tool", 10),
            CNC.vars["state"])
        start = self.machine_position()
        self.s.mcontrol.jog("Y5")
        self.assertTrue(self.s.waitFor(
            lambda: self.machine_position()[1] == start[1] + 5, 10),
            self.machine_position())
        self.s.sendGCode("G10 L20 P1 Z0")
        self.s.waitFor(lambda: False, 0.5)
        self.s.pause()
        self.assertTrue(self.s.waitFor(
            lambda: not self.s._toolChange
            and CNC.vars["state"] == "Idle", 10), CNC.vars["state"])
        self.assertEqual(self.s.errors, [])


if __name__ == "__main__":
    unittest.main()
