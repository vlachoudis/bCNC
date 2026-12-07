import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix

import ttf

DEJAVU = os.path.join(pathfix.PRGPATH, "opengl", "DejaVuSans.ttf")


# Fonts of the Text plugin (#1942)
class TestFonts(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def glyph(self, filename, char="A"):
        font = ttf.TruetypeInfo(filename)
        try:
            return font.get_glyph_contours(font.get_character_map()[char],
                                           True)
        finally:
            font.close()

    def test_truetype_outlines(self):
        # an .otf with TrueType outlines is read like a .ttf: the same file
        otf = os.path.join(self.dir, "DejaVuSans.otf")
        shutil.copy(DEJAVU, otf)
        contours = self.glyph(DEJAVU)
        self.assertTrue(contours)
        self.assertEqual(len(self.glyph(otf)), len(contours))

    def test_cff_outlines_rejected(self):
        # most .otf have CFF (PostScript) outlines, which are not supported:
        # a clear error instead of failing on a missing table later. The
        # table directory is all that is read before
        otf = os.path.join(self.dir, "cff.otf")
        with open(otf, "wb") as f:
            f.write(b"OTTO" + struct.pack(">HHHH", 1, 16, 0, 0))
            f.write(b"CFF " + struct.pack(">III", 0, 28, 0))
        with self.assertRaisesRegex(ValueError, "CFF"):
            ttf.TruetypeInfo(otf)


if __name__ == "__main__":
    unittest.main()
