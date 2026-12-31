#!/usr/bin/env python3
"""BCNC_UNATTENDED=1: no dialog waits for the user"""

import os
import subprocess
import sys
import unittest

UNITTESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

CODE = """
import pathfix, Updates, Utils
from tkinter import messagebox as m
print([m.showerror("Title", "Text"), m.askokcancel(), m.askyesno(),
       m.askquestion(type=m.YESNOCANCEL), Updates.need2Check(),
       Utils.ReportDialog.show()])
"""


class TestUnattended(unittest.TestCase):
    def test_dialogs(self):
        env = {**os.environ, "BCNC_UNATTENDED": "1"}
        env.pop("DISPLAY", None)  # a dialog would fail
        result = subprocess.run(
            [sys.executable, "-c", CODE], cwd=UNITTESTS, env=env,
            timeout=30, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1],
                         "['ok', False, False, 'no', False, None]")
        self.assertIn("DIALOG Title: Text [ok]", result.stderr)


if __name__ == "__main__":
    unittest.main()
