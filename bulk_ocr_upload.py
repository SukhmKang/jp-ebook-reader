#!/usr/bin/env python3
"""
bulk_ocr_upload.py - Run the OCR pipeline on every PDF in ./pdfs/
Skips books already uploaded to R2 (handled by ocr_pipeline internally).

Usage:
    python bulk_ocr_upload.py [--dpi 150] [--workers 4] [--force]
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "ocr_pipeline"))
from ocr_pipeline import DEFAULT_CACHE, VisionConfigurationError, add_jev_options, jev_options, run_pipeline

PDFS_DIR = Path("pdfs")


def main():
    parser = argparse.ArgumentParser(description="Bulk OCR + R2 upload for all PDFs in ./pdfs/")
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--workers", type=int, default=4)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--force", action="store_true", help="Re-process even if already in R2")
    mode.add_argument("--repair-existing", action="store_true", help="Repair the live R2 exports")
    parser.add_argument("--local-only", action="store_true", help="Save locally without uploading")
    add_jev_options(parser)
    args = parser.parse_args()
    jev_options(parser, args)

    pdfs = sorted(PDFS_DIR.glob("*.pdf"))
    if not pdfs:
        print("No PDFs found in ./pdfs/")
        return

    print(f"Found {len(pdfs)} PDF(s)\n")

    failures = []
    for i, pdf in enumerate(pdfs, 1):
        print(f"[{i}/{len(pdfs)}] {pdf.name}")
        try:
            run_pipeline(pdf_path=pdf, **vars(args))
        except VisionConfigurationError as error:
            print(f"  [error] Vision API credentials rejected: {error}")
            print("  [stop] Fix GOOGLE_VISION_API_KEY before retrying.")
            raise SystemExit(1)
        except (Exception, SystemExit) as error:
            if (args.rerank_senses or getattr(args, "vision_meter", None)) and isinstance(error, RuntimeError):
                parser.exit(1, f"[stop] {error}\n")
            failures.append(pdf.name)
            print(f"  [error] {pdf.name}: {error}", file=sys.stderr)
        print()
    if failures:
        parser.exit(1, f"Failed books: {', '.join(failures)}\n")


if __name__ == "__main__":
    main()
