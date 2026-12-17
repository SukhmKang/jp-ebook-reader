"""Geometry shared by manga reconstruction and independent OCR passes.

Detector coordinates are normalized xyxy on a 10000 square. Reader coordinates
are always integer pixels in the original OCR coordinate system.
"""
import re
from statistics import median

from unicodedata import normalize

JP = re.compile(r'[一-龯々ぁ-んァ-ヺー]')


def area(b):
    return (b[2]-b[0]) * (b[3]-b[1])


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def pixels(box, size, pad=0):
    left, top, right, bottom = [round(v * size[i % 2] / 10000) for i, v in enumerate(box)]
    return (max(0, left-pad), max(0, top-pad), min(size[0], right+pad), min(size[1], bottom+pad))


def regions(detections):
    result = []
    for d in sorted(detections, key=lambda r: -r["score"]):
        if d["kind"] == "bubble" or d["score"] < .45:
            continue
        box = d["box"]
        if any(intersection(box, a["box"]) > .76 * min(area(box), area(a["box"])) for a in result):
            continue
        result.append(d)
    for d in detections:
        if d["kind"] == "bubble" and d["score"] >= .76 and not any(
                intersection(d["box"], t["box"]) > .45 * area(t["box"]) for t in result):
            result.append(d)
    return result


def text_crops(image, detected):
    return [image.crop(pixels(d["box"], image.size, pad=8)) for d in regions(detected)]


def rect(word):
    b = word["bounding_box"]
    return (b["x"], b["y"], b["x"]+b["w"], b["y"]+b["h"])


def bounds(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def box_dict(b):
    x, y, r, d = b
    return {"x": x, "y": y, "w": r-x, "h": d-y}


def normalized(b, size):
    return [round(v * 10000 / size[i % 2]) for i, v in enumerate(b)]


def group_words(page, targets):
    """Assign each source word at most once. Split even inside a Vision paragraph."""
    size = page["width"], page["height"]
    boxes = [pixels(r["box"], size) for r in targets]
    groups = [[] for _ in boxes]
    orphans = []
    for block in page["blocks"]:
        for p in block["paragraphs"]:
            run = []
            for w in p["words"]:
                b = rect(w)
                scored = [(intersection(b, a)/area(b), -area(a), j) for j, a in enumerate(boxes)]
                hit, _, j = max(scored, default=(0, 0, -1))
                if hit >= .40 or hit >= .15 and intersection(b, pixels(
                        targets[j]["box"], size, round(.012*min(size)))) >= .67*area(b):
                    groups[j].append(w)
                    if run:
                        orphans.append(run)
                        run = []
                    continue
                if run:
                    a = rect(run[-1])
                    if (max(b[0]-a[2], a[0]-b[2], 0) > 2*max(a[2]-a[0], b[2]-b[0])
                            or max(b[1]-a[3], a[1]-b[3], 0) > 2*max(a[3]-a[1], b[3]-b[1])):
                        orphans.append(run)
                        run = []
                run.append(w)
            if run:
                orphans.append(run)
    return groups, orphans


def horizontal(words):
    """Weight multi-character word aspect and neighboring word centers."""
    if not words:
        return False
    hs = vs = 0
    previous = None
    for w in words:
        x, y, u, v = rect(w)
        width, height = u-x, v-y
        if len(w["text"]) > 1:
            hs += len(w["text"]) if width > 1.5*height else 0
            vs += len(w["text"]) if height > 1.5*width else 0
        if previous:
            a, b, c, d = previous
            hs += int(abs(b+d-y-v) < height*.8 and x > a)
            vs += int(abs(a+c-x-u) < width*.8 and y > b)
        previous = x, y, u, v
    return hs > vs


def columns(words, across):
    def coords(word):
        x, y, u, v = rect(word)
        if across:
            return (y+v)/2, v-y, x
        return -(x+u)/2, u-x, y

    lines = []
    for w in sorted(words, key=coords):
        center, width, _ = coords(w)
        if not lines or center - median(coords(p)[0] for p in lines[-1]) > .52*width:
            lines.append([])
        lines[-1].append(w)
    return [sorted(line, key=lambda w: coords(w)[2]) for line in lines]


def text(words):
    return "".join(w["text"] for w in words)


def reading_lines(words, across):
    """A single detector box can enclose both tiers of a vertical afterword."""
    if across or len(words) < 80:
        return columns(words, across)
    # Look for a full-width gap in dense text. Ordinary spacing between
    # words, or a break in just one column, must not reset reading order.
    pitch = median(w["bounding_box"]["w"] for w in words)
    ordered = sorted(words, key=lambda w: rect(w)[1])
    bottom = 0
    for i, word in enumerate(ordered):
        _, y, _, v = rect(word)
        if y - bottom > 2 * pitch and 40 <= i <= len(ordered) - 40:
            upper, lower = ordered[:i], ordered[i:]
            a, b = columns(upper, False), columns(lower, False)
            if min(len(a), len(b)) >= 4:
                return a + b
        bottom = max(bottom, v)
    return columns(words, False)


def main_chars(s):
    return "".join(c for c in normalize("NFKC", s) if c.isalnum() or c in "々ー")


def _project(image, region, size, words, lines, across):
    """Find new lines using actual ink and existing word centers.

    Run in a rotated coordinate system (column locations increasing left to
    right in the array). Limit each new line to an observed band of pixels.
    """
    import numpy as np
    from difflib import SequenceMatcher
    x, y, u, v = pixels(region, image.size)
    raw = np.asarray(image.crop((x, y, u, v)).convert("L"))
    if raw.size < 16:
        return None
    # first axis = column sequence, second axis = reading direction
    ink = raw if across else raw.T[::-1]
    mask = ink < 160 if np.median(ink) > 145 else ink > 185
    width, height = mask.shape
    if width < len(lines)*3:
        return None
    centers = [None] * len(lines)
    anchors = columns(words, across)
    # Match whole lines using a strict measure. Avoid letting a crossed row
    # from Vision drag the newly recovered column over its neighbor.
    possible = []
    for j, anchor in enumerate(anchors):
        b = bounds([rect(w) for w in anchor])
        at = (b[1]+b[3])/2 * image.height/size[1]-y if across else u-(b[0]+b[2])/2 * image.width/size[0]
        for i, line in enumerate(lines):
            s, t = main_chars(line), main_chars(text(anchor))
            if not s or not t:
                continue
            score = SequenceMatcher(None, s, t, autojunk=False).ratio()
            if score >= .7:
                possible.append((score, -abs(at-(i+.5)*width/len(lines)), i, j, at))
    used = set()
    for _, _, i, j, at in sorted(possible, reverse=True):
        if j not in used and centers[i] is None and abs(at-(i+.5)*width/len(lines)) < .60*width/len(lines):
            centers[i] = at
            used.add(j)
    slot = width / len(lines)
    for i in range(len(lines)):
        if centers[i] is None:
            centers[i] = (i+.5)*slot
    cuts = [0]
    for a, b in zip(centers, centers[1:]):
        if b-a < .4*slot:
            return None
        mid = (a+b)/2
        span = max(1, round((b-a)*.21))
        cuts.append(min(range(max(1, round(mid)-span), min(width, round(mid)+span+1)),
                        key=lambda j: mask[j].sum() + .4*abs(mid-j)))
    cuts.append(width)
    result = []
    for i, line in enumerate(lines):
        lo, hi = cuts[i:i+2]
        if hi-lo < 3:
            return None
        part = mask[lo:hi]
        a = np.flatnonzero(part.sum(axis=1) >= max(1, min(3, height//30)))
        b = np.flatnonzero(part.sum(axis=0) >= max(1, (hi-lo)//16))
        if not a.size or not b.size:
            return None
        left, right = lo+int(a[0]), lo+int(a[-1])+1
        top, bottom = int(b[0]), int(b[-1])+1
        # Do not incorporate adjacent furigana or a balloon outline into
        # the glyph band. A Japanese body glyph is roughly one pitch wide.
        if not across and len(main_chars(line)) >= 2:
            pitch = (bottom-top)/len(line)
            if (right-left) > 1.23*pitch and pitch >= 6:
                # In reading coordinates ruby precedes the column.
                weights = mask[left:right,top:bottom].sum(axis=1)
                window = max(3, round(pitch))
                pos = int(np.argmax(np.convolve(weights, np.ones(window), mode="valid")))
                left += pos
                right = left + window
        if main_chars(line) and (right-left < 3 or bottom-top < 3*len(main_chars(line))):
            return None
        if across:
            box = (x+top, y+left, x+bottom, y+right)
        else:
            box = (u-right, y+top, u-left, y+bottom)
        b = pixels(normalized(box, image.size), size)
        if b[0] >= b[2] or b[1] >= b[3]:
            return None
        result.append({"text": line, "bounding_box": box_dict(b)})
    return result


def align(image, region, size, words, lines, across):
    """Copy unchanged word boxes. Only propose new boxes for changed lines."""
    from difflib import SequenceMatcher
    anchors = columns(words, across)
    projected = _project(image, region, size, words, lines, across)
    if not projected:
        return None
    result = []
    used = set()
    for target in projected:
        line = target["text"]
        t = rect(target)
        matches = []
        for j, anchor in enumerate(anchors):
            if j in used:
                continue
            b = bounds([rect(w) for w in anchor])
            overlap = intersection(b, t)/min(area(t), area(b))
            s, candidate = main_chars(line), main_chars(text(anchor))
            axis = 1 if across else 0
            if (len(candidate) == 1 and candidate == s and
                    b[axis+2]-b[axis] < .36*(t[axis+2]-t[axis])):
                # A single tiny furigana kana can match a much larger
                # utterance elsewhere in the same balloon.
                continue
            similarity = SequenceMatcher(None, s, candidate, autojunk=False).ratio() if s else 0
            if overlap >= .42 or (similarity >= .8 and len(s) >= 3 and overlap > .06):
                matches.append((similarity+overlap*.35, j, anchor))
        if not matches:
            result.append(target)
            continue
        _, j, anchor = max(matches)
        used.add(j)
        orig = text(anchor)
        if main_chars(orig) == main_chars(line) and main_chars(line):
            if orig != line and len(orig) == len(line):
                offset = 0
                for w in anchor:
                    n = len(w["text"])
                    result.append({**w, "text": line[offset:offset+n]})
                    offset += n
            else:
                result.extend(anchor)
        elif len(line) == len(orig) and SequenceMatcher(None, line, orig).ratio() >= .45:
            offset = 0
            for w in anchor:
                end = offset + len(w["text"])
                result.append({**w, "text": line[offset:end]})
                offset = end
        else:
            # The detected band may cover adjacent emphasis dots. Keep
            # a near-complete OCR column's x position when the end is lost.
            if (not across and len(orig) >= 3 and len(line) > len(orig)
                    and line.startswith(orig) and len(orig)/len(line) >= .70):
                x, y, u, v = bounds([rect(w) for w in anchor])
                d = min(size[1], round(y + (v-y) * len(line)/len(orig)))
                if d > v and abs(d-t[3]) <= u-x:
                    result.extend(anchor)
                    result.append({"text": line[len(orig):], "bounding_box": box_dict((x, v, u, d))})
                    continue
            result.append(target)
    if main_chars(text(result)) != main_chars("".join(lines)):
        return None
    return result


def _span_box(words, start, end, across):
    cursor, boxes = 0, []
    for w in words:
        n = len(w["text"])
        if cursor < end and cursor+n > start:
            box = list(rect(w))
            axis = 0 if across else 1
            length = box[axis+2] - box[axis]
            box[axis+2] -= round(length*max(0, cursor+n-end)/n)
            box[axis] += round(length*max(0, start-cursor)/n)
            boxes.append(box)
        cursor += n
    return bounds(boxes)


def _ruby_box(words, start, end, across, size, image):
    """Locate printed ink next to the base. Reject empty space and body text."""
    import numpy as np
    x, y, r, d = _span_box(words, start, end, across)
    if across:
        height = d-y
        band = (x, max(0, y-round(.68*height)), r, y)
    else:
        width = r-x
        band = (r, y, min(size[0], r+round(.60*width)), d)
    for w in words:
        a, b, c, e = rect(w)
        if across and min(c,r) > max(x,a) and e <= y:
            band = (x, max(e, band[1]), r, y)
        elif not across and min(d,e) > max(y,b) and a >= r:
            band = (r, y, min(a, band[2]), d)
    if area(band) < .12 * (r-x) * (d-y) or any(
            intersection(band, rect(w)) > .035 * area(band) for w in words):
        return None
    pixel_band = pixels(normalized(band, size), image.size)
    if area(pixel_band) <= 0:
        return None
    patch = np.asarray(image.crop(pixel_band).convert("L"))
    ink = patch < 175
    if not .023 < ink.mean() < .62:
        return None
    ys, xs = np.where(ink)
    if (xs.max()-xs.min()+1 < .2*patch.shape[1] or ys.max()-ys.min()+1 < .25*patch.shape[0]):
        return None
    return box_dict(band)


def attach_ruby(words, original, verified, across, image, size, issues):
    s = text(words)
    result = []

    def add(start, base, kana, box, confidence):
        if not box or not re.fullmatch(r"[ぁ-ゖァ-ヺゝゞヽヾー]+", normalize("NFKC", kana)):
            return False
        a = len(s[:start].encode("utf-16-le"))//2
        b = a + len(base.encode("utf-16-le"))//2
        if any(prev["end"] > a and prev["start"] < b for prev in result):
            return False
        result.append(dict(start=a, end=b, base=base, text=kana, bounding_box=box, confidence=confidence))
        return True

    for p in original:
        base = p["base"]
        options = [m.start() for m in re.finditer(re.escape(base), s)]
        if not options:
            issues.add("ruby-base-changed")
            continue
        parent_box = bounds([rect(w) for w in p["parents"]])
        def overlap(i):
            return intersection(_span_box(words, i, i+len(base), across), parent_box)
        start = max(options, key=overlap)
        # The printed reading can disagree with a valid dictionary variant.
        # Two independent visual readings take precedence over a lexical guess.
        alternatives = {kana for other, kana in verified if base == other}
        kana = p["text"]
        confidence = p["confidence"]
        if len(alternatives) == 1 and kana not in alternatives and s.count(base) == 1:
            kana, confidence = next(iter(alternatives)), .92
            issues.add("ruby-reading-changed")
        if overlap(start) < .32*area(parent_box) or not add(
                start, base, kana, p["bounding_box"], confidence):
            issues.add("ruby-anchor")
    cursor = 0
    for index, (base, kana) in enumerate(verified):
        if base not in s and len(normalize("NFKC", s)) == len(s):
            offset = normalize("NFKC", s).find(base, cursor)
            if offset >= 0:
                base = s[offset:offset+len(base)]
        i = s.find(base, cursor)
        # A later occurrence may belong to a different, longer ruby.
        limit = len(s)
        if i >= 0 and index+1 < len(verified):
            next_at = s.find(verified[index+1][0], i+len(base))
            if next_at >= 0:
                limit = next_at
        if i < 0 or s.find(base, i+len(base), limit) >= 0:
            issues.add("ruby-ambiguous")
            continue
        cursor = i + len(base)
        if any(p["base"] == base and p["text"] == kana and
               p["start"] == len(s[:i].encode("utf-16-le"))//2 for p in result):
            continue
        start = len(s[:i].encode("utf-16-le"))//2
        end = len(s[:cursor].encode("utf-16-le"))//2
        parts = sorted((p for p in result if start <= p["start"] and p["end"] <= end),
                       key=lambda p: p["start"])
        box = _ruby_box(words, i, cursor, across, size, image)
        # Consecutive tiny kana runs can represent a single printed compound.
        if parts and "".join(p["base"] for p in parts) == base and "".join(
                p["text"] for p in parts) == kana:
            box = box_dict(bounds([rect(p) for p in parts]))
        if box and parts:
            result = [p for p in result if p not in parts]
        if not add(i, base, kana, box, .92):
            issues.add("ruby-anchor")
    return sorted(result, key=lambda p: p["start"])


def _common_ruby(first, second):
    from collections import Counter

    def pairs(raw):
        return [(normalize("NFKC", base).rstrip("."), kana) for base, kana in raw]

    def combine(items, other):
        # A single printed compound is sometimes returned in pieces.
        # Only join consecutive pairs that agree on both strings.
        output = []
        i = 0
        while i < len(items):
            pair = items[i]
            end = i+1
            if pair not in other:
                for j in range(i+2, min(len(items), i+4)+1):
                    merged = tuple("".join(part) for part in zip(*items[i:j]))
                    if merged in other:
                        pair, end = merged, j
                        break
            output.append(pair)
            i = end
        return output

    left, right = pairs(first), pairs(second)
    remaining = Counter(combine(right, left))
    for pair in combine(left, right):
        if pair[0] and remaining[pair]:
            yield pair
            remaining[pair] -= 1


def _strip_small_kana(words, verified, expected, across):
    """Recover a tiny misread annotation without moving any larger characters."""
    if across or not verified:
        return words
    s = text(words)
    for base, kana in verified:
        if s.count(base) != 1:
            continue
        i = s.index(base)
        x, y, u, v = _span_box(words, i, i+len(base), False)
        for w in words:
            a, b, c, d = rect(w)
            if (u-.1*(u-x) <= a < u+.35*(u-x) and c-a < .59*(u-x)
                    and abs(b+d-y-v) < .45*(v-y)
                    and len(kana) == len(w["text"]) and re.fullmatch(r"[ぁ-ゖァ-ヺー]+", w["text"])):
                kept = [other for other in words if w is not other]
                if main_chars(text(kept)) == expected:
                    return kept
    return words


def _separate_rows(targets, first, second):
    """Two overlapping caption detections can repeat a clipped horizontal row.

    Require agreement from both models on both crops and an aligned edge.
    Trim only the partial copy, leaving the complete crop and source intact.
    """
    if not first or not second:
        return targets, first, second
    targets, first, second = list(targets), list(first), list(second)
    for i, a in enumerate(targets):
        x, y, right, bottom = a["box"]
        for j, b in enumerate(targets):
            left, top, u, v = b["box"]
            if not (i != j and y < top < bottom <= v and abs(x-left) < .1*(u-left)
                    and u-left > 2*(v-top) and right < u and top-y > 100
                    and intersection(a["box"], b["box"]) > .20*area(a["box"])):
                continue
            short, full = first[i]["lines"], first[j]["lines"]
            if (len(short) < 2 or len(full) != 1 or short != second[i]["lines"]
                    or full != second[j]["lines"]):
                continue
            part, whole = main_chars(short[-1]), main_chars(full[0])
            if len(part) < 3 or len(part) >= len(whole) or not whole.startswith(part):
                continue
            targets[i] = {**a, "box": [x, y, right, top]}
            for readings in (first, second):
                item = readings[i]
                lines = item["lines"][:-1]
                readings[i] = dict(item, lines=lines, ruby=[
                    pair for pair in item["ruby"] if pair[0] in "".join(lines)])
            break
    return targets, first, second


def _clip_to_page_neighbors(blocks):
    """Keep estimated ruby touch targets out of other bubbles' body text."""
    boxes = [rect(w) for b in blocks for p in b["paragraphs"] for w in p["words"]]
    for b in blocks:
        for para in b["paragraphs"]:
            for item in para.get("ruby", []):
                if item["confidence"] > .92:
                    continue
                x, y, u, v = rect(item)
                for left, top, right, bottom in boxes:
                    if not intersection((x, y, u, v), (left, top, right, bottom)):
                        continue
                    if min(right,u)-max(left,x) >= .85*(u-x) and y < bottom < v:
                        y = bottom
                    elif top <= y and v <= bottom and x < left < u:
                        u = left
                item["bounding_box"] = box_dict((x, y, u, v))


def rebuild(page, image, detections, readings, first=None, second=None, local=None):
    """Return a fresh reader page and auditable evidence. Inputs are immutable."""
    from manga_order import reading_order
    from manga_ruby import detect_ruby
    from book_store import validate_page
    size = page["width"], page["height"]
    if abs(image.width/image.height - size[0]/size[1]) > .008:
        raise ValueError("Scan and OCR dimensions disagree")
    targets = regions(detections)
    if any(result is not None and len(result) != len(targets) for result in (first, second, local)):
        raise ValueError("Recognition and detection counts disagree")
    targets, first, second = _separate_rows(targets, first, second)
    groups, orphans = group_words(page, targets)
    groups.extend(orphans)
    located = {id(w): i for i, words in enumerate(groups) for w in words}
    proposals = [[] for _ in groups]
    removed = set()
    reviews = []
    for p in detect_ruby(page, readings):
        parent = {located[id(w)] for w in p["parents"]}
        if len(parent) != 1:
            continue
        idx = next(iter(parent))
        pair = [p["base"], p["text"]]
        if p["confidence"] < .95:
            if idx < len(targets) and first and second and all(pair in result[idx]["ruby"] for result in (first, second)):
                p = {**p, "confidence": .92}
            else:
                reviews.append({"issue": "unverified-ruby", "region": idx, "pair": pair})
                continue
        proposals[idx].append(p)
        removed.update(id(w) for w in p["words"])

    order = reading_order(image, [d["box"] for d in targets])
    blocks, evidence = [], []
    # Keep orphan noise like folios out of panel segmentation.
    for idx in order + list(range(len(targets), len(groups))):
        region = targets[idx] if idx < len(targets) else None
        source = [w for w in groups[idx] if id(w) not in removed]
        across = horizontal(source)
        words = [w for line in reading_lines(source, across) for w in line] if region else source
        before = text(words)
        issues = set()
        verified = []
        decision = "geometry"
        if region:
            a, b = [r[idx] if r else None for r in (first, second)]
            if any(item and item.get("invalid") for item in (a, b)):
                issues.add("invalid-transcript")
            local_text = local[idx] if local else ""
            if a and b:
                verified = list(_common_ruby(a["ruby"], b["ruby"]))
                if len(verified) != max(len(a["ruby"]), len(b["ruby"])):
                    issues.add("ruby-disagreement")
            choices = [item for item in (a, b) if item and main_chars("".join(item["lines"]))]
            if choices:
                texts = [main_chars("".join(item["lines"])) for item in choices]
                choice = None
                if len(texts) == 2 and texts[0] == texts[1]:
                    choice = choices[0]
                elif local_text and main_chars(local_text) in texts:
                    choice = choices[texts.index(main_chars(local_text))]
                elif len(choices) == 2 and len(a["lines"]) == len(b["lines"]):
                    # A single uncertain character need not suppress recovery
                    # of a separate, clearly attested missing line.
                    merged = []
                    for one, two in zip(a["lines"], b["lines"]):
                        x, y = main_chars(one), main_chars(two)
                        if x == y:
                            merged.append(one)
                        elif bool(x and x in main_chars(before)) != bool(y and y in main_chars(before)):
                            merged.append(one if x and x in main_chars(before) else two)
                        else:
                            break
                    if len(merged) == len(a["lines"]):
                        choice = {"lines": merged}
                if len(set(texts)) > 1 or (a and b and len(choices) == 1):
                    issues.add("transcript-disagreement")
                if choice and main_chars(before) != main_chars("".join(choice["lines"])):
                    if not source:
                        x, y, u, v = pixels(region["box"], size)
                        across = (u-x) > (v-y)*1.65 and len(choice["lines"]) == 1
                    trimmed = _strip_small_kana(words, verified, main_chars("".join(choice["lines"])), across)
                    fitted = trimmed if trimmed is not words else align(
                        image, region["box"], size, source, choice["lines"], across)
                    if fitted:
                        words = fitted
                        if len(texts) == 2 and texts[0] == texts[1]:
                            decision = "vision"
                        elif "id" in choice:
                            decision = "vision+local"
                        else:
                            decision = "line-agreement"
                        if not source or any(len(w["text"]) > 1 and "bounding_box" in w
                                             and w not in source for w in fitted):
                            issues.add("check-new-boxes")
                    else:
                        issues.add("unaligned")
                elif not choice and main_chars(before) not in texts:
                    issues.add("unconfirmed-transcript")
            elif local_text and main_chars(before) != main_chars(local_text):
                issues.add("local-disagreement")
            if not words:
                issues.add("no-text")
            if region["score"] < .65:
                issues.add("weak-detection")
        elif JP.search(before):
            issues.add("outside-detection")

        if verified and not across:
            # A newly projected column may include its neighbor's ruby.
            # Restrict it to one body pitch, preserving original OCR boxes.
            for j, w in enumerate(words):
                if w in source:
                    continue
                x, y, u, v = rect(w)
                prev = [rect(q) for q in words if rect(q)[2] <= x+2 and
                        min(rect(q)[3], v) > max(rect(q)[1], y)
                        and any(base in q["text"] for base, _ in verified)]
                if not main_chars(w["text"]):
                    adjacent = [rect(q)[0] for q in words if rect(q)[0] > x and
                                min(rect(q)[3], v) > max(rect(q)[1], y) and main_chars(q["text"])]
                    if adjacent and x+4 < min(adjacent) < u:
                        u = min(adjacent)
                        words[j] = {**w, "bounding_box": box_dict((x, y, u, v))}
                if prev:
                    a, _, c, _ = max(prev, key=lambda box: box[2])
                    left = c + round((c-a)*.55)
                    if x < left and u-left >= .50*(c-a):
                        words[j] = {**w, "bounding_box": box_dict((left, y, u, v))}
        ruby = attach_ruby(words, proposals[idx], verified, across, image, size, issues)
        if words:
            clean = [{"text": w["text"], "bounding_box": dict(w["bounding_box"])} for w in words]
            b = box_dict(bounds([rect(w) for w in words]))
            para = dict(words=clean, text=text(words), bounding_box=b)
            if ruby:
                para["ruby"] = ruby
            blocks.append(dict(text=para["text"], paragraphs=[para], bounding_box=b, manga=True))
        evidence.append(dict(region=idx, source=text(source), geometric=before, text=text(words),
                             decision=decision, issues=sorted(issues), ruby=ruby,
                             box=region["box"] if region else normalized(bounds([rect(w) for w in groups[idx]]), size)))
    _clip_to_page_neighbors(blocks)
    result = {**page, "blocks": blocks, "full_text": "\n".join(b["text"] for b in blocks)}
    validate_page(result, page.get("page_index", 0))
    return result, {"regions": evidence, "reviews": reviews}
