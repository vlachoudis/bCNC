import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNCList import CNCListbox  # noqa: E402
from GCode import Block, GCode  # noqa: E402


class FakeList:
    """What copy() and paste() use of the listbox, without a display"""
    copy = CNCListbox.copy
    paste = CNCListbox.paste
    joinBlocks = CNCListbox.joinBlocks
    getCleanSelection = CNCListbox.getCleanSelection
    getSelectedBlocks = CNCListbox.getSelectedBlocks

    def __init__(self, blocks, *selected):
        self.gcode = GCode()
        self.gcode.blocks = blocks
        self._items = list(selected)
        self.clipboard = ""

    def curselection(self):
        return range(len(self._items))

    def clipboard_clear(self):
        self.clipboard = ""

    def clipboard_append(self, text):
        self.clipboard += text

    def selection_get(self, selection):
        return self.clipboard

    def yview(self):
        return (0.0, 1.0)

    def winfo_toplevel(self):
        return self

    def ignore(self, *args, **kwargs):
        pass

    selection_clear = fill = yview_moveto = select = event_generate = ignore
    selectBlocks = ignore

    def dump(self):
        return [(*b.dump()[:-1], list(b)) for b in self.gcode.blocks]


def block(name, *lines, enable=True, color=None):
    b = Block(name)
    b.extend(lines)
    b.enable, b.color = enable, color
    return b


class TestJoin(unittest.TestCase):
    def join(self, *selected):
        blocks = [block(name, f"g0 x{i}") for i, name in
                  enumerate(("Header", "a", "b", "Footer"))]
        lst = FakeList(blocks, *((bid, None) for bid in selected))
        lst.joinBlocks()
        return [b.name() for b in lst.gcode.blocks]

    def test_header_and_footer_left_out(self):
        self.assertEqual(self.join(0, 1, 2, 3), ["Header", "a", "Footer"])
        # a single block is left
        self.assertEqual(self.join(0, 1), ["Header", "a", "b", "Footer"])


class TestClipboard(unittest.TestCase):
    def paste(self, text, selected):
        """Paste into a one block program, and check undo"""
        target = FakeList([block("base", "G0 X0", "G1 X9")], selected)
        before = target.dump()
        target.clipboard = text
        target.paste()
        after = target.dump()
        target.gcode.undo()
        self.assertEqual(target.dump(), before)
        self.assertEqual(after[0][0], "base")
        return after

    def test_blocks(self):
        source = FakeList(
            [block("cut [cut:1]", "G1 X1 (hi)", color="red"),
             block("off", "G1 X[1+2] (note)", enable=False)],
            (0, None), (0, 0), (1, None))
        source.copy()
        self.assertTrue(source.clipboard.startswith("(Block-name: cut"))
        for selected in ((0, None), (0, 0)):
            after = self.paste(source.clipboard, selected)
            self.assertEqual(after[0][-1], ["G0 X0", "G1 X9"])
            self.assertEqual(after[1:], source.dump())

    def test_lines(self):
        source = FakeList([block("b", "G1 X5", "G1 X6", "G1 X7")],
                          (0, 0), (0, 1))
        source.copy()
        self.assertEqual(source.clipboard, "G1 X5\nG1 X6\n")
        after = self.paste(source.clipboard, (0, 0))
        self.assertEqual(after[0][-1], ["G0 X0", "G1 X5", "G1 X6", "G1 X9"])
        after = self.paste(source.clipboard, (0, None))
        self.assertEqual(after[1][-1], ["G1 X5", "G1 X6"])


if __name__ == "__main__":
    unittest.main()
