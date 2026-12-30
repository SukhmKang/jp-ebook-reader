"""Synthetic Anki collection and local API test double. Never contact live Anki."""

from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

if __package__:
    from . import anki_bridge as bridge
else:
    import anki_bridge as bridge


def example(**values):
    return dict(dict(term="読む", reading="よむ", meaning="to read", sentence="本を【読んだ】。",
                     surface="読んだ", book="Novel", page=4), **values)


class AnkiBridgeTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "User 1" / "collection.anki2"
        self.path.parent.mkdir()
        self.enterContext(patch.object(bridge.profile, "DEFAULT_COLLECTION", self.path))
        db = self.db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.create_collation("unicase", lambda a, b: (a > b) - (a < b))
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT COLLATE unicase);
            CREATE TABLE fields(ntid INTEGER, ord INTEGER, name TEXT COLLATE unicase,
                                PRIMARY KEY(ntid, ord)) WITHOUT ROWID;
            CREATE TABLE cards(id INTEGER PRIMARY KEY, nid, did, odid, type, queue, ivl);
            CREATE TABLE notes(id INTEGER PRIMARY KEY, mid, flds);
            CREATE TABLE revlog(id INTEGER PRIMARY KEY, cid, ease, type);
            INSERT INTO fields VALUES(1,0,'Kanji'),(2,0,'Question'),(3,0,'Front'),(4,0,'Word');
        """)
        db.executemany("INSERT INTO decks VALUES (?,?)", enumerate(
            [bridge.profile.KANJI_DECK, "Yomitan", "Filtered", bridge.profile.VOCAB_DECK], 1))
        self.insert("読", reviews=(1,))
        self.calls = []
        self.bridge = bridge.AnkiBridge()
        self.responses = {
            "getActiveProfile": "User 1",
            "getMediaDirPath": str(self.path.with_suffix(".media")),
            "modelTemplates": {"Card": {"Front": "{{Question}}", "Back": "{{Answer}}"}},
            "modelFieldNames": ["Question", "Answer"], "guiReviewActive": False,
        }
        self.bridge._call = self.api

    def insert(self, word, deck=1, model=1, reviews=(), queue=0, home=0):
        nid = self.db.execute("INSERT INTO notes(mid,flds) VALUES (?,?)", (model, word)).lastrowid
        cid = self.db.execute("INSERT INTO cards(nid,did,odid,type,queue,ivl) VALUES (?,?,?,2,?,25)",
                              (nid, deck, home, queue)).lastrowid
        self.db.executemany("INSERT INTO revlog(cid,ease,type) VALUES(?,?,1)", [(cid, r) for r in reviews])
        self.db.commit()
        return nid

    def api(self, action, **params):
        self.calls.append(action)
        if action in self.responses:
            return self.responses[action]
        if action == "deckNames":
            return [row[0] for row in self.db.execute("SELECT name FROM decks")]
        if action == "createDeck":
            self.assertEqual(params, {"deck": "Reading"})
            self.db.execute("INSERT INTO decks VALUES (5, 'Reading')")
            self.db.commit()
            return 5
        if action == "addNotes":
            result = []
            for note in params["notes"]:
                self.assertEqual(note["deckName"], "Reading")
                self.assertEqual(note["modelName"], "Simple Model")
                self.assertEqual(note["tags"], ["reader::auto"])
                self.assertFalse(note["options"]["allowDuplicate"])
                fields = note["fields"]
                result.append(self.insert(fields["Question"] + "\x1f" + fields["Answer"], 5, 2))
            return result
        self.fail(f"Unexpected API call {action}")

    def test_snapshot_includes_unrated_and_suspended_vocabulary(self):
        self.insert("本", reviews=(4,), deck=3, home=1)
        self.insert("学")  # Unreviewed kanji.
        self.insert("読書（Vocab）")
        self.insert("話 (Vocab)")
        self.insert("<ruby>食<rt>た</rt></ruby>べる", 4, 2, queue=-1)
        self.insert("座[すわ]る／立つ", 2, 3)
        self.insert("読む。例文", 2, 3)
        self.api("createDeck", deck="Reading")
        self.insert("今日", 5, 2, reviews=(3, 4))
        state = self.bridge.snapshot()
        self.assertEqual(set(state["kanji"]), {"本", "読"})
        self.assertEqual(set(state["existing"]), {"読書", "話", "食べる", "座る", "立つ", "今日"})
        self.assertEqual(state["known"], ["今日"])

    def test_retries_keep_one_note_and_never_replace_edits(self):
        notes = [example(), example(meaning="other sense")]
        result = self.bridge.add(notes)
        self.assertEqual(list(result), ["読む"])
        self.db.execute("UPDATE notes SET flds=? WHERE id=?", ("読む\x1fPersonal edit", result["読む"]))
        self.db.commit()
        self.assertEqual(self.bridge.add(notes), result)
        self.assertEqual(self.calls.count("addNotes"), 1)
        self.assertEqual(self.calls.count("createDeck"), 1)
        self.assertIn("読む", self.bridge.snapshot()["existing"])

    def test_lost_response_recovers_existing_note_id_without_second_write(self):
        def interrupted(action, **params):
            value = self.api(action, **params)
            if action == "addNotes":
                raise RuntimeError("lost response")
            return value

        self.bridge._call = interrupted
        with self.assertRaisesRegex(RuntimeError, "lost response"):
            self.bridge.add([example()])
        self.assertGreater(self.bridge.add([example()])["読む"], 0)
        self.assertEqual(self.calls.count("addNotes"), 1)

    def test_already_known_and_unreviewed_words_do_not_create_a_deck(self):
        self.insert("読む", deck=2, queue=-1)
        notes = [example(), example(term="読書", sentence=""), example(term="読", surface="読書", sentence="")]
        self.assertEqual(self.bridge.add(notes), {})
        self.assertNotIn("createDeck", self.calls)
        self.assertNotIn("addNotes", self.calls)

    def test_presentation_escapes_external_text_on_the_back(self):
        note = bridge._note(example(meaning='a <b> "[sound:abc]" &', book="<img>",
                                    sentence="前【読んだ】後<script>"))
        self.assertEqual(note["fields"]["Question"], "読む")
        back = note["fields"]["Answer"]
        for expected in ("よむ", "読んだ</b>", "前<b", "&lt;img&gt; · p. 4", "&lt;script&gt;"):
            self.assertIn(expected, back)
        for forbidden in ("<script>", "<img>", "[sound:"):
            self.assertNotIn(forbidden, back)
        self.assertNotIn("<b ", bridge._note(example(sentence=""))["fields"]["Answer"])

    def test_invalid_batch_writes_nothing(self):
        for bad in (example(sentence="【違う】"), example(meaning=""), example(term="よむ"),
                    example(reading=""), example(sentence="【読んだ】【読んだ】")):
            with self.assertRaises(ValueError):
                self.bridge.add([bad])
        self.assertNotIn("createDeck", self.calls)
        self.assertNotIn("addNotes", self.calls)

    def test_wrong_profile_changed_model_or_active_review_blocks_writes(self):
        for name, value in [("getActiveProfile", "Other"), ("getMediaDirPath", "/tmp/other"),
                            ("modelFieldNames", ["Front", "Back"]), ("guiReviewActive", True),
                            ("modelTemplates", {"Card 1": {}, "Card 2": {}})]:
            with patch.dict(self.responses, {name: value}), self.assertRaises(RuntimeError):
                self.bridge.add([example()])
        self.assertNotIn("createDeck", self.calls)
        self.assertNotIn("addNotes", self.calls)

    def test_wrong_destination_fails_readback(self):
        self.responses["addNotes"] = [42]
        with self.assertRaisesRegex(RuntimeError, "not yet verified"):
            self.bridge.add([example()])
