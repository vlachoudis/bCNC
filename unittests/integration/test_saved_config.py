#!/usr/bin/env python3
"""Start and close bCNC: no default may get into the user ini, it would stay
there when the default changes. Add a missing default to bCNC.ini."""

import configparser
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../..")

# State of the window, not settings with a default
STATE = {"width", "height", "windowstate", "sash", "editorcolumn",
         "editorcolumn.width", "page", "version"}


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display")
class TestSavedConfig(unittest.TestCase):
    def test_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            # an existing configDir: the files of ~ are not moved in
            ini = os.path.join(folder, "bCNC", "bCNC.ini")
            os.mkdir(os.path.dirname(ini))
            result = subprocess.run(
                [sys.executable,
                 os.path.join(ROOT, "unittests/screenshot/screenshot.py"),
                 os.path.join(folder, "bCNC.png")],
                env={**os.environ, "APPDATA": folder, "PYTHONPATH": ROOT,
                     "SCREENSHOT_DELAY_MS": "0"},
                cwd=folder, timeout=100, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertTrue(os.path.exists(ini), result.stdout)
            config = configparser.ConfigParser(interpolation=None)
            config.read(ini)
        saved = [f"[{section}] {key} = {value}"
                 for section in config.sections()
                 for key, value in config.items(section)
                 if section != "bCNC" or key not in STATE]
        self.assertEqual(saved, [])


if __name__ == "__main__":
    unittest.main()
