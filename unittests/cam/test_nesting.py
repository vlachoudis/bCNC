"""Order of cutting nested shapes: the inner ones first, so the stock holds
until everything in an outline is cut."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import gerber  # noqa: E402
from bpath import nestedFirst  # noqa: E402
from CNC import CNC  # noqa: E402
from GCode import CUT_HERE, GCode  # noqa: E402
from plugins import camProfile, dragknife, endmilloffset  # noqa: E402
from test_endmilloffset import App, block, square  # noqa: E402

try:
    import cv2
    import shapely
except ImportError:
    cv2 = None

# a part with a hole, in it a smaller part with a hole; another part aside
OUTER, HOLE, PART, INNER = (square(0, 0, 40, 40), square(8, 8, 32, 32),
                            square(12, 12, 28, 28), square(17, 17, 23, 23))
ASIDE = square(50, 0, 62, 12)
NESTED = OUTER + ASIDE + HOLE + PART + INNER


def size(path):
    x0, _y0, x1, _y1 = path.bbox()
    return round(x1 - x0)


class TestNesting(unittest.TestCase):
    def setUp(self):
        self.addCleanup(CNC.vars.update, dict(CNC.vars))
        CNC.vars.update(surface=0.0, safe=3.0, diameter=1.0)
        self.gcode = GCode()
        self.gcode.blocks = [block("nested", NESTED)]

    def sizes(self):
        """Sizes of the shapes in the order of cutting"""
        return [size(path) for path in
                self.gcode.toPath(len(self.gcode.blocks) - 1)]

    def assertPartFirst(self):
        """Everything in the smaller part is cut before the rest"""
        inner = [min(path.bbox()[:2]) >= 12 and max(path.bbox()[2:]) <= 28
                 for path in self.gcode.toPath(1)]
        self.assertEqual(set(inner), {True, False})
        self.assertEqual(inner, sorted(inner, reverse=True))

    def offset(self, operation, side, link, overcut=False, count=1):
        endmilloffset.pocket(
            [0], operation, side, False, 0.0, overcut, count,
            "Ignore all islands", link, 1.0, 0.4, self.gcode, App())

    def test_nested_first(self):
        paths = self.gcode.toPath(0)
        self.assertEqual([size(path) for path in nestedFirst(paths)],
                         [6, 16, 24, 40, 12])  # otherwise the order is kept
        self.assertEqual(nestedFirst([]), [])
        del paths[0][-1]  # there is nothing inside of an open path
        self.assertEqual([size(path) for path in nestedFirst(paths)],
                         [6, 16, 40, 12, 24])

    def test_offset_profile(self):
        for side, sizes in (("outside", [5, 17, 23]), ("inside", [7, 15, 25])):
            for link in (True, False):
                with self.subTest(side=side, link=link):
                    self.setUp()
                    self.offset("Single profile", side, link)
                    self.assertEqual(self.sizes()[:3], sizes)
                    self.assertEqual(len(self.sizes()), 5)

    def test_offset_count(self):
        # all the passes of a shape before the one around it
        self.offset("Custom offset count", "inside", False, count=2)
        self.assertEqual(self.sizes()[:6], [7, 8, 15, 14, 25, 26])

    def test_offset_pocket(self):
        # the pocket in the smaller part before the one around it
        for link in (True, False):
            for overcut in (True, False):
                with self.subTest(link=link, overcut=overcut):
                    self.setUp()
                    self.offset("Full pocket", "inside", link, overcut)
                    self.assertPartFirst()

    def test_profile(self):
        camProfile.apply_profile(self.gcode, [0], 0.5)
        self.assertEqual(self.sizes(), [7, 17, 25, 41, 13])

    def test_dragknife(self):
        class Tool(dict):
            fromMm = dict.get

            def replaceBlocks(self, app, sources, blocks, msg):
                app.gcode.blocks = blocks

        app = SimpleNamespace(
            gcode=self.gcode, setStatus=App().setStatus,
            editor=SimpleNamespace(getSelectedBlocks=lambda: [0]))
        dragknife.Tool.execute(Tool(
            offset=0.1, angle=20, swivelz=0.0, initdir="X+", feed=100.0,
            overcut=0.0, simulate=False, simpreci=0.5, dwell=0), app)
        self.assertEqual(self.sizes(), [6, 16, 24, 40, 12])

    @unittest.skipUnless(gerber.available(), "shapely is not installed")
    def test_vcarve(self):
        from plugins.vcarve import vcarve
        vcarve(self.gcode, [0], (10.0, 1.0, 0.0), 0.2, 1.0, 0.5, 0.0)
        block = self.gcode.blocks[1]
        cut = block.index(CUT_HERE)
        self.assertEqual(block.count(CUT_HERE), 1)

        def reach(lines):
            return max(float(word[1:]) for line in lines
                       for word in line.split() if word[0] in "xX")

        # all the depth passes of the smaller part first
        self.assertLessEqual(reach(block[:cut]), 28)
        self.assertGreater(reach(block[cut:]), 40)
        for part in (block[:cut], block[cut:]):
            self.assertEqual(sum(x.startswith("(pass") for x in part), 2)

    @unittest.skipUnless(cv2, "adaptive needs shapely and opencv")
    def test_adaptive(self):
        import plugins.adaptive as adaptive
        vars(adaptive).update(cv2=cv2, shapely=shapely)
        adaptive.adaptive([0], 0.5, True, 0.03, True, False,
                          "Ignore all islands", False, 4.0, self.gcode, App())
        # with its finishing passes before the roughing around it
        self.assertPartFirst()


if __name__ == "__main__":
    unittest.main()
