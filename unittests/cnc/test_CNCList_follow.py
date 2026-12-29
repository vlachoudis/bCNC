import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from CNCList import CNCListbox  # noqa: E402
from GCode import Block, GCode  # noqa: E402


class FakeList:
    """What followDone() uses of the listbox: 10 rows visible, no display"""
    followDone = CNCListbox.followDone

    def __init__(self, *blocks):
        self.gcode = GCode()
        self._blockPos = []
        self.top = y = 0
        for lines, expand in blocks:
            block = Block("test")
            block.extend(["G1 X1"] * lines)
            block.expand = expand
            self.gcode.blocks.append(block)
            self._blockPos.append(y)
            y += 1 + lines * expand

    def bbox(self, y):
        return (0, 0, 1, 1) if self.top <= y < self.top + 10 else None

    def yview(self, y):
        self.top = y

    def markDone(self):
        pass

    def run(self, *done):
        """Progress of the run, the top row after each"""
        tops = []
        for pos in done:
            last, self.gcode.done = self.gcode.done, pos
            self.followDone(last)
            tops.append(self.top)
        return tops


class TestFollowDone(unittest.TestCase):
    def test_a_page_at_once(self):
        # line 8 is the row 9, the last one visible
        lst = FakeList((30, True))
        self.assertEqual(lst.run((0, 0), (0, 8), (0, 9), (0, 15)),
                         [0, 0, 10, 10])

    def test_not_if_scrolled_away(self):
        lst = FakeList((50, True))
        lst.run((0, 0))
        lst.top = 30
        self.assertEqual(lst.run((0, 1), (0, 2)), [30, 30])
        lst.top = 0  # back at the progress: follows again
        self.assertEqual(lst.run((0, 3), (0, 12)), [0, 13])

    def test_start_scrolls_to_the_progress(self):
        lst = FakeList((50, True))
        lst.top = 30
        self.assertEqual(lst.run((0, 0)), [1])

    def test_collapsed_and_filtered_blocks(self):
        lst = FakeList((20, True), (20, False), (20, False))
        self.assertEqual(lst.run((0, 19), (1, 5)), [20, 20])
        lst._blockPos[2] = None
        self.assertEqual(lst.run((2, 5)), [20])

    def test_lines_in_the_file(self):
        gcode = FakeList((3, True), (2, True)).gcode
        gcode.blockHeaders = False
        self.assertEqual(gcode.fileLines(), ([(1, 1), (4, 4)], 5))
        gcode.blockHeaders = True  # 3 lines each
        self.assertEqual(gcode.fileLines(), ([(1, 4), (7, 10)], 11))


if __name__ == "__main__":
    unittest.main()
