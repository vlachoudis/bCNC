import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from Sender import Sender  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.bCNC


# Sender.parseReceived(): lines received from the controller
class TestSenderParse(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        self.sender.controllerSet("GRBL0")
        self.sender.sio_status = True  # normally set up by serialIO()
        self.sender.sio_wait = False

    def logged(self):
        lines = []
        while not self.sender.log.empty():
            lines.append(self.sender.log.get_nowait())
        return lines

    def test_status(self):
        self.sender.parseReceived(
            "<Idle,MPos:1.000,2.000,3.000,WPos:0.000,0.000,0.000>", [], [])
        self.assertEqual(CNC.vars["mx"], 1.0)

    def test_garbled_status(self):
        # Matches STATUSPAT but float(".") fails: must be logged, not raised
        line = "<Idle,MPos:.,2.000,3.000,WPos:0.000,0.000,0.000>"
        self.sender.parseReceived(line, [], [])
        self.assertEqual(self.logged(), [(Sender.MSG_RECEIVE, line)])

    def test_unknown_line(self):
        self.sender.parseReceived("hello", [], [])
        self.assertEqual(self.logged(), [(Sender.MSG_RECEIVE, "hello")])


if __name__ == "__main__":
    unittest.main()
