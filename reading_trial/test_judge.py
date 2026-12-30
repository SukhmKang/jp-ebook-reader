"""Synthetic decision responses. Do not use an OpenRouter account."""
from copy import deepcopy
import sqlite3
import unittest
from unittest.mock import Mock, patch

import judge


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.client = Mock()
        self.judge = judge.Judge(self.db, self.client)
        key = patch.object(judge, 'api_key', return_value='fake')
        key.start()
        self.addCleanup(key.stop)

    def test_low_score_and_disagreements_are_held(self):
        for x, y in [(('add',.79), ('add',.95)), (('add',.90), ('skip',.90)),
                     (('r0',.9), ('r1',.9)), (('r0',.9), ('r0',.77))]:
            self.judge.vote = Mock(side_effect=[{'mine':x},{'mine':y}])
            self.assertEqual(self.judge.decide({}, ['a','b'], ['example']), ('hold',None))
        for x,y in [(('s0',.99), ('s1',.85)), (('s0',.55), ('s0',.98)),
                    (('none',.99), ('none',.99))]:
            self.judge.vote = Mock(side_effect=[
                {'mine':('add',.95),'sense':s} for s in [x,y]])
            self.assertEqual(self.judge.decide({}, [], ['a','b']), ('hold',None))

    def test_reversed_orders_are_scored_separately_then_cached(self):
        payloads = []
        def post(url, **kwargs):
            self.assertEqual(url, judge.jev.ENDPOINT)
            payloads.append(deepcopy(kwargs['json']))
            reply = Mock(is_success=True)
            reply.json.return_value = {
                'model':judge.jev.MODEL, 'usage':{'cost':.0001},
                'answers':{'mine':{'type':'choice','choice':'add',
                                   'probabilities':{'add':.90,'hold':.04,'skip':.06}}}}
            return reply
        self.client.post.side_effect = post
        for _ in range(2):
            self.assertEqual(self.judge.decide({'target':'読む'},[],['read']), ('add','read'))
        self.assertEqual(len(payloads),2)
        a,b = [list(p['questions']['mine']['criteria']) for p in payloads]
        self.assertEqual(a,b[::-1])
        self.assertAlmostEqual(self.judge.cost, .0002)

    def test_failure_reserved_and_budget_blocks_more_requests(self):
        self.client.post.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.judge.decide({},[],['read'])
        self.assertEqual(self.db.execute('SELECT cost FROM votes').fetchone()[0], judge.RESERVE)
        with patch.object(judge,'MONTHLY_USD', judge.RESERVE), self.assertRaises(RuntimeError):
            self.judge.decide({},[],['read'])
        self.assertEqual(self.client.post.call_count, 1)

    def test_unoffered_actions_are_rejected(self):
        payload = {'questions': {'q': {'criteria': {'a':'foo','b':'bar'}}}}
        with self.assertRaises(ValueError):
            judge.validate({'model':judge.jev.MODEL, 'answers': {
                'q': {'type':'choice', 'choice':'xyz', 'probabilities':{'xyz':1.}}}}, payload)

    def test_definite_refusals_release_reservation_but_server_failure_does_not(self):
        for status in (401, 402, 403, 429, 503):
            self.client.post.return_value = Mock(is_success=False, status_code=status)
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                self.judge.decide({}, [], ['read'])
            count, = self.db.execute('SELECT count(*) FROM votes').fetchone()
            self.assertEqual(count, int(status == 503))
