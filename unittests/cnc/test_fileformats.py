import io
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import fileformats  # noqa: E402
from bmath import Vector  # noqa: E402
from bpath import Path, Segment  # noqa: E402
from bstl import ASCII_STL_Writer, Binary_STL_Writer  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import GCode  # noqa: E402
from fileformats.dxf import groupHoles  # noqa: E402


def formatOf(fmt):
    return type(fmt).__name__[:-len("Format")]


# The open/save dispatch bCNC had before the fileformats package
class TestDispatch(unittest.TestCase):
    def test_load(self):
        expected = {
            "a.ngc": "GCode", "a.NC": "GCode", "a.tap": "GCode",
            "a.gcode": "GCode", "a.cnc": "GCode", "a.unknown": "GCode",
            "noext": "GCode", "a.txt": "Clean",
            "a.bgcode": "Bgcode",
            "a.dxf": "Dxf", "a.DXF": "Dxf", "a.svg": "Svg",
            "a.gtl": "Gerber", "a.gbr": "Gerber", "a.gm1": "Gerber",
            "a.probe": "Probe", "a.orient": "Orient",
            "a.stl": "Stl", "a.ply": "Stl",
            "a.drl": "Excellon", "a.xln": "Excellon",
        }
        for name, module in expected.items():
            with self.subTest(name=name):
                self.assertEqual(formatOf(fileformats.find(name)), module)

    def test_save(self):
        expected = {
            "a.ngc": "GCode", "a.unknown": "GCode", "a.txt": "Clean",
            "a.bgcode": "Bgcode",
            "a.dxf": "Dxf", "a.svg": "Svg", "a.probe": "Probe",
            "a.xyz": "Probe", "a.orient": "Orient", "a.stl": "Stl",
            # cannot be saved, written as G-code as before
            "a.gtl": "GCode", "a.ply": "GCode", "a.drl": "GCode",
        }
        for name, module in expected.items():
            with self.subTest(name=name):
                self.assertEqual(formatOf(fileformats.find(name, "save")), module)

    def test_native(self):
        self.assertTrue(fileformats.find("a.ngc").native)
        self.assertFalse(fileformats.find("a.dxf").native)

    def test_filetypes(self):
        def patterns(mode):
            rows = fileformats.filetypes(mode)
            self.assertEqual(rows[-1][1], "*")
            return set(rows[0][1])

        load, save, imp = (patterns(m) for m in ("load", "save", "import"))
        self.assertTrue({"*.ngc", "*.bgcode", "*.dxf", "*.svg", "*.gtl",
                         "*.probe", "*.orient", "*.stl"} <= load)
        self.assertNotIn("*.xyz", load)
        self.assertTrue({"*.ngc", "*.txt", "*.bgcode", "*.dxf", "*.svg",
                         "*.probe", "*.xyz", "*.orient", "*.stl"} <= save)
        self.assertNotIn("*.gtl", save)
        self.assertTrue({"*.ngc", "*.bgcode", "*.dxf", "*.svg", "*.gtl",
                         "*.drl"} <= imp)
        self.assertFalse({"*.probe", "*.orient", "*.stl"} & imp)

    def test_every_module_registers(self):
        pkg = os.path.dirname(fileformats.__file__)
        modules = {f[:-3] for f in os.listdir(pkg)
                   if f.endswith(".py") and not f.startswith("_")}
        self.assertEqual({type(f).__module__.split(".")[-1]
                          for f in fileformats.formats()}, modules)


class TestDiscovery(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = list(fileformats.__path__)
        self.formats = list(fileformats.formats())

    def tearDown(self):
        fileformats.__path__[:] = self.path
        fileformats._formats[:] = self.formats
        sys.modules.pop("fileformats.zzdropin", None)
        shutil.rmtree(self.dir)

    def test_dropped_in_module(self):
        with open(os.path.join(self.dir, "zzdropin.py"), "w") as f:
            f.write(
                "from fileformats import FileFormat\n"
                "class Zz(FileFormat):\n"
                "    name = 'ZZ'\n"
                "    extensions = ('.zz',)\n"
                "    def load(self, gcode, filename):\n"
                "        gcode.addBlockFromString('zz', 'g0 x1')\n"
            )
        with open(os.path.join(self.dir, "_private.py"), "w") as f:
            f.write("raise AssertionError('must not be imported')\n")
        with open(os.path.join(self.dir, "broken.py"), "w") as f:
            f.write("import no_such_module_anywhere\n")
        fileformats.__path__.append(self.dir)
        fileformats._formats.clear()
        with open(os.devnull, "w") as null:
            stderr, sys.stderr = sys.stderr, null
            try:
                fmt = fileformats.find("a.zz")
            finally:
                sys.stderr = stderr
        self.assertEqual(fmt.name, "ZZ")
        self.assertIn(("ZZ", ("*.zz",)), fileformats.filetypes("import"))
        self.assertNotIn("ZZ", [n for n, p in fileformats.filetypes("save")])


class TestFormats(unittest.TestCase):
    def setUp(self):
        self.saved = CNC.inch
        CNC.inch = False
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        CNC.inch = self.saved
        self.dir.cleanup()

    def file(self, name):
        return os.path.join(self.dir.name, name)

    def square(self):
        path = Path("square")
        pts = [(0, 0), (40, 0), (40, 20), (0, 20), (0, 0)]
        for a, b in zip(pts, pts[1:]):
            path.append(Segment(Segment.LINE, Vector(*a), Vector(*b)))
        gcode = GCode()
        gcode.importPath(None, path)
        return gcode

    def roundtrip(self, ext):
        gcode = self.square()
        filename = self.file("square" + ext)
        fmt = fileformats.find(filename, "save")
        self.assertTrue(fmt.save(gcode, filename))
        back = GCode()
        back.header, back.footer = "G21", "M2"
        fileformats.find(filename).load(back, filename)
        names = [b.name() for b in back.blocks]
        self.assertEqual(names[0], "Header")
        self.assertEqual(names[-1], "Footer")
        return back

    def bbox(self, gcode):
        boxes = [p.bbox() for i in range(len(gcode.blocks))
                 for p in gcode.toPath(i)]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    def assertBox(self, box, expected):
        for got, want in zip(box, expected):
            self.assertAlmostEqual(got, want, places=3)

    def test_dxf_roundtrip(self):
        back = self.roundtrip(".dxf")
        self.assertBox(self.bbox(back), (0, 0, 40, 20))
        self.assertEqual(back.filename, "")

    def importShapes(self, *shapes):
        """Squares (layer, x, y, size) through a DXF file. The (layer,
        widths of the squares) of the blocks"""
        gcode = GCode()
        for layer, x, y, size in shapes:
            path = Path(layer)
            corners = [Vector(x + i * size, y + j * size) for i, j in
                       ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))]
            path.extend(Segment(Segment.LINE, a, b)
                        for a, b in zip(corners, corners[1:]))
            gcode.importPath(None, path)
        filename = self.file("shapes.dxf")
        fileformats.find(filename, "save").save(gcode, filename)
        gcode = GCode()
        fileformats.find(filename).load(gcode, filename)
        self.gcode = gcode
        return [(block.name(), [round(p.bbox()[2] - p.bbox()[0])
                                for p in gcode.toPath(bid)])
                for bid, block in enumerate(gcode.blocks)
                if block.name() not in ("Header", "Footer")]

    def test_dxf_holes_with_outline(self):
        # holes first, the shape in a hole (10) is an outline with a hole (4),
        # cut before the part around it gets loose
        self.assertEqual(
            self.importShapes(("a", 0, 0, 50), ("a", 5, 5, 20),
                              ("a", 10, 10, 10), ("a", 12, 12, 4),
                              ("a", 40, 40, 6), ("a", 60, 0, 30)),
            [("a", [4, 10]), ("a", [20, 6, 50]), ("a", [30])])
        # Split takes them apart
        self.gcode.splitBlocksUndo(range(len(self.gcode.blocks)))
        self.assertEqual([len(self.gcode.toPath(bid)) for bid, block
                          in enumerate(self.gcode.blocks) if block], [1] * 6)

    def test_dxf_holes_of_other_layer(self):
        self.assertEqual(
            self.importShapes(("a", 0, 0, 50), ("b", 5, 5, 20)),
            [("a", [50]), ("b", [20])])

    def test_dxf_no_holes(self):
        # crossing the outline, crossing each other
        for shapes in ((("a", 40, 10, 20),),
                       (("a", 10, 10, 10), ("a", 15, 12, 9))):
            with self.subTest(shapes=shapes):
                blocks = self.importShapes(("a", 0, 0, 50), *shapes)
                self.assertEqual([len(widths) for _name, widths in blocks],
                                 [1] * (1 + len(shapes)))

    def test_dxf_hole_drawn_twice(self):
        # from other starts: isPathInside() doesn't find them crossing
        def circle(r, start):
            A, B = (Vector(k * r * math.cos(start), k * r * math.sin(start))
                    for k in (1, -1))
            path = Path("a")
            path.extend(Segment(Segment.CW, a, b, Vector(0, 0))
                        for a, b in ((A, B), (B, A)))
            return path

        outline = circle(50, 0)
        hole, again = circle(5, 0), circle(5, 1)
        self.assertEqual(groupHoles([outline, hole]), [[hole, outline]])
        self.assertEqual(groupHoles([outline, hole, again]),
                         [[hole], [again], [outline]])
        # an open line in the part before its outline
        line = Path("a")
        line.append(Segment(Segment.LINE, Vector(-9, 20), Vector(9, 20)))
        self.assertEqual(groupHoles([outline, line, hole]),
                         [[line], [hole, outline]])

    def test_svg_roundtrip(self):
        # the size, the position is relative to the viewBox
        xmin, ymin, xmax, ymax = self.bbox(self.roundtrip(".svg"))
        self.assertAlmostEqual(xmax - xmin, 40, places=3)
        self.assertAlmostEqual(ymax - ymin, 20, places=3)

    def test_svg_block_name_with_consecutive_hyphens(self):
        name = "part--A---profile"
        gcode = GCode()
        gcode.addBlockFromString(name, "g0 x0 y0\ng1 x40 y20")
        filename = self.file("hyphens.svg")
        self.assertTrue(fileformats.find(filename, "save").save(
            gcode, filename))
        self.assertEqual(gcode.blocks[0].name(), name)
        back = GCode()
        fileformats.find(filename).load(back, filename)
        xmin, ymin, xmax, ymax = self.bbox(back)
        self.assertAlmostEqual(xmax - xmin, 40, places=3)
        self.assertAlmostEqual(ymax - ymin, 20, places=3)

    def test_svg_roundtrip_arcs(self):
        # 270 degrees clockwise around the origin and a full circle,
        # after a Header with no motion (it was exported as a lone "Z",
        # which the import choked on)
        gcode = GCode()
        gcode.addBlockFromString("Header", "G21")
        gcode.addBlockFromString(
            "arcs", "g0 x10 y0\ng1 z-1\ng2 x0 y10 i-10 j0\n"
                    "g0 x30 y0\ng3 x30 y0 i-5 j0")
        filename = self.file("arcs.svg")
        self.assertTrue(fileformats.find(filename, "save").save(
            gcode, filename))
        with open(filename) as f:
            text = f.read()
        self.assertNotIn('d="\n\tZ\n', text)
        back = GCode()
        fileformats.find(filename).load(back, filename)
        xmin, ymin, xmax, ymax = self.bbox(back)
        self.assertAlmostEqual(xmax - xmin, 40, places=3)
        self.assertAlmostEqual(ymax - ymin, 20, places=3)

    def test_svg_large_arc(self):
        # a 270 degree arc, R would make it the short 90 degree one
        filename = self.file("large.svg")
        with open(filename, "w") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg">'
                    '<path d="M10 0 A 10 10 0 1 1 0 -10"/></svg>')
        gcode = GCode()
        fileformats.find(filename).load(gcode, filename)
        k = 25.4 / 96  # mm per px
        self.assertBox(self.bbox(gcode), (-10 * k, -10 * k, 10 * k, 10 * k))

    def test_svg_enter_exit(self):
        # every subpath is entered and exited, like in the other imports
        filename = self.file("two.svg")
        with open(filename, "w") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg">'
                    '<path d="M0 0 H96 M0 96 H96"/><path d="M5 5"/></svg>')
        gcode = GCode()
        fileformats.find(filename).load(gcode, filename)
        self.assertEqual(len(gcode.blocks), 1)  # nothing to cut in the other
        for i, y in enumerate(("0", "-25.4")):
            # a cut-here mark between them, for Split
            path = gcode.blocks[0][i * 8:i * 8 + 7]
            self.assertEqual(path[:4],
                             ["g0 z3", f"g0 x0 y{y}", "g0 z0", "(entered)"])
            self.assertTrue(path[4].startswith(f"g1 x25.4 y{y} z0 f"))
            self.assertEqual(path[5:], ["(exiting)", "g0 z3"])

    def test_import_keeps_existing_blocks(self):
        filename = self.file("square.dxf")
        fileformats.find(filename, "save").save(self.square(), filename)
        gcode = self.square()
        gcode.header, gcode.footer = "G21", "M2"
        count = len(gcode.blocks)
        fileformats.find(filename).load(gcode, filename)
        names = [b.name() for b in gcode.blocks]
        self.assertGreater(len(names), count)
        self.assertNotIn("Header", names)

    def test_dxf_missing_file(self):
        with self.assertRaises(OSError):
            fileformats.find("missing.dxf").load(
                GCode(), self.file("missing.dxf"))

    def test_txt(self):
        gcode = self.square()
        gcode.blocks[0].enable = False
        gcode.addBlockFromString("on", "(comment)\ng1 x1 y2")
        filename = self.file("clean.txt")
        self.assertTrue(fileformats.find(filename, "save").save(gcode, filename))
        with open(filename) as f:
            self.assertEqual(f.read(), "G1 X1 Y2\n")

    def test_ngc(self):
        gcode = self.square()
        filename = self.file("square.ngc")
        self.assertTrue(fileformats.find(filename, "save").save(gcode, filename))
        back = GCode()
        fileformats.find(filename).load(back, filename)
        self.assertEqual(back.filename, filename)
        self.assertEqual([list(b) for b in back.blocks],
                         [list(b) for b in gcode.blocks])

    # Windows with a Russian locale: text files are cp1251 unless told otherwise
    def russianWindows(self):
        def ansiOpen(file, mode="r", *args, **kwargs):
            if "b" not in mode and kwargs.get("encoding") in (None, "locale"):
                kwargs["encoding"] = "cp1251"
            return systemOpen(file, mode, *args, **kwargs)

        systemOpen = open
        return mock.patch("builtins.open", ansiOpen)

    def test_ngc_encoding(self):
        text = "(\u0414\u0435\u0442\u0430\u043b\u044c)\nG21\n"
        for encoding in ("utf-8", "utf-8-sig", "cp1251"):
            with self.subTest(encoding):
                filename = self.file(encoding + ".nc")
                with open(filename, "w", encoding=encoding) as f:
                    f.write(text)
                gcode = GCode()
                with self.russianWindows():
                    fileformats.find(filename).load(gcode, filename)
                lines = [line for block in gcode.blocks for line in block]
                self.assertEqual(lines, text.splitlines())

    def test_save_utf8(self):
        name = "\u90e8\u54c1"  # not in cp1251
        gcode = self.square()
        gcode.addBlockFromString(name, f"G0 X1 Y1 ({name})\nG1 X2 Y2")
        for ext in (".ngc", ".txt", ".svg"):
            with self.subTest(ext):
                filename = self.file("square" + ext)
                with self.russianWindows():
                    fmt = fileformats.find(filename, "save")
                    self.assertTrue(fmt.save(gcode, filename))
                with open(filename, encoding="utf-8") as f:
                    self.assertIn(name, f.read())

    def test_ngc_no_newline_at_end(self):
        filename = self.file("end.nc")
        with open(filename, "w") as f:
            f.write("G21\nM30")  # without its last character M30 is M3
        gcode = GCode()
        fileformats.find(filename).load(gcode, filename)
        self.assertEqual([list(b) for b in gcode.blocks], [["G21", "M30"]])

    def test_bgcode_roundtrip(self):
        gcode = self.square()
        filename = self.file("square.bgcode")
        self.assertTrue(fileformats.find(filename, "save").save(gcode, filename))
        with open(filename, "rb") as f:
            data = f.read()
        self.assertEqual(data[:4], b"GCDE")
        self.assertNotIn(b"G1 X", data)  # MeatPack+Heatshrink, not plain text
        back = GCode()
        fileformats.find(filename).load(back, filename)
        self.assertEqual(back.filename, "")
        # MeatPack no-spaces drops gaps; commands stay equivalent.
        def norm(blocks):
            return [[re.sub(r"\s+", "", ln) for ln in b] for b in blocks]
        self.assertEqual(norm(back.blocks), norm(gcode.blocks))

    def test_bgcode_keeps_paren_comments(self):
        from fileformats import bgcode as bg
        text = "(Block-name: My block)\nG0 X1 Y2 (move here)\n; semi comment\n"
        self.assertEqual(bg.decode_bgcode(bg.encode_bgcode(text)), text)

    def test_bgcode_producer_metadata(self):
        # Prusa viewer ignores ;WIDTH: unless Producer starts with PrusaSlicer.
        # libbgcode parses INI as split on '=' with no trimming, so no spaces.
        from fileformats import bgcode as bg
        data = bg.encode_bgcode(
            "; generated by PrusaSlicer 2.6.1 on 2023-10-02\nG1 X10 E1\n")
        self.assertIn(b"Producer=PrusaSlicer 2.6.1", data)
        self.assertNotIn(b"Producer = ", data)
        data = bg.encode_bgcode("G1 X10 E1\n")
        self.assertIn(b"Producer=PrusaSlicer (bCNC)", data)

    def test_stl_degenerate_facet(self):
        flat = [(0, 0, 0), (1, 0, 0), (2, 0, 0)]
        triangle = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        for writer_type, stream in [(ASCII_STL_Writer, io.StringIO()),
                                    (Binary_STL_Writer, io.BytesIO())]:
            with self.subTest(writer=writer_type):
                writer = writer_type(stream)
                writer.add_faces([flat, triangle])
                writer.close()
                data = stream.getvalue()
                if isinstance(data, bytes):
                    self.assertEqual(struct.unpack_from("<I", data, 80), (2,))
                    self.assertEqual(struct.unpack_from("<3f", data, 84),
                                     (0, 0, 0))
                    self.assertEqual(struct.unpack_from("<3f", data, 134),
                                     (0, 0, 1))
                else:
                    self.assertIn("facet normal 0.0000 0.0000 0.0000", data)
                    self.assertEqual(data.count("facet normal"), 2)

    def test_probe_stl_xyz(self):
        gcode = GCode()
        empty = self.file("empty.probe")
        self.assertFalse(fileformats.find(empty, "save").save(gcode, empty))
        self.assertFalse(os.path.exists(empty))
        empty = self.file("empty.stl")
        self.assertFalse(fileformats.find(empty, "save").save(gcode, empty))
        self.assertFalse(os.path.exists(empty))

        probe = gcode.probe
        probe.xn = probe.yn = 3
        probe.makeMatrix()
        probe.xstep()
        probe.ystep()
        probe.matrix[1][1] = -0.5
        name = self.file("map.probe")
        self.assertTrue(fileformats.find(name, "save").save(gcode, name))
        back = GCode()
        fileformats.find(name).load(back, name)
        self.assertEqual(back.probe.matrix, probe.matrix)

        stl = self.file("map.stl")
        self.assertTrue(fileformats.find(stl, "save").save(gcode, stl))
        # binary STL: 80 byte header, count, 2 triangles a face, 4 faces
        self.assertEqual(os.path.getsize(stl), 84 + 50 * 2 * 4)
        self.assertEqual(probe.filename, name)

        xyz = self.file("map.xyz")
        self.assertTrue(fileformats.find(xyz, "save").save(gcode, xyz))
        with open(xyz) as f:
            self.assertEqual(len(f.read().split()), 3 * 9)

    def test_stl_load_refused(self):
        with self.assertRaises(fileformats.FormatError):
            fileformats.find("mesh.ply").load(GCode(), "mesh.ply")

    def test_orient(self):
        gcode = GCode()
        gcode.orient.add(0, 0, 1, 1)
        gcode.orient.add(10, 0, 11, 1)
        name = self.file("m.orient")
        self.assertTrue(fileformats.find(name, "save").save(gcode, name))
        back = GCode()
        fileformats.find(name).load(back, name)
        self.assertEqual(back.orient.markers, gcode.orient.markers)


class TestConvert(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.dir.cleanup()

    def file(self, name, text=None):
        filename = os.path.join(self.dir.name, name)
        if text is not None:
            with open(filename, "w") as f:
                f.write(text)
        return filename

    def doc(self):
        gcode = GCode()
        gcode.header, gcode.footer = "G21", "M2"
        return gcode

    def names(self, filename):
        back = GCode()
        back.load(filename)
        return [b.name() for b in back.blocks]

    def test_imports_before_footer(self):
        first = self.file("first.ngc",
                          "(Block-name: Header)\nG21\n"
                          "(Block-name: cut)\ng1 x1\n"
                          "(Block-name: Footer)\nM2\n")
        second = self.file("second.ngc", "(Block-name: more)\ng1 x2\n")
        dxf = self.file("third.dxf")
        square = GCode()
        square.addBlockFromString("drawn", "g0 x0 y0\ng1 x5\ng1 y5")
        fileformats.find(dxf, "save").save(square, dxf)
        out = self.file("out.ngc")
        fileformats.convert(self.doc(), [first, second, dxf], out)
        names = self.names(out)
        self.assertEqual(names[:3], ["Header", "cut", "more"])
        self.assertEqual(names[-1], "Footer")
        self.assertIn("drawn", names)

    def test_drawing_gets_header_and_footer(self):
        dxf = self.file("in.dxf")
        square = GCode()
        square.addBlockFromString("drawn", "g0 x0 y0\ng1 x5\ng1 y5")
        fileformats.find(dxf, "save").save(square, dxf)
        out = self.file("out.ngc")
        fileformats.convert(self.doc(), [dxf, dxf], out)
        names = self.names(out)
        self.assertEqual((names[0], names[-1]), ("Header", "Footer"))
        self.assertEqual(names.count("drawn"), 2)

    def test_refused_before_anything_is_written(self):
        dxf = self.file("in.dxf", "")
        probe = self.file("map.probe", "0 1 2\n0 1 2\n-1 1 100\n" +
                          "".join(f"{x} {y} 0\n" for y in (0, 1)
                                  for x in (0, 1)))
        for inputs, output in (([dxf], "out.probe"),  # G-code to probe
                               ([probe, dxf], "out.stl")):  # no imports
            with self.subTest(output=output):
                with self.assertRaises(fileformats.FormatError):
                    fileformats.convert(self.doc(), inputs, self.file(output))
                self.assertFalse(os.path.exists(self.file(output)))

    def test_probe_to_stl(self):
        probe = self.file("map.probe", "0 1 2\n0 1 2\n-1 1 100\n" +
                          "".join(f"{x} {y} 0\n" for y in (0, 1)
                                  for x in (0, 1)))
        out = self.file("map.stl")
        fileformats.convert(self.doc(), [probe], out)
        self.assertEqual(os.path.getsize(out), 84 + 50 * 2)

    def test_broken_probe(self):
        for text in ("0 1 2\n0 1 2\n-1 1 100\n", "not a probe\n"):
            with self.subTest(text=text):
                with self.assertRaises(fileformats.FormatError):
                    fileformats.convert(self.doc(),
                                        [self.file("bad.probe", text)],
                                        self.file("out.stl"))


if __name__ == "__main__":
    unittest.main()
