"""Verify a reduced-body trajectory against primary scene geometry, without the planner.

The pose chain is recomputed here from the human record and motion is taken as linear
between samples. In each interval everything that moves (body capsules, held objects, scene
parts on a joint) is swept against everything else, moving or not. Step completion is derived
from the geometry; the trajectory cannot claim it. A collision pass lists what was swept.

Geometry and kinematics only: no balance, gait, forces (beyond a two-pad friction bound on
a held object) or visibility (the body's own occlusion, facing and gaze are not modelled).
"Within reach" is a distance with a clear straight line, not a planned path.
"""
from math import atan2, cos, dist, sin

import numpy as np

from engine.humans import reduced
from world import geometry as g
from world.frames import mat
from world.scene import (CONTACT_TOLERANCE, _enclosures, colliders, first_blocker, site,
                         subtree, world_transforms)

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
MIN_PAD_OVERLAP_M = 0.005  # of each finger's inner face along the object
TOUCH_M = 0.001  # a finger this near the surface is on it
FINGERS_ALONG_AXIS = 0.17  # |cos| beyond which a side grip is not modelled: about 10 degrees
WIDE = "wider_than_one_hand_opens"
# a step is not shown by a motion that broke one of these first
MOTION = ("initial_state", "joint_limits", "speed", "collision", "self_collision")
GRAVITY = 9.81
HAND_PARTS = ("palm", "thumb", "finger")


def _rotation(axis, angle):
    x, y, z = axis
    c, s, v = cos(angle), sin(angle), 1 - cos(angle)
    return np.array(((c + x * x * v, x * y * v - z * s, x * z * v + y * s),
                     (y * x * v + z * s, c + y * y * v, y * z * v - x * s),
                     (z * x * v - y * s, z * y * v + x * s, c + z * z * v)))


def _chain(body, pose):
    """Frame name -> (rotation, position) for {"x", "z", "yaw", joint: value}."""
    out = {"root": (_rotation((0, 1, 0), pose["yaw"]), np.array((pose["x"], 0.0, pose["z"])))}
    for name, parent, offset, axis, _ in body.joints:
        r, p = out[parent]
        out[name] = (r @ _rotation(axis, pose[name]), p + r @ offset)
    return out


def _levers(body):
    """(frame, joint) -> how far a frame origin can be from a joint that moves it."""
    parents = {name: (parent, float(np.linalg.norm(offset)))
               for name, parent, offset, _, _ in body.joints}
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

    def __init__(self, body, levers, a, b):
        self.body, self.levers = body, levers
        delta = (b["yaw"] - a["yaw"] + np.pi) % (2 * np.pi) - np.pi  # turn the short way
        self.a, self.b = a, {**b, "yaw": a["yaw"] + delta}
        self.shift = float(np.hypot(b["x"] - a["x"], b["z"] - a["z"]))
        self._cache = {}

    def pose(self, u):
        return {k: v + (self.b[k] - v) * u for k, v in self.a.items()}

    def frames(self, u):
        if u not in self._cache:
            self._cache[u] = _chain(self.body, self.pose(u))
        return self._cache[u]

    def speed(self, frame, reach):
        """Largest travel, over the whole interval, of a point `reach` from `frame`."""
        total = self.shift
        for (moved, joint), lever in self.levers.items():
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
                offset = self.pose(u)[grip] / 2 + self.body.finger_radius
                for point, side in zip(ends, sides):
                    point[0] = side * offset
            return g.capsule(p + r @ ends[0], p + r @ ends[1], radius)

        reach = max(np.linalg.norm(end_a), np.linalg.norm(end_b)) + radius
        extra = 0.0
        if widen is not None:
            reach += self.body.max_aperture / 2
            extra = abs(self.b[widen[0]] - self.a[widen[0]]) / 2
        speed = self.speed(frame, reach) + extra
        return g.Motion(at, lambda u0, u1: speed * (u1 - u0) / 2)

    def links(self):
        out = {}
        for link, frame, end_a, end_b, radius in self.body.shapes(dict.fromkeys(reduced.GRIPS, 0.0)):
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
    def __init__(self, record, cs, task, trajectory, body=reduced.SYNTHETIC):
        if record.id != body.id or record.surface != body.surface or record.envelopes.keys() != {j[0] for j in body.joints} or any(
                tuple(record.frames[n].translation) != tuple(map(float, offset))
                or tuple(record.envelopes[n]) != tuple(map(float, bounds))
                for n, _, offset, _, bounds in body.joints):
            raise ValueError("the body is not the one in the human record")
        self.body, self.levers = body, _levers(body)
        self.cs, self.task = cs, task
        self.scene_joints = {j.id: j for j in cs.scene.joints}
        ids = [*reduced.JOINT_NAMES, *reduced.GRIPS]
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
        self.poses, self.raw = zip(*(_read(s, ids, self.scene_joints) for s in samples))
        # geometry is posed within the limits; `limits` reports what was claimed outside them
        self.angles = [{n: float(np.clip(v, *self.scene_joints[n].limits)) for n, v in a.items()}
                       for a in self.raw]
        self.objects = [s.get("objects") or {} for s in samples]
        self.record = record
        self.found = {}  # predicate -> (status, reason, ids, time, measured, threshold, units)
        # moving parts are swept from angle zero, whatever the scene starts them at
        self._colliders = colliders(cs, {name: 0.0 for name in self.scene_joints})
        self._zero = world_transforms(cs, {name: 0.0 for name in self.scene_joints})
        self.covered = {"collision": {"actor"}, "self_collision": {"actor"}}
        if body.unchecked:
            self.note("self_collision", "unknown", "arm_against_torso_not_modelled",
                      sorted({link for pair in body.unchecked for link in pair}), 0)
        self.grips = {}  # node -> True, False or None (not modelled) at the grasp
        self.strong = {}  # node -> the same for the grip force
        self.held = self._holds()  # node -> (first sample, hand, relative)

    def note(self, predicate, status, reason, ids, index, measured=None, threshold=None,
             units="boolean"):
        """Keep the worst thing seen for each predicate, and the first of that rank."""
        current = self.found.get(predicate)
        if current is None or _RANK[status] > _RANK[current[0]]:
            self.found[predicate] = (status, reason, list(ids), self.times[index], measured,
                                     threshold, units)

    def grip(self, pose, hand):
        r, p = _chain(self.body, pose)[f"{hand}_wdev"]
        return p + r @ (0, -self.body.grip, 0), r

    def target(self, node, angles):
        """(centre, axis, half height, [(width, jaw axis, depth)]) of the node's own main part,
        one entry for each pair of faces the pads could take, or None for a shape not modelled."""
        transforms = world_transforms(self.cs, angles)
        parts = [self.cs.assets[n] for n in self.cs.node(node).collision]
        main = next((p for p in parts if p.kind == "cylinder"), None) or \
            max((p for p in parts if p.kind == "box"), key=lambda p: np.prod(p.size), default=None)
        if main is None:
            return None
        matrix = transforms[node] @ mat(main.transform)
        if main.kind == "cylinder":
            height, faces = main.height, [(2 * main.radius, None, 0.0)]
        else:
            x, height, z = main.size
            faces = [(x, matrix[:3, 0], z), (z, matrix[:3, 2], x)]
        return matrix[:3, 3], matrix[:3, 1], height / 2, faces

    def too_wide_every_way(self, node):
        """True only when no two opposite sides of any part, its children's included, fit."""
        def spans(shape):
            if shape.kind == "box":
                return shape.size
            if shape.kind == "cylinder":
                return (2 * shape.radius, shape.height)
            return (0.0,)  # a mesh: nothing is proven
        return all(min(spans(self.cs.assets[n])) > self.body.max_aperture
                   for part in subtree(self.cs, node) for n in self.cs.node(part).collision)

    def holds(self, pose, angles, node, hand):
        """Are the pads of `hand` on two opposite sides of `node`? (ok, reason, measured, limit).
        ok is None when the shape is not modelled."""
        found = self.target(node, angles)
        if found is None:
            return None, "shape_not_modelled", None, None
        centre, axis, half, faces = found
        point, r = self.grip(pose, hand)
        offset = centre - point
        along, sideways = offset @ axis, offset @ r[:, 0]
        aperture = pose[f"{hand}_grip"]
        width, jaw, _ = max(faces, key=lambda f: 0 if f[1] is None else abs(r[:, 0] @ f[1]))
        if width > self.body.max_aperture:
            return False, "object_wider_than_hand", width, self.body.max_aperture
        # both fingers' inner faces must be on the object, whichever way the hand is turned
        gap = self.finger_gap(pose, angles, node, hand)
        if gap > TOUCH_M:
            return False, "fingers_not_touching", gap, TOUCH_M
        if abs(sideways) > CENTRED_M:
            return False, "grip_off_centre", abs(sideways), CENTRED_M
        limit = max(half - self.body.finger_radius, half / 2)
        if abs(along) > limit:
            return False, "grip_past_object_end", abs(along), limit
        if abs(r[:, 0] @ axis) > JAW_TOLERANCE or (jaw is not None and abs(r[:, 0] @ jaw) < 0.995):
            return False, "jaw_not_across_object", abs(r[:, 0] @ axis), JAW_TOLERANCE
        if not width - 0.001 <= aperture <= width + APERTURE_PLAY_M:
            return False, "pads_not_on_object", aperture, width
        if abs(r[:, 1] @ axis) > FINGERS_ALONG_AXIS:
            return None, "fingers_not_square_to_object", abs(r[:, 1] @ axis), FINGERS_ALONG_AXIS
        return True, "held", gap, TOUCH_M

    def finger_gap(self, pose, angles, node, hand):
        """The larger of the two fingers' distances to `node`'s main part. Each finger is its
        inner face as a segment, short of the tip so that an edge alone does not count."""
        transforms = world_transforms(self.cs, angles)
        parts = [self.cs.assets[n] for n in self.cs.node(node).collision]
        main = next((p for p in parts if p.kind == "cylinder"), None) or \
            max((p for p in parts if p.kind == "box"), key=lambda p: np.prod(p.size))
        matrix = transforms[node] @ mat(main.transform)
        shape = g.cylinder(matrix, main.radius, main.height) if main.kind == "cylinder" \
            else g.box(matrix, main.size)
        r, p = _chain(self.body, pose)[f"{hand}_wdev"]
        x = pose[f"{hand}_grip"] / 2
        _, _, root, tip, _ = next(s for s in self.body.shapes(dict.fromkeys(reduced.GRIPS, 0.0))
                                  if s[0] == f"{hand}_finger")
        ends = [np.array((0.0, root[1], 0.0)), np.array((0.0, tip[1] + MIN_PAD_OVERLAP_M, 0.0))]
        return float(max(g.distance(g.capsule(*(p + r @ (end + (side * x, 0, 0)) for end in ends),
                                              0.0), shape) for side in (-1, 1)))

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
                    if held.keys() & self.mounted_in(node) or held.keys() & subtree(self.cs, node):
                        for predicate in ("object_motion", "grasp_geometry"):
                            self.note(predicate, "unknown", "support_is_carried", [node], index)
                        self.grips[node] = self.strong[node] = None
                        held[node] = (index, "r", np.linalg.inv(
                            _homogeneous(_chain(self.body, pose)["r_wdev"])) @ matrix)
                        continue
                    if not self.movable(node):
                        self.note("object_motion", "fail", "not_a_loose_object", [node], index)
                    where = world_transforms(self.cs, self.angles[index])[node]
                    if not np.allclose(matrix, where, atol=1e-6):
                        self.note("object_motion", "fail", "moved_before_grasp", [node], index)
                    hand = min(("r", "l"), key=lambda h: dist(self.grip(pose, h)[0], where[:3, 3]))
                    ok, reason, measured, limit = self.holds(pose, self.angles[index], node, hand)
                    self.grips[node] = ok
                    status = {True: "pass", False: "fail", None: "unknown"}[ok]
                    self.note("grasp_geometry", status, reason, [node], index, measured, limit,
                              "1" if reason == "fingers_not_square_to_object" else "m")
                    if ok is not True:  # nothing shows what moved it
                        self.note("object_motion", status, "carried_without_a_grip", [node], index)
                    self.grasp_force(node, index, {n for n, h in held.items() if h[1] == hand})
                    relative = np.linalg.inv(_homogeneous(_chain(self.body, pose)[f"{hand}_wdev"])) @ matrix
                    held[node] = (index, hand, relative)
                else:
                    first, hand, relative = held[node]
                    expected = _homogeneous(_chain(self.body, pose)[f"{hand}_wdev"]) @ relative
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
            for name in reduced.GRIPS:
                if not -1e-9 <= pose[name] <= self.body.max_aperture + 1e-9:
                    self.note("joint_limits", "fail", "aperture", [name], i, pose[name],
                              self.body.max_aperture, "m")
            for name, joint in self.scene_joints.items():
                if not joint.limits[0] - 1e-9 <= self.raw[i][name] <= joint.limits[1] + 1e-9:
                    self.note("joint_limits", "fail", "scene_joint", [name], i)
        for i in range(1, len(self.poses)):
            a, b = self.poses[i - 1], self.poses[i]
            dt = self.times[i] - self.times[i - 1]
            rates = (
                ("root_speed", np.hypot(b["x"] - a["x"], b["z"] - a["z"]), MAX_ROOT_M_S, "m/s"),
                # yaw may take the short way round; a limited joint cannot
                ("joint_speed", max(
                    abs((b["yaw"] - a["yaw"] + np.pi) % (2 * np.pi) - np.pi),
                    *(abs(b[n] - a[n]) for n in reduced.JOINT_NAMES),
                    *(abs(self.raw[i][n] - self.raw[i - 1][n]) for n in self.scene_joints),
                    0.0), MAX_JOINT_RAD_S, "rad/s"),
                ("grip_speed", max(abs(b[n] - a[n]) for n in reduced.GRIPS), MAX_GRIP_M_S, "m/s"))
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
        anchors = {}  # joint -> (hand, grip point in the handle frame) while it keeps moving
        for i in range(1, len(self.poses)):
            for name, joint in self.scene_joints.items():
                if abs(self.angles[i][name] - self.angles[i - 1][name]) < 1e-12:
                    anchors.pop(name, None)
                    continue
                handle = self.handle_of(joint.child)
                if handle is None:
                    self.note("door_motion", "fail", "no_handle", [name], i)
                    continue
                if handle not in subtree(self.cs, joint.child):
                    self.note("door_motion", "unknown", "handle_not_on_the_door", [name, handle], i)
                    continue
                middle = {k: (self.poses[i - 1][k] + v) / 2 for k, v in self.poses[i].items()}
                angle = {**self.angles[i], name: (self.angles[i - 1][name] + self.angles[i][name]) / 2}
                moments = ((self.poses[i - 1], self.angles[i - 1]), (middle, angle),
                           (self.poses[i], self.angles[i]))
                drift, unmodelled = np.inf, False
                held_by, anchor = anchors.pop(name, (None, None))
                for hand in sorted(("r", "l"), key=lambda h: h != held_by):
                    local = [(np.linalg.inv(world_transforms(self.cs, q)[handle])
                              @ (*self.grip(p, hand)[0], 1))[:3] for p, q in moments]
                    start = anchor if hand == held_by else local[0]
                    slid = max(dist(start, x) for x in local)
                    if slid <= HOLD_TOLERANCE_M:
                        grips = [self.holds(p, q, handle, hand)[0]
                                 for p, q in (moments[0], moments[2])]
                        if all(grips):
                            if held_by not in (None, hand):  # the two could slide by turns
                                self.note("door_motion", "unknown",
                                          "hand_changed_on_a_moving_handle", [name, handle], i)
                            anchors[name] = (hand, start)
                            break
                        unmodelled = unmodelled or False not in grips
                    drift = min(drift, slid)
                else:
                    self.note("door_motion", *(("unknown", "grip_not_modelled") if unmodelled
                                               else ("fail", "moved_without_a_grip")),
                              [name, handle], i, float(drift), HOLD_TOLERANCE_M, "m")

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

    def carriers(self):
        """node -> the joints that move it."""
        out = {}
        for joint in self.cs.scene.joints:
            for node in subtree(self.cs, joint.child):
                out.setdefault(node, []).append(joint.id)
        return out

    def unbounded(self, carriers):
        """What the sweep cannot bound. Any of it leaves collision unknown."""
        found = [(n.id, "no_collision_shape") for n in self.cs.scene.nodes
                 if not n.collision and "frame" not in n.roles]
        found += [(e, "element_not_converted") for e in self.cs.missing_elements]
        found += [(n, "nested_joints") for n, joints in carriers.items() if len(joints) > 1]
        found += [(c.node, "open_surface_moves") for c in self._colliders
                  if not c.solid and c.node in carriers]
        found += [(a.id, "actor_not_in_record") for a in self.task.actors if a.id != "actor"]
        for name, why in found:
            self.note("collision", "unknown", why, [name], 0)

    def sweeps(self):
        carriers = self.carriers()
        self.unbounded(carriers)
        floors = {n.id for n in self.cs.scene.nodes if "floor" in n.roles}
        parts = {node: subtree(self.cs, node) for node in self.held}
        # what each held object already touches where it lies
        resting = {node: {o.node for o in self._colliders if o.node not in parts[node]
                          and any(g.distance(c.shape, o.shape) <= RESTING_M
                                  for c in self._colliders if c.node in parts[node])}
                   for node in self.held}
        # scene surfaces that already touch may stay in contact, not push in
        mating = {(i, j) for i, a in enumerate(self._colliders)
                  for j, b in enumerate(self._colliders)
                  if carriers.get(a.node) != carriers.get(b.node)
                  and g.distance(a.shape, b.shape) <= CONTACT_TOLERANCE}
        hinges = {}
        for joint in self.cs.scene.joints:
            parent = self._zero[joint.parent]
            hinges[joint.id] = (parent[:3, :3] @ joint.pivot + parent[:3, 3],
                                parent[:3, :3] @ joint.axis, self.cs.joint_kinds[joint.id])
        links_apart = {frozenset(pair) for pair in self.body.self_pairs()}
        count = len(self.poses)
        for i in range(1, count) if count > 1 else [0]:
            before = max(i - 1, 0)
            interval = _Interval(self.body, self.levers, self.poses[before], self.poses[i])
            held = {node: h for node, h in self.held.items() if h[0] <= before}
            gone = set().union(*(parts[node] for node in held)) if held else set()
            allowed = self.gripped(i) if i else set()
            # (kind, name, holding hand or collider index, motion, box)
            moving = [("link", name, None, m, m.swept_aabb()) for name, m in interval.links().items()]
            for node, (_, hand, relative) in held.items():
                inverse = np.linalg.inv(self._zero[node])
                for c in (x for x in self._colliders if x.node in parts[node]):
                    m = interval.carried(f"{hand}_wdev", c.shape.moved(inverse), relative)
                    moving.append(("held", node, hand, m, m.swept_aabb()))
            still = []
            for index, c in enumerate(self._colliders):
                if c.node in gone:
                    continue
                joint = carriers.get(c.node, [None])[0]
                q0, q1 = (self.angles[before][joint], self.angles[i][joint]) if joint else (0, 0)
                if q0 == q1 == 0:
                    m = g.static(c.shape)
                else:
                    pivot, axis, kind = hinges[joint]
                    m = g.hinge(c.shape, pivot, axis, q0, q1) if kind == "revolute" \
                        else g.slide(c.shape, axis, q0, q1)
                (moving if q0 != q1 else still).append(("scene", c.node, index, m, m.swept_aabb()))
            self.covered["collision"] |= {node for _, node, *_ in moving + still
                                          if node in self._zero}
            self.covered["collision"] |= set(held)
            self.covered["self_collision"] |= set(held)

            for n, first in enumerate(moving):
                for second in moving[n + 1:] + still:
                    if (first[4][0] > second[4][1]).any() or (second[4][0] > first[4][1]).any():
                        continue
                    a, b = sorted((first, second), key=lambda t: ("link", "held", "scene").index(t[0]))
                    floor, windows = 0.0, ()
                    predicate = "collision" if b[0] == "scene" else "self_collision"
                    if (a[0], b[0]) == ("link", "link"):
                        if frozenset((a[1], b[1])) not in links_apart:
                            continue
                    elif (a[0], b[0]) == ("link", "held"):
                        if a[1] in {f"{b[2]}_{part}" for part in HAND_PARTS}:
                            continue
                    elif (a[0], b[0]) == ("held", "held"):
                        if a[1] == b[1]:
                            continue
                    elif a[0] == "link":
                        if (a[1], b[1]) in allowed:
                            windows = (g.Window(0, 1, FINGER_CONTACT_M),)
                        elif b[1] in floors and a[1].endswith(("leg", "foot")):
                            windows = (g.Window(0, 1, FLOOR_CONTACT_M),)
                    elif a[0] == "held":
                        if b[1] in resting[a[1]]:
                            windows = (g.Window(0, 1, RESTING_M),)
                    else:  # two scene parts
                        if carriers.get(a[1]) == carriers.get(b[1]):
                            continue
                        if (a[2], b[2]) in mating:
                            floor = -CONTACT_TOLERANCE
                    result = g.sweep(a[3], b[3], floor, windows)
                    if result.status != "clear":
                        unsure = result.status != "hit" or floor < 0 and not (
                            self._colliders[a[2]].solid and self._colliders[b[2]].solid)
                        self.note(predicate, "unknown" if unsure else "fail", result.reason,
                                  [a[1], b[1]], i, result.clearance, 0.0, "m")
            # a proxy wholly inside a shell crosses none of its triangles
            surfaces = [self._colliders[t[2]] for t in still + moving
                        if t[0] == "scene" and not self._colliders[t[2]].solid]
            if surfaces:
                for kind, name, _, m, box in moving:
                    for node_id, _, state in _enclosures(
                            self.cs, self.angles[i], m.at(0).points.mean(0), box, surfaces):
                        if kind == "scene" and carriers.get(node_id) == carriers.get(name):
                            continue  # its own surface, or one rigid with it
                        # a part that starts buried may be a fitting: not bounded, so unknown
                        inside = state == "inside" and kind != "scene"
                        self.note("collision", "fail" if inside else "unknown",
                                  "enclosed", [name, node_id], i)

    # steps

    def reaches(self, i, node, angles):
        """Is part of `node` within arm's length of a shoulder, in a clear straight line?
        None when it is that near but something is, or may be, in the way, or it was moved."""
        if node in self.held and self.held[node][0] <= i:
            return None  # it is no longer where the scene has it
        shapes = [c.shape for c in colliders(self.cs, angles, nodes={node})]
        frames = _chain(self.body, self.poses[i])
        own = subtree(self.cs, node) | self.mounted_in(node)
        near = [(frames[f"{h}_flex"][1], s) for h in ("r", "l") for s in shapes
                if g.distance(g.sphere(frames[f"{h}_flex"][1], 0), s) <= self.body.arm_reach]
        for shoulder, shape in near:
            if first_blocker(self.cs, shoulder, shape.points.mean(0), q=angles, ignore=own) is None:
                return True
        return None if near else False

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
        rest = world_transforms(self.cs, self.angles[start])[node][:3, 3]
        for i in range(start, len(self.poses)):
            matrix = _homogeneous(_chain(self.body, self.poses[i])[f"{hand}_wdev"]) @ relative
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
            blocked = False
            for i in range(after, len(self.poses)):
                found = self.reaches(i, node, self.angles[i])
                if found:
                    return i, i, "within_arm_length"
                blocked = blocked or found is None
            return "reach_blocked" if blocked else "not_reached"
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
                return WIDE  # no two opposite sides fit between the pads
            target = self.target(node, self.angles[0])
            if target and min(width for width, _, _ in target[3]) > self.body.max_aperture:
                return "only_a_vertical_grip_could_fit_and_none_is_modelled"
            if node not in self.held:
                return "never_grasped"
            if not self.grips[node]:
                return "grip_not_modelled" if self.grips[node] is None else "not_held_by_the_pads"
            found = self.removed(node)
            return (*found, "removed") if found else "not_removed"
        return "op_not_implemented"

    def broken(self, index):
        """The first of `MOTION` that failed by sample `index`, or None. A failure is timed
        at the end of its interval, so one that starts at `index` counts."""
        return next((name for name in MOTION if name in self.found
                     and self.found[name][0] == "fail"
                     and self.times.index(self.found[name][3]) - 1 <= index), None)

    def steps(self):
        out, times = [], {}
        order = {s.id: s for s in self.task.steps}
        for step in (order[i] for i in self.task.witness_order):
            name = f"step:{step.id}"
            if step.actor != "actor":
                out.append((name, "unknown", "actor_not_in_record", 0))
                continue
            missing = [d for d in step.after if d not in times]
            if missing:
                out.append((name, "unknown", "waits_for_" + "_".join(missing), 0))
                continue
            result = self.happened(step, max((times[d] for d in step.after), default=0))
            if isinstance(result, str):
                status = "unknown"
                if result == WIDE:
                    name_at, status_at, how_at, at = self.presented(step)
                    broken = self.broken(at)
                    if status_at == "pass" and broken:
                        status_at, how_at = "unknown", broken + "_violated_before_it"
                    out.append((name_at, status_at, how_at, at))
                    out.append((f"grip:{step.id}", "fail", WIDE, 0))
                    if self.task.actors[0].hands == 1:
                        status = "fail"
                    else:
                        result = "two_handed_carry_not_modelled"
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
            if step.op == "grasp_and_remove" and self.strong[step.target] is False:
                out.append((name, "fail", "grip_too_weak", done))
                continue
            moved_by = {"grasp_and_remove": "object_motion", "open": "door_motion"}.get(step.op)
            if moved_by in self.found:
                out.append((name, "unknown", moved_by + "_not_verified", done))
                continue
            broken = self.broken(done)
            if broken:
                out.append((name, "unknown", broken + "_violated_before_it", done))
                continue
            times[step.id] = done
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

    def grasp_force(self, node, index, with_it):
        """The friction bound, for one object by itself in one hand."""
        params = self.cs.node(node).parameters
        force = (self.record.strength_curves or {}).get("grip_force_n")
        missing = [name for name, value in (("mass_kg", params.get("mass_kg")),
                                            ("friction", params.get("friction")),
                                            ("grip_force_n", force)) if value is None]
        reason = "missing_" + "_".join(missing) if missing else None
        if with_it or len(subtree(self.cs, node)) > 1:
            reason = "load_of_several_objects_not_modelled"
        elif not missing and not (params["mass_kg"] > 0 and params["friction"] > 0):
            reason = "mass_or_friction_not_positive"
        if reason:
            self.note("grasp_force", "unknown", reason, [node, *sorted(with_it)], index)
            self.strong.update(dict.fromkeys({node, *with_it}))
            return
        need = params["mass_kg"] * GRAVITY / (2 * params["friction"])
        have = force[0][1]
        self.strong[node] = bool(need <= have)
        self.note("grasp_force", "pass" if need <= have else "fail", "two_pad_friction_bound",
                  [node], index, float(min(need, 1e9)), float(have), "N")

    def goals(self):
        """Do the task's goals hold at the end? Anything not shown is named."""
        pose, angles = self.poses[-1], self.angles[-1]
        actors = {"actor"}  # the only one a record moves
        if self.broken(len(self.times) - 1):
            return list(self.task.goals)  # an end state reached that way is not shown
        unmet = []
        for goal in self.task.goals:
            subject, _, predicate = goal.partition(".")
            joint = next((n for n, j in self.scene_joints.items() if j.child == subject), None)
            if joint and "door_motion" in self.found:
                unmet.append(goal)
                continue
            if predicate == "open" and joint and angles[joint] >= OPEN_MIN_RAD:
                continue
            if predicate == "closed" and joint and abs(angles[joint]) <= 0.01:
                continue
            # carried is not held: the grip must have passed, and nothing moved unsupported
            if predicate.startswith("holding_") and subject in actors \
                    and self.grips.get(predicate[8:]) and self.strong[predicate[8:]] is not False \
                    and "object_motion" not in self.found:
                continue
            if predicate.startswith("at_") and subject in actors and \
                    "pose" in self.cs.sites.get(predicate[3:], {}):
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


def verify(record, cs, task, trajectory, body=reduced.SYNTHETIC):
    """{"status", "checks"} for a contracts.Human on a compiled scene and task."""
    try:
        run = _Run(record, cs, task, trajectory, body)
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
                      _check(name, "pass", "nothing_moved" if still else "verified",
                             sorted(run.covered.get(name, {"actor"})), end))
    # these exist only where something was computed
    checks += [_check(name, *run.found[name])
               for name in ("grasp_geometry", "grasp_force") if name in run.found]
    observed = sorted({n for s in task.steps for n in s.observe})
    if observed:  # a ray from the eye says nothing while the body and its facing are ignored
        checks.append(_check("visibility", "unknown", "body_facing_and_gaze_not_modelled",
                             observed, end))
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
