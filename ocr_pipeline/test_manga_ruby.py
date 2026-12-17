"""Small, offline fixtures for manga furigana extraction."""

import copy
import unittest

from manga_ruby import detect_ruby


def word(text, x, y, w, h):
    return {"text": text, "bounding_box": {"x": x, "y": y, "w": w, "h": h}}


def page(*blocks):
    return {"blocks": [{"paragraphs": [{"words": list(words)}]} for words in blocks]}


def readings(base):
    return {"逢魔時": {"おうまがとき"}, "東京": {"とうきょう", "とうけい"},
            "十五": {"じゅうご"}, "後続": {"こうぞく"}, "集団": {"しゅうだん"},
            "目": {"め"}, "時々": {"ときどき"}}.get(base, set())


class RubyTests(unittest.TestCase):
    def test_across_blocks_keeps_original_objects_and_printed_spelling(self):
        top = word("東", 80, 20, 40, 40)
        bottom = word("京", 80, 61, 40, 40)
        first = word("トウ", 123, 22, 18, 30)
        last = word("キョウ", 124, 54, 18, 46)
        source = page([last, bottom], [top], [first])
        original = copy.deepcopy(source)
        item, = detect_ruby(source, readings)
        self.assertEqual(source, original)
        self.assertIs(item["words"][0], first)
        self.assertIs(item["words"][1], last)
        self.assertIs(item["parents"][0], top)
        self.assertIs(item["parents"][1], bottom)
        self.assertEqual((item["text"], item["base"]), ("トウキョウ", "東京"))
        self.assertEqual(item["bounding_box"], {"x": 123, "y": 22, "w": 19, "h": 78})
        self.assertGreaterEqual(item["confidence"], .95)

    def test_three_parent_boxes_in_same_block(self):
        # Layout observed on Takemitsu 3, PDF page 84.
        source = page([word("おうまがとき", 2104, 302, 25, 195),
                       word("逢", 2032, 299, 69, 67), word("魔", 2032, 362, 69, 70),
                       word("時", 2032, 427, 69, 68)])
        item, = detect_ruby(source, readings)
        self.assertEqual(item["base"], "逢魔時")
        self.assertGreaterEqual(item["confidence"], .95)

    def test_horizontal_reading_above_and_full_or_half_width(self):
        base = word("時々", 10, 50, 80, 40)
        ruby = word("ﾄｷﾄﾞｷ", 10, 30, 80, 18)
        item, = detect_ruby(page([base], [ruby]), readings)
        self.assertGreaterEqual(item["confidence"], .95)
        self.assertEqual(item["text"], "ﾄｷﾄﾞｷ")
        self.assertEqual(item["bounding_box"], ruby["bounding_box"])
        self.assertEqual(detect_ruby(page([base], [word("ときどき", 10, 91, 80, 18)]), readings), [])

    def test_two_adjacent_readings_require_complete_agreement(self):
        base = [word("後続", 30, 50, 50, 100), word("集団", 30, 150, 50, 100)]
        ruby = [word("こうぞく", 84, 50, 21, 100), word("しゅうだん", 84, 150, 21, 100)]
        items = detect_ruby(page(base, ruby), readings)
        self.assertEqual([item["base"] for item in items], ["後続", "集団"])
        self.assertTrue(all(item["confidence"] >= .95 for item in items))
        ruby[1]["text"] = "じゅうだん"
        self.assertFalse(any(item["confidence"] >= .95 for item in detect_ruby(page(base, ruby), readings)))

    def test_unknown_names_and_author_readings_are_only_for_review(self):
        # 十五 has a nonstandard katakana reading in Tokyo These Days 3, p87.
        source = page([word("トーゴー", 2170, 325, 23, 106)], [word("十五", 2114, 326, 47, 104)])
        for lookup in (readings, lambda base: set()):
            item, = detect_ruby(source, lookup)
            self.assertEqual(item["text"], "トーゴー")
            self.assertLess(item["confidence"], .95)
        # Slightly less precise geometry is only sufficient with language evidence.
        source = page([word("東京", 30, 50, 50, 100)], [word("とうきょう", 85, 60, 20, 100)])
        self.assertEqual(detect_ruby(source, lambda base: set()), [])
        self.assertGreaterEqual(detect_ruby(source, readings)[0]["confidence"], .95)

    def test_no_fuzzy_reading_or_substring_match(self):
        for text in ("とうきよう", "とうきょ", "とうきょうに", "とうきょー", "とうぎょう", "ー"):
            with self.subTest(text=text):
                source = page([word("東京", 10, 20, 50, 100)], [word(text, 64, 20, 22, 100)])
                self.assertFalse(any(item["confidence"] >= .95 for item in detect_ruby(source, readings)))

    def test_isolated_single_kana_requires_small_print(self):
        base = word("目", 10, 50, 50, 50)
        self.assertEqual(len(detect_ruby(page([base, word("め", 65, 63, 22, 24)]), readings)), 1)
        self.assertEqual(detect_ruby(page([base, word("め", 65, 50, 22, 50)]), readings), [])

    def test_reject_dialogue_wrong_side_bad_alignment_and_non_kana(self):
        base = word("東京", 100, 80, 50, 100)
        for other in (word("とうきょう", 158, 80, 48, 100), word("とうきょう", 158, 130, 23, 100),
                      word("とうきょう", 68, 80, 22, 100), word("とうきょう", 189, 80, 23, 100),
                      word("とうきょう", 155, 80, 0, 100), word("トウ京", 155, 80, 23, 100),
                      word("ABC", 155, 80, 23, 100)):
            with self.subTest(other=other):
                self.assertEqual(detect_ruby(page([base], [other]), readings), [])
        self.assertEqual(detect_ruby(page(), readings), [])

    def test_ambiguous_duplicate_boxes_do_not_consume_either_word(self):
        base = word("東京", 100, 80, 50, 100)
        kana = word("とうきょう", 155, 80, 22, 100)
        for extra in (base, kana):
            self.assertEqual(detect_ruby(page([base], [kana], [copy.deepcopy(extra)]), readings), [])


if __name__ == "__main__":
    unittest.main()
