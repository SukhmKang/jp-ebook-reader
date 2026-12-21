# Japanese book OCR

**Use this workflow for novels and continuous prose.** For manga, follow the [manga reconstruction, review and publication workflow](manga-ocr.md) using the original OCR export. The bulk uploader does not distinguish manga from prose. Avoid running it over a mixed directory.

Run from the repository root. Install the Python dependencies in `ocr_pipeline/requirements.txt`, Poppler and Tesseract with both Japanese language packs. On macOS use `brew install poppler tesseract tesseract-lang`. Check that `tesseract --list-langs` includes `jpn` and `jpn_vert`. Configure the ignored `ocr_pipeline/.env`. The combined Jev command also needs Node, the app dependencies and the [offline dictionary](sense-reranking.md#prepare-a-book).

For private R2 reads and publication, set `R2_ACCOUNT_ID`, `R2_BUCKET_NAME`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` in that file. The pipeline signs its own requests and verifies the published bytes. Keep these credentials out of the reader. For an end-to-end check, [pair a test browser](../backend/deploy/README.md), add the matching PDF and wait for “Dictionary saved for offline use.” Reopen offline to check taps and saved meanings.

## Prepare a new novel

Use the combined command so the actual OCR handed to Jev has passed the audit. With permission to send crops and passages, set separate dollar limits for visual checks and Jev. Replace `BOOK` with the PDF stem.

```sh
venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --local-only \
  --vision-budget-usd "${VISION_LIMIT:?Set the approved visual limit}" \
  --rerank-senses --budget-usd "${JEV_LIMIT:?Set the approved Jev limit}"
```

The local audit runs automatically, including on cached books. Omit `--vision-budget-usd` for local checks without external image comparisons. Omit both Jev flags for OCR alone. `--local-only` prevents publication. Google Vision can still receive unprocessed pages. Only the offline review command below excludes all network calls.

Inspect `ocr_pipeline/cache/reports/BOOK.html` for unresolved crops and the adjacent JSON for per-page counts, coordinates, suggestions, changes, costs and reader checks. A disagreement by itself leaves the original text intact. Inspect long uncovered columns, dates, clipped readings and pages with photos first. A printed furigana reading and a dictionary suggestion can differ. Preserve the print. For a manual repair keep the word boxes, ruby ranges and searchable text in sync and verify the exact file with the offline review command.

When authorized to publish, run the combined command without `--local-only`. The following simpler OCR-only commands also publish completed new books to R2 and skip existing keys.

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

The single-book and bulk commands accept the same optional vision and Jev flags. Each limit covers all books in that invocation. The image budget is separate from Google Vision and Jev. Published books always start from the live copy when repairing or rescoring. Repairs that invalidate saved Jev decisions require a fresh ranking pass before publication. For a [sense-only update](sense-reranking.md) on unchanged text use the standalone estimator and scoring commands.

## Visual verification and offline reading

The paid image check sends small, numbered monochrome crops to GPT-6.2 Sol and Gemini 4 Neon via OpenRouter. Each model reads the same pixels independently. The request leaves out the book name, original transcription, definitions, and page numbers. Crops can include nearby content. No image is sent to these models without the visual budget flag. The local cache in `cache/vision` stores replies keyed by the exact request and a SQLite spending ledger. The pipeline reserves the maximum expected charge before each request and retains the reservation on uncertain failures. A retry starts a new invocation budget and can reuse matching replies. Check reported charges before retrying. Manga retains its separate cumulative ledger.

The visual check can restore missing words only where the scan shows ink next to a matching column. A replacement letter needs independent evidence from local OCR and either the font comparison or both models. Truncated responses, shifted tile numbers, overlapping readings, and ambiguous kana get additional checks or stay unresolved. Photos, illustrations, small kana, rare names and unusual fonts still benefit from human review.

With Jev enabled the pipeline runs the offline reader's real importer, hit testing and dictionary lookup before sending passages. Japanese or ruby tap collisions stop scoring. Dictionary misses are shown separately since names often lack entries. After scoring the reader replays every decision, including abstentions and offsets inside words. A mismatch blocks publication. These checks measure routing and compatibility, not semantic accuracy. No vision models, images of discrepancies or audit reports are required on the iPad.

## What gets checked

- The actual PDF determines the page count. A PDF hash, DPI and numeric page index identify each checkpoint. Incomplete image folders cannot silently truncate a book. On a normal interrupted scan, rerun the same command to reuse completed pages.
- Vision gets up to four attempts for transient failures. Authentication errors stop the batch. A successful response with no detected text has dimensions and empty blocks. Missing or invalid responses block publication.
- A second, local Tesseract pass reads the rendered pages independently. The audit compares aligned characters, measures unclaimed ink and checks printed shapes. A blank page with substantial second-pass text stops scoring and publication. A private image cache lets repeat runs reuse the same OCR.
- The gap check runs before paid review and Jev. For a missing kana it checks the second reading against two other printed examples on the page. For an isolated character it can also compare matching examples from two other pages of the same PDF. It can separate a swallowed comma or a final stop from the word, restore a clipped stop without duplicating it, and detect gaps beside emphasis dots. Unconfirmed gaps stay in the review report unless both visual readers corroborate them.
- The prose checks use the vertical grid to restore column order and join interrupted words. Printed digit pairs, calendar consistency, detached punctuation and small kana beside the base text are checked against the scan. Ruby stays in separate UTF-16 ranges so it can be tapped without changing the searchable text.
- A detached fragment can belong to a distant block in the OCR output. The audit checks the physical column, page margins and neighboring text before moving it. It repeats the layout check after inserting missing characters, since filling a gap can make the original wrap clear. Check unresolved column edges, horizontal running titles and unusually spaced text in the preview.
- The layout check removes duplicate scans only when both text and position agree. It moves out-of-order runs only inside a consistent, continuous vertical column.
- The glyph check uses Vision symbol boxes when available. It compares actual printed ink with Japanese font samples. It swaps 靴 and 鞄 only with a strong visual match and a wide margin. On macOS the default font is Hiragino Mincho ProN. Set `OCR_JAPANESE_FONT` to a Japanese font file to override it. Without a usable font the font comparison abstains.
- Local reports in `ocr_pipeline/cache/reports/BOOK.json` include one-based PDF page numbers, missing pages, blank pages, box counts and individual glyph findings. Check these reports if a scan has unusually many blanks. Raw symbol data stays in local checkpoints.
- Publication validates all pages, backs up the exact prior R2 bytes under `backups/ocr/<sha256>/BOOK.json`, checks the prior object version and verifies the saved bytes. A failed write or a concurrent change stops the command. `ocr_revision` advances independently from the version and revision of dictionary decisions.

## Regression checks

```sh
venv/bin/python -m unittest discover -s ocr_pipeline -p 'test_*.py'
(cd app && npm test && npm run lint)
```

The tests use real local PDF conversion, mock Vision responses and an in-memory R2 store. A separate offline replay of 56 hosted book snapshots covered 14,521 pages. It flagged 101 additional duplicate boxes, 24 misplaced boxes and 14 靴/鞄 errors in six books. All six corrections were published as OCR revision 2. Each download matched its reviewed export byte for byte.
