"""Synthetic panel geometry, independent of the local manga corpus."""

import importlib.util
import unittest

from PIL import Image, ImageDraw

from manga_order import reading_order


def order(image, *pixel_boxes):
    boxes = [[round(x * 10000 / 900) for x in box] for box in pixel_boxes]
    return reading_order(image, boxes)


@unittest.skipUnless(importlib.util.find_spec("numpy"), "The manga pipeline uses NumPy")
class ReadingOrderTests(unittest.TestCase):
    def test_sloping_vertical_gutter_separates_tall_panels(self):
        # The left balloon is higher, but its entire panel comes second.
        im = Image.new("L", (900, 900), 0)
        ImageDraw.Draw(im).line((290, 0, 580, 899), fill=255, width=20)
        self.assertEqual(order(im, (50, 50, 150, 200), (700, 690, 820, 840)), [1, 0])

    def test_sloping_horizontal_gutter_splits_overlapping_rows(self):
        im = Image.new("L", (900, 900), 0)
        ImageDraw.Draw(im).line((0, 530, 899, 370), fill=255, width=16)
        left = (60, 360, 180, 490)
        right = (710, 415, 800, 545)
        self.assertEqual(order(im, left, right), [0, 1])

    def test_narrow_rule_between_shaded_panels(self):
        im = Image.new("L", (900, 900), 145)
        ImageDraw.Draw(im).line((500, 0, 500, 899), fill=0, width=3)
        self.assertEqual(order(im, (60, 110, 160, 240), (650, 700, 720, 790)), [1, 0])

    def test_tier_precedes_columns_despite_art_crossing_the_gap(self):
        im = Image.new("L", (900, 900), 0)
        draw = ImageDraw.Draw(im)
        draw.line((450, 0, 450, 899), fill=255, width=14)
        draw.line((0, 450, 899, 450), fill=255, width=14)
        draw.line((120, 400, 120, 500), fill=0, width=32)
        self.assertEqual(order(im, (60, 80, 170, 200), (650, 740, 800, 850),
                               (70, 520, 180, 640), (670, 290, 800, 380)), [3, 0, 1, 2])

    def test_do_not_cut_a_balloon_on_a_false_gutter(self):
        im = Image.new("L", (900, 900), 0)
        ImageDraw.Draw(im).line((450, 0, 450, 899), fill=255, width=14)
        self.assertEqual(order(im, (360, 60, 520, 160), (705, 730, 820, 805)), [0, 1])

    def test_plain_page_and_short_inputs(self):
        im = Image.new("L", (900, 900), 255)
        self.assertEqual(order(im), [])
        self.assertEqual(order(im, (100, 100, 180, 250)), [0])
        self.assertEqual(order(im, (90, 60, 140, 180), (700, 80, 810, 170),
                               (730, 500, 870, 650)), [1, 0, 2])


if __name__ == "__main__":
    unittest.main()
