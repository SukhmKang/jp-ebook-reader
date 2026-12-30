"""Local word index for Reading. JMdict English + Jiten's Novel/Manga CSVs.

Jiten ranks are CC BY-SA 4.0. See https://jiten.moe/frequency-dictionaries
and https://www.edrdg.org/jmdict/j_jmdict.html for data attribution.
No reading log or Anki data is needed to build this index.
"""
import argparse
import csv
from functools import lru_cache
import json
import os
from pathlib import Path
import sqlite3
import unicodedata


def norm(s):
    return unicodedata.normalize('NFKC', s)


def hira(s):
    return ''.join(chr(ord(c) - 96) if 'ァ' <= c <= 'ヶ' else c for c in norm(s))


def forms(entry):
    for kana in entry['kana']:
        reading = kana['text']
        variants = [norm(k['text']) for k in entry['kanji']
                    if {'*', k['text']} & set(kana['appliesToKanji'])]
        for spelling in variants:
            glosses = []
            for sense in entry['sense']:
                if not ({'*', spelling} & set(sense['appliesToKanji'])
                        and {'*', reading} & set(sense['appliesToKana'])):
                    continue
                gloss = '; '.join(g['text'] for g in sense['gloss'][:3])
                if gloss and gloss not in glosses:
                    glosses.append(gloss)
            if glosses:
                yield spelling, hira(reading), json.dumps([variants, glosses], ensure_ascii=False)


def build(target, dictionary, novel, manga):
    tmp = target.with_suffix('.building')
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    try:
        db.executescript("""
            CREATE TABLE senses(word TEXT, reading TEXT, data TEXT);
            CREATE TABLE ranks(word TEXT, reading TEXT, manga INTEGER, rank INTEGER,
                               PRIMARY KEY(word, reading, manga)) WITHOUT ROWID;
        """)
        with dictionary.open(encoding='utf-8') as stream:
            decoder = json.JSONDecoder()
            for line in stream:
                if line.startswith('{"id"'):
                    db.executemany('INSERT INTO senses VALUES(?,?,?)', forms(decoder.raw_decode(line)[0]))
        db.execute('CREATE INDEX spelling ON senses(word,reading)')
        if db.execute('SELECT count(*) FROM senses').fetchone()[0] < 100000:
            raise ValueError('Unexpected JMdict format')
        for media, filename in enumerate((novel, manga)):
            with filename.open(encoding='utf-8-sig') as f:
                values = ((norm(row['Word']), hira(row['Form']), media, int(row['Rank']))
                          for row in csv.DictReader(f))
                db.executemany("""INSERT INTO ranks VALUES(?,?,?,?)
                    ON CONFLICT DO UPDATE SET rank=min(rank, excluded.rank)""", values)
            if db.execute('SELECT count(*) FROM ranks WHERE manga=?', (media,)).fetchone()[0] < 5000:
                raise ValueError('Incomplete Jiten CSV')
        db.commit()
    finally:
        db.close()
    tmp.replace(target)


class Lexicon:
    def __init__(self, path):
        self.db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)

    @lru_cache(maxsize=4096)
    def entries(self, word):
        entries = {}
        for reading, data in self.db.execute('SELECT reading,data FROM senses WHERE word=?', (norm(word),)):
            variants, senses = json.loads(data)
            entry = entries.setdefault(reading, {'variants': set(), 'senses': []})
            entry['variants'].update(variants)
            entry['senses'].extend(s for s in senses if s not in entry['senses'])
        return entries

    def get(self, key):
        word, reading = key.split('|')
        return self.entries(word).get(hira(reading))

    def compounds(self, prefix, reading):
        # Match both the written prefix and the entire proposed reading.
        # The caller only supplies dictionary words without glob operators.
        return self.db.execute('SELECT DISTINCT word, reading FROM senses WHERE word GLOB ? AND reading=?',
                               (norm(prefix) + '?*', hira(reading)))

    def rank(self, key, manga):
        word, reading = key.split('|')
        row = self.db.execute('SELECT rank FROM ranks WHERE word=? AND reading=? AND manga=?',
                              (norm(word), hira(reading), bool(manga))).fetchone()
        return row[0] if row else None


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('target', 'dictionary', 'novel', 'manga'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.target, args.dictionary, args.novel, args.manga)
