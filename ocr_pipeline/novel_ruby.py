"""Attach detached readings to prose without guessing kana from the base text."""
import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

from PIL import Image


_KANA = re.compile(r"[ぁ-ゖァ-ヺゝゞヽヾー]+")
_KANJI = re.compile(r"[㐀-䶿一-鿿豈-﫿\U00020000-\U000323af々ヶ〆〇]")
_INK = [255 if n < 155 else 0 for n in range(256)]


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _coords(box, horizontal):
    # Rotate horizontal passages clockwise in this frame so the small type
    # is always to the right. Coordinates need not start at zero.
    x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
    return (-y - h, x, h, w) if horizontal else (x, y, w, h)


def _box(x, y, w, h, horizontal):
    if horizontal:
        x, y, w, h = y, -x - w, h, w
    return dict(x=x, y=y, w=w, h=h)


@dataclass
class _Glyph:
    index: int
    right: int
    width: int
    top: float
    bottom: float


def _runs(para, horizontal):
    """Adjacent ideographs, including partial words such as 痺 in 痺れ."""
    offset = 0
    run = []
    for word in para["words"]:
        text = word["text"]
        x, y, w, h = _coords(word["bounding_box"], horizontal)
        step = h / len(text)
        for i, char in enumerate(text):
            if not (.60 <= step / w <= 1.6 and (_KANJI.fullmatch(char) or char.isascii() and char.isalpha())):
                if run:
                    yield run
                    run = []
                continue
            top = y + i * step
            if run and (abs(x + w - run[-1].right) > .28 * w
                        or not -.20 * w <= top - run[-1].bottom <= .70 * w):
                yield run
                run = []
            run.append(_Glyph(offset + i, x + w, w, top, top + step))
        offset += len(text)
    if run:
        yield run


def _strips(run, image, horizontal):
    """Find whole printed runs even when OCR only saw the middle kana."""
    width = median(g.width for g in run)
    edge = median(g.right for g in run)
    left = round(edge + .08 * width)
    top = max(0, round(run[0].top - 1.28 * width))
    bottom = min(image.width if horizontal else image.height, round(run[-1].bottom + 1.28 * width))
    w, h = round(.61 * width), bottom - top
    if width < 10 or h < 1:
        return
    x, y, a, b = _box(left, top, w, h, horizontal).values()
    if x < 0 or y < 0 or x + a > image.width or y + b > image.height:
        return
    ink = image.crop((x, y, x + a, y + b)).convert("L").point(_INK)
    if horizontal:
        ink = ink.transpose(Image.Transpose.ROTATE_270)
    if not ink.getbbox():
        return
    # Ignore bleed from adjacent body glyphs when locating the vertical span.
    rows = [i for i, val in enumerate(ink.crop((2, 0, w - 2, h)).getprojection()[1]) if val]
    if not rows:
        return
    lo = rows[0]
    # Space between short readings can exceed the normal half-sized pitch.
    for hi, next_row in zip(rows, rows[1:] + [rows[-1] + 2 * width]):
        if next_row - hi <= 1.18 * width:
            continue
        x0, _, x1, _ = ink.crop((0, lo, w, hi + 1)).getbbox()
        start, end = lo + top, hi + 1 + top
        lo = next_row
        if x1 - x0 < .20 * width or end - start < .58 * width:
            continue
        if x0 > .30 * width or start == top or end == bottom:
            continue
        parents = [g for g in run if start + .04 * width < (g.top + g.bottom) / 2 < end - .04 * width]
        if not parents:
            continue
        offset = abs(start + end - parents[0].top - parents[-1].bottom) / (2 * width)
        size = (end - start) / width / len(parents)
        if offset <= .38 and .58 <= size <= 1.64:
            bounds = _box(x0 + left, start, x1 - x0, end - start, horizontal)
            yield parents, bounds, width, offset


def _matches(blocks, box, width, horizontal):
    x, y, w, h = _coords(box, horizontal)
    for block in blocks:
        u, v, a, b = _coords(block["bounding_box"], horizontal)
        if (abs(x + w / 2 - u - a / 2) < .24 * width and .18 < a / width < .68
                and v + b > y and v < y + h):
            yield block


def _base_box(glyphs, horizontal):
    left = min(g.right - g.width for g in glyphs)
    top = round(glyphs[0].top)
    return _box(left, top, max(g.right for g in glyphs) - left,
                round(glyphs[-1].bottom) - top, horizontal)


def _detached(blocks):
    # Word boxes are required on every export, outer boxes are optional.
    result = []
    for block in blocks:
        text = block.get("text", "")
        bounds = block.get("bounding_box")
        if (isinstance(bounds, dict) and all(type(bounds.get(k)) is int for k in "xywh")
                and _KANA.fullmatch(text) and text.strip("ー")
                and not any(q.get("ruby") for q in block["paragraphs"])):
            result.append(block)
    return result


def _obstructed(blocks, box, detached):
    # A neighboring body column or an existing reading may be the source
    # of this ink. Never add an overlapping tap target over either one.
    x, y = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    for block in blocks:
        if any(block is candidate for candidate in detached):
            continue
        for para in block["paragraphs"]:
            for item in para["words"] + para.get("ruby", []):
                b = item["bounding_box"]
                if b["x"] <= x < b["x"] + b["w"] and b["y"] <= y < b["y"] + b["h"]:
                    return True
    return False


def _span(para, glyphs):
    lo, hi = glyphs[0].index, glyphs[-1].index + 1
    start = _units(para["text"][:lo])
    return start, start + _units(para["text"][lo:hi]), para["text"][lo:hi]


def _occupied(para, start, end):
    return any(r["start"] < end and r["end"] > start for r in para.get("ruby", ()))


def _add(para, start, end, event, text):
    para.setdefault("ruby", []).append(dict(
        start=start, end=end, base=event["base"], text=text,
        bounding_box=dict(event["bounding_box"]), confidence=.95))
    para["ruby"].sort(key=lambda r: r["start"])


def _remove(page, remove):
    if remove:
        blocks = page["blocks"]
        blocks[:] = [b for b in blocks if id(b) not in remove]
        page["full_text"] = "\n".join(q["text"] for b in blocks for q in b["paragraphs"])


def _proposals(para, image):
    boxes = [w["bounding_box"] for w in para["words"]]
    vertical = sum(1 if abs(a["x"] - b["x"]) < abs(a["y"] - b["y"]) else -1
                   for a, b in zip(boxes, boxes[1:]))
    for horizontal in ([vertical < 0] if vertical else [True, False]):
        for run in _runs(para, horizontal):
            for glyphs, bounds, width, offset in _strips(run, image, horizontal):
                start, end, base = _span(para, glyphs)
                if _occupied(para, start, end):
                    continue
                event = dict(kind="ruby", action="review", bounding_box=bounds, base=base,
                             base_box=_base_box(glyphs, horizontal), horizontal=horizontal)
                yield event, start, end, width, offset


def repair_ruby(page: dict, image: Image.Image) -> list[dict]:
    """Attach isolated kana blocks only when both ends agree with printed ink."""
    blocks = page["blocks"]
    if any(b.get("manga") for b in blocks):
        return []
    small = _detached(blocks)
    events = []
    candidates = []
    uses = Counter()
    for b in blocks:
        for para in b["paragraphs"]:
            for event, start, end, width, offset in _proposals(para, image):
                box, horizontal = event["bounding_box"], event["horizontal"]
                matches = list(_matches(small, box, width, horizontal))
                uses.update(id(block) for block in matches)
                if _obstructed(blocks, box, matches):
                    continue
                events.append(event)
                if len(matches) != 1:
                    event["reason"] = "missing" if not matches else "multiple"
                    continue
                block = matches[0]
                event["reading"] = block["text"]
                _, y, _, h = _coords(box, horizontal)
                _, v, _, b_h = _coords(block["bounding_box"], horizontal)
                pitch = h / len(block["text"]) / width
                if (abs(y - v) > .33 * width or abs(y + h - v - b_h) > .33 * width
                        or not .42 <= pitch <= .78 or offset > .29):
                    event["reason"] = "clipped"
                candidates.append((block, para, start, end, event))
    remove = set()
    for block, para, start, end, event in candidates:
        if uses[id(block)] != 1 or _occupied(para, start, end):
            event["reason"] = "ambiguous"
        if "reason" not in event:
            _add(para, start, end, event, block["text"])
            remove.add(id(block))
            event["action"] = "fixed"
    _remove(page, remove)
    return events


def confirm_ruby(page: dict, event: dict, reading: str) -> bool:
    """Apply an independently verified reading after layout changes.

    Re-locate both base and detached reading by geometry. Word indices and
    paragraph offsets may have changed since the crop was produced.
    """
    if (event.get("kind") != "ruby" or event.get("action") != "review"
            or event.get("reason") not in ("missing", "clipped")
            or not isinstance(reading, str) or not _KANA.fullmatch(reading)
            or not reading.strip("ー") or any(b.get("manga") for b in page["blocks"])):
        return False
    horizontal = event["horizontal"]
    box, base_box, base = event["bounding_box"], event["base_box"], event["base"]
    width = _coords(base_box, horizontal)[2]
    height = _coords(box, horizontal)[3]
    if not .30 <= height / width / len(reading) <= 1.10:
        return False
    small = _detached(page["blocks"])
    matches = list(_matches(small, box, width, horizontal))
    if _obstructed(page["blocks"], box, matches):
        return False
    if event["reason"] == "clipped":
        if len(matches) != 1 or matches[0]["text"] != event["reading"]:
            return False
    elif matches:
        return False
    targets = []
    for b in page["blocks"]:
        for para in b["paragraphs"]:
            if base not in para["text"]:
                continue
            for run in _runs(para, horizontal):
                for i in range(len(run) - len(base) + 1):
                    glyphs = run[i:i + len(base)]
                    if _base_box(glyphs, horizontal) == base_box:
                        start, end, text = _span(para, glyphs)
                        if text == base and not _occupied(para, start, end):
                            targets.append((para, start, end))
    if len(targets) != 1:
        return False
    _add(*targets[0], event, reading)
    _remove(page, {id(b) for b in matches})
    return True
