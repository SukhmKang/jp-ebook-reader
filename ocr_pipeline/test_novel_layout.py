import unittest
from copy import deepcopy

from book_store import validate_page
from novel_layout import repair_layout


def column(x, *, text="本" * 17 + "。", y=20):
    words = [{"text": c, "bounding_box": {"x": x, "y": y + i * 20, "w": 20, "h": 20}}
             for i, c in enumerate(text)]
    return {"text": text, "words": words}


def block(*paragraphs):
    return {"paragraphs": list(paragraphs), "text": "".join(p["text"] for p in paragraphs)}


def page(*blocks):
    return {"width": 240, "height": 400, "blocks": list(blocks),
            "full_text": "\n".join(p["text"] for b in blocks for p in b["paragraphs"])}


class NovelLayoutTests(unittest.TestCase):
    def unchanged(self, doc):
        before = deepcopy(doc)
        self.assertEqual(repair_layout(doc), [])
        self.assertEqual(doc, before)

    def test_reorder_whole_vertical_blocks_only_and_keep_header(self):
        header = block(column(12, text="1", y=0))
        header["paragraphs"][0]["words"][0]["bounding_box"]["h"] = 9
        right = block(column(180, text="大" * 17 + "。"), column(145))
        left = block(column(75, text="小" * 17 + "。"))
        middle = block(column(110))
        doc = page(header, left, right, middle)
        self.assertEqual([e["kind"] for e in repair_layout(doc)], ["column_order"])
        self.assertEqual(doc["blocks"], [header, right, middle, left])
        validate_page(doc, 0)
        self.unchanged(doc)

    def test_rejoin_split_passage_in_and_between_blocks_preserving_taps(self):
        right = column(180, text="𠮷" + "あ" * 16 + "気")
        right["ruby"] = [{"base": "𠮷", "text": "よし", "start": 0, "end": 2,
                          "confidence": .99, "bounding_box": {"x": 201, "y": 20, "w": 9, "h": 19}}]
        middle = column(145, text="付けば" + "本" * 15)
        middle["ruby"] = [{"base": "付", "text": "づ", "start": 0, "end": 1,
                           "confidence": .99, "bounding_box": {"x": 166, "y": 20, "w": 9, "h": 19}}]
        left, stop = column(110), column(75)
        expected = deepcopy(right["words"] + middle["words"] + left["words"])
        doc = page(block(right, middle), block(left, stop))
        self.assertEqual([e["kind"] for e in repair_layout(doc)], ["column_wrap", "column_wrap"])
        self.assertEqual(doc["blocks"][0]["paragraphs"], [right])
        self.assertEqual(doc["blocks"][1]["paragraphs"], [stop])
        self.assertEqual(right["words"], expected)
        self.assertIn("気付けば", right["text"])
        self.assertEqual([(r["start"], r["end"]) for r in right["ruby"]], [(0, 2), (19, 20)])
        self.assertEqual(right["bounding_box"], {"x": 110, "y": 20, "w": 90, "h": 360})
        self.assertEqual(doc["blocks"][1]["bounding_box"]["w"], 20)
        validate_page(doc, 0)
        self.unchanged(doc)

    def test_respect_indents_dialogue_and_missing_columns(self):
        start = column(180, text="あ" * 18)
        for other in (column(145, y=40, text="次" * 16 + "。"),
                      column(145, text="「" + "次" * 16 + "」")):
            self.unchanged(page(block(start, other, column(110), column(75))))
        self.unchanged(page(block(start, column(110), column(75), column(40))))
        self.unchanged(page(block(column(180, text="日" * 15), column(145), column(110))))

    def test_skip_sparse_manga_horizontal_and_staggered_text(self):
        left, right, middle = block(column(75)), block(column(145)), block(column(110))
        self.unchanged(page(left, right))
        self.unchanged(page(left, dict(right, manga=True), middle))
        self.unchanged(page(left, right, middle, block(column(40, y=230, text="ら" * 8))))
        for b in [left, right, middle]:
            for i, w in enumerate(b["paragraphs"][0]["words"]):
                box = w["bounding_box"]
                box.update(x=i * 12, y=box["x"], w=11, h=12)
        self.unchanged(page(left, right, middle))

    def test_do_not_guess_across_overlapping_runs_or_detached_readings(self):
        outer = block(column(180), column(110))
        inner = block(column(145))
        self.unchanged(page(inner, outer, block(column(75))))
        ruby = block(column(155, text="よみ"))
        for w in ruby["paragraphs"][0]["words"]:
            w["bounding_box"]["w"] = 9
        self.unchanged(page(block(column(110)), ruby, block(column(180)), inner))

    def test_return_detached_ends_to_their_original_column(self):
        for first in [True, False]:
            with self.subTest(first=first):
                if first:
                    fragment = block(column(145, text="それ"))
                    host = block(column(180), column(145, y=60, text="本" * 15 + "。"), column(110))
                    doc = page(fragment, host)
                    expected = "それ" + "本" * 15 + "。"
                else:
                    host = block(column(180), column(145, text="本" * 16), column(110))
                    fragment = block(column(145, y=340, text="る。"))
                    doc = page(host, fragment)
                    expected = "本" * 16 + "る。"
                self.assertEqual([e["kind"] for e in repair_layout(doc)], ["column_fragment"])
                self.assertEqual(doc["blocks"], [host])
                self.assertEqual(host["paragraphs"][1]["text"], expected)
                validate_page(doc, 0)
                self.unchanged(doc)

    def test_do_not_insert_over_ink_across_gaps_or_into_ruby(self):
        right = block(column(180), column(145, text="本" * 16), column(110))
        self.unchanged(page(right, block(column(145, y=320, text="る。"))))
        self.unchanged(page(right, block(column(145, y=365, text="ね"))))
        right["paragraphs"][1]["ruby"] = [
            {"base": "本", "text": "ほん", "start": 0, "end": 1,
             "confidence": .98, "bounding_box": {"x": 166, "y": 20, "w": 9, "h": 19}}]
        self.unchanged(page(right, block(column(145, y=340, text="る。"))))
