#!/usr/bin/env python3
"""Only the settings changed by the user are saved to the user ini"""

import configparser
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: E402

import Utils  # noqa: E402

# Other tests replace ToolsPage in sys.modules by a stub
_spec = importlib.util.spec_from_file_location(
    "realToolsPage", os.path.join(pathfix.PRGPATH, "ToolsPage.py"))
_toolsPage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_toolsPage)
_Base = _toolsPage._Base


def parser(text=""):
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(text)
    return config


class TestSavedConfiguration(unittest.TestCase):
    def saved(self, change=lambda: None, user=""):
        """The user ini saved after the default ini was updated"""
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
            saved = {name: dict(config[name]) for name in config.sections()}
            self.assertEqual(list(saved.pop("bCNC")), ["version"])
            return saved

    def test_untouched(self):
        self.assertEqual(self.saved(), {})

    def test_number_format(self):
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "feed", "25.0")), {})

    def test_changed(self):
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "feed", "26.0")),
            {"CNC": {"feed": "26.0"}})
        self.assertEqual(
            self.saved(lambda: Utils.setStr("CNC", "header", "")),
            {"CNC": {"header": ""}})

    def test_customized_before(self):
        self.assertEqual(
            self.saved(user="header = G17\nmine = 1"),
            {"CNC": {"header": "G17", "mine": "1"}})


class TestSavedTools(unittest.TestCase):
    """The defaults of the tools (plugins) are in their code"""
    PRESETS = "[Cut]\ncurrent = 0\nn = 1\nname.0 = default\nfeed.0 = 100\n"

    def run_tool(self, user, name, angle, change=lambda tool: None):
        """Start and exit with the default angle, (loaded values, user ini)"""
        config = parser(self.PRESETS)
        config.read_string(user)
        with mock.patch.multiple(
                Utils, config=config, defaults=parser(self.PRESETS)):
            tool = _Base({}, name)
            tool.variables = [("name", "db", "", "Name"),
                              ("angle", "float", angle, "Angle"),
                              ("feed", "mm", 0.0, "Feed"),
                              ("spring", "bool", False, "Spring")]
            tool.load()
            loaded = dict(tool.values)
            change(tool)
            tool.save()
            Utils.cleanConfiguration()
        ini = io.StringIO()
        config.write(ini)
        return loaded, ini.getvalue()

    def test_default_changed_by_update(self):
        for name, key in (("Cut", "angle.0"), ("Center", "angle")):
            # the old default was saved by the older versions
            for user in "", f"[{name}]\n{key} = 3.0\n":
                with self.subTest(name=name, user=user):
                    loaded, user = self.run_tool(user, name, 3.0)
                    self.assertEqual(loaded[key], 3.0)
                    self.assertNotIn("angle", user)
                    loaded, user = self.run_tool(user, name, 7.5)
                    self.assertEqual(loaded[key], 7.5)

    def test_changed_by_user(self):
        def change(tool):
            tool["angle"] = 5.0
            tool["spring"] = 0  # switched on and off

        for name, key in (("Cut", "angle.0"), ("Center", "angle")):
            with self.subTest(name=name):
                _, user = self.run_tool("", name, 3.0, change)
                self.assertNotIn("spring", user)
                loaded, user = self.run_tool(user, name, 7.5)
                self.assertEqual(loaded[key], 5.0)

    def test_preset_of_user(self):
        user = "[Cut]\nn = 2\nname.1 = oak\nangle.1 = 3.0\n"
        _, user = self.run_tool(user, "Cut", 3.0)
        loaded, user = self.run_tool(user, "Cut", 7.5)
        self.assertEqual((loaded["angle.0"], loaded["angle.1"]), (7.5, 3.0))

    def test_preset_renamed(self):
        def rename(tool):
            tool["name"] = "oak"

        _, user = self.run_tool("", "Cut", 3.0, rename)
        self.assertIn("angle.0 = 3.0", user)
        self.assertIn("feed.0 = 100.0", user)  # its default is in bCNC.ini


if __name__ == "__main__":
    unittest.main()
