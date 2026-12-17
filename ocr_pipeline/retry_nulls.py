#!/usr/bin/env python3
"""Find root R2 books with missing OCR and repair them from their matching PDFs."""

import argparse
import json
import sys
from pathlib import Path

from book_store import is_book_key
from ocr_pipeline import DEFAULT_CACHE, VisionConfigurationError, get_env, make_r2_client, run_pipeline


def list_r2_keys(client, bucket: str):
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Delimiter="/"):
        for obj in page.get("Contents", []):
            if is_book_key(obj["Key"]):
                yield obj["Key"]


def missing_pages(client, bucket, key):
    data = json.loads(client.get_object(Bucket=bucket, Key=key)["Body"].read())
    if not isinstance(data, dict) or "pages" not in data:
        return []
    if (data.get("filename") != key[:-5] or not isinstance(data["pages"], list)
            or len(data["pages"]) != data.get("page_count")):
        raise ValueError("OCR filename or page count mismatch")
    return [index + 1 for index, page in enumerate(data["pages"]) if page is None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--pdf-dir", type=Path, default=Path(__file__).resolve().parents[1] / "pdfs")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--dpi", type=int, default=150, help="Fallback DPI for legacy OCR exports")
    parser.add_argument("--local-only", action="store_true", help="Save repairs without uploading")
    args = parser.parse_args()

    client, bucket = make_r2_client(), get_env("R2_BUCKET_NAME")
    failures = []
    for key in list_r2_keys(client, bucket):
        try:
            missing = missing_pages(client, bucket, key)
            if not missing:
                continue
            pdf = args.pdf_dir / (key[:-5] + ".pdf")
            if not pdf.is_file():
                raise FileNotFoundError(f"Missing matching PDF {pdf}")
            print(f"[retry] {key} pages {missing}")
            # Re-read the current object in run_pipeline and bind the upload to
            # its ETag. The scan above only selects the books to process.
            run_pipeline(pdf_path=pdf, dpi=args.dpi, output_dir=args.output_dir, force=False,
                         workers=args.workers, repair_existing=True, local_only=args.local_only)
        except VisionConfigurationError as error:
            parser.exit(1, f"[stop] {error}\n")
        except Exception as error:
            failures.append(key)
            print(f"[error] {key}: {error}", file=sys.stderr)
    if failures:
        parser.exit(1, f"Failed books: {', '.join(failures)}\n")


if __name__ == "__main__":
    main()
