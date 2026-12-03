import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import Updates  # noqa: E402
import Utils  # noqa: E402


class FakeDist:
    def __init__(self, site, files):
        self.site = site
        self.files = files

    def read_text(self, name):
        return self.files.get(name)

    def locate_file(self, path):
        return os.path.join(self.site, path)


# Updates.pipInstalled(): offer the pip upgrade only for PyPI installs (#1130)
class TestPipInstalled(unittest.TestCase):
    SITE = os.path.join(os.sep, "venv", "lib", "site-packages")

    def installed(self, files, prgpath=os.path.join(SITE, "bCNC")):
        dist = FakeDist(self.SITE, files)
        with mock.patch("importlib.metadata.distribution",
                        return_value=dist), \
                mock.patch.object(Utils, "prgpath", prgpath):
            return Updates.pipInstalled()

    def test_pypi(self):
        self.assertTrue(self.installed({"INSTALLER": "pip\n"}))

    def test_local_or_git_install(self):
        self.assertFalse(self.installed(
            {"INSTALLER": "pip", "direct_url.json": '{"url": "file:///src"}'}))

    def test_other_installer(self):
        self.assertFalse(self.installed({"INSTALLER": "uv"}))
        self.assertFalse(self.installed({}))

    def test_running_from_checkout(self):
        self.assertFalse(self.installed(
            {"INSTALLER": "pip"}, prgpath=os.path.join(os.sep, "src", "bCNC")))

    def test_not_installed(self):
        with mock.patch("importlib.metadata.distribution",
                        side_effect=Updates.importlib.metadata
                        .PackageNotFoundError):
            self.assertFalse(Updates.pipInstalled())

    def test_this_checkout(self):
        # The tests run from the git checkout, never offer pip here
        self.assertFalse(Updates.pipInstalled())


if __name__ == "__main__":
    unittest.main()
