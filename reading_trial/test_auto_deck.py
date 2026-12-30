"""Synthetic complete worker cycles, no SSH, book downloads, Anki or model calls."""
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

import auto_deck as worker


def event(uid, day, **values):
    value = dict(term='読む', reading='よむ', key='読む|よむ', name=False, manual=False,
                 page=1, book='story', surface='読んだ', ms=1200, explain=False, expanded=False,
                 id=uid, at=1000, day=day)
    return {'id':uid, 'rev':1, 'value':{**value, **values}}


def example(events, home):
    for item in events:
        item.update(text='本を【読んだ】。', sentence='本を【読んだ】。', quality='exact', manga=False)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        worker.schema(self.db)
        worker.save(self.db, [], {}, initialize=True)
        self.lex = Mock()
        entry = {'senses':['to read'], 'variants':{'読む'}}
        self.lex.entries.side_effect = lambda w: {'よむ':entry} if w=='読む' else {}
        self.lex.get.return_value = entry
        self.lex.rank.return_value = 3400
        self.anki = Mock()
        self.anki.snapshot.return_value = {'kanji':['読'], 'existing':[], 'known':[]}
        self.anki.add.return_value = {'読む':568}
        self.judge = Mock()
        self.judge.decide.return_value = 'add','to read'
        self.logs = [{'rows':[event('xyz','2026-12-26')]}, {'rows':[event('xyz','2026-12-27')]}]
        for name, mock in [('fetch_logs', lambda:self.logs), ('attach_passages',example)]:
            p = patch.object(worker,name,mock)
            p.start()
            self.addCleanup(p.stop)

    def run_worker(self, logs=None, apply=True):
        return worker.process(self.db,Path('/unused'),self.lex,self.anki,self.judge,
                              self.logs if logs is None else logs,apply=apply)

    def test_new_day_on_other_device_counts_once(self):
        self.assertEqual(self.run_worker(self.logs[:1])['added'],0)
        self.assertEqual(self.run_worker(apply=False)['selected'],1)
        self.anki.add.assert_not_called()
        self.assertEqual(self.run_worker()['added'],1)
        self.assertEqual(self.run_worker()['added'],0)
        self.logs[1]['rows'].append(event('123','2026-12-29'))
        self.assertEqual(self.run_worker()['added'],0)
        self.anki.add.assert_called_once()
        card=self.anki.add.call_args.args[0][0]
        self.assertEqual((card['meaning'],card['surface']), ('to read','読んだ'))
        facts=self.judge.decide.call_args.args[0]
        for field in ('ms','day','book','id','at','page'):
            self.assertNotIn(field,facts)

    def test_veto_during_inference_prevents_import(self):
        with patch.object(worker,'fetch_logs',return_value=[
                *self.logs, {'rows':[{'id':'exclude:読む|よむ','value':True,'rev':1}]}]):
            with self.assertRaisesRegex(RuntimeError,'Lookups changed'):
                self.run_worker()
        self.anki.add.assert_not_called()
        self.assertEqual(self.run_worker()['added'],1)

    def test_same_day_repeats_cannot_crowd_out_previous_days(self):
        self.logs[1]['rows'].extend(event(str(i),'2026-12-27',at=1100+i) for i in range(20))
        self.assertEqual(self.run_worker()['added'],1)
        self.assertEqual(self.judge.decide.call_args.args[0]['days'],2)

    def test_unavailable_book_is_retried_without_a_new_tap(self):
        def offline(events, home):
            for e in events:
                e['quality'] = 'unavailable'
        now = 10**9
        with patch.object(worker.time, 'time_ns', return_value=now*10**6):
            with patch.object(worker, 'attach_passages', offline):
                self.assertEqual(self.run_worker()['waiting_for_book'], 1)
            self.assertFalse(self.run_worker())
        self.anki.add.assert_not_called()
        later = now + worker.BOOK_RETRY_MS
        with patch.object(worker.time, 'time_ns', return_value=later*10**6):
            self.assertEqual(self.run_worker()['added'], 1)
            self.assertFalse(self.run_worker())

    def test_undo_known_restores_an_unprocessed_word(self):
        veto = {'id':'exclude:読む|よむ','value':True,'rev':1}
        self.logs[0]['rows'].append(veto)
        self.assertFalse(self.run_worker())
        self.judge.decide.assert_not_called()
        veto.update(value=False, rev=2)
        self.assertEqual(self.run_worker()['added'],1)

    def test_model_and_anki_failures_are_retried(self):
        self.judge.decide.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_worker()
        self.judge.decide.side_effect=None
        self.anki.add.side_effect=RuntimeError('Anki closed')
        with self.assertRaises(RuntimeError):
            self.run_worker()
        self.anki.add.side_effect=None
        self.assertEqual(self.run_worker()['added'],1)
        self.assertEqual(self.run_worker()['added'],0)

    def test_no_import_before_initialized_or_while_recent(self):
        with patch.object(worker.time,'time_ns',return_value=1200*1000000):
            self.assertFalse(self.run_worker())
            self.judge.decide.assert_not_called()
        self.db.execute('DELETE FROM settings')
        with self.assertRaises(RuntimeError):
            self.run_worker()

    def test_seed_only_acknowledges_the_reviewed_book_and_revision(self):
        self.db.execute('DELETE FROM settings')
        self.logs[0]['rows'].append(event('other', '2026-12-29', book='second'))
        baseline = [{'rows':list(log['rows'])} for log in self.logs]
        self.logs[1]['rows'][0] = {**self.logs[1]['rows'][0], 'rev':2}
        with patch.object(worker, 'bootstrap', return_value=[]):
            worker.process(self.db, Path('/unused'), self.lex, self.anki, self.judge, self.logs,
                           apply=True, seed=Path('/unused'), book='story', baseline=baseline)
        self.assertEqual(list(self.db.execute('SELECT * FROM processed')), [('0-xyz',1)])
