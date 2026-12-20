# Reader maintenance

## Choose the OCR pipeline by book type

Inspect a few interior pages if the format is unclear. The PDF extension and Japanese writing direction alone do not distinguish manga from novels.

- **Manga** (panels, balloons, illustrated dialogue) → [manga workflow](docs/manga-ocr.md). For a new volume get the original Google export with `venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --manga-source`. Feed that export and PDF into `ocr_pipeline/manga_pipeline.py`. Review reading order, handwritten asides and furigana against the scans. Score the **reviewed local candidate** with `rerank_ocr.py` and publish with `ocr_pipeline/publish_manga.py`. Never feed a reconstructed volume back into the pipeline.
- **Novels and continuous prose** → [prose workflow](docs/ocr-pipeline.md). Use `venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --local-only`. For a hosted novel add `--repair-existing`. Prefer the two-model visual check with `--vision-budget-usd N` when approved to send numbered text crops. For Jev use `--rerank-senses --budget-usd M` on this same command. This runs the whole-book audit and reader checks before scoring, then replays the decisions. Review unresolved items in `ocr_pipeline/cache/reports/BOOK.html`. Use the same audited pipeline for publication.
- **Sense-only updates** → [Jev workflow](docs/sense-reranking.md). `rerank_ocr.py --from-r2` scores the currently hosted text. It cannot pick up local OCR changes.

Work from the repository root. Do not run `bulk_ocr_upload.py` across mixed books. It uses the prose pipeline and can publish directly. Check scope and budget before paid calls or R2 writes. `--local-only` suppresses publication, but Google Vision or Jev can still receive data.

Keep PDFs, credentials, local caches and review images out of Git. Preserve offline use. Dictionary lookup, furigana tap targets and saved sense decisions must work after a cold offline restart. Run the relevant reader audits before publishing, verify the R2 readback and retain the prior export for rollback.

Keep R2 private. Verify published bytes with the pipeline's authenticated S3 client. For end-to-end checks, [pair the reader](backend/deploy/README.md) in a separate browser profile. The Pages Function reads R2 with a short-lived ticket issued by the VPS. Never put credentials or pairing codes in Vite settings, URLs, logs or Git. Deploy from a clean checkout to exclude the local dictionary under `app/public/dict/`.
