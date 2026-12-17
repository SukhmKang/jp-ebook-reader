"""Repair repeated scans and misplaced runs within vertical OCR columns."""

import math
import re


_DOTS = re.compile(r"[.･・…⋯•·]{2,}")


def _text(words):
    return "".join(word["text"] for word in words)


def _valid(box):
    return (isinstance(box, dict)
            and all(isinstance(box.get(k), (int, float)) and math.isfinite(box[k])
                    for k in ("x", "y", "w", "h"))
            and box["w"] > 0 and box["h"] > 0)


def _same_column(a, b):
    return abs(a["x"] - b["x"]) < .4 * min(a["w"], b["w"])


def _covered(box, earlier):
    # A repeated sentence ending elsewhere in the column must not be lost.
    area = 0
    for prev in earlier:
        w = min(box["x"] + box["w"], prev["x"] + prev["w"]) - max(box["x"], prev["x"])
        h = min(box["y"] + box["h"], prev["y"] + prev["h"]) - max(box["y"], prev["y"])
        area += max(0, w) * max(0, h)
    return area > .4 * box["w"] * box["h"]


def _duplicate(words, boxes):
    """Find a second pass down the same ink, allowing different tokenization."""
    start = 0
    for i in range(1, len(words)):
        last, box = boxes[i - 1], boxes[i]
        if not _same_column(last, box):
            start = i
            continue
        if box["y"] >= last["y"]:
            continue
        first, start = start, i
        top = boxes[first]
        bottom = last["y"] + last["h"]
        tolerance = box["w"] * .2
        if (not _same_column(top, box) or box["y"] < top["y"] - tolerance
                or bottom - box["y"] <= 1.5 * box["w"]):
            continue

        end = i
        while end < len(boxes):
            b = boxes[end]
            if not _same_column(box, b) or b["y"] + b["h"] > bottom + tolerance:
                break
            if end > i and b["y"] <= boxes[end - 1]["y"]:
                break
            end += 1
        if end - i < 2:
            continue
        before = _DOTS.sub("…", _text(words[first:i]))
        repeat = _DOTS.sub("…", _text(words[i:end]))
        if len(repeat) < 3 or repeat not in before:
            continue
        if not all(_covered(b, boxes[first:i]) for b in boxes[i:end]):
            continue
        # Sometimes only the second pass sees the full height of a trailing
        # ellipsis. Keep that pass if it covers the entire first column.
        if (end < len(words) and _DOTS.fullmatch(words[end]["text"])
                and _DOTS.fullmatch(words[i - 1]["text"]) and repeat + "…" == before
                and abs(boxes[end]["y"] - last["y"]) <= tolerance
                and boxes[end]["h"] > last["h"] and _same_column(boxes[end], last)
                and all(_covered(b, boxes[i:end + 1]) for b in boxes[first:i])):
            return first, i
        return i, end
    return None


def _misplaced(boxes):
    """A late run may fill a missing section of a continuous prose column."""
    start = 0
    while start < len(boxes):
        first = boxes[start]
        width = first["w"]
        end = start + 1
        while end < len(boxes):
            b = boxes[end]
            if abs(first["x"] - b["x"]) > .2 * width or abs(width - b["w"]) > .2 * width:
                break
            end += 1
        left, start = start, end
        if end - left < 7:
            continue
        jumps = [i for i in range(left + 1, end) if boxes[i - 1]["y"] > boxes[i]["y"]]
        if len(jumps) != 1:
            continue
        i = jumps[0]
        if i - left < 4 or end - i < 3 or boxes[i - 1]["y"] - boxes[i]["y"] <= width:
            continue
        dest = next(j for j in range(left, i) if boxes[j]["y"] > boxes[i]["y"])
        ordered = boxes[left:dest] + boxes[i:end] + boxes[dest:i]
        # An exact rotation of two runs, with no internal gap as evidence,
        # is safe to undo only on long columns. Avoid short table labels.
        if dest == left and (end - left < 12 or ordered[-1]["y"] - ordered[0]["y"] < 20 * width):
            continue
        if all(-.05 * width <= b["y"] - a["y"] - a["h"] <= width
               for a, b in zip(ordered, ordered[1:])):
            return dest, i, end
    return None


def _repair_words(words, stats, joins):
    boxes = [word.get("bounding_box") for word in words]
    if len(words) < 3 or not all(map(_valid, boxes)):
        return words
    # Each deletion shortens the paragraph and each move sorts a disjoint
    # column. Repeat for triple scans and multiple faulty columns.
    while True:
        duplicate = _duplicate(words, boxes)
        if duplicate:
            i, end = duplicate
            words = words[:i] + words[end:]
            boxes = boxes[:i] + boxes[end:]
            stats["removed"] += end - i
            continue
        move = _misplaced(boxes)
        if not move:
            return words
        dest, i, end = move
        joins[id(words[i])] = id(words[dest])
        words = words[:dest] + words[i:end] + words[dest:i] + words[end:]
        boxes = boxes[:dest] + boxes[i:end] + boxes[dest:i] + boxes[end:]
        stats["reordered"] += end - i


def _drop_stale(word, old, new, start, dest):
    # Only invalidate predictions whose actual source span changed. A
    # normalized target can differ from the original spelling even before
    # edits. In-box ranking keys are JavaScript UTF-16 offsets.
    def stale(rank, offset):
        target = (rank or {}).get("target")
        if not target:
            return False
        previous = old[start + offset:start + offset + len(target)]
        current = new[dest + offset:dest + offset + len(target)]
        return current != previous and current != target

    if stale(word.get("sense_ranking"), 0):
        del word["sense_ranking"]
    ranks = word.get("sense_rankings")
    if ranks:
        utf16 = word["text"].encode("utf-16-le")
        for key in list(ranks):
            if str(key).isdecimal() and 2 * int(key) < len(utf16):
                offset = len(utf16[:2 * int(key)].decode("utf-16-le", "ignore"))
                if stale(ranks[key], offset):
                    del ranks[key]
        if not ranks:
            del word["sense_rankings"]


def repair_layout(page: dict) -> dict:
    """Mutate consistent OCR pages in place. Counts are in original word boxes."""
    stats = {"removed": 0, "reordered": 0}
    if not page or not page.get("blocks"):
        return stats
    blocks = page["blocks"]
    paragraphs = [p for b in blocks for p in b.get("paragraphs") or []]
    if not any(len(p.get("words") or []) >= 3 for p in paragraphs):
        return stats
    if not all(isinstance(p.get("text"), str) for p in paragraphs):
        return stats
    original = _text(paragraphs)
    full = page.get("full_text")
    if full and "".join(full.split()) != original:
        return stats
    if any(b.get("text") is not None and b["text"] != _text(b.get("paragraphs") or [])
           for b in blocks):
        return stats

    updates, joins = {}, {}
    for p in paragraphs:
        words = p.get("words") or []
        if not words or not all(w.get("text") for w in words) or _text(words) != p.get("text"):
            continue
        repaired = _repair_words(words, stats, joins)
        if repaired is not words:
            updates[id(p)] = repaired
    if not updates:
        return stats

    # Keep Vision's original whitespace attached to the following glyph,
    # including line breaks between columns, through deletions and moves.
    chunks = re.findall(r"\s*\S", full) if full else []
    new_text = "".join(_text(updates[id(p)]) if id(p) in updates else p["text"]
                       for p in paragraphs)
    parts = []
    pos = dest = 0
    for p in paragraphs:
        end = pos + len(p["text"])
        if id(p) not in updates:
            parts.extend(chunks[pos:end])
            dest += end - pos
        else:
            starts = {}
            for w in p["words"]:
                starts[id(w)] = pos
                pos += len(w["text"])
            p["words"] = updates[id(p)]
            p["text"] = _text(p["words"])
            for w in p["words"]:
                start = starts[id(w)]
                if chunks and id(w) in joins:
                    # Keep the original column break once. Vision inserts a
                    # spurious newline before a separately recognized run.
                    first = starts[joins[id(w)]]
                    chunks[start] = chunks[first][:-1] + chunks[start][-1]
                    chunks[first] = chunks[first][-1]
                _drop_stale(w, original, new_text, start, dest)
                parts.extend(chunks[start:start + len(w["text"])])
                dest += len(w["text"])
        pos = end
    if full:
        page["full_text"] = "".join(parts) + full[len(full.rstrip()):]
    for b in blocks:
        if b.get("text") is not None:
            b["text"] = _text(b.get("paragraphs") or [])
    return stats
