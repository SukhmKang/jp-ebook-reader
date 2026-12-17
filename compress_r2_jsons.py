#!/usr/bin/env python3
"""Compact root OCR exports while preserving reader data and immutable backups."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "ocr_pipeline"))
from book_store import is_book_key, publish_book, validate_book
from ocr_pipeline import get_env, make_r2_client


def strip_ocr(raw: dict) -> dict:
    """Drop only redundant layout details. Keep version, provenance and predictions."""
    pages = []
    for page in raw["pages"]:
        blocks = []
        for block in page["blocks"]:
            paragraphs = [
                {k: v for k, v in para.items() if k != "bounding_box"}
                for para in block["paragraphs"]
            ]
            compact = {k: v for k, v in block.items() if k not in {"text", "bounding_box"}}
            blocks.append({**compact, "paragraphs": paragraphs})
        pages.append({**page, "blocks": blocks})
    return {**raw, "pages": pages}


def main():
    bucket = get_env("R2_BUCKET_NAME")
    r2 = make_r2_client()
    total_saved = 0
    paginator = r2.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Delimiter="/"):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not is_book_key(key):
                continue
            response = r2.get_object(Bucket=bucket, Key=key, IfMatch=obj["ETag"])
            original = response["Body"].read()
            raw = json.loads(original)
            # Other root JSON files do not belong to the OCR pipeline.
            if not isinstance(raw, dict) or "pages" not in raw:
                continue
            validate_book(raw, key)
            compact = json.dumps(strip_ocr(raw), ensure_ascii=False, separators=(",", ":"),
                                 allow_nan=False).encode("utf-8")
            saved = len(original) - len(compact)
            if saved <= 0:
                continue
            publish_book(r2, bucket, key, compact, expected_etag=response["ETag"])
            total_saved += saved
            print(f"[r2] {key} saved {saved:,} bytes")
    print(f"[done] Saved {total_saved:,} bytes")


if __name__ == "__main__":
    main()
