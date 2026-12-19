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

from PIL import Image, ImageDraw

from manga_detector import save_json
from ocr_glyphs import _letter_box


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
            if width < .18 * size or height < .2 * size:
                continue
            box = dict(x=x, y=top, w=width, h=height)
            column = [t for t in words if .69 * size < t[3]["w"] < 1.35 * size
                      and abs(_center(t[3]) - _center(box)) < .48 * size]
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
            # A small hollow ring in the upper right of the next cell is a
            # full stop. A dot by itself (emphasis, dust) doesn't qualify.
            hollow = part.crop((x-left, 0, end, height)).resize((9, 9))
            if (.24 * size < min(width, height) and max(width, height) < .44 * size
                    and .8 < width / height < 1.25 and wi and distance <= 1.12 * size
                    and hollow.crop((3, 3, 6, 6)).getextrema()[1] < 85
                    and min(hollow.getpixel(pt) for pt in [(0, 4), (4, 0), (8, 4), (4, 8)]) > 70
                    and _center(box) > _center(column[0][3]) + size * .1):
                yield dict(kind="missing_stop", action="review", bounding_box=box,
                           target=[bi, pi, wi], before="", after="。")
            elif width >= .35 * size and height >= .4 * size:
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
        findings.extend(_missing(page, image))
    if not stats["characters"] and sum(sc > 80 for _, sc, _ in tokens) > 3:
        findings.append(dict(kind="possibly_missing_page", action="review"))
    return stats, findings
