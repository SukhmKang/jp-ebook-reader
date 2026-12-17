#!/usr/bin/env python3
"""Estimate costs locally or prepare offline Jev sense decisions for selected books."""

import argparse
import json
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "ocr_pipeline"))

from book_store import _same_source, head_etag, is_book_key, publish_book, validate_book
from ocr_pipeline import DEFAULT_CACHE, get_env, make_r2_client
from sense_reranker import Budget, enrich_ocr_json, rate

load_dotenv(ROOT / "ocr_pipeline" / ".env")
load_dotenv(ROOT / ".env")


def process(args, budget):
    client = make_r2_client() if args.from_r2 or args.upload else None
    bucket = get_env("R2_BUCKET_NAME") if client else None
    totals = {"decisions": 0, "calls": 0, "tokens": 0}
    for name in args.books:
        with ExitStack() as stack:
            src = Path(name)
            key = name if args.from_r2 else src.name
            if not is_book_key(key):
                raise ValueError("Expected a root book JSON filename")
            etag = None
            if client:
                etag = head_etag(client, bucket, key)
                if etag is None:
                    raise ValueError(f"Missing live book {key}. Publish new books with the OCR command.")
                data = client.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"].read()
                if args.from_r2:
                    src = Path(stack.enter_context(tempfile.TemporaryDirectory())) / key
                    src.write_bytes(data)
                elif src.read_bytes() != data:
                    raise ValueError(f"Stale local copy of {key}. Start with --from-r2 {key}.")
                del data
            destination = args.output_dir / key
            if budget and src.resolve() == destination.resolve():
                raise ValueError("Choose an output directory separate from the original")
            stats = enrich_ocr_json(src, budget=budget, batch_size=args.batch_size,
                                    workers=args.workers, destination=destination)
            for field in totals:
                totals[field] += stats[field]
            if budget:
                print(f"[local] {destination}")
            if args.upload:
                result = destination.read_bytes()
                updated = json.loads(result)
                validate_book(updated, key)
                if not _same_source(json.loads(src.read_bytes()), updated):
                    raise ValueError(f"OCR changed during scoring of {key}")
                publish_book(client, bucket, key, result, expected_etag=etag,
                             require_same_ocr=True, backup_prefix="backups/pre-jev")
                print(f"[R2] Verified {key}")
    print(f"[estimate before cache reuse] {totals['decisions']:,} choices in {totals['calls']:,} calls. "
          f"Approximately {totals['tokens']:,} input tokens, ${totals['tokens'] * rate() / 1e6:.4f}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("books", nargs="+", help="Local OCR files, or root book.json keys with --from-r2")
    parser.add_argument("--from-r2", action="store_true", help="Start with a conditional download of each live book")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CACHE / "jev" / "books")
    parser.add_argument("--batch-size", type=int, default=24, choices=range(1, 65), metavar="1-64")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 17), metavar="1-16")
    parser.add_argument("--apply", action="store_true", help="Send ambiguous passages to Jev. Default only estimates.")
    parser.add_argument("--budget-usd", type=float, help="Shared OpenRouter ceiling for this invocation")
    parser.add_argument("--upload", action="store_true", help="Back up and replace each complete book in R2")
    args = parser.parse_args()
    if args.apply != (args.budget_usd is not None) or args.upload and not args.apply:
        parser.error("Scoring requires --apply and --budget-usd together. Upload requires scoring.")
    if len(set(Path(b).name for b in args.books)) != len(args.books):
        parser.error("Each selected book must have a distinct filename")
    budget = None
    try:
        if args.apply:
            budget = Budget(args.budget_usd)
        process(args, budget)
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as err:
        parser.exit(1, f"[error] {err}\n")
    finally:
        if budget:
            print(f"[Jev] Reported {budget.tokens:,} tokens, ${budget.cost:.6f} billed, "
                  f"${budget.reserved:.6f} reserved for unconfirmed requests.")


if __name__ == "__main__":
    main()
