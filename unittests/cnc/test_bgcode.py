import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from fileformats import FormatError  # noqa: E402
from fileformats import bgcode as bg  # noqa: E402

HEADER = bg.MAGIC + struct.pack("<IH", bg.VERSION, bg.CHECKSUM_CRC32)
PLAIN = struct.pack("<H", bg.ENC_NONE)


def gcode_block(text, comp=bg.COMP_NONE, compressed=None, params=PLAIN):
    return bg._block(bg.BLK_GCODE, params, text, comp, compressed)


def patched(data, offset, fmt, *values):
    data = bytearray(data)
    struct.pack_into(fmt, data, offset, *values)
    return bytes(data)


class TestBgcodeDecode(unittest.TestCase):
    def test_compressed_blocks(self):
        text = b"G0 X1 Y2\nG1 X3 F100\nG1 X3 F100\nG1 X3 F100\n"
        blocks = {
            "deflate": gcode_block(text, bg.COMP_DEFLATE, zlib.compress(text)),
            "heatshrink 11/4": gcode_block(
                text, bg.COMP_HEATSHRINK_11_4,
                bg._heatshrink_compress(text, 11, 4)),
            "heatshrink 12/4": gcode_block(
                text, bg.COMP_HEATSHRINK_12_4,
                bg._heatshrink_compress(text, 12, 4)),
        }
        for name, block in blocks.items():
            with self.subTest(name):
                self.assertEqual(bg.decode_bgcode(HEADER + block),
                                 text.decode())

    def test_no_checksum(self):
        header = bg.MAGIC + struct.pack("<IH", bg.VERSION, bg.CHECKSUM_NONE)
        blocks = gcode_block(b"G0 X1\n")[:-4] + gcode_block(b"G0 Y2\n")[:-4]
        self.assertEqual(bg.decode_bgcode(header + blocks), "G0 X1\nG0 Y2\n")

    def test_empty_program(self):
        self.assertEqual(bg.decode_bgcode(bg.encode_bgcode("")), "")
        self.assertEqual(bg.decode_bgcode(bg.encode_bgcode("G0 X1")), "G0 X1\n")

    def test_split_whole_lines(self):
        # libbgcode takes at most 64 KiB of text per G-code block
        line = "G1 X10.000 Y20.000\n"
        text = line * (2 * bg._GCODE_BLOCK_SIZE // len(line))
        chunks = list(bg._split_gcode(text))
        self.assertEqual(b"".join(chunks).decode(), text)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), bg._GCODE_BLOCK_SIZE)
            self.assertTrue(chunk.endswith(line.encode()))
        # a single longer line is kept whole
        long_line = ";" + "x" * bg._GCODE_BLOCK_SIZE + "\n"
        self.assertEqual(list(bg._split_gcode(long_line + line)),
                         [long_line.encode(), line.encode()])

    def test_errors(self):
        valid = bg.encode_bgcode("G0 X1\n")
        ini = bg._ini_block(bg.BLK_FILE_METADATA, [("Producer", "x")])
        cases = [
            ("not a .bgcode", bg.MAGIC),  # too short
            ("not a .bgcode", b"XXXX" + valid[4:]),
            ("version 0", patched(valid, 4, "<I", 0)),
            ("checksum type 7", patched(valid, 8, "<H", 7)),
            ("truncated block header", HEADER + valid[10:14]),
            ("truncated compressed block header", HEADER + struct.pack(
                "<HHI", bg.BLK_GCODE, bg.COMP_DEFLATE, 10)),
            ("too large", HEADER + struct.pack(
                "<HHI", bg.BLK_GCODE, bg.COMP_NONE, bg._MAX_BLOCK + 1)),
            ("truncated block$", valid[:-1]),
            ("checksum mismatch", patched(valid, 20, "<B", valid[20] ^ 0xFF)),
            ("encoding 9", HEADER + gcode_block(
                b"G0\n", params=struct.pack("<H", 9))),
            ("no G-code blocks", HEADER + ini),
            ("compression 9", HEADER + gcode_block(b"G0\n", 9, b"G0\n")),
            ("size 3 != declared 6", HEADER + gcode_block(
                b"G0 X1\n", bg.COMP_DEFLATE, zlib.compress(b"G0\n"))),
            ("truncated heatshrink", HEADER + gcode_block(
                b"G0 X1\n", bg.COMP_HEATSHRINK_12_4, b"\xa3")),
        ]
        for message, data in cases:
            with self.subTest(message):
                with self.assertRaisesRegex(ValueError, message):
                    bg.decode_bgcode(data)

    def test_load_error_names_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            filename = os.path.join(tmp, "bad.bgcode")
            with open(filename, "wb") as f:
                f.write(b"G0 X1\n")
            with self.assertRaisesRegex(FormatError, "bad.bgcode: not a"):
                bg.BgcodeFormat().load(None, filename)


class TestMeatpack(unittest.TestCase):
    SIGNAL = bg._MP_SIGNAL

    def test_roundtrip_raw_pairs(self):
        # Neither of "Hi" is in the table: a 0xFF and both raw
        self.assertIn(b"\xffHi", bg._meatpack_encode("M117 Hi\n"))
        for text in ("M117 Hi\n", "T1\nM3 S1000\n", "G1 X1 E-0.5\n"):
            with self.subTest(text):
                self.assertEqual(
                    bg._meatpack_decode(bg._meatpack_encode(text)), text)

    def test_table_commands(self):
        enable = self.SIGNAL + bytes((bg._MP_ENABLE,))
        no_spaces = self.SIGNAL + bytes((bg._MP_NO_SPACES,))
        spaces = self.SIGNAL + bytes((bg._MP_SPACES,))
        reset = self.SIGNAL + bytes((bg._MP_RESET,))
        e1 = bytes((0x1B,))  # "E1" without spaces, " 1" with them
        self.assertEqual(bg._meatpack_decode(enable + no_spaces + e1 + b"\xcc"),
                         "E1\n")
        self.assertEqual(bg._meatpack_decode(
            enable + no_spaces + spaces + e1 + b"\xcc"), " 1\n")
        # the reset ends the packing too
        self.assertEqual(bg._meatpack_decode(
            enable + no_spaces + reset + b"G0\n"), "G0\n")

    def test_truncated_held_char(self):
        # "x" then "1" in a pair: the raw byte never comes, "1" is kept
        enable = self.SIGNAL + bytes((bg._MP_ENABLE,))
        self.assertEqual(bg._meatpack_decode(enable + b"\x1f"), "1\n")


if __name__ == "__main__":
    unittest.main()
