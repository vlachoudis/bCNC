import io
import unittest

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bmath import Vector  # noqa: E402
from bpath import Path, Segment  # noqa: E402
from CNC import CNC, ERROR_HANDLING, SKIP  # noqa: E402
from GCode import Block, GCode  # noqa: E402


def polyline(name, *points):
    path = Path(name)
    for a, b in zip(points, points[1:]):
        path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
    return path


SQUARE = ((0, 0), (10, 0), (10, 10), (0, 10), (0, 0))


class TestBlock(unittest.TestCase):
    def test_write_and_read_back(self):
        # a disabled block is saved commented out, its header restores it
        block = Block("part")
        block.extend(["g0 x1 (start)", "g1 x[1+2]"])
        block.enable, block.expand, block.color = False, True, "red"
        f = io.StringIO()
        block.write(f)
        self.assertIn("(Block-X: g0 x1 [start])", f.getvalue())
        self.assertIn(r"(Block-X: g1 x\[1+2\])", f.getvalue())
        read = Block()
        for line in f.getvalue().splitlines():
            read.append(line)
        self.assertEqual(read.dump(), block.dump())

    def test_name_from_id_comment(self):
        block = Block()
        block.append("(Profile id: outline)")
        block.append("(End id: other)")
        self.assertEqual(block.name(), "outline")

    def test_copy_and_load(self):
        block = Block("part")
        block.append("g1 x1")
        block.startPath(1, 2, 3)
        block.endPath(4, 5, 6)
        block.color = "blue"
        copy = Block(block)
        self.assertEqual((copy.name(), copy.color, copy.ex, copy.sz),
                         ("part", "blue", 4, 3))
        self.assertEqual(copy, block)
        self.assertEqual(Block.load(block.dump()).dump(), block.dump())

    def test_margins(self):
        saved = dict(CNC.vars)
        try:
            gcode = GCode()
            for name, xyz, enable in (
                    ("a", [(0, 1, -1), (5, -2, 0)], True),
                    ("b", [(-3, 4, 2)], True),
                    ("off", [(-50, 50, 50)], False)):
                block = Block(name)
                block.enable = enable
                block.pathMargins(xyz[:1])
                block.pathMargins(xyz)  # accumulates
                gcode.blocks.append(block)
            self.assertEqual((gcode[0].xmin, gcode[0].ymax, gcode[0].zmin),
                             (0, 1, -1))
            gcode.calculateEnableMargins()
            self.assertEqual(
                [CNC.vars[k] for k in
                 ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")],
                [-3, 5, -2, 4, -1, 2])
        finally:
            CNC.vars.update(saved)


class TestFromPath(unittest.TestCase):
    def setUp(self):
        self.laser = CNC.lasercutter
        CNC.lasercutter = False

    def tearDown(self):
        CNC.lasercutter = self.laser

    def test_tab_up_and_down(self):
        path = polyline("tab", (0, 0), (10, 0), (20, 0), (30, 0))
        path[1]._inside = [-1.0]  # island: not deeper than -1
        block = GCode().fromPath(path, z=-3)
        i = block.index("(entered)")
        self.assertEqual(block[i + 1:], [
            "g1 x10 y0 z-3 f1000",
            "(tab up -1.0)", "g0 z-1", "g1 x20 y0 z-1 f1000",
            "(tab down -3.0)", "g1 z-3 f500", "g1 x30 y0 z-3 f1000",
            "(exiting)", "g0 z3"])

    def test_truncate_and_exit_point(self):
        path = polyline("t", (0, 0), (10, 0), (20, 0), (30, 0))
        block = GCode().fromPath(path, truncate=15, exitpoint=(1, 2),
                                 comments=False)
        self.assertEqual(block[3:], [
            "g1 x10 y0 z0 f1000", "g1 x20 y0 z0", "g1 x1 y2", "g0 z3"])


class TestGCodePaths(unittest.TestCase):
    def test_info(self):
        gcode = GCode()
        square = polyline("sq", *SQUARE)
        cw = polyline("cw", *reversed(SQUARE[:-1]))  # open
        for paths in ([square], [cw], [square, cw], []):
            block = Block("b")
            if paths:
                block.extend(gcode.fromPath(paths))
            gcode.blocks.append(block)
        # closed (or number of paths), direction (-1 CCW, 1 CW)
        self.assertEqual([gcode.info(i) for i in range(4)],
                         [(1, -1), (0, 1), (2, -1), (None, 1)])

    def test_import_path(self):
        gcode = GCode()
        gcode.blocks = [Block("a"), Block("b")]
        square = polyline("sq", *SQUARE)
        square.color = "red"
        line = polyline("line", (0, 0), (5, 5))

        new = []
        gcode.importPath(1, [square, line], new, enable=False)
        self.assertEqual(new, [1, 2])
        self.assertEqual([(b.name(), b.enable) for b in gcode.blocks],
                         [("a", True), ("sq", False), ("line", False),
                          ("b", True)])
        self.assertEqual(gcode[1], gcode.fromPath(square))

        gcode.importPath(None, [square, line], multiblock=False)
        self.assertEqual(gcode[-1].name(), "sq")
        self.assertEqual(gcode[-1], gcode.fromPath(square)
                         + gcode.fromPath(line))

        gcode.importPath(0, square)
        self.assertEqual((gcode[0].name(), gcode[0].color), ("sq", "red"))

    def test_extract_segments(self):
        gcode = GCode()
        gcode.blocks.append(Block("Header"))
        gcode.blocks[0].append("G0 X50")
        block = Block("cut")
        block.extend(["G0 X0 Y0 Z1", "G1 Z-1 F100", "G1 X10", "G1 Y5",
                      "G0 X20", "G2 X30 Y5 I5"])
        gcode.blocks.append(block)

        segments = gcode.extractSegments([0, 1], disable=True)
        self.assertEqual(len(segments), 1)  # not the header
        self.assertFalse(block.enable)
        first = segments[0]
        # plunge: excluded, its length counted in 3D
        self.assertEqual(first[1], [(0, 0, 1), (0, 0, -1), True, 2.0])
        self.assertEqual(first[2], [(0, 0, -1), (10, 0, -1), False, 10.0])
        self.assertEqual(first[3], [(10, 0, -1), (10, 5, -1), False, 5.0])
        self.assertTrue(first[4][2])  # rapid
        arc = first[5:]
        self.assertGreater(len(arc), 2)  # split in segments
        self.assertFalse(any(seg[2] for seg in arc))
        self.assertAlmostEqual(arc[-1][1][0], 30)
        self.assertAlmostEqual(sum(seg[3] for seg in arc), 15.7, places=1)

        rapids = gcode.extractSegments([1], exclude_rapid=False)[0]
        self.assertFalse(rapids[4][2])
        self.assertTrue(rapids[1][2])  # vertical: excluded anyway


class TestLoadLines(unittest.TestCase):
    def load(self, lines):
        gcode = GCode()
        gcode._blocksExist = False
        for line in lines:
            gcode._addLine(line)
        gcode._trim()  # like load()
        return gcode

    def test_blocks_split_at_rapids(self):
        gcode = self.load(["G21", "G0 X0 Y0", "G1 Z-1", "G1 X10", "G0 Z5",
                           "G0 X20", "G1 Z-1", "G0 Z5"])
        self.assertEqual([list(b) for b in gcode.blocks], [
            ["G21"], ["G0 X0 Y0", "G1 Z-1", "G1 X10", "G0 Z5"],
            ["G0 X20", "G1 Z-1", "G0 Z5"]])

    def test_named_blocks(self):
        gcode = self.load(["(Block-name: a)", "(Block-name: b)", "G0 X1",
                           "(Block-name: c)", "G0 Z5"])
        self.assertEqual([(b.name(), list(b)) for b in gcode.blocks],
                         [("b", ["G0 X1"]), ("c", ["G0 Z5"])])

    def test_legacy_tab_becomes_island_block(self):
        gcode = self.load(["(Block-name: part)", "(Block-tab: 5 5 2 2 -1)"])
        tab = gcode[-1]
        self.assertEqual(tab.name(), "legacy [tab,island,minz:-1.000000]")
        self.assertEqual(tab.color, "orange")
        self.assertEqual(tab[-2:], ["g3 x6 y5 i1 j0 z0 f1000",
                                    "g3 x4 y5 i-1 j0 z0"])  # around 5,5

    def test_legacy_tab_keeps_block_lines(self):
        gcode = self.load(["(Block-name: part)", "(Block-tab: 5 5 2 2 -1)",
                           "G0 X0 Y0", "G1 X10"])
        self.assertEqual([b.name() for b in gcode.blocks],
                         ["legacy [tab,island,minz:-1.000000]", "part"])
        self.assertEqual(gcode[1], ["G0 X0 Y0", "G1 X10"])
        self.assertFalse(gcode.canUndo())


class TestCompile(unittest.TestCase):
    def setUp(self):
        self.appendFeed = CNC.appendFeed
        self.gcode = GCode()
        self.gcode.cnc.startup = ""

    def tearDown(self):
        CNC.appendFeed = self.appendFeed
        ERROR_HANDLING.pop("G98", None)

    def compile(self, *blocks):
        for lines, enable in blocks:
            block = Block("b")
            block.extend(lines)
            block.enable = enable
            self.gcode.blocks.append(block)
        return [str(line) for line in self.gcode.compile()]

    def test_append_feed_and_skipped_words(self):
        CNC.appendFeed = True
        ERROR_HANDLING["G98"] = SKIP
        out = self.compile(
            (["G1 X1 F100", "G2 X3 I1", "G0 X0", "G98 G1 X5 F200"], True),
            (["G0 X99"], False))
        self.assertEqual(out, ["G1X1F100", "G2X3I1F100", "G0X0", "G1X5F200"])

    def test_nested_comment(self):
        out = self.compile((["G1 X1 (tool (3 mm) flat) Y2"], True))
        self.assertEqual(out, ["G1X1Y2"])


if __name__ == "__main__":
    unittest.main()
