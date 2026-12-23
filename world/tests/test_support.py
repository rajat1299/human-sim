"""The support check against layouts whose answer is known in closed form.

Every support surface is at y = 0 and reaches past the object in z (or the layout is a
corner), so an object of uniform density is steady exactly when its centre of mass lies
between its outermost contacts. The rule that `stands` replaced is kept here and run on
the same layouts, and every way the two differ is listed and explained.
"""
from collections import Counter

import numpy as np

from world import geometry as g
from world.frames import axis_angle, flat, pose
from world.records import Shape
from world.scene import stands, tessellate

TABLE_EDGE = 0.0
CLOSE = 0.003  # skip layouts this close to tipping: the answer would hang on tolerances


def mesh(*boxes):
    parts = [tessellate(Shape(kind="box", transform=flat(pose(np.add(low, high) / 2)),
                              size=tuple(map(float, np.subtract(high, low))))) for low, high in boxes]
    offsets = np.cumsum([0] + [len(v) for v, _ in parts[:-1]])
    return (np.vstack([v for v, _ in parts]),
            np.vstack([t + o for (_, t), o in zip(parts, offsets)]))


def centre_of_mass(boxes):
    volumes = [np.prod(np.subtract(high, low)) for low, high in boxes]
    return np.average([np.add(low, high) / 2 for low, high in boxes], axis=0, weights=volumes)


def old_rule(upper, supports):
    """b0ce6c6: every declared support must be under the middle of the bounding box."""
    if not supports:
        return None
    low, high = upper[0].min(0), upper[0].max(0)
    start = np.array([(low[0] + high[0]) / 2, low[1] + 0.002, (low[2] + high[2]) / 2])
    return all(g.BVH(v[t]).raycast(start, (0.0, -1.0, 0.0), 0.004) is not None
               for v, t in supports)


def overlaps(a, b):
    return min(a[1][0], b[1][0]) - max(a[0][0], b[0][0]) > CLOSE


def layouts(rng):
    """(family, object boxes, declared supports, other things nearby, steady?)"""
    table = ((-2, -0.5, -2), (TABLE_EDGE, 0, 2))
    w, h, d = rng.uniform(0.05, 0.3, 3)
    x = rng.uniform(-w, 0.05)
    box = ((x, 0, 0), (x + w, h, d))
    edge_truth = x + w / 2 < TABLE_EDGE
    declared = [table] if overlaps(box, table) else []
    family = rng.choice(["edge", "neighbours", "wall", "corner", "slats", "floating",
                         "handle", "mallet"])
    if family == "edge":
        return family, [box], declared, [], edge_truth
    if family == "neighbours":
        other = ((x, 0, d), (x + w, h, 2 * d))
        return family, [box], declared, [[other]], edge_truth
    if family == "wall":
        side = ((x + w, -0.5, 0), (x + w + 0.02, 1, d))
        return family, [box], declared, [[side]], edge_truth
    if family == "corner":
        z = rng.uniform(-d, 0.05)
        box = ((x, 0, z), (x + w, h, z + d))
        corner = ((-2, -0.5, -2), (0, 0, 0))
        inside = x + w / 2 < -CLOSE and z + d / 2 < -CLOSE
        if not inside and x + w / 2 < CLOSE and z + d / 2 < CLOSE:
            return None
        touching = x < -CLOSE and z < -CLOSE
        return family, [box], [corner] if touching else [], [], inside
    if family == "slats":
        slat, gap = rng.uniform(0.02, 0.1, 2)
        slats = [((i * (slat + gap), -0.02, -1), (i * (slat + gap) + slat, 0, 1)) for i in (0, 1)]
        x = rng.uniform(-w, 2 * slat + gap)
        box = ((x, 0, 0), (x + w, h, d))
        reach = [min(x + w, s[1][0]) - max(x, s[0][0]) for s in slats]
        if min(map(abs, reach)) < CLOSE:
            return None  # a sliver of contact would decide it
        under = [s for s in slats if overlaps(box, s)]
        if not under:
            return family, [box], [], [[s] for s in slats], False
        low = max(x, min(s[0][0] for s in under))
        high = min(x + w, max(s[1][0] for s in under))
        middle = x + w / 2
        if min(abs(middle - low), abs(middle - high)) < CLOSE:
            return None
        return family, [box], under, [[s] for s in slats], low < middle < high
    if family == "floating":
        lift = rng.uniform(0.01, 0.5)
        box = ((x, lift, 0), (x + w, lift + h, d))
        sides = [[((x - 0.02, -0.5, 0), (x, 2, d))], [((x + w, -0.5, 0), (x + w + 0.02, 2, d))]]
        return family, [box], [], [[table], *sides], False
    # a body with a second part out to one side, clear of the table
    length = rng.uniform(0.05, 0.4)
    thick = rng.uniform(0.005, 0.02) if family == "handle" else rng.uniform(0.5, 1.0) * h
    left = rng.random() < 0.5
    start = x - length if left else x + w
    part = ((start, h * 0.4, 0), (start + length, h * 0.4 + thick, d))
    boxes = [box, part]
    com = centre_of_mass(boxes)[0]
    # only the body touches the table: the weight must be between the body's own edges
    contact = (x, min(x + w, TABLE_EDGE))
    if min(abs(com - contact[0]), abs(com - contact[1])) < CLOSE:
        return None
    return family, boxes, declared, [], bool(declared) and contact[0] < com < contact[1]


def test_old_and_new_support_rules_on_generated_layouts():
    rng = np.random.default_rng(1)
    seen, differ, total = Counter(), Counter(), 0
    while total < 4000:
        made = layouts(rng)
        if made is None:
            continue
        family, boxes, declared, nearby, truth = made
        low = np.min([b[0] for b in boxes], axis=0)
        high = np.max([b[1] for b in boxes], axis=0)
        critical = [centre_of_mass(boxes)[0], (low[0] + high[0]) / 2]
        edges = [TABLE_EDGE] + ([boxes[0][0][0], boxes[0][1][0]] if family != "slats" else [])
        if min(abs(c - e) for c in critical for e in edges) < CLOSE:
            continue
        if family != "floating" and declared and not any(
                overlaps(boxes[0], s) for s in declared):
            continue
        turn = pose(rng.uniform(-3, 3, 3), axis_angle((0, 1, 0), rng.uniform(-np.pi, np.pi)))

        def placed(shapes):
            v, t = mesh(*shapes)
            return v @ turn[:3, :3].T + turn[:3, 3], t

        upper = placed(boxes)
        supports = [placed([s]) for s in declared]
        others = [placed(n) for n in nearby]
        new, old = stands(upper, supports + others), old_rule(upper, supports)
        total += 1
        seen[family] += 1
        where = f"{family} {boxes} on {declared}: new {new}, old {old}, truth {truth}"
        assert new is None or new == truth, where  # never a wrong answer
        if new is None:  # only where the two places for the weight disagree
            assert family in ("handle", "mallet"), where
        if new != old:
            kind = "new unknown" if new is None else "new right"
            assert new is None or old != truth, where
            differ[family, kind, {None: "old unknown", True: "old pass", False: "old fail"}[old]] += 1
    assert len(seen) == 8 and min(seen.values()) > 300, seen
    # Each way the two rules differ, and why:
    explained = {
        # the old rule passed a tipping object: something lay under the middle of the box,
        # but a long part made the weight fall outside the body's own contact
        ("handle", "new right", "old pass"), ("mallet", "new right", "old pass"),
        # the old rule looked only under the middle, so failed a box bridging the gap
        ("slats", "new right", "old fail"),
        # nothing declared to hold it: old said unknown, but nothing is under it at all
        ("edge", "new right", "old unknown"), ("neighbours", "new right", "old unknown"),
        ("wall", "new right", "old unknown"), ("corner", "new right", "old unknown"),
        ("slats", "new right", "old unknown"), ("floating", "new right", "old unknown"),
        ("handle", "new right", "old unknown"), ("mallet", "new right", "old unknown"),
        # the old rule judged the middle of the bounding box, which a handle or a head
        # moves away from the weight: new answers only when both agree
        ("handle", "new unknown", "old pass"), ("handle", "new unknown", "old fail"),
        ("mallet", "new unknown", "old pass"), ("mallet", "new unknown", "old fail"),
        ("handle", "new unknown", "old unknown"), ("mallet", "new unknown", "old unknown"),
    }
    assert set(differ) <= explained, set(differ) - explained
