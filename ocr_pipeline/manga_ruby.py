"""Find small Japanese readings before reconstructing manga dialogue."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass


_KANJI = re.compile(r"[一-鿿㐀-䶿豈-﫿\U00020000-\U000323af々〆〇]+")
_KANA = re.compile(r"[ぁ-ゖゝゞー]+")


def _kana(text):
    """Compare scripts without losing small kana, voicing or long vowels."""
    return "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" or c in "ヽヾ" else c
                   for c in unicodedata.normalize("NFKC", text))


@dataclass(frozen=True)
class _Box:
    word: dict
    center: float
    width: int
    start: int
    end: int


def _lines(words, horizontal):
    # Treat horizontal writing as rotated vertical writing. In this frame
    # the ruby is always on the right, and the reading direction is down.
    boxes = []
    for word in words:
        box = word.get("bounding_box") or {}
        if not all(type(box.get(k)) is int for k in ("x", "y", "w", "h")):
            continue
        x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
        if min(w, h) <= 0 or not word.get("text"):
            continue
        if horizontal:
            x, y, w, h = -y - h, x, h, w
        boxes.append(_Box(word, x + w / 2, w, y, y + h))

    # Vision may put each kanji in a separate paragraph or even block.
    # Group by location alone, keeping differently sized text separate.
    columns = []
    for box in sorted(boxes, key=lambda b: b.center):
        if columns:
            first = columns[-1][0]
            width = min(first.width, box.width)
            if (box.center - first.center <= .36 * width
                    and max(first.width, box.width) <= 1.65 * width):
                columns[-1].append(box)
                continue
        columns.append([box])
    for column in columns:
        run = []
        for box in sorted(column, key=lambda b: b.start):
            if run:
                gap = (box.start - run[-1].end) / min(run[-1].width, box.width)
                if not -.30 <= gap <= .85:
                    yield run
                    run = []
            run.append(box)
        yield run


def _text(run):
    return "".join(b.word["text"] for b in run)


def _parents(line):
    # A reading may cover part of a column but never part of an OCR word.
    for i, box in enumerate(line):
        if not _KANJI.fullmatch(box.word["text"]):
            continue
        for j in range(i, min(i + 8, len(line))):
            if not _KANJI.fullmatch(line[j].word["text"]):
                break
            yield line[i:j + 1]


def _bounds(run):
    boxes = [b.word["bounding_box"] for b in run]
    x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    return {"x": x, "y": y, "w": max(b["x"] + b["w"] for b in boxes) - x,
            "h": max(b["y"] + b["h"] for b in boxes) - y}


def _match(parents, run, readings, horizontal):
    base, kana = _text(parents), _kana(_text(run))
    if base.startswith("々") or not kana.strip("ーゝゞ"):
        return None
    width = sum(b.width for b in parents) / len(parents)
    height = parents[-1].end - parents[0].start
    edge = sum(b.center for b in parents) / len(parents) + width / 2
    length = run[-1].end - run[0].start
    # Width alone is unreliable. Vision can give a full-sized dialogue
    # column a narrow box. Also measure the spacing per kana and the
    # distance between the centers of the reading and its proposed base.
    pitch = length / len(kana) / width
    size = sum(b.width for b in run) / len(run) / width
    gap = (run[0].center - edge) / width - size / 2
    offset = abs(run[0].start - parents[0].start + run[-1].end - parents[-1].end) / (2 * width)
    if not (.68 <= height / len(base) / width <= 1.38 and offset <= .27
            and .22 <= size <= .63 and -.11 <= gap <= .29 and .26 <= pitch <= .73
            and .35 <= length / height <= 1.50):
        return None
    if len(kana) == 1 and (size > .54 or pitch > .64 or offset > .16):
        return None
    if any(_kana(reading) == kana for reading in readings(base)):
        confidence = .98
    elif (not horizontal and len(kana) >= 3 and .28 <= size <= .54
          and -.04 <= gap <= .22 and .34 <= pitch <= .62
          and offset <= .12 and .88 <= length / height <= 1.12):
        # Names, creative readings and OCR mistakes are hard to
        # distinguish. Even a precise fit needs human review.
        confidence = .80
    else:
        return None
    return {"words": [b.word for b in run], "parents": [b.word for b in parents],
            "text": _text(run), "base": base, "confidence": confidence,
            "bounding_box": _bounds(run)}


def _proposals(lines, readings, horizontal):
    # Consider only complete, isolated kana runs. A convenient dictionary
    # match in the middle of a small dialogue column is not a reading.
    ruby = []
    for line in lines:
        kana = _kana(_text(line))
        if _KANA.fullmatch(kana) and kana.strip("ーゝゞ"):
            ruby.append(line)
    if not ruby:
        return
    for line in lines:
        for parents in _parents(line):
            width = sum(b.width for b in parents) / len(parents)
            edge = sum(b.center for b in parents) / len(parents) + width / 2
            for run in ruby:
                if not edge <= run[0].center <= edge + .65 * width:
                    continue
                match = _match(parents, run, readings, horizontal)
                # Consecutive words such as 後続 and 集団 may have separate
                # readings with no space in between. Split only if every
                # pair is independently aligned and dictionary verified.
                if len(parents) == len(run) > 1 and (not match or match["confidence"] < .95):
                    pairs = [_match([p], [r], readings, horizontal) for p, r in zip(parents, run)]
                    if all(pair and pair["confidence"] >= .95 for pair in pairs):
                        yield from pairs
                        continue
                if match:
                    yield match


def detect_ruby(page, readings):
    """Propose furigana links without editing the page or copying its words.

    readings(base) supplies possible dictionary readings. Scores >= .95
    require a complete normalized match. Lower scores are for review only.
    """
    words = [w for b in page.get("blocks", ()) for p in b.get("paragraphs", ()) for w in p["words"]]
    proposals = [p for horizontal in (False, True)
                 for p in _proposals(list(_lines(words, horizontal)), readings, horizontal)]
    # Never resolve competing parents or duplicate OCR by list order.
    uses = Counter(id(w) for p in proposals for w in p["words"] + p["parents"])
    return [p for p in proposals if all(uses[id(w)] == 1 for w in p["words"] + p["parents"])]
