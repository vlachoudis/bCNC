import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from controllers import MARLIN  # noqa: E402
from controllers._GenericController import InternalLine  # noqa: E402
from mocks import MockSender  # noqa: E402

UPSTREAM = ("FIRMWARE_NAME:Marlin bugfix-2.1.x SOURCE_CODE_URL:github.com/"
            "MarlinFirmware/Marlin PROTOCOL_VERSION:1.0")
BUDDY = ("FIRMWARE_NAME:Prusa-Firmware-Buddy 6.2.6+8948 (Github) "
         "SOURCE_CODE_URL:https://github.com/prusa3d/Prusa-Firmware-Buddy "
         "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Prusa-MK4 EXTRUDER_COUNT:1")


class Sender(MockSender):
    def __init__(self):
        super().__init__()
        self.internal = []  # (line, urgent)
        self.serial = True

    def sendInternal(self, line, urgent=False, tag=None):
        self.internal.append((line, urgent))

    def runEnded(self):
        self.running = False

    def stopProbe(self):
        pass

    def acceptKey(self, skip=False):
        return True


class TestMARLIN(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        self.controller = self.sender.attach(MARLIN.Controller(self.sender))

    def connect(self, banner, caps):
        self.controller.parseLine(banner)
        for cap in caps:
            self.controller.parseLine(cap)

    def sent(self):
        return [line for line, _urgent in self.sender.internal]

    def split(self, line):
        return [(str(p), getattr(p, "tag", None))
                for p in self.controller.splitLine(line)]

    def test_one_command_per_line(self):
        self.assertEqual(self.split("G91 G0 X10\n"),
                         [("G91\n", "part"), ("G0 X10\n", None)])
        self.assertEqual(self.split("g90g0x1y2\n"),
                         [("G90\n", "part"), ("G0 X1 Y2\n", None)])
        # G53 applies to the command after it, on the same line
        self.assertEqual(self.split("G53 G0 X1\n"), [("G53 G0 X1\n", None)])
        # The command first, before its parameters
        self.assertEqual(self.split("F100 G1 X1\n"), [("G1 F100 X1\n", None)])
        # Text arguments are not split
        self.assertEqual(self.split("M117 G1 done\n"),
                         [("M117 G1 done\n", None)])

    def test_probe_position_after_probe(self):
        parts = self.controller.splitLine("G91 G38.2 Z-10 F100\n")
        self.assertEqual([str(p) for p in parts],
                         ["G91\n", "G38.2 Z-10 F100\n", "M114\n"])
        self.assertEqual(parts[2].tag, "probe")
        # Dropped with the line on a stop
        self.assertTrue(parts[0].program and parts[2].program)

    def test_upstream_stop(self):
        self.connect(UPSTREAM, ["Cap:EMERGENCY_PARSER:1", "Cap:SPINDLE:1"])
        self.sender.running = True
        self.controller.feedHold()
        self.sender.purgeController()
        self.assertEqual(self.sent(),
                         ["P000", "M410", "R000", "G4 P1100", "M5", "M114"])

    def test_p000_unknown(self):
        self.connect(UPSTREAM, ["Cap:EMERGENCY_PARSER:1"])
        self.sender.sline[:] = [InternalLine("P000\n")]
        self.controller.parseLine('echo:Unknown command: "P000"')
        self.assertFalse(self.controller.realtime())

    def test_position_autoreport(self):
        # M154: the position every second, even while M114 waits behind
        # the moves; not logged
        self.connect(UPSTREAM, ["Cap:AUTOREPORT_POS:1"])
        self.assertEqual(self.sent(), ["M154 S1"])
        while not self.sender.log.empty():  # the banner
            self.sender.log.get()
        self.sender.sline[:] = ["G1 X5\n"]
        self.controller.parseLine("X:1.00 Y:2.00 Z:3.00 E:0.00 Count X:80")
        self.assertEqual(MARLIN.CNC.vars["wy"], 2.0)
        self.assertTrue(self.sender.log.empty())

    def test_autoreport_before_probe_reply(self):
        # M154 between the ok of the probe and the reply of its M114
        self.controller.autoPosition = True
        points = self.sender.gcode.probe.points
        for error, expect in (([], [3.0]), (["Error:Failed"], [])):
            points.clear()
            self.sender.sline[:] = self.controller.splitLine("G38.2 Z3\n")
            for line in error + ["ok", "X:0.00 Y:0.00 Z:4.20 E:0.00",
                                 "X:0.00 Y:0.00 Z:3.00 E:0.00", "ok"]:
                self.controller.parseLine(line)
            self.assertEqual([z for _x, _y, z in points], expect)

    def test_upstream_without_caps(self):
        # No capability report: everything, as before
        self.connect(UPSTREAM, [])
        self.sender.running = True
        self.sender.purgeController()
        self.assertEqual(self.sent(), ["M410", "G4 P1100", "M5", "M114"])

    def test_end_of_job(self):
        # Idle, nothing to stop: no M410 and its dwell
        self.connect(UPSTREAM, ["Cap:EMERGENCY_PARSER:1", "Cap:SPINDLE:1"])
        self.sender.purgeController()
        self.assertEqual(self.sent(), ["M5", "M114"])

    def test_prusa_buddy_stop(self):
        # M410 leaves Prusa's planner discarding every move until a reset,
        # there is no spindle and no emergency parser
        self.connect(BUDDY, ["Cap:EMERGENCY_PARSER:0", "Cap:AUTOLEVEL:1"])
        self.assertTrue(self.controller.buddy)
        self.sender.running = True
        self.controller.feedHold()
        self.controller.resume()
        self.sender.purgeController()
        self.assertEqual(self.sent(), [])
        self.assertFalse(self.sender.running)

    def test_unlock(self):
        # Plain M999 answers "Resend:" and a second ok, M999 R resets Prusa
        for banner in (UPSTREAM, BUDDY):
            self.sender.written.clear()
            self.connect(banner, [])
            self.controller.unlock()
            self.assertEqual(self.sender.written, ["M999 S"])

    def test_ok_after_error_counted_once(self):
        self.sender.running = True
        sline = self.sender.sline
        sline[:] = ["M1234\n", "G0 X1\n"]
        self.controller.parseLine('echo:Unknown command: "M1234"')
        self.assertTrue(self.sender._stop)
        self.controller.parseLine("ok")
        self.assertEqual(sline, ["G0 X1\n"])

    def test_internal_line_acked_first(self):
        sline = self.sender.sline
        sline[:] = [InternalLine("M114\n", "status"), "G0 X1\n"]
        self.controller.parseLine("X:1.00 Y:2.00 Z:3.00 E:0.00 Count X:0")
        self.controller.parseLine("ok")
        self.assertEqual(sline, ["G0 X1\n"])
        self.controller.parseLine("ok")
        self.assertEqual(sline, [])

    def test_prusa_keepalive_ignored(self):
        self.assertTrue(self.controller.parseLine("echo:busy: processing"))
        self.assertTrue(self.sender.log.empty())


if __name__ == "__main__":
    unittest.main()
