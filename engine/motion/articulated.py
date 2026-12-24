"""Plan walking, opening and grasping for the reduced body in a compiled world/ scene.

The planner proposes. It checks itself only at discrete poses; `engine.verify.articulated`
recomputes the pose chain and sweeps the motion continuously before anything counts.
"""
from functools import lru_cache
from heapq import heappop, heappush
from itertools import product
from math import atan2, ceil, hypot, pi

import numpy as np

from engine.humans import reduced
from world import geometry as g
from world.frames import apply, axis_angle, pose
from world.scene import colliders, site, subtree, world_transforms

N_ROOT = 3  # x, z, yaw
INDEX = {name: N_ROOT + i for i, name in enumerate((*reduced.JOINT_NAMES, *reduced.GRIPS))}
SIZE = N_ROOT + len(reduced.JOINT_NAMES) + len(reduced.GRIPS)
REST = np.zeros(SIZE)
REST[[INDEX["r_abd"], INDEX["l_abd"]]] = 0.12
REST[[INDEX["r_grip"], INDEX["l_grip"]]] = 0.05
MARGIN = 0.004  # planner clearance, so the continuous check has room to bound motion
OPEN_APERTURE = 0.07
WALK_M_S, JOINT_RAD_S, GRIP_M_S = 0.8, 1.2, 0.15  # authored nominal speeds, not capabilities
OPEN_ANGLE = 1.6
GRIPPING_M = 0.01
STANCE_TRIES = 4  # places to stand that are tried before a door counts as not followed
ARM = ("flex", "abd", "rot", "elbow", "pron", "wflex", "wdev")
HANDS = ("r", "l")


def limits(body):
    """(low, high) of every value after the root: the joints, then the two apertures."""
    return np.array([j[4] for j in body.joints] + [(0.0, body.max_aperture)] * 2)


def frames(body, q):
    """Joint name -> world matrix."""
    out = {"root": pose((q[0], 0, q[1]), axis_angle((0, 1, 0), q[2]))}
    for i, (name, parent, offset, axis, _) in enumerate(body.joints):
        out[name] = out[parent] @ pose(offset) @ pose((0, 0, 0), axis_angle(axis, q[N_ROOT + i]))
    return out


@lru_cache(maxsize=64)
def rest(body):
    """`REST` with the arms held out just far enough that this body does not touch itself."""
    for out in np.arange(0.12, 0.9, 0.04):
        q = REST.copy()
        q[[INDEX["r_abd"], INDEX["l_abd"]]] = out
        q[N_ROOT:] = np.clip(q[N_ROOT:], *limits(body).T)
        parts = {link: shape for link, (_, shape) in capsules(body, q).items()}
        if all(g.distance(parts[a], parts[b]) >= MARGIN for a, b in body.self_pairs()):
            break
    q.setflags(write=False)
    return q


def apertures(q):
    return {name: float(q[INDEX[name]]) for name in reduced.GRIPS}


def grip_frame(body, q, hand):
    """World grip centre, finger direction and jaw axis."""
    m = frames(body, q)[f"{hand}_wdev"]
    return apply(m, (0, -body.grip, 0)), -m[:3, 1], m[:3, 0]


def capsules(body, q):
    f = frames(body, q)
    return {link: (f[frame], g.capsule(apply(f[frame], a), apply(f[frame], b), r))
            for link, frame, a, b, r in body.shapes(apertures(q))}


class World:
    """Scene colliders at any door angle, with one held object removed."""

    def __init__(self, cs, body):
        self.cs, self.body = cs, body
        self.floors = {n.id for n in cs.scene.nodes if "floor" in n.roles}
        self._moving = {}

    def joint_of(self, node):
        return next((j for j in self.cs.scene.joints if j.child == node), None)

    def colliders(self, angles, skip=()):
        key = tuple(sorted(angles.items()))
        if key not in self._moving:
            self._moving[key] = colliders(self.cs, dict(angles))
        return [c for c in self._moving[key] if c.node not in skip]


def _near(a, b, pad):
    return not ((a[0] > b[1] + pad).any() or (b[0] > a[1] + pad).any())


class Scene:
    """What the body may touch at one stage of the task."""

    def __init__(self, world, angles, touch=(), held=None):
        self.angles, self.touch, self.held = dict(angles), set(touch), held
        skip = subtree(world.cs, held[0]) if held else ()
        self.floors, self.body = world.floors, world.body
        self.items = [(c.node, c.shape, c.shape.aabb()) for c in world.colliders(angles, skip)]

    def gripping(self, q, hand, node):
        """Is the grip of `hand` at `node`, where the verifier lets the fingers touch it?"""
        point = g.sphere(grip_frame(self.body, q, hand)[0], 0)
        return any(g.distance(point, s) <= GRIPPING_M for n, s, _ in self.items if n == node)

    def hits(self, q, margin=MARGIN, first=True):
        """(link, node) pairs closer than `margin`. `touch` pairs may rest on each other."""
        parts = {link: shape for link, (_, shape) in capsules(self.body, q).items()}
        if self.held:
            node, hand, relative, shapes = self.held
            moved = frames(self.body, q)[f"{hand}_wdev"] @ relative
            parts.update({f"held:{node}:{i}": s.moved(moved) for i, s in enumerate(shapes)})
        found = []
        for link, shape in parts.items():
            box = shape.aabb()
            for node, other, bounds in self.items:
                kind = link.split(":")[0]
                if node in self.floors and kind.endswith(("leg", "foot")):
                    continue
                allowed = margin
                if (kind, node) in self.touch:
                    if kind == "held" or self.gripping(q, kind[0], node):
                        continue
                    allowed = 0.0  # a finger may not graze what the hand is not yet on
                if not _near(box, bounds, allowed):
                    continue
                if g.distance(shape, other) - other.error < allowed:
                    found.append((link, node))
                    if first:
                        return found
        for a, b in self.body.self_pairs():
            if _near(parts[a].aabb(), parts[b].aabb(), 0) and g.distance(parts[a], parts[b]) < 0.002:
                found.append((a, b))
                if first:
                    return found
        return found


def solve(body, seed, hand, target, axis, hint=None, free_root=True, fixed_direction=None,
          iterations=60):
    """Damped least squares for a grip pose. Returns (q, ok).

    The grip centre goes to `target`; finger direction and jaw stay across `axis`.
    `hint` is a preferred finger direction and `fixed_direction` a required one.
    """
    active = [INDEX["lean"]] + [INDEX[f"{hand}_{n}"] for n in
                                ("flex", "abd", "rot", "elbow", "pron", "wflex", "wdev")]
    columns = ([0, 1, 2] if free_root else []) + active
    chain = ["lean"] + [f"{hand}_{n}" for n in ("flex", "abd", "rot", "elbow", "pron", "wflex", "wdev")]
    joints = {j[0]: j for j in body.joints}
    q = seed.copy()
    low, high = limits(body).T
    weight = np.array([0.001, 0.001, 0.001] + [0.06] + [0.004] * 7)[3 - (3 if free_root else 0):]
    rest = REST.copy()
    rest[:3] = seed[:3]
    damping = 1e-3

    def evaluate(q, jacobian):
        m = pose((q[0], 0, q[1]), axis_angle((0, 1, 0), q[2]))
        axes = []
        for name in chain:
            _, _, offset, turn, _ = joints[name]
            m = m @ pose(offset)
            axes.append((m[:3, :3] @ turn, m[:3, 3].copy()))
            m = m @ pose((0, 0, 0), axis_angle(turn, q[INDEX[name]]))
        grip, down, jaw = apply(m, (0, -body.grip, 0)), -m[:3, 1], m[:3, 0]
        residual = [10 * (grip - target)]
        rows = []
        if jacobian:
            linear = []
            if free_root:
                linear += [(np.array((1.0, 0, 0)), None), (np.array((0, 0, 1.0)), None),
                           (np.array((0, 1.0, 0)), np.array((q[0], 0, q[1])))]
            linear += axes
            move = np.array([w if o is None else np.cross(w, grip - o) for w, o in linear]).T
            turn_down = np.array([np.zeros(3) if o is None else np.cross(w, down) for w, o in linear]).T
            turn_jaw = np.array([np.zeros(3) if o is None else np.cross(w, jaw) for w, o in linear]).T
            rows.append(10 * move)
        if axis is not None:
            residual.append(np.array((jaw @ axis, 0.4 * (down @ axis))))
            if jacobian:
                rows.append(np.array((axis @ turn_jaw, 0.4 * (axis @ turn_down))))
        if hint is not None:
            residual.append(0.08 * (down - hint))
            if jacobian:
                rows.append(0.08 * turn_down)
        if fixed_direction is not None:
            residual.append(down - fixed_direction)
            if jacobian:
                rows.append(turn_down)
        residual.append(weight * (q[columns] - rest[columns]))
        if jacobian:
            rows.append(np.diag(weight))
        return np.concatenate(residual), np.vstack(rows) if jacobian else None, (grip, down, jaw)

    residual, jacobian, state = evaluate(q, True)
    for _ in range(iterations):
        step = -np.linalg.solve(jacobian.T @ jacobian + damping * np.eye(len(columns)),
                                jacobian.T @ residual)
        trial = q.copy()
        trial[columns] += step
        joint_cols = [c for c in columns if c >= N_ROOT]
        trial[joint_cols] = np.clip(trial[joint_cols], low[np.array(joint_cols) - N_ROOT],
                                    high[np.array(joint_cols) - N_ROOT])
        r, j, s = evaluate(trial, True)
        if r @ r < residual @ residual:
            done = np.linalg.norm(trial - q) < 1e-4
            q, residual, jacobian, state, damping = trial, r, j, s, damping / 3
            if done:
                break
        else:
            damping *= 8
            if damping > 1e3:
                break
    grip, down, jaw = state
    ok = np.linalg.norm(grip - target) < 0.002
    if axis is not None:
        ok = ok and abs(jaw @ axis) < 0.09 and abs(down @ axis) < 0.45
    if fixed_direction is not None:
        ok = ok and down @ fixed_direction > 0.985
    return q, bool(ok)


def seeds(body, hand, stance, rng, count=6):
    """Arm postures at a given root: two authored ones, then draws over the joint ranges.

    The first authored one is elbow-down, the second raises the elbow out to the side.
    """
    names = ["lean"] + [f"{hand}_{n}" for n in
                        ("flex", "abd", "rot", "elbow", "pron", "wflex", "wdev")]
    authored = ((0.05, 1.1, 0.2, 0.0, 0.9, 0.0, 0.0, 0.0),
                (0.25, 1.9, 0.6, -0.3, 0.6, 0.0, -0.4, 0.0))
    bounds = limits(body)
    for i in range(count):
        q = rest(body).copy()
        q[:3] = stance
        for n, name in enumerate(names):
            k = INDEX[name]
            q[k] = np.clip(authored[i][n], *bounds[k - N_ROOT]) if i < len(authored) \
                else rng.uniform(*bounds[k - N_ROOT])
        q[INDEX["lean"]] = min(q[INDEX["lean"]], 0.5)
        yield q


class Target:
    """Where and how to hold a node: derived from its geometry and sites, not its name."""

    def __init__(self, cs, node, angles):
        transforms = world_transforms(cs, angles)
        entry = cs.node(node)
        parts = [cs.assets[name] for name in entry.collision]
        sites = cs.sites.get(node, {})
        anchor = next((sites[k] for k in ("grip", "grasp") if k in sites), None)
        main = next((p for p in parts if p.kind == "cylinder"), None)
        if main is None:
            main = max(parts, key=lambda p: np.prod(p.size or (0, 0, 0)))
        matrix = transforms[node] @ np.array(main.transform).reshape(4, 4)
        centre = matrix[:3, 3]
        point = apply(transforms[node], anchor) if anchor is not None else centre.copy()
        self.axis = np.array((0.0, 1.0, 0.0))  # every graspable here stands upright
        if main.kind == "cylinder":
            self.width, height = 2 * main.radius, main.height
            self.jaw = None
        else:
            sizes = np.array(main.size)
            flat = min((0, 2), key=lambda i: sizes[i])
            self.width, height = float(sizes[flat]), float(sizes[1])
            self.jaw = matrix[:3, flat]
        self.node, self.shapes = node, parts
        # a grip site on the object's end face would leave the pads half off it
        low, high = centre[1] - height / 2, centre[1] + height / 2
        if not low + 0.02 <= point[1] <= high - 0.02:
            point = np.array((point[0], centre[1], point[2]))
        self.point = point
        # heights to try: the site, then higher up, where a shelf edge is out of the way
        self.points = [point] + [np.array((point[0], y, point[2]))
                                 for y in (centre[1] + height / 4,) if y - point[1] > 0.01]


def walk(scene_world, angles, start, goal, step=0.1):
    """Floor path for a standing footprint, as a list of (x, z). None when there is none."""
    every = scene_world.colliders(angles)
    radius, height = scene_world.body.footprint, scene_world.body.height
    items = [(c.shape, c.shape.aabb()) for c in every if c.node not in scene_world.floors]
    # search the floor there is, or around the two points when the scene has none
    ground = [c.shape.aabb() for c in every if c.node in scene_world.floors]
    if ground:
        low = np.min([b[0] for b in ground], axis=0)[[0, 2]]
        high = np.max([b[1] for b in ground], axis=0)[[0, 2]]
    else:
        low, high = np.minimum(start, goal) - 3, np.maximum(start, goal) + 3
    cache = {}

    def free(p):
        if p not in cache:
            disc = g.capsule((p[0], radius, p[1]), (p[0], height - radius, p[1]), radius)
            box = disc.aabb()
            cache[p] = all(not _near(box, b, 0) or g.distance(disc, s) > 0 for s, b in items)
        return cache[p]

    def clear(a, b):
        n = max(1, ceil(hypot(b[0] - a[0], b[1] - a[1]) / 0.05))
        return all(free((round(a[0] + (b[0] - a[0]) * i / n, 3),
                         round(a[1] + (b[1] - a[1]) * i / n, 3))) for i in range(n + 1))

    start, goal = tuple(map(float, start)), tuple(map(float, goal))
    if clear(start, goal):
        return [start, goal]
    cell = lambda p: (round(p[0] / step), round(p[1] / step))
    origin = cell(start)
    queue, back, cost = [(0.0, origin)], {origin: None}, {origin: 0.0}
    while queue:
        _, node = heappop(queue)
        here = (node[0] * step, node[1] * step)
        if hypot(here[0] - goal[0], here[1] - goal[1]) < 2 * step and clear(here, goal):
            path = [goal]
            while node is not None:
                path.append((node[0] * step, node[1] * step))
                node = back[node]
            path = [start, *reversed(path)]
            out = [path[0]]
            for i in range(1, len(path) - 1):  # drop grid corners that can be cut
                if not clear(out[-1], path[i + 1]):
                    out.append(path[i])
            return out + [path[-1]]
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                nxt = (node[0] + dx, node[1] + dz)
                p = (round(nxt[0] * step, 3), round(nxt[1] * step, 3))
                if not (dx or dz) or (p < low - step).any() or (p > high + step).any() \
                        or not free(p):
                    continue
                new = cost[node] + hypot(dx, dz) * step
                if new < cost.get(nxt, 1e9):
                    cost[nxt], back[nxt] = new, node
                    heappush(queue, (new + hypot(p[0] - goal[0], p[1] - goal[1]), nxt))
    return None


class Failed(Exception):
    def __init__(self, reason, detail=()):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def connect(bounds, free, a, b, columns, rng, iterations=300, reach=0.5):
    """RRT-Connect over `columns`, the rest held at `a`. `free(p, q)` returns the samples
    of a collision-free edge, or None. Returns samples from a to b, or None."""
    low, high = bounds[columns - N_ROOT, 0], bounds[columns - N_ROOT, 1]

    def extend(tree, goal):
        near = min(tree, key=lambda n: np.abs(n[0][columns] - goal[columns]).sum())
        delta = goal - near[0]
        length = np.abs(delta).max()
        q = goal if length <= reach else near[0] + delta * reach / length
        samples = free(near[0], q)
        if samples is None:
            return None
        tree.append((q, near, samples))
        return tree[-1]

    def path(node):
        out = []
        while node[1] is not None:
            out = node[2] + out
            node = node[1]
        return out

    trees = [[(a, None, [])], [(b, None, [])]]
    for i in range(iterations):
        draw = a.copy()
        draw[columns] = rng.uniform(low, high)
        here, there = trees[i % 2], trees[1 - i % 2]
        node = extend(here, draw)
        if node is None:
            continue
        other = extend(there, node[0])
        while other is not None and np.abs(other[0] - node[0]).max() > 1e-9:
            other = extend(there, node[0])
        if other is None:
            continue
        start, end = (node, other) if i % 2 == 0 else (other, node)
        backward = path(end)  # samples run from b to the meeting point
        return path(start) + backward[::-1][1:] + [b]
    return None


class Plan:
    """A growing list of states. Each state: q, door angles, held object, events."""

    def __init__(self, cs, start_xz, rng=None, body=reduced.SYNTHETIC):
        self.cs, self.world, self.body = cs, World(cs, body), body
        self.rng = rng or np.random.default_rng(0)
        q = rest(body).copy()
        q[:2] = start_xz
        self.angles = {j.id: j.initial for j in cs.scene.joints}
        self.states = [dict(q=q, angles=dict(self.angles), held=None, done=[])]
        self.held = None  # (node, hand, relative, shapes)

    @property
    def q(self):
        return self.states[-1]["q"]

    def scene(self, touch=()):
        return Scene(self.world, self.angles, touch, self.held)

    def push(self, q):
        self.states.append(dict(q=q.copy(), angles=dict(self.angles), held=self.held, done=[]))

    def clear_segment(self, a, b, touch):
        scene = self.scene(touch)
        delta = b - a
        n = max(1, ceil(max(np.abs(delta[:2]).max() / 0.03, np.abs(delta[2:]).max() / 0.07)))
        samples = [a + delta * i / n for i in range(1, n + 1)]
        for s in samples:
            hit = scene.hits(s)
            if hit:
                return None, hit
        return samples, None

    def move(self, q, touch=(), via=()):
        """Joint-space motion, optionally through one of the `via` postures."""
        samples, hit = self.clear_segment(self.q, q, touch)
        if samples is None:
            for middle in via:
                first, _ = self.clear_segment(self.q, middle, touch)
                second = first and self.clear_segment(middle, q, touch)[0]
                if second:
                    samples = first + second
                    break
        if samples is None and np.abs(q - self.q)[:N_ROOT].max() < 1e-9:
            columns = np.flatnonzero(np.abs(q - self.q) > 1e-9)
            arm = next((h for h in HANDS if any(INDEX[f"{h}_{n}"] in columns for n in ARM)), None)
            if arm is not None:  # search the whole arm, not only the joints that differ
                columns = np.array([INDEX["lean"]] + [INDEX[f"{arm}_{n}"] for n in ARM])
                other = np.setdiff1d(np.flatnonzero(np.abs(q - self.q) > 1e-9), columns)
                if not len(other):
                    samples = connect(limits(self.body), lambda a, b: self.clear_segment(a, b, touch)[0],
                                      self.q, q, columns, self.rng)
        if samples is None:
            raise Failed("path_blocked", hit)
        for s in samples:
            self.push(s)

    def done(self, step):
        self.states[-1]["done"].append(step)

    def tucked(self, q, hand):
        """Hand close to the chest at q's root: the way between two reaches."""
        out = q.copy()
        clear = rest(self.body)[INDEX[f"{hand}_abd"]] + 0.13  # a little wider than at rest
        for name, value in (("lean", 0.0), (f"{hand}_flex", 0.3), (f"{hand}_abd", clear),
                            (f"{hand}_rot", 0.0), (f"{hand}_elbow", 2.0), (f"{hand}_pron", 0.0),
                            (f"{hand}_wflex", 0.0), (f"{hand}_wdev", 0.0)):
            k = INDEX[name]
            out[k] = np.clip(value, *limits(self.body)[k - N_ROOT])
        return out

    def walk_to(self, q):
        """Walk with the arms as they are to the root of `q`, turning on arrival.

        A goal close against furniture is approached from further back: the path ends at
        the nearest free floor behind it, and the last step is checked with the whole body.
        """
        behind = np.array((np.sin(q[2]), np.cos(q[2])))  # yaw 0 faces -z
        path = None
        for back in (0.0, 0.1, 0.2, 0.3, 0.45):
            path = walk(self.world, self.angles, self.q[:2], q[:2] + behind * back)
            if path is not None:
                break
        if path is None:
            raise Failed("no_floor_path")
        for point in path[1:]:
            target = self.q.copy()
            target[:2] = point
            self.move(target)
        target = self.q.copy()
        target[2] = q[2]
        self.move(target)
        target = self.q.copy()
        target[:2] = q[:2]
        self.move(target)


def _stances(body, point, facing, hand):
    """Candidate roots around a grasp point, nearest to straight-on first."""
    side = body.shoulder_x if hand == "r" else -body.shoulder_x
    scale = body.arm_reach / reduced.SYNTHETIC.arm_reach  # a shorter arm stands closer
    for back in (0.5, 0.58, 0.42, 0.66, 0.35, 0.74):
        for turn in (0.0, 0.4, -0.4, 0.8, -0.8):
            yaw = atan2(facing[0], facing[1]) + turn  # yaw 0 faces -z, against +z out
            yaw = (yaw + pi) % (2 * pi) - pi
            c, s = np.cos(yaw), np.sin(yaw)
            right, forward = np.array((c, -s)), np.array((-s, -c))
            yield np.array((*(point[[0, 2]] - forward * back * scale - right * side), yaw))


def _face_normal(cs, node, angles):
    """Horizontal direction out of the thing a handle or item is mounted on."""
    parent = cs.node(node).parent
    matrix = world_transforms(cs, angles)[parent or node]
    normal = matrix[:3, 2]
    flat = np.array((normal[0], normal[2]))
    return flat / np.linalg.norm(flat)


def _longer(body):
    """How much further this body's fingers reach past the wrist than the authored one's."""
    return body.grip - reduced.SYNTHETIC.grip


def _reach_states(plan, target, hand, stance, rng, back=0.1, aperture=OPEN_APERTURE):
    """(pre-grasp q, grasp q, finger direction, contact pairs, grip point) at `stance`, or None."""
    touch = {(f"{hand}_{part}", target.node) for part in ("palm", "thumb", "finger")}
    normal = _face_normal(plan.cs, target.node, plan.angles)
    scene = plan.scene(touch)
    level = -np.array((normal[0], 0, normal[1]))
    for point, tilt, seed in product(target.points, (0.0, -0.3), list(seeds(plan.body, hand, stance, rng))):
        hint = (level + (0, tilt, 0)) / hypot(1, tilt)
        seed = seed.copy()
        seed[INDEX[f"{hand}_grip"]] = target.width + 0.001
        q, ok = solve(plan.body, seed, hand, point, target.axis, hint, free_root=False,
                      iterations=40)
        if not ok or scene.hits(q):
            continue
        direction = grip_frame(plan.body, q, hand)[1]
        direction = np.array((direction[0], 0, direction[2]))
        direction /= np.linalg.norm(direction)
        q[INDEX[f"{hand}_grip"]] = aperture
        pre, ok = solve(plan.body, q, hand, point - direction * (back + _longer(plan.body)), target.axis, direction,
                        free_root=False)
        if ok and not plan.scene().hits(pre):
            return pre, q, direction, touch, point
    return None


def _straight(plan, hand, goal, axis, direction, touch, aperture, steps=8, free_root=False):
    """Move the grip in a straight line."""
    start = grip_frame(plan.body, plan.q, hand)[0]
    for i in range(1, steps + 1):
        seed = plan.q.copy()
        seed[INDEX[f"{hand}_grip"]] = aperture
        q, ok = solve(plan.body, seed, hand, start + (goal - start) * i / steps, axis, direction,
                      free_root=free_root)
        if not ok:
            raise Failed("unreachable_along_path")
        plan.move(q, touch)


def _hold(plan, target, hand, rng, stance_of_grip=None):
    """Walk to a stance and close the hand on `target`."""
    normal = _face_normal(plan.cs, target.node, plan.angles)
    tried = []
    for stance in _stances(plan.body, target.point, normal, hand):
        core = rest(plan.body).copy()
        core[:3] = stance
        # torso and legs do not depend on the arm, so a blocked root is rejected early
        if any(link.endswith(("torso", "leg", "foot")) for link, _ in
               plan.scene().hits(core, margin=0.002, first=False)):
            continue
        found = _reach_states(plan, target, hand, stance, rng)
        if found is None:
            continue
        pre, grasp, direction, touch, point = found
        if stance_of_grip and not stance_of_grip(grasp):
            continue
        saved = len(plan.states), plan.held
        try:
            tuck = plan.tucked(plan.q, hand)
            if np.hypot(*(stance[:2] - plan.q[:2])) > 0.02 or abs(stance[2] - plan.q[2]) > 0.02:
                plan.move(tuck)
                plan.walk_to(plan.tucked(grasp, hand))
            tuck = plan.tucked(plan.q, hand)
            # come at it from well outside whatever it sits in, then straight in
            entry, ok = solve(plan.body, pre, hand, point - direction * 0.25, target.axis, direction,
                              free_root=False)
            plan.move(entry if ok else pre, via=(plan.tucked(plan.q, hand),))
            _straight(plan, hand, point, target.axis, direction, touch, OPEN_APERTURE, 12)
            q = plan.q.copy()
            q[INDEX[f"{hand}_grip"]] = target.width + 0.001
            plan.move(q, touch)
            return touch, direction
        except Failed as failure:
            del plan.states[saved[0]:]
            tried.append(failure)
    raise tried[-1] if tried else Failed("unreachable")


def _present(plan, target, hand, rng):
    """Walk to an object the hand cannot span and put the open hand against its near face."""
    normal = _face_normal(plan.cs, target.node, plan.angles)
    hint = -np.array((normal[0], 0.0, normal[1]))
    corners = np.vstack([c.shape.points for c in plan.world.colliders(plan.angles)
                         if c.node == target.node])
    # the finger pads reach 22 mm past the grip centre: stop just short of the face
    goal = target.point - hint * (float(np.max((corners - target.point) @ -hint))
                                  + 0.022 + MARGIN + 0.002)
    for stance in _stances(plan.body, goal, normal, hand):
        for seed in seeds(plan.body, hand, stance, rng):
            seed[INDEX[f"{hand}_grip"]] = plan.body.max_aperture
            q, ok = solve(plan.body, seed, hand, goal, None, hint, free_root=False, iterations=40)
            if not ok or plan.scene().hits(q):
                continue
            saved = len(plan.states)
            try:
                plan.move(plan.tucked(plan.q, hand))
                plan.walk_to(plan.tucked(q, hand))
                plan.move(q, via=(plan.tucked(plan.q, hand),))
                return
            except Failed:
                del plan.states[saved:]


def _swing(plan, joint, handle, target, hand, touch, direction, angles, fixed_stance, rng):
    """Keep the grip on the handle while the joint goes through `angles`, then let go."""
    axis = world_transforms(plan.cs, plan.angles)[joint.parent][:3, :3] @ joint.axis
    for angle in angles:
        plan.angles[joint.id] = float(angle)
        point = site(plan.cs, f"{handle}.grip", plan.angles)
        scene = plan.scene(touch)
        hint = axis_angle(axis, float(angle) - joint.initial) @ direction  # turn with the door
        options = [plan.q, *seeds(plan.body, hand, plan.q[:3], rng, 3)]
        for n, seed in enumerate(options):
            seed = seed.copy()
            seed[INDEX[f"{hand}_grip"]] = target.width + 0.001
            q, ok = solve(plan.body, seed, hand, point, target.axis, hint,
                          free_root=not fixed_stance)
            # a jump between solutions is not a motion the hand could make on the handle
            if ok and np.abs(q - plan.q)[N_ROOT:].max() < 0.35 and \
                    np.abs(q - plan.q)[:2].max() < 0.08 and not scene.hits(q, margin=0.004):
                break
        else:
            raise Failed("cannot_follow_handle", (joint.child, round(float(angle), 2)))
        plan.push(q)
    release = plan.q.copy()
    release[INDEX[f"{hand}_grip"]] = OPEN_APERTURE
    plan.move(release, touch)
    direction = grip_frame(plan.body, plan.q, hand)[1]
    direction = np.array((direction[0], 0, direction[2])) / hypot(direction[0], direction[2])
    # the arm ends a swing near its limits, so let the body give way and the wrist turn
    clear = grip_frame(plan.body, plan.q, hand)[0] - direction * (0.09 + _longer(plan.body))
    _straight(plan, hand, clear, None, direction, touch, OPEN_APERTURE, 5, free_root=True)
    plan.move(plan.tucked(plan.q, hand))


def open_door(plan, step, hand, fixed_stance, rng):
    door = step.target
    joint = plan.world.joint_of(door)
    if joint is None:
        raise Failed("no_joint")
    handle = step.via or plan.cs.node(door).parameters.get("task.handle") or door
    target = Target(plan.cs, handle, plan.angles)
    end = min(OPEN_ANGLE, joint.limits[1])
    angles = np.linspace(joint.initial, end, int(ceil((end - joint.initial) / 0.04)) + 1)[1:]

    def can_swing(grasp):
        """A stance is only worth walking to if the grip can follow the handle from it."""
        scene_angles = dict(plan.angles)
        q = grasp.copy()
        for angle in angles[::5]:
            scene_angles[joint.id] = float(angle)
            point = site(plan.cs, f"{handle}.grip", scene_angles)
            q, ok = solve(plan.body, q, hand, point, target.axis, free_root=not fixed_stance,
                          iterations=25)
            if not ok:
                return False
        return True

    missed, failure, furthest = [], None, None  # roots that did not work out
    for _ in range(STANCE_TRIES):
        saved = len(plan.states)
        try:
            touch, direction = _hold(plan, target, hand, rng, lambda grasp: can_swing(grasp) and all(
                np.abs(grasp[:N_ROOT] - root).max() >= 0.05 for root in missed))
        except Failed:
            if failure is None:
                raise
            break
        missed.append(plan.q[:N_ROOT].copy())
        try:
            _swing(plan, joint, handle, target, hand, touch, direction, angles, fixed_stance, rng)
            return
        except Failed as found:
            failure = found
            if furthest is None or plan.angles[joint.id] > furthest[1]:
                furthest = plan.states[saved:], plan.angles[joint.id]
            del plan.states[saved:]
            plan.angles[joint.id] = joint.initial
    # keep what the best try did: the verifier judges how far the motion really got
    plan.states += furthest[0]
    plan.angles[joint.id] = furthest[1]
    raise failure


def grasp(plan, step, hand, rng, lift=0.03, withdraw=0.24):
    target = Target(plan.cs, step.target, plan.angles)
    if target.width > plan.body.max_aperture - 0.002:
        # still walk up and put the hand in front of it: reach and grip are separate facts
        _present(plan, target, hand, rng)
        raise Failed("object_wider_than_hand", (step.target, round(target.width, 3)))
    touch, direction = _hold(plan, target, hand, rng)
    support = plan.cs.node(step.target).parent
    held_matrix = world_transforms(plan.cs, plan.angles)[step.target]
    shapes = [c.shape.moved(np.linalg.inv(held_matrix))
              for c in plan.world.colliders(plan.angles) if c.node in subtree(plan.cs, step.target)]
    relative = np.linalg.inv(frames(plan.body, plan.q)[f"{hand}_wdev"]) @ held_matrix
    plan.held = (step.target, hand, relative, shapes)
    plan.states[-1]["held"] = plan.held
    resting = {("held", support)}
    start = grip_frame(plan.body, plan.q, hand)[0]
    closed = target.width + 0.001
    _straight(plan, hand, start + (0, lift, 0), target.axis, direction, touch | resting, closed, 3)
    # out past the front of whatever held it; the body may give way
    _straight(plan, hand, start + (0, lift, 0) - direction * withdraw, target.axis, direction,
              touch, closed, 8, free_root=True)


def attempt(cs, task, start_xz, hand, fixed_stance, seed=0, body=reduced.SYNTHETIC):
    """Run the task's steps in order until one cannot be planned.

    Returns {"states", "completed", "failed": (step id, reason, detail) | None,
    "unsupported": [step ids]}.
    """
    rng = np.random.default_rng(seed)
    plan = Plan(cs, start_xz, rng, body)
    # the task says where the actor starts, not which way it faces: take a clear one
    for yaw in (0.0, pi / 2, -pi / 2, pi):
        plan.states[0]["q"][2] = yaw
        if not plan.scene().hits(plan.q):
            break
    else:
        plan.states[0]["q"][2] = 0.0
    steps = {s.id: s for s in task.steps}
    order = list(task.witness_order)
    completed, failed, unsupported = [], None, []
    for position, step_id in enumerate(order):
        step = steps[step_id]
        busy = plan.held[1] if plan.held else None
        use = hand if busy != hand else next(h for h in HANDS if h != hand)
        try:
            if step.op in ("approach", "navigate"):
                following = next((steps[i] for i in order[position + 1:]), None)
                # walking to a thing to be held is planned with the hold that follows it
                if step.op == "navigate" or following is None or \
                        following.op not in ("open", "grasp_and_remove"):
                    goal = site(cs, f"{step.target}.pose", plan.angles) \
                        if "pose" in cs.sites.get(step.target, {}) else None
                    if goal is None:
                        raise Failed("no_standing_pose")
                    q = plan.q.copy()
                    q[:2] = goal[[0, 2]]
                    plan.walk_to(q)
            elif step.op == "open":
                open_door(plan, step, use, fixed_stance, rng)
            elif step.op == "grasp_and_remove":
                grasp(plan, step, use, rng)
            else:
                unsupported = order[position:]
                break
        except Failed as failure:
            failed = (step_id, failure.reason, tuple(map(str, failure.detail)))
            break
        plan.done(step_id)
        completed.append(step_id)
    return dict(states=plan.states, completed=completed, failed=failed, unsupported=unsupported,
                hand=hand, stance="fixed" if fixed_stance else "step")


def trajectory(cs, states, trial_key, body=reduced.SYNTHETIC):
    """The planned states as the shared record. Times follow the authored nominal speeds."""
    samples, t, last, moved = [], 0.0, None, {}
    for state in states:
        q = state["q"]
        if last is not None:
            turn = [abs(state["angles"][k] - last["angles"][k]) for k in state["angles"]]
            grips = [INDEX[name] for name in reduced.GRIPS]
            t += float(max(0.02, np.hypot(*(q[:2] - last["q"][:2])) / WALK_M_S,
                           np.abs(q[grips] - last["q"][grips]).max() / GRIP_M_S,
                           np.abs(q[2:N_ROOT + len(reduced.JOINT_NAMES)]
                                  - last["q"][2:N_ROOT + len(reduced.JOINT_NAMES)]).max() / JOINT_RAD_S,
                           max(turn, default=0) / JOINT_RAD_S))
        if state["held"]:
            node, hand, relative, _ = state["held"]
            matrix = frames(body, q)[f"{hand}_wdev"] @ relative
            moved[node] = {"translation": matrix[:3, 3].tolist(), "rotation": _quaternion(matrix[:3, :3])}
        samples.append({
            "t": t,
            "roots": {"actor": {"translation": [float(q[0]), 0.0, float(q[1])],
                                "rotation": [0.0, float(np.sin(q[2] / 2)), 0.0,
                                             float(np.cos(q[2] / 2))]}},
            "joints": {**{f"actor/{name}": [float(q[i])] for name, i in INDEX.items()},
                       **{name: [float(value)] for name, value in state["angles"].items()}},
            "objects": dict(moved),
        })
        last = state
    return {"schema": "human-sim.trajectory.v1", "trial_key": trial_key, "samples": samples}


def _quaternion(r):
    """xyzw of a rotation matrix."""
    w = np.sqrt(max(0.0, 1 + np.trace(r))) / 2
    if w > 1e-6:
        q = np.array(((r[2, 1] - r[1, 2]) / (4 * w), (r[0, 2] - r[2, 0]) / (4 * w),
                      (r[1, 0] - r[0, 1]) / (4 * w), w))
    else:  # a half turn
        axis = np.sqrt(np.maximum(0.0, (np.diag(r) + 1) / 2))
        k = int(np.argmax(axis))
        axis = (r[:, k] + np.eye(3)[:, k]) / (2 * axis[k])
        q = np.array((*axis, 0.0))
    return (q / np.linalg.norm(q)).tolist()
