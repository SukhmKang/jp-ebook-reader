# Japanese book OCR

**Use this workflow for novels and continuous prose.** For manga, follow the [manga reconstruction, review and publication workflow](manga-ocr.md) using the original OCR export. The bulk uploader does not distinguish manga from prose. Avoid running it over a mixed directory.

Run from the repository root with the Python dependencies in `ocr_pipeline/requirements.txt`, Poppler, and the existing `ocr_pipeline/.env` settings. The existing single-book and bulk commands now check and repair OCR automatically. These commands publish completed new books to R2 and skip existing keys.

```sh
venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf
venv/bin/python bulk_ocr_upload.py
```

## Review or repair an existing book

To preview an export entirely offline, point the checker at the matching PDF and a downloaded JSON file. It writes a separate file under `ocr_pipeline/cache/review/`. An unresolved page will be reported instead of being sent to Vision.

```sh
venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --review-json /path/to/BOOK.json
```

To start from the live R2 copy, use the following commands. The first saves the result locally. The second publishes only if the OCR changed. Both can call Google Vision for missing pages. Existing page text, positions and scores are retained unless they are affected by a repair.

```sh
venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --repair-existing --local-only
venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --repair-existing
```

Use `bulk_ocr_upload.py --repair-existing` for the collection or `ocr_pipeline/retry_nulls.py` for just the books with missing pages. Both accept `--local-only` to suppress uploads. Only `--review-json` guarantees no network use. A full `--force` rescan ignores checkpoints and can incur a Vision charge for every page.

Ordinary OCR commands leave sense prediction off. The single-book and bulk commands accept `--rerank-senses --budget-usd 2` to prepare offline dictionary decisions with Jev. This sends passages to OpenRouter even with `--local-only`. For an existing OCR export use the [standalone estimator and scoring commands](sense-reranking.md) to avoid another scan.

## What gets checked

- The actual PDF determines the page count. A PDF hash, DPI and numeric page index identify each checkpoint. Incomplete image folders cannot silently truncate a book. On a normal interrupted scan, rerun the same command to reuse completed pages.
- Vision gets up to four attempts for transient failures. Authentication errors stop the batch. A successful response with no detected text has dimensions and empty blocks. Missing or invalid responses block publication.
- The layout check removes duplicate scans only when both text and position agree. It moves out-of-order runs only inside a consistent, continuous vertical column.
- The glyph check uses Vision symbol boxes when available. It compares actual printed ink with Japanese font samples. It automatically swaps 靴 and 鞄 only when there is a strong visual match and a wide margin. Other supported character pairs can appear as review suggestions. On macOS the default font is Hiragino Mincho ProN. Set `OCR_JAPANESE_FONT` to a Japanese font file to override it. Without a usable font the image check abstains.
- Local reports in `ocr_pipeline/cache/reports/BOOK.json` include one-based PDF page numbers, missing pages, blank pages, box counts and individual glyph findings. Check these reports if a scan has unusually many blanks. Raw symbol data stays in local checkpoints.
- Publication validates all pages, backs up the exact prior R2 bytes under `backups/ocr/<sha256>/BOOK.json`, checks the prior object version and verifies the saved bytes. A failed write or a concurrent change stops the command. `ocr_revision` advances independently from the version and revision of dictionary decisions.

## Regression checks

```sh
venv/bin/python -m unittest discover -s ocr_pipeline -p 'test_*.py'
(cd app && npm test && npm run lint)
```

The tests use real local PDF conversion, mock Vision responses and an in-memory R2 store. A separate offline replay of 56 hosted book snapshots covered 14,521 pages. It flagged 101 additional duplicate boxes, 24 misplaced boxes and 14 靴/鞄 errors in six books. All six corrections were published as OCR revision 2. Each public download matched its reviewed export byte for byte.
