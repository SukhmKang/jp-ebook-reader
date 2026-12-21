"""Independent local Japanese OCR and checks against the ink, never an API call."""

import difflib
import hashlib
import json
import os
import re
import subprocess
import unicodedata
from functools import lru_cache
from statistics import median

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from manga_detector import save_json
from novel_examples import suggest_example
from ocr_glyphs import _letter_box, _score


def paragraphs(page):
    for block in page["blocks"]:
        yield from block["paragraphs"]


def vertical_page(page):
    # A one-glyph word is usually square. Use the movement between words.
    down = across = 0
    for para in paragraphs(page):
        words = para["words"]
        for a, b in zip(words, words[1:]):
            s, t = a["bounding_box"], b["bounding_box"]
            if abs(t["x"] - s["x"]) < .6 * s["w"] and t["y"] > s["y"]:
                down += 1
            if abs(t["y"] - s["y"]) < .6 * s["h"] and t["x"] > s["x"]:
                across += 1
    return down > across or (not across and any(
        w["bounding_box"]["h"] > 1.6 * w["bounding_box"]["w"]
        for p in paragraphs(page) for w in p["words"]))


@lru_cache(maxsize=1)
def check_tesseract():
    try:
        langs = subprocess.check_output(["tesseract", "--list-langs"], timeout=15,
                                        stderr=subprocess.STDOUT, text=True)
        version = subprocess.check_output(["tesseract", "--version"], timeout=15, text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Install Tesseract with jpn and jpn_vert for the novel audit") from exc
    if not {"jpn", "jpn_vert"} <= set(langs.splitlines()):
        raise RuntimeError("The novel audit requires both jpn and jpn_vert in tesseract --list-langs")
    return version.splitlines()[0]


def second_read(image, vertical, directory):
    """Cache the TSV word boxes by the actual pixels and recognition settings."""
    lang, psm = ("jpn_vert", "5") if vertical else ("jpn", "6")
    scale = min(1., 1800 / max(image.size))
    sample = image.convert("L").resize(tuple(max(1, round(s * scale)) for s in image.size),
                                       Image.Resampling.LANCZOS)
    pixels = b"P5\n%d %d\n255\n" % sample.size + sample.tobytes()
    config = f"{check_tesseract()}:{lang}:{psm}:{image.size}:1".encode()
    cache = directory / (hashlib.sha256(config + pixels).hexdigest() + ".json")
    if cache.is_file():
        return json.loads(cache.read_bytes())
    try:
        run = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", psm, "tsv"],
                             env={**os.environ, "OMP_THREAD_LIMIT": "1"}, input=pixels,
                             capture_output=True, timeout=150)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Local Tesseract {lang} timed out") from exc
    if run.returncode or not run.stdout.startswith(b"level\t"):
        raise ValueError(f"Local Tesseract {lang} recognition failed")
    tokens = []
    for line in run.stdout.decode("utf-8").splitlines():
        row = line.split("\t")
        if len(row) == 12 and row[0] == "5" and row[11].strip():
            box = [round(int(n) / scale) for n in row[6:10]]
            tokens.append([row[11], round(float(row[10]), 2), box])
    save_json(cache, tokens)
    return tokens


def _spans(projection, space):
    start = end = None
    for i, used in enumerate(projection):
        if not used:
            continue
        if end is not None and i - end > space:
            yield start, end
            start = None
        if start is None:
            start = i
        end = i + 1
    if start is not None:
        yield start, end


def _center(box):
    return box["x"] + box["w"] / 2


def _missing(page, image):
    """Subtract known tap targets. Retain islands aligned to a real text column."""
    words = [(bi, pi, wi, w["bounding_box"]) for bi, b in enumerate(page["blocks"])
             for pi, p in enumerate(b["paragraphs"]) for wi, w in enumerate(p["words"])]
    if not words:
        return
    size = median(a["w"] for *_, a in words)
    if size < 12 or size > image.height / 10:
        return
    mask = image.point(lambda v: 255 if v < 150 else 0)
    pen = ImageDraw.Draw(mask)
    for para in paragraphs(page):
        for item in para["words"] + para.get("ruby", []):
            a = item["bounding_box"]
            pad = round(min(size, a["w"]) * .12)
            pen.rectangle((a["x"]-pad, a["y"]-pad,
                           a["x"]+a["w"]+pad-1, a["y"]+a["h"]+pad-1), fill=0)
    for left, right in _spans(mask.getprojection()[0], .08 * size):
        strip = mask.crop((left, 0, right, mask.height))
        for top, bottom in _spans(strip.getprojection()[1], .58 * size):
            part = strip.crop((0, top, strip.width, bottom))
            x, _, end, _ = part.getbbox()
            width, height = end - x, bottom - top
            x += left
            if width < .18 * size or height < .12 * size:
                continue
            box = dict(x=x, y=top, w=width, h=height)
            # A horizontal running title can be closer to an omitted first
            # character than the next word in the vertical column. Neither
            # insert page numbers into prose nor append prose to the title.
            margin = image.height * .04
            if bottom < margin:
                continue
            column = [t for t in words if .69 * size < t[3]["w"] < 1.35 * size
                      and t[3]["y"] + t[3]["h"] >= margin
                      and abs(_center(t[3]) - _center(box)) < .48 * size]
            # Emphasis dots to the right can widen every box but one. Require
            # an aligned left edge and a body-size island between the two.
            if len(column) == 1 and min(width, height) > .65 * size:
                anchor = column[0][3]
                if 0 <= top - anchor["y"] - anchor["h"] < .3 * size:
                    column.extend(t for t in words if 1.35 * size <= t[3]["w"] < 1.6 * size
                                  and abs(t[3]["x"]-anchor["x"]) < .15 * size
                                  and 0 <= t[3]["y"] - bottom < .3 * size)
            if len(column) < 2:
                continue
            if width > size * 1.25 or height > size * 4.5:
                if width <= size * 1.25 and height > size * 4.5:
                    yield dict(kind="uncovered_column", action="review", bounding_box=box)
                continue
            candidates = []
            # An omitted clause sometimes forms two ink islands separated
            # by a stop. Anchor both to the same existing word in one pass.
            reach = 4 * size if len(column) >= 8 else 1.12 * size
            for bi, pi, wi, word in column:
                distance = top - word["y"] - word["h"]
                if 0 <= distance < reach:
                    candidates.append((distance, bi, pi, wi + 1))
                distance = word["y"] - bottom
                if 0 <= distance < reach:
                    candidates.append((distance, bi, pi, wi))
            if not candidates:
                continue
            distance, bi, pi, wi = min(candidates)
            # A tall tap box plus its padding can mask the top of a stop.
            # Check the original ink; only the full ring below can qualify.
            mark = part.crop((x-left, 0, end, height))
            trim = {}
            if (wi and .24 * size < width < .44 * size and .4 * width < height < .8 * width
                    and distance <= .14 * size and top >= width):
                prev = page["blocks"][bi]["paragraphs"][pi]["words"][wi-1]
                a = prev["bounding_box"]
                if (0 < a["y"]+a["h"]-(bottom-width) < .14 * size
                        and abs(_center(a)-_center(box)) < .5 * size
                        and .65 * size < bottom-width-a["y"] < 1.25 * size
                        and re.fullmatch("[ぁ-ヺ㐀-鿿]", prev["text"])):
                    mark = image.crop((x, bottom-width, x+width, bottom)).point(lambda v: 255 if v < 150 else 0)
                    height, box = width, dict(box, y=bottom-width, h=width)
                    trim["trim_previous_to"] = box["y"]
            # A small hollow ring in the upper right of the next cell is a
            # full stop. A dot by itself (emphasis, dust) doesn't qualify.
            hollow = mark.resize((9, 9))
            if (.24 * size < min(width, height) and max(width, height) < .44 * size
                    and .8 < width / height < 1.25 and wi and distance <= 1.12 * size
                    and hollow.crop((3, 3, 6, 6)).getextrema()[1] < 85
                    and min(hollow.getpixel(pt) for pt in [(0, 4), (4, 0), (8, 4), (4, 8)]) > 70
                    and _center(box) > _center(column[0][3]) + size * .1):
                # Some exports contain the stop as a one-pixel sliver, a
                # little below its actual ink. Restore the target in place.
                nearby = page["blocks"][bi]["paragraphs"][pi]["words"]
                existing = next((j for j in (wi, wi-1) if j < len(nearby)
                                 and nearby[j]["text"] == "。"
                                 and abs(_center(nearby[j]["bounding_box"]) - _center(box)) < .6 * size
                                 and abs(nearby[j]["bounding_box"]["y"] - box["y"]) < .85 * size), None)
                if existing is None:
                    yield dict(kind="missing_stop", action="review", bounding_box=box,
                               target=[bi, pi, wi], before="", after="。", **trim)
                elif nearby[existing]["bounding_box"]["h"] < .16 * size and not trim:
                    yield dict(kind="clipped_stop", action="review", bounding_box=box,
                               target=[bi, pi, existing], offset=0, before="。", after="。",
                               proof="printed_ring")
            elif not trim and width >= .35 * size and height >= .4 * size:
                # A narrow uncovered slice can be the rest of an existing
                # glyph. Preserve it for review, don't double the character.
                flags = {}
                for j, k, n, bb in column:
                    distance = max(top-bb["y"]-bb["h"], bb["y"]-bottom)
                    if distance < 0:
                        flags["reason"] = "overlap"
                    if not 0 <= distance < .21 * size:
                        continue
                    t = page["blocks"][j]["paragraphs"][k]["words"][n]["text"]
                    if (bb["h"] < .41 * size and t not in ("。", "「", "」")
                            or height < .64 * size and bb["h"] < .86 * size * len(t)):
                        flags["reason"] = "clipped_neighbor"
                # Include the full column width for narrow pairs like 12.
                mid = median(_center(t[3]) for t in column)
                x0, x1 = max(0, round(mid-size/2)), min(image.width, round(mid+size/2))
                if x0 <= x and x1 >= x+width:
                    box = dict(x=x0, y=top, w=x1-x0, h=height)
                first = next(_spans(part.getprojection()[1], .08 * size))
                glyph = part.crop((0, first[0], part.width, first[1])).getbbox()
                yield dict(kind="missing_text", action="review", bounding_box=box, ink_width=width,
                           first_width=glyph[2]-glyph[0], first_height=first[1]-first[0],
                           target=[bi, pi, wi], before="", cell=round(size), **flags)


def gap_candidate(event):
    """One body-size character, possibly followed by a short punctuation mark."""
    if event["kind"] != "missing_text" or "reason" in event:
        return False
    box, size = event["bounding_box"], event["cell"]
    return (.8 * size <= box["w"] <= 1.2 * size and box["h"] <= 1.5 * size
            and .64 * size < event["first_height"] < 1.15 * size
            and event["first_width"] > .34 * size)


def _tile(image, box):
    x, y, w, h = (box[k] for k in "xywh")
    return ImageOps.invert(image.crop((x, y, x+w, y+h)))


def _parts(image, box, size):
    ink = _tile(image, box).point(lambda v: int(v > 105))
    return [dict(box, y=box["y"]+top, h=bottom-top)
            for top, bottom in _spans(ink.getprojection()[1], .08 * size)]


def _same_print(page, image, box, size, char):
    """Require two distinct examples printed at the same size on this very page."""
    def sample(b):
        ink = _tile(image, b)
        bounds = ink.point(lambda v: int(v > 105)).getbbox()
        if bounds:
            return ink.crop(bounds)

    def normalized(ink):
        return ink.resize((24, 32), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(.6))

    glyph = sample(box)
    if not glyph:
        return False
    template = normalized(glyph)
    seen = [box]
    for para in paragraphs(page):
        for word in para["words"]:
            for i, c in enumerate(word["text"]):
                if c != char:
                    continue
                ref = _letter_box(word, i)
                if not ref or not .75 * size < ref["w"] < 1.25 * size:
                    continue
                if any(abs(_center(ref)-_center(b)) < .65 * size
                       and abs(ref["y"]-b["y"]) < .65 * size for b in seen):
                    continue
                ink = sample(ref)
                if (ink and all(.86 < a / b < 1.16 for a, b in zip(ink.size, glyph.size))
                        and _score(template, [normalized(ink)]) < 15):
                    seen.append(ref)
                    if len(seen) >= 3:
                        return True
    return False


def _mark(page, image, parts, size, token, target):
    """A detached small mark at the upper right of the next vertical cell."""
    body, mark = parts
    text, score, (x, y, w, h) = token
    if (text not in ("、", "。") or score < 80 or abs(x+w/2-_center(mark)) > .55 * size
            or abs(y+h/2-mark["y"]) > 1.75 * size or not .16 * size < mark["h"] < .42 * size
            or not .78 * size < mark["y"]-body["y"] < 1.25 * size):
        return
    left, _, right, _ = _tile(image, mark).point(lambda v: int(v > 105)).getbbox()
    if ((left+right-mark["w"]) / 2 > .12 * size and .12 * size < right-left < .42 * size
            and _same_print(page, image, mark, size, text)):
        return dict(kind="missing_punctuation", action="review", before="", after=text,
                    bounding_box=mark, target=target, proof="page_print_and_second_ocr")


def _absorbed_mark(page, image, size, box, previous, punctuation):
    """OCR can include a comma in the previous character's box but omit its text."""
    for bi, block in enumerate(page["blocks"]):
        for pi, para in enumerate(block["paragraphs"]):
            for wi, word in enumerate(para["words"]):
                b = word["bounding_box"]
                if (len(word["text"]) != 1 or word["text"] != previous[0] or previous[1] < 80
                        or not 1.2 * size < b["h"] < 1.75 * size
                        or abs(_center(box)-_center(b)) > .25 * size
                        or not .45 * size < box["y"]-b["y"]-b["h"] < .95 * size):
                    continue
                parts = _parts(image, b, size)
                if len(parts) == 2 and parts[0]["h"] > .64 * size:
                    event = _mark(page, image, parts, size, punctuation, [bi, pi, wi+1])
                    if event:
                        event["trim_previous_to"] = parts[1]["y"]
                        return event


def _recover_gap(page, image, event, tokens):
    size = event["cell"]
    bi, pi, wi = event["target"]
    words = page["blocks"][bi]["paragraphs"][pi]["words"]
    prev = words[wi-1] if wi else None
    prior = _letter_box(prev, len(prev["text"])-1) if prev else None
    gap = event["bounding_box"]
    if prior and abs(_center(prior)-_center(gap)) < .35 * size:
        # _missing masks a small safety margin around tap boxes. Reclaim
        # clipped ink up to (never inside) the preceding character's box.
        top = prior["y"] + prior["h"]
        pad = gap["y"] - top
        if 0 < pad < .14 * size:
            gap = dict(gap, y=top, h=gap["h"]+pad)
    parts = _parts(image, gap, size)
    if len(parts) not in (1, 2) or not event["first_height"] <= parts[0]["h"] < 1.15 * size:
        return [event]
    box = parts[0]
    for i, (text, score, (x, y, w, h)) in enumerate(tokens):
        if len(text) == 2:
            # Tesseract sometimes reads the missing kana as part of the
            # previous word. Both halves must line up with their own cells.
            if (score < 85 or not prior or prev["text"][-1] != text[0]
                    or not size < h < 2.5 * size or abs(x+w/2-_center(prior)) > .4 * size
                    or abs(y+h/4-prior["y"]-prior["h"]/2) > .5 * size):
                continue
            text, y, h = text[1], y+h/2, h/2
        # The vertical OCR can displace boxes by a cell after merging a comma
        # into the preceding glyph. Only accept this with the complete sequence.
        dy = abs(y+h/2-box["y"]-box["h"]/2)
        if (not re.fullmatch("[ぁ-ゖァ-ヺ]", text) or abs(x+w/2-_center(box)) > .4 * size
                or dy > 1.2 * size or score < (40 if len(parts) == 2 else 80)
                or not _same_print(page, image, box, size, text)):
            continue
        extra = []
        if len(parts) == 2:
            if i+1 == len(tokens):
                continue
            mark = _mark(page, image, parts, size, tokens[i+1], event["target"])
            if not mark:
                continue
            extra.append(mark)
        if i >= 2 and tokens[i-1][0] in ("、", "。"):
            mark = _absorbed_mark(page, image, size, box, tokens[i-2], tokens[i-1])
            if mark:
                extra.append(mark)
        if dy > .5 * size and not any("trim_previous_to" in e for e in extra):
            continue
        return [dict(event, after=text, proof="page_print_and_second_ocr", bounding_box=box,
                     confidence=score), *extra]
    return [event]


def recover_gaps(page, image, events, tokens):
    """Leave uncertain gaps intact for the independent visual review."""
    result = []
    for event in events:
        items = _recover_gap(page, image, event, tokens) if gap_candidate(event) else [event]
        for item in items:
            suggest_example(page, item, tokens)
        result.extend(items)
    return result


def _normal(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text) if c.isalnum() or c in "ー々")


def _whole_cell(page, word, off, box):
    """A clipped symbol may cover only the bottom of a kana (or just its top)."""
    source = word["bounding_box"]
    w = source["w"]
    if box["h"] >= .65 * w or source["h"] < w or len(word["text"]) < 2:
        return box
    # Infer an end cell only from a reliable opposite edge. Never grow a
    # middle letter into its neighbors.
    x = source["x"]
    if off == 0:
        y = box["y"] + box["h"] - w
    elif off == len(word["text"]) - 1:
        y = box["y"]
    else:
        return box
    if y < 0 or y + w > page["height"]:
        return box
    for para in paragraphs(page):
        for other in para["words"]:
            a = other["bounding_box"]
            if other is not word and abs(_center(a)-_center(source)) < .6*w:
                if min(a["y"] + a["h"], y+w) - max(y, a["y"]) > .1*w:
                    return box
    return dict(x=x, y=y, w=w, h=w)


def _disagreements(page, tokens, symbols, stats):
    chars = []
    for bi, block in enumerate(page["blocks"]):
        for pi, para in enumerate(block["paragraphs"]):
            for wi, word in enumerate(para["words"]):
                for off, char in enumerate(word["text"]):
                    chars.extend((s, bi, pi, wi, off, char) for s in _normal(char))
    other = [(c, score, box) for text, score, box in tokens for c in _normal(text)]
    a = "".join(t[0] for t in chars)
    b = "".join(t[0] for t in other)
    stats.update(characters=len(a), second_characters=len(b), agreed=0)
    if not a or not b:
        return
    for op, l, r, i, j in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            stats["agreed"] += r - l
            continue
        if op != "replace" or r - l != 1 or j - i > 3:
            continue
        _, bi, pi, wi, off, old = chars[l]
        # Tesseract can turn a bullet immediately before が into a Latin
        # letter. Keep only the one Japanese candidate physically under it.
        choices = [k for k in range(i, j) if not other[k][0].isascii()]
        if len(choices) != 1:
            continue
        i = choices[0]
        new, confidence, (x, y, w, h) = other[i]
        if (len(_normal(old)) != 1 or old.isdigit() or new.isdigit()
                or confidence < 72 or not re.fullmatch("[ぁ-ヺ㐀-鿿々ー]{2}", old + new)):
            continue
        word = page["blocks"][bi]["paragraphs"][pi]["words"][wi]
        sym = symbols.get((id(word), off), {})
        box = sym.get("bounding_box") or _letter_box(word, off)
        if not box:
            continue
        tolerance = max(box["w"], box["h"])
        if not (x - .5*tolerance < _center(box) < x+w+.5*tolerance
                and y - 1.15*tolerance < box["y"]+box["h"]/2 < y+h+1.15*tolerance):
            continue
        box = _whole_cell(page, word, off, box)
        yield dict(kind="disagreement", action="review", before=old, after=new,
                   target=[bi, pi, wi], offset=off, bounding_box=box,
                   confidence=confidence, original_confidence=sym.get("confidence"))


def inspect(page, image, directory, symbols):
    vertical = vertical_page(page)
    tokens = second_read(image, vertical, directory)
    stats = {"direction": "vertical" if vertical else "horizontal"}
    findings = list(_disagreements(page, tokens, symbols, stats))
    if vertical:
        findings.extend(recover_gaps(page, image, _missing(page, image), tokens))
    if not stats["characters"] and sum(sc > 80 for _, sc, _ in tokens) > 3:
        findings.append(dict(kind="possibly_missing_page", action="review"))
    return stats, findings
