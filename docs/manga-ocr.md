# Manga OCR

This is a local candidate builder. It does not write to R2, deploy the app, run dictionary sense selection or replace the input book. The original OCR export and matching PDF are required. The source stays available for comparison and rollback.

## Prepare one volume on demand

On a configured machine, run from the repository root. Set `BOOK` to the PDF filename without its extension. For a hosted book, use the exact bytes of the original R2 export in `ocr_pipeline/cache/manga/originals/BOOK.json`. Check the PDF edition and page count. Never reprocess a book with `manga: true` blocks as the Google source. For a new manga, run `venv/bin/python ocr_pipeline/ocr_pipeline.py pdfs/BOOK.pdf --manga-source` first and set `SOURCE=ocr_pipeline/cache/manga/source/BOOK.json` to the resulting file. This may call Google Vision and skips the novel audit, Jev and publication. Keep PDFs, original exports, models and credentials out of Git.

The following uses the paid visual checks. Set `OPENROUTER_API_KEY` in your shell first. The ceiling includes **all** previous spending and reservations in this machine's shared ledger. Check the current total first and set `LIMIT` to an authorized cumulative dollar amount above it.

```sh
BOOK=jojo_3
M=ocr_pipeline/cache/manga
if [ -f "$M/paid/spend.sqlite" ]; then
  sqlite3 -readonly "$M/paid/spend.sqlite" 'SELECT COALESCE(SUM(nano),0)/1e9 FROM calls;'
fi
"$M/tools/bin/python" ocr_pipeline/manga_pipeline.py \
  --pdf "pdfs/$BOOK.pdf" --source "${SOURCE:-$M/originals/$BOOK.json}" \
  --output "$M/runs/$BOOK" --recognizer-python venv-reranker/bin/python \
  --vision --budget "${LIMIT:?Set the cumulative USD ceiling first}"
```

Open `ocr_pipeline/cache/manga/runs/BOOK/review.html` to check the result. For local-only processing, omit both `--vision` and `--budget` and use a separate output folder. Preparing one volume leaves the hosted reader unchanged.

## Score and publish a reviewed volume

Check flagged regions against the scans, especially overlapping columns, missing handwritten lines and ruby. Keep reviewed corrections in a separate `BOOK.json` and set `CANDIDATE` to that file if needed. Update word boxes, paragraph, block and page text together. Run [sense selection](sense-reranking.md) on this exact file. The sense-only `--from-r2` option reads the old hosted OCR. Leave both `--from-r2` and `--upload` off here.

```sh
RUN="$M/runs/$BOOK"
CANDIDATE="$RUN/candidate/$BOOK.json"
RANKED="$M/runs/ranked/$BOOK.json"
venv/bin/python rerank_ocr.py "$CANDIDATE"   # offline estimate
# With permission to send passages to Jev and a suitable per-run budget
venv/bin/python rerank_ocr.py "$CANDIDATE" --output-dir "$M/runs/ranked" --apply --budget-usd 2
node app/scripts/audit_manga.js "$RANKED"
node app/scripts/audit_senses.js "$RANKED"
venv/bin/python ocr_pipeline/publish_manga.py --run "$RUN" --candidate "$CANDIDATE" --ranked "$RANKED"
```

The last command only reads R2. It checks for a full run, matching reviewed text and positions, embedded Jev decisions and an unchanged live source. For a first publication add `--new` to require an absent key. Check real taps in a cold offline reader. When authorized to publish, repeat the last command with `--apply`. It backs up the old bytes under `backups/pre-manga/<sha256>/BOOK.json`, conditionally writes the root JSON and verifies the result through the authenticated R2 client. In a [paired test browser](../backend/deploy/README.md), import the matching PDF and check the reviewed dialogue order and furigana. No PDF upload or reader deployment is needed.

Check prose afterwords separately. Dense vertical text may span two tiers within a single region. Read the entire upper tier before starting the lower one. If a response is truncated or malformed even after splitting a sheet down to a single crop, the pipeline discards that response and flags the region with `invalid-transcript`. Inspect it manually in the review before publishing.

## What runs

1. Rasterize each page with Poppler. Run the pinned [comic text and balloon detector](https://huggingface.co/ogkalu/comic-text-and-bubble-detector/tree/16e8a622f91fabc6b5b65c96d32d1183f8843546) locally. Associate words with regions individually, even when Google put multiple panels into a single paragraph.
2. Identify vertical and horizontal writing, then use Japanese column order inside a balloon. For page order, inspect the scan for horizontal tiers, vertical separators, solid borders and slanted gutters before applying a spatial fallback. Undetected source fragments stay separate at the end of the page. These include folios, signs, effects and occasionally real speech.
3. Look for small kana aligned to a base word, including readings in other OCR blocks. Check JMdict. Optional visual verification can also recover missing columns, partial-word readings and creative spellings. The local second opinion uses [Manga OCR](https://huggingface.co/kha-white/manga-ocr-base/tree/aa6573bd10b0d446cbf622e29c3e084914df9741).
4. In the paid mode, two models independently transcribe numbered text crops. No book name, PDF, source OCR, or sense history goes into the request. A crop can contain surrounding artwork. Reject missing or shifted response labels and retry with smaller sheets. Only change a transcript with corroboration from a second reading. Preserve matching word coordinates and use observed ink to position missing text. Mark conflicts and uncertain boxes for review.
5. Export one paragraph per reconstructed region. Printed readings live in paragraph.ruby as UTF-16 ranges with the base text, printed kana, tap coordinates and confidence. This keeps them out of search text. A tap on the reading maps to the base. The reader can use a reliable reading to prioritize dictionary entries and includes it in the decision key. Old sense rankings are discarded on changed books. Rerank approved exports before publication.
6. The book and dictionary are usable offline after import. No runtime OCR or remote inference is required in the reader.

## Build and replay

From the repository root, use Python 3.11 or newer and install Poppler with pdfinfo and pdftoppm on PATH. On a fresh checkout, install the app dependencies and build the [same JMdict v4 index as the reader](sense-reranking.md#prepare-a-book) from the matching dictionary source. The following creates an isolated environment and downloads the pinned detector. Its SHA-256 is checked before loading.

```sh
(cd app && npm install && node scripts/build_dict.js ../jmdict-eng-3.6.2.json)
M=ocr_pipeline/cache/manga
python3.11 -m venv "$M/tools"
"$M/tools/bin/python" -m pip install -r ocr_pipeline/requirements-manga.txt
curl -fL https://huggingface.co/ogkalu/comic-text-and-bubble-detector/resolve/16e8a622f91fabc6b5b65c96d32d1183f8843546/detector.onnx -o "$M/detector.onnx"
```

The default mode is local. The dictionary defaults to app/public/dict/jmdict.json. Use a fresh output directory per source and configuration. Page numbers are one-based PDF pages. An incomplete selection creates previews only.

```sh
"$M/tools/bin/python" ocr_pipeline/manga_pipeline.py \
  --pdf pdfs/BOOK.pdf --source /path/to/BOOK.json \
  --pages 10,27-30 --output "$M/BOOK-local"
```

The optional local recognizer needs a separate Python environment and a cached copy of the pinned Manga OCR checkpoint. On a new machine, run this setup once while online. The recognizer refuses to download a missing model at runtime.

```sh
python3.12 -m venv venv-reranker
venv-reranker/bin/python -m pip install torch==2.14.0 transformers==5.17.0 huggingface_hub==1.32.0 numpy Pillow
venv-reranker/bin/python -c 'from huggingface_hub import snapshot_download; snapshot_download("kha-white/manga-ocr-base", revision="aa6573bd10b0d446cbf622e29c3e084914df9741", allow_patterns=["config.json", "pytorch_model.bin", "vocab.txt"])'
```

For the validated configuration, add the following options to the local processing command, select a different output folder and omit --pages for a complete book. Only use this mode with permission to send text crops through OpenRouter. Set OPENROUTER_API_KEY in the environment.

```sh
--recognizer-python venv-reranker/bin/python --vision --budget USD_LIMIT
```

The limit is cumulative across runs using the shared ocr_pipeline/cache/manga/paid/spend.sqlite ledger. Each request reserves its maximum expected cost in a transaction. A transport failure retains the reservation and can retry once. The validation tool accepts up to $100. Check rates before new paid campaigns. Responses are keyed by the request bytes, including the image, prompt and model. Repeating the same command reuses scans, detections, local transcriptions and paid responses. Append --cache-only to replay with no API calls. A cache miss then stops the replay.

The output directory contains a browser-readable review.html, page evidence, scan images, summary.json and, for complete runs, candidate/BOOK.json. Keep this material private. Retain the original input. Review the flagged rows beside the scans before running the separate sense-selection and publication steps. The HTML opens from disk and uses relative paths to scans. The arrows navigate pages, the overlay selects a region and Compare readings shows the different transcripts.

```sh
node app/scripts/audit_manga.js "$M/BOOK/candidate/BOOK.json"
"$M/tools/bin/python" -m unittest discover -s ocr_pipeline -p 'test_*.py'
(cd app && npm test && npm run lint)
```

## Validation on December 16, 2026

The 200-page sample covers 46 volumes and 1,351 proposed regions. It includes the previous one-page-per-volume audit, difficult cases, and additional interior pages selected for varying amounts of text and small kana. The 208-page JoJo volume 2 pilot includes seven of the same pages. There are 401 distinct pages across both runs. The labels are separate visual readings by agents, not a professionally annotated corpus. Metrics below cover different subsets. Some examples were used to guide fixes.

| Check | Result | Scope |
| --- | --- | --- |
| Main text | 235 source errors, 46 after reconstruction across 3,580 reference characters | 298 dialogue/caption regions on 40 pages, edit distance on normalized letters and numbers. Punctuation excluded. Four Chinese regions excluded. Small kana count. |
| Fresh main-text subset | 149 to 39 errors across 2,350 characters | 178 regions on 20 of the pages above. A few discrepancies involve genuinely printed asides omitted by the reference. |
| Reading order | 750/752 correct pairs in development, 756/762 on separate pages | 40 pages per set. The separate set also got 191/193 adjacent pairs in the correct relative order. Excludes undetected bubbles. |
| Printed furigana | 372 exact matches among 375 emitted and 383 labeled pairs | 34 pages in three sets. Exact base and reading, repeated pairs counted per page. A different split of a compound counts as a mismatch. |
| Scan-based taps | 96/96 reached the intended printed reading after refinement | Approximate ruby centers marked on original scans across 12 pages. These points helped tune the final alignment. |
| Generated target centers | 18,172/18,197 body and 342/342 ruby on sample pages | Tests touch routing inside supplied boxes, independent of scan alignment. |
| Full volume | 17,528/17,545 body and 2,140/2,140 ruby centers, 19,228/19,260 ruby inset points | All 208 pages parsed. No previously nonempty page lost all text. |
| Offline | Eight of eight touchscreen lookups passed | Local production build, persisted PDFs and dictionary, Chromium closed and restarted offline. Both glyphs plus the printed reading of 躊躇, both glyphs of 地面 and all three glyphs of 自転車 across columns. |

The 10-page pilot ruby check initially matched 127 of 135 annotated pairs. Giving aligned source columns more weight raised that to 130. The final set includes one merged compound and misses a few readings, including one unconventional katakana reading. Performance depends on scan quality. Short handwritten responses, small voicing marks, parallel conversations and unframed captions remain risky. The scores don't measure every missed region on the page. In the pilot 36 regions had unconfirmed transcripts, two could not be aligned, and 84 had at least one unresolved ruby anchor. The flags overlap. Review them before publishing.

The two primary visual models were GPT-6.2 Sol and Gemini 4 Neon. Jev was tested on 90 cropped disagreements and chose the proposed change 80 times, Google nine times, and abstained once. It backed the wrong spelling in a visually checked case involving 水ブロ. The pipeline keeps Jev out of automatic image corrections. Its existing dictionary sense-selection role is separate.

OpenRouter reported $9.30546 across the tests. Three failed requests retained reservations totaling $0.48, bringing the conservative total to $9.79. The sample suggests roughly $250 for 10,883 pages at similar rates and text density, before cache reuse. This is an extrapolation, excluding new Google OCR, dictionary sense selection and local compute. No collection run or publication is included.
