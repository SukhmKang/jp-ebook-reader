"""Read panel tiers top to bottom and Japanese columns right to left."""
from functools import lru_cache


def _runs(flags):
    import numpy as np
    edges = np.flatnonzero(np.diff(flags.astype(int), prepend=0, append=0))
    return edges.reshape(-1, 2)


def _gutters(projection, margin=0, flank=.14):
    """A white strip flanked by ink, allowing occasional ink across the gap."""
    for start, stop in _runs(projection < .055):
        if (stop - start >= 3 and start >= 15 + margin and stop <= len(projection) - 15 - margin
                and max(projection[start-15:start]) >= flank
                and max(projection[stop:stop+15]) >= flank):
            yield int((start + stop) // 2), int(stop - start)


def _rules(projection):
    """A narrow, solid border can separate panels with no white between them."""
    for start, stop in _runs(projection > .88):
        if (2 <= stop - start <= 6 and start >= 8 and stop <= len(projection) - 8
                and min(projection[start-8:start]) < .45 and min(projection[stop:stop+8]) < .45):
            yield int((start + stop) // 2), int(stop - start)


def _slanted(mask):
    """Look for sloped vertical gutters. Transpose to find horizontal ones."""
    import numpy as np
    length, width = mask.shape
    if min(length, width) < 100:
        return
    # Sample evenly spaced scanlines and shear them around the midpoint.
    # Six pixels between slopes gives at most 1.5 px error at either end.
    rows = np.linspace(0, length - 1, 64).astype(int)
    shifts = np.arange(6, min(length * .55, width * .7), 6)
    shifts = np.concatenate((-shifts, shifts))
    offsets = np.rint(shifts[:, None] * (rows / (length - 1) - .5)).astype(int)
    pad = int(abs(offsets).max())
    samples = np.pad(mask[rows], ((0, 0), (pad, pad)))
    strips = np.lib.stride_tricks.sliding_window_view(samples, width, axis=1)
    projections = strips[np.arange(len(rows)), pad + offsets].mean(axis=1)
    for shift, projection in zip(shifts, projections):
        # Exclude padded edges. Both borders must continue along the angle
        # for a substantial distance, not just the edge of a word balloon.
        for off, size in _gutters(projection, margin=abs(shift) / 2, flank=.35):
            if size >= 4:
                yield off, size, shift / length


def reading_order(image, boxes):
    """Return original indices for xyxy regions normalized to [0,10000]."""
    if len(boxes) < 2:
        return list(range(len(boxes)))
    import numpy as np
    from PIL import Image
    thumb = image.convert("L").resize((900, 900), Image.Resampling.BILINEAR)
    pixels = np.asarray(thumb)
    ink = pixels < 175
    dark = pixels < 100
    coords = [tuple(round(v * .09) for v in box) for box in boxes]
    centers = [((x + u) / 2, (y + v) / 2) for x, y, u, v in coords]

    @lru_cache(None)
    def candidates(frame, method):
        x, y, u, v = frame
        part = ink[y:v, x:u]
        result = []
        for axis in (1, 0):
            if method == "slope":
                lines = _slanted(part.T if axis else part)
            else:
                cuts = (_gutters(part.mean(axis=axis)) if method == "white"
                        else _rules(dark[y:v, x:u].mean(axis=axis)))
                lines = ((off, size, 0) for off, size in cuts)
            for off, size, slope in lines:
                result.append((axis, size, frame[axis] + off, slope))
        return sorted(result, reverse=True)

    def walk(indices, frame):
        if len(indices) <= 1:
            return indices
        x, y, u, v = frame
        for method in ("white", "rule", "slope"):
            for axis, _, cut, slope in candidates(frame, method):
                midpoint = (frame[1-axis] + frame[3-axis]) / 2
                first, second = [], []
                for i in indices:
                    at = cut + slope * (centers[i][1-axis] - midpoint)
                    if coords[i][axis] + 6 < at < coords[i][axis+2] - 6:
                        break
                    (first if centers[i][axis] < at else second).append(i)
                else:
                    if not first or not second:
                        continue
                    if axis == 1:
                        return walk(first, (x, y, u, cut)) + walk(second, (x, cut, u, v))
                    return walk(second, (cut, y, u, v)) + walk(first, (x, y, cut, v))
        # Borderless artwork or interrupted gutters. Prefer complete tiers when
        # there is appreciable vertical separation, then rightmost columns.
        for axis, min_gap in [(1, 12), (0, 0), (1, 0)]:
            ordered = sorted(indices, key=lambda i: coords[i][axis])
            right = -1
            choices = []
            for j, i in enumerate(ordered):
                gap = coords[i][axis] - right
                if j and gap >= min_gap:
                    choices.append((gap, j))
                right = max(right, coords[i][axis+2])
            if choices:
                j = max(choices)[1]
                a, b = ordered[:j], ordered[j:]
                if not axis:
                    a, b = b, a
                return walk(a, frame) + walk(b, frame)
        top = min(indices, key=lambda i: coords[i][1])
        row = [i for i in indices if coords[i][1] <= centers[top][1]]
        i = max(row, key=lambda a: centers[a][0])
        return [i] + walk([j for j in indices if j != i], frame)

    result = walk(list(range(len(boxes))), (0, 0, 900, 900))
    # Release the per-page masks even in long runs between GC cycles.
    del walk
    return result
