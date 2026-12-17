"""Offline tests for reconstruction, paid-response validation and storage boundaries."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from book_store import validate_page, _same_source
from manga_layout import rebuild, regions, reading_lines, text, _common_ruby, _separate_rows
from manga_pipeline import page_numbers
from manga_review import write_review
from manga_vision import Meter, parse_items, transcribe, MODEL


def word(t, x, y, w=20, h=20):
    return {"text": t, "bounding_box": dict(x=x, y=y, w=w, h=h)}


def page(*groups):
    def paragraph(words):
        return {"words": words, "text": "".join(w["text"] for w in words)}
    return dict(width=200, height=200, full_text="".join(w["text"] for g in groups for w in g),
                blocks=[dict(paragraphs=[paragraph(g)]) for g in groups])


def item(*lines, ruby=None, i=1):
    return dict(id=i, lines=list(lines), ruby=ruby or [])


IMG = Image.new("L", (200, 200), 255)
ONE = [{"kind": "speech", "box": [1000, 1000, 8000, 8000], "score": .95}]


class ReconstructionTests(unittest.TestCase):
    def test_afterword_reads_whole_upper_tier_before_lower(self):
        words = [word(char, x, top + 20 * i) for x in (0, 40, 80, 120)
                 for top, char in ((0, "上"), (260, "下")) for i in range(10)]
        lines = reading_lines(words, False)
        self.assertEqual([text(line) for line in lines], ["上"*10]*4 + ["下"*10]*4)
        # An ordinary vertical column spanning that gap prevents a split.
        words.extend(word("中", 160, y) for y in range(0, 460, 20))
        self.assertEqual(len(reading_lines(words, False)), 5)

    def test_join_split_bicycle_and_keep_source(self):
        p = page([word("車", 60, 30)], [word("自転", 90, 30, h=41)])
        p["blocks"][0]["paragraphs"][0]["words"][0]["sense_ranking"] = {"target": "車"}
        saved = copy.deepcopy(p)
        result, detail = rebuild(p, IMG, ONE, lambda s: set())
        self.assertEqual(result["full_text"], "自転車")
        self.assertTrue(result["blocks"][0]["manga"])
        self.assertEqual(p, saved)
        self.assertNotIn("sense_ranking", str(result))
        self.assertEqual(detail["regions"][0]["source"], "車自転")

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for panel cuts")
    def test_break_interleaved_google_paragraph(self):
        p = page([word("お前", 90, 20, h=40), word("お茶", 90, 125, h=40), word("知ってる", 60, 20, h=72)])
        detections = [dict(ONE[0], box=[2500, 500, 6000, 4800]), dict(ONE[0], box=[2400, 6000, 6400, 9400])]
        result, _ = rebuild(p, IMG, detections, lambda s: set())
        self.assertEqual(result["full_text"], "お前知ってる\nお茶")

    def test_horizontal(self):
        p = page([word("水", 30, 30), word("曜日", 55, 30, w=43)])
        result, _ = rebuild(p, IMG, ONE, lambda s: set())
        self.assertEqual(result["full_text"], "水曜日")

    def test_empty_page_and_detector_duplicate(self):
        self.assertEqual(rebuild(page(), IMG, [], lambda s: set())[0]["blocks"], [])
        self.assertEqual(regions(ONE + [dict(ONE[0], kind="free", score=.74)]), ONE)

    def test_unverified_text_and_wrong_input_rejected(self):
        p = page([word("靴", 60, 30)])
        result, detail = rebuild(p, IMG, ONE, lambda s: set(), [item("鞄")], [item("靴")])
        self.assertEqual(result["full_text"], "靴")
        self.assertIn("transcript-disagreement", detail["regions"][0]["issues"])
        with self.assertRaises(ValueError):
            rebuild(p, IMG, ONE, lambda s: set(), [])
        with self.assertRaises(ValueError):
            rebuild(p, IMG.resize((50, 100)), ONE, lambda s: set())

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for projection")
    def test_missing_column_needs_pixels_and_agreement(self):
        data = [item("死者だ")]
        im = IMG.copy()
        ImageDraw.Draw(im).rectangle((76, 34, 94, 100), fill=0)
        missing, _ = rebuild(page(), IMG, ONE, lambda s: set(), data, data)
        self.assertEqual(missing["full_text"], "")
        recovered, _ = rebuild(page(), im, ONE, lambda s: set(), data, data)
        self.assertEqual(recovered["full_text"], "死者だ")

    def test_caption_truncated_in_neighbor(self):
        boxes = [dict(ONE[0], box=[2000, 1000, 5000, 3000]), dict(ONE[0], box=[2000, 2100, 8400, 3100])]
        rows = [item("最終直線", "残り1,00"), item("残り1,000メートル", i=2)]
        reduced, left, right = _separate_rows(boxes, rows, rows)
        self.assertEqual(reduced[0]["box"][-1], 2100)
        self.assertEqual(left[0]["lines"], ["最終直線"])
        self.assertEqual(left, right)
        self.assertEqual(len(rows[0]["lines"]), 2)
        self.assertEqual(_separate_rows(boxes, rows, None)[0], boxes)

    def test_compound_ruby_is_one_printed_reading(self):
        self.assertEqual(list(_common_ruby([["左回", "ひだりまわ"]], [["左", "ひだり"], ["回", "まわ"]])),
                         [("左回", "ひだりまわ")])
        self.assertEqual(list(_common_ruby([["河", "がわ"]], [["河", "かわ"]])), [])

    def test_ruby_in_own_block_uses_utf16_and_invalidates_old_decisions(self):
        p = page([word("𠮷", 80, 25), word("地面", 80, 45, h=40)],
                 [word("じめん", 102, 46, w=9, h=38)])
        result, _ = rebuild(p, IMG, ONE, lambda s: {"じめん"} if s == "地面" else set())
        self.assertEqual(result["full_text"], "𠮷地面")
        a = result["blocks"][0]["paragraphs"][0]["ruby"][0]
        self.assertEqual((a["start"], a["end"]), (2, 4))
        saved = copy.deepcopy(result)
        for patch_data in [dict(start=1), dict(base="水"), dict(confidence=2), dict(text="<script>"),
                           dict(bounding_box=dict(x=199, y=0, w=3, h=3))]:
            a.update(patch_data)
            with self.assertRaises(ValueError):
                validate_page(result, 0)
            a.update(saved["blocks"][0]["paragraphs"][0]["ruby"][0])
        a.update(text="ちめん")
        self.assertFalse(_same_source({"pages": [result]}, {"pages": [saved]}))


class WorkflowTests(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(page_numbers("1,3-4,3", 4), [1, 3, 4])
        self.assertEqual(page_numbers(None, 2), [1, 2])
        for spec in ("0", "5", "1,", "3-1", "-4"):
            with self.assertRaises(ValueError):
                page_numbers(spec, 4)

    def test_labels_must_not_shift(self):
        for rows in [[], [item("本", i=2)], [item("本", ruby=[["本"]])]]:
            with self.assertRaises(ValueError):
                parse_items(json.dumps(dict(items=rows)), 1)

    def test_split_bad_sheet_before_assigning(self):
        class Fake:
            calls = 0
            def request(self, payload):
                self.calls += 1
                content = json.dumps(dict(items=[item(str(self.calls))]))
                return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
        self.assertEqual([r["lines"] for r in transcribe([IMG, IMG], Fake())], [["2"], ["3"]])

    def test_bad_singleton_is_flagged_without_losing_source_or_shifting_next_crop(self):
        class Fake:
            replies = iter([("length", []), ("stop", [item("文" * 199)]), ("stop", [item("次")])])

            def request(self, payload):
                reason, items = next(self.replies)
                content = json.dumps(dict(items=items))
                return {"choices": [{"finish_reason": reason, "message": {"content": content}}]}

        bad, good = transcribe([IMG, IMG], Fake())
        self.assertEqual(bad["lines"], [])
        self.assertEqual(good["lines"], ["次"])
        source = page([word("靴", 60, 30)])
        result, report = rebuild(source, IMG, ONE, lambda s: set(), [bad], [item("鞄")])
        self.assertEqual(result["full_text"], "靴")
        self.assertIn("invalid-transcript", report["regions"][0]["issues"])

    def test_reservation_survives_interruption(self):
        with tempfile.TemporaryDirectory() as temp:
            Meter(temp, .15).reserve("failed", MODEL, .12)
            with self.assertRaisesRegex(RuntimeError, "budget"):
                Meter(temp, .15).reserve("retry", MODEL, .12)
            with self.assertRaises(ValueError):
                Meter(temp, 101)

    def test_retry_reserves_again_and_caches_success(self):
        import os
        import sqlite3
        import httpx
        reply = httpx.Response(200, json={"model": MODEL, "usage": {"cost": .02}})
        with (tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, OPENROUTER_API_KEY="test"),
              patch("manga_vision._request", side_effect=[TimeoutError(), reply]) as post):
            meter = Meter(temp, .5)
            payload = dict(model=MODEL)
            self.assertEqual(meter.request(payload), reply.json())
            meter.cache_only = True
            self.assertEqual(meter.request(payload), reply.json())
            self.assertEqual(post.call_count, 2)
            with sqlite3.connect(meter.db) as db:
                self.assertEqual(db.execute("select sum(nano), sum(paid) from calls").fetchone(),
                                 (140000000, 1))

    def test_cache_only_and_no_untrusted_html(self):
        with tempfile.TemporaryDirectory() as temp, patch("manga_vision._request") as post:
            meter = Meter(temp, 1)
            meter.cache_only = True
            with self.assertRaisesRegex(RuntimeError, "No request"):
                transcribe([IMG], meter)
            post.assert_not_called()
            html = write_review(Path(temp), [{"name": "</script><script>alert(1)</script>"}])
            self.assertNotIn("<script>alert", html.read_text())


if __name__ == "__main__":
    unittest.main()
