"""Print the reading trial's private Anki filters. Never start, sync or edit Anki."""

import argparse
from contextlib import closing
import html
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
import unicodedata


DEFAULT_COLLECTION = Path.home() / "Library/Application Support/Anki2/User 1/collection.anki2"
KANJI_DECK = "Genki ALL KANJI COMBINED"
VOCAB_DECK = "Genki ALL VOCAB COMBINED"
HAN = r"〇\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f\U00030000-\U000323af"
KANJI = re.compile(f"[{HAN}]")
WORD = re.compile(fr"[{HAN}ぁ-ゖァ-ヺー々]{{1,32}}")
VOCAB_LABEL = re.compile(r"\s*[(（]vocab(?:ulary)?[)）]$", re.I)

# Only rated answers count. The most recent answer is the one with the newest
# review timestamp. Ignore manual schedule changes and use the home deck of
# cards temporarily moved into a filtered deck. Fetch only the front field.
CARDS = """
WITH rated AS (
    SELECT cid, max(id) AS latest, sum(ease >= 3) AS successful
    FROM revlog
    WHERE type BETWEEN 0 AND 3 AND ease BETWEEN 1 AND 4
    GROUP BY cid
)
SELECT coalesce(nullif(c.odid, 0), c.did), f.name,
       substr(n.flds, 1, instr(n.flds || char(31), char(31)) - 1),
       c.type = 2 AND c.queue != -1 AND c.ivl >= 21
           AND r.successful >= 2 AND last.ease >= 3
FROM rated r
JOIN revlog last ON last.id = r.latest
JOIN cards c ON c.id = r.cid
JOIN notes n ON n.id = c.nid
JOIN fields f ON f.ntid = n.mid AND f.ord = 0
"""


def clean_front(value):
    # Ruby shows the reading over the printed word. Keep only the base text.
    value = re.sub(r"<(rt|rp)\b[^>]*>.*?</\1\s*>", "", value, flags=re.I | re.S)
    value = re.sub(r"</?(?:div|br|li|p|h[1-6])\b[^>]*>", " ", value, flags=re.I)
    value = html.unescape(re.sub(r"<[^>]*>", "", value)).strip()
    return unicodedata.normalize("NFC", value)


def filters(db):
    decks = {did: name.split("\x1f")[0] for did, name in
             db.execute("SELECT id, name FROM decks NOT INDEXED")}
    if KANJI_DECK not in decks.values():
        raise ValueError("Genki kanji deck missing. Check the Anki profile.")
    reviewed, known = set(), set()
    for did, field, raw, mature in db.execute(CARDS):
        deck = decks.get(did)
        front = clean_front(raw)
        if deck == KANJI_DECK and field == "Kanji":
            # Both the original notes and KanjiFlow use this field. A compound
            # or a front labelled "Vocab" does not qualify any of its kanji.
            if KANJI.fullmatch(front):
                reviewed.add(front)
                continue
            front = VOCAB_LABEL.sub("", front)
        elif not ((deck in (VOCAB_DECK, "Reading") and field == "Question")
                  or (deck in ("Gaming", "Yomitan") and field == "Kanji")
                  or field in ("Word", "Expression", "Headword", "単語", "見出し語")):
            continue
        if mature:
            # Exact headwords only. Never mine substrings from an example.
            for word in front.split("／"):
                if WORD.fullmatch(word) and KANJI.search(word):
                    known.add(word)
    if not reviewed:
        raise ValueError("No rated single-kanji cards found. Check the Anki profile.")
    return sorted(reviewed), sorted(known)


def file_version(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def read_collection(path, visitor):
    """Run a read-only query against one consistent snapshot of the pinned collection."""
    path = Path(path).expanduser().resolve(strict=True)
    uri = path.as_uri() + "?mode=ro"
    wal = Path(str(path) + "-wal")
    journal = Path(str(path) + "-journal")
    if wal.exists() and wal.stat().st_size:
        if not Path(str(path) + "-shm").exists():
            raise ValueError("Anki WAL is missing its shared index. Retry later.")
        offline = None
    else:
        # SQLite can create WAL sidecars on a read-only open. When Anki is
        # closed, prevent this and discard the result if it opens mid-read.
        offline = file_version(path)
        uri += "&immutable=1"
        if journal.exists():
            raise ValueError("Anki has a pending journal. Retry later.")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
        # Anki declares names with this collation. Some SQLite builds need it
        # even when joining fields by numeric ID and never comparing names.
        db.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) -
                            (a.casefold() < b.casefold()))
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        result = visitor(db)
    if offline and (file_version(path) != offline or journal.exists()
                    or (wal.exists() and wal.stat().st_size)):
        raise ValueError("Anki changed during the read. Retry later.")
    return result


def snapshot(path):
    kanji, known = read_collection(path, filters)
    return {"asOf": time.time_ns() // 1_000_000, "kanji": kanji, "known": known}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", type=Path, default=DEFAULT_COLLECTION)
    args = parser.parse_args()
    try:
        profile = snapshot(args.collection)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Anki reading profile unavailable. {exc}", file=sys.stderr)
        return 1
    print(json.dumps(profile, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
