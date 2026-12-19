"""Build the private reading trial's top 5,000 written headwords offline.

Run python3 reading_trial/frequency.py [path/to/KanjiFlow/tokens.jsonl].
The only output is a JSON map from dictionary spelling to one-based rank.

KanjiFlow/mine.py tokenizes Japanese example sentences from Tatoeba
(https://tatoeba.org/, contributors to the Tatoeba project) with Sudachi.
It selects kanji-bearing content words within the course's character set.
Ranks estimate frequency in those examples, not in Japanese as a whole.
No sentences, readings, personal OCR or review history go into the output.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys


DEFAULT_SOURCE = Path(__file__).resolve().parents[2] / "KanjiFlow" / "tokens.jsonl"


def rank_words(rows, limit=5000):
    counts = Counter()
    for line in rows:
        source, _, tokens = json.loads(line)
        # The file also contains private book material. Use only Tatoeba IDs.
        if source.startswith("T:") and source[2:].isascii() and source[2:].isdigit():
            counts.update(lemma for lemma, _, _ in tokens)
    if len(counts) < limit:
        raise ValueError(f"Only {len(counts)} distinct Tatoeba headwords, expected at least {limit}")
    # Break equal counts by spelling so input order cannot change the tiers.
    ordered = sorted(counts, key=lambda word: (-counts[word], word))
    return {word: rank for rank, word in enumerate(ordered[:limit], 1)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?", default=DEFAULT_SOURCE)
    with parser.parse_args().source.open(encoding="utf-8") as rows:
        ranks = rank_words(rows)
    sys.stdout.buffer.write(json.dumps(ranks, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
