"""Spatial queries: convex proxies, GJK distance, conservative swept tests and a triangle BVH."""
from dataclasses import dataclass, replace
from itertools import combinations

import numpy as np

from .frames import apply, axis_angle, pose, rotation_log

EPS = 1e-12


@dataclass(frozen=True)
class Convex:
    """hull(points), optionally swept by a disk normal to `axis` (cylinders) and a ball.

    `radius` is the ball (capsules, spheres). `error` bounds how far the true surface
    may be. `normals` and `edges` are the face and edge directions used to measure
    penetration. `outer` marks a proxy that only encloses the surface, so touching it
    proves nothing.
    """
    points: np.ndarray
    radius: float = 0.0
    disk: float = 0.0
    axis: np.ndarray | None = None
    error: float = 0.0
    normals: np.ndarray | None = None
    edges: np.ndarray | None = None
    outer: bool = False
    inexact: bool = False  # penetration depth is only an upper bound

    @property
    def curved(self):
        return self.disk > 0 or self.inexact

    def support(self, d):
        p = self.points[np.argmax(self.points @ d)]
        if self.disk:
            radial = d - self.axis * (d @ self.axis)
            length = np.linalg.norm(radial)
            if length > EPS:
                p = p + radial * (self.disk / length)
        return p

    def aabb(self):
        pad = self.radius + self.error
        extent = np.zeros(3)
        if self.disk:
            extent = self.disk * np.sqrt(np.clip(1 - self.axis ** 2, 0, 1))
        return self.points.min(0) - extent - pad, self.points.max(0) + extent + pad

    def moved(self, matrix):
        r = matrix[:3, :3]
        axis, normals, edges = (None if v is None else v @ r.T
                                for v in (self.axis, self.normals, self.edges))
        return Convex(apply(matrix, self.points), self.radius, self.disk, axis, self.error,
                      normals, edges, self.outer, self.inexact)

    def max_radius(self, origin=(0, 0, 0), axis=None):
        """Farthest point from a point, or from an axis line through `origin`."""
        rel = self.points - np.asarray(origin, float)
        if axis is not None:
            rel = rel - np.outer(rel @ axis, axis)
        return float(np.linalg.norm(rel, axis=1).max()) + self.disk + self.radius + self.error


def box(matrix, size, **kw):
    corners = np.array([[sx, sy, sz] for sx in (-.5, .5) for sy in (-.5, .5) for sz in (-.5, .5)])
    axes = matrix[:3, :3].T.copy()
    return Convex(apply(matrix, corners * size), normals=axes, edges=axes, **kw)


def cylinder(matrix, radius, height, **kw):
    ends = np.array([[0, -height / 2, 0], [0, height / 2, 0]])
    return Convex(apply(matrix, ends), disk=radius, axis=matrix[:3, 1].copy(), **kw)


def hull(points, **kw):
    """Without `normals`/`edges`, segments and triangles get theirs; larger point sets
    measure penetration along sampled directions, which can only overstate it."""
    p = np.array(points, float).reshape(-1, 3)
    if len(p) > 3 and "normals" not in kw:
        kw.setdefault("inexact", True)  # sampled directions: depth is only a bound
    if len(p) == 2 and "edges" not in kw:
        kw["edges"] = p[1:] - p[:1]
    if len(p) == 3 and "edges" not in kw:
        kw["edges"] = np.roll(p, -1, 0) - p
        face = np.cross(kw["edges"][0], kw["edges"][1])
        kw["normals"] = np.vstack([face, np.cross(kw["edges"], face)])
    return Convex(p, **kw)


def capsule(a, b, radius, **kw):
    return hull([a, b], radius=radius, **kw)


def sphere(center, radius, **kw):
    return hull([center], radius=radius, **kw)


def _closest_on_simplex(simplex):
    """Closest point to the origin on the hull of up to four points, and the supporting subset."""
    best, best_set, best_norm = None, None, np.inf
    for size in range(1, len(simplex) + 1):
        for subset in combinations(simplex, size):
            base = subset[0]
            if size == 1:
                point = base
            else:
                edges = np.array(subset[1:]) - base
                weights, _, rank, _ = np.linalg.lstsq(edges.T, -base, rcond=1e-10)
                if rank < size - 1 or weights.min() < -1e-10 or weights.sum() > 1 + 1e-10:
                    continue
                point = base + weights @ edges
            norm = point @ point
            if norm < best_norm - 1e-18:
                best, best_set, best_norm = point, list(subset), norm
    return best, best_set


_GENERIC = np.array([(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)
                     if (x, y, z) > (0, 0, 0)], float)


def _extent(shape, directions):
    """(min, max) of the core along each unit direction."""
    along = shape.points @ directions.T
    low, high = along.min(0), along.max(0)
    if shape.disk:
        radial = shape.disk * np.sqrt(np.clip(1 - (directions @ shape.axis) ** 2, 0, 1))
        low, high = low - radial, high + radial
    return low, high


def inradius(shape):
    """A lower bound on half the thinnest width, plus the ball radius.

    It limits how much overlap may be forgiven, so it must never overstate. A convex
    polytope is thinnest along a face normal or a cross of two edges; without both,
    only the ball radius is claimed.
    """
    if shape.disk:
        height = float(np.linalg.norm(shape.points[1] - shape.points[0]))
        return min(shape.disk, height / 2) + shape.radius
    if len(shape.points) <= 2 or shape.normals is None or shape.edges is None:
        return shape.radius
    directions = np.vstack([shape.normals,
                            np.cross(shape.edges[:, None], shape.edges[None]).reshape(-1, 3)])
    length = np.linalg.norm(directions, axis=1)
    low, high = _extent(shape, directions[length > 1e-9] / length[length > 1e-9, None])
    return float((high - low).min()) / 2 + shape.radius


def eroded(shape, amount):
    """A cylinder shrunk by `amount` on every face; other shapes are returned unchanged."""
    if not shape.disk:
        return shape
    middle = shape.points.mean(0)
    half = shape.points - middle
    length = np.linalg.norm(half[0])
    scale = max(length - amount, length / 2) / length
    return replace(shape, points=middle + half * scale,
                   disk=max(shape.disk - amount, shape.disk / 2))


def core_penetration(a, b):
    """Smallest translation that separates two overlapping cores. Exact for polytopes with
    known faces and edges; otherwise an upper bound, so never understates the overlap."""
    offset = a.points.mean(0) - b.points.mean(0)
    candidates = [_GENERIC, offset[None]]
    candidates += [s.normals for s in (a, b) if s.normals is not None]
    if a.edges is not None and b.edges is not None:
        candidates.append(np.cross(a.edges[:, None], b.edges[None]).reshape(-1, 3))
    for shape, other in ((a, b), (b, a)):
        if not shape.disk:
            continue
        side = np.cross(shape.axis, (1.0, 0, 0) if abs(shape.axis[0]) < 0.9 else (0, 1.0, 0))
        side /= np.linalg.norm(side)
        angles = np.linspace(0, np.pi, 64, endpoint=False)[:, None]
        candidates.append(np.cos(angles) * side + np.sin(angles) * np.cross(shape.axis, side))
        candidates.append(shape.axis[None])
        if other.edges is not None:
            candidates.append(np.cross(shape.axis, other.edges))
    directions = np.vstack(candidates)
    length = np.linalg.norm(directions, axis=1)
    directions = directions[length > 1e-9] / length[length > 1e-9, None]
    (a_low, a_high), (b_low, b_high) = _extent(a, directions), _extent(b, directions)
    return max(float(min((a_high - b_low).min(), (b_high - a_low).min())), 0.0)


def distance(a, b, iterations=64):
    """Signed distance between proxies: negative is how far they must move to separate."""
    v = a.points.mean(0) - b.points.mean(0)
    if v @ v < EPS:
        v = np.array([1.0, 0.0, 0.0])
    simplex = [a.support(-v) - b.support(v)]
    v = simplex[0]
    core = None
    for _ in range(iterations):
        vv = v @ v
        if vv < 1e-18:
            core = 0.0
            break
        w = a.support(-v) - b.support(v)
        if vv - v @ w <= 1e-10 * vv:
            break
        point, simplex = _closest_on_simplex(simplex + [w])
        if len(simplex) == 4 or point @ point < 1e-18:
            core = 0.0
            break
        if point @ point >= vv:  # no progress at float precision
            break
        v = point
    else:
        # not converged: report the separating-plane lower bound, never more clearance
        w = a.support(-v) - b.support(v)
        core = max(float(v @ w), 0.0) / float(np.linalg.norm(v))
    if core is None:
        core = float(np.linalg.norm(v))
    if core < 1e-9:
        core = -core_penetration(a, b)
    return core - a.radius - b.radius


@dataclass(frozen=True)
class Motion:
    """A proxy over normalised time [0, 1].

    bound(t0, t1) is the largest distance any surface point can be, during the
    interval, from where it is at the interval's midpoint.
    """
    at: object
    bound: object

    def swept_aabb(self, t0=0.0, t1=1.0):
        low, high = self.at((t0 + t1) / 2).aabb()
        pad = self.bound(t0, t1)
        return low - pad, high + pad


def static(shape):
    return Motion(lambda t: shape, lambda t0, t1: 0.0)


def rigid(local, start, end):
    """Linear translation and constant-rate rotation between two rigid poses."""
    r0, delta = start[:3, :3], start[:3, :3].T @ end[:3, :3]
    rotvec = rotation_log(delta)
    angle = float(np.linalg.norm(rotvec))
    shift = end[:3, 3] - start[:3, 3]

    def at(t):
        r = r0 if angle == 0 else r0 @ axis_angle(rotvec, angle * t)
        return local.moved(pose(start[:3, 3] + shift * t, r))

    speed = float(np.linalg.norm(shift)) + angle * local.max_radius()
    return Motion(at, lambda t0, t1: speed * (t1 - t0) / 2)


def hinge(shape, pivot, axis, q0, q1):
    """A world-space proxy (at angle 0) rotating about a fixed line."""
    pivot, axis = np.asarray(pivot, float), np.asarray(axis, float)

    def at(t):
        r = axis_angle(axis, q0 + (q1 - q0) * t)
        return shape.moved(pose(pivot - r @ pivot, r))

    speed = abs(q1 - q0) * shape.max_radius(pivot, axis)
    return Motion(at, lambda t0, t1: speed * (t1 - t0) / 2)


def slide(shape, axis, q0, q1):
    axis = np.asarray(axis, float)
    speed = abs(q1 - q0) * float(np.linalg.norm(axis))
    return Motion(lambda t: shape.moved(pose(axis * (q0 + (q1 - q0) * t))),
                  lambda t0, t1: speed * (t1 - t0) / 2)


def deforming(frames, error=0.0, radius=0.0, convex=False):
    """Skinned or deforming surface: (samples, vertices, 3) linearly interpolated in time.

    Each instant is enclosed by the convex hull of its vertices. Unless the caller
    states the surface is `convex`, contact with that hull is reported as unknown.
    """
    frames = np.asarray(frames, float)
    steps = len(frames) - 1
    if steps < 1:
        raise ValueError("need at least two frames")
    speeds = np.linalg.norm(np.diff(frames, axis=0), axis=2).max(1) * steps

    def at(t):
        i = min(int(t * steps), steps - 1)
        w = t * steps - i
        points = frames[i] * (1 - w) + frames[i + 1] * w
        return Convex(points, radius, error=error, outer=not convex, inexact=len(points) > 3)

    def bound(t0, t1):
        first = min(int(t0 * steps), steps - 1)
        last = max(first + 1, int(np.ceil(t1 * steps)))
        return float(speeds[first:last].max()) * (t1 - t0) / 2

    return Motion(at, bound)


@dataclass(frozen=True)
class Window:
    """Legal contact between t0 and t1, down to `penetration` metres of overlap."""
    t0: float
    t1: float
    penetration: float = 0.0


@dataclass(frozen=True)
class Sweep:
    status: str  # "clear" | "hit" | "unknown"
    time: float | None = None
    clearance: float | None = None
    reason: str = ""


def sweep(a, b, margin=0.0, windows=(), resolution=1 / 4096, budget=4000):
    """Conservative continuous test: clearance must stay above `margin` for all t.

    Adaptive subdivision: an interval is clear only when the midpoint clearance
    exceeds the margin by more than both motion bounds and proxy errors.
    Allowed overlap is capped below the depth a proxy reaches on its way through the
    other, so no allowance can turn a pass-through into "clear".
    Returns the earliest violation it can prove; "unknown" when it cannot decide.
    """
    spent = 0
    first_unknown = None

    def limit(t0, t1):
        # inside a legal window the contact may overlap by `penetration`
        for w in windows:
            if w.t0 <= t0 and t1 <= w.t1:
                return -w.penetration - 1e-9, True
        return margin, False

    def visit(t0, t1):
        nonlocal spent, first_unknown
        if spent >= budget:
            first_unknown = first_unknown or Sweep("unknown", t0, None, "budget_exhausted")
            return None
        spent += 1
        mid = (t0 + t1) / 2
        shape_a, shape_b = a.at(mid), b.at(mid)
        d = distance(shape_a, shape_b)
        error = shape_a.error + shape_b.error
        allowed, legal = limit(t0, t1)
        floor = allowed
        if floor < 0:  # recomputed each time: a deforming proxy changes width
            floor = max(floor, -0.5 * (inradius(shape_a) + inradius(shape_b)))
        if d - error - a.bound(t0, t1) - b.bound(t0, t1) > floor:
            return None
        # a proven violation at this instant: needs a real surface and an exact depth
        here = d + error <= limit(mid, mid)[0] and not (shape_a.outer or shape_b.outer)
        if d < 0 and limit(mid, mid)[0] < 0 and (shape_a.curved or shape_b.curved):
            here = False
        if t1 - t0 <= resolution:
            if here:
                return Sweep("hit", mid, d, "violation")
            # A legal touch can never clear the strict bound; accept it at resolution.
            if legal and error == 0 and d >= floor:
                return None
            first_unknown = first_unknown or Sweep("unknown", mid, d, "separation_not_bounded")
            return None
        left = visit(t0, mid)
        if left:
            return left
        if here:
            return Sweep("hit", mid, d, "violation")
        return visit(mid, t1)

    hit = visit(0.0, 1.0)
    return hit or first_unknown or Sweep("clear")


class BVH:
    """Static axis-aligned hierarchy over triangles (n, 3, 3)."""
    LEAF = 8

    def __init__(self, triangles):
        self.triangles = np.asarray(triangles, float).reshape(-1, 3, 3)
        self.low = self.triangles.min(1)
        self.high = self.triangles.max(1)
        centers = (self.low + self.high) / 2
        self.root = self._build(np.arange(len(self.triangles)), centers) if len(centers) else None

    def _build(self, index, centers):
        low, high = self.low[index].min(0), self.high[index].max(0)
        if len(index) <= self.LEAF:
            return low, high, index, None, None
        axis = np.argmax(np.ptp(centers[index], axis=0))
        order = index[np.argsort(centers[index, axis], kind="stable")]
        half = len(order) // 2
        return low, high, None, self._build(order[:half], centers), self._build(order[half:], centers)

    def query(self, low, high):
        """Indices of triangles whose box overlaps [low, high]."""
        out, stack = [], [self.root] if self.root else []
        while stack:
            n_low, n_high, index, left, right = stack.pop()
            if (n_low > high).any() or (n_high < low).any():
                continue
            if index is None:
                stack += [left, right]
            else:
                keep = ~((self.low[index] > high).any(1) | (self.high[index] < low).any(1))
                out.extend(int(i) for i in index[keep])
        return sorted(out)

    def raycast(self, origin, direction, t_max=np.inf):
        """First (t, triangle index) with 0 < t < t_max along origin + t * direction."""
        origin, direction = np.asarray(origin, float), np.asarray(direction, float)
        inverse = 1 / np.where(direction == 0, 1e-300, direction)
        best = None
        stack = [self.root] if self.root else []
        while stack:
            low, high, index, left, right = stack.pop()
            near, far = (low - origin) * inverse, (high - origin) * inverse
            enter, leave = np.minimum(near, far).max(), np.maximum(near, far).min()
            if leave < max(enter, 0) or enter > t_max:
                continue
            if index is None:
                stack += [left, right]
                continue
            t = _ray_triangles(origin, direction, self.triangles[index])
            t = np.where((t > 1e-9) & (t < t_max), t, np.inf)
            i = int(np.argmin(t))
            if t[i] < np.inf:
                best, t_max = (float(t[i]), int(index[i])), float(t[i])
        return best


def _ray_triangles(origin, direction, triangles):
    """Moller-Trumbore. Parallel rays miss."""
    a = triangles[:, 0]
    e1, e2 = triangles[:, 1] - a, triangles[:, 2] - a
    p = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, p)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = np.where(np.abs(det) > 1e-14, 1 / det, np.nan)
        s = origin - a
        u = np.einsum("ij,ij->i", s, p) * inv
        q = np.cross(s, e1)
        v = (q @ direction) * inv
        t = np.einsum("ij,ij->i", e2, q) * inv
    inside = (u >= -1e-12) & (v >= -1e-12) & (u + v <= 1 + 1e-12)
    return np.where(inside, t, np.inf)


def is_closed(triangles):
    """Every edge shared by exactly two triangles with opposite direction."""
    edges = {}
    for a, b, c in triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            edges[u, v] = edges.get((u, v), 0) + 1
    return all(n == 1 and edges.get((v, u)) == 1 for (u, v), n in edges.items())


def is_convex(vertices, triangles):
    """Closed, outward-wound and no vertex in front of any face."""
    if not is_closed(triangles):
        return False
    v = np.asarray(vertices, float)
    tri = v[np.asarray(triangles)]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    keep = lengths > 1e-14
    normals = normals[keep] / lengths[keep, None]
    offsets = np.einsum("ij,ij->i", normals, tri[keep, 0])
    return bool((v @ normals.T - offsets <= 1e-7).all())
