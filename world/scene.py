"""Poses, meshes, spatial queries and pre-trial validity checks over a CompiledScene."""
from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple

import numpy as np

from . import geometry as g
from .frames import apply, axis_angle, from_transform, mat, pose
from .records import Constraint

CONTACT_TOLERANCE = 0.001  # touching faces closer than this are not intersections
UNCERTAIN = "?"  # first_blocker: nothing seen in the way, but elements are missing
SUPPORT_TOLERANCE = 0.002
HINGE_REACH = 0.03
MAX_EDGES = 128  # beyond this, penetration depth uses sampled directions only
CYLINDER_SEGMENTS = 32


def joint_motion(cs, joint, value):
    pivot, axis = np.array(joint.pivot), np.array(joint.axis)
    if cs.joint_kinds[joint.id] == "prismatic":
        return pose(axis * value)
    r = axis_angle(axis, value)
    return pose(pivot - r @ pivot, r)


def world_transforms(cs, q=None):
    """Node id -> world matrix at joint values `q` (joint id -> rad or m)."""
    q = q or {}
    unknown = q.keys() - {j.id for j in cs.scene.joints}
    if unknown:
        raise KeyError(f"unknown joints: {sorted(unknown)}")
    joints = {j.child: j for j in cs.scene.joints}
    nodes = {n.id: n for n in cs.scene.nodes}
    out = {}

    def resolve(node_id):
        if node_id not in out:
            node = nodes[node_id]
            matrix = from_transform(node.local)
            joint = joints.get(node_id)
            if joint:
                value = q.get(joint.id, joint.initial)
                if not joint.limits[0] - 1e-9 <= value <= joint.limits[1] + 1e-9:
                    raise ValueError(f"{joint.id} = {value} is outside its limits")
                matrix = joint_motion(cs, joint, value) @ matrix
            out[node_id] = resolve(node.parent) @ matrix if node.parent else matrix
        return out[node_id]

    for node_id in nodes:
        resolve(node_id)
    return out


def tessellate(shape):
    """(vertices, triangles) in the node frame, outward wound."""
    local = mat(shape.transform)
    if shape.kind == "box":
        v = np.array([[sx, sy, sz] for sx in (-.5, .5) for sy in (-.5, .5)
                      for sz in (-.5, .5)]) * shape.size
        t = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    elif shape.kind == "cylinder":
        n = CYLINDER_SEGMENTS
        angle = np.arange(n) * 2 * np.pi / n
        ring = np.stack([np.cos(angle), np.zeros(n), np.sin(angle)], 1) * shape.radius
        half = np.array([0, shape.height / 2, 0])
        v = np.vstack([ring - half, ring + half, -half, half])
        t = []
        for i in range(n):
            j = (i + 1) % n
            t += [(i, i + n, j + n), (i, j + n, j), (2 * n, i, j), (2 * n + 1, j + n, i + n)]
    else:
        v, t = np.array(shape.vertices), shape.triangles
    return apply(local, v), np.array(t)


def meshes(cs, q=None, layer="collision"):
    """Node id -> (world vertices, triangles). Exchange these, not pass/fail flags."""
    transforms = world_transforms(cs, q)
    out = {}
    for node in cs.scene.nodes:
        parts = [tessellate(cs.assets[name]) for name in getattr(node, layer)]
        if parts:
            offsets = np.cumsum([0] + [len(v) for v, _ in parts[:-1]])
            out[node.id] = (apply(transforms[node.id], np.vstack([v for v, _ in parts])),
                            np.vstack([t + o for (_, t), o in zip(parts, offsets)]))
    return out


@dataclass(frozen=True)
class Collider:
    node: str
    asset: str
    shape: g.Convex
    solid: bool = True  # False: one triangle of a non-convex or open surface


def _convexes(shape, world):
    matrix = world @ mat(shape.transform)
    if shape.kind == "box":
        return [g.box(matrix, shape.size, error=shape.error)], True
    if shape.kind == "cylinder":
        return [g.cylinder(matrix, shape.radius, shape.height, error=shape.error)], True
    v = apply(world, tessellate(shape)[0])
    if g.is_convex(np.array(shape.vertices), shape.triangles):
        tri = v[np.array(shape.triangles)]
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        edges = _directions((np.roll(tri, -1, 1) - tri).reshape(-1, 3))
        inexact = len(edges) > MAX_EDGES  # all edge pairs would be quadratic
        return [g.hull(v, normals=_directions(normals), edges=None if inexact else edges,
                       inexact=inexact, error=shape.error)], True
    return [g.hull(v[list(tri)], error=shape.error) for tri in shape.triangles], False


def _directions(vectors):
    """Distinct unit directions, ignoring sign."""
    length = np.linalg.norm(vectors, axis=1)
    unit = vectors[length > 1e-12] / length[length > 1e-12, None]
    lead = np.take_along_axis(unit, np.argmax(np.abs(unit) > 1e-6, axis=1)[:, None], 1)
    unit = unit * np.where(lead < 0, -1, 1)
    return unit[np.unique(np.round(unit, 6), axis=0, return_index=True)[1]]


def colliders(cs, q=None, nodes=None):
    transforms = world_transforms(cs, q)
    out = []
    for node in cs.scene.nodes:
        if nodes is not None and node.id not in nodes:
            continue
        for name in node.collision:
            shapes, solid = _convexes(cs.assets[name], transforms[node.id])
            out += [Collider(node.id, name, shape, solid) for shape in shapes]
    return out


def _enclosures(cs, q, point, region, candidates):
    """For each non-solid asset: (node, asset, "inside" | "open") when a proxy may be in it.

    Loose triangles cannot see a proxy that is wholly within them, so ray parity is run
    per asset. A surface that is not closed cannot answer: it is "open" whenever the
    proxy's `region` (low, high) reaches its box, because it may have come in by the hole.
    """
    transforms = world_transforms(cs, q)
    for node_id, asset in sorted({(c.node, c.asset) for c in candidates if not c.solid}):
        vertices, triangles = tessellate(cs.assets[asset])
        vertices = apply(transforms[node_id], vertices)
        low, high = vertices.min(0), vertices.max(0)
        if not g.is_closed(triangles):
            if not ((region[0] > high).any() or (region[1] < low).any()):
                yield node_id, asset, "open"
        elif (low <= point).all() and (point <= high).all():
            inside = _inside_mesh(vertices, triangles, point)
            if inside is not False:
                yield node_id, asset, "inside" if inside else "open"


def site(cs, ref, q=None):
    """World position of "node.site"."""
    node, _, name = ref.rpartition(".")
    return apply(world_transforms(cs, q)[node], cs.sites[node][name])


def bounds(cs, node_ids, q=None):
    """Node id -> world axis-aligned box of its collision shapes."""
    out = {}
    for node_id, (v, _) in meshes(cs, q).items():
        if node_id in node_ids:
            out[node_id] = (tuple(map(float, v.min(0))), tuple(map(float, v.max(0))))
    return out


def first_blocker(cs, eye, target, q=None, ignore=()):
    """Node id of the first surface between eye and target, or None when the point is visible.

    Rays are exact against the tessellated proxies and do not widen them by their error.
    Returns UNCERTAIN instead of None when some elements were never converted.
    """
    owners, triangles = [], []
    for node_id, (v, t) in meshes(cs, q).items():
        if node_id not in ignore:
            triangles.append(v[t])
            owners += [node_id] * len(t)
    clear = UNCERTAIN if cs.missing_elements else None
    if not owners:
        return clear
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    hit = g.BVH(np.vstack(triangles)).raycast(eye, target - eye, 1 - 1e-6)
    return owners[hit[1]] if hit else clear


def _inside_mesh(vertices, triangles, point):
    """Ray parity on a closed surface. None when two rays disagree (one grazed an edge)."""
    tri = vertices[triangles]
    answers = set()
    for direction in ((0.5377, 0.6721, 0.5087), (-0.6113, 0.3529, -0.7083)):
        t = g._ray_triangles(point, np.array(direction), tri)
        answers.add(int(((t > 1e-9) & np.isfinite(t)).sum()) % 2 == 1)
    return answers.pop() if len(answers) == 1 else None


class Nearest(NamedTuple):
    clearance: float  # lower bound: proxy errors are already subtracted
    node: str | None
    certain: bool  # False when an open surface might enclose the proxy


def nearest(cs, shape, q=None, ignore=()):
    """Closest collision surface to a proxy."""
    every = [c for c in colliders(cs, q) if c.node not in ignore]
    best = (np.inf, None)
    for c in every:
        d = g.distance(shape, c.shape) - c.shape.error - shape.error
        if d < best[0]:
            best = (d, c.node)
    certain = not cs.missing_elements
    centre = shape.points.mean(0)
    for node_id, asset, state in _enclosures(cs, q, centre, shape.aabb(), every):
        if state == "inside":
            # to get out it must cross to the nearest face and then clear its own size
            face = min(g.distance(g.sphere(centre, 0), c.shape) for c in every
                       if (c.node, c.asset) == (node_id, asset))
            best = min(best, (-(max(face, 0) + shape.max_radius(centre)), node_id))
        else:
            certain = False
    return Nearest(*best, certain)


@dataclass(frozen=True)
class Allowance:
    """Legal contact: this link, this surface, this time window, this contact mode."""
    link: str
    node: str
    mode: str
    t0: float = 0.0
    t1: float = 1.0
    asset: str | None = None  # None: any surface of the node
    penetration: float = 0.0


@dataclass(frozen=True)
class Contact:
    node: str
    asset: str
    result: g.Sweep


def _near(box_low, box_high, shape, pad=0.0):
    low, high = shape.aabb()
    return not ((low > box_high + pad).any() or (high < box_low - pad).any())


def _verdict(contacts):
    contacts.sort(key=lambda x: (x.result.status != "hit", x.result.time or 0))
    return (contacts[0].result.status if contacts else "clear"), tuple(contacts)


# ponytail: narrow phase visits every collider after an AABB reject; put imported
# triangle soups behind BVH.query when a scene has thousands of them
def sweep_link(cs, link, motion, mode="move", allowances=(), q=None, margin=0.0, ignore=()):
    """Sweep a moving proxy through the scene held at `q`.

    Returns (status, contacts): contacts are every surface the proxy hits
    illegally or cannot be proven clear of, earliest first.
    """
    low, high = motion.swept_aabb()
    low, high = low - max(margin, 0), high + max(margin, 0)
    every = [c for c in colliders(cs, q) if c.node not in ignore]
    contacts = []
    for c in every:
        if not _near(low, high, c.shape):
            continue
        windows = [g.Window(a.t0, a.t1, a.penetration) for a in allowances
                   if a.link == link and a.node == c.node and a.mode == mode
                   and a.asset in (None, c.asset)]
        result = g.sweep(motion, g.static(c.shape), margin, windows)
        if result.status != "clear":
            contacts.append(Contact(c.node, c.asset, result))
    # with no surface crossed, containment cannot change, so one instant decides it
    for node_id, asset, state in _enclosures(cs, q, motion.at(0).points.mean(0), (low, high),
                                             every):
        contacts.append(Contact(node_id, asset, g.Sweep(
            "hit" if state == "inside" else "unknown", 0.0, None,
            "enclosed" if state == "inside" else "open_surface")))
    contacts += [Contact(e, "", g.Sweep("unknown", 0.0, None, "not_converted"))
                 for e in cs.missing_elements if e not in ignore]
    return _verdict(contacts)


def subtree(cs, node_id):
    out = {node_id}
    while True:
        more = {n.id for n in cs.scene.nodes if n.parent in out} - out
        if not more:
            return out
        out |= more


def sweep_joint(cs, joint_id, q0=None, q1=None, q=None, margin=0.0):
    """Continuously move a joint through [q0, q1] against everything it does not carry.

    Surfaces already touching at rest (hinge and stop faces) may stay in contact but
    not penetrate by more than CONTACT_TOLERANCE. Every other pair must keep `margin`.
    """
    joint = cs.joint(joint_id)
    q0 = joint.limits[0] if q0 is None else q0
    q1 = joint.limits[1] if q1 is None else q1
    for value in (q0, q1):
        if not joint.limits[0] - 1e-9 <= value <= joint.limits[1] + 1e-9:
            raise ValueError("sweep leaves the joint limits")
    if not joint.limits[0] <= 0 <= joint.limits[1]:
        raise ValueError("joint limits must include the rest value 0")
    moving = subtree(cs, joint.child)
    base = {**(q or {}), joint_id: 0.0}
    parent = world_transforms(cs, base)[joint.parent]
    pivot, axis = apply(parent, joint.pivot), parent[:3, :3] @ joint.axis
    every = colliders(cs, base)
    carried = [c for c in every if c.node in moving]
    fixed = [c for c in every if c.node not in moving]
    found = []
    for m in carried:
        if cs.joint_kinds[joint_id] == "revolute":
            motion = g.hinge(m.shape, pivot, axis, q0, q1)
        else:
            motion = g.slide(m.shape, axis, q0, q1)
        low, high = motion.swept_aabb()
        for c in fixed:
            if not _near(low - max(margin, 0), high + max(margin, 0), c.shape):
                continue
            mating = g.distance(m.shape, c.shape) <= CONTACT_TOLERANCE
            floor = -CONTACT_TOLERANCE if mating and m.solid and c.solid else margin
            result = g.sweep(motion, g.static(c.shape), floor)
            if mating and result.status == "hit" and not (m.solid and c.solid):
                result = g.Sweep("unknown", result.time, result.clearance, "mating_surface")
            if result.status != "clear":
                found.append((m.node, Contact(c.node, c.asset, result)))
    # a static part enclosed by a moving non-convex one, or the reverse, at the start
    for inner, outer in ((carried, fixed), (fixed, carried)):
        for c in inner:
            # a carried part can reach an open surface anywhere along its path
            if c.node not in moving:
                region = c.shape.aabb()
            elif cs.joint_kinds[joint_id] == "revolute":
                region = g.hinge(c.shape, pivot, axis, q0, q1).swept_aabb()
            else:
                region = g.slide(c.shape, axis, q0, q1).swept_aabb()
            for node_id, asset, _ in _enclosures(cs, base, c.shape.points.mean(0), region, outer):
                found.append((joint.child, Contact(node_id, asset, g.Sweep(
                    "unknown", 0.0, None, "enclosure"))))
    unchecked = [f"{joint.child} carries no geometry"] if not carried else []
    unchecked += [f"{e} was not converted" for e in cs.missing_elements]
    found += [(joint.child, Contact(joint.child, "", g.Sweep("unknown", q0, None, why)))
              for why in unchecked]
    found.sort(key=lambda x: (x[1].result.status != "hit", x[1].result.time or 0))
    return (found[0][1].result.status if found else "clear"), tuple(found)


def _clearance(a, b):
    return min(g.distance(x.shape, y.shape) for x in a for y in b)


def contacts(cs, q=None):
    """Node pairs with surfaces within SUPPORT_TOLERANCE of each other."""
    shapes = {}
    for c in colliders(cs, q):
        shapes.setdefault(c.node, []).append(c.shape)
    return {(a, b) for a, b in combinations(sorted(shapes), 2)
            if any(g.distance(x, y) <= SUPPORT_TOLERANCE for x in shapes[a] for y in shapes[b]
                   if _near(*x.aabb(), y, SUPPORT_TOLERANCE))}


def grounded(cs, touching):
    """Nodes joined to a floor or wall through a chain of contacts or joints."""
    links = touching | {(j.parent, j.child) for j in cs.scene.joints}
    links |= {(b, a) for a, b in links}
    held = {n.id for n in cs.scene.nodes if "structural" in n.roles and n.collision}
    while True:
        more = {b for a, b in links if a in held} - held
        if not more:
            return held
        held |= more


def _clip(polygon, height):
    """The part of a convex polygon (points in space) where `height(point)` is not negative."""
    out = []
    for i, p in enumerate(polygon):
        r = polygon[(i + 1) % len(polygon)]
        a, b = height(p), height(r)
        if a >= -1e-9:
            out.append(p)
        if min(a, b) < -1e-9 and max(a, b) > 1e-9:
            out.append(p + (r - p) * (a / (a - b)))
    return out


def _centroid(vertices, triangles):
    """Volume centroid, or None unless the surfaces are closed and wound outward."""
    if not g.is_closed(triangles):
        return None
    tri = vertices[triangles] - vertices[0]
    six_volumes = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))
    if six_volumes.sum() <= 1e-12:
        return None
    return vertices[0] + six_volumes @ tri.sum(1) / (4 * six_volumes.sum())


def _overlaps(feet, lowers, low, high):
    """(x, z) corners of the areas where an upward face of `lowers`, at a height between
    `low` and `high`, lies under one of the triangles `feet`. None when a surface there
    is open or inside out, so which way it faces is not known.
    """
    flat = []
    for tri in feet:
        u, v = (tri[1] - tri[0])[[0, 2]], (tri[2] - tri[0])[[0, 2]]
        turn = u[0] * v[1] - u[1] * v[0]
        if abs(turn) > 1e-10:
            flat.append(tri if turn > 0 else tri[::-1])
    if not flat:
        return []
    reach = np.concatenate(flat)[:, [0, 2]]
    points = []
    for vertices, triangles in lowers:
        tops = vertices[triangles]
        lows, highs = tops.min(1), tops.max(1)
        near = ((lows[:, 1] <= high) & (highs[:, 1] >= low)
                & (lows[:, [0, 2]] <= reach.max(0)).all(1)
                & (highs[:, [0, 2]] >= reach.min(0)).all(1))
        normals = np.cross(tops[:, 1] - tops[:, 0], tops[:, 2] - tops[:, 0])
        rise = normals[:, 1] / np.maximum(np.linalg.norm(normals, axis=1), 1e-300)
        near &= np.abs(rise) > 0.1  # walls and side faces hold nothing up
        if not near.any():
            continue
        if _centroid(vertices, triangles) is None:
            return None
        for top in tops[near & (rise > 0)]:
            for foot in flat:
                polygon = list(top)
                for start, end in zip(foot, np.roll(foot, -1, 0)):
                    ex, ez = (end - start)[[0, 2]]
                    polygon = _clip(polygon, lambda p: ex * (p[2] - start[2]) - ez * (p[0] - start[0]))
                polygon = _clip(polygon, lambda p: p[1] - low)
                polygon = _clip(polygon, lambda p: high - p[1])
                if len(polygon) > 2:
                    x, z = np.array(polygon)[:, [0, 2]].T
                    if abs(x @ np.roll(z, -1) - z @ np.roll(x, -1)) > 2e-10:  # not just an edge
                        points += list(np.stack([x, z], 1))
    return points


def contact_points(upper, lowers):
    """Where `upper`'s flat underside lies on top of `lowers`, as (x, z) points.

    `upper` and `lowers` are (world vertices, triangles). None when this cannot tell.
    """
    vertices, triangles = upper
    base = vertices[:, 1].min()
    faces = vertices[triangles]
    feet = faces[(faces[:, :, 1] <= base + SUPPORT_TOLERANCE).all(1)]
    spread = np.cross(feet[:, 1] - feet[:, 0], feet[:, 2] - feet[:, 0])[:, 1]
    if not (np.abs(spread) > 1e-10).any():
        return None  # no flat underside
    return _overlaps(feet, lowers, base - SUPPORT_TOLERANCE, base + SUPPORT_TOLERANCE)


def _surrounded(centre, points):
    """Is `centre` inside the convex hull: seen from it, no gap wider than half a turn?"""
    away = np.array(points) - centre
    if np.linalg.norm(away, axis=1).min() < 1e-6:
        return True
    angles = np.sort(np.arctan2(away[:, 1], away[:, 0]))
    return bool(np.diff(angles, append=angles[0] + 2 * np.pi).max() <= np.pi + 1e-6)


def stands(upper, lowers):
    """Does `upper` rest steadily on `lowers`? True or False only where that is provable.

    Contacts from every support count together. The weight is taken at the volume
    centroid (uniform density) and at the middle of the bounding box; they must agree.
    False also needs that nothing higher up could be holding it, as a rim or hook would.
    """
    points = contact_points(upper, lowers)
    if points is None:
        return None
    vertices, triangles = upper
    low, high = vertices.min(0), vertices.max(0)
    centroid = _centroid(vertices, triangles)
    answers = {False}
    if points:
        if centroid is None:
            return None
        answers = {_surrounded(c[[0, 2]], points) for c in (centroid, (low + high) / 2)}
    if answers == {True}:
        return True
    higher = _overlaps(vertices[triangles], lowers, low[1] + SUPPORT_TOLERANCE,
                       high[1] - SUPPORT_TOLERANCE)
    return False if answers == {False} and higher == [] else None


def validate(cs, q=None, sweeps=True):
    """Checks to run before launching a trial. Each returns pass, fail or unknown."""
    results = []

    def report(name, failures, unknowns=()):
        status = "fail" if failures else "unknown" if unknowns else "pass"
        results.append(Constraint(name=name, status=status,
                                  detail="; ".join(sorted(set(failures or unknowns))) or "ok"))

    exact = colliders(cs, q)
    failures, unknowns, touching = [], [], set()
    for i, a in enumerate(exact):
        for b in exact[i + 1:]:
            if a.node == b.node or not _near(*a.shape.aabb(), b.shape, SUPPORT_TOLERANCE):
                continue
            d, error = g.distance(a.shape, b.shape), a.shape.error + b.shape.error
            if d <= SUPPORT_TOLERANCE:
                touching.add((a.node, b.node))
            pair = " x ".join(sorted((a.node, b.node)))
            if not (a.solid and b.solid):
                if d - error <= 0:
                    unknowns.append(pair)
                continue
            # never tolerate as much overlap as a thin part reaches by passing through
            tolerance = min(CONTACT_TOLERANCE,
                            0.5 * (g.inradius(a.shape) + g.inradius(b.shape)))
            if a.shape.curved or b.shape.curved:
                # depth is only an upper bound here; prove it with exactly shrunk cylinders
                if d - error >= -tolerance:
                    continue
                first, second = ((a.shape, b.shape) if a.shape.disk else (b.shape, a.shape))
                if (not (a.shape.inexact or b.shape.inexact) and error == 0 and
                        g.distance(g.eroded(first, tolerance), second) < 0):
                    failures.append(pair)
                elif a.shape.inexact or b.shape.inexact or error:
                    unknowns.append(f"{pair}: depth not bounded")
            elif d + error < -tolerance:
                failures.append(pair)
            elif d - error < -tolerance:
                unknowns.append(f"{pair}: within proxy error")
    unknowns += [f"{e}: element was not converted" for e in cs.missing_elements]
    for c in exact:
        if not c.solid:
            unknowns.append(f"{c.node}: non-convex surface, containment not checked")
    report("intersecting_solids", failures, unknowns)

    by_node = {}
    for c in exact:
        by_node.setdefault(c.node, []).append(c)
    transforms = world_transforms(cs, q)

    failures, unknowns = [], []
    for joint in cs.scene.joints:
        pivot = g.sphere(apply(transforms[joint.parent], joint.pivot), 0)
        for side in (joint.parent, joint.child):
            if side not in by_node:
                unknowns.append(f"{joint.id}: {side} has no geometry")
            elif min(g.distance(pivot, c.shape) for c in by_node[side]) > HINGE_REACH:
                if cs.joint_kinds[joint.id] == "revolute":
                    failures.append(f"{joint.id} is orphaned from {side}")
    report("hinges_attached", failures, unknowns)

    failures, unknowns = [], []
    shapes = meshes(cs, q)
    held = grounded(cs, touching)
    for node in cs.scene.nodes:
        if node.id not in by_node:
            continue
        for support in node.dependencies:
            if support not in by_node:
                unknowns.append(f"{node.id}: support {support} has no geometry")
                continue
            gap = _clearance(by_node[node.id], by_node[support])
            if gap > SUPPORT_TOLERANCE:
                failures.append(f"{node.id} is {gap * 1000:.1f} mm from its support {support}")
        if node.id not in held:
            unknowns.append(f"{node.id}: nothing joins it to a floor or wall")
        if "rests" not in node.roles:
            continue
        under = {b for a, b in touching if a == node.id} | {a for a, b in touching if b == node.id}
        under |= set(node.dependencies) & by_node.keys()
        if not under:
            continue  # already reported: nothing holds it
        lowers = [shapes[n] for n in sorted(under)]
        steady = stands(shapes[node.id], lowers)
        if steady is False and not node.dependencies and not contact_points(shapes[node.id], lowers):
            steady = None  # nothing declared and only touched from the side: not ours to judge
        if steady is None:
            unknowns.append(f"{node.id}: cannot prove whether it is steady")
        elif not steady:
            # an element that was never converted might be what holds it
            (unknowns if cs.missing_elements else failures).append(
                f"{node.id} overhangs {', '.join(node.dependencies) or 'what it touches'}")
    report("supported", failures, unknowns)

    if sweeps:
        for joint in cs.scene.joints:
            try:
                status, found = sweep_joint(cs, joint.id, q=q)
            except ValueError as problem:
                report(f"sweep:{joint.id}", [], [str(problem)])
                continue
            text = [f"{m} {'hits' if c.result.status == 'hit' else 'may hit'} {c.node}"
                    f" at {joint.limits[0] + c.result.time * (joint.limits[1] - joint.limits[0]):.3f}"
                    for m, c in found]
            report(f"sweep:{joint.id}", text if status == "hit" else [],
                   text if status == "unknown" else [])

    if sweeps:
        swung = {j.child for j in cs.scene.joints}
        for node in cs.scene.nodes:
            if "openable" in node.roles and node.id not in swung:
                report(f"sweep:{node.id}", [], [f"{node.id} has no joint; its swing is unchecked"])

    report("missing_facts", [], [f"{u.node}.{u.fact}" for u in cs.unresolved])
    return tuple(results)
