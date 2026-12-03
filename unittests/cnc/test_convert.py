"""bCNC --convert against the files in convert/expected.

The conversions run as a user would run them, in a bCNC process without a
display, with an empty user ini: only the defaults of bCNC/bCNC.ini apply.
No GUI part is loaded: no Tk window, no CAM page, so the selected tool,
stock and material play no part.
Numbers are compared to 1e-3, so a newer svgelements or shapely printing
the last digit differently does not fail. After a deliberate change of the
output, review the diff and regenerate the expected files with
    BCNC_UPDATE_EXPECTED=1 python -m unittest discover -s unittests/cnc
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402
import gerber  # noqa: E402

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "convert")
EXPECTED = os.path.join(HERE, "expected")
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
UPDATE = bool(os.environ.get("BCNC_UPDATE_EXPECTED"))
NUMBER = re.compile(r"-?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?")


class TestConvert(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.dir.name, "empty.ini")
        open(self.ini, "w").close()

    def tearDown(self):
        self.dir.cleanup()

    def bcnc(self, *args):
        env = dict(os.environ, LANGUAGE="en")
        env.pop("DISPLAY", None)  # converting needs no GUI
        return subprocess.run(
            [sys.executable, "-m", "bCNC", "-i", self.ini, "--convert", *args],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)

    def convert(self, output, *inputs):
        out = os.path.join(self.dir.name, output)
        run = self.bcnc(*(os.path.join(HERE, f) for f in inputs), out)
        self.assertEqual(run.returncode, 0, run.stderr)
        with open(out) as f:
            got = f.read()
        expected = os.path.join(EXPECTED, output)
        if UPDATE:
            with open(expected, "w") as f:
                f.write(got)
        with open(expected) as f:
            self.assertSame(got, f.read(), output)

    def assertSame(self, got, want, name):
        gotText, wantText = NUMBER.split(got), NUMBER.split(want)
        gotNums, wantNums = NUMBER.findall(got), NUMBER.findall(want)
        self.assertEqual(gotText, wantText, f"{name}: text differs")
        for i, (a, b) in enumerate(zip(gotNums, wantNums)):
            if abs(float(a) - float(b)) > 1e-3:
                line = got[:got.find(a, len("".join(gotText[:i + 1])))]
                self.fail(f"{name} line {line.count(chr(10)) + 1}: {a} != {b}")

    def test_dxf_import(self):
        self.convert("shapes.dxf.ngc", "shapes.dxf")

    def test_svg_import(self):
        self.convert("shapes.svg.ngc", "shapes.svg")

    @unittest.skipUnless(gerber.available(), "shapely is not installed")
    def test_gerber_copper(self):
        self.convert("board-F_Cu.gtl.ngc", "board-F_Cu.gtl")

    @unittest.skipUnless(gerber.available(), "shapely is not installed")
    def test_gerber_outline(self):
        self.convert("board-Edge_Cuts.gm1.ngc", "board-Edge_Cuts.gm1")

    def test_excellon_import(self):
        self.convert("board.drl.ngc", "board.drl")

    def test_exports(self):
        for ext in ("dxf", "svg", "txt"):
            with self.subTest(ext=ext):
                self.convert(f"arcs.ngc.{ext}", "arcs.ngc")

    def test_import_more(self):
        # the first file is opened, the others imported before its Footer
        self.convert("merged.ngc", "arcs.ngc", "shapes.dxf", "shapes.svg")

    def test_no_gui(self):
        out = os.path.join(self.dir.name, "out.ngc")
        code = (
            "import sys, tkinter\n"
            "import bCNC.__main__ as m\n"
            f"status = m.convert([{os.path.join(HERE, 'shapes.dxf')!r},"
            f" {out!r}])\n"
            "gui = {'bmain', 'ToolsPage', 'CNCRibbon', 'Ribbon', 'CNCCanvas',"
            " 'OpenGL', 'tkinter_gl'} & {n.split('.')[0] for n in sys.modules}\n"
            "print(status, sorted(gui), tkinter._default_root)\n")
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.stdout.splitlines()[-1], "0 [] None", run.stderr)

    def test_errors(self):
        out = os.path.join(self.dir.name, "out.ngc")
        for args, message in (
            (("missing.dxf", out), "No such file"),
            ((os.path.join(HERE, "shapes.dxf"), "out.probe"),
             "cannot be saved as"),
            ((os.path.join(HERE, "shapes.dxf"),), "Usage"),
        ):
            with self.subTest(args=args):
                run = self.bcnc(*args)
                self.assertEqual(run.returncode, 1)
                self.assertIn(message, run.stderr + run.stdout)
        self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
