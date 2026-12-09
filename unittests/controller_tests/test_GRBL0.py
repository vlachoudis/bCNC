import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from controllers import GRBL0
from CNC import CNC
from mocks import MockSender


class TestGRBL0(unittest.TestCase):
    def setUp(self):
        self.sender = MockSender()
        self.controller = GRBL0.Controller(self.sender)

    def test_status_parsing(self):
        status_string = "<Idle,MPos:0.000,-1.333,2.001,WPos:-40.000,0.000,2.042>"
        self.controller.parseBracketAngle(status_string, [])

        self.assertEqual(CNC.vars["state"], "Idle")
        self.assertEqual(CNC.vars["mx"], 0.000)
        self.assertEqual(CNC.vars["my"], -1.333)
        self.assertEqual(CNC.vars["mz"], 2.001)
        self.assertEqual(CNC.vars["wx"], -40.000)
        self.assertEqual(CNC.vars["wy"], 0.000)
        self.assertEqual(CNC.vars["wz"], 2.042)
        # Status reports are polled, they must not flood the log (#1250)
        self.assertTrue(self.sender.log.empty())

    def test_startup_block_is_not_an_ack(self):
        # #1809: Grbl 0.9 echoes the startup block without the ">" of 1.1
        cline, sline = [5], ["G0X1"]
        for line in ("G20ok", "G4P-1error: Invalid gcode ID:24"):
            self.controller.parseLine(line, cline, sline)
        self.assertEqual((cline, sline), ([5], ["G0X1"]))
        self.assertEqual(self.sender._gcount, 0)
        self.controller.parseLine("ok", cline, sline)
        self.assertEqual((cline, sline), ([], []))

    def test_state_after_error(self):
        # The state was kept after connecting or an error (bCNC assumes an
        # alarm): Hold was never shown, pause never resumed
        self.sender._alarm = True
        self.controller.parseBracketAngle(
            "<Hold,MPos:0.000,0.000,0.000,WPos:0.000,0.000,0.000>", [])
        self.assertEqual(CNC.vars["state"], "Hold")

    def test_offset_change_reads_params(self):
        # $10=1 derives the work position from $#: read it again (#1438)
        self.controller.parseLine("ok", [5], ["G92X0\n"])
        self.assertEqual(self.sender.written, ["$#"])
        self.controller.parseLine("ok", [5], ["G1X10\n"])
        self.assertEqual(self.sender.written, ["$#"])

    def test_status_without_wpos(self):
        # #1438: $10=1 reports only MPos, the offset is the one of $# and $G
        saved = {k: CNC.vars.get(k) for k in ("WCS", "G55", "G92", "TLO")}
        self.addCleanup(CNC.vars.update, saved)
        CNC.vars.update(WCS="G55", G55=[10.0, 20.0, -30.0],
                        G92=[1.0, 0.0, 0.0], TLO="0.5")
        self.sender.sio_wait = True
        self.controller.parseBracketAngle(
            "<Idle,MPos:18.275,18.100,-5.000>", [])
        self.assertEqual(CNC.vars["state"], "Idle")
        self.assertEqual(CNC.vars["mz"], -5.0)
        self.assertEqual((CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"]),
                         (7.275, -1.9, 24.5))
        self.assertFalse(self.sender.sio_wait)  # %wait ends
        # $10=2: only WPos
        self.controller.parseBracketAngle("<Idle,WPos:7.275,-1.900,24.500>", [])
        self.assertEqual((CNC.vars["mx"], CNC.vars["mz"]), (18.275, -5.0))

    def test_params_parsing(self):
        params_lines = [
            "[G54:10.000,-7.000,-9.000]",
            "[G55:0.000,0.000,0.000]",
            "[G56:0.000,-1.333,2.001]",
            "[G57:-40.000,0.000,2.042]",
            "[G58:3.333,4.444,5.555]",
            "[G59:-10.001,-20.002,-30.003]",
            "[G28:0.000,0.000,0.000]",
            "[G30:0.000,0.000,0.000]",
            "[G92:0.000,0.000,0.000]",
            "[TLO:0.000]",
            "[PRB:3.000,4.000,-0.500:1]",
        ]
        for line in params_lines:
            self.controller.parseBracketSquare(line)

        self.assertEqual(CNC.vars["G54"], [10.0, -7.0, -9.0])
        self.assertEqual(CNC.vars["G55"], [0.0, 0.0, 0.0])
        self.assertEqual(CNC.vars["G56"], [0.0, -1.333, 2.001])
        self.assertEqual(CNC.vars["G57"], [-40.0, 0.0, 2.042])
        self.assertEqual(CNC.vars["G58"], [3.333, 4.444, 5.555])
        self.assertEqual(CNC.vars["G59"], [-10.001, -20.002, -30.003])
        self.assertEqual(CNC.vars["G28"], [0.0, 0.0, 0.0])
        self.assertEqual(CNC.vars["G30"], [0.0, 0.0, 0.0])
        self.assertEqual(CNC.vars["G92"], [0.0, 0.0, 0.0])

        self.assertEqual(CNC.vars["TLO"], "0.000")

        self.assertEqual(CNC.vars["PRB"], [3.0, 4.0, -0.5])
        self.assertEqual(CNC.vars["prbx"], 3.0)
        self.assertEqual(CNC.vars["prby"], 4.0)
        self.assertEqual(CNC.vars["prbz"], -0.5)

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
