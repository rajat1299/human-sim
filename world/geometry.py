"""Spatial queries: convex proxies, GJK distance, conservative swept tests and a triangle BVH."""
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .frames import apply, axis_angle, pose, rotation_log

EPS = 1e-12


@dataclass(frozen=True)
class Convex:
    """hull(points), optionally swept by a disk normal to `axis` (cylinders) and a ball.

    `radius` is the ball (capsules, spheres): distances stay exact and signed while
    the cores do not overlap. `error` bounds how far the true surface may be.
    """
    points: np.ndarray
    radius: float = 0.0
    disk: float = 0.0
    axis: np.ndarray | None = None
    error: float = 0.0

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
        axis = None if self.axis is None else matrix[:3, :3] @ self.axis
        return Convex(apply(matrix, self.points), self.radius, self.disk, axis, self.error)

    def max_radius(self, origin=(0, 0, 0), axis=None):
        """Farthest point from a point, or from an axis line through `origin`."""
        rel = self.points - np.asarray(origin, float)
        if axis is not None:
            rel = rel - np.outer(rel @ axis, axis)
        return float(np.linalg.norm(rel, axis=1).max()) + self.disk + self.radius + self.error


def box(matrix, size, **kw):
    corners = np.array([[sx, sy, sz] for sx in (-.5, .5) for sy in (-.5, .5) for sz in (-.5, .5)])
    return Convex(apply(matrix, corners * size), **kw)


def cylinder(matrix, radius, height, **kw):
    ends = np.array([[0, -height / 2, 0], [0, height / 2, 0]])
    return Convex(apply(matrix, ends), disk=radius, axis=matrix[:3, 1].copy(), **kw)


def hull(points, **kw):
    return Convex(np.array(points, float).reshape(-1, 3), **kw)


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


def distance(a, b, iterations=64):
    """Signed distance between proxies. Overlapping cores return -(a.radius + b.radius)."""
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


def deforming(frames, error=0.0, radius=0.0):
    """Skinned or deforming surface: (samples, vertices, 3) linearly interpolated in time.

    Each instant is bounded by the convex hull of its vertices, so a concave
    surface can only be reported clear or unknown by the caller's `error`.
    """
    frames = np.asarray(frames, float)
    steps = len(frames) - 1
    if steps < 1:
        raise ValueError("need at least two frames")
    speeds = np.linalg.norm(np.diff(frames, axis=0), axis=2).max(1) * steps

    def at(t):
        i = min(int(t * steps), steps - 1)
        w = t * steps - i
        return Convex(frames[i] * (1 - w) + frames[i + 1] * w, radius, error=error)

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
        floor, legal = limit(t0, t1)
        if d - error - a.bound(t0, t1) - b.bound(t0, t1) > floor:
            return None
        # a proven violation at this instant
        here = d + error <= limit(mid, mid)[0]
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
