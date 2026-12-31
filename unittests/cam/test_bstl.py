"""STL format detection with a UTF-8 signature."""
import io
import os
import struct
import sys
import unittest
from codecs import BOM_UTF8

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bstl import load_stl  # noqa: E402


class StlDetectionTest(unittest.TestCase):
    def check_triangle(self, stream):
        vertices, faces = load_stl(stream)
        self.assertEqual(vertices.tolist(), [[0, 0, 0], [1, 0, 0], [0, 1, 0]])
        self.assertEqual(faces.tolist(), [[0, 1, 2]])

    def test_text_with_utf8_signature(self):
        text = """solid 三角形
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 1 0 0
vertex 0 1 0
endloop
endfacet
endsolid 三角形
"""
        self.check_triangle(io.BytesIO(BOM_UTF8 + text.encode("utf-8")))
        self.check_triangle(io.StringIO("\ufeff" + text))

    def test_solid_binary_header_keeps_facet_offsets(self):
        facet = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        for header in (b"solid", BOM_UTF8 + b"solid"):
            data = header.ljust(80) + struct.pack("<I", 1) + facet
            self.check_triangle(io.BytesIO(data))
