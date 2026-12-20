# Contextual dictionary senses with Jev

The reader can highlight a JMdict meaning offline. During book preparation, the Python pipeline sends short Japanese passages and candidate definitions to [Jev 1.16 on OpenRouter](https://openrouter.ai/typesafe/jev-1.16). The resulting book contains compact decisions. The browser needs no API key, model download or network request for a dictionary tap.

## Prepare a book

For new novels and OCR repairs, use the [audited novel command](ocr-pipeline.md) with `--rerank-senses --budget-usd M`. The standalone commands below deliberately preserve the exact supplied OCR. Use them for sense-only updates and reviewed manga exports. They cannot check printed ink or pick up unsubmitted OCR edits.

Run from the repository root. Install the usual dependencies from `ocr_pipeline/requirements.txt` and the Node dependencies in `app/`. The builder needs the same JMdict v4 file and Kuromoji assets as the reader. If the dictionary is missing, rebuild it from the matching JMdict source with `(cd app && node scripts/build_dict.js ../jmdict-eng-3.6.2.json)`.

The default command reads the local file and estimates cost without a network connection or a key. To estimate directly from the current R2 object, use the second command. It needs the usual R2 credentials and only reads from R2.

```sh
venv/bin/python rerank_ocr.py /path/to/BOOK.json
venv/bin/python rerank_ocr.py --from-r2 BOOK.json
```

For scoring, set `OPENROUTER_API_KEY` in the environment or the ignored `ocr_pipeline/.env`. Only run this step for books approved for external processing. Jev receives passages up to 256 characters, highlighted excerpts, grammar hints and the candidate descriptions. Each question includes a “none” choice. Book filenames, PDFs, page images, box coordinates and local sense IDs stay local.

```sh
venv/bin/python rerank_ocr.py /path/to/BOOK.json --apply --budget-usd 2
node app/scripts/audit_senses.js ocr_pipeline/cache/jev/books/BOOK.json
```

- The original stays intact. Completed files go to `ocr_pipeline/cache/jev/books/` or an explicit `--output-dir`. Keep this directory and the SQLite cache private.
- The budget is shared across all books in one invocation. An unconfirmed request retains a conservative full-context reservation. A retry is another request. A rerun starts a fresh budget, so check prior charges first.
- Rerunning reuses matching decisions from `ocr_pipeline/cache/jev/decisions.sqlite3`. Keys include the exact question, passage, target position, dictionary, model and candidates. Changed questions need new decisions. The estimate is before reuse and includes 10% allowance. OpenRouter's reported usage determines the actual charge.
- The defaults are four parallel requests and up to 24 questions per request. Questions share a passage. `--workers` and `--batch-size` can be lowered. A failed response stops the book and leaves completed batches available for resumption.
- For new scans, the single-book and bulk OCR commands accept `--rerank-senses --budget-usd 2`. This is opt-in. The OCR commands normally publish completed books. Add `--local-only` to prevent uploads. Google Vision and Jev can still be called. Offline `--review-json` excludes scoring.

## What the reader shows

The request builder and popup share segmentation, inflection rules, contextual readings, candidate filtering and the passage window. Each location uses its actual start in the OCR box, including starts inside a box. Text may include adjacent dialogue from the same block. JavaScript word offsets count UTF-16 units and Jev offsets count Unicode code points.

Only ambiguous eligible meanings go to Jev. The reader checks the target, dictionary, context, offset and candidate set before using a decision. A star requires a winning dictionary sense with score at least 0.60 and a lead of at least 0.25 over the runner-up, including “none”. These are display heuristics. Low confidence and explicit abstention leave the ordinary grammar-aware order intact and show a comparison hint. Missing or outdated data simply uses dictionary order with grammar hints. Other readings and senses stay accessible.

A tap on part of a compound may show the full expression first. Shorter readings are still selectable. A manual query never inherits a prediction from a different word. The tokenizer has a retry control if analysis fails.

## Migration and publication

Deploy the v3-capable reader before publishing v3 books. Earlier exports remain readable, with v2 predictions ignored by the new reader. [Pair the device](../backend/deploy/README.md) in Library to download new OCR and dictionary data. The first paired online open checks older imports even if an old reader recorded a newer timestamp. Until a book has v3 predictions, the reader uses its saved server timestamp to check for updates with a one-byte GET when you open the book, reconnect or return to the reader. Ranked books normally check once a day. The cached PDF, dictionary and saved predictions remain available offline and after revocation.

Publish only after reviewing the local output and verifying the source. The following command can call Jev for cache misses and **writes to R2**.

```sh
venv/bin/python rerank_ocr.py --from-r2 BOOK.json --apply --budget-usd 2 --upload
```

Publication validates the book, including in-box offsets and decision counts, checks that OCR and its revision still match, backs up the old bytes under `backups/pre-jev/<sha256>/BOOK.json`, writes conditionally against the original ETag and verifies the result. A changed live source or invalid book stops replacement. Each book is published independently. Refreshes check OCR revision separately from decision revision.

## Norwegian Wood validation, December 2026

The local 528-page run used 48,771,027 billed input tokens and cost $1.0242 before small pilots. [TypeSafe's pricing schedule](https://docs.typesafe.ai/models) lists $0.021 per million input tokens through December 31, 2026 UTC and $0.042 afterward. The 56-book estimate, adjusted using this novel's actual usage, was roughly $9 during the discount or $18 at standard pricing. Genre, dictionary, batching and reuse affect the total.

- On PDF page 64, the old model picked an anatomical sense of アレ. Adding more text alone sometimes led Jev to another wrong euphemism. With nearby dialogue and a prompt that distinguishes an indirect reference from a literal sense, the top choice was “that thing”. It stayed unstarred because the lead was narrow.
- Two agents independently recorded acceptable answers before seeing predictions for 48 content words and 34 grammatical or pronominal items. They judged 70 of 72 stars acceptable, one unclear and one wrong. A separate ten-item は stress test exposed another wrong star and a disputed one. These small AI-reviewed samples predate the corrections. They do not measure book-wide accuracy.
- The misses led to changes for taps inside 気がつく, 思いだせない and ないことには and for negative verb endings. A cache-only rebuild eliminated 583 unnecessary decisions. All 128,193 remaining exact starts matched the reader, including 4,235 inside boxes. Of these, 108,092 had a star, 8,588 were explicit abstentions and 11,513 had insufficient confidence. Replay checks placement and display only.
- A local Chromium test upgraded a legacy copy, closed the browser and reopened it offline. It checked pages 8, 9, 30, 64 and the repaired page 252. Physical iOS storage and eviction behavior still need device testing.

## Local checks

```sh
venv/bin/python -m unittest discover -s ocr_pipeline -p 'test_*.py'
(cd app && npm test && npm run lint && npm run build)
venv/bin/python app/test/offline_smoke.py
```

The smoke test uses local fixtures and a separate browser profile. See its module header for browser and build options. The exact-start audit exits with a failure on a missing or misapplied saved decision.
