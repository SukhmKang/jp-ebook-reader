"""Build local, reviewable manga OCR candidates. Never uploads reader files."""
import argparse
import concurrent.futures
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageOps

from book_store import validate_book
from manga_detector import Detector, DIGEST, raster, save_json
from manga_layout import rebuild, text_crops
from manga_review import record, write_review
from manga_vision import Meter, transcribe

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "ocr_pipeline/cache/manga"
NEON = "google/gemini-4-neon"


def dictionary(path):
    data = json.loads(path.read_bytes())

    @functools.lru_cache(maxsize=50000)
    def readings(base):
        return {r for i in data["terms"].get(base, ()) for r in data["entries"][i].get("readings", ())}

    return readings


def page_numbers(spec, count):
    if spec is None:
        return list(range(1, count+1))
    numbers = set()
    for part in spec.split(","):
        if not re.fullmatch(r"[0-9]+(-[0-9]+)?", part):
            raise ValueError("Expected PDF page numbers or ranges")
        a, b = int(part.split("-")[0]), int(part.split("-")[-1])
        if not 1 <= a <= b <= count:
            raise ValueError("Page out of range")
        numbers.update(range(a, b+1))
    return sorted(numbers)


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def local_batch(crops, interpreter, folder):
    if not crops:
        return []
    script = Path(__file__).with_name("manga_recognizer.py")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        names = []
        for i, c in enumerate(crops):
            name = str(Path(temp) / f"{i}.png")
            ImageOps.expand(c, round(min(c.size)*.1), 255).save(name)
            names.append(name)
        proc = subprocess.run([str(interpreter.absolute()), str(script)], check=True, text=True,
                              input=json.dumps(names), stdout=subprocess.PIPE)
        texts = json.loads(proc.stdout)
    if not isinstance(texts, list) or len(texts) != len(names) or not all(isinstance(t, str) for t in texts):
        raise ValueError("Invalid second-pass transcription")
    return texts


def build(args):
    book = json.loads(args.source.read_bytes())
    key = args.pdf.stem + ".json"
    validate_book(book, key)
    if any(block.get("manga") or any("ruby" in p for p in block["paragraphs"])
           for page in book["pages"] for block in page["blocks"]):
        raise ValueError("Rebuild from original OCR, never from a reconstructed book")
    count = book["page_count"]
    pdf_info = subprocess.check_output(["pdfinfo", str(args.pdf.resolve())], text=True)
    if not re.search(rf"^Pages:\s+{count}\s*$", pdf_info, re.MULTILINE):
        raise ValueError("PDF page count disagrees with OCR")
    numbers = page_numbers(args.pages, count)
    folder = args.output.resolve()
    folder.mkdir(exist_ok=True, parents=True)
    if args.source.resolve().is_relative_to(folder) or args.pdf.resolve().is_relative_to(folder):
        raise ValueError("Output must be separate from the inputs")
    identity = dict(source=hash_file(args.source), pdf=hash_file(args.pdf), detector=DIGEST,
                    dictionary=hash_file(args.dictionary), pages=numbers, vision=args.vision,
                    recognizer=str(args.recognizer_python.absolute()) if args.recognizer_python else None)
    run = folder / "inputs.json"
    if run.exists() and json.loads(run.read_bytes()) != identity:
        raise ValueError("This output directory belongs to different inputs or options")
    save_json(run, identity)
    meter = Meter(CACHE / "paid", args.budget) if args.vision else None
    detector = Detector()
    readings = dictionary(args.dictionary)
    if meter:
        meter.cache_only = args.cache_only

    def prepare(number):
        stem = folder / "scans" / str(number)
        det = stem.with_suffix(".json")
        png = stem.with_suffix(".png")
        if not (png.is_file() and det.is_file()):
            stem.parent.mkdir(parents=True, exist_ok=True)
            im = raster(args.pdf, number)
            detections = detector(im)
            im.save(png, compress_level=1)
            save_json(det, detections)
        else:
            im = Image.open(png)
            detections = json.loads(det.read_bytes())
        page = book["pages"][number-1]
        if abs(im.width/im.height - page["width"]/page["height"]) > .008:
            raise ValueError(f"Scan mismatch on page {number}")
        return number, detections, text_crops(im, detections)

    def remote(crops):
        if not meter or not crops:
            return None, None
        return transcribe(crops, meter), transcribe(crops, meter, NEON)

    summaries = []
    review = []
    # Overlap local detection, optional cloud verification and batched CPU
    # recognition. Bound the queue to two windows of crops.
    def prepare_window(start):
        window, jobs = [], []
        for n in numbers[start:start+24]:
            item = prepare(n)
            window.append(item)
            jobs.append(pool.submit(remote, item[2]))
        return window, jobs

    with (concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool,
          concurrent.futures.ThreadPoolExecutor(max_workers=1) as loader):
        next_batch = loader.submit(prepare_window, 0)
        for start in range(0, len(numbers), 24):
            batch, jobs = next_batch.result()
            if start+24 < len(numbers):
                next_batch = loader.submit(prepare_window, start+24)
            local = {}
            if args.recognizer_python:
                for n, _, crops in batch:
                    path = folder / "recognition" / f"{n}.json"
                    if path.exists():
                        local[n] = json.loads(path.read_bytes())
                crops = [c for n, _, group in batch if n not in local for c in group]
                results = iter(local_batch(crops, args.recognizer_python, folder))
                for n, _, group in batch:
                    if n not in local:
                        local[n] = [next(results) for _ in group]
                        save_json(folder / "recognition" / f"{n}.json", local[n])
            for (n, detections, crops), job in zip(batch, jobs):
                im = Image.open(folder / "scans" / f"{n}.png")
                a, b = job.result()
                pg, report = rebuild(book["pages"][n-1], im, detections, readings, a, b, local.get(n))
                book["pages"][n-1] = pg
                save_json(folder / "pages" / f"{n}.json", pg)
                evidence = dict(**report, first=a, second=b, local=local.get(n))
                save_json(folder / "evidence" / f"{n}.json", evidence)
                review.append(record(f"{book['filename']} · {n}", f"scans/{n}.png", evidence))
                summary = dict(page=n, crops=len(crops), blocks=len(pg["blocks"]),
                               ruby=sum(len(r["ruby"]) for r in report["regions"]),
                               flagged=len(report["reviews"])+sum(bool(r["issues"]) for r in report["regions"]))
                summaries.append(summary)
                print(json.dumps(summary), flush=True)

    write_review(folder, review)
    if len(numbers) == count:
        book.pop("sense_reranker", None)
        book["ocr_revision"] = book.get("ocr_revision", 0) + 1
        validate_book(book, key)
        save_json(folder / "candidate" / key, book)
    save_json(folder / "summary.json", {"book": book["filename"], "pages": summaries,
                                       "full_book": len(numbers) == count, "review_required": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Original Google OCR export")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pages", help="1-based PDF pages, e.g. 14,37-40. Omit for a complete candidate.")
    parser.add_argument("--dictionary", type=Path, default=ROOT / "app/public/dict/jmdict.json")
    parser.add_argument("--recognizer-python", type=Path, help="Python with cached local Manga OCR")
    parser.add_argument("--vision", action="store_true", help="Send numbered text crops to OpenRouter")
    parser.add_argument("--budget", type=float, help="Cumulative USD limit on the shared ledger")
    parser.add_argument("--cache-only", action="store_true", help="Replay visual responses without network access")
    args = parser.parse_args()
    if args.vision != (args.budget is not None):
        parser.error("--vision requires --budget and vice versa")
    if args.cache_only and not args.vision:
        parser.error("--cache-only applies to --vision runs")
    os.umask(0o077)
    build(args)


if __name__ == "__main__":
    main()
