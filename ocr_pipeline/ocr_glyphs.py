"""Check visually confusable Japanese glyphs against the printed page.

The comparison uses a local print font and the actual ink at the OCR
coordinate. A label or a phrase alone is never enough to change the text.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat


_AUTO = {"靴": "鞄", "鞄": "靴"}
_REVIEW = {"青": "肯", "背": "肯", "覚": "賞", "買": "員", "描": "撞",
           "院": "睨", "歳": "蹴", "音": "章", "縁": "緑"}


@lru_cache(maxsize=1)
def _default_font():
    # glob tolerates decomposed kana in macOS filenames.
    return next(Path("/System/Library/Fonts").glob("*明朝*ProN.ttc"), None)


def glyph_font(font_path=None):
    path = Path(font_path).expanduser() if font_path else _default_font()
    return path if path and path.is_file() else None


def _ink(image):
    """Normalize the printed area, ignoring stray ink from nearby letters."""
    ink = ImageOps.invert(image.convert("L"))
    width, height = ink.size
    mask = ink.point(lambda pixel: int(pixel > 120)).tobytes()
    rows = [y for y in range(height) if sum(mask[y * width:(y + 1) * width]) >= width * 0.10]
    cols = [x for x in range(width) if sum(mask[x::width]) >= height * 0.10]
    if len(rows) < height * 0.4 or len(cols) < width * 0.4:
        return None
    cropped = ink.crop((cols[0], rows[0], cols[-1] + 1, rows[-1] + 1))
    return cropped.resize((32, 32), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.75))


@lru_cache(maxsize=64)
def _templates(path, char):
    examples = []
    for index in (0, 1):
        try:
            face = ImageFont.truetype(str(path), 80, index=index)
        except (OSError, ValueError, ImportError):
            break
        # A non-CJK font can silently render a generic missing-character box.
        if bytes(face.getmask(char)) == bytes(face.getmask("\u0378")):
            continue
        sample = Image.new("L", (110, 110), 255)
        ImageDraw.Draw(sample).text((10, 4), char, font=face, fill=0)
        ink = _ink(sample)
        if ink is not None:
            examples.append(ink)
    return examples


def _score(ink, templates):
    return min(ImageStat.Stat(ImageChops.difference(ink, sample)).mean[0] for sample in templates)


def _letter_box(word, index):
    """Approximate the letter in older exports that only have word boxes."""
    box = word.get("bounding_box")
    count = len(word["text"])
    if not box or count == 1:
        return box
    w, h = box["w"], box["h"]
    if h >= 1.4 * w:
        return dict(box, y=round(box["y"] + index * h / count), h=round(h / count))
    if w >= 1.4 * h:
        return dict(box, x=round(box["x"] + index * w / count), w=round(w / count))
    return None


def _candidates(page):
    for bi, block in enumerate(page["blocks"]):
        for pi, para in enumerate(block["paragraphs"]):
            for wi, word in enumerate(para["words"]):
                symbols = word.pop("_symbols", None)
                if symbols and "".join(s["text"] for s in symbols) != word["text"]:
                    continue
                for ci, char in enumerate(word["text"]):
                    if char not in _AUTO and char not in _REVIEW:
                        continue
                    symbol = symbols[ci] if symbols and len(symbols) == len(word["text"]) else {}
                    confidence = symbol.get("confidence")
                    if char not in _AUTO and not (isinstance(confidence, (int, float)) and 0 <= confidence < 0.8):
                        continue
                    box = symbol.get("bounding_box") or _letter_box(word, ci)
                    if box:
                        yield dict(block_index=bi, paragraph_index=pi, word_index=wi,
                                   char_index=ci, before=char, after=_AUTO.get(char) or _REVIEW[char],
                                   bounding_box=box, confidence=confidence)


def _aligned(page):
    """Check every representation before changing any of them."""
    parts = []
    for block in page["blocks"]:
        for para in block["paragraphs"]:
            if para["text"] != "".join(w["text"] for w in para["words"]):
                return False
        text = "".join(p["text"] for p in block["paragraphs"])
        if block.get("text", text) != text:
            return False
        parts.append(text)
    return "".join("".join(parts).split()) == "".join(page.get("full_text", "").split())


def _units(text):
    # In-box ranking keys are offsets into JavaScript strings.
    return len(text.encode("utf-16-le")) // 2


def _invalidate(words, edits):
    """Discard only spans intersecting a changed character, including compounds."""
    start = 0
    for word in words:
        end = start + _units(word["text"])

        def overlaps(ranking, offset):
            target = ranking.get("target")
            stop = start + offset + _units(target) if target else end
            return any(start + offset <= pos < stop for pos in edits)

        if word.get("sense_ranking") and overlaps(word["sense_ranking"], 0):
            del word["sense_ranking"]
        if word.get("sense_rankings"):
            ranks = word["sense_rankings"]
            for key in list(ranks):
                if overlaps(ranks[key], int(key)):
                    del ranks[key]
            if not ranks:
                del word["sense_rankings"]
        start = end


def _apply(page, report):
    words = []
    edits = set()
    start = 0
    changes = {}
    for hit in report:
        if hit["changed"]:
            key = hit["block_index"], hit["paragraph_index"], hit["word_index"]
            changes.setdefault(key, []).append((hit["char_index"], hit["after"]))
    for bi, block in enumerate(page["blocks"]):
        for pi, para in enumerate(block["paragraphs"]):
            for wi, word in enumerate(para["words"]):
                words.append(word)
                text = word["text"]
                for ci, char in changes.get((bi, pi, wi), []):
                    edits.add(start + _units(text[:ci]))
                    text = text[:ci] + char + text[ci + 1:]
                word["text"] = text
                start += _units(text)
            para["text"] = "".join(w["text"] for w in para["words"])
        if "text" in block:
            block["text"] = "".join(p["text"] for p in block["paragraphs"])
    _invalidate(words, edits)
    chars = iter(c for w in words for c in w["text"] if not c.isspace())
    page["full_text"] = "".join(c if c.isspace() else next(chars) for c in page["full_text"])


def correct_glyphs(page: dict, image_path: Path, *, font_path=None) -> list[dict]:
    """Consume temporary Vision symbols and return changes and review suggestions."""
    candidates = list(_candidates(page))
    font = font_path or _default_font()
    if not candidates or not font or not Path(font).is_file():
        return []
    report = []
    aligned = _aligned(page)
    with Image.open(image_path) as image:
        if image.size != (page["width"], page["height"]):
            return []
        for item in candidates:
            box = item["bounding_box"]
            x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
            if min(w, h) < 32 or not 0.65 <= w / h <= 1.5:
                continue
            if x < 0 or y < 0 or x + w > image.width or y + h > image.height:
                continue
            before, after = item["before"], item["after"]
            original, alternative = _templates(font, before), _templates(font, after)
            if not original or not alternative:
                continue
            crop = (max(0, x - 3), max(0, y - 3),
                    min(image.width, x + w + 3), min(image.height, y + h + 3))
            ink = _ink(image.crop(crop))
            if ink is None:
                continue
            old_score, score = _score(ink, original), _score(ink, alternative)
            # Mean absolute pixel difference on a 0–255 scale. Require a
            # close visual match and a clear win over the original spelling.
            if score >= 40 or old_score - score <= 14:
                continue
            report.append(dict(item, changed=aligned and before in _AUTO, score=round(score, 2),
                               original_score=round(old_score, 2)))
    if any(hit["changed"] for hit in report):
        _apply(page, report)
    return report
