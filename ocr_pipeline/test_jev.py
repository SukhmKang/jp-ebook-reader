"""Synthetic inputs and an in-process transport. No external calls or credentials."""

import json
import unittest

import httpx

import jev


def sample(start=1):
    return {
        "context": "𠮷目が痛い。針の目だ。",
        "charOffset": start,
        "target": "目",
        "reading": "メ",
        "pos": "名詞",
        "candidates": [{"id": "a:1", "text": "目【め】 eye"},
                       {"id": "a:2", "text": "目【め】 hole of a needle"}],
        "filename": "private-filename.pdf",
        "pageIndex": 12345,
    }


def answer(first=.75, second=.05, none=.20, choice="s0"):
    return {
        "type": "choice", "choice": choice,
        "probabilities": {"none": none, "s1": second, "s0": first},
    }


def response():
    return {
        "model": "typesafe/jev-1.16-20261216",
        "answers": {"q0": answer()},
        "usage": {"input_tokens": 400, "output_tokens": 35, "cost": 0.0000084},
    }


class JevProtocolTests(unittest.TestCase):
    def test_pronoun_guidance_is_limited_to_relevant_questions(self):
        pronoun = dict(sample(), context="あれを取って", target="あれ", charOffset=0,
                       reading="アレ", pos="代名詞", candidates=[
                           {"id": "b:1", "text": "あれ (pn, uk) that thing"},
                           {"id": "b:2", "text": "あれ (pn) specific euphemism"}])
        prompt = jev.build_payload([pronoun])["questions"]["q0"]["instructions"]
        self.assertIn("indirectly naming an object", prompt)
        self.assertNotIn("euphemism", jev.build_payload([sample()])["questions"]["q0"]["instructions"])

    def test_marks_both_occurrences_in_code_points_and_shares_only_the_text(self):
        payload = jev.build_payload([sample(), sample(8)])
        self.assertEqual(payload["state"], sample()["context"])
        self.assertEqual(payload["model"], "typesafe/jev-1.16")
        first, second = payload["questions"].values()
        self.assertIn("𠮷【目】が", first["instructions"])
        self.assertIn("character 2", first["instructions"])
        self.assertIn("針の【目】だ", second["instructions"])
        self.assertIn("メ", second["instructions"])
        self.assertIn("名詞", second["instructions"])
        self.assertEqual(first["type"], "choice")
        self.assertEqual(first["criteria"].keys(), {"s0", "s1", "none"})
        self.assertNotIn("private-filename", json.dumps(payload))
        self.assertNotIn("a:1", json.dumps(payload))
        self.assertIsInstance(jev.estimate_tokens(payload), int)
        self.assertGreater(jev.estimate_tokens(payload), jev.estimate_tokens(jev.build_payload([sample()])))

    def test_invalid_input_is_rejected_before_posting(self):
        bad_rows = [
            {"context": "別の文"}, {"charOffset": 2}, {"charOffset": True}, {"charOffset": -1},
            {"target": ""}, {"candidates": []}, {"candidates": sample()["candidates"] * 2},
            {"candidates": [{"id": "id", "text": " "}]},
            {"candidates": [{"id": str(i), "text": "option"} for i in range(255)]},
        ]
        for patch in bad_rows:
            with self.subTest(field=list(patch)), self.assertRaises(ValueError):
                jev.build_payload([sample(), {**sample(), **patch}])
        with self.assertRaises(ValueError):
            jev.build_payload([])

    def test_response_order_is_irrelevant_and_abstention_contributes_to_margin(self):
        data = {"answers": {
            "q1": answer(.05, .95, 0, "s1"), "q0": answer(), "q2": answer(.1, .25, .65, "none"),
        }}
        self.assertEqual(jev.parse_response(data, [sample(), sample(8), sample()]), [
            {"id": "a:1", "score": .75, "second": .20},
            {"id": "a:2", "score": .95, "second": .05},
            {"id": None, "score": .65, "second": .25},
        ])

    def test_rejects_missing_unknown_or_invalid_choices(self):
        for item in [
            None, {"type": "refusal"}, answer(choice="s1"), answer(choice="unexpected"),
            answer(first=True, second=0, none=0), answer(.9, .8, 0),
            answer(1.1, -.1, 0), answer(float("nan")), answer("0.75"),
            {**answer(), "probabilities": {"s0": .95, "s1": .05}},
            {**answer(), "probabilities": {"s0": .95, "s1": .05, "none": 0, "extra": 0}},
        ]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                jev.parse_response({"answers": {"q0": item}}, [sample()])
        for answers in [None, {}, {"q1": answer()}, {"q0": answer(), "q1": answer()}]:
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                jev.parse_response({"answers": answers}, [sample()])


class JevTransportTests(unittest.IsolatedAsyncioTestCase):
    async def send(self, handler):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await jev.send(client, "synthetic-key", [sample()])

    async def test_charges_come_from_provider_usage(self):
        def handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "https://openrouter.ai/api/v1/decisions")
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-key")
            self.assertEqual(json.loads(request.content), jev.build_payload([sample()]))
            return httpx.Response(200, json=response())

        results, tokens, cost = await self.send(handler)
        self.assertEqual(results[0]["id"], "a:1")
        self.assertEqual((tokens, cost), (400, 0.0000084))

    async def test_rejects_missing_cost_wrong_model_or_malformed_json(self):
        for patch in [
            {"usage": None}, {"usage": {"input_tokens": 10}},
            {"usage": {"input_tokens": True, "cost": 0}}, {"usage": {"input_tokens": 2, "cost": -1}},
            {"model": "typesafe/jev-1.14"},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                await self.send(lambda _: httpx.Response(200, json={**response(), **patch}))
        with self.assertRaises(ValueError) as caught:
            await self.send(lambda _: httpx.Response(200, text="private response"))
        self.assertNotIn("private", str(caught.exception))

    async def test_status_and_transport_failures_are_safe_to_report(self):
        with self.assertRaises(httpx.HTTPStatusError) as caught:
            await self.send(lambda _: httpx.Response(429, text="synthetic-key"))
        self.assertEqual(caught.exception.response.status_code, 429)
        self.assertNotIn("synthetic-key", str(caught.exception))

        def timeout(_):
            raise httpx.ReadTimeout("synthetic-key")

        with self.assertRaises(httpx.RequestError) as caught:
            await self.send(timeout)
        self.assertNotIn("synthetic-key", str(caught.exception))
