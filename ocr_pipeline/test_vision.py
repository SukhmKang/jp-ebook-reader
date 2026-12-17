"""Vision request and response handling with no network or retry delays."""

import base64
import io
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import call, patch

import httpx
from PIL import Image

import vision


KEY = "fake-key-must-not-appear-in-logs"


def box(top, bottom, left=0, right=30):
    # Vision omits zero coordinates, including both fields at the origin.
    return {"vertices": [
        {axis: value for axis, value in zip(("x", "y"), point) if value != 0}
        for point in [(left, top), (right, top), (right, bottom), (left, bottom)]
    ]}


def annotation():
    leather = {"text": "革", "boundingBox": box(0, 30), "confidence": 0.98}
    shoe = {"text": "靴", "boundingBox": box(31, 60), "confidence": 0.62}
    compound = {"boundingBox": box(0, 60), "symbols": [leather, shoe]}
    particle = {"boundingBox": box(62, 90), "symbols": [{"text": "を"}]}
    para = {"boundingBox": box(0, 90), "words": [compound, particle]}
    block = {"boundingBox": box(0, 90), "paragraphs": [para]}
    return {"text": "革靴 を\n", "pages": [{"width": 50, "height": 90, "blocks": [block]}]}


def document(data):
    return httpx.Response(200, json={"responses": [{"fullTextAnnotation": data}]})


def blank():
    return httpx.Response(200, json={"responses": [{}]})


class VisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.image = Path(folder.name) / "page_003.png"
        Image.new("L", (50, 90), "white").save(self.image)
        patches = ExitStack()
        self.addCleanup(patches.close)
        self.post = patches.enter_context(patch.object(vision.httpx, "post"))
        self.sleep = patches.enter_context(patch.object(vision.time, "sleep"))
        self.log = patches.enter_context(patch.object(vision.sys, "stderr", new=io.StringIO()))

    def test_japanese_document_preserves_layout_and_symbol_evidence(self):
        self.post.return_value = document(annotation())
        page = vision.ocr_page(self.image, KEY)
        self.post.assert_called_once()
        args, kwargs = self.post.call_args
        self.assertEqual(args[0], vision.VISION_API_URL)
        self.assertNotIn(KEY, args[0])
        self.assertNotIn("params", kwargs)
        self.assertEqual(kwargs["headers"]["X-Goog-Api-Key"], KEY)
        request, = kwargs["json"]["requests"]
        self.assertEqual(base64.b64decode(request["image"]["content"]), self.image.read_bytes())
        self.assertEqual(request["features"], [{"type": "DOCUMENT_TEXT_DETECTION"}])
        self.assertEqual(request["imageContext"]["languageHints"], ["ja"])
        self.assertEqual(page["full_text"], "革靴 を\n")
        block, = page["blocks"]
        para, = block["paragraphs"]
        self.assertEqual(block["text"], "革靴を")
        self.assertEqual(para["text"], block["text"])
        self.assertEqual(block["bounding_box"], dict(x=0, y=0, w=30, h=90))
        self.assertEqual(para["bounding_box"], block["bounding_box"])
        compound, particle = para["words"]
        self.assertEqual(compound["bounding_box"], dict(x=0, y=0, w=30, h=60))
        self.assertEqual(compound["_symbols"], [
            dict(text="革", bounding_box=dict(x=0, y=0, w=30, h=30), confidence=0.98),
            dict(text="靴", bounding_box=dict(x=0, y=31, w=30, h=29), confidence=0.62),
        ])
        self.assertNotIn("_symbols", particle)
        self.sleep.assert_not_called()

    def test_genuine_blank_keeps_image_dimensions(self):
        self.post.return_value = blank()
        self.assertEqual(vision.ocr_page(self.image, KEY),
                         dict(width=50, height=90, full_text="", blocks=[]))
        self.post.assert_called_once()
        self.sleep.assert_not_called()

    def test_timeout_rate_limit_and_inline_service_error_recover(self):
        self.post.side_effect = [
            httpx.ReadTimeout(KEY),
            httpx.Response(429, headers={"Retry-After": "120"}, json={"error": {"code": 429}}),
            httpx.Response(200, json={"responses": [{"error": {"code": 14}}]}),
            document(annotation()),
        ]
        self.assertEqual(vision.ocr_page(self.image, KEY)["full_text"], "革靴 を\n")
        self.assertEqual(self.sleep.call_args_list, [call(1), call(60), call(4)])
        self.assertNotIn(KEY, self.log.getvalue())

    def test_failed_requests_are_bounded_and_do_not_return_empty_pages(self):
        for failure in [httpx.ConnectTimeout(KEY), httpx.Response(503, text=KEY),
                        httpx.Response(200, text="incomplete JSON")]:
            with self.subTest(failure=failure):
                self.post.reset_mock()
                self.sleep.reset_mock()
                self.post.side_effect = [failure] * 4
                with self.assertRaises(vision.PageError) as raised:
                    vision.ocr_page(self.image, KEY)
                self.assertEqual(self.post.call_count, 4)
                self.assertEqual(self.sleep.call_args_list, [call(1), call(2), call(4)])
                self.assertNotIn(KEY, str(raised.exception) + self.log.getvalue())

    def test_bad_keys_abort_the_batch_without_retry_or_key_disclosure(self):
        bad_key = {"code": 400, "message": KEY, "details": [{"reason": "API_KEY_INVALID"}]}
        for response in [
            httpx.Response(401, text=KEY),
            httpx.Response(403, json=[]),
            httpx.Response(400, json={"error": bad_key}),
            httpx.Response(200, json={"responses": [{"error": {"code": 7, "message": KEY}}]}),
        ]:
            with self.subTest(response=response):
                self.post.reset_mock()
                self.post.return_value = response
                with self.assertRaises(vision.VisionConfigurationError) as raised:
                    vision.ocr_page(self.image, KEY)
                self.post.assert_called_once()
                self.sleep.assert_not_called()
                self.assertNotIn(KEY, str(raised.exception) + self.log.getvalue())

    def test_permanent_page_error_stops_just_that_page(self):
        self.post.return_value = httpx.Response(200, json={
            "responses": [{"error": {"code": 3, "message": KEY}}],
        })
        with self.assertRaises(vision.PageError) as raised:
            vision.ocr_page(self.image, KEY)
        self.post.assert_called_once()
        self.sleep.assert_not_called()
        self.assertNotIn(KEY, str(raised.exception) + self.log.getvalue())

    def test_malformed_or_misaligned_responses_never_become_blanks(self):
        data = annotation()
        for response in [
            httpx.Response(200, json=[]),
            httpx.Response(200, json={}),
            httpx.Response(200, json={"responses": []}),
            httpx.Response(200, json={"responses": [None]}),
            httpx.Response(200, json={"responses": [{}, {}]}),
            httpx.Response(200, json={"responses": [{"textAnnotations": []}]}),
            document({}), document({"pages": []}),
            document(dict(data, pages=data["pages"] * 2, text=data["text"] * 2)),
            document(dict(data, text="unrelated text")),
        ]:
            with self.subTest(payload=response.json()):
                self.post.return_value = response
                with self.assertRaises(vision.PageError):
                    vision.ocr_page(self.image, KEY)

    def test_invalid_word_coordinates_do_not_publish(self):
        for bounds in [{"vertices": []}, box(0, 0), box(-1, 60),
                       box(0, 91), box(0, 60, right=51), box(0, 60, left=2.5)]:
            with self.subTest(bounds=bounds):
                data = annotation()
                data["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]["boundingBox"] = bounds
                self.post.return_value = document(data)
                with self.assertRaises(vision.PageError):
                    vision.ocr_page(self.image, KEY)

    def test_invalid_optional_glyph_coordinates_keep_the_valid_word(self):
        for bounds in [{"vertices": []}, box(0, 0), box(31, 100)]:
            with self.subTest(bounds=bounds):
                data = annotation()
                first = data["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]
                first["symbols"][1]["boundingBox"] = bounds
                self.post.return_value = document(data)
                page = vision.ocr_page(self.image, KEY)
                word = page["blocks"][0]["paragraphs"][0]["words"][0]
                self.assertEqual(word["text"], "革靴")
                self.assertNotIn("_symbols", word)
                self.sleep.assert_not_called()
