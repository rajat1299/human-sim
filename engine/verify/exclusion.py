"""A certificate that a reduced body can never hold an object that rests on a shelf at a counter.

It is an outer bound over every posture the verifier in `articulated` could accept, so it
says `excluded` only when no motion that passes its collision and grip rules can hold the
object. Anything it cannot read in this form gives no certificate, never an exclusion.

The bound, for one arm and the leg on its side:

- The pads are on the object only if each finger's inner face comes within `TOUCH_M` of it.
  The point midway between those two places is on the hand's middle line, no farther past
  the wrist than the finger segment goes, and close to the object's axis (the two places lie
  on opposite sides of it). The arm is a chain, so the shoulder is at most the sum of its
  lengths from that point.
- The body cannot rise, so the shoulder's height follows from the lean alone.
- The legs may not enter any part of the scene, so the leg axis stays outside every static
  box that reaches its height, and in front of the wall. The shoulder is at most a short
  horizontal distance from it.
"""
import heapq
from math import hypot, sqrt

import numpy as np

from engine.humans import reduced
from world.frames import mat
from world.scene import subtree, world_transforms

from .articulated import FINGERS_ALONG_AXIS, JAW_TOLERANCE, MIN_PAD_OVERLAP_M, TOUCH_M

MARGIN_M = 0.001  # beyond the verifier's own tolerances
LEAN_STEPS = 2001
CELL_M = 0.001  # the finest square of floor that is searched
ROOT2 = sqrt(2)


def _boxes(cs, transforms, node):
    """(low, high) of each of the node's solid boxes that stands square to the world."""
    for name in cs.node(node).collision:
        shape = cs.assets[name]
        matrix = transforms[node] @ mat(shape.transform)
        if shape.kind == "box" and not shape.error and np.allclose(matrix[:3, :3], np.eye(3)):
            half = np.array(shape.size) / 2
            yield matrix[:3, 3] - half, matrix[:3, 3] + half


def _object(cs, transforms, moved, node):
    """(centre, half height, radius about the axis, is it round) of an upright object on a
    shelf, read from the same part the verifier grips."""
    entry = cs.node(node)
    if not {"graspable", "rests"} <= set(entry.roles) or node in moved or entry.parent is None \
            or "shelf" not in cs.node(entry.parent).roles:
        return None
    parts = [cs.assets[n] for n in entry.collision]
    main = next((p for p in parts if p.kind == "cylinder"), None) or \
        max((p for p in parts if p.kind == "box"), key=lambda p: np.prod(p.size), default=None)
    if main is None or main.error:
        return None
    matrix = transforms[node] @ mat(main.transform)
    if not np.allclose(matrix[:3, 1], (0, 1, 0)):
        return None
    if main.kind == "cylinder":
        return matrix[:3, 3], main.height / 2, main.radius, True
    x, height, z = main.size
    return matrix[:3, 3], height / 2, hypot(x, z) / 2, False


def _arm(body, side):
    """(shoulder offset from the lean pivot, length of the chain to the wrist)."""
    joints = {name: (parent, np.array(offset, float)) for name, parent, offset, _, _ in body.joints}
    chain, name = [], f"{side}_wdev"
    while name != f"{side}_flex":
        parent, offset = joints[name]
        chain.append((name.partition("_")[2], offset))
        name = parent
    if joints[name][0] != "lean" or any(np.any(o) for n, o in chain if n in ("abd", "rot", "pron")):
        return None
    return joints[name][1], sum(float(np.linalg.norm(o)) for _, o in chain)


def _around_joint(body, side):
    """How far the upper arm's capsule reaches past the shoulder joint in every direction, or
    None unless the arm's capsules run without a gap from there to the wrist."""
    offsets = {name: np.array(offset, float) for name, _, offset, _, _ in body.joints}
    cover = None
    for frame, end in ((f"{side}_rot", offsets[f"{side}_elbow"]),
                       (f"{side}_pron", offsets[f"{side}_wflex"])):
        parts = [c for c in body.capsules if c[1] == frame]
        if not parts:
            return None
        spare = parts[0][4] - float(np.linalg.norm(parts[0][2]))
        if spare < 0 or any(c[3] != d[2] for c, d in zip(parts, parts[1:])) \
                or not np.allclose(parts[-1][3], end):
            return None
        cover = spare if cover is None else cover
    return cover


def _nearest(point, blocked, cap):
    """A lower bound, up to `cap`, on the floor distance from `point` to anywhere outside
    every `(x0, x1, z0, z1, margin)` rectangle grown by its margin."""
    px, pz = point

    def inside(x, z, reach):  # all within `reach` of (x, z) is inside one grown rectangle
        return any(hypot(max(x0 - x, x - x1, 0), max(z0 - z, z - z1, 0)) + reach < margin
                   for x0, x1, z0, z1, margin in blocked)

    squares = [(0.0, px, pz, cap)]
    while squares:
        low, x, z, half = heapq.heappop(squares)  # nothing left is nearer than `low`
        if half <= CELL_M or low >= cap:
            return min(low, cap)
        half /= 2
        for nx in (x - half, x + half):
            for nz in (z - half, z + half):
                if not inside(nx, nz, half * ROOT2):
                    near = max(hypot(nx - px, nz - pz) - half * ROOT2, 0.0)
                    heapq.heappush(squares, (near, nx, nz, half))
    return cap


def exclusion(cs, node, body):
    """{"measured", "threshold", "excluded"} for `body` and the object `node`, or None when
    the scene or body is not of the form the bound is proven for.

    `measured` is the shortest distance any accepted posture leaves between a shoulder and the
    object, less the grip's allowances; `threshold` is the arm's reach.
    """
    transforms = world_transforms(cs)
    moved = set().union(*(subtree(cs, j.child) for j in cs.scene.joints)) \
        if cs.scene.joints else set()
    found = _object(cs, transforms, moved, node)
    if found is None or not any("counter" in n.roles for n in cs.scene.nodes):
        return None
    centre, half, radius, is_round = found
    walls = [(low, high) for n in cs.scene.nodes
             if {"wall", "structural"} <= set(n.roles) and n.id not in moved
             for low, high in _boxes(cs, transforms, n.id) if high[2] < centre[2] - radius]
    joints = {name: (parent, offset, axis, limits)
              for name, parent, offset, axis, limits in body.joints}
    parent, (lx0, hip, lz0), axis, (lean_low, lean_high) = joints["lean"]
    torso = [c for c in body.capsules if c[0] == "torso" and c[1] == "lean"]
    if not walls or len(torso) != 1 or parent != "root" or lx0 or lz0 or tuple(axis) != (-1, 0, 0):
        return None
    wall_low, wall_high = max(walls, key=lambda w: w[1][2])
    back, front = wall_low[2], wall_high[2]
    _, _, torso_a, torso_b, torso_r = torso[0]

    lean, step = np.linspace(lean_low - 1e-9, lean_high + 1e-9, LEAN_STEPS, retstep=True)
    shortest = []
    for side in "rl":
        arm = _arm(body, side)
        legs = [c for c in body.capsules if c[0] == f"{side}_leg" and c[1] == "root"]
        cover = _around_joint(body, side)
        if arm is None or len(legs) != 1 or cover is None:
            return None
        (sx, up, rear), to_wrist = arm
        _, _, leg_a, leg_b, leg_r = legs[0]
        leg_x = leg_a[0]
        if leg_a[2] or leg_b[2] or leg_b[0] != leg_x:
            return None
        _, _, root, tip, _ = next(s for s in body.shapes(dict.fromkeys(reduced.GRIPS, 0.0))
                                  if s[0] == f"{side}_finger")
        past_wrist = max(abs(root[1]), abs(tip[1] + MIN_PAD_OVERLAP_M))
        if is_round:  # how far the point midway between the two touches can be from the axis
            apart = (radius - 0.0005) * sqrt(1 - JAW_TOLERANCE ** 2 - FINGERS_ALONG_AXIS ** 2)
            off_axis = sqrt(max((radius + TOUCH_M) ** 2 - apart ** 2, 0.0))
        else:
            off_axis = radius + TOUCH_M
        allowance = to_wrist + past_wrist + off_axis + MARGIN_M - body.arm_reach

        height = hip + up * np.cos(lean) + rear * np.sin(lean)
        aside = np.hypot(sx - leg_x, rear * np.cos(lean) - up * np.sin(lean))
        cap = float(body.arm_reach + max(allowance, 0) + aside.max() + 0.05)

        # The wall can be left out of the floor behind it only if a body there is certain
        # to have its torso, shoulder and wrist behind it too.
        sine = np.sin(min(lean_high, np.pi / 2))
        base = hypot(torso_a[0], abs(torso_a[1]) * sine + abs(torso_a[2]))
        neck = np.array((sx, up, rear)) - torso_b
        neck = hypot(neck[0], abs(neck[1]) * sine + abs(neck[2]))
        top, bottom = wall_high[1], wall_low[1]
        reach = body.arm_reach + max(allowance, 0)
        high_object, low_object = centre[1] + half, centre[1] - half
        if not (base < front - back + torso_r + leg_r - leg_x and neck < front - back + torso_r + cover
                and centre[2] - radius - TOUCH_M - past_wrist > back
                and wall_low[0] < centre[0] - cap - 0.5 and wall_high[0] > centre[0] + cap + 0.5
                and bottom <= 0 and top > hip + hypot(up, rear)
                and 2 * top - height.max() - high_object > reach
                and height.min() + low_object - 2 * bottom > reach):
            return None

        low_y, high_y = leg_a[1], leg_b[1]
        blocked = [(-1e6, 1e6, -1e6, float(front), leg_r - MARGIN_M)]
        for n in cs.scene.nodes:
            # a floor may be touched, and a loose thing may be carried out of the way
            if n.id in moved or n.id == node or {"floor", "graspable"} & set(n.roles):
                continue
            for low, high in _boxes(cs, transforms, n.id):
                gap = max(low[1] - high_y, low_y - high[1], 0.0)
                if gap < leg_r:
                    margin = sqrt(leg_r ** 2 - gap ** 2) - MARGIN_M
                    blocked.append((float(low[0]), float(high[0]), float(low[2]), float(high[2]),
                                    margin))
        floor = _nearest((float(centre[0]), float(centre[2])), blocked, cap)

        level = np.hypot(np.maximum(floor - aside, 0),
                         np.maximum(np.maximum(height - high_object - TOUCH_M,
                                               low_object - TOUCH_M - height), 0))
        # between two lean steps the distance changes by no more than the shoulder moves
        shortest.append(float(level.min()) - hypot(up, rear) * step / 2 - allowance)
    measured = float(min(shortest))
    return {"measured": measured, "threshold": float(body.arm_reach),
            "excluded": measured > body.arm_reach}
