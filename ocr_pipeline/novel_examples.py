"""Confirm an isolated missing character using other pages of the same edition."""

import re
from collections import defaultdict

from PIL import Image

from ocr_glyphs import _ink, _letter_box, _score


def _aligned(page, event, tokens):
    """A vertical pair may include an existing character and its lost neighbor."""
    b, size = event["bounding_box"], event["cell"]
    bi, pi, wi = event["target"]
    for text, score, (x, y, w, h) in tokens:
        if score < 70 or abs(x + w/2 - b["x"] - b["w"]/2) >= .28 * size:
            continue
        if (re.fullmatch(r"[㐀-鿿ァ-ヺぁ-ゖ]", text)
                and abs(y + h/2 - b["y"] - b["h"]/2) < .28 * size
                and .6 < h/size < 1.3 and .5 < w/size < 1.3):
            yield text, score
        elif (wi and score >= 90 and re.fullmatch(r"[㐀-鿿]{2}", text)
              and 1.6 < h/size < 3.1 and .7 < w/size < 1.5):
            prev = page["blocks"][bi]["paragraphs"][pi]["words"][wi-1]
            a = prev["bounding_box"]
            if (prev["text"] == text[0] and abs(a["x"] - b["x"]) < .2 * size
                    and abs(y - a["y"]) < .25 * size
                    and .8 < (b["y"] - a["y"])/size < 1.2
                    and y+h >= b["y"] + .8 * b["h"]):
                yield text[1], score


def suggest_example(page, event, tokens):
    """A single aligned, independently recognized cell. No guessing from context."""
    if event["kind"] != "missing_text" or "reason" in event or "proof" in event:
        return
    b, size = event["bounding_box"], event["cell"]
    if (b["h"] != event["first_height"] or not .70 < b["h"]/size < 1.15
            or not .7 < event["ink_width"]/size < 1.15 or not .8 < b["w"]/size < 1.2):
        return
    matches = list(_aligned(page, event, tokens))
    if len(matches) == 1:
        event["candidate"], event["confidence"] = matches[0]


def _sample(image, b):
    x, y, w, h = (b[k] for k in "xywh")
    return _ink(image.crop((x, y, x+w, y+h)))


def _references(page, needed):
    for block in page["blocks"]:
        for para in block["paragraphs"]:
            for word in para["words"]:
                for j, c in enumerate(word["text"]):
                    if c in needed:
                        ref = _letter_box(word, j)
                        if ref:
                            yield c, ref


def confirm_examples(pages, rows, directory):
    """Require two different reference pages. Never reuse proposed insertions."""
    pending = defaultdict(list)
    for row in rows:
        items = [e for e in row.get("novel", {}).get("events", [])
                 if e["kind"] == "missing_text" and e.get("candidate") and "proof" not in e]
        if not items:
            continue
        i = row["page"] - 1
        with Image.open(directory / f"page_{i:04d}.jpg") as image:
            for e in items:
                sample = _sample(image, e["bounding_box"])
                if sample is not None:
                    pending[e["candidate"]].append((i, e, sample, set()))
    for i, page in enumerate(pages):
        if not pending:
            break
        needed = {c for c, items in pending.items() if c in page["full_text"]
                  and any(n != i for n, _, _, _ in items)}
        if not needed:
            continue
        with Image.open(directory / f"page_{i:04d}.jpg") as image:
            for char, ref in _references(page, needed):
                other = _sample(image, ref)
                if other is None:
                    continue
                for n, e, sample, seen in pending[char]:
                    size = e["cell"]
                    if (i == n or i in seen or not .8 < ref["w"]/size < 1.2
                            or not .7 < ref["h"]/size < 1.2):
                        continue
                    # Mean pixel difference after normalization, on a 0–255 scale.
                    if _score(sample, [other]) < 13:
                        seen.add(i)
                        if len(seen) == 2:
                            e.update(after=char, proof="book_print_and_second_ocr")
        for char in needed:
            pending[char] = [item for item in pending[char] if "proof" not in item[1]]
            if not pending[char]:
                del pending[char]
