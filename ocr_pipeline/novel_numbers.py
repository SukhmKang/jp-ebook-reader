"""Verify tate-chu-yoko numerals and isolated zeros against the printed page."""

import re
from datetime import date
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from novel_layout import _bounds
from ocr_glyphs import glyph_font


# Vision sometimes groups punctuation or a unit in the same box as the number.
_NUMBER = re.compile(r"([。、]?)([0-9]{1,3}|[0-9]\.[0-9])(㎝|㎏|cc)?")
_DATE = re.compile(r"(?<!\d)(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:[(（]([月火水木金土日])(?:曜(?:日)?)?[)）])?")
_SIZE = (16, 24)


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _normalize(ink):
    cropped = ink.crop(ink.getbbox())
    return cropped.resize(_SIZE, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(.75))


@lru_cache(maxsize=1)
def _templates():
    # Local print styles only. The bundled Pillow font is scalable on Pillow 10.1+.
    samples = {str(i): [] for i in range(10)}
    for name in ("Times.ttc", "Helvetica.ttc", "Times New Roman.ttf", "Arial.ttf",
                 "DejaVuSerif.ttf", "DejaVuSans.ttf", glyph_font(), None):
        try:
            font = ImageFont.truetype(str(name), 64) if name else ImageFont.load_default(size=64)
        except (OSError, ValueError, TypeError, ImportError):
            continue
        for digit, examples in samples.items():
            image = Image.new("L", (112, 112), 0)
            ImageDraw.Draw(image).text((8, 2), digit, font=font, fill=255)
            if image.getbbox():
                examples.append(_normalize(image))
    return samples if all(samples.values()) else {}


def _read_digit(ink, templates):
    def distance(sample):
        diff = ImageChops.difference(ink, sample)
        return sum(diff.tobytes()) / (diff.width * diff.height)

    scores = sorted((min(map(distance, examples)), char) for char, examples in templates.items())
    best, digit = scores[0]
    return digit, best, scores[1][0] - best


def _runs(projection):
    start = None
    for pos, value in enumerate(projection + [0]):
        if value and start is None:
            start = pos
        elif not value and start is not None:
            yield start, pos
            start = None


def _vertical(words, index):
    """Require another box of similar width immediately above or below."""
    b = words[index]["bounding_box"]
    w = b["w"]
    for j in (index - 1, index + 1):
        if 0 <= j < len(words):
            a = words[j]["bounding_box"]
            dx = a["x"] + a["w"] / 2 - b["x"] - w / 2
            gap = (b["y"] - a["y"] - a["h"] if j < index
                   else a["y"] - b["y"] - b["h"])
            if abs(dx) < .28*w and .68*w < a["w"] < 1.5*w and -.25*w < gap < 1.5*w:
                return True
    return False


def _pair(image, box, match):
    """Require two distinct, centered ink components of nearly equal height."""
    x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
    if w < 23:
        return None
    # A digit box can be very shallow. Center the search on it and extend
    # slightly past the edges to avoid clipping the rightmost digit.
    start, end = y + (w if match[1] else 0), y + h - (w if match[3] else 0)
    if not 0 < end - start <= 1.3*w:
        return None
    center = (start + end) / 2
    left, top = max(0, x-round(.22*w)), max(0, start-w)
    bounds = (left, top, min(image.width, x+w+round(.22*w)), min(image.height, end+w))
    pixels = image.crop(bounds).convert("L").point(lambda p: 255 if p < 140 else 0)
    rows = list(_runs(pixels.getprojection()[1]))
    if not rows:
        return None
    first, last = min(rows, key=lambda span: abs(sum(span)/2 + top - center))
    if abs((first+last)/2 + top - center) > .3*w or not .45*w < last-first < w:
        return None

    cell = pixels.crop((0, first, pixels.width, last))
    cols = list(_runs(cell.getprojection()[0]))
    if len(cols) != 2:
        return None
    (a, b), (c, d) = cols
    if (abs(left + (a+d)/2 - x - w/2) > .2*w or not .55*w < d-a <= 1.15*w
            or c-b > .35*w):
        return None
    digits = []
    for l, r in cols:
        part = cell.crop((l, 0, r, cell.height))
        _, t, _, bottom = part.getbbox()
        if not .15*w <= r-l < .57*w or bottom-t < .85*cell.height:
            return None
        digits.append(_normalize(part))
    return digits


def _date_conflicts(text):
    for match in _DATE.finditer(text):
        year, month, day, weekday = match.groups()
        try:
            # Allow February 29 when no year is printed. Never assume this year.
            stamp = date(int(year or 2000), int(month), int(day))
        except ValueError:
            yield match
            continue
        if year and weekday and "月火水木金土日"[stamp.weekday()] != weekday:
            yield match


def _audit_paragraph(para, image, report):
    words = para["words"]
    changes = {}
    pos = 0
    for i, word in enumerate(words):
        text = word["text"]
        start = pos
        pos += _units(text)
        match = _NUMBER.fullmatch(text)
        if not match or not _vertical(words, i):
            continue
        digits = _pair(image, word["bounding_box"], match)
        if not digits or not _templates():
            continue
        readings = [_read_digit(digit, _templates()) for digit in digits]
        value = "".join(r[0] for r in readings)
        if value == match[2]:
            continue
        after = match[1] + value + (match[3] or "")
        error = max(r[1] for r in readings)
        margin = min(r[2] for r in readings)
        event = dict(kind="vertical_number", action="review", before=text, after=after,
                     bounding_box=word["bounding_box"], score=round(error, 2), margin=round(margin, 2),
                     context="".join(w["text"] for w in words[max(0, i-3):i+4]))
        report.append(event)
        # Mean pixel error (0–255) and distance to the next best digit.
        if error > 42 or margin < 10:
            continue
        if any(r["start"] < pos and start < r["end"] for r in para.get("ruby", [])):
            continue
        changes[i] = (event, pos)

    proposed = "".join(changes[i][0]["after"] if i in changes else w["text"]
                       for i, w in enumerate(words))
    conflicts = list(_date_conflicts(proposed))
    if conflicts:
        for conflict in conflicts:
            report.append(dict(kind="calendar", action="review", before=conflict.group(),
                               bounding_box=para.get("bounding_box") or words[0]["bounding_box"]))
        return False
    if not changes:
        return False
    # Compare original offsets while shifting ruby in reverse text order.
    for i, (event, stop) in reversed(changes.items()):
        event["action"] = "fixed"
        words[i]["text"] = event["after"]
        shift = _units(event["after"]) - _units(event["before"])
        for ruby in para.get("ruby", []):
            if ruby["start"] >= stop:
                ruby["start"] += shift
                ruby["end"] += shift
    para["text"] = proposed
    return True


def repair_numbers(page: dict, image: Image.Image) -> list[dict]:
    """Check printed digit pairs and calendar consistency, mutating only confident reads."""
    if image.size != (page["width"], page["height"]):
        raise ValueError("Page size differs from numeric OCR input")
    report = []
    changed = False
    for block in page["blocks"]:
        if block.get("manga"):
            continue
        for para in block["paragraphs"]:
            if re.search(r"[0-9]", para["text"]) and _audit_paragraph(para, image, report):
                changed = True
                block["text"] = "".join(p["text"] for p in block["paragraphs"])
    if changed:
        page["full_text"] = "\n".join(p["text"] for b in page["blocks"] for p in b["paragraphs"])
    return report


def _ring(image, box):
    """Require a round outline with an open center and ink on all four sides."""
    x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
    pad = max(2, round(.3 * w))
    area = (max(0, x - pad), max(0, y - pad),
            min(image.width, x + w + pad), min(image.height, y + h + pad))
    ink = image.crop(area).convert("L").point(lambda p: 255 if p < 150 else 0)
    bounds = ink.getbbox()
    if not bounds:
        return False
    mark = ink.crop(bounds)
    if not (.8 < mark.width / mark.height < 1.25 and .7 * w < mark.width < 1.3 * w):
        return False
    ring = mark.resize((9, 9))
    return (ring.crop((3, 3, 6, 6)).getextrema()[1] < 85
            and min(ring.getpixel(pt) for pt in [(0, 4), (4, 0), (8, 4), (4, 8)]) > 70)


def _quote_anchors(blocks, mark):
    """Locate the closing quote exactly one vertical cell before a tiny stop."""
    for block in blocks:
        for para in block["paragraphs"]:
            words = para["words"]
            for i, word in enumerate(words):
                if word["text"] not in ("」", "』") or not _vertical(words, i):
                    continue
                box = word["bounding_box"]
                size = box["w"]
                if (not .2 * size < box["h"] < .7 * size
                        or not .22 * size < min(mark["w"], mark["h"])
                        or max(mark["w"], mark["h"]) > .43 * size
                        or not .55 * size < mark["x"] - box["x"] < .85 * size
                        or abs(mark["y"] - box["y"] - size) > .2 * size):
                    continue
                if i + 1 < len(words):
                    nxt = words[i + 1]
                    b = nxt["bounding_box"]
                    if (nxt["text"].startswith("。") or
                            (abs(b["x"] - box["x"]) < .5 * size and b["y"] < mark["y"] + mark["h"])):
                        continue
                yield block, para, i + 1


def repair_stops(page: dict, image: Image.Image) -> list[dict]:
    """Reattach an isolated OCR '0' only with both ink and unique position evidence."""
    blocks = page["blocks"]
    if any(b.get("manga") for b in blocks) or image.size != (page["width"], page["height"]):
        return []
    events = []
    for source in list(blocks):
        if len(source["paragraphs"]) != 1:
            continue
        lone = source["paragraphs"][0]
        if lone["text"] != "0" or lone.get("ruby"):
            continue
        stop = lone["words"][0]
        box = stop["bounding_box"]
        anchors = list(_quote_anchors(blocks, box))
        if len(anchors) != 1 or not _ring(image, box):
            continue
        block, para, index = anchors[0]
        words = para["words"]
        pos = sum(_units(w["text"]) for w in words[:index])
        if any(r["start"] < pos < r["end"] for r in para.get("ruby", [])):
            continue
        for ruby in para.get("ruby", []):
            if ruby["start"] >= pos:
                ruby["start"] += 1
                ruby["end"] += 1
        stop["text"] = "。"
        words.insert(index, stop)
        para["text"] = "".join(w["text"] for w in words)
        para["bounding_box"] = _bounds([w["bounding_box"] for w in words])
        block["text"] = "".join(p["text"] for p in block["paragraphs"])
        block["bounding_box"] = _bounds([w["bounding_box"] for p in block["paragraphs"] for w in p["words"]])
        blocks.remove(source)
        events.append(dict(kind="isolated_zero", action="fixed", before="0", after="。",
                           bounding_box=box, proof="printed_ring_after_quote"))
    if events:
        page["full_text"] = "\n".join(p["text"] for b in blocks for p in b["paragraphs"])
    return events
