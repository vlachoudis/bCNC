"""A PLY face must refer to three vertices in the mesh."""

import io
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bply import load_ply  # noqa: E402


def mesh(fmt, indices):
    header = f"""ply
format {fmt} 1.0
element vertex 3
property float x
property float y
property float z
element face 1
property list uchar int vertex_indices
end_header
""".encode()
    if fmt == "ascii":
        return io.BytesIO(
            header + b"0 0 0\n1 0 0\n0 1 0\n3 "
            + " ".join(map(str, indices)).encode() + b"\n"
        )
    endian = "<" if fmt == "binary_little_endian" else ">"
    vertices = struct.pack(endian + "9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    face = struct.pack(endian + "Biii", 3, *indices)
    return io.BytesIO(header + vertices + face)


class TestPlyFaces(unittest.TestCase):
    def test_bounds(self):
        for fmt in ("ascii", "binary_little_endian", "binary_big_endian"):
            with self.subTest(fmt=fmt):
                _, faces, _ = load_ply(mesh(fmt, [2, 0, 1]))
                self.assertEqual(faces, [[2, 0, 1]])
            for invalid in (-1, 3):
                with self.subTest(fmt=fmt, invalid=invalid):
                    with self.assertRaisesRegex(ValueError, "vertex index"):
                        load_ply(mesh(fmt, [0, invalid, 2]))

    def test_incomplete_ascii_triangle(self):
        with self.assertRaisesRegex(ValueError, "three vertex indices"):
            load_ply(mesh("ascii", [0, 1]))
