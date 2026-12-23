"""Continuous geometry in metres. Segment parameters are in [0, 1]."""
from math import dist


def lerp(a, b, t):
    return [x + (y - x) * t for x, y in zip(a, b, strict=True)]


def first_hit(a, b, low, high):
    """Closed segment against a closed box, including tangency and inside starts."""
    enter, leave = 0.0, 1.0
    for p, q, lo, hi in zip(a, b, low, high, strict=True):
        if p == q:
            if not lo <= p <= hi:
                return None
        else:
            t1, t2 = (lo - p) / (q - p), (hi - p) / (q - p)
            enter, leave = max(enter, min(t1, t2)), min(leave, max(t1, t2))
            if enter > leave:
                return None
    return enter


def segment_box(a, b, low, high):
    """Return distance and minimizing parameter. Squared distance is quadratic
    between slab crossings. Check the stationary point on each such interval.
    """
    axes = list(zip(a, b, low, high, strict=True))
    cuts = {0.0, 1.0}
    for p, q, lo, hi in axes:
        if p != q:
            cuts.update(t for x in (lo, hi) if 0 < (t := (x - p) / (q - p)) < 1)
    knots = sorted(cuts)
    for left, right in zip(knots, knots[1:]):
        numerator = denominator = 0.0
        for p, q, lo, hi in axes:
            mid = p + (q - p) * (left + right) / 2
            if mid < lo or mid > hi:
                numerator += (q - p) * ((lo if mid < lo else hi) - p)
                denominator += (q - p) ** 2
        if denominator and left < numerator / denominator < right:
            cuts.add(numerator / denominator)

    def distance(t):
        point = lerp(a, b, t)
        return dist(point, [max(lo, min(x, hi)) for x, lo, hi in zip(point, low, high)])

    return min((distance(t), t) for t in cuts)
