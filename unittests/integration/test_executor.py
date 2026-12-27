"""The executor of Sender: submit() -> FIFO -> interpret() -> pump queue.

No serial thread: the lines fed to the pump stay in Sender.queue, the tests
play the controller (sio_wait cleared once Idle, positions)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Utils  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import Line  # noqa: E402
from Pendant import PENDANT_COMMANDS  # noqa: E402
from Sender import Sender  # noqa: E402

Utils.loadConfiguration(True)  # system bCNC.ini only, ignore ~/.config/bCNC


class FakeSerial:
    def __init__(self):
        self.written = []

    def write(self, data):
        self.written.append(data)

    def flush(self):
        pass


class TestSender(Sender):
    __test__ = False  # not a test case of pytest

    def __init__(self):
        super().__init__()
        self.serial = FakeSerial()
        self.refusals = []
        self.purges = 0
        self.entered = []  # queue of the pump seen by entry()
        R = self.registerCommand
        R("STOP", lambda a, args, o: a.stopRun())
        R("RUN", lambda a, args, o: a.run())
        R("HOME", lambda a, args, o: a.sendGCode("$H"))
        R("LOAD", lambda a, args, o: None, 2)
        CNC.vars["state"] = "Idle"
        CNC.vars["errline"] = CNC.vars["errcode"] = ""

    # GUI hooks used by Sender
    def disable(self):
        pass

    def enable(self):
        pass

    def refused(self, errors):
        self.refusals.extend(errors)

    def purgeController(self):  # without a controller to reset
        self.purges += 1
        self.runEnded()

    # a modal dialog runs the event loop: the executor ticks meanwhile
    def entry(self, prompt, type_):
        self.feed()
        self.entered.append(self.sent())
        return 5.0

    def run(self):
        self.submit(["G0 X1"], job=True)

    # the terminal
    def mdi(self, *lines):
        self.submit(list(lines), sandbox=True, python=True,
                    commands=self.commands)

    def sent(self):
        lines = []
        while not self.queue.empty():
            lines.append(self.queue.get_nowait().strip())
        return lines

    # the controller executed what was sent, now Idle
    def idle(self):
        self.sent()
        self.feed()  # %wait arms sio_wait
        self.sio_wait = False  # the plugin, once Idle
        self.feed()


class TestExecutor(unittest.TestCase):
    def setUp(self):
        self.s = TestSender()

    def test_python_after_the_motion(self):
        # #1304: the python of a macro runs when reached, after %wait the
        # position is the one after the move
        CNC.vars["wx"] = 0.0
        self.s.mdi("G0 X1", "%wait", "%_x = wx", "G0 Y[_x]")
        self.assertEqual(self.s.sent(), ["G0 X1"])
        self.s.feed()
        self.assertEqual(self.s.sent(), [])  # waits
        CNC.vars["wx"] = 1.0
        self.s.idle()
        self.assertEqual(self.s.sent(), ["G0 Y1.0"])

    def test_state_asks_the_controller(self):
        # %state: the query of the controller plugin goes before the next
        # line (the tool change remembers the feed and spindle). Marlin has
        # none: "$g" was an error there, which ended the program
        controller = CNC.vars["controller"]
        self.addCleanup(CNC.vars.__setitem__, "controller", controller)
        self.s.controllerSet("GRBL1")
        self.s.mdi("%state", "G0 X1")
        self.assertEqual(self.s.sent(), ["$G", "G0 X1"])
        self.s.controllerSet("MARLIN")
        self.s.mdi("%state", "G0 X2")
        self.assertEqual(self.s.sent(), ["G0 X2"])
        # a line of the job: its ok is counted in the progress (sent as a
        # program of its own, the highlighted line ran one ahead)
        self.s.controllerSet("GRBL1")
        self.s.submit(["G0 X1", "%state", "G0 X2"], job=True)
        self.assertEqual(self.s.sent(), ["G0 X1", "$G", "G0 X2"])
        self.assertEqual(len(self.s._paths), 3)

    def test_m6_waits_for_the_tool_change(self):
        # nothing after M6 reaches the controller before the tool change is
        # done (grblHAL Tool state #1602), lines of the user go meanwhile
        self.s.mdi("G0 X1", "T2 M06", "G0 X2", "M61 Q3", "G0 X3")
        self.assertEqual(self.s.sent(), ["G0 X1", "T2 M06"])
        self.s.feed()
        self.s._toolChange = True  # the plugin, in the Tool state
        self.s.mdi("$J=G91 X1 F100")
        self.assertEqual(self.s.sent(), ["$J=G91 X1 F100"])
        self.s._toolChange = False
        self.s.idle()
        self.assertEqual(self.s.sent(), ["G0 X2", "M61 Q3", "G0 X3"])

    def test_nested_comment_not_sent(self):
        # #2047: the rest of the comment was sent, error:1 aborted the job
        comment = "(---- Scale (x 0.15 : 1.0),(y 0.15 : 1.0) ---- )"
        self.s.submit([comment, "G0 Z3"], job=True)
        self.assertEqual(self.s.sent(), ["G0 Z3"])

    def test_dialog_does_not_feed_more(self):
        # entry() runs the event loop: no line after it fed meanwhile
        self.s.mdi("G0 X1", '%_a = entry("a")', "G0 X[_a]")
        self.assertEqual(self.s.entered, [["G0 X1"]])
        self.assertEqual(self.s.sent(), ["G0 X5.0"])

    def test_error_aborts_the_rest(self):
        self.s.mdi("G0 X1", "G0 X[#nope]", "G0 X2")
        self.s.feed()
        self.assertEqual(self.s.sent(), ["G0 X1"])
        self.assertTrue(self.s._stop)  # the pump drops what it has
        self.assertFalse(self.s.programs)
        self.assertEqual(CNC.vars["errline"], "G0 X[#nope]")
        self.assertIn("nope", CNC.vars["errcode"])

    def test_check_refuses_the_whole_program(self):
        self.s.submit(["G0 X1", "%_a = 1"])  # widget: no python
        self.s.mdi("G0 X1", "RUN")  # RUN only alone
        self.assertEqual(self.s.sent(), [])
        self.assertEqual(len(self.s.refusals), 2)

    def test_immediate_before_queued(self):
        self.s.mdi("G0 X1", "%wait", "G0 X2")
        self.s.submit(["!"])  # a realtime byte, at once
        self.assertEqual(self.s.serial.written[-1], b"!")
        self.s.mdi("STOP")
        self.assertEqual(self.s.purges, 1)
        self.assertFalse(self.s.programs)
        self.s.idle()
        self.assertEqual(self.s.sent(), [])

    def test_controller_commands_in_order(self):
        self.s.mdi("G0 X1")
        self.s.mdi("$SLP")
        self.assertEqual(self.s.sent(), ["G0 X1", "$SLP"])

    def test_unknown_command_refused_before_running(self):
        self.s.mdi("G0 X1", "FOOBAR 1")
        self.assertEqual(self.s.sent(), [])
        self.assertIn("unknown command", self.s.refusals[0])

    def test_console_command_of_the_controller(self):
        # Smoothie's own commands go to it as they are, not as a line
        self.s.controllerSet("SMOOTHIE")
        self.s.mdi("G0 X1", "version", "ls /sd")
        self.assertEqual(self.s.sent(), ["G0 X1"])
        self.assertEqual(self.s.serial.written, [b"version\n", b"ls /sd\n"])
        self.s.controllerSet("GRBL1")
        self.s.mdi("version")
        self.assertIn("unknown command", self.s.refusals[0])

    def test_commands_in_order(self):
        # the lines of a command come before the rest of the macro
        self.s.mdi("HOME", "G0 X1")
        self.assertEqual(self.s.sent(), ["$H", "G0 X1"])

    def test_no_nested_job(self):
        self.s.mdi("%%app.run()", "G0 X2")
        self.assertFalse(self.s.running)
        self.assertEqual(self.s.sent(), [])
        self.assertEqual(CNC.vars["errline"], "%%app.run()")

    def test_job(self):
        self.s.run()
        self.assertTrue(self.s.running)
        self.s.mdi("G0 X9")  # refused while running
        self.assertEqual(self.s.sent(), ["G0 X1"])
        self.s.idle()
        self.assertFalse(self.s.running)
        self.s.run()  # and again
        self.assertTrue(self.s.running)

    def test_stop_during_job(self):
        self.s.submit(["G0 X1", "%wait", "G0 X2"], job=True)
        self.s.mdi("STOP")
        self.assertFalse(self.s.running)
        self.s.idle()
        self.assertEqual(self.s.sent(), [])

    def test_variables_of_job_dropped(self):
        self.s.mdi("#dia=6")
        self.s.submit(["#r=[#dia/2]", "G0 X#r"], job=True)
        self.assertEqual(self.s.sent(), ["G0 X3.0"])
        self.s.idle()
        self.assertFalse(self.s.running)
        self.assertEqual(self.s.gcode.vars, {"_dia": 6})

    def test_pendant(self):
        for line in ("%_a = 1", "%%import os", "LOAD x"):
            self.s.submit([line], commands=PENDANT_COMMANDS)
        self.assertEqual(len(self.s.refusals), 3)
        self.s.submit(["HOME"], commands=PENDANT_COMMANDS)
        self.s.submit(["G0 X1", "$#"], commands=PENDANT_COMMANDS)
        self.assertEqual(self.s.sent(), ["$H", "G0 X1", "$#"])

    def test_pendant_run(self):
        self.s.submit(["RUN"], commands=PENDANT_COMMANDS)
        self.assertTrue(self.s.running)
        self.assertEqual(self.s.sent(), ["G0 X1"])

    def test_system_waits_for_the_command(self):
        marker = os.path.join(os.path.dirname(__file__), "system-test")
        self.addCleanup(lambda: os.path.exists(marker) and os.remove(marker))
        self.s.mdi(f'%%system("sleep 0.3; touch {marker}")', "G0 X1")
        self.assertEqual(self.s.sent(), [])
        for _i in range(50):
            self.s.feed()
            if os.path.exists(marker):
                break
            time.sleep(0.02)
        time.sleep(0.1)
        self.s.feed()
        self.assertEqual(self.s.sent(), ["G0 X1"])

    def test_system_failing_aborts(self):
        self.s.mdi('%%system("exit 3")', "G0 X1")
        for _i in range(50):
            self.s.feed()
            time.sleep(0.02)
        self.assertEqual(self.s.sent(), [])
        self.assertIn("3", CNC.vars["errcode"])

    def test_load_forgets_python_allowed(self):
        self.s.pythonAllowed = True
        filename = os.path.join(os.path.dirname(__file__), "..", "screenshot",
                                "sample.gcode")
        self.s.load(filename)
        self.assertFalse(self.s.pythonAllowed)

    # Single step mode (#1272)
    def step(self, *lines):
        self.s.singleStep = True
        self.s.submit([Line(line, (0, i)) for i, line in enumerate(lines)],
                      job=True)

    def test_single_step_waits_for_resume(self):
        self.step("G0 X1", "(comment)", "G0 X2", "G0 X3")
        self.assertEqual(self.s.sent(), ["G0 X1"])
        self.s.feed()
        self.assertFalse(self.s._stepWait)  # still moving
        self.s.idle()
        self.assertTrue(self.s._stepWait)
        self.assertEqual(self.s.sent(), [])
        self.s.pause()  # the button: next line, not a feed hold
        self.s.feed()
        self.assertFalse(self.s._pause)
        self.assertEqual(self.s.sent(), ["G0 X2"])
        # switched off: the rest runs
        self.s.idle()
        self.s.singleStep = False
        self.s.pause()
        self.s.feed()
        self.assertEqual(self.s.sent(), ["G0 X3"])
        self.s.idle()
        self.s.idle()  # the %wait at the end of the job
        self.assertFalse(self.s.running)

    def test_single_step_stop(self):
        self.step("G0 X1", "G0 X2")
        self.s.idle()
        self.assertTrue(self.s._stepWait)
        self.s.stopRun()
        self.assertFalse(self.s._stepWait)
        self.s.feed()
        self.assertEqual(self.s.sent(), [])

    def test_single_step_only_lines_of_the_file(self):
        # not a probe scan, a tool change or a macro
        self.s.singleStep = True
        self.s.submit(["G38.2 Z-1 F10", "G0 Z1"], job=True)
        self.assertEqual(self.s.sent(), ["G38.2 Z-1 F10", "G0 Z1"])

    def test_tool_change_has_no_job_variables(self):
        CNC.toolPolicy, policy = 3, CNC.toolPolicy
        self.addCleanup(setattr, CNC, "toolPolicy", policy)
        CNC.vars.setdefault("fastprbfeed", 0)
        CNC.vars.setdefault("prbfeed", 10)
        lines = CNC().toolChange(2)
        self.assertTrue(lines)
        self.assertFalse([x for x in lines if isinstance(x, str)
                          and ("_" in x or "%global" in x)])


if __name__ == "__main__":
    unittest.main()
