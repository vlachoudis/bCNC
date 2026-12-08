import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from controllers import RepRapFW as RRF  # noqa: E402
from controllers._GenericController import InternalLine  # noqa: E402
from test_MARLIN import Sender  # noqa: E402

# Replies of RepRapFirmware 3.6, from its sources
M115 = ("FIRMWARE_NAME: RepRapFirmware for Duet 3 MB6HC FIRMWARE_VERSION: "
        "3.6.1 ELECTRONICS: Duet 3 MB6HC v1.02 FIRMWARE_DATE: 2025-08-01")
M114 = ("X:1.000 Y:2.000 Z:3.000 E:0.000 Count 800 1600 2000 "
        "Machine 11.000 22.000 33.000 Bed comp 0.000")


class TestRepRapFW(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        self.controller = RRF.Controller(self.sender)

    def split(self, line):
        return [(str(p), getattr(p, "tag", None))
                for p in self.controller.splitLine(line)]

    def test_firmware_name(self):
        self.controller.parseLine(M115, [], [])
        self.assertEqual(RRF.CNC.vars["version"],
                         "RepRapFirmware for Duet 3 MB6HC")

    def test_several_commands_per_line(self):
        self.assertEqual(self.split("G91 G0 X10\n"), [("G91 G0 X10\n", None)])

    def test_spindle_after_the_moves(self):
        # M3/M4/M5 and the coolant act when received over USB
        for line in ("M3 S1000\n", "m05\n", "G0 X1 M8\n", "M9\n"):
            self.assertEqual(self.split(line),
                             [("M400\n", "part"), (line, None)], line)
        for line in ("M30\n", "M300 S440\n", "G0 X1 ; M5\n",
                     "G0 X1 (M3)\n", "M3.1\n"):
            self.assertEqual(self.split(line), [(line, None)], line)

    def test_position(self):
        self.controller.parseLine(M114, [], [])
        v = RRF.CNC.vars
        self.assertEqual((v["wx"], v["wy"], v["wz"]), (1.0, 2.0, 3.0))
        self.assertEqual((v["mx"], v["my"], v["mz"]), (11.0, 22.0, 33.0))
        self.assertEqual((v["wcox"], v["wcoy"], v["wcoz"]),
                         (10.0, 20.0, 30.0))

    def test_status(self):
        sline = [InternalLine('M409 K"state.status"\n', "status")]
        for status, state in (("processing", "Run"), ("held", "Hold"),
                              ("halted", "Alarm"), ("idle", "Idle")):
            self.controller.parseLine(json.dumps(
                {"key": "state.status", "flags": "", "result": status}),
                [], sline)
            self.assertEqual(RRF.CNC.vars["state"], state, status)

    def test_object_model_report(self):
        # Every 2 s while busy after a M409: live machine position
        self.controller.parseLine(M114, [], [])
        while not self.sender.log.empty():  # M114, not a status query
            self.sender.log.get()
        axes =[{"machinePosition": 15.5}, {"machinePosition": 25.0},
                {"machinePosition": 35.0}, {"machinePosition": 0.0}]
        line = json.dumps({"key": "", "flags": "d99fi", "result": {
            "move": {"axes": axes}, "state": {"status": "processing"}}})
        self.assertTrue(self.controller.parseLine(line, [], []))
        v = RRF.CNC.vars
        self.assertEqual((v["mx"], v["my"], v["mz"]), (15.5, 25.0, 35.0))
        self.assertEqual((v["wx"], v["wy"], v["wz"]), (5.5, 5.0, 5.0))
        self.assertTrue(self.controller._busy)
        self.assertTrue(self.sender.log.empty())

    def test_unsupported_command_is_error(self):
        self.sender.running = True
        sline = ["M1234\n", "G0 X1\n"]
        self.controller.parseLine("Warning: M1234: Command is not supported",
                                  [6, 6], sline)
        self.assertTrue(self.sender._stop)

    def test_other_warning_not_error(self):
        self.sender.running = True
        self.assertFalse(self.controller.parseLine(
            "Warning: Driver 0 warning: phase A may be disconnected",
            [6], ["G0 X1\n"]))
        self.assertFalse(self.sender._stop)

    def test_work_offset_all_workplaces(self):
        self.sender.event_generate = lambda *args, **kwargs: None
        for p, wcs in enumerate(RRF.WCS):
            self.sender.written.clear()
            RRF.CNC.vars["WCS"] = wcs
            self.controller._wcsSet(0, None, None)
            self.assertEqual(self.sender.written,
                             [f"G10 L20 P{p + 1} X0"], wcs)


if __name__ == "__main__":
    unittest.main()
