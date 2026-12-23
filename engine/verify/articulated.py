"""Verify a reduced-body trajectory against primary scene geometry, without the planner.

The pose chain is recomputed here from the human record and motion is taken as linear
between samples. Body capsules and carried objects are swept continuously against the
scene and each other (chain neighbours excepted), and a moving door against the scene.
Step completion is derived from the geometry; the trajectory cannot claim it.

Geometry and kinematics only: no balance, gait, forces (beyond a two-pad friction bound on
a held object) or gaze direction. "Within reach" is a distance, not a path.
"""
from math import atan2, cos, dist, sin

import numpy as np

from engine.humans import reduced as body
from world import geometry as g
from world.frames import mat
from world.scene import (UNCERTAIN, _enclosures, colliders, first_blocker, site, subtree,
                         sweep_joint, world_transforms)

# Declared check settings. Authored, not measured.
OPEN_MIN_RAD = 1.4  # a door counts as open from here
HOLD_TOLERANCE_M = 0.012  # drift of the grip on the handle between samples
CENTRED_M = 0.002  # object centre off the mid-plane between the pads
APERTURE_PLAY_M = 0.0015  # pads this much wider than the object still count as on it
JAW_TOLERANCE = 0.09  # |cos| between jaw and object axis
MAX_ROOT_M_S, MAX_JOINT_RAD_S, MAX_GRIP_M_S = 1.0, 1.6, 0.2
FINGER_CONTACT_M = 0.004  # finger pads may overlap a held surface by this much
FLOOR_CONTACT_M = 0.003
PRESENTED_M = 0.03  # grip centre to object surface: the hand is there
RESTING_M = 0.001  # what an object may keep touching as it is lifted
VISIBLE_FRACTION = 0.5  # of the sight lines to an observed object
GRAVITY = 9.81
HAND_PARTS = ("palm", "thumb", "finger")


def _rotation(axis, angle):
    x, y, z = axis
    c, s, v = cos(angle), sin(angle), 1 - cos(angle)
    return np.array(((c + x * x * v, x * y * v - z * s, x * z * v + y * s),
                     (y * x * v + z * s, c + y * y * v, y * z * v - x * s),
                     (z * x * v - y * s, z * y * v + x * s, c + z * z * v)))


def _chain(pose):
    """Frame name -> (rotation, position) for {"x", "z", "yaw", joint: value}."""
    out = {"root": (_rotation((0, 1, 0), pose["yaw"]), np.array((pose["x"], 0.0, pose["z"])))}
    for name, parent, offset, axis, _ in body.JOINTS:
        r, p = out[parent]
        out[name] = (r @ _rotation(axis, pose[name]), p + r @ offset)
    return out


def _levers():
    """(frame, joint) -> how far a frame origin can be from a joint that moves it."""
    parents = {name: (parent, float(np.linalg.norm(offset)))
               for name, parent, offset, _, _ in body.JOINTS}
    out = {}
    for frame in parents:
        node, length = frame, 0.0
        while node != "root":
            out[frame, node] = length
            node, step = parents[node][0], parents[node][1]
            length += step
        out[frame, "yaw"] = length
    out["root", "yaw"] = 0.0
    return out


_RANK = {"pass": 1, "unknown": 2, "fail": 3}


LEVERS = _levers()


def _read(sample, joint_ids, scene_joints):
    root = sample["roots"]["actor"]
    qx, qy, qz, qw = root["rotation"]
    if abs(qx) > 1e-9 or abs(qz) > 1e-9 or abs(root["translation"][1]) > 1e-9:
        raise ValueError("the reduced body stands upright on the floor")
    pose = {"x": root["translation"][0], "z": root["translation"][2], "yaw": 2 * atan2(qy, qw)}
    joints = sample["joints"]
    if set(joints) != {f"actor/{n}" for n in joint_ids} | set(scene_joints):
        raise ValueError("sample does not give every joint")
    for name in joint_ids:
        pose[name], = joints[f"actor/{name}"]
    angles = {name: joints[name][0] for name in scene_joints}
    return pose, angles


def _matrix(transform):
    x, y, z, w = transform["rotation"]
    m = np.eye(4)
    m[:3, :3] = ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
                 (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
                 (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))
    m[:3, 3] = transform["translation"]
    return m


def _homogeneous(rp):
    m = np.eye(4)
    m[:3, :3], m[:3, 3] = rp
    return m


class _Interval:
    """Linear motion between two samples, as swept capsules."""

    def __init__(self, a, b):
        delta = (b["yaw"] - a["yaw"] + np.pi) % (2 * np.pi) - np.pi  # turn the short way
        self.a, self.b = a, {**b, "yaw": a["yaw"] + delta}
        self.shift = float(np.hypot(b["x"] - a["x"], b["z"] - a["z"]))
        self._cache = {}

    def pose(self, u):
        return {k: v + (self.b[k] - v) * u for k, v in self.a.items()}

    def frames(self, u):
        if u not in self._cache:
            self._cache[u] = _chain(self.pose(u))
        return self._cache[u]

    def speed(self, frame, reach):
        """Largest travel, over the whole interval, of a point `reach` from `frame`."""
        total = self.shift
        for (moved, joint), lever in LEVERS.items():
            if moved == frame:
                total += abs(self.b[joint] - self.a[joint]) * (lever + reach)
        if frame == "root":
            total += abs(self.b["yaw"] - self.a["yaw"]) * reach
        return total

    def capsule(self, frame, end_a, end_b, radius, widen=None):
        def at(u):
            r, p = self.frames(u)[frame]
            ends = [np.array(end_a, float), np.array(end_b, float)]
            if widen is not None:  # a finger pad follows its aperture
                grip, sides = widen
                offset = self.pose(u)[grip] / 2 + body.FINGER_RADIUS_M
                for point, side in zip(ends, sides):
                    point[0] = side * offset
            return g.capsule(p + r @ ends[0], p + r @ ends[1], radius)

        reach = max(np.linalg.norm(end_a), np.linalg.norm(end_b)) + radius
        extra = 0.0
        if widen is not None:
            reach += body.MAX_APERTURE_M / 2
            extra = abs(self.b[widen[0]] - self.a[widen[0]]) / 2
        speed = self.speed(frame, reach) + extra
        return g.Motion(at, lambda u0, u1: speed * (u1 - u0) / 2)

    def links(self):
        out = {}
        for link, frame, end_a, end_b, radius in body.shapes(dict.fromkeys(body.GRIPS, 0.0)):
            hand, _, part = link.partition("_")
            widen = None
            if part in HAND_PARTS:
                sides = {"palm": (-1, 1), "thumb": (-1, -1), "finger": (1, 1)}[part]
                widen = (f"{hand}_grip", sides)
            out[link] = self.capsule(frame, end_a, end_b, radius, widen)
        return out

    def carried(self, frame, shape, relative):
        """A held shape given in the object frame, moving with the hand frame."""
        def at(u):
            return shape.moved(_homogeneous(self.frames(u)[frame]) @ relative)

        reach = float(np.linalg.norm(relative[:3, 3])) + shape.max_radius()
        speed = self.speed(frame, reach)
        return g.Motion(at, lambda u0, u1: speed * (u1 - u0) / 2)


def _overlap(motion, other_low, other_high):
    low, high = motion.swept_aabb()
    return not ((low > other_high).any() or (other_low > high).any())


class _Run:
    def __init__(self, record, cs, task, trajectory):
        self.cs, self.task = cs, task
        self.scene_joints = {j.id: j for j in cs.scene.joints}
        ids = [n for n in body.JOINT_NAMES] + list(body.GRIPS)
        samples = trajectory["samples"]
        self.times = [s["t"] for s in samples]
        # nothing here checks these, so a record that claims them is not certified
        claimed = sorted({k for s in samples for k, v in s.items()
                          if k not in ("t", "roots", "joints", "objects") and v})
        if claimed or any(set(s["roots"]) != {"actor"} for s in samples):
            raise ValueError(f"unverified sample fields {claimed}")
        if len(samples) < 1 or self.times[0] != 0 or any(b <= a for a, b in
                                                        zip(self.times, self.times[1:])):
            raise ValueError("times must start at zero and increase")
        self.poses, self.angles = zip(*(_read(s, ids, self.scene_joints) for s in samples))
        self.objects = [s.get("objects") or {} for s in samples]
        self.record = record
        self.found = {}  # predicate -> (status, reason, ids, time, measured, threshold, units)
        # moving parts are swept from angle zero, whatever the scene starts them at
        self._colliders = colliders(cs, {name: 0.0 for name in self.scene_joints})
        self._zero = world_transforms(cs, {name: 0.0 for name in self.scene_joints})
        self._transforms = world_transforms(cs)
        self.held = self._holds()  # node -> (first sample, hand, relative)

    def note(self, predicate, status, reason, ids, index, measured=None, threshold=None,
             units="boolean"):
        """Keep the worst thing seen for each predicate, and the first of that rank."""
        current = self.found.get(predicate)
        if current is None or _RANK[status] > _RANK[current[0]]:
            self.found[predicate] = (status, reason, list(ids), self.times[index], measured,
                                     threshold, units)

    def grip(self, pose, hand):
        r, p = _chain(pose)[f"{hand}_wdev"]
        return p + r @ (0, -body.GRIP_M, 0), r

    def target(self, node, angles):
        """(centre, axis, width, half height, jaw axis, depth) from the node's own geometry."""
        transforms = world_transforms(self.cs, angles)
        parts = [self.cs.assets[n] for n in self.cs.node(node).collision]
        main = next((p for p in parts if p.kind == "cylinder"), None) or \
            max(parts, key=lambda p: np.prod(p.size or (0, 0, 0)))
        matrix = transforms[node] @ mat(main.transform)
        if main.kind == "cylinder":
            width, height, jaw, depth = 2 * main.radius, main.height, None, 0.0
        else:
            flat = 0 if main.size[0] <= main.size[2] else 2
            width, height, jaw = main.size[flat], main.size[1], matrix[:3, flat]
            depth = main.size[2 - flat]
        return matrix[:3, 3], matrix[:3, 1], width, height / 2, jaw, depth

    def too_wide_every_way(self, node):
        """True only when no two opposite sides of any part fit between the pads."""
        def spans(shape):
            if shape.kind == "box":
                return shape.size
            if shape.kind == "cylinder":
                return (2 * shape.radius, shape.height)
            return (0.0,)  # a mesh: nothing is proven
        return all(min(spans(self.cs.assets[n])) > body.MAX_APERTURE_M
                   for n in self.cs.node(node).collision)

    def holds(self, pose, angles, node, hand):
        """Are the pads of `hand` on two opposite sides of `node`? (ok, reason, measured, limit)."""
        centre, axis, width, half, jaw, depth = self.target(node, angles)
        point, r = self.grip(pose, hand)
        offset = centre - point
        ahead = -r[:, 1] - axis * (-r[:, 1] @ axis)
        ahead /= np.linalg.norm(ahead) or 1.0
        along, sideways, forward = offset @ axis, offset @ r[:, 0], offset @ ahead
        aperture = pose[f"{hand}_grip"]
        if width > body.MAX_APERTURE_M:
            return False, "object_wider_than_hand", width, body.MAX_APERTURE_M
        if abs(sideways) > CENTRED_M:
            return False, "grip_off_centre", abs(sideways), CENTRED_M
        # the finger pads end 12 mm past the grip centre
        if not -(depth / 2 + 0.01) <= forward <= depth / 2 + 0.012:
            return False, "grip_off_object", abs(forward), depth / 2 + 0.012
        if abs(along) > half - body.FINGER_RADIUS_M:
            return False, "grip_past_object_end", abs(along), half - body.FINGER_RADIUS_M
        if abs(r[:, 0] @ axis) > JAW_TOLERANCE or (jaw is not None and abs(r[:, 0] @ jaw) < 0.995):
            return False, "jaw_not_across_object", abs(r[:, 0] @ axis), JAW_TOLERANCE
        if not width - 0.001 <= aperture <= width + APERTURE_PLAY_M:
            return False, "pads_not_on_object", aperture, width
        return True, "held", abs(sideways), CENTRED_M

    def movable(self, node):
        """Only a loose thing the task picks up may leave its place."""
        entry = self.cs.node(node)
        return ("graspable" in entry.roles and "rests" in entry.roles
                and all(j.child != node for j in self.cs.scene.joints)
                and any(s.op == "grasp_and_remove" and s.target == node for s in self.task.steps))

    def _holds(self):
        """Every object the trajectory moves must be picked up first and then stay rigid."""
        held = {}
        for index, objects in enumerate(self.objects):
            if held.keys() - objects.keys():
                raise ValueError("a moved object vanished from the record")
            for node, transform in objects.items():
                matrix = _matrix(transform)
                pose = self.poses[index]
                if node not in held:
                    if not self.movable(node):
                        self.note("object_motion", "fail", "not_a_loose_object", [node], index)
                    if not np.allclose(matrix, self._transforms[node], atol=1e-6):
                        self.note("object_motion", "fail", "moved_before_grasp", [node], index)
                    hand = min(("r", "l"), key=lambda h: dist(
                        self.grip(pose, h)[0], self.target(node, self.angles[index])[0]))
                    ok, reason, measured, limit = self.holds(pose, self.angles[index], node, hand)
                    self.note("grasp_geometry", "pass" if ok else "fail", reason, [node], index,
                              float(measured), float(limit), "m")
                    relative = np.linalg.inv(_homogeneous(_chain(pose)[f"{hand}_wdev"])) @ matrix
                    held[node] = (index, hand, relative)
                else:
                    first, hand, relative = held[node]
                    expected = _homogeneous(_chain(pose)[f"{hand}_wdev"]) @ relative
                    closed = abs(pose[f"{hand}_grip"] - self.poses[first][f"{hand}_grip"]) < 1e-9
                    if not np.allclose(matrix, expected, atol=1e-6) or not closed:
                        self.note("object_motion", "fail", "left_the_hand", [node], index)
        return held

    def limits(self):
        for i, pose in enumerate(self.poses):
            for name, (low, high) in self.record.envelopes.items():
                if not low - 1e-9 <= pose[name] <= high + 1e-9:
                    self.note("joint_limits", "fail", "outside_envelope", [name], i, pose[name],
                              low if pose[name] < low else high, "rad")
            for name in body.GRIPS:
                if not -1e-9 <= pose[name] <= body.MAX_APERTURE_M + 1e-9:
                    self.note("joint_limits", "fail", "aperture", [name], i, pose[name],
                              body.MAX_APERTURE_M, "m")
            for name, joint in self.scene_joints.items():
                if not joint.limits[0] - 1e-9 <= self.angles[i][name] <= joint.limits[1] + 1e-9:
                    self.note("joint_limits", "fail", "scene_joint", [name], i)
        for i in range(1, len(self.poses)):
            a, b = self.poses[i - 1], self.poses[i]
            dt = self.times[i] - self.times[i - 1]
            rates = (
                ("root_speed", np.hypot(b["x"] - a["x"], b["z"] - a["z"]), MAX_ROOT_M_S, "m/s"),
                # yaw may take the short way round; a limited joint cannot
                ("joint_speed", max(
                    abs((b["yaw"] - a["yaw"] + np.pi) % (2 * np.pi) - np.pi),
                    *(abs(b[n] - a[n]) for n in body.JOINT_NAMES),
                    *(abs(self.angles[i][n] - self.angles[i - 1][n]) for n in self.scene_joints),
                    0.0), MAX_JOINT_RAD_S, "rad/s"),
                ("grip_speed", max(abs(b[n] - a[n]) for n in body.GRIPS), MAX_GRIP_M_S, "m/s"))
            for reason, travel, limit, units in rates:
                if travel / dt > limit + 1e-9:
                    self.note("speed", "fail", reason, ["actor"], i, float(travel / dt), limit, units)

    def start(self):
        """The scene is as compiled and the actor stands where the task says."""
        if self.objects[0] or any(self.angles[0][n] != j.initial for n, j in self.scene_joints.items()):
            self.note("initial_state", "fail", "scene_already_changed", ["scene"], 0)
        actors = {a.id for a in self.task.actors}
        for fact in self.task.initial:
            subject, _, predicate = fact.partition(".")
            if predicate.startswith("at_") and subject in actors:
                place = predicate[3:]
                if "pose" not in self.cs.sites.get(place, {}):
                    self.note("initial_state", "unknown", "place_has_no_pose", [place], 0)
                    continue
                at = site(self.cs, f"{place}.pose")
                off = float(np.hypot(self.poses[0]["x"] - at[0], self.poses[0]["z"] - at[2]))
                if off > 0.05:
                    self.note("initial_state", "fail", "not_at_entry", [place], 0, off, 0.05, "m")

    def handle_of(self, node):
        return next((s.via for s in self.task.steps if s.target == node and s.via),
                    self.cs.node(node).parameters.get("task.handle"))

    def door_motion(self):
        """A scene joint moves only while a hand holds its handle, at one place on it."""
        for i in range(1, len(self.poses)):
            for name, joint in self.scene_joints.items():
                if abs(self.angles[i][name] - self.angles[i - 1][name]) < 1e-12:
                    continue
                handle = self.handle_of(joint.child)
                if handle is None:
                    self.note("door_motion", "fail", "no_handle", [name], i)
                    continue
                middle = {k: (self.poses[i - 1][k] + v) / 2 for k, v in self.poses[i].items()}
                angle = {**self.angles[i], name: (self.angles[i - 1][name] + self.angles[i][name]) / 2}
                moments = ((self.poses[i - 1], self.angles[i - 1]), (middle, angle),
                           (self.poses[i], self.angles[i]))
                drift = np.inf
                for hand in ("r", "l"):
                    local = [(np.linalg.inv(world_transforms(self.cs, q)[handle])
                              @ (*self.grip(p, hand)[0], 1))[:3] for p, q in moments]
                    slid = max(dist(local[0], x) for x in local[1:])
                    if slid <= HOLD_TOLERANCE_M and all(
                            self.holds(p, q, handle, hand)[0] for p, q in (moments[0], moments[2])):
                        break
                    drift = min(drift, slid)
                else:
                    self.note("door_motion", "fail", "moved_without_a_grip", [name, handle], i,
                              float(drift), HOLD_TOLERANCE_M, "m")

    def gripped(self, i):
        """(link, node) pairs where finger pads may rest during the interval ending at i."""
        out = set()
        nodes = {s.via or s.target for s in self.task.steps} | {s.target for s in self.task.steps}
        for node in nodes:
            if "graspable" not in self.cs.node(node).roles:
                continue
            for k in (i - 1, i):
                shapes = [c.shape for c in colliders(self.cs, self.angles[k], nodes={node})]
                for hand in ("r", "l"):
                    point = g.sphere(self.grip(self.poses[k], hand)[0], 0)
                    if any(g.distance(point, s) <= HOLD_TOLERANCE_M for s in shapes):
                        out |= {(f"{hand}_{part}", node) for part in HAND_PARTS}
        return out

    def _sweep(self, motion, other, depth, predicate, ids, i):
        result = g.sweep(motion, other, 0.0, () if depth is None else (g.Window(0, 1, depth),))
        if result.status != "clear":
            self.note(predicate, "fail" if result.status == "hit" else "unknown", result.reason,
                      ids, i, result.clearance, 0.0, "m")

    def sweeps(self):
        carried_by = {n: j.id for j in self.cs.scene.joints for n in subtree(self.cs, j.child)}
        floors = {n.id for n in self.cs.scene.nodes if "floor" in n.roles}
        boxes = [c.shape.aabb() for c in self._colliders]
        open_surfaces = [c for c in self._colliders if not c.solid]
        parts = {node: subtree(self.cs, node) for node in self.held}
        # what each held object already touches where it lies
        resting = {node: {o.node for o in self._colliders if o.node not in parts[node]
                          and any(g.distance(c.shape, o.shape) <= RESTING_M
                                  for c in self._colliders if c.node in parts[node])}
                   for node in self.held}
        hinges = {}
        for joint in self.cs.scene.joints:
            parent = self._transforms[joint.parent]
            hinges[joint.id] = (parent[:3, :3] @ joint.pivot + parent[:3, 3], parent[:3, :3] @ joint.axis,
                                self.cs.joint_kinds[joint.id])
        count = len(self.poses)
        for i in range(1, count) if count > 1 else [0]:
            before = max(i - 1, 0)
            interval = _Interval(self.poses[before], self.poses[i])
            links = interval.links()
            held = {node: h for node, h in self.held.items() if h[0] <= before}
            carried = {}  # motion name -> (held node, hand, motion)
            for node, (_, hand, relative) in held.items():
                inverse = np.linalg.inv(self._zero[node])
                for n, c in enumerate(x for x in self._colliders if x.node in parts[node]):
                    carried[f"{node}:{n}"] = (node, hand, interval.carried(
                        f"{hand}_wdev", c.shape.moved(inverse), relative))
            gone = set().union(*(parts[node] for node in held)) if held else set()
            allowed = self.gripped(i) if i else set()
            moving = [(link, None, m) for link, m in links.items()]
            moving += [(node, node, m) for node, _, m in carried.values()]
            for c, box in zip(self._colliders, boxes):
                if c.node in gone:
                    continue
                joint = carried_by.get(c.node)
                if joint is None:
                    other = g.static(c.shape)
                else:
                    pivot, axis, kind = hinges[joint]
                    q0, q1 = self.angles[before][joint], self.angles[i][joint]
                    if q0 == q1 == 0:
                        other = g.static(c.shape)
                    elif kind == "revolute":
                        other = g.hinge(c.shape, pivot, axis, q0, q1)
                    else:
                        other = g.slide(c.shape, axis, q0, q1)
                    box = other.swept_aabb()
                for name, object_of, motion in moving:
                    if not _overlap(motion, *box):
                        continue
                    depth = None
                    if object_of is None:
                        if (name, c.node) in allowed:
                            depth = FINGER_CONTACT_M
                        elif c.node in floors and name.endswith(("leg", "foot")):
                            depth = FLOOR_CONTACT_M
                    elif c.node in resting[object_of]:
                        depth = RESTING_M
                    self._sweep(motion, other, depth, "collision", [name, c.node], i)
            if open_surfaces:  # a proxy wholly inside a shell crosses none of its triangles
                for name, object_of, motion in moving:
                    for node_id, _, state in _enclosures(
                            self.cs, self.angles[i], motion.at(0).points.mean(0),
                            motion.swept_aabb(), open_surfaces):
                        if node_id not in gone:
                            self.note("collision", "fail" if state == "inside" else "unknown",
                                      "enclosed", [name, node_id], i)
            pairs = [(a, links[a], b, links[b]) for a, b in body.self_pairs()]
            for name, (node, hand, motion) in carried.items():
                pads = {f"{hand}_{part}" for part in HAND_PARTS}
                pairs += [(node, motion, link, m) for link, m in links.items() if link not in pads]
                pairs += [(node, motion, other, m) for key, (other, _, m) in carried.items()
                          if other != node and key > name]
            for a, first, b, second in pairs:
                if _overlap(first, *second.swept_aabb()):
                    self._sweep(first, second, None, "self_collision", [a, b], i)
        for element in self.cs.missing_elements:
            self.note("collision", "unknown", "element_not_converted", [element], 0)
        self.swings(set().union(*parts.values()) if parts else set())

    def swings(self, carried_away):
        """The moving part itself, over the range it covered, against the scene."""
        rest = {name: j.initial for name, j in self.scene_joints.items()}
        for name in self.scene_joints:
            values = [a[name] for a in self.angles]
            if min(values) == max(values):
                continue
            _, found = sweep_joint(self.cs, name, min(values), max(values), q=rest)
            for _, contact in found:
                if contact.node not in carried_away:
                    self.note("collision",
                              "fail" if contact.result.status == "hit" else "unknown",
                              contact.result.reason or "swing", [name, contact.node],
                              len(self.times) - 1)

    # steps

    def reaches(self, i, node, angles):
        """Is any part of `node` within arm's length of a shoulder?"""
        shapes = [c.shape for c in colliders(self.cs, angles, nodes={node})]
        frames = _chain(self.poses[i])
        return any(g.distance(g.sphere(frames[f"{h}_flex"][1], 0), s) <= body.ARM_REACH_M
                   for h in ("r", "l") for s in shapes)

    def mounted_in(self, node):
        """The support of `node` and what that is built into."""
        nodes = {n.id: n for n in self.cs.scene.nodes}
        out = set()
        while (node := nodes[node].parent) is not None:
            out.add(node)
        return out

    def removed(self, node):
        """(grasp sample, first sample clear of the volume it was kept in) or None."""
        start, hand, relative = self.held[node]
        inverse = np.linalg.inv(self._zero[node])
        own = [c.shape.moved(inverse) for c in self._colliders if c.node in subtree(self.cs, node)]
        kept = [c.shape.aabb() for c in self._colliders if c.node in self.mounted_in(node)]
        low = np.min([b[0] for b in kept], axis=0) if kept else None
        high = np.max([b[1] for b in kept], axis=0) if kept else None
        rest = self._transforms[node][:3, 3]
        for i in range(start, len(self.poses)):
            matrix = _homogeneous(_chain(self.poses[i])[f"{hand}_wdev"]) @ relative
            if dist(matrix[:3, 3], rest) < 0.02:
                continue
            boxes = [s.moved(matrix).aabb() for s in own]
            if not kept or all(
                    ((a > high + 0.002) | (b < low - 0.002)).any() for a, b in boxes):
                return start, i
        return None

    def happened(self, step, after):
        """(start sample, done sample, how) of a step, or the reason the motion does not do it.

        Walking steps only count from `after`, the sample at which the steps before them are done.
        """
        if step.op in ("approach", "navigate"):
            node = step.target
            if step.op == "navigate" or not self.cs.node(node).collision:
                if "pose" not in self.cs.sites.get(node, {}):
                    return "no_standing_pose"
                at = site(self.cs, f"{node}.pose")
                for i, pose in enumerate(self.poses[after:], after):
                    if np.hypot(pose["x"] - at[0], pose["z"] - at[2]) <= 0.1:
                        return i, i, "at_pose"
                return "not_reached"
            for i in range(after, len(self.poses)):
                if self.reaches(i, node, self.angles[i]):
                    return i, i, "within_arm_length"
            return "not_reached"
        if step.op == "open":
            joint = next((n for n, j in self.scene_joints.items() if j.child == step.target), None)
            if joint is None:
                return "no_joint"
            values = [a[joint] for a in self.angles]
            done = next((i for i, v in enumerate(values) if v >= OPEN_MIN_RAD), None)
            if done is None:
                return "not_opened"
            start = next((i for i, v in enumerate(values) if v != values[0]), done)
            return max(start - 1, 0), done, "open"
        if step.op == "grasp_and_remove":
            node = step.target
            if self.too_wide_every_way(node):
                return "object_wider_than_hand"  # no two opposite sides fit between the pads
            if self.target(node, self.angles[0])[2] > body.MAX_APERTURE_M:
                return "only_a_vertical_grip_could_fit_and_none_is_modelled"
            if node not in self.held:
                return "never_grasped"
            found = self.removed(node)
            return (*found, "removed") if found else "not_removed"
        return "op_not_implemented"

    def steps(self):
        out, times = [], {}
        order = {s.id: s for s in self.task.steps}
        for step in (order[i] for i in self.task.witness_order):
            name = f"step:{step.id}"
            missing = [d for d in step.after if d not in times]
            if missing:
                out.append((name, "unknown", "waits_for_" + "_".join(missing), 0))
                continue
            result = self.happened(step, max((times[d] for d in step.after), default=0))
            if isinstance(result, str):
                status = "unknown"
                if result == "object_wider_than_hand":
                    status = "fail"
                    out.append(self.presented(step))
                out.append((name, status, result, 0))
                continue
            start, done, how = result
            late = [d for d in step.after if times[d] > start]
            # walking up to something is part of the reach that ends the approach
            if step.op in ("open", "grasp_and_remove"):
                late = [d for d in late if not (order[d].op == "approach" and times[d] <= done)]
            if late:
                out.append((name, "fail", "before_" + "_".join(late), done))
                continue
            times[step.id] = done
            if step.op == "grasp_and_remove":
                self.grasp_checks(step, self.held[step.target][0])
            out.append((name, "pass", how, done))
        return out

    def presented(self, step):
        """For a grip that cannot exist: did the hand get to the object all the same?"""
        for i, pose in enumerate(self.poses):
            shapes = [c.shape for c in colliders(self.cs, self.angles[i], nodes={step.target})]
            for hand in ("r", "l"):
                point = g.sphere(self.grip(pose, hand)[0], 0)
                if any(g.distance(point, s) <= PRESENTED_M for s in shapes):
                    return (f"hand_at:{step.id}", "pass", "hand_reaches_object", i)
        return (f"hand_at:{step.id}", "unknown", "not_reached", 0)

    def grasp_checks(self, step, index):
        node = step.target
        params = self.cs.node(node).parameters
        force = (self.record.strength_curves or {}).get("grip_force_n")
        missing = [name for name, value in (("mass_kg", params.get("mass_kg")),
                                            ("friction", params.get("friction")),
                                            ("grip_force_n", force)) if value is None]
        if missing:
            self.note("grasp_force", "unknown", "missing_" + "_".join(missing), [node], index)
        else:
            need = params["mass_kg"] * GRAVITY / (2 * params["friction"]) if params["friction"] else np.inf
            have = force[0][1]
            self.note("grasp_force", "pass" if need <= have else "fail", "two_pad_friction_bound",
                      [node], index, float(min(need, 1e9)), float(have), "N")
        if node in step.observe:
            self.sight(node, index)

    def sight(self, node, index):
        """Lines from the eye to the middle, ends and sides of the object."""
        pose, angles = self.poses[index], self.angles[index]
        r, p = _chain(pose)[body.EYE[0]]
        eye = p + r @ body.EYE[1]
        centre, axis, width, half, _, _ = self.target(node, angles)
        side = np.cross(axis, centre - eye)
        side /= np.linalg.norm(side) or 1.0
        points = [centre] + [centre + v for v in (axis * half * 0.9, -axis * half * 0.9,
                                                  side * width * 0.45, -side * width * 0.45)]
        seen, blockers = 0, []
        for point in points:
            blocker = first_blocker(self.cs, eye, point, q=angles, ignore={node})
            if blocker == UNCERTAIN:
                self.note("visibility", "unknown", "scene_incomplete", [node], index)
                return
            seen += blocker is None
            blockers += [blocker] if blocker else []
        fraction = seen / len(points)
        status = "pass" if fraction >= VISIBLE_FRACTION else "fail" if not seen else "unknown"
        self.note("visibility", status,
                  {"pass": "in_view", "fail": "occluded", "unknown": "partly_occluded"}[status],
                  [node, *sorted(set(blockers))], index, fraction, VISIBLE_FRACTION, "1")

    def goals(self):
        """Do the task's goals hold at the end? Anything not shown is named."""
        pose, angles = self.poses[-1], self.angles[-1]
        unmet = []
        for goal in self.task.goals:
            subject, _, predicate = goal.partition(".")
            joint = next((n for n, j in self.scene_joints.items() if j.child == subject), None)
            if predicate == "open" and joint and angles[joint] >= OPEN_MIN_RAD:
                continue
            if predicate == "closed" and joint and abs(angles[joint]) <= 0.01:
                continue
            if predicate.startswith("holding_") and predicate[8:] in self.held:
                continue
            if predicate.startswith("at_") and "pose" in self.cs.sites.get(predicate[3:], {}):
                at = site(self.cs, f"{predicate[3:]}.pose")
                if np.hypot(pose["x"] - at[0], pose["z"] - at[2]) <= 0.1:
                    continue
            unmet.append(goal)
        return unmet


def _check(predicate, status, reason, ids, t, measured=None, threshold=None, units="boolean"):
    return dict(predicate=predicate, status=status, reason=reason, involved_ids=ids,
                interval=(0.0, float(t)), measured=None if measured is None else float(measured),
                threshold=None if threshold is None else float(threshold), units=units,
                margin=None)


def verify(record, cs, task, trajectory):
    """{"status", "checks"} for a contracts.Human on a compiled scene and task."""
    try:
        run = _Run(record, cs, task, trajectory)
        run.limits()
        run.start()
        run.door_motion()
        run.sweeps()
        steps = run.steps()
        unmet = run.goals()
    except (ValueError, KeyError, TypeError, IndexError, StopIteration, ArithmeticError) as exc:
        return {"status": "error", "checks": [_check("record", "error", str(exc) or type(exc).__name__,
                                                     ["actor"], 0)]}
    checks = []
    end = run.times[-1]
    still = len(run.times) == 1
    for name in ("initial_state", "joint_limits", "speed", "collision", "self_collision",
                 "door_motion", "object_motion"):
        found = run.found.get(name)
        checks.append(_check(name, *found) if found else
                      _check(name, "pass", "nothing_moved" if still else "verified", ["actor"], end))
    # these exist only where something was computed
    checks += [_check(name, *run.found[name])
               for name in ("grasp_geometry", "grasp_force", "visibility") if name in run.found]
    for predicate, status, reason, index in steps:
        checks.append(_check(predicate, status, reason, ["actor"], run.times[index]))
    checks.append(_check("goals", "unknown", "not_shown:" + ",".join(unmet), ["actor"], end) if unmet
                  else _check("goals", "pass", "hold_at_the_end", ["actor"], end))
    for invariant in task.invariants:
        if invariant != "allowed_contacts_only":  # that one is the two collision checks
            checks.append(_check(invariant, "unknown", "invariant_not_checked", ["actor"], end))
    ranks = {c["status"] for c in checks}
    status = "fail" if "fail" in ranks else "unknown" if "unknown" in ranks else "pass"
    return {"status": status, "checks": checks}
