"""Read eligibility from the Mac collection. Only AnkiConnect may write notes."""

from contextlib import closing
import html
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import unicodedata

if __package__:
    from . import anki_profile as profile
else:
    import anki_profile as profile


DECK = "Reading"
MODEL = "Simple Model"  # Existing one-way Genki vocabulary template.
TAG = "reader::auto"
FRONT_FIELDS = {"Question", "Front", "Kanji", "Word", "Expression", "Headword", "単語", "見出し語"}
FRONTS = """
SELECT n.id, d.name, f.name, substr(n.flds, 1, instr(n.flds || char(31), char(31)) - 1)
FROM notes n
JOIN cards c ON c.nid = n.id
JOIN decks d ON d.id = coalesce(nullif(c.odid, 0), c.did)
JOIN fields f ON f.ntid = n.mid AND f.ord = 0
"""


def _inventory(db):
    """Include new, suspended and lapsed vocabulary without mining sentence fragments."""
    existing, reading = set(), {}
    for nid, deck, field, raw in db.execute(FRONTS):
        if field not in FRONT_FIELDS:
            continue
        front = unicodedata.normalize("NFKC", profile.clean_front(raw))
        front = re.sub(r"\[[ぁ-ゖァ-ヺー]+\]", "", front).strip()
        if (field == "Kanji" and profile.KANJI.fullmatch(front)
                and deck.split("\x1f")[0] not in (DECK, "Yomitan", "Gaming")):
            continue
        for part in profile.VOCAB_LABEL.sub("", front).split("/"):
            word = part.strip()
            if not profile.WORD.fullmatch(word):
                continue
            existing.add(word)
            if deck == DECK:
                reading[word] = nid
    return existing, reading


def _state(db):
    kanji, known = profile.filters(db)
    existing, reading = _inventory(db)
    return {"kanji": kanji, "known": known, "existing": sorted(existing)}, reading


def _text(value):
    if not isinstance(value, str) or re.search(r"[\x00-\x08\x0b-\x1f]", value):
        raise ValueError("Invalid reading note text")
    # OCR, glosses and titles are plain text, including Anki sound and LaTeX syntax.
    return html.escape(value.strip()).replace("[", "&#91;").replace("]", "&#93;")


def _note(card):
    word = card["term"]
    if (not profile.WORD.fullmatch(word) or not profile.KANJI.search(word)
            or word != unicodedata.normalize("NFKC", word)):
        raise ValueError("Expected a Japanese headword with kanji")
    reading, meaning = _text(card["reading"]), _text(card["meaning"])
    if not reading or not meaning:
        raise ValueError("A reading and definition are required")
    answer = [f'<div lang="ja" style="font-size:1.25em">{reading}</div>',
              f'<div style="margin-top:.45em">{meaning}</div>']
    sentence = card.get("sentence", "").strip()
    if sentence:
        match = re.fullmatch(r"([^【】]*)【([^【】]+)】([^【】]*)", sentence, re.S)
        if not match or match[2] != card["surface"]:
            raise ValueError("Example and highlighted word disagree")
        lead, focus, tail = map(_text, match.groups())
        answer.append('<div lang="ja" style="max-width:29em;margin:1em auto 0;'
                      'font-size:.85em;line-height:1.7;text-align:left">'
                      f'{lead}<b style="background:rgba(223,155,44,.25)">{focus}</b>{tail}</div>')
    book, page = _text(card["book"]), card["page"]
    if not book or type(page) is not int or page < 0:
        raise ValueError("Missing book or invalid page")
    answer.append(f'<div style="margin-top:.9em;opacity:.8;font-size:.65em">{book} · p. {page}</div>')
    return {"deckName": DECK, "modelName": MODEL, "tags": [TAG],
            "fields": {"Question": word, "Answer": "".join(answer)},
            "options": {"allowDuplicate": False}}


class AnkiBridge:
    def _call(self, action, **params):
        # A fixed loopback socket bypasses HTTP proxies and never follows redirects.
        data = json.dumps({"action": action, "version": 6, "params": params}).encode()
        try:
            with closing(HTTPConnection("127.0.0.1", 8765, timeout=30)) as conn:
                conn.request("POST", "/", data, {"Content-Type": "application/json"})
                response = conn.getresponse()
                if response.status != 200:
                    raise RuntimeError("AnkiConnect request failed")
                reply = json.load(response)
        except (OSError, HTTPException, ValueError):
            raise RuntimeError("AnkiConnect unavailable. Retry when Anki is open.") from None
        if (not isinstance(reply, dict) or reply.get("error", True) is not None
                or "result" not in reply):
            raise RuntimeError(f"AnkiConnect rejected {action}")
        return reply["result"]

    def _check_profile(self):
        path = profile.DEFAULT_COLLECTION
        if (self._call("getActiveProfile") != path.parent.name or
                Path(self._call("getMediaDirPath")).resolve() != path.with_suffix(".media").resolve()):
            raise RuntimeError("Anki is using a different profile")

    def check(self):
        self._check_profile()
        fields = self._call("modelFieldNames", modelName=MODEL)
        templates = self._call("modelTemplates", modelName=MODEL)
        if fields != ["Question", "Answer"] or len(templates) != 1:
            raise RuntimeError("Expected the one-way Genki vocabulary model")
        template = next(iter(templates.values()))
        if "{{Question}}" not in template["Front"] or "{{Answer}}" not in template["Back"]:
            raise RuntimeError("Unexpected vocabulary template")
        if self._call("guiReviewActive") is not False:
            raise RuntimeError("Anki review is active. Retry later.")
        return True

    def snapshot(self):
        return profile.read_collection(profile.DEFAULT_COLLECTION, _state)[0]

    def add(self, cards):
        """Return note IDs for Reading only. Reconcile uncertain writes on the next run."""
        batch = {}
        for card in cards:
            batch.setdefault(card["term"], card)
        if not batch:
            return {}
        self.check()
        state, reading = profile.read_collection(profile.DEFAULT_COLLECTION, _state)
        seen, reviewed = set(state["existing"]), set(state["kanji"])
        result = {word: reading[word] for word in batch if word in reading}
        new = {}
        for term, card in batch.items():
            if term in seen:
                continue
            glyphs = set(profile.KANJI.findall(term + card.get("surface", "")))
            if glyphs <= reviewed:
                new[term] = _note(card)
        if not new:
            return result
        if DECK not in self._call("deckNames"):
            self._check_profile()
            self._call("createDeck", deck=DECK)
        self._check_profile()
        ids = self._call("addNotes", notes=list(new.values()))
        if (not isinstance(ids, list) or len(ids) != len(new)
                or any(type(nid) is not int or nid <= 0 for nid in ids)):
            raise RuntimeError("Anki returned incomplete note IDs. Retry to reconcile.")
        saved = profile.read_collection(profile.DEFAULT_COLLECTION, _inventory)[1]
        for term, nid in zip(new, ids):
            if saved.get(term) != nid:
                raise RuntimeError("Reading note not yet verified. Retry to reconcile.")
            result[term] = nid
        return result
