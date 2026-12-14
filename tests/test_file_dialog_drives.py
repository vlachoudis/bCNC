import builtins
import ntpath
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bCNC" / "lib"))
builtins._ = lambda value: value

import bFileDialog  # noqa: E402


class FakeDriveCombo:
    def __init__(self, dialog):
        self.dialog = dialog
        self.value = ""

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        # tkExtra.Combobox.set() invokes its command, which must not recurse.
        self.dialog.driveChange()


class FileDialogDriveTest(unittest.TestCase):
    def setUp(self):
        self.splitdrive = patch.object(
            bFileDialog.os.path, "splitdrive", side_effect=ntpath.splitdrive
        )
        self.sep = patch.object(bFileDialog.os, "sep", "\\")
        self.splitdrive.start()
        self.sep.start()

    def tearDown(self):
        self.sep.stop()
        self.splitdrive.stop()

    def dialog(self, drives=("C:\\", "D:\\")):
        dialog = bFileDialog.FileDialog.__new__(bFileDialog.FileDialog)
        dialog.drives = list(drives)
        dialog.changePath = Mock()
        dialog.fileList = Mock()
        if drives:
            dialog.driveCombo = FakeDriveCombo(dialog)
        return dialog

    def test_sync_updates_combo_without_reentering_change_path(self):
        dialog = self.dialog()

        dialog._syncDrive("D:\\3d-print\\model.gcode")

        self.assertEqual(dialog.driveCombo.value, "D:\\")
        dialog.changePath.assert_not_called()

    def test_user_selection_changes_to_drive_root_once(self):
        dialog = self.dialog()
        dialog.driveCombo.value = "D:\\"

        dialog.driveChange()

        dialog.fileList.focus_set.assert_called_once_with()
        dialog.changePath.assert_called_once_with("D:\\")

    def test_unc_path_syncs_to_share_root(self):
        dialog = self.dialog(("\\\\server\\share\\",))

        dialog._syncDrive("\\\\server\\share\\jobs\\model.gcode")

        self.assertEqual(dialog.driveCombo.value, "\\\\server\\share\\")
        dialog.changePath.assert_not_called()

    def test_dialog_without_drive_selector_is_a_noop(self):
        dialog = self.dialog(drives=())

        dialog._syncDrive("/home/user/model.gcode")
        dialog.driveChange()

        dialog.changePath.assert_not_called()


if __name__ == "__main__":
    unittest.main()
