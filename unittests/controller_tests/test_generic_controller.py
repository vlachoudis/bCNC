import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNC import CNC  # noqa: E402
from controllers import _GenericController as generic  # noqa: E402
from mocks import MockSender  # noqa: E402


class Serial:
    def __init__(self):
        self.flushed = 0

    def flush(self):
        self.flushed += 1


class TestGenericController(unittest.TestCase):
    def setUp(self):
        saved = dict(CNC.vars)
        self.addCleanup(lambda: (CNC.vars.clear(), CNC.vars.update(saved)))
        self.sender = MockSender()
        self.controller = self.sender.attach(
            generic._GenericController(self.sender))
        CNC.vars["state"] = "Idle"

    def logged(self):
        items = []
        while not self.sender.log.empty():
            items.append(self.sender.log.get_nowait())
        return items

    def test_parse_line_routing(self):
        rx = self.sender.MSG_RECEIVE
        self.assertTrue(self.controller.parseLine(""))
        # a status report not asked for (sio_status) is only logged
        status = "<Idle,MPos:1.000,2.000,3.000>"
        self.assertTrue(self.controller.parseLine(status))
        self.assertEqual(CNC.vars["state"], "Idle")
        self.assertTrue(self.controller.parseLine("[TLO:1.500]"))
        self.assertEqual(CNC.vars["TLO"], "1.500")
        self.assertTrue(self.sender._probeUpdate)
        self.assertTrue(self.controller.parseLine("$110=500.000 (x max rate)"))
        self.assertEqual(CNC.vars["grbl_110"], "500.000")
        self.assertTrue(self.controller.parseLine("$N0="))  # no setting
        self.assertNotIn("grbl_N0", CNC.vars)
        self.assertEqual(self.logged(), [
            (rx, status), (rx, "[TLO:1.500]"),
            (rx, "$110=500.000 (x max rate)"), (rx, "$N0=")])
        # unknown lines are left to the Sender to log
        self.assertFalse(self.controller.parseLine("Hello world"))
        self.assertEqual(self.logged(), [])

    def test_parse_line_garbage_bracket(self):
        line = "[G54:.,1.000,2.000]"  # matches POSPAT, float(".") fails
        self.assertFalse(self.controller.parseBracketSquare(line))
        self.assertTrue(self.controller.parseLine(line))
        self.assertEqual(CNC.vars["state"], f"Garbage receive: {line}")

    def test_parse_line_ok_and_error(self):
        self.sender.sline[:] = ["G0 X1\n", "M100\n"]
        self.assertTrue(self.controller.parseLine("ok"))
        self.assertEqual(self.sender.sline, ["M100\n"])
        CNC.vars["errcode"] = ""
        self.assertTrue(self.controller.parseLine("error:20"))
        self.assertEqual(CNC.vars["errline"], "M100")
        self.assertEqual(CNC.vars["errcode"], "error:20")
        self.assertEqual(CNC.vars["state"], "Idle")  # not an alarm
        self.assertTrue(self.controller.parseLine("ALARM:1"))
        self.assertEqual(CNC.vars["state"], "ALARM:1")
        self.assertTrue(self.sender._alarm)

    def test_goto_partial_axes(self):
        self.addCleanup(setattr, CNC, "inch", CNC.inch)
        CNC.inch = False
        self.controller.goto(z=5)
        self.controller.goto(x=1.5, a=90, b=0, c=-1.25)
        self.controller.goto()
        self.assertEqual(self.sender.written, [
            "G90G21G0Z5", "G90G21G0X1.5A90B0C-1.25", "G90G21G0"])

    def test_simple_commands(self):
        self.addCleanup(setattr, CNC, "inch", CNC.inch)
        CNC.inch = True
        self.controller.jog("X-1")
        self.controller.setTLO(1.5)
        self.controller.unlock()
        self.controller.home()
        self.assertEqual(self.sender.written, [
            "G91G20G0X-1", "G90", "G20G43.1Z1.5", "$X", "$H"])

    def test_status_report_query(self):
        self.controller.viewStatusReport()  # not connected
        self.assertEqual(self.sender.written, [])
        self.assertFalse(self.sender.sio_status)
        self.sender.serial = Serial()
        self.controller.viewStatusReport()
        self.assertEqual(self.sender.written, [b"?"])
        self.assertTrue(self.sender.sio_status)

    def test_realtime_commands(self):
        self.sender.serial = Serial()
        self.controller.feedHold()
        self.controller.resume()
        self.assertEqual(self.sender.written, [b"!", b"~"])
        self.assertEqual(self.sender.serial.flushed, 2)
        # a connection lost meanwhile is no exception for the GUI
        self.sender.serial = None
        self.controller.feedHold()
        self.assertEqual(self.sender.written[-1], b"!")

    def test_soft_reset_write_failure(self):
        self.sender.serial = Serial()
        self.controller.softReset()
        self.assertEqual(self.sender.written, [b"\030"])
        self.assertTrue(self.sender._reset)
        self.sender._reset = False
        with mock.patch.object(self.sender, "serial_write",
                               side_effect=OSError):
            self.controller.softReset()
        self.assertFalse(self.sender._reset)

    def test_init_controller_writes_config(self):
        with mock.patch("Utils.getStr", return_value="$100=80\n"), \
                mock.patch("time.sleep") as sleep:
            self.controller.initController()
        self.assertEqual(self.sender.written, ["%~\n", "$100=80\n"])
        sleep.assert_called_once()
        self.sender.written.clear()
        with mock.patch("Utils.getStr", return_value=""):
            self.controller.initController()
        self.assertEqual(self.sender.written, [])

    def test_wait_until(self):
        calls = []

        def until():
            calls.append(None)
            return len(calls) >= 3

        self.assertEqual(len(list(self.controller.wait(10, until))), 2)
        self.assertEqual(list(self.controller.wait(0)), [])

    def test_purge_waits_for_hold_to_stand(self):
        # Grbl 0.9 reports Hold while it decelerates: the reset waits for
        # the position to stand still
        CNC.vars.update(state="Hold", mx=0.0, my=0.0, mz=0.0, TLO=0.0,
                        G=[], G92=None, wx=0.0, wy=0.0, wz=0.0)
        self.sender.serial = Serial()
        resets = []
        self.sender.softReset = resets.append
        halfs = []

        def wait(seconds, until=None):
            if seconds == 0.5:
                halfs.append(seconds)
                if len(halfs) <= 2:  # still moving
                    CNC.vars["mx"] += 1.0
            yield

        purge = self.controller.purgeController()
        with mock.patch.object(self.controller, "wait", wait):
            with self.assertRaises(StopIteration) as end:
                while True:
                    next(purge)
        self.assertEqual(len(halfs), 3)
        self.assertEqual(resets, [False])
        self.assertEqual(self.sender.written, [b"!"])
        self.assertEqual(end.exception.value, ["G21G43.1Z0.0"])


if __name__ == "__main__":
    unittest.main()
