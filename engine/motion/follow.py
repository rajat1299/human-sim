"""Find a way for the reduced body to keep its hand exactly on a path.

A hand pose is a few numbers: turn about the vertical (phi), a slight tip (pitch), how far up
the object the grip is (h). With the root, the lean and the elbow's swivel the arm follows in
closed form, so the grip holds by construction and only those free numbers are searched. Many
postures are carried along the path together, each proposing small changes to itself.

The collision tests here are batched and conservative stand-ins for `Scene.hits`, which still
has the last word on the motion that comes out.
"""
from dataclasses import dataclass, replace
from math import ceil, pi

import numpy as np

from engine.humans import reduced

N_ROOT = 3  # x, z, yaw
INDEX = {name: N_ROOT + i for i, name in enumerate((*reduced.JOINT_NAMES, *reduced.GRIPS))}
SIZE = N_ROOT + len(reduced.JOINT_NAMES) + len(reduced.GRIPS)
ARM = ("flex", "abd", "rot", "elbow", "pron", "wflex", "wdev")
HAND_PARTS = ("palm", "thumb", "finger")
MARGIN = 0.004  # planner clearance, so the continuous check has room to bound motion
NEAR = 0.001  # fingers and palm against the door they reach behind the handle of
SELF_MARGIN = 0.002
UP = np.array((0.0, 1.0, 0.0))

# the columns of a posture row
PHI, PITCH, H, X, Z, YAW, LEAN, SWIVEL, BRANCH = range(9)
SIGMA = np.array((0.04, 0, 0, 0.02, 0.02, 0.04, 0.02, 0.06, 0))  # one step's proposals
SPREAD = np.array((0.08, 0.03, 0.008, 0.03, 0.03, 0.08, 0.04, 0.15, 0))  # about a near miss
TIP = 0.15  # most the fingers point up or down: the verifier allows 0.17 along the object
FREE = [PHI, X, Z, YAW, LEAN, SWIVEL]  # what varies along a path, and is smoothed
SAMPLES = 60000  # postures tried at the grip
ENOUGH, ROUNDS = 100, 30  # clear ones wanted there, and rounds spent on near misses
KEEP = 300  # carried from one layer to the next
PROPOSALS = 1800  # tried at each layer
JOINT_STEP = 0.25  # most a joint may change between layers
DENSE_RAD, DENSE_M = 0.06, 0.02  # between samples of the finished motion


@dataclass(frozen=True)
class Layer:
    """One place on the path: where the object is and how the hand stands to it."""
    angle: float  # of the door, or 0 when nothing swings
    aperture: float
    back: float = 0.0  # from the grip point, against the way the fingers point
    lift: float = 0.0
    # `back` is level and straight out of the face instead: what is carried must neither
    # dip nor slant, or it is not clear of what held it
    level: bool = False
    held: bool = False  # the object is in the hand

    def moves(self, other):
        """Is the grip somewhere else at `other`? If not, only the aperture changes."""
        return (self.angle, self.back, self.lift) != (other.angle, other.back, other.lift)


def _turn(axis, angle):
    """(N, 3, 3) rotations about one unit axis."""
    x, y, z = axis
    k = np.array(((0, -z, y), (z, 0, -x), (-y, x, 0)))
    return np.eye(3) + np.sin(angle)[:, None, None] * k + (1 - np.cos(angle))[:, None, None] * (k @ k)


def fk(body, q):
    """Joint name -> (rotations, positions) for rows of `q`."""
    zero = np.zeros(len(q))
    out = {"root": (_turn((0, 1, 0), q[:, 2]), np.stack((q[:, 0], zero, q[:, 1]), 1))}
    for i, (name, parent, offset, axis, _) in enumerate(body.joints):
        r, p = out[parent]
        out[name] = (r @ _turn(axis, q[:, N_ROOT + i]), p + r @ np.asarray(offset, float))
    return out


def ik(body, hand, grip, rotation, x, z, yaw, lean, swivel, branch):
    """Arm angles (N, 7) that put the grip centre at `grip` with the hand turned as `rotation`."""
    side = 1.0 if hand == "r" else -1.0
    joints = {j[0]: j for j in body.joints}
    zero = np.zeros(len(x))
    root = _turn((0, 1, 0), yaw)
    trunk = root @ _turn((-1, 0, 0), lean)
    shoulder = np.stack((x, zero, z), 1) + root @ np.asarray(joints["lean"][2], float) \
        + trunk @ np.asarray(joints[f"{hand}_flex"][2], float)
    wrist = grip + body.grip * rotation[:, :, 1]
    v = np.einsum("nij,ni->nj", trunk, wrist - shoulder)  # in the trunk's frame
    far = np.maximum(np.linalg.norm(v, axis=1), 1e-9)
    u, f = body.upper, body.forearm
    cos_elbow = (far ** 2 - u * u - f * f) / (2 * u * f)
    ok = np.abs(cos_elbow) <= 1
    elbow = np.arccos(np.clip(cos_elbow, -1, 1))
    # the wrist in the upper arm's frame, and the side of that line the elbow is on
    a = np.stack((zero, -u - f * np.cos(elbow), -f * np.sin(elbow)), 1) / far[:, None]
    k = np.stack((zero, a[:, 2], -a[:, 1]), 1)
    along = v / far[:, None]
    n = -UP + along * along[:, 1:2]
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-9)[:, None]
    m = n * np.cos(swivel)[:, None] - side * np.cross(along, n) * np.sin(swivel)[:, None]
    s = along[:, :, None] * a[:, None] + m[:, :, None] * k[:, None] \
        + np.cross(along, m)[:, :, None] * np.cross(a, k)[:, None]
    # s = Rx(flex) Rz(side abd) Ry(side rot), in one of its two readings
    sign = np.where(branch > 0.5, -1.0, 1.0)
    tilt = np.arcsin(np.clip(-s[:, 0, 1], -1, 1))
    tilt = np.where(branch > 0.5, pi - tilt, tilt)
    flex = np.arctan2(sign * s[:, 2, 1], sign * s[:, 1, 1])
    abd = (side * tilt + pi) % (2 * pi) - pi
    rot = side * np.arctan2(sign * s[:, 0, 2], sign * s[:, 0, 0])
    # what is left for the wrist: Ry(side pron) Rx(wflex) Rz(side wdev)
    rest = (s @ _turn((1, 0, 0), elbow)).transpose(0, 2, 1) @ trunk.transpose(0, 2, 1) @ rotation
    wflex = np.arcsin(np.clip(-rest[:, 1, 2], -1, 1))
    wdev = side * np.arctan2(rest[:, 1, 0], rest[:, 1, 1])
    pron = side * np.arctan2(rest[:, 0, 2], rest[:, 2, 2])
    arm = np.stack((flex, abd, rot, elbow, pron, wflex, wdev), 1)
    low, high = np.array([joints[f"{hand}_{name}"][4] for name in ARM]).T
    return arm, ok & ((arm >= low) & (arm <= high)).all(1)


def _seg_box(a, b, half):
    """Distance from each segment to its box, both given in the box's frame. Exact: the slope of
    the squared distance along the segment is piecewise linear, with kinks at the faces."""
    d = b - a
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.concatenate((np.zeros((len(a), 1)), np.ones((len(a), 1)),
                            (half - a) / d, (-half - a) / d), 1)
    t = np.sort(np.clip(np.nan_to_num(t, posinf=1.0, neginf=0.0), 0, 1), 1)
    p = a[:, None] + t[:, :, None] * d[:, None]
    slope = ((p - np.clip(p, -half[:, None], half[:, None])) * d[:, None]).sum(2)
    k = np.clip((slope < 0).sum(1) - 1, 0, t.shape[1] - 2)[:, None]
    t0, t1 = np.take_along_axis(t, k, 1)[:, 0], np.take_along_axis(t, k + 1, 1)[:, 0]
    g0, g1 = np.take_along_axis(slope, k, 1)[:, 0], np.take_along_axis(slope, k + 1, 1)[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = np.where(g1 > g0, t0 - g0 * (t1 - t0) / (g1 - g0), t0)
    p = a + np.clip(u, t0, t1)[:, None] * d
    return np.linalg.norm(p - np.clip(p, -half, half), axis=1)


def _seg_cylinder(a, b, centre, axis, radius, half):
    """Distance from each segment to its solid cylinder, by golden section: it is convex."""
    a, d = a - centre, b - a

    def at(t):
        p = a + t[:, None] * d
        y = (p * axis).sum(1)
        out = np.linalg.norm(p - y[:, None] * axis, axis=1) - radius
        return np.hypot(np.maximum(out, 0), np.maximum(np.abs(y) - half, 0))

    ratio = (5 ** 0.5 - 1) / 2
    low, high = np.zeros(len(a)), np.ones(len(a))
    left, right = high - ratio, low + ratio
    f_left, f_right = at(left), at(right)
    for _ in range(16):
        keep = f_left <= f_right  # the least is left of `right`
        low, high = np.where(keep, low, left), np.where(keep, right, high)
        new = np.where(keep, high - ratio * (high - low), low + ratio * (high - low))
        f_new = at(new)
        left, right = np.where(keep, new, right), np.where(keep, left, new)
        f_left, f_right = np.where(keep, f_new, f_right), np.where(keep, f_left, f_new)
    return np.minimum(f_left, f_right)


def _seg_seg(p1, q1, p2, q2):
    """Distance between segments, any of which may be a point."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, b = (d1 * d1).sum(-1), (d2 * d2).sum(-1), (d1 * d2).sum(-1)
    c, f = (d1 * r).sum(-1), (d2 * r).sum(-1)
    over = lambda x: np.where(x > 1e-12, 1 / np.maximum(x, 1e-12), 0.0)
    s = np.clip((b * f - c * e) * over(a * e - b * b), 0, 1)
    t = (b * s + f) * over(e)
    s = np.where((t < 0) | (e <= 1e-12), np.clip(-c * over(a), 0, 1),
                 np.where(t > 1, np.clip((b - c) * over(a), 0, 1), s))
    t = np.clip(t, 0, 1)
    return np.linalg.norm(r + s[..., None] * d1 - t[..., None] * d2, axis=-1)


class Room:
    """Scene colliders as boxes and cylinders. Any other shape is the box around it."""

    def __init__(self, colliders):
        boxes, round_ones, upright = [], [], []
        for c in colliders:
            shape = c.shape
            pad = shape.radius + shape.error
            centre = shape.points.mean(0)
            low, high = shape.aabb()
            around = ((low + high) / 2, np.eye(3), (high - low) / 2, 0.0, c.node)
            if shape.disk:
                half = np.linalg.norm(shape.points[1] - shape.points[0]) / 2
                round_ones.append((centre, shape.axis, shape.disk, half, pad, c.node))
                upright.append(around)
                continue
            if shape.normals is not None and len(shape.points) == 8:
                axes = shape.normals[:3]
                half = np.abs((shape.points - centre) @ axes.T).max(0)
                boxes.append((centre, axes, half, pad, c.node))
                v = int(np.argmax(np.abs(axes[:, 1])))
                if abs(axes[v, 1]) > 0.999:  # second axis vertical, for upright cylinders
                    order = [(v + 2) % 3, v, (v + 1) % 3]
                    upright.append((centre, axes[order], half[order], pad, c.node))
                    continue
                upright.append(around)
            else:
                boxes.append(around)
                upright.append(around)
        stack = lambda rows, i, shape: np.array([r[i] for r in rows], float).reshape(-1, *shape)
        self.box = [stack(boxes, i, s) for i, s in enumerate(((3,), (3, 3), (3,), ()))]
        self.cylinder = [stack(round_ones, i, s) for i, s in enumerate(((3,), (3,), (), (), ()))]
        self.upright = [stack(upright, i, s) for i, s in enumerate(((3,), (3, 3), (3,), ()))]
        self.nodes = [b[-1] for b in boxes], [r[-1] for r in round_ones], [u[-1] for u in upright]
        reach = np.abs(self.box[1]).transpose(0, 2, 1) @ self.box[2][:, :, None]
        self.box_low = self.box[0] - reach[:, :, 0] - self.box[3][:, None]
        self.box_high = self.box[0] + reach[:, :, 0] + self.box[3][:, None]
        centre, axis, radius, half, pad = self.cylinder
        reach = half[:, None] * np.abs(axis) + radius[:, None] * np.sqrt(np.clip(1 - axis ** 2, 0, 1))
        self.round_low = centre - reach - pad[:, None]
        self.round_high = centre + reach + pad[:, None]


def clearance(body, q, room, need=lambda link, node: MARGIN, held=None, hand=None, reach=0.0):
    """For rows of `q` with the same apertures: the least (distance - needed) over every pair,
    negative where one is too close, and at most `reach`.

    `need(link, node)` is the distance that pair must keep, None where it may touch. `held` is
    (centres, radius, half height) of an upright cylinder around what `hand` carries, which
    that hand's forearm need only keep `NEAR`.
    """
    shapes = body.shapes({name: q[0, INDEX[name]] for name in reduced.GRIPS})
    at = fk(body, q)
    links = [s[0] for s in shapes]
    a, b = (np.stack([at[f][1] + at[f][0] @ np.array(end, float)
                      for _, f, *ends, _ in shapes for end in (ends[i],)], 1) for i in (0, 1))
    radius = np.array([s[4] for s in shapes])
    out = np.full(len(q), float(reach))
    low = np.minimum(a, b) - radius[None, :, None]
    high = np.maximum(a, b) + radius[None, :, None]

    every_low, every_high = low.min(0), high.max(0)  # of each link over all rows

    def pairs(nodes, obstacle_low, obstacle_high):
        table = np.array([[-1.0 if (d := need(link, node)) is None else d for node in nodes]
                          for link in links]).reshape(len(links), len(nodes))
        pad = (np.maximum(table, 0) + reach)[:, :, None]
        # obstacles no row comes near are dropped before the rows are looked at one by one
        some = (table >= 0) & ((every_low[:, None] - pad <= obstacle_high)
                               & (every_high[:, None] + pad >= obstacle_low)).all(2)
        near_c, near_o = np.nonzero(some)
        pad = pad[near_c, near_o]
        n, k = np.nonzero(((low[:, near_c] - pad <= obstacle_high[near_o])
                           & (high[:, near_c] + pad >= obstacle_low[near_o])).all(2))
        return n, near_c[k], near_o[k], table[near_c[k], near_o[k]]

    n, c, o, d = pairs(room.nodes[0], room.box_low, room.box_high)
    if len(n):
        centre, axes, half, pad = (v[o] for v in room.box)
        local = lambda p: np.einsum("mij,mj->mi", axes, p - centre)
        dist = _seg_box(local(a[n, c]), local(b[n, c]), half)
        np.minimum.at(out, n, dist - radius[c] - pad - d)
    n, c, o, d = pairs(room.nodes[1], room.round_low, room.round_high)
    if len(n):
        centre, axis, round_radius, half, pad = (v[o] for v in room.cylinder)
        dist = _seg_cylinder(a[n, c], b[n, c], centre, axis, round_radius, half)
        np.minimum.at(out, n, dist - radius[c] - pad - d)

    index = {link: i for i, link in enumerate(links)}
    first, second = np.array([(index[x], index[y]) for x, y in body.self_pairs()]).T
    middle, long = (a + b) / 2, np.linalg.norm(b - a, axis=2) / 2
    apart = radius[first] + radius[second] + SELF_MARGIN
    n, k = np.nonzero(((middle[:, first] - middle[:, second]) ** 2).sum(2)
                      < (long[:, first] + long[:, second] + apart + reach) ** 2)
    i, j = first[k], second[k]
    np.minimum.at(out, n, _seg_seg(a[n, i], b[n, i], a[n, j], b[n, j]) - apart[k])

    if held is None:
        return out
    centres, held_radius, held_half = held
    centre, axes, half, pad = room.upright
    table = np.array([-1.0 if (d := need("held", node)) is None else d for node in room.nodes[2]])
    local = np.einsum("oij,noj->noi", axes, centres[:, None] - centre[None])
    side = np.abs(local[:, :, [0, 2]]) - half[None, :, [0, 2]]
    flat = np.linalg.norm(np.maximum(side, 0), axis=2) + np.minimum(side.max(2), 0) - held_radius
    tall = np.abs(local[:, :, 1]) - half[None, :, 1] - held_half
    dist = np.where((flat > 0) | (tall > 0), np.hypot(np.maximum(flat, 0), np.maximum(tall, 0)),
                    np.maximum(flat, tall))
    out = np.minimum(out, np.where(table >= 0, dist - pad - table, reach).min(1, initial=reach))
    others = [i for i, link in enumerate(links)
              if link not in {f"{hand}_{part}" for part in HAND_PARTS}]
    extent = np.array((held_radius, held_half, held_radius)) + SELF_MARGIN + reach
    keep = np.array([NEAR if link == f"{hand}_fore" else SELF_MARGIN for link in links])
    n, c = np.nonzero(((low[:, others] <= centres[:, None] + extent)
                       & (high[:, others] >= centres[:, None] - extent)).all(2))
    if len(n):
        i = np.array(others)[c]
        dist = _seg_cylinder(a[n, i], b[n, i], centres[n], np.broadcast_to(UP, (len(n), 3)),
                             held_radius, held_half)
        np.minimum.at(out, n, dist - radius[i] - keep[i])
    return out


def spread(rng, ancestor, count):
    """Up to `count` indices, one from every ancestor before a second from any."""
    order = rng.permutation(len(ancestor))
    by = np.argsort(ancestor[order], kind="stable")
    sorted_ = ancestor[order][by]
    start = np.where(np.r_[True, sorted_[1:] != sorted_[:-1]], np.arange(len(by)), 0)
    rank = np.empty(len(by), int)
    rank[by] = np.arange(len(by)) - np.maximum.accumulate(start)
    return order[np.argsort(rank, kind="stable")[:count]]


class Reach:
    """One hand, one object: the postures that keep the hand on a path of layers.

    `where(angle)` is (grip point, heading into the face) with the door there and `parts(angle)`
    the scene's colliders. `need(layer, link, node)` is as in `clearance`. `held` is (radius,
    half height, centre above the grip point) of the cylinder around what is carried. The object
    is `set_back` from the grip centre towards the fingertips, the same all along.
    """

    def __init__(self, body, hand, q, rng, where, parts, need, held=None, fixed=False,
                 set_back=0.0):
        self.set_back = set_back
        self.body, self.hand, self.q, self.rng = body, hand, q, rng
        self.where, self.parts, self.need, self.held, self.fixed = where, parts, need, held, fixed
        self.rooms = {}

    def room(self, layer):
        key = round(layer.angle, 6), layer.held
        if key not in self.rooms:  # the angle itself: rounded, it could pass the joint's limit
            self.rooms[key] = Room(self.parts(layer.angle, layer.held))
        return self.rooms[key]

    def hands(self, rows, layer):
        """Grip points and hand rotations of posture rows at a layer."""
        point, heading = self.where(layer.angle)
        turn = heading + rows[:, PHI]
        zero = np.zeros(len(rows))
        ahead = np.stack((-np.sin(turn), zero, -np.cos(turn)), 1)
        down = ahead * np.cos(rows[:, PITCH])[:, None] + UP * np.sin(rows[:, PITCH])[:, None]
        # the jaw stays level, and the two pads are alike: either may be on either side
        jaw = np.stack((np.cos(turn), zero, -np.sin(turn)), 1) \
            * np.where(rows[:, BRANCH] >= 2, -1.0, 1.0)[:, None]
        away = np.array((np.sin(heading), 0.0, np.cos(heading))) if layer.level else -down
        grip = point + UP * (rows[:, H] + layer.lift)[:, None] + layer.back * away \
            - self.set_back * down
        return grip, np.stack((jaw, -down, np.cross(jaw, -down)), 2)

    def postures(self, rows, layer):
        """Full postures (N, SIZE) and which of them are inside the joint limits."""
        grip, rotation = self.hands(rows, layer)
        arm, ok = ik(self.body, self.hand, grip, rotation, rows[:, X], rows[:, Z], rows[:, YAW],
                     rows[:, LEAN], rows[:, SWIVEL], rows[:, BRANCH] % 2)
        q = np.tile(self.q, (len(rows), 1))
        q[:, 0], q[:, 1], q[:, 2], q[:, INDEX["lean"]] = rows[:, [X, Z, YAW, LEAN]].T
        q[:, [INDEX[f"{self.hand}_{n}"] for n in ARM]] = arm
        q[:, INDEX[f"{self.hand}_grip"]] = layer.aperture
        low, high = self.body.joints[0][4]
        return q, ok & (rows[:, LEAN] >= low) & (rows[:, LEAN] <= high)

    def clearance(self, q, rows, layer):
        """`clearance` of postures at a layer: not negative where nothing is too close."""
        if not len(q):
            return np.zeros(0)
        held = None
        if layer.held:
            radius, half, rise = self.held
            grip, rotation = self.hands(rows, layer)
            centres = grip - self.set_back * rotation[:, :, 1]  # column 1 points up the hand
            held = centres + UP * (rise - rows[:, H])[:, None], radius, half
        return clearance(self.body, q, self.room(layer), lambda link, node: self.need(layer, link, node),
                         held, self.hand)

    def clear(self, q, rows, layer):
        return self.clearance(q, rows, layer) >= 0

    def valid(self, rows, layer):
        """Postures and which are both inside the limits and clear."""
        q, ok = self.postures(rows, layer)
        ok[ok] = self.clear(q[ok], rows[ok], layer)
        return q, ok

    def sample(self, layers, phi, heights, count=SAMPLES):
        """Postures clear at every one of `layers`, the grip and the open hand on it, drawn over
        the hand's freedom and places to stand. Where few are clear, the nearest misses are moved
        about until some are."""
        rng, body = self.rng, self.body
        point, heading = self.where(layers[0].angle)
        rows = np.zeros((count, 9))
        rows[:, PHI] = rng.uniform(-phi, phi, count)
        rows[:, PITCH] = rng.uniform(-TIP, TIP, count)
        rows[:, H] = rng.uniform(*heights, count)
        bearing = heading + rng.uniform(-1.7, 1.7, count)  # out of the face, to either side
        away = body.arm_reach * rng.uniform(0.2, 1.1, count)
        rows[:, X] = point[0] + np.sin(bearing) * away
        rows[:, Z] = point[2] + np.cos(bearing) * away
        rows[:, YAW] = bearing + rng.uniform(-1.2, 1.2, count)
        rows[:, LEAN] = body.joints[0][4][1] * rng.random(count) ** 2  # mostly upright
        rows[:, SWIVEL] = rng.uniform(-pi, pi, count)
        rows[:, BRANCH] = rng.integers(0, 4, count)  # shoulder reading, and which pad is where

        def measure(rows):
            q, ok = self.postures(rows, layers[0])
            rows = rows[ok]
            room = self.clearance(q[ok], rows, layers[0])
            for layer in layers[1:]:
                some = np.flatnonzero(room > -0.05)  # hopeless ones are not looked at again
                q, ok = self.postures(rows[some], layer)
                room[some] = np.minimum(room[some], self.clearance(q, rows[some], layer))
                room[some[~ok]] = -np.inf
            return rows, room

        rows, room = measure(rows)
        best, since = -np.inf, 0
        for _ in range(ROUNDS):
            if not len(rows) or (room >= 0).sum() >= ENOUGH or since > 6:
                break
            top = np.argsort(-room, kind="stable")[:KEEP]
            since = 0 if room[top[0]] > best or room[top[0]] >= 0 else since + 1
            best, rows, room = max(best, room[top[0]]), rows[top], room[top]
            new = np.repeat(rows, 8, axis=0)
            new += rng.standard_normal(new.shape) * SPREAD
            new[:, PHI] = np.clip(new[:, PHI], -phi, phi)
            new[:, PITCH] = np.clip(new[:, PITCH], -TIP, TIP)
            new[:, H] = np.clip(new[:, H], *heights)
            new, more = measure(new)
            rows, room = np.vstack((rows, new)), np.r_[room, more]
        return rows[room >= 0]

    def off_front(self, paths, layers):
        """For paths (M, layers, 9): the most the grip gets off straight ahead of the root, rad."""
        out = np.zeros(len(paths))
        for rows, layer in zip(paths.transpose(1, 0, 2), layers):
            to = self.hands(rows, layer)[0][:, [0, 2]] - rows[:, [X, Z]]
            turn = np.arctan2(-to[:, 0], -to[:, 1]) - rows[:, YAW]  # yaw 0 faces -z
            out = np.maximum(out, np.abs((turn + pi) % (2 * pi) - pi))
        return out

    def _propose(self, rows, before, layer, phi):
        noise = self.rng.standard_normal(rows.shape) * SIGMA
        noise *= self.rng.choice((0.3, 1.0, 2.0), (len(rows), 1))
        out = rows.copy()
        if self.fixed:
            noise[:, [X, Z, YAW]] = 0
        else:
            # half of them move bodily with the hand, so it stays as it was to the rest
            go = self.rng.random(len(rows)) < 0.5
            turn = (self.where(layer.angle)[1] - self.where(before.angle)[1] + pi) % (2 * pi) - pi
            c, s = np.cos(turn), np.sin(turn)
            p0, p1 = self.hands(rows[go], before)[0], self.hands(rows[go], layer)[0]
            x, z = rows[go, X] - p0[:, 0], rows[go, Z] - p0[:, 2]
            out[go, X], out[go, Z] = p1[:, 0] + c * x + s * z, p1[:, 2] - s * x + c * z
            out[go, YAW] += turn
        out += noise
        out[:, PHI] = np.clip(out[:, PHI], -phi, phi)
        return out

    def carry(self, rows, ancestor, layers, phi):
        """Take `rows`, which are at layers[0], along the layers. Returns a chain with one
        (rows, parent, ancestor) per layer reached."""
        chain = [(rows, np.arange(len(rows)), ancestor)]
        for before, layer in zip(layers, layers[1:]):
            if not len(rows):
                break
            old = self.postures(rows, before)[0]
            if not layer.moves(before):
                parent, new = np.arange(len(rows)), rows
            else:
                parent = np.repeat(np.arange(len(rows)), max(6, PROPOSALS // len(rows)))
                new = self._propose(rows[parent], before, layer, phi)
                new[::max(6, PROPOSALS // len(rows))] = rows  # staying put is always proposed
            q, ok = self.postures(new, layer)
            change = q[:, 2:] - old[parent, 2:]
            change[:, -len(reduced.GRIPS):] = 0
            ok &= np.abs(change).max(1) <= JOINT_STEP
            ok &= np.hypot(*(q[:, :2] - old[parent, :2]).T) <= 0.06
            ok[ok] = self.clear(q[ok], new[ok], layer)
            ok[ok] = self.valid((new[ok] + rows[parent[ok]]) / 2, _between(before, layer, 0.5))[1]
            found = np.flatnonzero(ok)
            if not len(found):
                break
            found = found[spread(self.rng, ancestor[parent[found]], KEEP)]
            rows, ancestor = new[found], ancestor[parent[found]]
            chain.append((rows, parent[found], ancestor))
        return chain

    def smooth(self, path, layers):
        """Average neighbouring postures, keeping the last whole path that stays clear."""
        best, now = path, path
        for i in range(1, 41):
            now = now.copy()
            now[1:-1, :][:, FREE] = (now[:-2][:, FREE] + 2 * now[1:-1][:, FREE] + now[2:][:, FREE]) / 4
            for k in range(1, len(layers)):
                if not layers[k].moves(layers[k - 1]):
                    now[k] = now[k - 1]
            if i % 8 == 0:
                if not self.holds(now, layers):
                    break
                best = now
        return best

    def holds(self, path, layers):
        """Is every layer and every half step of a path inside the limits and clear?"""
        for k, layer in enumerate(layers):
            if not self.valid(path[k:k + 1], layer)[1][0]:
                return False
            if k and not self.valid((path[k:k + 1] + path[k - 1:k]) / 2,
                                    _between(layers[k - 1], layer, 0.5))[1][0]:
                return False
        return True

    def dense(self, path, layers):
        """[(q, layer)] finely enough to be a motion, the hand exact at each. None if not."""
        first, _ = self.postures(path[:1], layers[0])
        out = [(first[0], layers[0])]
        for k in range(1, len(layers)):
            a, b = layers[k - 1], layers[k]
            end, _ = self.postures(path[k:k + 1], b)
            change = end[0] - out[-1][0]
            n = max(1, ceil(max(np.abs(change[2:-len(reduced.GRIPS)]).max() / DENSE_RAD,
                                np.hypot(*change[:2]) / DENSE_M, abs(b.angle - a.angle) / DENSE_RAD,
                                abs(b.back - a.back) / DENSE_M)))
            for i in range(1, n + 1):
                layer = _between(a, b, i / n)
                q, ok = self.postures(path[k - 1:k] + (path[k:k + 1] - path[k - 1:k]) * i / n, layer)
                if not ok[0]:
                    return None
                out.append((q[0], layer))
        return out


def _between(a, b, u):
    """The layer part of the way from `a` to `b`. Nothing is held until it is held at both ends."""
    if u == 1:
        return b
    mix = lambda name: getattr(a, name) + (getattr(b, name) - getattr(a, name)) * u
    return replace(b, angle=mix("angle"), back=mix("back"), lift=mix("lift"),
                   aperture=mix("aperture"), held=a.held and b.held)


def trace(chain, i):
    """The path (layers, 9) that led to row `i` of the last link, and the row it began at."""
    path = []
    for rows, parent, _ in reversed(chain):
        path.append(rows[i])
        i = parent[i]
    return np.array(path[::-1])
