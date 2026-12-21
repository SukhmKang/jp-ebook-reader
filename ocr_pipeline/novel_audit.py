"""Offline prose checks, plus optional independent reads of uncertain crops."""

from collections import Counter
import re
import unicodedata

from PIL import Image

from novel_layout import repair_layout
from novel_examples import confirm_examples
from novel_numbers import repair_numbers, repair_stops
from novel_ruby import repair_ruby, confirm_ruby
from novel_scan import inspect, paragraphs, _parts
from novel_vision import compare, MODELS
from ocr_glyphs import _ink, _score, _templates

_SMALL = "ぁぃぅぇぉゃゅょっァィゥェォャュョッ"
_LARGE = "あいうえおやゆよつアイウエオヤユヨツ"


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _bounds(children):
    boxes = [c["bounding_box"] for c in children]
    x = min(b["x"] for b in boxes)
    y = min(b["y"] for b in boxes)
    return dict(x=x, y=y, w=max(b["x"] + b["w"] for b in boxes) - x,
                h=max(b["y"] + b["h"] for b in boxes) - y)


def _crop(image, item):
    b = item["bounding_box"]
    x, y, w, h = (b[k] for k in ("x", "y", "w", "h"))
    # Preserve dakuten, but don't include unrelated text from the next cell.
    pad = max(2, round(min(w, h) * .09))
    if item["kind"] == "ruby":
        horizontal = item["horizontal"]
        base = item["base_box"]
        axis = base["h"] if horizontal else base["w"]
        pad = max(3, round(axis * .08))
        # Ink beside the base can be clipped by a wide Google box.
        # Recover the near edge without including the base character.
        if horizontal:
            h = max(h, round(.4 * axis))
        else:
            extra = min(x, max(0, round(.4 * axis) - w))
            x -= extra
            w += extra
    return image.crop((max(0, x-pad), max(0, y-pad), min(image.width, x+w+pad),
                       min(image.height, y+h+pad)))


def _print_match(image, event, font):
    """A second OCR engine alone is insufficient evidence for a substitution."""
    if not font or event["confidence"] < 85:
        return False
    before, after = event["before"], event["after"]
    if not re.fullmatch("[㐀-鿿]{2}", before + after):
        return False
    ink = _ink(_crop(image, event))
    if ink is None:
        return False
    old, new = _templates(font, before), _templates(font, after)
    if not old or not new:
        return False
    score = _score(ink, new)
    return score < 36 and _score(ink, old) - score > 16


def _ends_with_mark(text):
    return len(text) > 1 and text[-1] in "、。"


def _split_mark(words, index, image):
    """A short printed stop must not own half the taps on the preceding kana."""
    word = words[index]
    text, box = word["text"], word["bounding_box"]
    if not _ends_with_mark(text):
        return
    parts = _parts(image, box, box["w"])
    if len(parts) < 2:
        return
    mark = parts[-1]
    height = mark["y"] - box["y"]
    if (.16 < mark["h"] / box["w"] < .5
            and .65 < height / ((len(text)-1) * box["w"]) < 1.5):
        word.update(text=text[:-1], bounding_box=dict(box, h=height))
        words.insert(index+1, dict(text=text[-1], bounding_box=mark))


def _apply(page, events, image=None):
    """Commit from the end so earlier word positions and UTF-16 ranges stay valid."""
    touched = set()
    def position(e):
        return (*e["target"], e.get("offset", -1), e["bounding_box"]["y"])

    for event in sorted(events, key=position, reverse=True):
        bi, pi, wi = event["target"]
        para = page["blocks"][bi]["paragraphs"][pi]
        words = para["words"]
        before, after = event["before"], event["after"]
        off = event.get("offset", 0)
        start = sum(_units(w["text"]) for w in words[:wi])
        if before:
            word = words[wi]
            if word["text"][off:off+len(before)] != before:
                raise ValueError("Novel correction no longer matches the source word")
            start += _units(word["text"][:off])
        end = start + _units(before)
        ruby = para.get("ruby", [])
        if any(r["start"] < end and start < r["end"] for r in ruby):
            event["reason"] = "overlaps_ruby"
            continue
        if before:
            word["text"] = word["text"][:off] + after + word["text"][off+len(before):]
            word["bounding_box"] = (event["bounding_box"] if event.get("kind") == "clipped_stop"
                                    else _bounds([word, event]))
        else:
            if "trim_previous_to" in event:
                # The omitted punctuation was inside the preceding tap box.
                b = words[wi-1]["bounding_box"]
                b["h"] = event["trim_previous_to"] - b["y"]
            words.insert(wi, dict(text=after, bounding_box=event["bounding_box"]))
        if image is not None and _ends_with_mark(after):
            _split_mark(words, wi, image)
        for r in ruby:
            if r["start"] >= end:
                r["start"] += _units(after) - _units(before)
                r["end"] += _units(after) - _units(before)
        event["action"] = "fixed"
        touched.add((bi, pi))
    for bi, pi in touched:
        block = page["blocks"][bi]
        para = block["paragraphs"][pi]
        para["text"] = "".join(w["text"] for w in para["words"])
        para["bounding_box"] = _bounds(para["words"])
        block["text"] = "".join(p["text"] for p in block["paragraphs"])
        block["bounding_box"] = _bounds([w for p in block["paragraphs"] for w in p["words"]])
    if touched:
        page["full_text"] = "\n".join(p["text"] for p in paragraphs(page))


def audit_page(page, image, directory, symbols, font):
    """Run all geometry changes before addressing individual letters by position."""
    events = repair_numbers(page, image)
    events.extend(repair_stops(page, image))
    events.extend(repair_ruby(page, image))
    events.extend(repair_layout(page))
    stats, evidence = inspect(page, image, directory, symbols)
    for item in evidence:
        if item["kind"] == "missing_stop":
            item["proof"] = "printed_ring"
        if item["kind"] == "disagreement" and _print_match(image, item, font):
            item["proof"] = "font_and_second_ocr"
    events.extend(evidence)
    return dict(scan=stats, events=events)


def _propose(item, text):
    if item["kind"] == "disagreement":
        if text == item["before"]:
            item["action"] = "confirmed"
        # Both independent visual readings must corroborate the alternative.
        # Size-only kana and the loss of small voicing marks are especially
        # unreliable in isolated crops. Keep those for review.
        old = item["before"]
        if (text == item["after"] and text not in _SMALL and old not in _SMALL
                and abs(ord(old) - ord(text)) != 0x60
                and not unicodedata.normalize("NFD", old).startswith(text)):
            item["proof"] = "second_ocr_and_two_models"
    elif item["kind"] == "missing_text":
        if "reason" in item:
            return
        box, size = item["bounding_box"], item["cell"]
        if not re.fullmatch(r"[ぁ-ヺ㐀-鿿々ーA-Za-z0-9ⅰ-ⅿⅠ-Ⅿ。、！？…「」()（）・!?]{1,4}", text):
            return
        # Even two models can agree on a full-sized つ when the printed
        # first letter in a multi-character omission is actually small.
        if text[0] in _LARGE and (item.get("first_width", size) < .69 * size
                                  or item.get("first_height", size) < .54 * size):
            return
        # A short vertical word must fit the measured number of cells. A
        # side-by-side pair of digits is a single cell.
        cells = 1 if re.fullmatch("[0-9]{2}|cm|kg|cc", text) else len(text)
        if not (cells - .85 < box["h"] / size < cells * 1.35):
            return
        letter = text.rstrip("。、")
        if len(letter) == 1 and letter in _LARGE + _SMALL:
            if letter in _LARGE and item["ink_width"] < .7 * size:
                return
            if letter in _SMALL and item["ink_width"] > .8 * size:
                return
        item.update(after=text, proof="uncovered_ink_and_two_models")


def _eligible(event):
    return (event["action"] == "review" and "proof" not in event and
            (event["kind"] == "missing_text" and "reason" not in event or
             event["kind"] == "disagreement" or
             event["kind"] == "ruby" and event.get("reason") in ("missing", "clipped")))


def finish(pages, rows, directory, meter):
    """Batch small monochrome crops across pages, never send a whole page."""
    confirm_examples(pages, rows, directory)
    pending, crops = [], []
    for row in rows:
        events = row.get("novel", {}).get("events", [])
        targets = [e for e in events if _eligible(e)]
        if meter and targets:
            i = row["page"] - 1
            with Image.open(directory / f"page_{i:04d}.jpg") as source:
                image = source.convert("L")
                for event in targets:
                    crop = _crop(image, event)
                    if max(crop.size) > 512 or crop.width * crop.height > .025 * image.width * image.height:
                        continue
                    pending.append((i, event))
                    crops.append(crop)
    if crops:
        for (i, event), votes in zip(pending, compare(crops, meter), strict=True):
            event["visual"] = dict(zip(MODELS, votes))
            first, second = votes
            if {first, second} == {"IV", "Ⅳ"} and event["kind"] == "missing_text":
                first = second = "Ⅳ"
            if first and first == second:
                if event["kind"] != "ruby":
                    _propose(event, first)
    counts = Counter()
    for row in rows:
        if "novel" not in row:
            continue
        events = row["novel"]["events"]
        page = pages[row["page"] - 1]
        verified = [e for e in events if "proof" in e and "target" in e]
        image = None
        if any(_ends_with_mark(e["after"]) for e in verified):
            with Image.open(directory / f"page_{row['page']-1:04d}.jpg") as source:
                image = source.convert("L")
        _apply(page, verified, image)
        # Attaching a clipped reading removes a block. Do this last, when
        # there are no more edits addressed by block or paragraph index.
        for e in events:
            if e["kind"] == "ruby" and e.get("visual"):
                first, second = e["visual"].values()
                if first and first == second and confirm_ruby(page, e, first):
                    e.update(action="fixed", after=first, proof="two_models")
        events.extend(repair_layout(page))
        counts.update(e["action"] for e in events)
    return dict(counts)
