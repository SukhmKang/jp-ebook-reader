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
from test_book_store import Store, KEY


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
