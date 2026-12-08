import queue
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC, WAIT  # noqa: E402
from GCode import Block, GCode  # noqa: E402
from Sender import Sender, ToolChange  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.bCNC


# M6 in the program sent to the controller (GCode.compile())
class TestToolChangeCompile(unittest.TestCase):
    def setUp(self):
        self.policy = CNC.toolPolicy

    def tearDown(self):
        CNC.toolPolicy = self.policy

    def compile(self, lines):
        gcode = GCode()
        gcode.cnc.startup = ""
        block = Block("test")
        block.extend(lines)
        gcode.blocks.append(block)
        q = queue.Queue()
        paths = gcode.compile(q)
        out = []
        while not q.empty():
            item = q.get()
            out.append(item.strip() if isinstance(item, str) else item)
        self.assertEqual(len(paths), len(out))  # a path for every item
        return out

    def test_send_m6_waits_for_the_tool_change(self):
        # Policy "Send M6 commands": nothing after M6 is sent before the
        # controller is done with the tool change (grblHAL Tool state #1602)
        CNC.toolPolicy = 0
        out = self.compile(["G0 X1", "M6 T2", "G0 X2", "T3 M06", "G0 X3"])
        self.assertEqual(out, ["G0X1", "M6T2", (WAIT,), "G0X2",
                               "T3M06", (WAIT,), "G0X3"])

    def test_skip_m6_no_wait(self):
        CNC.toolPolicy = 1  # "Ignore M6 commands"
        out = self.compile(["G0 X1", "M6 T2", "G0 X2"])
        self.assertEqual(out, ["G0X1", "G0X2"])

    def test_words_after_m6_kept(self):
        # #1393: M6 not the last M of the line was not a tool change (sent,
        # GRBL error:20), the spindle words of the line were dropped
        CNC.toolPolicy = 1
        self.assertEqual(self.compile(["T2 M6 S12000 M3", "G0 X2"]),
                         ["S12000M3", "G0X2"])
        CNC.toolPolicy = 4  # the tool change of bCNC, then the words
        out = self.compile(["T2 M6 S12000 M3", "G0 X2"])
        self.assertIn((WAIT,), out)
        self.assertEqual(out[-2:], ["S12000M3", "G0X2"])
        self.assertNotIn("T2M6S12000M3", out)

    def test_m6x_codes_no_wait(self):
        # M60, M61... are not a tool change
        CNC.toolPolicy = 0
        out = self.compile(["M61 Q2", "G0 X2"])
        self.assertNotIn((WAIT,), out)


# Bookkeeping of the serialIO thread during a tool change (Sender.ToolChange)
class TestToolChangeSender(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        self.acks = []
        self.sender.mcontrol.toolChangeAck = lambda: self.acks.append(1)
        self.tool = ToolChange(self.sender)

    def log(self):
        out = []
        while not self.sender.log.empty():
            out.append(self.sender.log.get_nowait())
        return out

    def test_start_holds_the_program(self):
        cline = [10, 12]  # sent after M6, kept aside by the controller
        self.assertIsNone(self.tool.start("G0X20\n", cline))
        self.assertTrue(self.tool.active)
        self.assertEqual(self.tool.held, "G0X20\n")
        self.assertEqual(self.tool.heldBytes, 22)
        self.assertEqual(self.acks, [1])
        self.assertIn("Tool change", self.sender._msg)

    def test_end_continues_with_the_program(self):
        self.tool.start("G0X20\n", [])
        self.sender.toolQueue.put("$J=G91X1F100\n")  # not fetched any more
        cline, sline = [9], ["$TPW\n"]  # fetched, but not sent: dropped
        self.assertEqual(self.tool.end("$TPW\n", cline, sline), "G0X20\n")
        self.assertEqual((cline, sline), ([], []))
        self.assertTrue(self.sender.toolQueue.empty())
        self.assertFalse(self.tool.active)
        self.assertEqual(self.tool.heldBytes, 0)
        self.assertIsNone(self.sender._msg)
        self.assertEqual(self.log()[-1][0], Sender.MSG_ERROR)

    def test_message_of_the_program_kept(self):
        self.sender._msg = "Insert the 3 mm end mill"  # %msg before M6
        self.tool.start(None, [])
        self.assertEqual(self.sender._msg, "Insert the 3 mm end mill")
        self.tool.end(None, [], [])
        self.assertEqual(self.sender._msg, "Insert the 3 mm end mill")

    def test_stop_forgets_everything(self):
        self.sender._toolChange = True
        self.tool.start("G0X20\n", [10])
        self.sender.toolQueue.put("$J=G91X1F100\n")
        self.tool.stop()
        self.assertFalse(self.sender._toolChange)
        self.assertFalse(self.tool.active)
        self.assertIsNone(self.tool.held)
        self.assertEqual(self.tool.heldBytes, 0)
        self.assertTrue(self.sender.toolQueue.empty())


if __name__ == "__main__":
    unittest.main()
