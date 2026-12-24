import os
import sys
import unittest
from collections import ChainMap

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from CNC import CNC
from GCode import GCode
from Interpreter import (  # noqa: E402
    WAIT, Refused, check, interpret, needsPython, safeCompile)


def scope(**session):
    return ChainMap({}, session, CNC.vars)


class TestSandbox(unittest.TestCase):
    def test_refused(self):
        for src in ('__import__("os")', "().__class__", 'getattr(x, "y")',
                    'open("f")', "[x for x in ()]", "lambda: 0", 'f"{wx}"',
                    "(_a := 1)", "global _a", "a = 1", "wx = 1", "_a[0]",
                    '"a" * 10**9', "import os", 'print("a" * 3)',
                    "sin(x=1)", "_a <<= 2", "__x = 1"):
            with self.subTest(src=src), self.assertRaises(SyntaxError):
                safeCompile(src, io=True)

    def test_entry_and_print_only_with_io(self):
        safeCompile('_d = entry("d")', io=True)
        with self.assertRaises(SyntaxError):
            safeCompile('_d = entry("d")')

    def test_pow_is_guarded(self):
        with self.assertRaises(OverflowError):
            interpret("#a=9**9**9", scope())

    def test_gcode(self):
        s = scope(_103=300.0, _104=5)
        self.assertEqual(interpret("G0 X10 Y20 (rapid)", s), "G0 X10 Y20")
        self.assertEqual(interpret("G1 X#104 F #103", s), "G1 X5 F300.0")
        self.assertEqual(interpret("G1 X-#104 ; depth", s), "G1 X-5")

    def test_allowed(self):
        s = scope()
        interpret("#a=1", s)
        self.assertEqual(s.maps[0], {"_a": 1})
        self.assertEqual(interpret("G0 X[acos(#a/2)*2]", s), "G0 X2.0944")
        self.assertEqual(interpret("G0 X#a Y-#a", s), "G0 X1 Y-1")
        interpret("#b=[#a+1]*2 (comment)", s)
        self.assertEqual(s["_b"], 4)

    def test_python_sandboxed(self):
        printed = []

        class App:
            MSG_RECEIVE = 2

            def entry(self, prompt, type_):
                return 12.5

            class log:
                put = printed.append

        s = scope()
        interpret("%_a, _b = wx, wy", s, App(), sandbox=True)
        interpret('%_d = entry("diameter") / 2', s, App(), sandbox=True)
        interpret("%print(_d)", s, App(), sandbox=True)
        self.assertEqual(s["_d"], 6.25)
        self.assertEqual(printed, [(2, "6.25")])
        self.assertNotIn("_a", CNC.vars)  # writes go to the first layer

    def test_state(self):
        class App:
            class mcontrol:
                stateQuery = staticmethod(lambda: "$G")

        self.assertEqual(interpret("%state", scope(), App()), "$G")
        self.assertIsNone(interpret("%state", None, App()))  # check only

    def test_flow_and_raw(self):
        self.assertIs(interpret("%wait", scope()), WAIT)
        self.assertIs(interpret("%%wait", scope()), WAIT)
        self.assertEqual(interpret("$H", scope()), "$H")
        self.assertIsNone(interpret("%", scope()))
        self.assertIsNone(interpret("(comment) ; more", scope()))

    def test_nested_comment(self):
        for line, sent in (
                ("(-- Scale (x 0.15 : 1.0),(y 0.15 : 1.0) -- )", None),
                ("G1 X1 (tool (3 mm) flat) Y2", "G1 X1  Y2"),
                ("(a) G1 X1 (b)", "G1 X1"),
                ("G1 X1 (not closed :( ) Y2", "G1 X1  Y2")):
            with self.subTest(line=line):
                self.assertEqual(interpret(line, scope()), sent)

    def test_not_allowed(self):
        for line in ("%_a=1", "%%import os", "!", "STOP", "RUN now"):
            with self.subTest(line=line), self.assertRaises(Refused):
                interpret(line, scope())

    def test_undefined_variable(self):
        with self.assertRaises(NameError):
            interpret("G0 X[#nope]", scope())

    def test_needs_python(self):
        self.assertEqual(needsPython(["%", "%_a=1", "  %%import os ",
                                      "%%wait", "%%msg hi", "%%", "G0"]),
                         ["%%import os"])

    def test_check(self):
        errors = check(["#a=1", "G0 X[#a]", "%import os", "%%x=1", "RUN",
                        "$H", "%_a=sin(1)"], sandbox=True)
        self.assertEqual([e.split(":")[0] for e in errors],
                         ["%import os", "%%x=1", "RUN"])


class TestPreview(unittest.TestCase):
    """Preview evaluates #x= and [expr] in the sandbox only (#2013)"""

    def preview(self, *lines):
        gcode = GCode()
        s = gcode.previewScope()
        return gcode, [gcode.previewLine(line, s) for line in lines]

    def test_executes_nothing(self):
        marker = os.path.join(os.path.dirname(__file__), "issue2013")
        lines = (f'%%open("{marker}", "w")',
                 f'%open("{marker}", "w")',
                 f'G0 X[len(open("{marker}", "w").name)]')
        for line in lines:
            try:
                self.preview(line)
            except SyntaxError:
                pass
        self.assertFalse(os.path.exists(marker))

    def test_parametric(self):
        gcode, cmds = self.preview("#dia=35", "G0 X[#dia/2] Y#dia",
                                   "%_x = 1", "HOME")
        self.assertEqual(cmds, [None, ["G0", "X17.5", "Y35"], None,
                                ["HOME"]])
        self.assertEqual(gcode.vars, {})  # the session is not changed

    def test_space_in_word(self):
        _gcode, cmds = self.preview("G1 X 1.4 Y-9", "G1 X [1+1] (a b) Y 2")
        self.assertEqual(cmds, [["G1", "X1.4", "Y-9"], ["G1", "X2", "Y2"]])


if __name__ == "__main__":
    unittest.main()
