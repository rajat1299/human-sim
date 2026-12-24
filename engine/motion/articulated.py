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

from . import follow
from .follow import INDEX, MARGIN, N_ROOT, NEAR, SIZE

REST = np.zeros(SIZE)
REST[[INDEX["r_abd"], INDEX["l_abd"]]] = 0.12
REST[[INDEX["r_grip"], INDEX["l_grip"]]] = 0.05
OPEN_APERTURE = 0.07
WALK_M_S, JOINT_RAD_S, GRIP_M_S = 0.8, 1.2, 0.15  # authored nominal speeds, not capabilities
OPEN_ANGLE = 1.6
OPEN_ENOUGH = 1.45  # settled for when the full angle cannot be followed
GRIPPING_M = 0.01
SET_BACK_M = 0.006  # most an object is held past the grip centre: the pads reach 7 mm past it
PATH_TRIES = 6  # starting places tried facing, and as many turned, before a step is given up
LIFTS = 0.03, 0.01  # off the support before it comes out, the second where there is no room
PHI_DOOR, PHI_ITEM = 0.55, 1.4  # how far the hand may turn off the face's normal
LEVEL = 0.1  # a hand tipped more than this is tried after the level ones
FRONT = pi / 3  # likewise a hand further than this from straight ahead of the body
ARM = follow.ARM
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

    def __init__(self, world, angles, touch=(), held=None, near=()):
        self.angles, self.touch, self.held = dict(angles), set(touch), held
        self.near = set(near)  # pairs that need only `NEAR`
        if held:  # the holding arm ends at the wrist, hardly a finger's length from what it holds
            self.near.add((f"{held[1]}_fore", held[0]))
        skip = subtree(world.cs, held[0]) if held else ()
        self.floors, self.body = world.floors, world.body
        self.items = [(c.node, c.shape, c.shape.aabb()) for c in world.colliders(angles, skip)]
        self.low, self.high = np.array([b for _, _, b in self.items]).reshape(-1, 2, 3).swapaxes(0, 1)
        self.pairs = self.body.self_pairs()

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
        names = list(parts)
        low, high = np.array([parts[n].aabb() for n in names]).swapaxes(0, 1)
        near = ((low[:, None] <= self.high + margin) & (self.low <= high[:, None] + margin)).all(2)
        found = []
        for i, k in zip(*np.nonzero(near)):
            link, shape = names[i], parts[names[i]]
            node, other, _ = self.items[k]
            kind = link.split(":")[0]
            if node in self.floors and kind.endswith(("leg", "foot")):
                continue
            allowed = min(margin, NEAR) if (kind, node) in self.near else margin
            if (kind, node) in self.touch:
                if kind == "held" or self.gripping(q, kind[0], node):
                    continue
                allowed = 0.0  # a finger may not graze what the hand is not yet on
            if g.distance(shape, other) - other.error < allowed:
                found.append((link, node))
                if first:
                    return found
        pairs = self.pairs
        if self.held:  # what is carried against the rest of the body
            mine = {f"{self.held[1]}_{part}" for part in follow.HAND_PARTS}
            pairs = pairs + [(a, b) for a in names if a.startswith("held:")
                             for b in names if not b.startswith("held:") and b not in mine]
        index = {name: i for i, name in enumerate(names)}
        one, two = np.array([(index[a], index[b]) for a, b in pairs]).T
        for k in np.flatnonzero(((low[one] <= high[two]) & (low[two] <= high[one])).all(1)):
            a, b = pairs[k]
            carried = a.startswith("held:") and (b, self.held[0]) in self.near
            if g.distance(parts[a], parts[b]) < (NEAR if carried else 0.002):
                found.append((a, b))
                if first:
                    return found
        return found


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
        if main.kind == "cylinder":
            self.width, height = 2 * main.radius, main.height
            self.jaw = None
            self.depth = self.width  # along the fingers
        else:
            sizes = np.array(main.size)
            flat = min((0, 2), key=lambda i: sizes[i])
            self.width, height = float(sizes[flat]), float(sizes[1])
            self.depth = float(sizes[2 - flat])
            self.jaw = matrix[:3, flat]
        self.node = node
        self.middle, self.half = float(centre[1]), height / 2
        # a grip site on the object's end face would leave the pads half off it
        low, high = centre[1] - height / 2, centre[1] + height / 2
        if not low + 0.02 <= point[1] <= high - 0.02:
            point = np.array((point[0], centre[1], point[2]))
        self.point = point

    def heights(self, body):
        """How far below and above `point` the pads may take it, a few mm inside the limit."""
        limit = max(self.half - body.finger_radius, self.half / 2) - 0.004
        off = self.point[1] - self.middle
        return min(-limit - off, 0.0), max(limit - off, 0.0)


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
        # half steps too: an edge is easily cut between two poses that are each clear of it
        for i in range(1, 2 * n + 1):
            hit = scene.hits(a + delta * i / (2 * n))
            if hit:
                return None, hit
        return [a + delta * i / n for i in range(1, n + 1)], None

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
        # the search joins trees grown from both ends and never looks at the goal itself
        if samples is None and np.abs(q - self.q)[:N_ROOT].max() < 1e-9 \
                and not self.scene(touch).hits(q):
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
        """Walk to the root of `q` and arrive with its arms.

        A goal close against furniture is approached from further back: the path ends at
        the nearest free floor behind it, and the last step is checked with the whole body.
        Where the arms would brush something on the way, the body turns first, and where
        no turn helps they hang. They take their places before that last step.
        """
        behind = np.array((np.sin(q[2]), np.cos(q[2])))  # yaw 0 faces -z
        joints = slice(N_ROOT, N_ROOT + len(reduced.JOINT_NAMES))
        hanging = self.q.copy()
        hanging[joints] = rest(self.body)[joints]
        failure = Failed("no_floor_path")
        for back, hang in product((0.0, 0.1, 0.2, 0.3, 0.45), (False, True)):
            path = walk(self.world, self.angles, self.q[:2], q[:2] + behind * back)
            if path is None:
                continue
            saved = len(self.states)
            try:
                if hang:
                    self.arms(hanging)
                for point in path[1:]:
                    self.leg(point, q[2])
                self.turn(q[2])
                self.arms(q)
                target = self.q.copy()
                target[:2] = q[:2]
                self.move(target)
                return
            except Failed as found:
                failure = found
                del self.states[saved:]
        raise failure

    def leg(self, point, facing):
        """One straight stretch of floor, turned as it can be done."""
        turns = (None, *(facing + pi * k / 2 for k in (0, 2, 1, -1)))
        for i, turn in enumerate(turns):
            saved = len(self.states)
            try:
                if turn is not None:
                    self.turn(turn)
                target = self.q.copy()
                target[:2] = point
                self.move(target)
                return
            except Failed:
                del self.states[saved:]
                if i == len(turns) - 1:
                    raise

    def turn(self, yaw):
        """Turn on the spot, the short way round."""
        target = self.q.copy()
        target[2] += (yaw - target[2] + pi) % (2 * pi) - pi
        self.move(target)

    def arms(self, q):
        """Take each arm, then the apertures, to those of `q` where the body stands. One arm
        at a time, so that a way round can be searched for it, and a hand opens only once it
        is up and away from the thigh."""
        grips = [INDEX[name] for name in reduced.GRIPS]
        for columns in (*([INDEX["lean"]] + [INDEX[f"{h}_{n}"] for n in ARM] for h in HANDS),
                        grips):
            target = self.q.copy()
            target[columns] = q[columns]
            if np.abs(target - self.q).max() > 1e-9:
                self.move(target)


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


def _backs(far, near=0.0):
    """Steps of the way in or out, `far` first."""
    return np.linspace(far, near, int(ceil(abs(far - near) / 0.025)) + 1)


def _where(plan, node, joint=None):
    """angle -> (grip point, heading into the face) with the door there."""
    @lru_cache(maxsize=None)
    def where(angle):
        angles = {**plan.angles, joint.id: angle} if joint else plan.angles
        target = Target(plan.cs, node, angles)
        normal = _face_normal(plan.cs, node, angles)
        heading = atan2(normal[0], normal[1])
        if target.jaw is not None:  # the jaw has to lie across the two faces it takes
            square = atan2(-target.jaw[2], target.jaw[0])
            heading = square + pi * round((heading - square) / pi)
        return target.point, heading
    return where


def _rules(plan, hand, target=None, door=None, support=None, take=False):
    """What `follow.clearance` keeps apart at a layer: the allowances of `Scene.hits`.
    With `take` the target is to be held, and the forearm may come `NEAR` it."""
    mine = {f"{hand}_{part}" for part in follow.HAND_PARTS}

    def need(layer, link, node):
        if node in plan.world.floors and link.endswith(("leg", "foot")):
            return None
        if link in mine and node == target:
            return None if layer.back < 0.015 else 0.0
        if link in mine and node == door:
            return NEAR
        if take and link == f"{hand}_fore" and node == target:
            return NEAR
        if link == "held" and node == support and layer.back == 0:
            return None
        return MARGIN

    return need


def _folded(plan):
    """Both hands at the chest: how the body walks up to things."""
    return plan.tucked(plan.tucked(plan.q, "l"), "r")


def _paths(plan, hand, reach, phi, heights, before, forward):
    """Motions as [(q, layer)]: the hand in front of the body first, then a level hand, then the
    most comfortable. Turned motions are counted apart, so preferring the front rules none out.
    Tipped ones share the starting places and `PATH_TRIES` of the level ones, so where those
    fill them no tipped motion is tried.

    `before` runs from the grip back to the start; `forward(rows, ancestor)` returns
    (chain, layers) from the grip to the end.
    """
    seeds = reach.sample(before[:2], phi, heights)
    if not len(seeds):
        raise Failed("unreachable")
    back = reach.carry(seeds, np.arange(len(seeds)), before, phi)
    if len(back) < len(before):
        raise Failed("path_blocked", ("approach", f"at_{before[len(back)].back:.2f}_back"))
    rows, _, ancestor = back[-1]
    # the walk ends with the arm tucked, which needs room too
    q = np.tile(plan.tucked(reach.q, hand), (len(rows), 1))
    q[:, :N_ROOT] = rows[:, [follow.X, follow.Z, follow.YAW]]
    fits = np.flatnonzero(reach.clear(q, rows, before[-1]))
    if not len(fits):
        raise Failed("path_blocked", ("no_room_to_stand",))
    started, first = np.unique(ancestor[fits], return_index=True)
    enter = dict(zip(started.tolist(), fits[first].tolist()))  # seed -> a way in
    chain, layers = forward(seeds[started], started)

    paths = []
    for i, seed in enumerate(chain[-1][2]):
        into, out = follow.trace(back, enter[int(seed)]), follow.trace(chain, i)
        paths.append(np.vstack((into[::-1], out[1:])))
    paths = np.array(paths)
    layers = before[::-1] + layers[1:]
    turned = reach.off_front(paths, layers) > FRONT
    travel = np.abs(np.diff(paths[:, :, [follow.X, follow.Z]], axis=1)).sum((1, 2))
    comfort = paths[:, :, follow.LEAN].max(1) + travel
    tipped = np.abs(paths[:, 0, follow.PITCH]) > LEVEL
    tried = [], []  # starts, facing and turned: the one kind failing does not use up the other
    for i in np.lexsort((comfort, tipped, turned)):
        path, starts = paths[i], tried[int(turned[i])]
        start = path[0, [follow.X, follow.Z, follow.YAW]]
        if len(starts) == PATH_TRIES or any(np.abs(start - other).max() < 0.1 for other in starts):
            continue
        starts.append(start)
        samples = reach.dense(reach.smooth(path, layers), layers)
        if samples is not None:
            yield samples


def _perform(plan, hand, motions, touch=(), near=(), joint=None, held=None, resting=(),
             after=None):
    """Take the first of `motions` that the exact test clears, the body can walk to, and
    `after` can follow. `held(q)` is what `plan.held` becomes at the grasp posture `q`."""
    failure = Failed("path_blocked")
    for samples in motions:
        saved = len(plan.states), plan.held, dict(plan.angles)
        try:
            grasped = next((q for q, layer in samples if layer.held), None)
            carried = held(grasped) if held else None
            scenes, states = {}, []
            for q, layer in samples:
                angles = {**saved[2], joint.id: layer.angle} if joint else saved[2]
                holding = carried if layer.held else saved[1]
                support = resting if layer.held and layer.back == 0 else ()
                key = round(layer.angle, 6), layer.held, bool(support)
                if key not in scenes:
                    scenes[key] = Scene(plan.world, angles, {*touch, *support}, holding, near)
                hit = scenes[key].hits(q)
                if hit:
                    raise Failed("path_blocked", hit)
                states.append((q, angles, holding))
            first = states[0][0]
            plan.walk_to(plan.tucked(first, hand))
            plan.move(first, via=(plan.tucked(plan.q, hand),))
            for q, angles, holding in states[1:]:
                plan.angles, plan.held = dict(angles), holding
                plan.push(q)
            if after:
                after()
            return
        except Failed as found:
            failure = found
            del plan.states[saved[0]:]
            plan.held, plan.angles = saved[1], saved[2]
    raise failure


def _present(plan, target, hand):
    """Walk to an object the hand cannot span and put the open hand against its near face."""
    normal = _face_normal(plan.cs, target.node, plan.angles)
    hint = -np.array((normal[0], 0.0, normal[1]))
    corners = np.vstack([c.shape.points for c in plan.world.colliders(plan.angles)
                         if c.node == target.node])
    # the finger pads reach 22 mm past the grip centre: stop just short of the face
    goal = target.point - hint * (float(np.max((corners - target.point) @ -hint))
                                  + 0.022 + MARGIN + 0.002)
    heading = atan2(normal[0], normal[1])
    reach = follow.Reach(plan.body, hand, _folded(plan), plan.rng, lambda angle: (goal, heading),
                         lambda angle, held: plan.world.colliders(plan.angles),
                         _rules(plan, hand))
    before = [follow.Layer(0.0, plan.body.max_aperture, back=float(s)) for s in _backs(0.1)[::-1]]

    def stay(rows, ancestor):
        return [(rows, np.arange(len(rows)), ancestor)], before[:1]

    try:
        _perform(plan, hand, _paths(plan, hand, reach, 0.5, (-0.03, 0.03), before, stay))
    except Failed:
        pass  # the reason the task stops is the width, whether or not the hand got there


def open_door(plan, step, hand, fixed_stance):
    door = step.target
    joint = plan.world.joint_of(door)
    if joint is None:
        raise Failed("no_joint")
    handle = step.via or plan.cs.node(door).parameters.get("task.handle") or door
    target = Target(plan.cs, handle, plan.angles)
    end = min(OPEN_ANGLE, joint.limits[1])
    enough = min(OPEN_ENOUGH, end)
    if joint.initial >= enough:  # nothing to swing, and nothing done that could be claimed
        raise Failed("nothing_to_swing", (door, round(float(joint.initial), 2)))
    angles = np.linspace(joint.initial, end, int(ceil((end - joint.initial) / 0.04)) + 1)
    closed, start = target.width + 0.001, float(joint.initial)
    layer = follow.Layer
    reach = follow.Reach(
        plan.body, hand, _folded(plan), plan.rng, _where(plan, handle, joint),
        lambda angle, held: plan.world.colliders({**plan.angles, joint.id: angle}),
        _rules(plan, hand, handle, joint.child), fixed=fixed_stance)
    # close the hand, and back from there the way it came in
    before = [layer(start, closed), layer(start, OPEN_APERTURE)]
    before += [layer(start, OPEN_APERTURE, back=float(s))
               for s in _backs(0.1 + _longer(plan.body))[::-1][1:]]
    swing = [layer(start, closed)] + [layer(float(a), closed) for a in angles[1:]]

    def forward(rows, ancestor):
        chain = reach.carry(rows, ancestor, swing, PHI_DOOR)
        reached = float(swing[len(chain) - 1].angle)
        if reached < enough:
            raise Failed("cannot_follow_handle", (door, round(reached, 2)))
        # let go and back out, from as far open as that can be done
        for last in range(len(chain) - 1, -1, -2):
            angle = swing[last].angle
            if angle < enough:
                break
            out = [swing[last], layer(angle, OPEN_APERTURE)]
            out += [layer(angle, OPEN_APERTURE, back=float(s))
                    for s in _backs(0.09 + _longer(plan.body))[::-1][1:]]
            rows, _, ancestor = chain[last]
            away = reach.carry(rows, ancestor, out, PHI_DOOR)
            if len(away) == len(out):
                return chain[:last + 1] + away[1:], swing[:last + 1] + out[1:]
        raise Failed("cannot_let_go", (door, round(reached, 2)))

    heights = target.heights(plan.body)
    motions = _paths(plan, hand, reach, PHI_DOOR if target.jaw is None else 0.05, heights,
                     before, forward)
    mine = [f"{hand}_{part}" for part in follow.HAND_PARTS]
    _perform(plan, hand, motions, touch={(part, handle) for part in mine},
             near={(part, joint.child) for part in mine}, joint=joint,
             after=lambda: plan.move(plan.tucked(plan.q, hand)))


def grasp(plan, step, hand, withdraw=0.24):
    target = Target(plan.cs, step.target, plan.angles)
    if target.width > plan.body.max_aperture - 0.002:
        # still walk up and put the hand in front of it: reach and grip are separate facts
        _present(plan, target, hand)
        raise Failed("object_wider_than_hand", (step.target, round(target.width, 3)))
    node = step.target
    support = plan.cs.node(node).parent
    matrix = world_transforms(plan.cs, plan.angles)[node]
    parts = subtree(plan.cs, node)
    own = [c.shape for c in plan.world.colliders(plan.angles) if c.node in parts]
    shapes = [s.moved(np.linalg.inv(matrix)) for s in own]
    # an upright cylinder around it: what the batched test carries
    radius = max(float(np.hypot(*(s.points - target.point)[:, [0, 2]].T).max()) + s.disk + s.radius
                 for s in own)
    bounds = [s.aabb() for s in own]
    bottom, top = min(b[0][1] for b in bounds), max(b[1][1] for b in bounds)
    enclosing = radius, (top - bottom) / 2, (top + bottom) / 2 - target.point[1]
    closed = target.width + 0.001
    wide = min(plan.body.max_aperture, max(OPEN_APERTURE, target.width + 0.02))
    # On a short hand and a thick arm, the forearm's round end at the wrist is all but on the
    # object. It is then held that much nearer the fingertips.
    fore = next(c[4] for c in plan.body.capsules if c[0] == f"{hand}_fore")
    room = plan.body.grip - fore - target.depth / 2
    set_back = float(np.clip(MARGIN + 0.0015 - room, 0.0, SET_BACK_M))
    reach = follow.Reach(
        plan.body, hand, _folded(plan), plan.rng, _where(plan, node),
        lambda angle, held: plan.world.colliders(plan.angles, parts if held else ()),
        _rules(plan, hand, node, support=support, take=True), enclosing, set_back=set_back)
    layer = follow.Layer
    before = [layer(0.0, closed, held=True), layer(0.0, wide)]
    before += [layer(0.0, wide, back=float(s))
               for s in _backs(0.2 + _longer(plan.body))[::-1][1:]]
    phi = PHI_ITEM if target.jaw is None else 0.05

    def forward(rows, ancestor):
        # as high off the shelf as the arm allows under what is above it, then out
        for lift in LIFTS:
            after = [layer(0.0, closed, held=True)]
            after += [layer(0.0, closed, lift=lift * i / 2, held=True) for i in (1, 2)]
            after += [layer(0.0, closed, lift=lift, back=float(s), level=True, held=True)
                      for s in _backs(withdraw)[::-1][1:]]
            chain = reach.carry(rows, ancestor, after, phi)
            if len(chain) == len(after):
                return chain, after
        raise Failed("cannot_withdraw", (node, f"at_{after[len(chain)].back:.2f}_back"))

    def held(q):
        relative = np.linalg.inv(frames(plan.body, q)[f"{hand}_wdev"]) @ matrix
        return node, hand, relative, shapes

    motions = _paths(plan, hand, reach, phi, target.heights(plan.body), before, forward)
    _perform(plan, hand, motions, touch={(f"{hand}_{part}", node) for part in follow.HAND_PARTS},
             near={(f"{hand}_fore", node)}, held=held, resting={("held", support)})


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
                open_door(plan, step, use, fixed_stance)
            elif step.op == "grasp_and_remove":
                grasp(plan, step, use)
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
