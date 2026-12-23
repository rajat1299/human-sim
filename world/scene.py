"""Poses, meshes, spatial queries and pre-trial validity checks over a CompiledScene."""
from dataclasses import dataclass

import numpy as np

from . import geometry as g
from .frames import apply, axis_angle, from_transform, mat, pose
from .records import Constraint

CONTACT_TOLERANCE = 0.001  # touching faces closer than this are not intersections
SUPPORT_TOLERANCE = 0.002
HINGE_REACH = 0.03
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
    solid: bool = True  # False: one triangle of a non-convex surface


def _shrink(points, amount):
    rel = points - points.mean(0)
    length = np.linalg.norm(rel, axis=1, keepdims=True)
    return points - rel / np.maximum(length, 1e-12) * np.minimum(amount, length)


def _convexes(shape, world, shrink):
    matrix = world @ mat(shape.transform)
    if shape.kind == "box":
        size = [max(s - 2 * shrink, s / 2) for s in shape.size]
        return [g.box(matrix, size, error=shape.error)], True
    if shape.kind == "cylinder":
        return [g.cylinder(matrix, max(shape.radius - shrink, shape.radius / 2),
                           max(shape.height - 2 * shrink, shape.height / 2),
                           error=shape.error)], True
    v = apply(world, tessellate(shape)[0])
    if g.is_convex(np.array(shape.vertices), shape.triangles):
        return [g.hull(_shrink(v, shrink), error=shape.error)], True
    return [g.hull(v[list(tri)], error=shape.error) for tri in shape.triangles], False


def colliders(cs, q=None, shrink=0.0, nodes=None):
    transforms = world_transforms(cs, q)
    out = []
    for node in cs.scene.nodes:
        if nodes is not None and node.id not in nodes:
            continue
        for name in node.collision:
            shapes, solid = _convexes(cs.assets[name], transforms[node.id], shrink)
            out += [Collider(node.id, name, shape, solid) for shape in shapes]
    return out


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
    """Node id of the first surface between eye and target, or None when the point is visible."""
    owners, triangles = [], []
    for node_id, (v, t) in meshes(cs, q).items():
        if node_id not in ignore:
            triangles.append(v[t])
            owners += [node_id] * len(t)
    if not owners:
        return None
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    hit = g.BVH(np.vstack(triangles)).raycast(eye, target - eye, 1 - 1e-6)
    return owners[hit[1]] if hit else None


def _inside_mesh(vertices, triangles, point):
    """Ray parity on a closed surface; a skew direction avoids edges and vertices."""
    tri = vertices[triangles]
    direction = np.array([0.5377, 0.6721, 0.5087])
    t = g._ray_triangles(point, direction, tri)
    return int(((t > 1e-9) & np.isfinite(t)).sum()) % 2 == 1


def nearest(cs, shape, q=None, ignore=()):
    """(signed clearance, node id) of the closest collision surface to a proxy."""
    best = (np.inf, None)
    enclosing = {}
    for c in colliders(cs, q):
        if c.node in ignore:
            continue
        d = g.distance(shape, c.shape)
        if d < best[0]:
            best = (d, c.node)
        if not c.solid:
            enclosing[c.node] = True
    # a proxy entirely inside a closed non-convex solid touches none of its triangles
    for node_id, (v, t) in meshes(cs, q).items():
        if node_id in enclosing and g.is_closed(t) and _inside_mesh(v, t, shape.points.mean(0)):
            best = min(best, (-shape.radius, node_id))
    return best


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


# ponytail: narrow phase visits every collider after an AABB reject; put imported
# triangle soups behind BVH.query when a scene has thousands of them
def sweep_link(cs, link, motion, mode="move", allowances=(), q=None, margin=0.0, ignore=(),
               shrink=0.0):
    """Sweep a moving proxy through the scene held at `q`.

    Returns (status, contacts): contacts are every surface the proxy hits
    illegally or cannot be proven clear of, earliest first.
    """
    low, high = motion.swept_aabb()
    low, high = low - max(margin, 0), high + max(margin, 0)
    contacts = []
    for c in colliders(cs, q, shrink):
        if c.node in ignore:
            continue
        c_low, c_high = c.shape.aabb()
        if (c_low > high).any() or (c_high < low).any():
            continue
        windows = [g.Window(a.t0, a.t1, a.penetration) for a in allowances
                   if a.link == link and a.node == c.node and a.mode == mode
                   and a.asset in (None, c.asset)]
        result = g.sweep(motion, g.static(c.shape), margin, windows)
        if result.status != "clear":
            contacts.append(Contact(c.node, c.asset, result))
    contacts.sort(key=lambda x: (x.result.status != "hit", x.result.time))
    status = contacts[0].result.status if contacts else "clear"
    return status, tuple(contacts)


def subtree(cs, node_id):
    out = {node_id}
    while True:
        more = {n.id for n in cs.scene.nodes if n.parent in out} - out
        if not more:
            return out
        out |= more


def sweep_joint(cs, joint_id, q0=None, q1=None, q=None, margin=0.0):
    """Continuously move a joint through [q0, q1] against everything it does not carry."""
    joint = cs.joint(joint_id)
    q0 = joint.limits[0] if q0 is None else q0
    q1 = joint.limits[1] if q1 is None else q1
    for value in (q0, q1):
        if not joint.limits[0] - 1e-9 <= value <= joint.limits[1] + 1e-9:
            raise ValueError("sweep leaves the joint limits")
    moving = subtree(cs, joint.child)
    base = {**(q or {}), joint_id: 0.0} if joint.limits[0] <= 0 <= joint.limits[1] else None
    if base is None:
        raise ValueError("joint limits must include the rest value 0")
    parent = world_transforms(cs, base)[joint.parent]
    pivot = apply(parent, joint.pivot)
    axis = parent[:3, :3] @ joint.axis
    status, found = "clear", []
    for c in colliders(cs, base, CONTACT_TOLERANCE, moving):
        if cs.joint_kinds[joint_id] == "revolute":
            motion = g.hinge(c.shape, pivot, axis, q0, q1)
        else:
            motion = g.slide(c.shape, axis, q0, q1)
        result, contacts = sweep_link(cs, c.node, motion, q=base, ignore=moving, margin=margin,
                                      shrink=CONTACT_TOLERANCE)
        found += [(c.node, contact) for contact in contacts]
        if result == "hit" or status == "clear":
            status = result
    return status, tuple(found)


def _clearance(a, b):
    return min(g.distance(x.shape, y.shape) for x in a for y in b)


def _overlapping(a, b):
    (al, ah), (bl, bh) = a.aabb(), b.aabb()
    return not ((al > bh).any() or (ah < bl).any())


def validate(cs, q=None, sweeps=True):
    """Checks to run before launching a trial. Each returns pass, fail or unknown."""
    results = []

    def report(name, failures, unknowns=()):
        status = "fail" if failures else "unknown" if unknowns else "pass"
        results.append(Constraint(name=name, status=status,
                                  detail="; ".join(sorted(set(failures or unknowns))) or "ok"))

    shrunk = colliders(cs, q, CONTACT_TOLERANCE)
    failures, unknowns = [], []
    for i, a in enumerate(shrunk):
        for b in shrunk[i + 1:]:
            if a.node == b.node or not _overlapping(a.shape, b.shape):
                continue
            if g.distance(a.shape, b.shape) <= 0:
                pair = " x ".join(sorted((a.node, b.node)))
                (failures if a.solid and b.solid else unknowns).append(pair)
    unknowns += [f"{e}: element was not converted" for e in cs.missing_elements]
    for c in shrunk:
        if not c.solid:
            unknowns.append(f"{c.node}: non-convex surface, containment not checked")
    report("intersecting_solids", failures, unknowns)

    exact = colliders(cs, q)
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
    for node in cs.scene.nodes:
        for support in node.dependencies:
            if node.id not in by_node or support not in by_node:
                if node.id in by_node:
                    unknowns.append(f"{node.id}: support {support} has no geometry")
                continue
            gap = _clearance(by_node[node.id], by_node[support])
            if gap > SUPPORT_TOLERANCE:
                failures.append(f"{node.id} is {gap * 1000:.1f} mm from its support {support}")
            elif "rests" in node.roles:
                v = np.vstack([c.shape.points for c in by_node[node.id]])
                center = (v.min(0) + v.max(0)) / 2
                if not any((c.shape.aabb()[0][[0, 2]] <= center[[0, 2]]).all()
                           and (center[[0, 2]] <= c.shape.aabb()[1][[0, 2]]).all()
                           for c in by_node[support]):
                    failures.append(f"{node.id} overhangs {support}")
    report("supported", failures, unknowns)

    if sweeps:
        for joint in cs.scene.joints:
            status, found = sweep_joint(cs, joint.id, q=q)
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
