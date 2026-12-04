import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401

from GCode import Block, GCode
from plugins.camProfile import apply_profile
from plugins.cut import apply_cut
from plugins.drill import apply_drill
from plugins.pocket import apply_pocket


def square(name, x, size=10.0):
    block = Block(name)
    block.extend([
        f"g0 x{x:g} y0",
        f"g1 x{x + size:g} y0",
        f"g1 x{x + size:g} y{size:g}",
        f"g1 x{x:g} y{size:g}",
        f"g1 x{x:g} y0",
    ])
    return block


def document(replace, *names):
    gcode = GCode()
    gcode.replaceOriginal = replace
    gcode.blocks = [square(name, 20 * i) for i, name in enumerate(names)]
    return gcode


def state(gcode):
    return [(b.name(), b.enable) for b in gcode.blocks]


class TestUndoState(unittest.TestCase):
    """Undo restores the enable state and the selection"""

    def test_profile_undo_restores_enable_and_selection(self):
        gcode = document(False, "A", "B", "C")
        selection = [(0, None), (2, None)]
        gcode.undoredo.getState = lambda: list(selection)
        before = state(gcode)

        blocks = [0, 2]
        with gcode.undoGroup("Profile"):
            apply_profile(gcode, blocks, 1.5, False, None, True, 3.0, 0.4)
        after = state(gcode)
        self.assertEqual(len(gcode.undoredo.undoList), 1)
        self.assertFalse(gcode.blocks[0].enable)

        selection = [(b, None) for b in blocks]  # the tool selects the result
        self.assertEqual(gcode.undo(), [(0, None), (2, None)])
        self.assertEqual(state(gcode), before)

        selection = [(0, None), (2, None)]
        self.assertEqual(gcode.redo(), [(b, None) for b in blocks])
        self.assertEqual(state(gcode), after)

    def test_undo_group_nested(self):
        gcode = document(False, "A")
        with gcode.undoGroup("outer"):
            with gcode.undoGroup("inner"):
                gcode.addUndo(gcode.setBlockEnableUndo(0, False))
            gcode.addUndo(gcode.setBlockExpandUndo(0, True))
        self.assertEqual(len(gcode.undoredo.undoList), 1)
        gcode.undo()
        self.assertTrue(gcode.blocks[0].enable)
        self.assertFalse(gcode.blocks[0].expand)

    def test_no_state_without_getter(self):
        gcode = document(False, "A")
        gcode.addUndo(gcode.setBlockEnableUndo(0, False))
        self.assertIsNone(gcode.undo())
        self.assertIsNone(gcode.redo())


class TestReplaceOriginal(unittest.TestCase):
    """Source blocks are disabled, or deleted with replaceOriginal"""

    def test_profile(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B", "C [island]", "D")
                before = state(gcode)
                blocks = [0, 2, 3]
                with gcode.undoGroup("Profile"):
                    apply_profile(
                        gcode, blocks, 1.5, False, None, True, 3.0, 0.4)
                after = state(gcode)
                names = [name for name, _ in after]
                self.assertEqual("A" not in names, replace)
                self.assertEqual("D" not in names, replace)
                # islands are always kept, the tools find them by the tag
                self.assertIn(("C [island]", False), after)
                self.assertIn(("B", True), after)
                # the returned indices point to the generated blocks
                for bid in blocks:
                    self.assertIn("out,", gcode.blocks[bid].name())
                self.assertEqual(len(gcode.undoredo.undoList), 1)
                gcode.undo()
                self.assertEqual(state(gcode), before)
                gcode.redo()
                self.assertEqual(state(gcode), after)

    def test_pocket(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B")
                blocks = [0, 1]
                apply_pocket(gcode, blocks, 3.0, 0.4)
                for bid in blocks:
                    self.assertIn("pocket", gcode.blocks[bid].name())
                for name, enable in state(gcode):
                    self.assertEqual(enable, "pocket" in name)
                self.assertEqual(len(gcode.blocks), 2 if replace else 4)
                gcode.undo()
                self.assertEqual(state(gcode), [("A", True), ("B", True)])

    def test_pocket_nested(self):
        # pocket of a profile: before it, the profile stays as it is
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B")
                blocks = [0, 1]
                apply_pocket(gcode, blocks, 3.0, 0.4, nested=True)
                self.assertEqual(blocks, [0, 2])
                self.assertEqual(
                    [name for name, enable in state(gcode)],
                    ["A [pocket,conventional,cw]", "A",
                     "B [pocket,conventional,cw]", "B"])
                self.assertTrue(all(e for name, e in state(gcode)))

    def test_replace_blocks(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B", "C")
                new = [Block("lin A"), Block("lin C")]
                newblocks = gcode.replaceBlocks(
                    [gcode.blocks[0], gcode.blocks[2]], new, "Linearized")
                self.assertEqual([gcode.blocks[i] for i in newblocks], new)
                self.assertEqual(len(gcode.blocks), 3 if replace else 5)
                self.assertEqual(len(gcode.undoredo.undoList), 1)
                gcode.undo()
                self.assertEqual(
                    state(gcode), [("A", True), ("B", True), ("C", True)])

    def test_cut(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B", "C")
                gcode.cnc["surface"], gcode.cnc["thickness"] = 0.0, 5.0
                before = state(gcode)
                sel = apply_cut(gcode, [0, 2], depth=-2.0, stepz=1.0)
                after = state(gcode)
                if replace:  # in place, the selection stays
                    self.assertIsNone(sel)
                    self.assertEqual(
                        after, [("A [cut:-2]", True), ("B", True),
                                ("C [cut:-2]", True)])
                else:  # each cut after its disabled source, selected
                    self.assertEqual(
                        after, [("A", False), ("A [cut:-2]", True),
                                ("B", True), ("C", False),
                                ("C [cut:-2]", True)])
                    self.assertEqual(sel, [(1, None), (4, None)])
                    # the source is kept untouched
                    self.assertEqual(gcode.blocks[0], square("A", 0))
                self.assertEqual(len(gcode.undoredo.undoList), 1)
                gcode.undo()
                self.assertEqual(state(gcode), before)
                self.assertEqual(gcode.blocks[0], square("A", 0))

    def test_drill(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                gcode = document(replace, "A", "B")
                gcode.cnc["surface"], gcode.cnc["thickness"] = 0.0, 5.0
                before = state(gcode)
                sel = apply_drill(gcode, [1], depth=-2.0)
                if replace:
                    self.assertIsNone(sel)
                    self.assertEqual(
                        state(gcode), [("A", True), ("B [drill:-2]", True)])
                else:
                    self.assertEqual(
                        state(gcode), [("A", True), ("B", False),
                                       ("B [drill:-2]", True)])
                    self.assertEqual(sel, [(2, None)])
                    self.assertEqual(gcode.blocks[1], square("B", 20))
                gcode.undo()
                self.assertEqual(state(gcode), before)
                self.assertEqual(gcode.blocks[1], square("B", 20))

    def test_insert_from_end_undo(self):
        # -1 inserts before the last block (the footer), undo removes them
        gcode = document(False, "A", "Footer")
        gcode.insBlocks(-1, [Block("X"), Block("Y")])
        self.assertEqual([b.name() for b in gcode.blocks],
                         ["A", "X", "Y", "Footer"])
        gcode.undo()
        self.assertEqual(state(gcode), [("A", True), ("Footer", True)])

    def test_end_block_pos(self):
        # at the end of the program, but before the footer ending it
        self.assertEqual(document(False).endBlockPos(), 0)
        self.assertEqual(document(False, "A", "B").endBlockPos(), 2)
        self.assertEqual(
            document(False, "Header", "A", "Footer").endBlockPos(), 2)

    def test_replace_nothing_generated(self):
        gcode = document(True, "A")
        self.assertEqual(gcode.replaceBlocks(gcode.blocks[:], []), [])
        self.assertEqual(state(gcode), [("A", True)])
        self.assertFalse(gcode.canUndo())


if __name__ == "__main__":
    unittest.main()
