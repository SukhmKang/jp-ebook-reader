"""Prepare Jev decisions with the same dictionary, tokenizer and lookup as the offline reader."""

import asyncio
import hashlib
import json
import math
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

import jev
from book_store import validate_book
from ocr_pipeline import DEFAULT_CACHE, atomic_write, encode

LOOKUP_VERSION = 3
APP = Path(__file__).resolve().parents[1] / "app"


def rate():
    if datetime.now(timezone.utc) < datetime(2027, 1, 1, tzinfo=timezone.utc):
        return 0.021
    return jev.USD_PER_MILLION


@dataclass
class Budget:
    """One shared ceiling for all books, parallel workers and retry attempts in a run."""
    limit: float
    cost: float = 0
    reserved: float = 0
    tokens: int = 0
    active: int = 0

    # Reserve an entire standard context at the undiscounted price. Never
    # assume that a timeout or an invalid response was free.
    reservation = 65536 * jev.USD_PER_MILLION / 1e6

    def __post_init__(self):
        if not math.isfinite(self.limit) or self.limit <= 0:
            raise ValueError("Provide a positive Jev budget in USD")

    def reserve(self):
        if self.cost + self.reserved + self.reservation > self.limit:
            raise RuntimeError("Jev budget reached. Completed decisions are saved for the next run.")
        self.reserved += self.reservation

    def settle(self, tokens, cost):
        self.tokens += tokens
        self.cost += cost
        self.reserved -= self.reservation
        if cost > self.reservation or self.cost > self.limit:
            raise RuntimeError("Unexpected Jev charge. Stopping before another request.")


def _metadata(stream):
    header = next(stream, None)
    if not header:
        raise ValueError("Missing Jev request header")
    meta = json.loads(header)
    if (meta.get("lookupVersion") != LOOKUP_VERSION or meta.get("model") != jev.MODEL
            or not meta.get("dictionarySha256")):
        raise ValueError("Reader, dictionary and Jev configuration must match")
    return meta


def batches(stream, batch_size):
    """Bound both question count and size, sharing one passage per HTTP request."""
    if not 1 <= batch_size <= 64:
        raise ValueError("Jev batch size must be between 1 and 64")
    batch, size = [], 0
    for line in stream:
        row = json.loads(line)
        # Bound each question and the passage together. Summing the full
        # one-question size overcounts the shared passage conservatively.
        n = len(encode(jev.build_payload([row])))
        if n > 30000:
            raise ValueError("Jev question too large. Review the dictionary entry before processing.")
        if batch and (row["context"] != batch[0]["context"] or len(batch) >= batch_size or size + n > 55000):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += n
    if batch:
        yield batch


def estimate(request_path, batch_size=24):
    with request_path.open(encoding="utf-8") as f:
        _metadata(f)
        count = calls = tokens = 0
        for batch in batches(f, batch_size):
            count += len(batch)
            calls += 1
            tokens += jev.estimate_tokens(jev.build_payload(batch))
        return {"decisions": count, "calls": calls, "tokens": tokens}


def _fingerprint(meta, row):
    # The user-visible text, hints, choices, prompt, dictionary, model and
    # offsets must all agree. Never reuse by dictionary IDs alone.
    identity = [meta, jev.MODEL_REVISION, row["key"], jev.build_payload([row]),
                [candidate["id"] for candidate in row["candidates"]]]
    return hashlib.sha256(encode(identity)).hexdigest()


def _validate_answer(row, answer):
    if not isinstance(answer, dict) or set(answer) != {"id", "score", "second"}:
        raise ValueError("Incomplete Jev decision")
    score, second = answer["score"], answer["second"]
    if (any(type(x) not in (float, int) for x in (score, second))
            or not 0 <= second <= score <= 1 or score + second > 1.00001
            or (answer["id"] is not None and answer["id"] not in {c["id"] for c in row["candidates"]})):
        raise ValueError("Invalid Jev decision")


async def _request(client, rows, budget):
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("Set OPENROUTER_API_KEY for Jev scoring")
    for attempt in range(4):
        # A narrow budget should slow the batch, never cancel already
        # billed calls just because another worker claimed a reservation.
        while budget.active and budget.cost + budget.reserved + budget.reservation > budget.limit:
            await asyncio.sleep(.05)
        budget.reserve()
        budget.active += 1
        delay = 2 ** attempt
        try:
            results, tokens, cost = await jev.send(client, key, rows)
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status not in {408, 429, 500, 502, 503, 504} or attempt == 3:
                raise RuntimeError(f"Jev returned HTTP {status}. No book was replaced.") from None
            retry = e.response.headers.get("retry-after", "")
            if retry.isdecimal():
                delay = max(delay, min(120, int(retry)))
        except httpx.RequestError:
            if attempt == 3:
                raise RuntimeError("Jev unavailable. Rerun to resume from checkpoints.") from None
        else:
            budget.settle(tokens, cost)
            if len(results) != len(rows):
                raise ValueError("Missing Jev decisions")
            for row, answer in zip(rows, results):
                _validate_answer(row, answer)
            return results
        finally:
            budget.active -= 1
        await asyncio.sleep(delay)


def _attach(book, row, answer):
    for field in ("pageIndex", "blockIndex", "paragraphIndex", "wordIndex"):
        if type(row[field]) is not int or row[field] < 0:
            raise ValueError("Invalid word address")
    para = book["pages"][row["pageIndex"]]["blocks"][row["blockIndex"]]["paragraphs"][row["paragraphIndex"]]
    word = para["words"][row["wordIndex"]]
    offset = row["wordOffset"]
    if type(offset) is not int or offset < 0 or offset * 2 >= len(word["text"].encode("utf-16-le")):
        raise ValueError("Invalid Jev word offset")
    word["text"].encode("utf-16-le")[:offset * 2].decode("utf-16-le")
    rank = dict(answer, lookupVersion=LOOKUP_VERSION, target=row["target"], key=row["key"])
    if offset == 0:
        word["sense_ranking"] = rank
    else:
        word.setdefault("sense_rankings", {})[str(offset)] = rank


async def score(book, request_path, cache_path, budget, batch_size=24, workers=4):
    """Only modify the in-memory copy. The caller commits after every batch succeeds."""
    if not 1 <= workers <= 16:
        raise ValueError("Choose between 1 and 16 Jev workers")
    previous = book.get("sense_reranker") or {}
    if previous.get("lookupVersion", 0) > LOOKUP_VERSION:
        raise ValueError("Refusing to downgrade newer sense data")
    for page in book["pages"]:
        for block in page["blocks"]:
            for para in block["paragraphs"]:
                for word in para["words"]:
                    word.pop("sense_ranking", None)
                    word.pop("sense_rankings", None)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    count = reused = 0
    with closing(sqlite3.connect(cache_path)) as db, request_path.open(encoding="utf-8") as stream:
        db.execute("CREATE TABLE IF NOT EXISTS decisions (digest TEXT PRIMARY KEY, answer TEXT NOT NULL)")
        meta = _metadata(stream)
        iterator = batches(stream, batch_size)
        async with httpx.AsyncClient(timeout=45) as client:
            inflight = {}
            stopped = False

            async def worker():
                nonlocal count, reused
                while not stopped:
                    batch = next(iterator, None)
                    if batch is None:
                        return
                    pending = {}
                    for row in batch:
                        digest = _fingerprint(meta, row)
                        if digest in inflight:
                            inflight[digest].append(row)
                            reused += 1
                            continue
                        hit = db.execute("SELECT answer FROM decisions WHERE digest=?", (digest,)).fetchone()
                        if hit:
                            answer = json.loads(hit[0])
                            _validate_answer(row, answer)
                            _attach(book, row, answer)
                            reused += 1
                        else:
                            pending[digest] = inflight[digest] = [row]
                    if pending:
                        rows = [items[0] for items in pending.values()]
                        answers = await _request(client, rows, budget)
                        with db:
                            for (digest, items), answer in zip(pending.items(), answers):
                                db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?)",
                                           (digest, json.dumps(answer, allow_nan=False)))
                                del inflight[digest]
                                for row in items:
                                    _attach(book, row, answer)
                    count += len(batch)
                    if count // 5000 != (count - len(batch)) // 5000:
                        print(f"[Jev] {count:,} processed, {reused:,} cached, run cost ${budget.cost:.5f}",
                              flush=True)

            jobs = [asyncio.create_task(worker()) for _ in range(workers)]
            try:
                await asyncio.gather(*jobs)
            finally:
                stopped = True
                await asyncio.gather(*jobs, return_exceptions=True)

    if not count and previous.get("occurrenceCount", 0):
        raise ValueError("Unexpected empty request set for a previously scored book")
    book["sense_reranker"] = {**meta, "modelRevision": jev.MODEL_REVISION, "occurrenceCount": count,
                              "revision": previous.get("revision", 0) + 1}
    print(f"[Jev] {count:,} decisions, {reused:,} reused. Run cost ${budget.cost:.6f}.")
    return count


def prepare(ocr_path, output, *, app_dir=APP, dictionary_path=None):
    dictionary = dictionary_path or app_dir / "public" / "dict" / "jmdict.json"
    subprocess.run(["node", str(app_dir / "scripts" / "build_rerank_requests.js"),
                    str(ocr_path.resolve()), str(dictionary.resolve()), str(output.resolve())], check=True)


def enrich_ocr_json(ocr_path, *, budget, batch_size=24, workers=4, cache_dir=DEFAULT_CACHE / "jev",
                    destination=None, app_dir=APP, dictionary_path=None):
    """With no budget, emit a local estimate and never send or modify anything."""
    original = ocr_path.read_bytes()
    book = json.loads(original)
    validate_book(book, ocr_path.name)
    with tempfile.TemporaryDirectory() as tmp:
        request_path = Path(tmp) / "inputs.jsonl"
        source = Path(tmp) / ocr_path.name
        source.write_bytes(original)
        prepare(source, request_path, app_dir=app_dir, dictionary_path=dictionary_path)
        totals = estimate(request_path, batch_size)
        if budget is None:
            return totals
        asyncio.run(score(book, request_path, cache_dir / "decisions.sqlite3", budget, batch_size, workers))
        validate_book(book, ocr_path.name)
        if ocr_path.read_bytes() != original:
            raise RuntimeError("Input OCR changed during Jev processing. Rerun with the current version.")
        atomic_write(destination or ocr_path, encode(book))
        return totals
