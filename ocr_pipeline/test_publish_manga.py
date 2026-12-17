"""Publication must protect the live source and the reviewed layout."""

import hashlib
import tempfile
import unittest
from pathlib import Path

from publish_manga import publish
from test_book_store import KEY, Store, book, encode, jev_book


class MangaPublicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run = Path(folder.name)
        self.ranked = self.run / KEY
        self.candidate = self.run / "candidate" / KEY
        self.candidate.parent.mkdir()
        self.old = encode(book())
        self.digest = hashlib.sha256(self.old).hexdigest()
        self.store = Store(self.old)
        self.summary = dict(full_book=True, book="book", pages=[dict(page=1)])
        (self.run / "summary.json").write_bytes(encode(self.summary))
        (self.run / "inputs.json").write_bytes(encode(dict(source=self.digest, pdf="d" * 64, pages=[1])))
        self.updated, word = jev_book()
        self.updated["ocr_revision"] = 2
        self.updated["pages"][0]["blocks"][0]["manga"] = True
        self.ranked.write_bytes(encode(self.updated))
        del self.updated["sense_reranker"], word["sense_ranking"], word["sense_rankings"]
        self.candidate.write_bytes(encode(self.updated))

    def release(self, **options):
        return publish(self.store, "test", self.run, self.ranked, **options)

    def test_read_only_then_backup_and_verify(self):
        self.release()
        self.assertEqual(self.store.writes, [])
        self.release(apply=True)
        self.release(apply=True)
        backup = f"backups/pre-manga/{self.digest}/{KEY}"
        self.assertEqual(self.store.writes, [backup, KEY])
        self.assertEqual(self.store.objects[backup], self.old)
        self.assertEqual(self.store.objects[KEY], self.ranked.read_bytes())

    def test_requires_unchanged_live_input(self):
        self.store = Store(encode(book("鞄")))
        with self.assertRaisesRegex(ValueError, "original"):
            self.release(apply=True)
        self.assertEqual(self.store.writes, [])

    def test_requires_reviewed_positions(self):
        self.updated["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]["bounding_box"]["w"] = 9
        self.candidate.write_bytes(encode(self.updated))
        with self.assertRaisesRegex(ValueError, "reviewed"):
            self.release(apply=True)
        self.assertEqual(self.store.writes, [])

    def test_rejects_preview_and_unscored_books(self):
        self.ranked.write_bytes(self.candidate.read_bytes())
        with self.assertRaisesRegex(ValueError, "Jev"):
            self.release(apply=True)
        (self.run / "summary.json").write_bytes(encode(dict(self.summary, full_book=False)))
        with self.assertRaisesRegex(ValueError, "complete"):
            self.release(apply=True)
        self.assertEqual(self.store.writes, [])

    def test_new_is_create_only(self):
        with self.assertRaisesRegex(ValueError, "original"):
            self.release(new=True, apply=True)
        self.store = Store()
        with self.assertRaisesRegex(ValueError, "No prior"):
            self.release(apply=True)
        self.release(new=True, apply=True)
        self.assertEqual(self.store.writes, [KEY])
