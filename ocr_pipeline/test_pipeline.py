"""Exercise the actual PDF paths with fake Vision and in-memory R2."""
import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import ocr_pipeline as pipeline
from test_book_store import Store, KEY, jev_book


def page(path, _key):
    i = int(path.stem.split("_")[-1])
    with Image.open(path) as image:
        w, h = image.size
    text = "本" + str(i)
    box = dict(x=0, y=0, w=20, h=30)
    word = dict(text=text, bounding_box=box,
                _symbols=[dict(text=c, bounding_box=box, confidence=1) for c in text])
    return dict(width=w, height=h, full_text=text,
                blocks=[dict(text=text, paragraphs=[dict(text=text, words=[word])])])


class PipelineTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.pdf = self.root / "book.pdf"
        self.write_pdf()
        self.cache = self.root / "cache"
        self.local = self.cache / "ocr" / KEY
        self.store = Store()
        stack.enter_context(patch.dict(os.environ, {"GOOGLE_VISION_API_KEY": "fake",
                                                  "R2_BUCKET_NAME": "fake", "OCR_JAPANESE_FONT": ""}))
        self.vision = stack.enter_context(patch.object(pipeline, "ocr_page", side_effect=page))
        stack.enter_context(patch.object(pipeline, "check_tesseract"))
        stack.enter_context(patch("novel_scan.second_read", return_value=[]))
        self.r2 = stack.enter_context(patch.object(pipeline, "make_r2_client", return_value=self.store))
        stack.enter_context(patch.object(pipeline.sys, "stderr", io.StringIO()))
        stack.enter_context(patch.object(pipeline.sys, "stdout", io.StringIO()))

    def write_pdf(self, color="white"):
        images = [Image.new("RGB", (72, 90), c) for c in (color, "red", "gray")]
        images[0].save(self.pdf, format="PDF", save_all=True, append_images=images[1:])

    def scan(self, **options):
        pipeline.run_pipeline(self.pdf, options.pop("dpi", 72), self.cache, False, **options)

    def test_interruption_retries_only_missing_page_and_never_uploads_partial_data(self):
        def fail_middle(path, key):
            if path.stem.endswith("0001"):
                raise pipeline.PageError("temporary failure")
            return page(path, key)

        self.vision.side_effect = fail_middle
        with self.assertRaises(pipeline.PageError):
            self.scan()
        self.assertFalse(self.local.exists())
        self.assertFalse(self.store.writes)
        report = json.loads((self.cache / "reports" / KEY).read_bytes())
        self.assertEqual([item["page"] for item in report["failures"]], [2])
        self.vision.reset_mock()
        self.vision.side_effect = page
        self.scan()
        self.assertEqual(self.vision.call_count, 1)
        self.assertEqual(self.store.writes, [KEY])
        self.assertEqual(self.store.objects[KEY], self.local.read_bytes())
        self.assertNotIn(b"_symbols", self.local.read_bytes())
        self.assertEqual([p["full_text"] for p in json.loads(self.local.read_bytes())["pages"]],
                         ["本0", "本1", "本2"])
        self.scan()
        self.scan(repair_existing=True)
        self.assertEqual(self.vision.call_count, 1)
        self.assertEqual(self.store.writes, [KEY])

    def test_cache_identity_requires_exact_pdf_dpi_and_real_page_count(self):
        fake = self.cache / "pages/book/page_999.jpg"
        fake.parent.mkdir(parents=True)
        fake.write_bytes(b"old scan")
        self.scan(local_only=True)
        self.scan(local_only=True)
        self.assertEqual(self.vision.call_count, 3)
        self.scan(local_only=True, dpi=96)
        self.assertEqual(self.vision.call_count, 6)
        self.write_pdf("green")
        self.scan(local_only=True, dpi=96)
        self.assertEqual(self.vision.call_count, 9)
        self.r2.assert_not_called()

    def test_repair_uses_live_file_preserves_scores_and_advances_revision(self):
        self.scan(local_only=True)
        original = json.loads(self.local.read_bytes())
        original["pages"][1] = None
        ranking = {"target": "本0", "senses": [{"id": "kept"}]}
        original["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]["sense_ranking"] = ranking
        original["sense_reranker"] = {"lookupVersion": 2}
        self.store.objects[KEY] = pipeline.encode(original)
        self.scan(repair_existing=True)
        result = json.loads(self.store.objects[KEY])
        self.assertEqual(result["pages"][0], original["pages"][0])
        self.assertEqual(result["pages"][1]["full_text"], "本1")
        self.assertEqual(result["ocr_revision"], 2)
        self.assertEqual(result["sense_reranker"], original["sense_reranker"])
        self.assertEqual(self.vision.call_count, 3)  # The missing page was checkpointed.
        self.assertEqual(len(self.store.writes), 2)
        self.assertEqual(self.store.objects[self.store.writes[0]], pipeline.encode(original))

    def test_offline_review_does_not_publish_or_modify_input(self):
        self.scan(local_only=True)
        saved = self.local.read_bytes()
        self.vision.reset_mock()
        self.scan(review_json=self.local)
        self.assertEqual(self.local.read_bytes(), saved)
        self.assertEqual(json.loads((self.cache / "review" / KEY).read_bytes()), json.loads(saved))
        self.vision.assert_not_called()
        self.r2.assert_not_called()

    def test_jev_requires_a_budget_and_is_excluded_from_offline_review(self):
        with self.assertRaisesRegex(ValueError, "Jev budget"):
            self.scan(rerank_senses=True)
        with self.assertRaisesRegex(ValueError, "Offline review"):
            self.scan(review_json=self.local, rerank_senses=True, jev_budget=object())
        self.r2.assert_not_called()
        self.vision.assert_not_called()

    def test_force_cannot_silently_drop_existing_predictions(self):
        self.store.objects[KEY] = b'{"sense_reranker":{"lookupVersion":2}}'
        with self.assertRaisesRegex(ValueError, "predictions"):
            pipeline.run_pipeline(self.pdf, 72, self.cache, True)
        self.vision.assert_not_called()
        self.assertFalse(self.store.writes)

    def test_bad_credentials_stop_pending_work(self):
        self.vision.side_effect = pipeline.VisionConfigurationError("invalid")
        with self.assertRaises(pipeline.VisionConfigurationError):
            self.scan(workers=1)
        self.assertEqual(self.vision.call_count, 1)
        self.assertFalse(self.store.writes)

    def test_upload_failure_retains_verified_local_file(self):
        with patch.object(pipeline, "publish_book", side_effect=RuntimeError("R2 unavailable")):
            with self.assertRaisesRegex(RuntimeError, "R2 unavailable"):
                self.scan()
        self.assertTrue(self.local.is_file())
        self.scan()
        self.assertEqual(self.vision.call_count, 3)
        self.assertEqual(self.local.read_bytes(), self.store.objects[KEY])


    def test_audit_then_reader_then_jev_then_replay_the_same_book(self):
        calls = []

        def finish(pages, rows, directory, meter):
            calls.append("visual")
            p = pages[1]
            block = p["blocks"][0]
            para = block["paragraphs"][0]
            p["full_text"] = block["text"] = para["text"] = para["words"][0]["text"] = "鞄"
            rows[1]["novel"]["events"].append(dict(action="fixed", kind="disagreement"))
            return dict(fixed=1)

        def reader(path, *, ranked=False):
            calls.append("after" if ranked else "before")
            self.assertEqual(json.loads(path.read_bytes())["pages"][1]["full_text"], "鞄")
            return dict(boxes=3, rubyBoxes=0, decisions=0)

        def score(path, **kwargs):
            self.assertEqual(json.loads(path.read_bytes())["pages"][1]["full_text"], "鞄")
            calls.append("jev")

        with patch.object(pipeline, "finish", side_effect=finish), \
                patch.object(pipeline, "verify_reader", side_effect=reader), \
                patch("sense_reranker.enrich_ocr_json", side_effect=score):
            self.scan(rerank_senses=True, jev_budget=object())
        self.assertEqual(calls, ["visual", "before", "jev", "after"])
        self.assertEqual(self.store.writes, [KEY])
        self.assertEqual(self.local.read_bytes(), self.store.objects[KEY])
        self.assertNotIn(b'"novel"', self.local.read_bytes())
        self.assertTrue((self.cache / "reports/book.html").is_file())

    def test_visual_or_reader_failure_stops_paid_work_and_publication(self):
        with patch("sense_reranker.enrich_ocr_json") as jev, \
                patch.object(pipeline, "finish", side_effect=RuntimeError("visual budget")):
            with self.assertRaisesRegex(RuntimeError, "visual budget"):
                self.scan(rerank_senses=True, jev_budget=object())
            jev.assert_not_called()
        for after in (False, True):
            with patch("sense_reranker.enrich_ocr_json") as jev, \
                    patch.object(pipeline, "verify_reader", side_effect=(
                        ([dict(boxes=3, rubyBoxes=0)] if after else []) + [RuntimeError("bad routing")])):
                with self.assertRaisesRegex(RuntimeError, "bad routing"):
                    self.scan(rerank_senses=True, jev_budget=object())
                self.assertEqual(jev.call_count, int(after))
        self.assertFalse(self.store.writes)
        self.assertFalse(self.local.exists())

    def test_suspicious_blank_blocks_jev_and_r2_but_has_a_local_preview(self):
        with patch("sense_reranker.enrich_ocr_json") as jev, patch.object(
                pipeline, "audit_page", side_effect=lambda *a: dict(
                    events=[dict(kind="possibly_missing_page", action="review")])):
            with self.assertRaisesRegex(pipeline.PageError, "blank pages"):
                self.scan(rerank_senses=True, jev_budget=object())
            jev.assert_not_called()
            self.assertFalse(self.store.writes)
            self.scan(local_only=True)
            self.assertTrue(self.local.is_file())

    def test_manga_source_is_separate_local_and_never_runs_novel_checks(self):
        with patch.object(pipeline, "audit_page") as audit, patch.object(pipeline, "finish") as finish:
            self.scan(manga_source=True)
            self.assertTrue((self.cache / "manga/source" / KEY).is_file())
            self.assertFalse(self.local.exists())
            self.r2.assert_not_called()
            audit.assert_not_called()
            finish.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Manga source"):
            self.scan(manga_source=True, rerank_senses=True, jev_budget=object())
        self.store.objects[KEY] = b'{"pages":[{"blocks":[{"manga":true}]}]}'
        with self.assertRaisesRegex(ValueError, "manga_pipeline"):
            pipeline.run_pipeline(self.pdf, 72, self.cache, True, rerank_senses=True, jev_budget=object())

    def test_local_review_rejects_paid_vision(self):
        with self.assertRaisesRegex(ValueError, "Offline review"):
            self.scan(vision_meter=object(), review_json=self.local)
        self.r2.assert_not_called()
        self.vision.assert_not_called()

    def test_scored_repairs_cannot_publish_reduced_star_coverage(self):
        self.scan(local_only=True)
        original = json.loads(self.local.read_bytes())
        reference, word = jev_book()
        meta = original["sense_reranker"] = reference["sense_reranker"]
        meta["occurrenceCount"] = 1
        w = original["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]
        w["sense_ranking"] = dict(word["sense_ranking"], target="本")
        self.store.objects[KEY] = pipeline.encode(original)
        with patch.object(pipeline, "audit_page", side_effect=lambda *a: dict(
                events=[dict(kind="column_order", action="fixed")])):
            with self.assertRaisesRegex(pipeline.PageError, "invalidate saved"):
                self.scan(repair_existing=True)
        self.assertFalse(self.store.writes)
        self.assertEqual(json.loads(self.store.objects[KEY]), original)
