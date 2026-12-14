import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from Sender import Sender  # noqa: E402
from controllers._GenericController import InternalLine  # noqa: E402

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

    def test_acked_lines_of_programs(self):
        # Progress of the job: the oks of the lines of the plugin (status,
        # M400...) are not lines of the program
        self.sender.controllerSet("MARLIN")
        sline = [InternalLine("M114\n", "status"), "G0 X1\n"]
        cline = [len(x) for x in sline]
        self.sender.parseReceived("ok", cline, sline)
        self.assertEqual(self.sender._acked, 0)
        self.sender.parseReceived("ok", cline, sline)
        self.assertEqual(self.sender._acked, 1)


# Sender.trackModes(): modal codes of the lines sent to the controller
class TestTrackModes(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        CNC.vars["G"] = "G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0".split()
        CNC.updateG()

    def test_program_modes_followed(self):
        # The WCS/units set by the program must survive the reset after a
        # stop, $G is not polled while running (#1208)
        self.sender.trackModes("g01 g55 g20 x1 y2 f100\n")
        self.sender.trackModes("G91.1 M3 S1000 ; comment G56\n")
        self.assertEqual(
            CNC.vars["G"],
            "G1 G55 G17 G20 G90 G94 M3 M9 T0 F0 S0 G91.1".split())
        self.assertEqual(CNC.vars["WCS"], "G55")
        self.assertEqual(CNC.vars["units"], "G20")
        self.assertTrue(self.sender._gUpdate)
        self.assertEqual(
            self.sender.mcontrol.restoreModes(), "G55 G17 G20 G90 G94")

    def test_jog_and_non_modal_ignored(self):
        before = list(CNC.vars["G"])
        self.sender.trackModes("$J=G91 X10 F1000\n")
        self.sender.trackModes("G10 L20 P1 X0\n")
        self.sender.trackModes("G53 G0 X0\n")
        self.assertEqual(CNC.vars["G"], before)
        self.assertFalse(self.sender._gUpdate)

if __name__ == "__main__":
    unittest.main()


# Sender.serialIO(): a reply split by the read timeout (#710)
class TestSerialIOSplitReply(unittest.TestCase):
    class FakeSerial:
        def __init__(self, chunks):
            self.chunks = list(chunks)
            self.written = []

        def inWaiting(self):
            return 0

        def readline(self):
            if self.chunks:
                return self.chunks.pop(0)
            time.sleep(0.01)  # the read timeout
            return b""

        def write(self, data):
            self.written.append(data)
            return len(data)

    def test_ok_split_in_two_reads(self):
        sender = Sender()
        sender.controllerSet("GRBL1")
        sender.serial = self.FakeSerial([b"o", b"k\r\n"])
        received = []
        sender.parseReceived = lambda line, c, s: (
            received.append(line), Sender.parseReceived(sender, line, c, s))
        sender.thread = True
        thread = threading.Thread(target=sender.serialIO)
        thread.start()
        time.sleep(0.2)
        sender.thread = None
        thread.join()
        self.assertEqual(received, ["ok"])


# Sender.serialIO(): the status polls get no reply at all (#710)
class TestSerialIONoReply(unittest.TestCase):
    def test_silent_controller_reported(self):
        sender = Sender()
        sender.controllerSet("GRBL1")
        sender.serial = TestSerialIOSplitReply.FakeSerial([])
        sender.thread = True
        thread = threading.Thread(target=sender.serialIO)
        with mock.patch("Sender.NO_REPLY", 0.1):
            thread.start()
            time.sleep(0.15)
            sender.thread = None
            thread.join()
        self.assertIn((Sender.MSG_ERROR, "Controller not responding"),
                      list(sender.log.queue))

    def test_status_box_until_a_reply(self):
        sender = Sender()
        sender.controllerSet("GRBL1")
        serial = sender.serial = TestSerialIOSplitReply.FakeSerial([])
        sender.thread = True
        thread = threading.Thread(target=sender.serialIO)
        with mock.patch("Sender.NO_REPLY", 0.1):
            thread.start()
            time.sleep(0.15)
            self.assertTrue(sender._noReply)
            self.assertTrue(sender._posUpdate)
            sender._posUpdate = False
            serial.chunks.append(b"<Idle|MPos:0.000,0.000,0.000>\r\n")
            time.sleep(0.05)
            sender.thread = None
            thread.join()
        self.assertFalse(sender._noReply)
        self.assertTrue(sender._posUpdate)


# Sender.overrideFeed(): feed override of the controllers without one
class TestSenderOverrideFeed(unittest.TestCase):
    def setUp(self):
        self.sender = Sender()
        self.saved = CNC.vars["_OvFeed"], CNC.vars["_OvChanged"]
        CNC.vars["_OvChanged"] = False

    def tearDown(self):
        CNC.vars["_OvFeed"], CNC.vars["_OvChanged"] = self.saved

    def send(self, *lines):
        return [self.sender.overrideFeed(line) for line in lines]

    def test_scales_each_feed(self):
        CNC.vars["_OvFeed"] = 50
        self.assertEqual(self.send("G1X1F1000", "G1X2F5", "G1 X3 F.5"),
                         ["G1X1F500", "G1X2F2.5", "G1 X3 F0.25"])

    def test_change_sets_modal_feed(self):
        self.send("G1X1F1000")
        CNC.vars["_OvFeed"], CNC.vars["_OvChanged"] = 150, True
        self.assertEqual(self.send("X2", "X3", "$H"),
                         ["F1500X2", "X3", "$H"])

    def test_probe_keeps_its_feed(self):
        # #466: the probe hit at the speed of the cut
        CNC.vars["_OvFeed"] = 200
        self.assertEqual(
            self.send("G1X1F1000", "G38.2Z-10F50", "G0Z5", "G38.2Z-10",
                      "G1X2"),
            ["G1X1F2000", "G38.2Z-10F50", "F100G0Z5", "F50G38.2Z-10",
             "F100G1X2"])
        # back to 100%: the modal F was the scaled one
        CNC.vars["_OvFeed"], CNC.vars["_OvChanged"] = 100, True
        self.assertEqual(self.send("G38.2Z-10", "G1X3"),
                         ["F50G38.2Z-10", "G1X3"])
