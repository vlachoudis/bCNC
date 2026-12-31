#!/usr/bin/env python3
"""Only the settings changed by the user are saved to the user ini"""

import configparser
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../bCNC")
sys.path[:0] = [ROOT, os.path.join(ROOT, "lib")]

import Utils  # noqa: E402


class TestSavedConfiguration(unittest.TestCase):
    def saved(self, change=lambda: None, user=""):
        """The [CNC] section saved after the default ini was updated"""
        def parser():
            return configparser.ConfigParser(interpolation=None)

        with tempfile.TemporaryDirectory() as folder:
            system = os.path.join(folder, "system.ini")
            ini = os.path.join(folder, "user.ini")
            for name, text in (
                    (system, "units = 0\nfeed = 25\nheader = G90"),
                    (ini, user)):
                with open(name, "w") as f:
                    f.write(f"[bCNC]\n[CNC]\n{text}\n")
            with mock.patch.multiple(
                    Utils, config=parser(), defaults=parser(),
                    configDir=folder, iniSystem=system, iniUser=ini,
                    language="", delIcons=mock.DEFAULT):
                Utils.loadConfiguration()
                change()
                # bCNC gets updated while it is running
                with open(system, "w") as f:
                    f.write("[bCNC]\n[CNC]\nunits = 1\nfeed = 30\nheader = G91\n")
                Utils.saveConfiguration()
            config = parser()
            config.read(ini)
            return dict(config["CNC"])

    def test_untouched(self):
        self.assertEqual(self.saved(), {})

    def test_number_format(self):
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "feed", "25.0")), {})

    def test_changed(self):
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "feed", "26.0")),
            {"feed": "26.0"})
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "header", "")),
            {"header": ""})

    def test_customized_before(self):
        self.assertEqual(
            self.saved(user="header = G17\nmine = 1"),
            {"header": "G17", "mine": "1"})


if __name__ == "__main__":
    unittest.main()
