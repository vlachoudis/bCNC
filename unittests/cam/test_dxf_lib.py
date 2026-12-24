"""Tests for the DXF library: reading, writing, sorting and block expansion."""
import unittest

import contextlib
import io
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

from bmath import Vector  # noqa: E402
from dxf import DXF, Entity, Layer  # noqa: E402


def dxf_text(pairs):
    return "".join(f"{tag}\n{value}\n" for tag, value in pairs)


def read_dxf(text):
    """Read a DXF given as text, the error messages silenced"""
    fd, name = tempfile.mkstemp(suffix=".dxf")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        with contextlib.redirect_stderr(io.StringIO()):
            dxf = DXF(name, "r")
            dxf.readFile()
            dxf.close()
    finally:
        os.unlink(name)
    return dxf


def section(name, pairs):
    return [(0, "SECTION"), (2, name)] + pairs + [(0, "ENDSEC")]


def line(layer, x0, y0, x1, y1):
    return [(0, "LINE"), (8, layer), (10, x0), (20, y0), (30, 0.0),
            (11, x1), (21, y1), (31, 0.0)]


def layer_table(*names):
    pairs = [(0, "TABLE"), (2, "LAYER"), (70, len(names))]
    for name in names:
        pairs += [(0, "LAYER"), (2, name), (70, 0), (62, 7)]
    return section("TABLES", pairs + [(0, "ENDTAB")])


def block(name, entities, base=(0.0, 0.0)):
    return [(0, "BLOCK"), (8, "0"), (2, name), (3, name), (70, 0),
            (10, base[0]), (20, base[1]), (30, 0.0)] \
        + entities + [(0, "ENDBLK"), (8, "0")]


def insert(name, x, y, tags=None):
    return [(0, "INSERT"), (8, "L"), (2, name), (10, x), (20, y), (30, 0.0)] \
        + list((tags or {}).items())


def read_with_blocks(blocks, inserts, layers=("0", "L")):
    pairs = layer_table(*layers) + section("BLOCKS", blocks) \
        + section("ENTITIES", inserts) + [(0, "EOF")]
    return read_dxf(dxf_text(pairs))


def endpoints(entities):
    return [(tuple(e.start()), tuple(e.end())) for e in entities]


class TestDXFRead(unittest.TestCase):
    def test_title_header_and_layer_table(self):
        pairs = [(999, "my drawing")] + section("HEADER", [
            (9, "$MEASUREMENT"), (70, 0), (9, "$SPLINESEGS"), (70, 20)])
        pairs += section("TABLES", [
            (0, "TABLE"), (2, "LAYER"), (70, 2),
            (0, "LAYER"), (2, "cut"), (70, 0), (62, 1),
            (0, "LAYER"), (2, "frozen"), (70, 1), (62, 7),
            (0, "ENDTAB")])
        pairs += section("OBJECTS", [(0, "DICTIONARY"), (5, "C")])
        pairs += section("ENTITIES", line("cut", 0.0, 0.0, 1.0, 2.0)
                         + [(0, "HATCH"), (8, "cut"), (10, 0.0)])
        dxf = read_dxf(dxf_text(pairs + [(0, "EOF")]))

        self.assertEqual(dxf.title, "my drawing")
        self.assertEqual(dxf.units, DXF.INCHES)  # $MEASUREMENT 0 = imperial
        self.assertEqual(dxf.splineSegs, 20)
        self.assertEqual(dxf["$SPLINESEGS"], 20)
        self.assertEqual(set(dxf.layers), {"cut", "frozen"})
        self.assertFalse(dxf.layers["cut"].isFrozen())
        self.assertTrue(dxf.layers["frozen"].isFrozen())
        self.assertEqual(dxf.layers["cut"].color(), "#0000FF")
        # HATCH is ignored
        self.assertEqual([e.type for e in dxf.entities("cut")], ["LINE"])
        self.assertEqual(endpoints(dxf.entities("cut")),
                         [((0.0, 0.0), (1.0, 2.0))])

    def test_measurement_metric_and_insunits_precedence(self):
        dxf = read_dxf(dxf_text(section("HEADER", [
            (9, "$MEASUREMENT"), (70, 1)]) + [(0, "EOF")]))
        self.assertEqual(dxf.units, DXF.MILLIMETERS)
        # $INSUNITS wins over a later $MEASUREMENT
        dxf = read_dxf(dxf_text(section("HEADER", [
            (9, "$INSUNITS"), (70, DXF.METERS),
            (9, "$MEASUREMENT"), (70, 0)]) + [(0, "EOF")]))
        self.assertEqual(dxf.units, DXF.METERS)

    def test_lwpolyline_bulges_follow_vertices(self):
        # optional bulge (42) belongs to the vertex before it
        dxf = read_dxf(dxf_text(section("ENTITIES", [
            (0, "LWPOLYLINE"), (8, "L"), (90, 3), (70, 1),
            (10, 0.0), (20, 0.0), (42, 1.0),
            (10, 10.0), (20, 0.0),
            (10, 10.0), (20, 10.0), (42, -0.5)]) + [(0, "EOF")]))
        poly = dxf.entities("L")[0]
        self.assertEqual(poly[10], [0.0, 10.0, 10.0])
        self.assertEqual(poly[20], [0.0, 0.0, 10.0])
        self.assertEqual(poly[42], [1.0, 0.0, -0.5])
        self.assertTrue(poly.isClosed())
        self.assertEqual(tuple(poly.end()), (0.0, 0.0))  # closed

    def test_stray_tags_between_entities_are_ignored(self):
        dxf = read_dxf(dxf_text(section("ENTITIES",
                                        [(5, "AB")] + line("L", 1, 1, 2, 2))
                                + [(0, "EOF")]))
        self.assertEqual(endpoints(dxf.entities("L")),
                         [((1.0, 1.0), (2.0, 2.0))])

    def test_malformed_tag_stops_reading(self):
        # the entities read so far are kept
        text = dxf_text([(0, "SECTION"), (2, "ENTITIES")]
                        + line("L", 1, 2, 3, 4)) \
            + "notatag\nfoo\n" \
            + dxf_text(line("L", 5, 6, 7, 8) + [(0, "ENDSEC"), (0, "EOF")])
        dxf = read_dxf(text)
        self.assertEqual(endpoints(dxf.entities("L")),
                         [((1, 2), (3, 4))])

    def test_malformed_float_value(self):
        text = dxf_text(section("ENTITIES", [
            (0, "POINT"), (8, "L"), (10, 1.0), (20, "abc")]))
        dxf = read_dxf(text)
        point = dxf.entities("L")[0]
        self.assertEqual(point[10], 1.0)
        self.assertNotIn(20, point)

    def test_blocks_section(self):
        blocks = [(0, "BLOCK"), (8, "blk-layer"), (2, "B"), (3, "B"),
                  (4, "a description"), (70, 2), (10, 1.0), (20, 2.0),
                  (30, 3.0), (1, "xref-path")] \
            + line("0", 0, 0, 1, 0) + line("other", 0, 0, 0, 1) \
            + [(0, "HATCH"), (8, "0"), (0, "ENDBLK"), (5, "1F"), (8, "0")]
        dxf = read_with_blocks(blocks, [])
        blk = dxf.blocks["B"]
        self.assertEqual(blk.desc, "a description")
        self.assertEqual(blk.layer, "blk-layer")
        self.assertEqual(blk.type, 2)
        self.assertEqual(list(blk.base), [1.0, 2.0, 3.0])
        self.assertEqual(blk[1], "xref-path")
        self.assertEqual(set(blk.layers), {"0", "other"})
        self.assertEqual([e.type for e in blk.layers["0"].entities], ["LINE"])

    def test_section_without_name(self):
        dxf = read_dxf(dxf_text([(0, "SECTION"), (9, "$X"), (0, "ENDSEC"),
                                 (0, "EOF")]))
        self.assertEqual(dxf.layers, {})


class TestDXFWrite(unittest.TestCase):
    def test_roundtrip(self):
        fd, name = tempfile.mkstemp(suffix=".dxf")
        os.close(fd)
        try:
            dxf = DXF(name, "w")
            dxf.units = DXF.MILLIMETERS
            dxf.writeHeader([("A", False), ("B", True)])
            dxf.point(1.5, 2.5, "A")
            dxf.line(0, 0, 10, 0, "A")
            dxf.circle(5, 5, 2.5, "B")
            dxf.arc(0, 0, 10, 0, 90, "B")
            dxf.polyline([(0, 0), (4, 0), (4, 3)], 1, "A")
            dxf.line(1, 1, 2, 2)  # no layer
            dxf.writeEOF()
            dxf.close()
            dxf = read_dxf(open(name).read())
        finally:
            os.unlink(name)

        self.assertEqual(dxf.units, DXF.MILLIMETERS)
        self.assertEqual(set(dxf.layers), {"A", "B", None})
        self.assertTrue(dxf.layers["B"].isFrozen())
        self.assertEqual(dxf.layers["A"].color(), "#FFFFFF")
        self.assertEqual([e.type for e in dxf.entities("A")],
                         ["POINT", "LINE", "LWPOLYLINE"])
        point, ln, poly = dxf.entities("A")
        self.assertEqual(tuple(point.start()), (1.5, 2.5))
        self.assertEqual(endpoints([ln]), [((0, 0), (10, 0))])
        self.assertEqual(poly[10], [0, 4, 4])
        self.assertEqual(poly[20], [0, 0, 3])
        self.assertTrue(poly.isClosed())
        circle, arc = dxf.entities("B")
        self.assertEqual((tuple(circle.center()), circle.radius()),
                         ((5, 5), 2.5))
        self.assertEqual((arc.radius(), arc.startPhi(), arc.endPhi()),
                         (10, 0, 90))
        self.assertAlmostEqual(arc.end()[0], 0.0)
        self.assertAlmostEqual(arc.end()[1], 10.0)
        self.assertEqual(endpoints(dxf.entities(None)), [((1, 1), (2, 2))])


class TestConvert(unittest.TestCase):
    def test_types(self):
        dxf = DXF()
        dxf.units = DXF.INCHES
        self.assertEqual(dxf.convert(2.0, DXF.MILLIMETERS), 50.8)
        self.assertEqual(dxf.convert([1.0, 2.0], DXF.MILLIMETERS),
                         [25.4, 50.8])
        v = Vector(1.0, 2.0)
        self.assertEqual(list(dxf.convert(v, DXF.MILLIMETERS)), [25.4, 50.8])
        self.assertEqual(list(v), [1.0, 2.0])  # not modified in place
        self.assertRaises(Exception, dxf.convert, "1", DXF.MILLIMETERS)


class TestOCS(unittest.TestCase):
    def test_lwpolyline_mirrored_with_bulges(self):
        dxf = read_dxf(dxf_text(section("ENTITIES", [
            (0, "LWPOLYLINE"), (8, "L"), (70, 0), (230, -1.0),
            (10, 1.0), (20, 0.0), (42, 0.5),
            (10, 3.0), (20, 2.0)]) + [(0, "EOF")]))
        poly = dxf.entities("L")[0]
        self.assertEqual(poly[10], [-1.0, -3.0])
        self.assertEqual(poly[20], [0.0, 2.0])
        self.assertEqual(poly[42], [-0.5, -0.0])
        self.assertEqual(poly[230], 1.0)

    def test_arbitrary_extrusion_left_alone(self):
        dxf = read_dxf(dxf_text(section("ENTITIES", [
            (0, "CIRCLE"), (8, "L"), (10, 3.0), (20, 4.0), (40, 1.0),
            (210, 1.0), (220, 0.0), (230, 0.0)]) + [(0, "EOF")]))
        self.assertEqual(tuple(dxf.entities("L")[0].center()), (3.0, 4.0))


class TestEntityTransform(unittest.TestCase):
    def test_translate(self):
        e = Entity("LINE")
        e.update({10: 1.0, 20: 2.0, 30: 0.0, 11: 3.0, 21: 4.0, 31: 0.0})
        e.start()  # fill the cache, translate must reset it
        e.translate(Vector(10.0, 20.0, 1.0))
        self.assertEqual(endpoints([e]), [((11, 22), (13, 24))])
        self.assertEqual((e[30], e[31]), (1.0, 1.0))
        e.translate(-1.0, 0.0)  # dz omitted
        self.assertEqual(endpoints([e]), [((10, 22), (12, 24))])
        self.assertEqual(e[30], 1.0)

    def test_translate_lists(self):
        e = Entity("LWPOLYLINE")
        e.update({10: [0.0, 1.0], 20: [0.0, 2.0]})
        e.translate(5.0, 6.0)
        self.assertEqual((e[10], e[20]), ([5.0, 6.0], [6.0, 8.0]))

    def test_scale_circle(self):
        e = Entity("CIRCLE")
        e.update({10: 1.0, 20: 2.0, 40: 0.5})
        e.scale(Vector(3.0, 3.0, 1.0))
        self.assertEqual((tuple(e.center()), e.radius()), ((3.0, 6.0), 1.5))
        self.assertEqual(tuple(e.start()), (4.5, 6.0))

    def test_scale_line_non_uniform(self):
        e = Entity("LINE")
        e.update({10: 1.0, 20: 1.0, 11: 2.0, 21: 3.0})
        e.scale(2.0, 0.5, None)
        self.assertEqual(endpoints([e]), [((2.0, 0.5), (4.0, 1.5))])

    def test_scale_lists(self):
        e = Entity("LWPOLYLINE")
        e.update({10: [1.0, 2.0], 20: [3.0, 4.0]})
        e.scale(2.0, 2.0, None)
        self.assertEqual((e[10], e[20]), ([2.0, 4.0], [6.0, 8.0]))


class TestConvert2Polyline(unittest.TestCase):
    @staticmethod
    def ellipse(tags=None):
        e = Entity("ELLIPSE", "L")
        e.update({10: 1.0, 20: 2.0, 11: 2.0, 21: 0.0, 40: 0.5})
        e.update(tags or {})
        e.convert2Polyline(8)
        return e

    def assertOnEllipse(self, e, a, b):
        # semi-axes a along X, b along Y, centered at (1,2)
        for x, y in zip(e[10], e[20]):
            self.assertAlmostEqual(((x - 1) / a) ** 2 + ((y - 2) / b) ** 2,
                                   1.0)

    def test_full_ellipse(self):
        e = self.ellipse()
        self.assertEqual(e.type, "LWPOLYLINE")
        self.assertEqual(len(e[10]), 2 * Entity.ELLIPSE_SEGMENTS + 1)
        self.assertOnEllipse(e, 2.0, 1.0)
        self.assertAlmostEqual(e[10][0], 3.0)
        self.assertAlmostEqual(e[10][-1], 3.0)
        self.assertAlmostEqual(e[20][-1], 2.0)
        self.assertAlmostEqual(max(e[20]), 3.0)

    def test_rotated_major_axis(self):
        e = self.ellipse({11: 0.0, 21: 2.0})
        self.assertOnEllipse(e, 1.0, 2.0)
        self.assertAlmostEqual(e[10][0], 1.0)
        self.assertAlmostEqual(e[20][0], 4.0)

    def test_partial_wraps_through_zero(self):
        e = self.ellipse({41: 1.5 * math.pi, 42: 0.5 * math.pi})
        self.assertOnEllipse(e, 2.0, 1.0)
        self.assertEqual(len(e[10]), Entity.ELLIPSE_SEGMENTS + 1)
        self.assertAlmostEqual(e[20][0], 1.0)  # bottom
        self.assertAlmostEqual(e[20][-1], 3.0)  # top
        self.assertTrue(all(x > 1.0 - 1e-9 for x in e[10]))  # right half

    def test_spline_non_rational(self):
        # quadratic Bezier: x = 20t - 10t^2, y = 10t^2
        e = Entity("SPLINE", "L")
        e.update({70: 8, 71: 2, 40: [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                  41: [5.0, 5.0, 5.0],  # ignored without the rational flag
                  10: [0.0, 10.0, 10.0], 20: [0.0, 0.0, 10.0],
                  30: [0.0, 0.0, 0.0]})
        e.convert2Polyline(8)
        self.assertEqual(e.type, "LWPOLYLINE")
        self.assertEqual((e[10][0], e[20][0]), (0.0, 0.0))
        self.assertAlmostEqual(e[10][-1], 10.0)
        self.assertAlmostEqual(e[20][-1], 10.0)
        for x, y in zip(e[10], e[20]):
            t = math.sqrt(y / 10.0)
            self.assertAlmostEqual(x, 20 * t - 10 * t * t)

    def test_other_entities_unchanged(self):
        e = Entity("LINE")
        e.update({10: 0.0, 20: 0.0, 11: 1.0, 21: 1.0})
        e.convert2Polyline(8)
        self.assertEqual(e.type, "LINE")


class TestLayerSort(unittest.TestCase):
    @staticmethod
    def line(x0, y0, x1, y1):
        e = Entity("LINE", "L")
        e.update({10: x0, 20: y0, 11: x1, 21: y1})
        return e

    def test_chains_entities(self):
        layer = Layer("L")
        a = self.line(0.0, 0.0, 1.0, 0.0)
        far = self.line(5.0, 5.0, 6.0, 6.0)
        b = self.line(1.0, 0.0, 2.0, 1.0)
        c = self.line(3.0, 0.0, 2.0, 1.0)  # reversed: continues b
        point = Entity("POINT", "L")
        point.update({10: 9.0, 20: 9.0})
        for e in (a, far, point, c, b):
            layer.append(e)
        layer.sort()

        self.assertEqual([e.type for e in layer.entities],
                         ["POINT", "@START", "LINE", "LINE", "LINE",
                          "@START", "LINE"])
        ents = layer.entities
        self.assertEqual([id(e) for e in (ents[0], ents[2], ents[3], ents[4],
                                          ents[6])],
                         [id(point), id(a), id(b), id(c), id(far)])
        self.assertEqual([e._invert for e in (a, b, c, far)],
                         [False, False, True, False])
        self.assertEqual(tuple(layer.entities[1].start()), (0, 0))
        self.assertEqual(tuple(layer.entities[5].start()), (5, 5))
        # sorted flag: a second sort keeps the order
        order = [id(e) for e in layer.entities]
        layer.sort()
        self.assertEqual([id(e) for e in layer.entities], order)

    def test_chain_continues_after_inverted_entity(self):
        layer = Layer("L")
        for e in (self.line(0.0, 0.0, 1.0, 0.0),
                  self.line(2.0, 0.0, 1.0, 0.0),  # reversed
                  self.line(2.0, 0.0, 2.0, 1.0)):
            layer.append(e)
        layer.sort()
        self.assertEqual(endpoints(layer.entities), [
            ((0, 0), (0, 0)), ((0, 0), (1, 0)), ((1, 0), (2, 0)),
            ((2, 0), (2, 1))])

    def test_only_points(self):
        layer = Layer("L")
        point = Entity("POINT", "L")
        layer.append(point)
        layer.sort()
        self.assertEqual(layer.entities, [point])

    def test_dxf_sort_includes_blocks(self):
        dxf = read_with_blocks(block("B", line("0", 0, 0, 1, 0)
                                     + line("0", 2, 0, 1, 0)),
                               line("L", 0, 0, 1, 1))
        dxf.sort()
        self.assertEqual([e.type for e in dxf.blocks["B"].layers["0"]
                          .entities], ["@START", "LINE", "LINE"])
        self.assertEqual([e.type for e in dxf.entities("L")],
                         ["@START", "LINE"])


class TestExpandBlocks(unittest.TestCase):
    def test_translate_and_scale(self):
        blk = block("B", line("0", 0, 0, 1, 0) + [
            (0, "CIRCLE"), (8, "0"), (10, 1.0), (20, 1.0), (30, 0.0),
            (40, 0.5)])
        dxf = read_with_blocks(blk, insert("B", 10.0, 20.0, {
            41: 2.0, 42: 2.0, 43: 1.0}) + line("L", 0, 0, 0, 5))
        dxf.expandBlocks()

        # INSERT removed, its entities placed on their own layer
        self.assertEqual([e.type for e in dxf.entities("L")], ["LINE"])
        ln, circle = dxf.entities("0")
        self.assertEqual(endpoints([ln]), [((10, 20), (12, 20))])
        self.assertEqual(tuple(circle.center()), (12.0, 22.0))
        self.assertEqual(circle.radius(), 1.0)
        # the block itself is untouched
        self.assertEqual(dxf.blocks["B"].layers["0"].entities[0][11], 1.0)

    def test_non_uniform_scale(self):
        dxf = read_with_blocks(block("B", line("0", 1, 1, 2, 2)),
                               insert("B", 0.0, 0.0, {41: 3.0, 42: -1.0}))
        dxf.expandBlocks()
        self.assertEqual(endpoints(dxf.entities("0")),
                         [((3, -1), (6, -2))])

    def test_polyline_grid_keeps_independent_vertices(self):
        poly = [(0, "LWPOLYLINE"), (8, "0"), (90, 2), (70, 0),
                (10, 1.0), (20, 2.0), (42, 0.5),
                (10, 3.0), (20, 4.0)]
        dxf = read_with_blocks(
            block("B", poly),
            insert("B", 5.0, 10.0, {70: 2, 44: 20.0})
            + insert("B", 50.0, 60.0))
        dxf.expandBlocks()

        copies = sorted(dxf.entities("0"), key=lambda e: e[10][0])
        self.assertEqual([(e[10], e[20]) for e in copies], [
            ([6, 8], [12, 14]), ([26, 28], [12, 14]), ([51, 53], [62, 64])])
        copies[0][42][0] = 0.0
        self.assertEqual(copies[1][42][0], 0.5)

    def test_grid(self):
        dxf = read_with_blocks(block("B", line("0", 0, 0, 1, 0)),
                               insert("B", 5.0, 5.0, {
                                   70: 3, 71: 2, 44: 10.0, 45: 100.0}))
        dxf.expandBlocks()
        starts = sorted(tuple(e.start()) for e in dxf.entities("0"))
        self.assertEqual(starts, [(5, 5), (5, 105), (15, 5), (15, 105),
                                  (25, 5), (25, 105)])

    def test_multiple_inserts(self):
        dxf = read_with_blocks(
            block("A", line("0", 0, 0, 1, 0))
            + block("B", line("0", 0, 0, 0, 1)),
            insert("A", 1.0, 0.0) + insert("B", 2.0, 0.0)
            + insert("A", 3.0, 0.0))
        dxf.expandBlocks()
        self.assertEqual(sorted(endpoints(dxf.entities("0"))), [
            ((1, 0), (2, 0)), ((2, 0), (2, 1)), ((3, 0), (4, 0))])
        self.assertEqual(dxf.entities("L"), [])

    def test_block_base_point(self):
        dxf = read_with_blocks(block("B", line("0", 1, 1, 2, 1),
                                     base=(1.0, 1.0)),
                               insert("B", 10.0, 10.0))
        dxf.expandBlocks()
        self.assertEqual(endpoints(dxf.entities("0")),
                         [((10, 10), (11, 10))])

    def test_insert_without_z(self):
        pairs = [(0, "INSERT"), (8, "L"), (2, "B"), (10, 1.0), (20, 2.0)]
        dxf = read_with_blocks(block("B", line("0", 0, 0, 1, 0)), pairs)
        dxf.expandBlocks()
        self.assertEqual(endpoints(dxf.entities("0")), [((1, 2), (2, 2))])

    def test_block_entities_on_new_layer(self):
        dxf = read_with_blocks(block("B", line("0", 0, 0, 1, 0)),
                               insert("B", 1.0, 1.0), layers=("L",))
        dxf.expandBlocks()
        self.assertEqual(endpoints(dxf.entities("0")), [((1, 1), (2, 1))])

    def test_one_scale_factor(self):
        # the missing factor is 1.0
        for tags, end in (({41: 2.0}, (2, 1)), ({42: 2.0}, (1, 2))):
            dxf = read_with_blocks(block("B", line("0", 0, 0, 1, 1)),
                                   insert("B", 0.0, 0.0, tags))
            dxf.expandBlocks()
            self.assertEqual(endpoints(dxf.entities("0")), [((0, 0), end)])

    def test_ellipse_in_block_converted(self):
        dxf = read_with_blocks(block("B", [
            (0, "ELLIPSE"), (8, "0"), (10, 0.0), (20, 0.0), (30, 0.0),
            (11, 2.0), (21, 0.0), (31, 0.0), (40, 0.5), (41, 0.0),
            (42, 2 * math.pi)]), insert("B", 10.0, 0.0, {41: 2.0, 42: 2.0}))
        dxf.convert2Polylines()
        dxf.expandBlocks()
        e, = dxf.entities("0")
        self.assertEqual(e.type, "LWPOLYLINE")
        self.assertAlmostEqual(max(e[10]), 14.0)
        self.assertAlmostEqual(max(e[20]), 2.0)


if __name__ == "__main__":
    unittest.main()
