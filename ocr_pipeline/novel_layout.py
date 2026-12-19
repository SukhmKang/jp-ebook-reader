"""Conservative block order and line-wrap repairs for Japanese prose.

Infer the vertical grid from ink positions, independently of the OCR reading
order. Never sort individual words, move a header, or move text between pages.
"""

import re
from itertools import groupby
from statistics import median


_JAPANESE = re.compile(r"[ぁ-ヺ一-龯々ー]")
_TERMINAL = "。！？!?」』）)】〉》…"
_OPENING = "「『（(【〈《●■◆"


def _center(box):
    return box["x"] + box["w"] / 2


def _boxes(block):
    return [w["bounding_box"] for p in block["paragraphs"] for w in p["words"]]


def _bounds(boxes):
    x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    return {"x": x, "y": y, "w": max(b["x"] + b["w"] for b in boxes) - x,
            "h": max(b["y"] + b["h"] for b in boxes) - y}


def _grid(blocks, height):
    # Use Japanese body type rather than a running title, page number or ruby.
    sizes = [w["bounding_box"]["w"] for b in blocks for p in b["paragraphs"]
             for w in p["words"] if _JAPANESE.search(w["text"])]
    if len(sizes) < 24:
        return None
    width = median(sizes)
    if not 0 < width < height / 16:
        return None
    boxes = [a for b in blocks for a in _boxes(b)
             if .7 * width < a["w"] < 1.3 * width and a["y"] + a["h"] > .04 * height]
    columns = []
    for a in sorted(boxes, key=_center, reverse=True):
        if not columns or _center(columns[-1][0]) - _center(a) > .5 * width:
            columns.append([])
        columns[-1].append(a)

    # Horizontal rows and sparse captions do not establish a prose grid.
    # Require substantial runs of vertically contiguous words, and repeated
    # column spacing. Include shorter columns when measuring the margins.
    centers, tops, bottoms = [], [], []
    supported = 0
    for column in columns:
        column.sort(key=lambda a: a["y"])
        top = column[0]["y"]
        bottom = column[-1]["y"] + column[-1]["h"]
        pairs = sum(-.2 * width <= b["y"] - a["y"] - a["h"] < .95 * width
                    for a, b in zip(column, column[1:]))
        if pairs < 3 or pairs < .7 * (len(column) - 1):
            continue
        supported += len(column)
        centers.append(median(_center(a) for a in column))
        tops.append(top)
        bottoms.append(bottom)
    # Reject scattered, staggered columns such as speech balloons and tables,
    # even when individual pairs are vertical and appear to have the same pitch.
    if (supported < .8 * len(boxes) or len(centers) < .7 * len(columns)
            or sum(t < .22 * height for t in tops) < .9 * len(tops)):
        return None
    steps = [a - b for a, b in zip(centers, centers[1:]) if 1.1 * width < a - b < 2.6 * width]
    if len(steps) < 2 or sum(b - t > height * .4 for t, b in zip(tops, bottoms)) < 2:
        return None
    step = median(steps)
    if sum(abs(s - step) < width * .25 for s in steps) < max(2, len(steps) * .7):
        return None
    return width, step, min(tops), max(bottoms)


def _body(block, width, height):
    boxes = _boxes(block)
    if not boxes or not all(p["words"] for p in block["paragraphs"]):
        return False
    if max(a["y"] + a["h"] for a in boxes) < height * .04:
        return False
    if not .7 * width <= median(a["w"] for a in boxes) <= 1.3 * width:
        return False
    # A horizontal caption or an internally mixed layout is a hard boundary.
    return all(_center(b) - _center(a) < width * .5 for a, b in zip(boxes, boxes[1:]))


def _order(run, width):
    # Overlapping columns can contain side notes or pieces of the same
    # column. Keep each connected group in original order.
    spans = []
    for i, block in enumerate(run):
        xs = [_center(a) for a in _boxes(block)]
        spans.append((max(xs), min(xs), i))
    groups = []
    for right, left, i in sorted(spans, reverse=True):
        if not groups or right < edge - width:
            groups.append([])
            edge = left
        else:
            edge = min(edge, left)
        groups[-1].append(i)
    return [i for g in groups for i in sorted(g)]


def _wrap(right, left, grid):
    width, step, top, bottom = grid
    a = right["words"][-1]["bounding_box"]
    b = left["words"][0]["bounding_box"]
    return (right["text"][-1] not in _TERMINAL and left["text"][0] not in _OPENING
            and abs(a["w"] - width) < .3 * width and abs(b["w"] - width) < .3 * width
            and abs(_center(a) - _center(b) - step) < .25 * width
            and abs(a["y"] + a["h"] - bottom) < .55 * width
            and abs(b["y"] - top) < .45 * width)


def _join(right, left):
    # Reader offsets and annotation ranges count UTF-16 code units.
    if left.get("ruby"):
        shift = len(right["text"].encode("utf-16-le")) // 2
        for ruby in left["ruby"]:
            right.setdefault("ruby", []).append(dict(ruby, start=ruby["start"] + shift,
                                                     end=ruby["end"] + shift))
    right["words"].extend(left["words"])
    right["text"] += left["text"]
    right["bounding_box"] = _bounds([w["bounding_box"] for w in right["words"]])


def _fragments(blocks, width, height, events):
    """Recover a short, detached end or start of one column in a larger block."""
    for block in list(blocks):
        if len(block["paragraphs"]) != 1:
            continue
        part = block["paragraphs"][0]
        if not 1 <= len(part["words"]) <= 4 or part.get("ruby") or not _JAPANESE.search(part["text"]):
            continue
        boxes = _boxes(block)
        x = median(_center(a) for a in boxes)
        if (not .7 * width < median(a["w"] for a in boxes) < 1.3 * width
                or any(abs(_center(a) - x) > .4 * width for a in boxes)
                or any(not -.15 * width < b["y"] - a["y"] - a["h"] < width
                       for a, b in zip(boxes, boxes[1:]))):
            continue
        # One host must own the rest of this column. Only move a fragment
        # whose current position demonstrably reverses right-to-left flow.
        hosts = [(i, other) for i, other in enumerate(blocks) if other is not block
                 and any(abs(_center(a) - x) < .35 * width for a in _boxes(other))]
        if len(hosts) != 1:
            continue
        i, host = hosts[0]
        j = next(k for k, b in enumerate(blocks) if b is block)
        if abs(i - j) != 1 or len(_boxes(host)) < 12 or not _body(host, width, height):
            continue
        if not any((_center(a) - x) * (i - j) > width for a in _boxes(host)):
            continue
        column = [(p, k, w["bounding_box"]) for p in host["paragraphs"]
                  for k, w in enumerate(p["words"]) if abs(_center(w["bounding_box"]) - x) < .35 * width]
        # Require a clean edge, no competing ink, and at most a character
        # of whitespace (punctuation can have a very small bounding box).
        top, bottom = boxes[0]["y"], boxes[-1]["y"] + boxes[-1]["h"]
        if top >= max(a["y"] + a["h"] for _, _, a in column):
            para, pos, a = column[-1]
            gap = top - a["y"] - a["h"]
            pos += 1
        elif bottom <= min(a["y"] for _, _, a in column):
            para, pos, a = column[0]
            gap = a["y"] - bottom
        else:
            continue
        if gap >= width or para.get("ruby") or abs(_center(a) - x) > .25 * width:
            continue
        para["words"][pos:pos] = part["words"]
        para["text"] = "".join(w["text"] for w in para["words"])
        para["bounding_box"] = _bounds([w["bounding_box"] for w in para["words"]])
        host["text"] = "".join(p["text"] for p in host["paragraphs"])
        host["bounding_box"] = _bounds(_boxes(host))
        blocks.pop(j)
        events.append({"kind": "column_fragment", "action": "fixed", "bounding_box": _bounds(boxes)})


def repair_layout(page: dict) -> list[dict]:
    """Reorder separate vertical blocks and restore uninterrupted prose."""
    blocks = page.get("blocks", [])
    if not blocks or any(b.get("manga") for b in blocks):
        return []
    height = page["height"]
    grid = _grid(blocks, height)
    if grid is None:
        return []
    width, _, top, bottom = grid
    can_join = top < .15 * height and bottom > .85 * height
    events, output = [], []
    _fragments(blocks, width, height, events)
    touched = set()
    for body, group in groupby(blocks, key=lambda block: _body(block, width, height)):
        if not body:
            output.extend(group)
            continue
        run = list(group)
        order = _order(run, width)
        if order != list(range(len(run))):
            events.append({"kind": "column_order", "action": "fixed",
                           "first_block": len(output), "order": order})
        previous = owner = None
        for i in order:
            block = run[i]
            keep = []
            for para in block["paragraphs"]:
                if can_join and previous and _wrap(previous, para, grid):
                    events.append({"kind": "column_wrap", "action": "fixed",
                                   "bounding_box": para["words"][0]["bounding_box"]})
                    _join(previous, para)
                    touched.update((id(owner), id(block)))
                else:
                    keep.append(para)
                    previous, owner = para, block
            if keep:
                if len(keep) != len(block["paragraphs"]):
                    block["paragraphs"] = keep
                output.append(block)
    if events:
        for b in output:
            if id(b) in touched:
                b["text"] = "".join(q["text"] for q in b["paragraphs"])
                b["bounding_box"] = _bounds(_boxes(b))
        page["blocks"] = output
        page["full_text"] = "\n".join(q["text"] for b in output for q in b["paragraphs"])
    return events
