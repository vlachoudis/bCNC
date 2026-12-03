import contextlib
import importlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from discover import submodules  # noqa: E402


class TestSubmodules(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        package = os.path.join(self.dir.name, "zzpackage")
        os.mkdir(package)
        for name, text in (
            ("__init__", ""),
            ("bravo", "VALUE = 2\n"),
            ("alpha", "VALUE = 1\n"),
            ("_helper", "raise AssertionError('helpers are not listed')\n"),
            ("optional", "import no_such_optional_dependency\n"),
            ("broken", "undefined_name + 1\n"),
        ):
            with open(os.path.join(package, f"{name}.py"), "w") as f:
                f.write(text)
        sys.path.insert(0, self.dir.name)
        self.package = importlib.import_module("zzpackage")

    def tearDown(self):
        sys.path.remove(self.dir.name)
        for name in [m for m in sys.modules if m.startswith("zzpackage")]:
            del sys.modules[name]
        self.dir.cleanup()

    def test_loaded_in_order_failures_skipped(self):
        reported = []

        def onerror():
            reported.append(sys.exc_info()[0])

        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            found = dict(submodules(self.package, onerror))
        self.assertEqual(list(found), ["alpha", "bravo"])
        self.assertEqual(found["alpha"].VALUE, 1)
        # a missing optional dependency is printed, a bug is reported
        self.assertEqual(reported, [NameError])
        self.assertIn("no_such_optional_dependency", printed.getvalue())
        self.assertNotIn("undefined_name", printed.getvalue())

    def test_without_onerror_everything_is_printed(self):
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            found = [name for name, _module in submodules(self.package)]
        self.assertEqual(found, ["alpha", "bravo"])
        self.assertIn("undefined_name", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
