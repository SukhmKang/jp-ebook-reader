"""Offline Reading tests. All passages, profiles, frequency rows and votes are synthetic."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from lexicon import Lexicon, forms
from mining import Gates, alternatives, choose, enlarge, make_card, merge, needed


READ = '読む|よむ'
PART = '休する|きゅうする'
WHOLE = '万事休す|ばんじきゅうす'


def event(key=READ, **changes):
    term, reading = key.split('|')
    data = dict(key=key, term=term, reading=reading, surface='読んだ', book='sample_book',
                page=4, name=False, manual=False, explain=False, expanded=False,
                ms=1000, at=40, day='2026-01-12', quality='exact', manga=False,
                sentence='本を【読んだ】。', text='昨日、本を【読んだ】。', sense='old hint')
    return {**data, **changes}


def row(uid, value, rev=1):
    return dict(id=uid, value=value, rev=rev)


def fragment(**changes):
    return event(PART, surface='休した', sentence='万事【休した】。',
                 text='もう万事【休した】。', **changes)


class Judge:
    def __init__(self, *votes):
        self.votes = iter(votes)
        self.requests = []

    def decide(self, facts, choices, senses):
        self.requests.append((facts, choices))
        decision = next(self.votes)
        if isinstance(decision, tuple):
            return decision
        return decision, senses[0] if decision == 'add' else None


class MiningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'lexicon.db'
        self.writer = sqlite3.connect(path)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            CREATE TABLE senses(word TEXT, reading TEXT, data TEXT);
            CREATE TABLE ranks(word TEXT, reading TEXT, manga INTEGER, rank INTEGER);
        """)
        self.word(READ, 'to read', variants=['読む', '詠む'])
        self.word(PART, 'to rest')
        self.word(WHOLE, 'all is lost')
        self.lex = Lexicon(path)
        self.addCleanup(self.lex.db.close)
        self.addCleanup(self.lex.entries.cache_clear)

    def word(self, key, meaning, variants=None):
        term, reading = key.split('|')
        with self.writer as db:
            db.execute('INSERT INTO senses VALUES (?,?,?)',
                       (term, reading, json.dumps([variants or [term], [meaning]])))
            db.execute('INSERT INTO ranks VALUES (?,?,0,9000)', (term, reading))

    def gates(self, *, reviewed='読万事休', known=(), existing=(), excluded=(), imported=()):
        return Gates(self.lex, dict(kanji=list(reviewed), known=known, existing=existing),
                     set(excluded), imported)

    def test_merge_revisions_retractions_and_vetoes_remain_per_device(self):
        veto = 'exclude:' + READ
        logs = [
            {'rows': [row('1', event(at=41), 2), row('1', event(at=22)),
                      row('2', event()), row('2', None, 2), row(veto, True), row(veto, False, 2)]},
            {'rows': [row('1', event(at=50)), row(veto, True)]},
        ]
        groups, excluded = merge(logs)
        self.assertEqual([e['at'] for e in groups[READ]], [50, 41])
        self.assertEqual(len({e['id'] for e in groups[READ]}), 2)
        self.assertEqual(excluded, {READ})
        self.assertFalse(self.gates(excluded=excluded).allowed(READ, '読んだ'))
        self.assertEqual(merge(logs[:1])[1], set())

    def test_merge_isolates_explanation_taps_and_rejects_ineligible_events(self):
        denied = [dict(ms=999, expanded=True), dict(ms=60000, explain=True, scroll=True),
                  dict(name=True), dict(manual=True), dict(surface='よんだ'),
                  dict(term='よむ', key='よむ|よむ'), dict(term='別'),
                  dict(book=''), dict(page=0)]
        rows = [row(str(i), event(**change)) for i, change in enumerate(denied)]
        rows.append(row('dictionary', event(ms=1000)))
        groups, _ = merge([{'rows': rows}])
        self.assertEqual(list(groups), [READ])
        self.assertEqual([e['ms'] for e in groups[READ]], [1000])
        expanded = row('expanded', event(explain=True, expanded=True))
        self.assertEqual(len(merge([{'rows': [expanded]}])[0][READ]), 1)

    def test_frequency_limits_and_normalized_media_specific_readings(self):
        self.assertEqual([needed(n) for n in (1, 2000, 2001, 5000, 5001, None)],
                         [3, 3, 2, 2, 1, 2])
        with self.writer as db:
            db.execute("INSERT INTO ranks VALUES ('読む','よむ',1,2000)")
        self.assertEqual(self.lex.rank('読む|ﾖﾑ', True), 2000)
        self.assertEqual(self.lex.rank(READ, False), 9000)
        self.assertIsNone(self.lex.rank('読む|どく', True))
        self.assertEqual(self.lex.get('読む|ヨム')['senses'], ['to read'])
        with self.assertRaises(sqlite3.OperationalError):
            self.lex.db.execute('DELETE FROM ranks')

    def test_jmdict_reading_and_sense_restrictions(self):
        item = dict(kanji=[dict(text='一間'), dict(text='別')],
                    kana=[dict(text='ヒトマ', appliesToKanji=['一間'])],
                    sense=[dict(gloss=[dict(text=g)], appliesToKanji=[k], appliesToKana=[r])
                           for g, k, r in [('one room', '*', 'ヒトマ'), ('one room', '一間', '*'),
                                           ('length', '*', 'イッケン'), ('other', '別', '*')]])
        (term, reading, data), = forms(item)
        self.assertEqual((term, reading), ('一間', 'ひとま'))
        self.assertEqual(json.loads(data), [['一間'], ['one room']])

    def test_same_day_on_two_devices_counts_once_and_bad_context_does_not_count(self):
        with self.writer as db:
            db.execute("INSERT INTO ranks VALUES ('読む','よむ',1,2000)")
        first = event(manga=True)
        second = event(manga=True, at=70, day='2026-01-13')
        third = event(manga=True, at=80, day='2026-01-14', quality='ambiguous')
        groups, _ = merge([{'rows': [row('1', first), row('2', second)]},
                           {'rows': [row('1', first), row('2', third)]}])
        self.assertIsNone(choose(self.gates(), Judge(), READ, groups[READ]))
        third['quality'] = 'exact'
        judge = Judge('add')
        card = choose(self.gates(), judge, READ, [third, *groups[READ]])
        self.assertEqual(card['term'], '読む')
        facts, _ = judge.requests[0]
        self.assertEqual(facts['days'], 3)
        self.assertNotIn('ms', facts)
        self.assertNotIn('at', facts)
        self.assertNotIn('page', facts)

    def test_term_and_surface_kanji_aliases_imports_and_exclusions(self):
        for params in [dict(reviewed='本'), dict(existing=['詠む']), dict(known=['読む']),
                       dict(imported=['読む']), dict(excluded={'詠む|よむ'}), dict(existing=['読んだ'])]:
            with self.subTest(params=params):
                self.assertIsNone(choose(self.gates(**params), Judge(), READ, [event()]))
        self.assertFalse(self.gates().allowed(READ, '読み直す'))
        self.assertFalse(self.gates().allowed('読書|どくしょ', '読書'))
        self.assertFalse(self.gates(existing=['きゅうする']).allowed(PART, '休した'))

    def test_card_requires_matching_marked_text_and_a_real_dictionary_sense(self):
        with self.assertRaises(ValueError):
            make_card(READ, 'to read', event(sentence='本を【読んで】。'))
        gates = self.gates()
        for decision in ['hold', 'skip', ('add', 'invented')]:
            self.assertIsNone(choose(gates, Judge(decision), READ, [event()]))
        self.assertEqual(choose(gates, Judge('add'), READ, [event()]), {
            'term': '読む', 'reading': 'よむ', 'meaning': 'to read', 'sentence': '本を【読んだ】。',
            'surface': '読んだ', 'book': 'sample book', 'page': 4})
        self.assertIsNone(choose(gates, Judge(), READ, [event()]))

    def test_inflected_compound_replaces_both_markers_and_requires_a_second_vote(self):
        judge = Judge('r0', 'add')
        card = choose(self.gates(), judge, PART, [fragment()])
        self.assertEqual(card['term'], '万事休す')
        self.assertEqual(card['surface'], '万事休した')
        self.assertEqual(card['sentence'], '【万事休した】。')
        self.assertEqual(card['meaning'], 'all is lost')
        self.assertEqual(judge.requests[1][0]['examples'], ['もう【万事休した】。'])
        self.assertEqual(judge.requests[1][1], [])
        self.assertIsNone(choose(self.gates(), Judge('r0', 'hold'), PART, [fragment()]))
        option, = alternatives(self.lex, PART, fragment())
        with self.assertRaises(ValueError):
            enlarge({**fragment(), 'text': '【休した】。'}, option)
        self.assertIsNone(choose(self.gates(), Judge('r0'), PART,
                                 [{**fragment(), 'text': '【休した】。'}]))

    def test_replacement_rechecks_new_kanji_notes_veto_and_frequency(self):
        for params in [dict(reviewed='休万'), dict(existing=['万事休す']), dict(excluded={WHOLE})]:
            with self.subTest(params=params):
                judge = Judge('r0')
                self.assertIsNone(choose(self.gates(**params), judge, PART, [fragment()]))
                self.assertEqual(len(judge.requests), 1)
        with self.writer as db:
            db.execute("UPDATE ranks SET rank=3000 WHERE word='万事休す'")
        # A second day with the old target must not transfer to the new one.
        self.assertIsNone(choose(self.gates(), Judge('r0'), PART, [
            fragment(), fragment(day='2026-01-13')]))

    def test_mixed_script_compound_needs_a_matching_reading_and_all_written_kanji(self):
        key = '仕立て|したて'
        self.word(key, 'tailoring')
        self.word('仕立て上げる|したてあげる', 'to finish tailoring')
        self.word('仕立て方|したてかた', 'method of tailoring')
        text = '服を【仕立て】あげよう。'
        e = event(key, surface='仕立て', text=text, sentence=text, endings=[['あげる', 'あげよう']])
        self.assertEqual(alternatives(self.lex, key, e),
                         [('仕立て上げる|したてあげる', '仕立てあげよう', 0, 4)])
        self.assertIsNone(choose(self.gates(reviewed='仕立'), Judge('r0'), key, [e]))
        card = choose(self.gates(reviewed='仕立上'), Judge('r0', 'add'), key, [e])
        self.assertEqual(card['sentence'], '服を【仕立てあげよう】。')
