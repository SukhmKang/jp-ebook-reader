"""Prose furigana tests using synthetic ink and Google-shaped word boxes."""
import copy
import unittest

from PIL import Image, ImageDraw

from book_store import validate_page
from novel_ruby import confirm_ruby, repair_ruby


def word(text, x, y, w, h):
    return dict(text=text, bounding_box=dict(x=x, y=y, w=w, h=h))


def block(*words):
    text = "".join(w["text"] for w in words)
    result = dict(text=text, paragraphs=[dict(text=text, words=list(words))])
    if len(words) == 1:
        result["bounding_box"] = words[0]["bounding_box"]
    return result


def page(*blocks):
    return dict(width=240, height=320, blocks=list(blocks),
                full_text="\n".join(b["text"] for b in blocks))


def fixture(reading="きょうと", height=80):
    base = block(word("𠮷", 50, 50, 40, 40), word("の", 50, 90, 40, 40),
                 word("京", 50, 130, 40, 40), word("都", 50, 170, 40, 40))
    source = page(base)
    if reading:
        source = page(base, block(word(reading, 94, 130, 18, height)))
    image = Image.new("L", (240, 320), 255)
    for y in range(130, 210, 20):
        ImageDraw.Draw(image).rectangle((95, y + 1, 110, y + 18), fill=0)
    return source, image


class NovelRubyTests(unittest.TestCase):
    def test_attach_across_words_in_utf16_and_replay(self):
        source, image = fixture()
        body = source["blocks"][0]["paragraphs"][0]
        words = copy.deepcopy(body["words"])
        event, = repair_ruby(source, image)
        self.assertEqual(event["action"], "fixed")
        self.assertEqual(source["full_text"], "𠮷の京都")
        self.assertEqual(body["words"], words)
        annotation, = body["ruby"]
        self.assertEqual((annotation["base"], annotation["text"]), ("京都", "きょうと"))
        self.assertEqual((annotation["start"], annotation["end"]), (3, 5))
        self.assertEqual(annotation["bounding_box"], dict(x=95, y=131, w=16, h=78))
        validate_page(source, 0)
        self.assertEqual(repair_ruby(source, image), [])

    def test_partial_word_and_horizontal_caption(self):
        source = page(block(word("の", 40, 150, 30, 30), word("読んだ", 70, 150, 90, 30)),
                      block(word("よ", 70, 134, 22, 13)))
        image = Image.new("RGB", (240, 320), "white")
        ImageDraw.Draw(image).rectangle((72, 134, 92, 146), fill="black")
        event, = repair_ruby(source, image)
        self.assertTrue(event["horizontal"])
        self.assertEqual(event["action"], "fixed")
        item, = source["blocks"][0]["paragraphs"][0]["ruby"]
        self.assertEqual((item["start"], item["end"], item["base"]), (1, 2, "読"))
        validate_page(source, 0)

    def test_clipped_reading_requires_confirmation(self):
        source, image = fixture("きょ", 40)
        original = copy.deepcopy(source)
        event, = repair_ruby(source, image)
        self.assertEqual((event["action"], event["reason"]), ("review", "clipped"))
        self.assertEqual(source, original)
        self.assertFalse(confirm_ruby(source, event, "京都"))
        self.assertFalse(confirm_ruby(source, event, "き"))
        source["blocks"].reverse()  # Reordering leaves the same printed base in place.
        self.assertTrue(confirm_ruby(source, event, "きょうと"))
        self.assertFalse(confirm_ruby(source, event, "きょうと"))
        self.assertEqual(source["full_text"], "𠮷の京都")
        validate_page(source, 0)

    def test_missing_reading_requires_confirmation_and_unchanged_base(self):
        source, image = fixture(None)
        event, = repair_ruby(source, image)
        self.assertEqual(event["reason"], "missing")
        stale = copy.deepcopy(source)
        stale["blocks"][0]["paragraphs"][0]["words"][-1]["bounding_box"]["x"] += 8
        self.assertFalse(confirm_ruby(stale, event, "きょうと"))
        self.assertTrue(confirm_ruby(source, event, "きょうと"))
        self.assertFalse(confirm_ruby(source, event, "キョウト"))
        validate_page(source, 0)

    def test_no_ink_existing_annotations_and_manga_are_untouched(self):
        source, image = fixture()
        original = copy.deepcopy(source)
        self.assertEqual(repair_ruby(source, Image.new("L", image.size, 255)), [])
        self.assertEqual(source, original)
        source["blocks"][0]["manga"] = True
        self.assertEqual(repair_ruby(source, image), [])
        original["blocks"][0]["paragraphs"][0]["ruby"] = [
            dict(start=3, end=4, text="きょう", base="京", confidence=.99,
                 bounding_box=dict(x=95, y=130, w=18, h=40))]
        self.assertEqual(repair_ruby(original, image), [])
        validate_page(original, 0)

    def test_competing_parents_and_detached_blocks_are_review_only(self):
        for index in (0, 1):
            source, image = fixture()
            source["blocks"].append(copy.deepcopy(source["blocks"][index]))
            original = copy.deepcopy(source)
            events = repair_ruby(source, image)
            self.assertTrue(events)
            for event in events:
                self.assertIn(event["reason"], ("ambiguous", "multiple"))
                self.assertFalse(confirm_ruby(source, event, "きょうと"))
            self.assertEqual(source, original)

    def test_adjacent_body_column_is_not_a_reading(self):
        source, image = fixture(None)
        source = page(*source["blocks"], block(word("本物", 92, 130, 40, 80)))
        original = copy.deepcopy(source)
        self.assertEqual(repair_ruby(source, image), [])
        self.assertEqual(source, original)

    def test_confirm_rejects_replaced_source_reading(self):
        source, image = fixture("きょ", 40)
        event, = repair_ruby(source, image)
        changed = page(source["blocks"][0], block(word("だけ", 94, 130, 18, 40)))
        original = copy.deepcopy(changed)
        self.assertFalse(confirm_ruby(changed, event, "きょうと"))
        self.assertEqual(changed, original)
