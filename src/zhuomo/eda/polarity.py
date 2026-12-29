"""Conservative footprint evidence in local mil coordinates."""
from math import dist, isfinite


def _bar(path):
    if not isinstance(path, list) or len(path) != 1 or not isinstance(path[0], list):
        return None
    p = path[0]
    if len(p) != 11 or p[2] != "L" or p[:2] != p[-2:]:
        return None
    values = p[:2] + p[3:-2]
    if not all(isinstance(v, (float, int)) and isfinite(v) for v in values):
        return None
    xs, ys = values[::2], values[1::2]
    if len(set(xs)) != 2 or len(set(ys)) != 2 or len(set(zip(xs, ys))) != 4:
        return None
    if any((xs[i] == xs[i-1]) == (ys[i] == ys[i-1]) for i in range(4)):
        return None
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if max(w, h) < 2.5 * min(w, h):
        return None
    return (sum(xs)/4, sum(ys)/4), w > h, min(w, h), max(w, h)


def positive_pad(pads, fills):
    """Only trust a centred cross with matching minus on the other pad's side."""
    if len(pads) != 2:
        return ""
    try:
        centres = [(float(p["centerX"]), float(p["centerY"])) for p in pads]
    except (KeyError, TypeError, ValueError):
        return ""
    span = dist(*centres)
    if not isfinite(span) or span <= 0:
        return ""
    bars = [b for f in fills if f.get("layerId") == 3 and f.get("fillStyle") == "SOLID"
            and (b := _bar(f.get("path")))]
    if len(bars) != 3:
        return ""
    candidates = set()
    for i, (pt, horizontal, thickness, length) in enumerate(bars):
        cross, minus = sorted(bars[:i] + bars[i+1:], key=lambda b: dist(pt, b[0]))
        if cross[1] == horizontal or minus[1] != horizontal or dist(pt, cross[0]) > thickness * .3:
            continue
        if abs(length-minus[3]) > length*.15 or any(abs(thickness-b[2]) > thickness*.25 for b in bars):
            continue
        for j, center in enumerate(centres):
            other = centres[1-j]
            if dist(pt, center) > span*.55 or dist(minus[0], other) > span*.55:
                continue
            # The sign pair should lie along the pad axis.
            if dist([pt[k]+other[k]-center[k] for k in range(2)], minus[0]) <= span*.2:
                candidates.add(str(pads[j].get("num") or ""))
    return next(iter(candidates)) if len(candidates) == 1 else ""
