"""End-to-end tests: headless Sender <-> simulated GRBL over a pty.

The simulator is any program that speaks GRBL on stdin/stdout. It is exposed
on a pseudo-terminal and bCNC opens its slave side as a serial port.
By default it is tests/fake-grbl.py (simple, but with positions, states,
feed hold, reset, jogging and parser state). A real simulator can be used:

    GRBL_SIM="/path/to/grbl_sim.exe -n" python -m unittest \
        discover -s unittests/integration -v
"""
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import tty
import unittest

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

    # GUI hooks used by Sender
    def disable(self):
        pass

    def enable(self):
        pass

    def setStatus(self, msg, force_update=False):
        pass

    def checkStop(self):
        return False

    def _startRun(self):
        self.cleanAfter = True
        CNC.vars["errline"] = ""
        self.initRun()
        self._runLines = sys.maxsize
        self._gcount = 0
        CNC.vars["running"] = True
        CNC.vars["_OvChanged"] = True

    # Non-GUI core of Application.run() of the loaded program (Start)
    def runProgram(self):
        self._startRun()
        self._paths = self.gcode.compile(self.queue, self.checkStop)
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

    def simulator(self):
        return SIM_CMD or FAKE_GRBL

    def connect(self):
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10),
            f"never Idle, state={CNC.vars['state']} rx={self.s.received[-5:]}")
        self.s._alarm = False

    def setUp(self):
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
        self.s.controllerSet("GRBL1")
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
        self.dir = tempfile.TemporaryDirectory()
        self.connect()
        self.s.sendGCode("G10 L2 P2 X{} Y{} Z{}".format(*self.G55))
        self.s.waitFor(lambda: False, 0.5)

    def tearDown(self):
        super().tearDown()
        self.dir.cleanup()

    def open_program(self, squares=10):
        """Open a program in G55: squares of 10 mm, ending at X0 Y0 Z5"""
        lines = ["(everyday test job)", "G21 G90 G55", "G0 Z5",
                 "G0 X0 Y0", "G1 Z-1 F500"]
        for _ in range(squares):
            lines += ["G1 X10 Y0", "G1 X10 Y10", "G1 X0 Y10", "G1 X0 Y0"]
        lines += ["G0 Z5", "M5"]
        filename = os.path.join(self.dir.name, "job.nc")
        with open(filename, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.s.load(filename)
        self.assertTrue(self.s.gcode.blocks)
        return 4 + 4 * squares + 1  # motion lines

    def machine_position(self):
        self.s.mcontrol.viewStatusReport()
        self.s.waitFor(lambda: False, 0.3)
        return CNC.vars["mx"], CNC.vars["my"], CNC.vars["mz"]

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

if __name__ == "__main__":
    unittest.main()
