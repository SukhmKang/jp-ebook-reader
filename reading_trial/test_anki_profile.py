"""Exercise the read-only exporter against isolated, synthetic collections."""

from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

if __package__:
    from .anki_profile import KANJI_DECK, VOCAB_DECK, snapshot
else:
    from anki_profile import KANJI_DECK, VOCAB_DECK, snapshot


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test #1.anki2"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE fields(ntid INTEGER, ord INTEGER, name TEXT);
            CREATE TABLE cards(id INTEGER PRIMARY KEY, nid, did, odid, type, queue, ivl);
            CREATE TABLE notes(id INTEGER PRIMARY KEY, mid, flds);
            CREATE TABLE revlog(id INTEGER PRIMARY KEY, cid, ease, type);
        """)
        decks = [KANJI_DECK, VOCAB_DECK, "Yomitan", "Gaming", "Filtered"]
        self.db.executemany("INSERT INTO decks VALUES (?, ?)", enumerate(decks, 1))
        self.card("読", ratings=[1], state=1, days=0)

    def card(self, front, deck=1, field="Kanji", ratings=(3, 3), state=2, days=21,
             queue=2, home=0, review_type=1):
        db = self.db
        cid = db.execute("INSERT INTO cards(nid, did, odid, type, queue, ivl) "
                         "VALUES (NULL, ?, ?, ?, ?, ?)",
                         (deck, home, state, queue, days)).lastrowid
        db.execute("UPDATE cards SET nid=id WHERE id=?", (cid,))
        db.execute("INSERT INTO fields VALUES (?,0,?)", (cid, field))
        db.execute("INSERT INTO notes VALUES (?, ?, ?)", (cid, cid, front + "\x1f図書館"))
        db.executemany("INSERT INTO revlog(cid, ease, type) VALUES (?, ?, ?)",
                       [(cid, ease, review_type) for ease in ratings])
        db.commit()

    def test_only_individual_kanji_with_a_real_answer_in_genki(self):
        self.card("読")
        self.card("書", ratings=[2], deck=5, home=1, queue=-1)
        self.card("館", ratings=[])
        self.card("図", ratings=[0])
        self.card("食", ratings=[3], review_type=4)
        self.card("学", deck=3)
        self.card("読書")
        self.card("段（Vocab)")
        self.card("<div>残<br>業</div>")
        result = snapshot(self.path)
        self.assertEqual(set(result), {"kanji", "known", "asOf"})
        self.assertLess(abs(result["asOf"] - time.time() * 1000), 3000)
        self.assertEqual(result["kanji"], sorted(["読", "書"]))
        self.assertEqual(result["known"], sorted(["読書", "段", "学"]))

    def test_known_is_mature_vocab_only_without_readings_or_examples(self):
        self.card("<ruby>海<rt>うみ</rt></ruby>", deck=2, field="Question")
        self.card("食べる", deck=3, ratings=[3, 4])
        self.card("魚", deck=4)
        self.card("食べる", deck=4)
        self.card("たべる", deck=2, field="Question")
        self.card("食堂", days=20)
        self.card("食事", ratings=[1, 3])
        self.card("学校", ratings=[3, 3, 2])
        self.card("学生", queue=-1)
        self.card("先生", state=3)
        self.card("読む", deck=5, field="Example")
        self.card("book 本", deck=2, field="Question")
        self.card("本を読む。", deck=2, field="Question")
        self.assertEqual(snapshot(self.path)["known"], sorted(["海", "食べる", "魚"]))

    def test_open_and_closed_collection_readonly(self):
        # A second connection sees committed WAL frames but no pending edits.
        self.card("本")
        self.db.execute("DELETE FROM cards")
        self.assertEqual(snapshot(self.path)["kanji"], sorted(["読", "本"]))
        self.db.close()
        # macOS SQLite may retain a zero-byte WAL on close.
        before = {f: f.read_bytes() for f in self.path.parent.iterdir()}
        self.assertEqual(snapshot(self.path)["kanji"], sorted(["読", "本"]))
        self.assertEqual(before, {f: f.read_bytes() for f in self.path.parent.iterdir()})

    def test_missing_or_wrong_collection_does_not_export_empty_profile(self):
        missing = self.path.with_name("missing")
        with self.assertRaises(FileNotFoundError):
            snapshot(missing)
        self.assertFalse(missing.exists())
        self.db.execute("DELETE FROM decks WHERE id=1")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "deck missing"):
            snapshot(self.path)


if __name__ == "__main__":
    unittest.main()
