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


def _at_margin(para, pos, x, top, bottom, at_end, grid):
    """Check both sides of a broken wrap, or a paragraph's outer edge."""
    width, step, first, last = grid
    words = para["words"]
    if at_end:
        if abs(bottom - last) > .55 * width:
            return False
        if pos == len(words):
            return True
        other = words[pos]["bounding_box"]
        return (abs(x - _center(other) - step) < .25 * width
                and abs(other["y"] - first) < .45 * width)
    if pos == 0:
        # Allow the one-character indent at the start of a paragraph.
        return -.45 * width < top - first < 1.35 * width
    other = words[pos - 1]["bounding_box"]
    return (abs(top - first) < .45 * width
            and abs(_center(other) - x - step) < .25 * width
            and abs(other["y"] + other["h"] - last) < .55 * width)


def _shift_readings(para, pos, part):
    """Shift later readings by UTF-16 offsets, never split annotated text."""
    start = sum(len(w["text"].encode("utf-16-le")) // 2 for w in para["words"][:pos])
    if any(r["start"] < start < r["end"] for r in para["ruby"]):
        return False
    shift = len(part["text"].encode("utf-16-le")) // 2
    for r in para["ruby"]:
        if r["start"] >= start:
            r["start"] += shift
            r["end"] += shift
    return True


def _column_center(word, width):
    # A recovered vertical punctuation mark has a tight ink box at the
    # upper right of its cell. Use the cell center to locate its column.
    box = word["bounding_box"]
    if word["text"] in ("。", "、") and box["w"] < .5 * width:
        return box["x"] + box["w"] - width / 2
    return _center(box)


def _fragments(blocks, grid, height, events):
    """Recover a short, detached end or start of one column in a larger block."""
    width = grid[0]
    for block in list(blocks):
        if len(block["paragraphs"]) != 1:
            continue
        part = block["paragraphs"][0]
        if not 1 <= len(part["words"]) <= 4 or part.get("ruby") or not _JAPANESE.search(part["text"]):
            continue
        boxes = _boxes(block)
        x = median(_center(a) for a in boxes)
        # Detached single characters (e.g. 日) can have a narrower ink box
        # than the full-width column. Still exclude half-size ruby and titles.
        size = median(a["w"] for a in boxes)
        top, bottom = boxes[0]["y"], boxes[-1]["y"] + boxes[-1]["h"]
        if (not .53 * width < size < 1.35 * width
                or size < .6 * width and bottom - top < .85 * width * len(part["text"])
                or bottom - top < .5 * width or bottom < .04 * height
                or any(abs(_center(a) - x) > .4 * width for a in boxes)
                or any(not -.15 * width < b["y"] - a["y"] - a["h"] < width
                       for a, b in zip(boxes, boxes[1:]))):
            continue
        # A running title or page number above the grid isn't a second owner.
        hosts = [(i, other) for i, other in enumerate(blocks) if other is not block
                 and any(abs(_center(a) - x) < .35 * width and a["y"] + a["h"] > .04 * height
                         for a in _boxes(other))]
        if len(hosts) != 1:
            continue
        i, host = hosts[0]
        j = next(k for k, b in enumerate(blocks) if b is block)
        if len(_boxes(host)) < 12 or not _body(host, width, height):
            continue
        # The OCR can put an orphan many blocks away. Require proof of
        # reversed right-to-left flow, including intervening prose columns.
        direction = 1 if i > j else -1
        if not any((_center(a) - x) * direction > width
                   for k in range(j + direction, i + direction, direction)
                   if _body(blocks[k], width, height) for a in _boxes(blocks[k])):
            continue
        column = [(p, k, w["bounding_box"]) for p in host["paragraphs"]
                  for k, w in enumerate(p["words"]) if abs(_column_center(w, width) - x) < .35 * width]
        if not column:
            continue
        # Require a clean edge, no competing ink, and tight spacing.
        at_end = top >= max(a["y"] + a["h"] for _, _, a in column)
        if at_end:
            para, pos, a = column[-1]
            gap = top - a["y"] - a["h"]
            pos += 1
        elif bottom <= min(a["y"] for _, _, a in column):
            para, pos, a = column[0]
            gap = a["y"] - bottom
        else:
            continue
        if abs(_column_center(para["words"][pos - int(at_end)], width) - x) > .25 * width:
            continue
        wrap = 0 < pos < len(para["words"])
        if gap >= width:
            # Allow the typographic space after a question or before a
            # quotation only across an otherwise uninterrupted line wrap.
            before = para["words"][pos - 1]["text"] if at_end else part["text"]
            after = part["text"] if at_end else para["words"][pos]["text"]
            spaced = before[-1] in "?!？！" or before[-1] == "、" and after[0] in _OPENING
            if gap >= 1.5 * width or not wrap or not spaced:
                continue
        # Require the page's measured margins and column pitch for more
        # distant or unusually sized fragments. Do not guess in mid-column.
        if abs(i - j) != 1 or not .7 * width < size < 1.3 * width or gap >= width or para.get("ruby"):
            if len(column) < 8 or not _at_margin(para, pos, x, top, bottom, at_end, grid):
                continue
        if para.get("ruby") and (not wrap or not _shift_readings(para, pos, part)):
            continue
        para["words"][pos:pos] = part["words"]
        para["text"] = "".join(w["text"] for w in para["words"])
        para["bounding_box"] = _bounds([w["bounding_box"] for w in para["words"]])
        host["text"] = "".join(p["text"] for p in host["paragraphs"])
        host["bounding_box"] = _bounds(_boxes(host))
        blocks.pop(j)
        events.append({"kind": "column_fragment", "action": "fixed", "bounding_box": _bounds(boxes)})


def repair_fragments(page: dict) -> list[dict]:
    """Repair detached words on existing exports without reflowing paragraphs."""
    return repair_layout(page, fragments_only=True)


def repair_layout(page: dict, *, fragments_only=False) -> list[dict]:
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
    _fragments(blocks, grid, height, events)
    if fragments_only:
        if events:
            page["full_text"] = "\n".join(q["text"] for b in blocks for q in b["paragraphs"])
        return events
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
