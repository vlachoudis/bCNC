"""Verify that skipped PLY properties do not shift vertex or face data."""
import io
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bply import load_ply  # noqa: E402


class VertexListsTest(unittest.TestCase):
    def test_mixed_properties(self):
        rows = [(3, 2, 7, 8, 1, 2), (6, 0, 4, 5), (9, 1, 42, 7, 8)]
        for fmt, endian in (("ascii", ""), ("binary_little_endian", "<"),
                            ("binary_big_endian", ">")):
            with self.subTest(fmt=fmt):
                data = f"""ply
format {fmt} 1.0
element vertex 3
property float z
property list uchar int neighbors
property float x
property float y
element face 1
property list uchar int vertex_indices
end_header
""".encode()
                if endian:
                    for row in rows:
                        data += struct.pack(endian + f"fB{row[1]}iff", *row)
                    data += struct.pack(endian + "Biii", 3, 0, 1, 2)
                else:
                    for row in rows:
                        data += (" ".join(map(str, row)) + "\n").encode()
                    data += b"3 0 1 2\n"
                vertices, faces, _ = load_ply(io.BytesIO(data))
                self.assertEqual(vertices.tolist(), [[1, 2, 3], [4, 5, 6], [7, 8, 9]])
                self.assertEqual(faces, [[0, 1, 2]])
