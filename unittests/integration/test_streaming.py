"""End-to-end streaming test: headless Sender <-> simulated GRBL over a socket.

The simulator is any program that speaks GRBL on stdin/stdout. It is exposed
on a pseudo-terminal and bCNC opens its slave side as a serial port.

    GRBL_SIM="/path/to/grbl_sim.exe -n" python -m unittest \
        discover -s unittests/integration -v

Without GRBL_SIM the dumb tests/fake-grbl.sh is used (protocol only, it
never moves, so position assertions are skipped).
"""
import os
import shlex
import signal
import subprocess
import sys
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
FAKE_GRBL = os.path.join(REPO, "tests", "fake-grbl.sh")
FAKE_GRBL_ALARM = os.path.join(REPO, "tests", "fake-grbl-alarm.py")
SIM_CMD = os.environ.get("GRBL_SIM")
REALISTIC = bool(SIM_CMD)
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

    # Non-GUI core of Application.run(lines=...)
    def runLines(self, lines):
        self.cleanAfter = True
        CNC.vars["errline"] = ""
        self.initRun()
        self._runLines = sys.maxsize
        self._gcount = 0
        CNC.vars["running"] = True
        CNC.vars["_OvChanged"] = True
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
        return SIM_CMD or f"{shlex.quote(FAKE_GRBL)} -c"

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
        self.sim.wait(timeout=5)


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class StreamingTest(SimulatorTestCase):
    def test_connect_and_status(self):
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10),
            f"never Idle, state={CNC.vars['state']} rx={self.s.received[-5:]}",
        )

    def test_stream_program(self):
        self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10)
        self.s._alarm = False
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

        if REALISTIC:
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
        return f"{shlex.quote(sys.executable)} {shlex.quote(FAKE_GRBL_ALARM)}"

    def start(self, program):
        self.assertTrue(
            self.s.waitFor(lambda: CNC.vars["state"] == "Idle", 10))
        self.s._alarm = False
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

if __name__ == "__main__":
    unittest.main()
