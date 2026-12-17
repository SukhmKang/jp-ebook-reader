import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

import ocr_glyphs as glyphs


def word(text, x=0, y=0, width=80, height=80):
    return {"text": text, "bounding_box": dict(x=x, y=y, w=width, h=height)}


def page(words, width=80, height=80):
    text = "".join(w["text"] for w in words)
    return dict(width=width, height=height, full_text=text,
                blocks=[dict(text=text, paragraphs=[dict(text=text, words=words)])])


def shape(char):
    # Test the pixel comparisons on machines without a Japanese font, too.
    im = Image.new("L", (80, 80), 255)
    pen = ImageDraw.Draw(im)
    if char in ("靴", "覚"):
        pen.rectangle((4, 4, 75, 75), width=9, outline=0)
    else:
        pen.line((4, 4, 75, 75), width=11, fill=0)
        pen.line((4, 75, 75, 4), width=11, fill=0)
    return im


class GlyphTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "scan.png"

    def run_check(self, data):
        with patch.object(glyphs, "_templates", lambda path, c: [glyphs._ink(shape(c))]):
            return glyphs.correct_glyphs(data, self.path, font_path=self.path)

    def test_symbol_boxes_override_word_geometry_and_strip_private_fields(self):
        shape("鞄").save(self.path)
        prior = dict(word("革"), sense_ranking={"target": "革靴"})
        target = dict(word("靴", width=12), _symbols=[dict(word("靴"), confidence=0.92)])
        next_word = dict(word("を"), sense_ranking={"target": "を"}, _symbols=[word("を")])
        data = page([prior, target, next_word])
        data["full_text"] = "革\n 靴を"
        report = self.run_check(data)
        self.assertEqual(len(report), 1)
        self.assertTrue(report[0]["changed"])
        self.assertEqual(report[0]["confidence"], 0.92)
        self.assertEqual(report[0]["word_index"], 1)
        self.assertEqual(target["text"], "鞄")
        self.assertEqual(data["full_text"], "革\n 鞄を")
        self.assertEqual(data["blocks"][0]["text"], "革鞄を")
        self.assertEqual(data["blocks"][0]["paragraphs"][0]["text"], "革鞄を")
        self.assertNotIn("_symbols", target)
        self.assertNotIn("_symbols", next_word)
        self.assertNotIn("sense_ranking", prior)
        self.assertIn("sense_ranking", next_word)

    def test_vertical_fallback_and_utf16_ranking_offsets(self):
        image = Image.new("L", (80, 240), 255)
        image.paste(shape("靴"), (0, 80))
        image.save(self.path)
        token = dict(word("𠮷鞄を", height=240), sense_ranking={"target": "𠮷"},
                     sense_rankings={"2": {"target": "鞄"}, "3": {"target": "を"}})
        data = page([token], height=240)
        self.assertTrue(self.run_check(data)[0]["changed"])
        self.assertEqual(token["text"], "𠮷靴を")
        self.assertEqual(token["sense_ranking"], {"target": "𠮷"})
        self.assertEqual(token["sense_rankings"], {"3": {"target": "を"}})
        self.assertEqual(self.run_check(data), [])

    def test_comparisons_must_be_decisive_and_text_must_align(self):
        data = page([word("靴")])
        Image.new("L", (80, 80), 255).save(self.path)
        self.assertEqual(self.run_check(data), [])
        Image.blend(shape("靴"), shape("鞄"), 0.5).save(self.path)
        self.assertEqual(self.run_check(data), [])
        shape("鞄").save(self.path)
        data["full_text"] = "別"
        self.assertFalse(self.run_check(data)[0]["changed"])
        self.assertEqual(data["blocks"][0]["text"], "靴")
        self.assertEqual(data["full_text"], "別")

    def test_other_pairs_are_review_only_and_require_low_confidence(self):
        shape("賞").save(self.path)
        for confidence in (0.99, 0.55):
            data = page([dict(word("覚"), _symbols=[dict(word("覚"), confidence=confidence)])])
            result = self.run_check(data)
            if confidence > 0.8:
                self.assertEqual(result, [])
            else:
                self.assertFalse(result[0]["changed"])
                self.assertEqual(result[0]["after"], "賞")
            self.assertEqual(data["full_text"], "覚")

    def test_missing_font_cleanly_abstains_and_discards_symbol_data(self):
        token = dict(word("靴"), _symbols=[word("靴")])
        data = page([token])
        self.assertEqual(glyphs.correct_glyphs(data, self.path, font_path="unavailable.ttf"), [])
        self.assertEqual(token, word("靴"))

    @unittest.skipUnless(glyphs._default_font(), "Japanese print font not installed")
    def test_real_print_keeps_shoes_and_corrects_bag(self):
        font = ImageFont.truetype(str(glyphs._default_font()), 75)
        image = Image.new("L", (88, 176), 255)
        draw = ImageDraw.Draw(image)
        for i, char in enumerate("靴鞄"):
            draw.text((44, 44 + 88*i), char, fill=0, font=font, anchor="mm")
        image.save(self.path)
        data = page([word("靴", width=88, height=88), word("靴", y=88, width=88, height=88)], 88, 176)
        report = glyphs.correct_glyphs(data, self.path)
        self.assertEqual(len(report), 1)
        self.assertEqual(data["full_text"], "靴鞄")
        self.assertEqual(glyphs.correct_glyphs(data, self.path), [])
