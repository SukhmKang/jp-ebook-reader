"""Synthetic scans, real geometry and fake, metered vision replies. Never use network."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from book_store import validate_page
from manga_vision import Meter
from novel_audit import finish, _apply, _propose
from novel_review import review_html
from novel_scan import _missing, _disagreements, second_read, vertical_page
from novel_vision import compare, parse, BATCH, MODELS


def page():
    words = [{"text": text, "bounding_box": dict(x=50, y=y, w=40, h=38)}
             for y, text in [(10, "𠮷"), (60, "沿"), (160, "靴"), (210, "底")]]
    text = "".join(w["text"] for w in words)
    para = dict(text=text, words=words, ruby=[dict(
        text="くつ", start=3, end=4, base="靴", confidence=.95,
        bounding_box=dict(x=94, y=159, w=17, h=41))])
    return dict(width=600, height=500, full_text=text, blocks=[dict(text=text, paragraphs=[para])])


def image():
    img = Image.new("L", (600, 500), 255)
    pen = ImageDraw.Draw(img)
    for y in (10, 60, 110, 160, 210):
        pen.rectangle((54, y+2, 85, y+34), fill=0)
    pen.rectangle((96, 160, 108, 196), fill=0)  # existing ruby
    pen.rectangle((400, 10, 460, 250), fill=0)  # outside text
    return img


def reply(items, reason="stop"):
    return {"choices": [{"finish_reason": reason, "message": {"content": json.dumps({"items": items})}}]}


class NovelAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def test_missing_ink_and_replacement_combined_keep_ruby_on_utf16_base(self):
        p = page()
        img = image()
        self.assertTrue(vertical_page(p))
        gaps = list(_missing(p, img))
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["target"], [0, 0, 2])
        stats = {}
        differences = list(_disagreements(p, [
            [c, 95, [50, y, 40, 38]] for c, y in zip("𠮷治靴底", (10, 60, 160, 210))
        ], {}, stats))
        self.assertEqual(stats["agreed"], 3)
        events = differences + gaps
        rows = [dict(page=1, novel=dict(events=events))]
        img.save(self.directory / "page_0000.jpg")
        with patch("novel_audit.compare", return_value=[("治", "治"), ("る", "る")]):
            self.assertEqual(finish([p], rows, self.directory, object()), {"fixed": 2})
        validate_page(p, 0)
        self.assertEqual(p["full_text"], "𠮷治る靴底")
        self.assertEqual(p["blocks"][0]["paragraphs"][0]["ruby"][0]["start"], 4)
        self.assertEqual(list(_missing(p, img)), [])

    def test_conflicts_uncertain_size_and_clipped_boxes_do_not_change_words(self):
        p = page()
        img = image()
        gap = next(_missing(p, img))
        rows = [dict(page=1, novel=dict(events=[gap]))]
        img.save(self.directory / "page_0000.jpg")
        with patch("novel_audit.compare", return_value=[("る", "ろ")]):
            self.assertEqual(finish([p], rows, self.directory, object()), {"review": 1})
        self.assertEqual(p["full_text"], "𠮷沿靴底")
        for proposal in (dict(gap, reason="overlap"), dict(gap, ink_width=15)):
            _propose(proposal, "つ")
            self.assertNotIn("proof", proposal)
        for old, new in [("ヘ", "へ"), ("っ", "つ"), ("が", "か")]:
            event = dict(kind="disagreement", before=old, after=new)
            _propose(event, new)
            self.assertNotIn("proof", event)

    def test_do_not_rewrite_a_ruby_base(self):
        p = page()
        event = dict(target=[0, 0, 2], before="靴", after="鞄", action="review")
        _apply(p, [dict(event, bounding_box=dict(x=50, y=160, w=40, h=38))])
        validate_page(p, 0)
        self.assertIn("靴", p["full_text"])

    def test_local_cache_is_image_and_direction_specific(self):
        img = image()
        data = b"level\tpage\n5\t1\t1\t1\t1\t1\t20\t32\t14\t34\t89.4\tx\n"
        with patch("novel_scan.check_tesseract", return_value="v1"), \
                patch("novel_scan.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = data
            for vertical in (True, True, False):
                self.assertEqual(second_read(img, vertical, self.directory), [["x", 89.4, [20, 32, 14, 34]]])
            img.putpixel((0, 0), 0)
            second_read(img, False, self.directory)
            self.assertEqual(run.call_count, 3)
            run.return_value.returncode = 1
            with self.assertRaises(ValueError):
                second_read(img, True, self.directory)

    def test_response_alignment_is_strict(self):
        items = [dict(id=1, text="靴"), dict(id=2, text="鞄")]
        self.assertEqual(parse(reply(items), 2), ["靴", "鞄"])
        for data in (reply(items[:1]), reply(items[::-1]), reply([items[0]]*2),
                     reply(items, "length"), reply([dict(id=True, text="靴"), items[1]])):
            with self.assertRaises(ValueError):
                parse(data, 2)

    def test_visual_budget_and_previously_reserved_requests(self):
        old = Meter(self.directory, .13)
        old.reserve("old", MODELS[0], .12)
        current = Meter(self.directory, .2, per_run=True)
        current.reserve("new", MODELS[0], .12)
        self.assertAlmostEqual(current.spend()["reserved"], .12)
        with self.assertRaises(RuntimeError):
            current.reserve("over", MODELS[1], .18)
        with self.assertRaises(RuntimeError):
            old.reserve("retry", MODELS[0], .12)

    def test_no_further_batches_after_provider_failure(self):
        with patch("novel_vision.read_tiles", side_effect=RuntimeError("provider failed")) as reader:
            with self.assertRaisesRegex(RuntimeError, "provider failed"):
                list(compare([Image.new("L", (20, 20), i) for i in range(BATCH + 1)], Meter(self.directory, 1)))
            self.assertLessEqual(reader.call_count, len(MODELS))

    def test_removing_neighbors_preserves_a_disagreement_without_new_spend(self):
        meter = Meter(self.directory, 1)
        crops = [Image.new("L", (20, 20), i) for i in range(2)]
        with patch("novel_vision.read_tiles", side_effect=[["つ", "た"], ["っ", "た"]]) as reader:
            result = list(compare(crops, meter))
            self.assertEqual(set(result[0]), {"っ", "つ"})
            self.assertEqual(list(compare(crops[:1], meter)), [list(result[0])])
            self.assertEqual(reader.call_count, 2)

    def test_report_escapes_scanned_text(self):
        image().save(self.directory / "page_0000.jpg")
        event = dict(next(_missing(page(), image())), before="<script>X</script>")
        html = review_html([dict(page=1, novel=dict(events=[event]), glyphs=[])], self.directory)
        self.assertIn(b"data:image/png;base64,", html)
        self.assertNotIn(b"<script>", html)
