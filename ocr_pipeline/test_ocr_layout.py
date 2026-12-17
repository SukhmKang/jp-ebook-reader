import unittest
from copy import deepcopy

from ocr_layout import repair_layout


def word(text, y, x=100, h=None):
    return {"text": text, "bounding_box": {"x": x, "y": y, "w": 20, "h": h or 20 * len(text)}}


def page(words, full=None):
    text = "".join(w["text"] for w in words)
    return {"full_text": full if full is not None else text, "blocks": [
        {"text": text, "paragraphs": [{"text": text, "words": words}]},
    ]}


def repeated():
    return [word("ここ", 0), word("です", 40), word("か", 80), word("?", 100),
            word("ですか", 41, 101), word("?", 101, 101), word("次", 125)]


class LayoutTests(unittest.TestCase):
    def check(self, source, expected, removed=0, reordered=0):
        self.assertEqual(repair_layout(source), {"removed": removed, "reordered": reordered})
        block = source["blocks"][0]
        para = block["paragraphs"][0]
        self.assertEqual(block["text"], expected)
        self.assertEqual(para["text"], expected)
        self.assertEqual("".join(source["full_text"].split()), expected)
        self.assertEqual("".join(w["text"] for w in para["words"]), expected)
        self.unchanged(source)
        return para["words"]

    def unchanged(self, source):
        before = deepcopy(source)
        self.assertEqual(repair_layout(source), {"removed": 0, "reordered": 0})
        self.assertEqual(source, before)

    def test_preserves_new_continuation_and_original_whitespace(self):
        source = page(repeated(), " ここ ですか?\nですか? 次\n")
        self.check(source, "ここですか?次", removed=2)
        self.assertEqual(source["full_text"], " ここ ですか? 次\n")

    def test_ellipsis_normalization_only_affects_matching(self):
        for left, right in [("･･･", "......"), ("…", "⋯⋯"), ("••", "・・"), ("···", "…")]:
            with self.subTest(left=left, right=right):
                words = [word("また", 0), word(left, 40, h=20), word("ね", 60),
                         word("また", 0), word(right, 40, h=20), word("ね", 60)]
                self.check(page(words), "また" + left + "ね", removed=3)

    def test_choose_complete_second_pass_when_dots_continue(self):
        words = [word("でも", 0, 140), word("待て", 0), word("よ", 40), word("･･･", 60, h=20),
                 word("待て", 0), word("よ", 40), word("......", 60, h=42)]
        result = self.check(page(words, "でも\n待てよ･･･\n待てよ......"), "でも待てよ......", removed=3)
        self.assertIs(result[-1], words[-1])

    def test_move_only_the_run_that_continuously_fills_a_gap(self):
        words = [word(c, i * 20) for i, c in enumerate("なった。次になった。")]
        misplaced = words[:1] + words[4:] + words[1:4]
        result = self.check(page(misplaced), "なった。次になった。", reordered=3)
        self.assertEqual(result, words)
        misplaced[-1]["bounding_box"]["y"] = 81
        self.unchanged(page(misplaced))
        misplaced[-1]["bounding_box"]["y"] = 60
        misplaced[-2]["bounding_box"]["x"] = 50
        self.unchanged(page(misplaced))

    def test_full_column_rotation_requires_long_continuous_column(self):
        text = "あいうえおかきくけこさしすせそたちつてとなにぬねの"
        words = [word(c, i * 20) for i, c in enumerate(text)]
        first, second = words[:10], words[10:]
        source = page(second + first, "\n" + text[10:] + "\n" + text[:10] + "\n")
        result = self.check(source, text, reordered=10)
        self.assertEqual(result, words)
        self.assertEqual(source["full_text"], "\n" + text + "\n")
        self.unchanged(page(words[4:8] + words[:4]))
        second[0]["bounding_box"]["y"] += 30
        self.unchanged(page(second + first))

    def test_unchanged_spans_retain_rankings_across_edits(self):
        words = repeated()
        words[3]["sense_ranking"] = {"target": "?ですか"}
        words[6]["sense_ranking"] = {"target": "次"}
        result = self.check(page(words), "ここですか?次", removed=2)
        self.assertNotIn("sense_ranking", result[3])
        self.assertEqual(result[-1]["sense_ranking"], {"target": "次"})

    def test_in_box_rankings_use_utf16_offsets(self):
        words = [word("文字", 0), word("𠮷山", 40), word("文字", 0), word("𠮷山", 40), word("！", 80)]
        words[1]["sense_rankings"] = {"0": {"target": "𠮷"}, "2": {"target": "山文"}}
        result = self.check(page(words), "文字𠮷山！", removed=2)
        self.assertEqual(result[1]["sense_rankings"], {"0": {"target": "𠮷"}})

    def test_never_edit_blanks_uncertain_geometry_or_mismatched_text(self):
        for source in (None, {}, {"blocks": []}, {"blocks": [{"paragraphs": []}]},
                       page([]), page(repeated(), "違う文章")):
            self.unchanged(source)
        invalid = repeated()
        del invalid[3]["bounding_box"]
        self.unchanged(page(invalid))
        bad = page(repeated())
        bad["blocks"][0]["text"] += "余"
        self.unchanged(bad)
        for tail in [[word("です", 0, 130), word("か", 40, 130)],
                     [word("です", 60), word("か", 100)],
                     [word("です", 0), word("ね", 40)]]:
            self.unchanged(page([word("です", 0), word("か", 40)] + tail))


if __name__ == "__main__":
    unittest.main()
