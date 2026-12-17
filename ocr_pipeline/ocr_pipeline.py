#!/usr/bin/env python3
"""Extract, check and publish Japanese book OCR to Cloudflare R2."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Event
from contextlib import contextmanager

import boto3
from dotenv import load_dotenv
from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image
from tqdm import tqdm

from book_store import (JEV_LOOKUP_VERSION, count_decisions, head_etag, is_book_key,
                        publish_book, validate_book, validate_page)
from ocr_glyphs import correct_glyphs, glyph_font
from ocr_layout import repair_layout
from vision import PageError, VisionConfigurationError, ocr_page

load_dotenv()
DEFAULT_CACHE = Path(__file__).resolve().parent / "cache"


def get_env(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Missing environment variable: {key}")
    return val


def make_r2_client():
    account_id = get_env("R2_ACCOUNT_ID")
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=get_env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=get_env("R2_SECRET_ACCESS_KEY"),
    )


def r2_object_exists(client, bucket: str, key: str) -> bool:
    return head_etag(client, bucket, key) is not None


def upload_to_r2(client, bucket: str, key: str, data: bytes) -> None:
    """Keep the original upload API for dictionary and metadata-only callers."""
    if is_book_key(key):
        # A caller with no original ETag may add metadata, but must not
        # overwrite newer text, positions or a different edition in R2.
        publish_book(client, bucket, key, data, expected_etag=head_etag(client, bucket, key),
                     require_same_ocr=True)
        return
    options = {"IfNoneMatch": "*"} if key.startswith("backups/") else {}
    client.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/json", **options)


@contextmanager
def atomic_output(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        tmp = Path(directory) / path.name
        yield tmp
        tmp.replace(path)


def atomic_write(path: Path, data: bytes):
    with atomic_output(path) as tmp:
        tmp.write_bytes(data)


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def pdf_digest(path):
    with path.open("rb") as file:
        digest = hashlib.sha256()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _pdf_identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def render_page(pdf_path, dpi, index, path, identity):
    # A replaced PDF must never populate checkpoints under the previous fingerprint.
    if _pdf_identity(pdf_path) != identity:
        raise PageError("PDF changed during processing")
    images = convert_from_path(str(pdf_path), dpi=dpi, first_page=index + 1, last_page=index + 1)
    if len(images) != 1:
        raise PageError(f"Cannot render PDF page {index + 1}")
    with images[0] as image, atomic_output(path) as tmp:
        if _pdf_identity(pdf_path) != identity:
            raise PageError("PDF changed during processing")
        image.save(tmp, "JPEG", quality=90)


def _checkpoint(path, index):
    if path.is_file():
        try:
            page = json.loads(path.read_bytes())
            validate_page(page, index)
            if page.get("page_index") == index:
                return page
        except (ValueError, UnicodeDecodeError):
            pass  # A damaged checkpoint affects only its own page.
    return None


def _page_job(pdf_path, dpi, directory, index, source, force, stop, font, allow_vision, identity):
    if stop.is_set():
        return None
    stem = directory / f"page_{index:04d}"
    image = stem.with_suffix(".jpg")
    checkpoint = stem.with_suffix(".json")
    page = source
    if page is None and not force:
        page = _checkpoint(checkpoint, index)
    if page is None:
        if not allow_vision:
            raise PageError("No OCR available for offline review")
        api_key = os.getenv("GOOGLE_VISION_API_KEY")
        if not api_key:
            stop.set()
            raise VisionConfigurationError("Missing GOOGLE_VISION_API_KEY")
        render_page(pdf_path, dpi, index, image, identity)
        if stop.is_set():
            return None
        try:
            page = ocr_page(image, api_key)
        except VisionConfigurationError:
            stop.set()
            raise
        if not page:
            raise PageError("No OCR response")
        page["page_index"] = index
        validate_page(page, index)
        # Keep raw symbol positions and confidence here, outside the hosted file.
        atomic_write(checkpoint, encode(page))

    validate_page(page, index)
    layout = repair_layout(page)
    # Older exports lack symbol evidence. Only the automatic character pair
    # needs a new image in that case, avoiding a full-book rendering pass.
    if font and ("靴" in page["full_text"] or "鞄" in page["full_text"]):
        if source is not None or not image.is_file():
            render_page(pdf_path, dpi, index, image, identity)
        with Image.open(image) as img:
            if img.size != (page["width"], page["height"]):
                raise PageError("PDF dimensions differ from the OCR export")
    if source is None and not image.is_file() and font:
        render_page(pdf_path, dpi, index, image, identity)
    glyphs = correct_glyphs(page, image, font_path=font)
    validate_page(page, index)
    return page, {"page": index + 1, "recovered": source is None,
                  **layout, "glyphs": glyphs, "blank": not page["full_text"].strip()}


def _check_source(book, name, count, sha):
    if (book.get("filename") != name or book.get("page_count") != count
            or not isinstance(book.get("pages"), list) or len(book["pages"]) != count):
        raise ValueError("PDF and OCR filenames or page counts differ")
    if book.get("source_sha256", sha) != sha:
        raise ValueError("OCR belongs to a different PDF. Use the matching edition.")


def process_book(pdf_path, dpi, output_dir, *, source=None, workers=4, force=False,
                 allow_vision=True, previous_revision=0, font_path=None):
    """Return complete checked OCR or fail with a resumable, local page report."""
    pdf_path, output_dir = Path(pdf_path), Path(output_dir)
    key = pdf_path.stem + ".json"
    if not is_book_key(key) or dpi <= 0 or workers < 1:
        raise ValueError("Expected a book filename, positive DPI and at least one worker")
    identity = _pdf_identity(pdf_path)
    count = int(pdfinfo_from_path(str(pdf_path))["Pages"])
    if count < 1:
        raise ValueError("No PDF pages")
    digest = pdf_digest(pdf_path)
    if source is not None:
        _check_source(source, pdf_path.stem, count, digest)
        dpi = source.get("dpi", dpi)
        if type(dpi) is not int or dpi <= 0:
            raise ValueError("Invalid OCR DPI")
        previous_revision = source.get("ocr_revision", 0)
    pages = list(source["pages"]) if source else [None] * count
    directory = output_dir / "checkpoints" / pdf_path.stem / f"{digest}-{dpi}"
    if force:
        directory = directory / "forced"
    report_file = output_dir / "reports" / key
    font_path = font_path or os.getenv("OCR_JAPANESE_FONT")
    font = glyph_font(font_path)
    if font_path and not font:
        raise ValueError("Cannot read the configured Japanese font")
    stop = Event()
    report = {"filename": pdf_path.stem, "page_count": count, "source_sha256": digest,
              "dpi": dpi, "glyph_font": font.name if font else None, "pages": [], "failures": []}
    if not font:
        print("[warning] No Japanese print font. Visual glyph correction disabled.", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_page_job, pdf_path, dpi, directory, index, page, force,
                               stop, font, allow_vision, identity): index for index, page in enumerate(pages)}
        try:
            for future in tqdm(as_completed(futures), total=count, desc=pdf_path.stem):
                i = futures[future]
                try:
                    result = future.result()
                    if result is None:
                        continue
                    pages[i], stats = result
                    report["pages"].append(stats)
                except VisionConfigurationError as exc:
                    report["failures"].append({"page": i + 1, "error": str(exc)})
                    raise
                except (PageError, ValueError, OSError) as exc:
                    report["failures"].append({"page": i + 1, "error": str(exc)})
        finally:
            stop.set()
            report["pages"].sort(key=lambda p: p["page"])
            report["failures"].sort(key=lambda p: p["page"])
            atomic_write(report_file, encode(report))

    if report["failures"]:
        indices = [row["page"] for row in report["failures"]]
        raise PageError(f"Unresolved pages {indices}. Check {report_file} and rerun to resume.")
    if len(report["pages"]) != count or _pdf_identity(pdf_path) != identity:
        raise PageError("Incomplete scan or PDF changed during processing")
    rows = report["pages"]
    removed = sum(row["removed"] for row in rows)
    reordered = sum(row["reordered"] for row in rows)
    changed = sum(hit["changed"] for row in rows for hit in row["glyphs"])
    review = sum(len(row["glyphs"]) for row in rows) - changed
    print(f"[quality] {removed} duplicate boxes, {reordered} reordered, {changed} glyphs corrected, "
          f"{review} for review. Report: {report_file}")
    modified = removed or reordered or changed or any(row["recovered"] for row in rows)
    result = dict(source or {}, filename=pdf_path.stem, page_count=count, dpi=dpi,
                  pages=pages, source_sha256=digest, ocr_revision=previous_revision + int(bool(modified)))
    meta = result.get("sense_reranker") or {}
    if meta.get("lookupVersion") == JEV_LOOKUP_VERSION:
        result["sense_reranker"] = dict(meta, occurrenceCount=count_decisions(result))
    validate_book(result, key)
    return result


def add_jev_options(parser):
    parser.add_argument("--rerank-senses", action="store_true", help="Precompute senses via OpenRouter Jev")
    parser.add_argument("--rerank-batch-size", type=int, default=24, metavar="1-64", choices=range(1, 65))
    parser.add_argument("--budget-usd", type=float, help="Shared Jev budget for this run")


def jev_options(parser, args):
    limit = vars(args).pop("budget_usd")
    if args.rerank_senses != (limit is not None):
        parser.error("Use --rerank-senses together with --budget-usd")
    if args.rerank_senses:
        from sense_reranker import Budget
        try:
            args.jev_budget = Budget(limit)
        except ValueError as err:
            parser.error(str(err))


def run_pipeline(pdf_path: Path, dpi: int, output_dir: Path, force: bool, workers: int = 4,
                 rerank_senses: bool = False, rerank_batch_size: int = 24, *,
                 repair_existing=False, local_only=False, review_json=None, jev_budget=None):
    """Default to skipping published books. Repair against the live version, never a stale export."""
    key = pdf_path.stem + ".json"
    if not pdf_path.is_file() or not is_book_key(key):
        raise ValueError(f"Invalid PDF or reserved book filename: {pdf_path}")
    if sum(map(bool, (force, repair_existing, review_json))) > 1:
        raise ValueError("Choose only one of --force, --repair-existing or --review-json")
    if review_json and rerank_senses:
        raise ValueError("Offline review does not run the ranking model")
    if rerank_senses and jev_budget is None:
        raise ValueError("A Jev budget is required")
    local_path = output_dir / ("review" if review_json else "ocr") / key
    source = None
    etag = None
    if review_json:
        if local_path.resolve() == review_json.resolve():
            raise ValueError("Choose a separate output directory for the review")
        source = json.loads(review_json.read_bytes())
    elif not local_only or repair_existing:
        client, bucket = make_r2_client(), get_env("R2_BUCKET_NAME")
        etag = head_etag(client, bucket, key)
        if etag is not None:
            if not (force or repair_existing or rerank_senses):
                print(f"[skip] Already published: {key}")
                return
            source = json.loads(client.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"].read())
            if force and source.get("sense_reranker") and not rerank_senses:
                raise ValueError("A rescan would lose existing predictions. Use --repair-existing instead.")
        elif repair_existing:
            raise ValueError(f"Cannot repair missing R2 object {key}")
    if source is None and local_path.is_file() and not force:
        cached = json.loads(local_path.read_bytes())
        if cached.get("source_sha256") == pdf_digest(pdf_path) and cached.get("dpi") == dpi:
            source = cached
        elif not cached.get("source_sha256"):
            raise ValueError("Unverified legacy cache. Use --review-json, --repair-existing or --force.")
    revision = source.get("ocr_revision", 0) if source else 0
    result = process_book(pdf_path, dpi, output_dir, source=None if force else source,
                          workers=workers, force=force, previous_revision=revision,
                          allow_vision=not review_json)
    if force and source and source.get("sense_reranker") and rerank_senses:
        # The new decision revision must outrank any previous Jev export.
        result["sense_reranker"] = dict(source["sense_reranker"], occurrenceCount=0)
    payload = encode(result)
    if rerank_senses:
        from sense_reranker import enrich_ocr_json

        with tempfile.TemporaryDirectory() as temp:
            staged = Path(temp) / key
            staged.write_bytes(payload)
            enrich_ocr_json(staged, budget=jev_budget, batch_size=rerank_batch_size,
                            cache_dir=output_dir / "jev")
            payload = staged.read_bytes()
            validate_book(json.loads(payload), key)
    atomic_write(local_path, payload)
    if local_only or review_json:
        print(f"[local] {local_path}")
        return
    if repair_existing and not rerank_senses and result["ocr_revision"] == revision:
        print(f"[skip] No changes to {key}")
        return
    publish_book(client, bucket, key, payload, expected_etag=etag)
    print(f"[done] Verified {key} in R2")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf_path", type=Path)
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--workers", type=int, default=4)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--force", action="store_true", help="Rescan the entire PDF")
    mode.add_argument("--repair-existing", action="store_true",
                      help="Check the live book, OCR only missing pages, then publish changes")
    mode.add_argument("--review-json", type=Path, help="Offline check of a supplied export, no API calls or upload")
    parser.add_argument("--local-only", action="store_true", help="Save locally without uploading")
    add_jev_options(parser)
    args = parser.parse_args()
    jev_options(parser, args)
    try:
        run_pipeline(**vars(args))
    except (ValueError, RuntimeError, OSError) as err:
        parser.exit(1, f"[error] {err}\n")


if __name__ == "__main__":
    main()
