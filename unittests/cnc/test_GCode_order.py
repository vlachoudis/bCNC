import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from GCode import Block, GCode  # noqa: E402


def document(*ends):
    """GCode with a block per (sx, sy, ex, ey), named b0, b1, ..."""
    gcode = GCode()
    for k, (sx, sy, ex, ey) in enumerate(ends):
        block = Block(f"b{k}")
        block.extend([f"g0 x{sx} y{sy}", f"g1 x{ex} y{ey}"])
        block.startPath(sx, sy, 0.0)  # set by the canvas when drawn
        block.endPath(ex, ey, 0.0)
        gcode.blocks.append(block)
    return gcode


def names(gcode):
    return [block.name() for block in gcode.blocks]


# Edit > Optimize: nearest neighbour order of the blocks, the first one kept
class TestOptimize(unittest.TestCase):
    def test_nearest_neighbour_order(self):
        # b0 ends at 0,0; b3 starts nearest, ends at 50,0 near b1, ...
        gcode = document((0, 0, 0, 0), (51, 0, 100, 0),
                         (101, 0, 0, 0), (1, 0, 50, 0))
        gcode.optimize([0, 1, 2, 3])
        self.assertEqual(names(gcode), ["b0", "b3", "b1", "b2"])
        gcode.undo()
        self.assertEqual(names(gcode), ["b0", "b1", "b2", "b3"])

    def test_reverse_order(self):
        # a chain written backwards: b0 starts it, the rest is reversed
        gcode = document((0, 0, 10, 0), (30, 0, 40, 0),
                         (20, 0, 30, 0), (10, 0, 20, 0))
        gcode.optimize([0, 1, 2, 3])
        self.assertEqual(names(gcode), ["b0", "b3", "b2", "b1"])

    def test_only_selected_blocks_move(self):
        # the unselected b1 and b3 stay in place
        gcode = document((0, 0, 0, 0), (5, 5, 5, 5), (90, 0, 90, 0),
                         (5, 5, 5, 5), (1, 0, 1, 0))
        gcode.optimize([0, 2, 4])
        self.assertEqual(names(gcode), ["b0", "b1", "b4", "b3", "b2"])


# Edit > Move up/down of blocks and lines
class TestOrder(unittest.TestCase):
    def setUp(self):
        self.gcode = document((0, 0, 0, 0), (1, 1, 1, 1), (2, 2, 2, 2))

    def test_blocks_up_down(self):
        gcode = self.gcode
        sel = gcode.orderUp([(1, None), (2, None)])
        self.assertEqual(sel, [(0, None), (1, None)])
        self.assertEqual(names(gcode), ["b1", "b2", "b0"])
        sel = gcode.orderDown(sel)
        self.assertEqual(sel, [(1, None), (2, None)])
        self.assertEqual(names(gcode), ["b0", "b1", "b2"])
        gcode.undo()
        self.assertEqual(names(gcode), ["b1", "b2", "b0"])
        gcode.undo()
        self.assertEqual(names(gcode), ["b0", "b1", "b2"])

    def test_blocks_at_the_ends_stay(self):
        gcode = self.gcode
        items = [(0, None), (1, None)]
        self.assertEqual(gcode.orderUp(items), items)
        items = [(1, None), (2, None)]
        self.assertEqual(gcode.orderDown(items), items)
        self.assertEqual(names(gcode), ["b0", "b1", "b2"])
        self.assertFalse(gcode.canUndo())

    def test_lines_up_down(self):
        gcode = self.gcode
        gcode.blocks[0].extend(["g1 x7", "g1 x8"])
        sel = gcode.orderUp([(0, 2), (0, 3)])
        self.assertEqual(sel, [(0, 1), (0, 2)])
        self.assertEqual(gcode.blocks[0][1:], ["g1 x7", "g1 x8", "g1 x0 y0"])
        sel = gcode.orderDown([(0, 1)])
        self.assertEqual(sel, [(0, 2)])
        self.assertEqual(gcode.blocks[0][1:], ["g1 x8", "g1 x7", "g1 x0 y0"])
        gcode.undo()
        gcode.undo()
        self.assertEqual(gcode.blocks[0][1:], ["g1 x0 y0", "g1 x7", "g1 x8"])

    def test_iterate_expands_blocks(self):
        items = [(0, None), (2, 1)]
        self.assertEqual(list(self.gcode.iterate(items)),
                         [(0, 0), (0, 1), (2, 1)])


if __name__ == "__main__":
    unittest.main()
