"""Preflight one reviewed, Jev-ranked manga against R2. Only --apply writes."""

import argparse
import hashlib
import json
from pathlib import Path

from book_store import (JEV_LOOKUP_VERSION, _check_replacement, _same_source, head_etag,
                        publish_book, validate_book)
from ocr_pipeline import get_env, make_r2_client


def publish(client, bucket, run, ranked, *, candidate=None, new=False, apply=False):
    inputs = json.loads((run / "inputs.json").read_bytes())
    summary = json.loads((run / "summary.json").read_bytes())
    key = ranked.name
    data = ranked.read_bytes()
    book = json.loads(data)
    validate_book(book, key)
    numbers = list(range(1, book["page_count"] + 1))
    if (summary["book"] != book["filename"] or summary["full_book"] is not True
            or inputs["pages"] != numbers or [row["page"] for row in summary["pages"]] != numbers):
        raise ValueError("Expected a complete manga run for the selected book")
    if book.get("source_sha256", inputs["pdf"]) != inputs["pdf"]:
        raise ValueError("OCR and run have different source PDFs")
    reviewed = json.loads((candidate or run / "candidate" / key).read_bytes())
    validate_book(reviewed, key)
    if not _same_source(reviewed, book):
        raise ValueError("Ranked OCR differs from the reviewed candidate")
    meta = book.get("sense_reranker") or {}
    if (meta.get("lookupVersion") != JEV_LOOKUP_VERSION or not meta["occurrenceCount"]
            or any(block.get("manga") is not True for page in book["pages"] for block in page["blocks"])):
        raise ValueError("Expected reconstructed manga with offline Jev decisions")

    etag = head_etag(client, bucket, key)
    if etag is None:
        if not new:
            raise ValueError(f"No prior {key} found. Use --new only for a first publication.")
    else:
        original = client.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"].read()
        if original == data:
            return f"Already verified {key}"
        if new or hashlib.sha256(original).hexdigest() != inputs["source"]:
            raise ValueError(f"Live {key} does not match the original used for this run")
        previous = json.loads(original)
        _check_replacement(previous, book, key)
        if book.get("ocr_revision") != previous.get("ocr_revision", 0) + 1:
            raise ValueError("Expected the next OCR revision")
    if apply:
        publish_book(client, bucket, key, data, expected_etag=etag, backup_prefix="backups/pre-manga")
    return f"{'Published and verified' if apply else 'Preflight passed for'} {key} ({len(numbers)} pages)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="Full manga_pipeline.py output directory")
    parser.add_argument("--ranked", type=Path, required=True, help="Scored BOOK.json")
    parser.add_argument("--candidate", type=Path, help="Reviewed corrections instead of run/candidate/BOOK.json")
    parser.add_argument("--new", action="store_true", help="Create a missing key only")
    parser.add_argument("--apply", action="store_true", help="Back up, conditionally publish and verify")
    args = parser.parse_args()
    print(publish(make_r2_client(), get_env("R2_BUCKET_NAME"), **vars(args)))


if __name__ == "__main__":
    main()
