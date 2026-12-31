import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

from bmath import Vector
from bpath import Path, Segment
from GCode import GCode, Block


class TestBlockOperations(unittest.TestCase):
    def test_operation_name_adds_bracket(self):
        self.assertEqual(
            Block.operationName("contour", "pocket"),
            "contour [pocket]",
        )

    def test_operation_name_appends(self):
        self.assertEqual(
            Block.operationName("contour [out]", "pocket"),
            "contour [out,pocket]",
        )

    def test_operation_name_repeated(self):
        for name, operation, remove, expected in (
                ("part [closed]", "closed", None, "part [closed]"),
                ("part [cut:-2]", "cut:-3", None, "part [cut:-3]"),
                ("part [in,conventional,cw]", "in,climb,ccw",
                 ["conventional", "cw"], "part [in,climb,ccw]"),
                ("part [island]", "", ["island"], "part"),
                ("part [cut,island]", "", ["island"], "part [cut]")):
            with self.subTest(name=name, operation=operation):
                self.assertEqual(
                    Block.operationName(name, operation, remove), expected)

    def test_add_paths_named_by_source(self):
        gcode = GCode()
        gcode.blocks = [Block("my path [cut:-2,flat]")]
        path = Path("other")
        path.append(Segment(Segment.LINE, Vector(0, 0), Vector(5, 0)))
        _undo, bids = gcode.addPathsUndo([(0, [path])], "pocket,cw")
        self.assertEqual([gcode.blocks[bid].name() for bid in bids],
                         ["my path [flat,pocket,cw]"])

    def test_operation_test_and_get(self):
        block = Block("part [pocket,out:2]")
        self.assertTrue(block.operationTest("pocket"))
        self.assertTrue(block.operationTest("out"))
        self.assertFalse(block.operationTest("in"))
        self.assertEqual(block.operationGet("out"), "2")
        self.assertIsNone(block.operationGet("in"))

    def test_operation_side(self):
        self.assertEqual(Block("x [pocket]").operationSide(), -1)
        self.assertEqual(Block("x [in]").operationSide(), -1)
        self.assertEqual(Block("x [out]").operationSide(), 1)
        self.assertEqual(Block("x [in,out]").operationSide(), 0)
        self.assertEqual(Block("plain").operationSide(), 0)
