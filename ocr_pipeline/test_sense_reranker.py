"""Jev book processing with synthetic OCR, real SQLite and no network."""

import asyncio
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import call, patch

import httpx

import jev
import sense_reranker as sr


def book():
    text = "𠮷目"
    word = {"text": text, "bounding_box": {"x": 0, "y": 0, "w": 10, "h": 20},
            "sense_ranking": {"target": "𠮷", "lookupVersion": 2, "senses": [{"id": "old"}]}}
    paragraph = {"text": text, "words": [word]}
    page = {"width": 10, "height": 20, "page_index": 0, "full_text": text,
            "blocks": [{"paragraphs": [paragraph]}]}
    return {"filename": "sample", "page_count": 1, "pages": [page], "ocr_revision": 2,
            "sense_reranker": {"lookupVersion": 2, "occurrenceCount": 1}}


def occurrence(index):
    # charOffset counts Python code points. wordOffset indexes JS UTF-16 units.
    text = "𠮷目"
    return {
        "pageIndex": 0, "blockIndex": 0, "paragraphIndex": 0, "wordIndex": 0,
        "wordOffset": index * 2, "charOffset": index, "context": text,
        "target": text[index], "key": str(index) * 16,
        "candidates": [{"id": "a:1", "text": "first"}, {"id": "a:2", "text": "second"}],
    }


def success(count=1):
    return ([{"id": "a:2", "score": .8, "second": .15} for _ in range(count)], 500, .00001)


def http_error(status, retry=None):
    request = httpx.Request("POST", jev.ENDPOINT)
    headers = {"retry-after": str(retry)} if retry is not None else {}
    response = httpx.Response(status, request=request, headers=headers)
    return httpx.HTTPStatusError("private message", request=request, response=response)


class BatchTests(unittest.TestCase):
    def test_batches_obey_passage_count_and_size(self):
        a, b = occurrence(0), occurrence(1)
        c = dict(a, context="𠮷目だ")
        stream = [json.dumps(x) for x in (a, b, b, c, a)]
        self.assertEqual(list(sr.batches(stream, 2)), [[a, b], [b], [c], [a]])
        a["candidates"][0]["text"] = "x" * 28000
        self.assertEqual(list(sr.batches([json.dumps(a)] * 2, 24)), [[a], [a]])
        a["candidates"][0]["text"] = "x" * 31000
        with self.assertRaises(ValueError):
            list(sr.batches([json.dumps(a)], 1))

    def test_invalid_batch_size_and_nonpositive_or_nonfinite_budgets(self):
        for n in (0, 65):
            with self.subTest(size=n), self.assertRaises(ValueError):
                list(sr.batches([], n))
        for limit in (0, -1, float("inf"), float("nan")):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                sr.Budget(limit)

    def test_parallel_reservations_are_charged_until_settled(self):
        budget = sr.Budget(sr.Budget.reservation * 1.5)
        budget.reserve()
        with self.assertRaises(RuntimeError):
            budget.reserve()
        budget.settle(500, .00001)
        budget.reserve()
        with self.assertRaises(RuntimeError):
            budget.settle(90000, 2 * budget.reservation)


class EnrichmentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "sample.json"
        self.original = sr.encode(book())
        self.source.write_bytes(self.original)
        self.cache = self.root / "cache"
        self.meta = {"lookupVersion": 3, "dictionarySha256": "a" * 64, "model": jev.MODEL}
        self.rows = [occurrence(0), occurrence(1)]
        self.budget = sr.Budget(1)
        self.enterContext(patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic"}))
        self.enterContext(patch("sys.stdout", io.StringIO()))
        self.enterContext(patch.object(sr, "prepare", side_effect=self.prepare))
        self.client = self.enterContext(patch.object(httpx, "AsyncClient"))
        self.send = self.enterContext(patch.object(jev, "send", return_value=success(2)))

    def prepare(self, source, output, **_kwargs):
        self.assertEqual(source.read_bytes(), self.source.read_bytes())
        output.write_text("".join(json.dumps(item) + "\n" for item in [self.meta, *self.rows]))

    def enrich(self, **options):
        kwargs = {"budget": self.budget, "cache_dir": self.cache, "workers": 1}
        return sr.enrich_ocr_json(self.source, **{**kwargs, **options})

    def test_estimate_reads_inputs_without_a_key_or_writes(self):
        os.environ.pop("OPENROUTER_API_KEY")
        totals = self.enrich(budget=None)
        self.assertEqual(totals, {"calls": 1, "decisions": 2,
                                  "tokens": jev.estimate_tokens(jev.build_payload(self.rows))})
        self.assertEqual(self.enrich(budget=None, batch_size=1)["calls"], 2)
        self.client.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse(self.cache.exists())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_single_call_preserves_layout_and_indexes_inside_box(self):
        result = self.root / "output" / self.source.name
        self.send.return_value[0][1]["id"] = None
        self.enrich(destination=result)
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args[2], self.rows)
        self.assertEqual(self.source.read_bytes(), self.original)
        data = json.loads(result.read_bytes())
        self.assertEqual(data["ocr_revision"], 2)
        self.assertEqual(data["sense_reranker"], {
            **self.meta, "modelRevision": jev.MODEL_REVISION, "occurrenceCount": 2, "revision": 1,
        })
        word = data["pages"][0]["blocks"][0]["paragraphs"][0]["words"][0]
        self.assertEqual(word["sense_ranking"], {
            "target": "𠮷", "lookupVersion": 3, "key": "0" * 16,
            "id": "a:2", "score": .8, "second": .15,
        })
        self.assertEqual(set(word["sense_rankings"]), {"2"})
        self.assertIsNone(word["sense_rankings"]["2"]["id"])
        self.assertEqual(word["sense_rankings"]["2"]["target"], "目")

    def test_small_budget_serializes_instead_of_cancelling_inflight_work(self):
        async def send(*_args):
            await asyncio.sleep(.01)
            return success()

        self.send.side_effect = send
        budget = sr.Budget(.004)
        self.enrich(budget=budget, workers=2, batch_size=1)
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(budget.tokens, 1000)
        self.assertEqual(budget.active, 0)

    def test_duplicate_question_in_parallel_batches_is_billed_once(self):
        async def send(*_args):
            await asyncio.sleep(.01)
            return success()

        self.send.side_effect = send
        original = book()
        page = original["pages"][0]
        original["pages"].append(dict(page, page_index=1))
        original["page_count"] = 2
        self.source.write_bytes(sr.encode(original))
        self.rows = [occurrence(0), dict(occurrence(0), pageIndex=1)]
        self.enrich(workers=2, batch_size=1)
        self.send.assert_awaited_once()
        data = json.loads(self.source.read_bytes())
        self.assertEqual(data["sense_reranker"]["occurrenceCount"], 2)
        for page in data["pages"]:
            word = page["blocks"][0]["paragraphs"][0]["words"][0]
            self.assertEqual(word["sense_ranking"]["id"], "a:2")

    def test_partial_success_preserves_original_and_resume_only_bills_missing_work(self):
        self.send.side_effect = [success(), http_error(401)]
        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            self.enrich(batch_size=1)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.send.await_count, 2)
        self.send.reset_mock(side_effect=True)
        self.send.return_value = success()
        fresh = sr.Budget(1)
        self.enrich(budget=fresh)
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args[2], [self.rows[1]])
        self.assertEqual((fresh.cost, fresh.tokens), (.00001, 500))
        self.send.reset_mock()
        self.enrich()
        self.send.assert_not_called()

    def test_cache_key_covers_context_candidate_identity_hints_and_dictionary(self):
        self.enrich()
        self.rows = self.rows[:1]
        self.send.return_value = success()
        for field, value in [("context", "𠮷目がある"), ("reading", "ヨシ"), ("pos", "名詞"),
                             ("key", "c" * 16), ("candidates", [{"id": "a:3", "text": "first"},
                                                                {"id": "a:2", "text": "second"}])]:
            self.rows[0][field] = value
            self.send.reset_mock()
            self.enrich()
            self.send.assert_awaited_once()
        self.meta["dictionarySha256"] = "b" * 64
        self.send.reset_mock()
        self.enrich()
        self.send.assert_awaited_once()

    def test_budget_does_not_assume_timeout_was_free(self):
        budget = sr.Budget(sr.Budget.reservation)
        self.send.side_effect = httpx.ReadTimeout("timeout")
        with patch.object(asyncio, "sleep"), self.assertRaisesRegex(RuntimeError, "budget"):
            self.enrich(budget=budget)
        self.send.assert_awaited_once()
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_retry_delay_and_attempt_ceiling(self):
        self.send.side_effect = [http_error(429, 10), http_error(503),
                                 httpx.ConnectTimeout("timeout"), http_error(500)]
        with patch.object(asyncio, "sleep") as sleep, self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self.enrich()
        self.assertEqual(sleep.await_args_list, [call(10), call(2), call(4)])
        self.assertEqual(self.send.await_count, 4)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_invalid_answers_leave_book_intact_and_do_not_checkpoint_partial_batch(self):
        for invalid in [
            {"id": "missing", "score": .9, "second": .1},
            {"id": "a:2", "score": 1, "second": .2},
            {"id": "a:2", "score": True, "second": 0},
            {"id": "a:2", "score": .2, "second": .3},
            {"id": "a:2", "score": float("nan"), "second": 0},
            {"id": "a:2", "score": .9},
        ]:
            self.send.return_value = ([success()[0][0], invalid], 500, .00001)
            with self.subTest(answer=invalid), self.assertRaises(ValueError):
                self.enrich()
            self.assertEqual(self.send.await_args.args[2], self.rows)
            self.assertEqual(self.source.read_bytes(), self.original)
        self.send.return_value = success()
        with self.assertRaisesRegex(ValueError, "Missing Jev"):
            self.enrich()
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_cached_invalid_answer_is_never_saved_back_to_book(self):
        self.enrich()
        original = self.source.read_bytes()
        with closing(sqlite3.connect(self.cache / "decisions.sqlite3")) as db, db:
            db.execute("UPDATE decisions SET answer = '{}'")
        self.send.reset_mock()
        with self.assertRaises(ValueError):
            self.enrich()
        self.send.assert_not_called()
        self.assertEqual(self.source.read_bytes(), original)

    def test_reject_invalid_inputs_without_replacing_book(self):
        for kw in [{"workers": 0}, {"workers": 17}, {"batch_size": 0}]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.enrich(**kw)
        self.meta["lookupVersion"] = 2
        with self.assertRaises(ValueError):
            self.enrich()
        self.meta["lookupVersion"] = 3
        self.rows.clear()
        with self.assertRaises(ValueError):
            self.enrich()
        self.send.assert_not_called()
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_out_of_bounds_word_offset_stops_publication(self):
        self.rows[1]["wordOffset"] = 3
        with self.assertRaises(ValueError):
            self.enrich()
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_concurrent_edit_is_preserved(self):
        changed = sr.encode(dict(book(), ocr_revision=3))

        async def update(*_args):
            self.source.write_bytes(changed)
            return success(2)

        self.send.side_effect = update
        with self.assertRaisesRegex(RuntimeError, "Input OCR changed"):
            self.enrich()
        self.assertEqual(self.source.read_bytes(), changed)
