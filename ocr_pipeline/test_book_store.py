"""Offline publication tests. The in-memory object store enforces R2 preconditions."""

import hashlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from botocore.exceptions import ClientError

import jev
from book_store import count_decisions, head_etag, is_book_key, publish_book, validate_book, validate_page

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compress_r2_jsons
from ocr_pipeline import upload_to_r2, r2_object_exists


KEY = "book.json"


def book(text="靴", revision=1):
    box = {"x": 0, "y": 0, "w": 10, "h": 12}
    word = {"text": text, "bounding_box": box, "sense_ranking": {"target": text}}
    paragraph = {"text": text, "words": [word], "bounding_box": box}
    block = {"paragraphs": [paragraph], "bounding_box": box, "text": text}
    page = {"width": 10, "height": 12, "page_index": 0, "full_text": text, "blocks": [block]}
    return {"filename": "book", "page_count": 1, "pages": [page], "ocr_revision": revision,
            "sense_reranker": {"lookupVersion": 2}, "dpi": 150}


def jev_book():
    data = book("𠮷目")
    data["sense_reranker"] = {
        "lookupVersion": 3, "model": jev.MODEL, "modelRevision": jev.MODEL_REVISION,
        "dictionarySha256": "f" * 64, "revision": 2, "occurrenceCount": 2,
    }
    word = data["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]
    word["sense_ranking"] = {
        "lookupVersion": 3, "key": "a" * 16, "target": "𠮷",
        "id": "1:2", "score": .94, "second": .04,
    }
    word["sense_rankings"] = {"2": dict(word["sense_ranking"], key="b" * 16, target="目", id=None)}
    return data, word


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def failure(code):
    return ClientError({"Error": {"Code": str(code)}}, "FakeOperation")


class Store:
    def __init__(self, original=None):
        self.objects = {} if original is None else {KEY: original}
        self.writes = []

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise failure(404)
        return {"ETag": '"' + hashlib.md5(self.objects[Key]).hexdigest() + '"'}

    def get_object(self, Bucket, Key, IfMatch=None):
        metadata = self.head_object(Bucket, Key)
        if IfMatch and IfMatch != metadata["ETag"]:
            raise failure(412)
        return {**metadata, "Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None, **kwargs):
        if IfNoneMatch == "*":
            if Key in self.objects:
                raise failure(412)
        elif IfMatch:
            if self.head_object(Bucket, Key)["ETag"] != IfMatch:
                raise failure(412)
        else:
            raise AssertionError("Unconditional write")
        self.writes.append(Key)
        self.objects[Key] = Body


class ValidationTests(unittest.TestCase):
    def test_only_root_book_keys(self):
        for invalid in ["jmdict.json", "jmdict-v4.json", "backups/old/book.json",
                        "../bad.json", "a\\b.json", ".json", "book.pdf", "manifest.json", None]:
            self.assertFalse(is_book_key(invalid))
        self.assertTrue(is_book_key("日本語 01.json"))

    def test_accept_true_blank_pages_and_legacy_exports(self):
        validate_page({"width": 2, "height": 2, "full_text": "", "blocks": []}, 3)
        data = book()
        del data["ocr_revision"]
        del data["pages"][0]["page_index"]
        data["pages"][0]["full_text"] += "\n"
        validate_book(data, KEY)

    def test_invalid_book_and_page_shapes_never_publish(self):
        data = book()
        page = data["pages"][0]
        mismatch = book()
        mismatch["pages"][0]["blocks"][0]["text"] = "鞄"
        for invalid in [
            dict(data, filename="other"), dict(data, page_count=2), dict(data, pages=[None]),
            dict(data, ocr_revision=-1), dict(data, pages=[dict(page, page_index=1)]),
            dict(data, pages=[dict(page, full_text="鞄")]), dict(data, pages=[dict(page, width=9)]),
            mismatch, dict(data, confidence=float("nan")),
        ]:
            client = Store()
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                publish_book(client, "bucket", KEY, encode(invalid), expected_etag=None)
            self.assertEqual(client.writes, [])


class JevValidationTests(unittest.TestCase):
    def test_count_includes_in_box_abstentions_and_allows_adjusted_ocr_repairs(self):
        data, word = jev_book()
        validate_book(data, KEY)
        self.assertEqual(count_decisions(data), 2)
        del word["sense_ranking"]
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            validate_book(data, KEY)
        data["sense_reranker"]["occurrenceCount"] = count_decisions(data)
        self.assertEqual(count_decisions(data), 1)
        validate_book(data, KEY)

    def test_invalid_metadata_cannot_replace_an_existing_book(self):
        client = Store(encode(jev_book()[0]))
        etag = head_etag(client, "bucket", KEY)
        for change in [
            {"lookupVersion": 4}, {"lookupVersion": 2}, {"model": "different"},
            {"modelRevision": "other"}, {"dictionarySha256": "z" * 64},
            {"dictionarySha256": None}, {"revision": 0}, {"revision": 1}, {"revision": True},
            {"occurrenceCount": 3}, {"occurrenceCount": 2.0}, {"occurrenceCount": None},
        ]:
            data, _ = jev_book()
            data["sense_reranker"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                publish_book(client, "bucket", KEY, encode(data), expected_etag=etag,
                             require_same_ocr=True)
        self.assertEqual(client.writes, [])

    def test_malformed_jev_decisions_never_publish(self):
        client = Store()
        for change in [
            {"lookupVersion": 2}, {"key": "x" * 16}, {"key": None},
            {"target": ""}, {"id": " "}, {"id": False}, {"score": True},
            {"second": None}, {"second": -1}, {"second": .2}, {"score": .01},
            {"score": .91, "second": 0},
        ]:
            data, word = jev_book()
            word["sense_rankings"]["2"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                publish_book(client, "bucket", KEY, encode(data), expected_etag=None)
        data, word = jev_book()
        del word["sense_ranking"]["id"]
        with self.assertRaises(ValueError):
            publish_book(client, "bucket", KEY, encode(data), expected_etag=None)
        self.assertEqual(client.writes, [])

    def test_in_box_offsets_are_positive_canonical_utf16_boundaries(self):
        for offset in ("0", "1", "3", "-1", "02", "not-a-number"):
            data, word = jev_book()
            word["sense_rankings"] = {offset: word["sense_rankings"]["2"]}
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "offset"):
                validate_book(data, KEY)

    def test_upgrading_legacy_book_keeps_layout_and_preserves_old_bytes(self):
        old = encode(book("𠮷目"))
        client = Store(old)
        data, _ = jev_book()
        publish_book(client, "bucket", KEY, encode(data),
                     expected_etag=head_etag(client, "bucket", KEY), require_same_ocr=True)
        self.assertEqual(client.objects[client.writes[0]], old)
        self.assertEqual(client.objects[KEY], encode(data))


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.original = encode(book())
        self.updated = encode(book("鞄", 2))
        self.client = Store(self.original)
        self.etag = head_etag(self.client, "bucket", KEY)

    def publish(self, content):
        publish_book(self.client, "bucket", KEY, content, expected_etag=self.etag)

    def test_create_only_if_absent_and_propagate_permission_errors(self):
        empty = Store()
        self.assertIsNone(head_etag(empty, "bucket", KEY))
        publish_book(empty, "bucket", KEY, self.updated, expected_etag=None)
        with self.assertRaises(ClientError):
            publish_book(empty, "bucket", KEY, self.original, expected_etag=None)
        with patch.object(empty, "head_object", side_effect=failure(403)), self.assertRaises(ClientError):
            head_etag(empty, "bucket", KEY)

    def test_backup_exact_remote_bytes_before_replacement_and_allow_noop(self):
        self.publish(self.original)
        self.assertEqual(self.client.writes, [])
        self.publish(self.updated)
        backup, live = self.client.writes
        self.assertEqual(live, KEY)
        self.assertTrue(backup.startswith("backups/"))
        self.assertEqual(self.client.objects[backup], self.original)
        self.assertEqual(self.client.objects[KEY], self.updated)

    def test_existing_backup_is_verified_and_never_overwritten(self):
        key = f"backups/ocr/{hashlib.sha256(self.original).hexdigest()}/{KEY}"
        self.client.objects[key] = b"incomplete"
        with self.assertRaisesRegex(RuntimeError, "readback"):
            self.publish(self.updated)
        self.assertFalse(self.client.writes)
        self.client.objects[key] = self.original
        self.publish(self.updated)
        self.assertEqual(self.client.writes, [KEY])

    def test_race_after_backup_does_not_clobber_newer_export(self):
        original_put = self.client.put_object

        def competing_put(**options):
            if options["Key"] == KEY:
                self.client.objects[KEY] = b"concurrent update"
            original_put(**options)

        with patch.object(self.client, "put_object", competing_put), self.assertRaises(ClientError):
            self.publish(self.updated)
        self.assertEqual(self.client.objects[KEY], b"concurrent update")

    def test_bad_backup_or_unverified_live_writes_raise(self):
        for corrupt_live in (False, True):
            self.client = Store(self.original)
            original_put = self.client.put_object

            def corrupt_put(**options):
                original_put(**options)
                if (options["Key"] == KEY) == corrupt_live:
                    self.client.objects[options["Key"]] = b"bad upload"

            with patch.object(self.client, "put_object", corrupt_put), self.assertRaises(RuntimeError):
                self.publish(self.updated)
            if not corrupt_live:
                self.assertEqual(self.client.objects[KEY], self.original)

    def test_no_revision_or_ranking_loss_or_page_erasure(self):
        unranked = book()
        del unranked["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]["sense_ranking"]
        blank = book()
        blank["pages"][0].update(full_text="", blocks=[])
        for bad in [book(revision=0), dict(book(), sense_reranker={"lookupVersion": 1}), unranked, blank]:
            with self.assertRaises(ValueError):
                self.publish(encode(bad))
        self.assertFalse(self.client.writes)

    def test_compaction_preserves_metadata_and_all_prediction_formats(self):
        old = book()
        old["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]["sense_rankings"] = {"1": {"id": 42}}
        compact = compress_r2_jsons.strip_ocr(old)
        validate_book(compact, KEY)
        self.assertEqual(compact["ocr_revision"], 1)
        self.assertEqual(compact["sense_reranker"], old["sense_reranker"])
        block = compact["pages"][0]["blocks"][0]
        self.assertNotIn("bounding_box", block)
        self.assertEqual(block["paragraphs"][0]["words"], old["pages"][0]["blocks"][0]["paragraphs"][0]["words"])

    def test_legacy_upload_requires_current_ocr_even_after_compaction(self):
        self.assertTrue(r2_object_exists(self.client, "bucket", KEY))
        with self.assertRaisesRegex(ValueError, "differs from R2"):
            upload_to_r2(self.client, "bucket", KEY, encode(book("鞄")))
        self.assertFalse(self.client.writes)
        compact = encode(compress_r2_jsons.strip_ocr(book()))
        upload_to_r2(self.client, "bucket", KEY, compact)
        self.assertEqual(self.client.objects[KEY], compact)


if __name__ == "__main__":
    unittest.main()
