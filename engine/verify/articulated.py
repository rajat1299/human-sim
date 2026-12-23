"""Verify a reduced-body trajectory against primary scene geometry, without the planner.

The pose chain is recomputed here from the human record, motion is taken as linear between
samples, and every capsule is swept continuously. Step completion is derived from the
geometry; the trajectory cannot claim it. Covers geometry and kinematics only: no balance,
gait, forces (beyond a two-pad friction bound on a held object), or gaze direction.
"""
from math import atan2, cos, dist, sin

import numpy as np

from engine.humans import reduced as body
from world import geometry as g
from world.frames import mat
from world.scene import UNCERTAIN, colliders, first_blocker, site, subtree, world_transforms

# Declared check settings. Authored, not measured.
OPEN_MIN_RAD = 1.4  # a door counts as open from here
HOLD_TOLERANCE_M = 0.012  # grip centre to handle while the door moves
JAW_TOLERANCE = 0.09  # |cos| between jaw and object axis
MAX_ROOT_M_S, MAX_JOINT_RAD_S = 1.0, 1.6
FINGER_CONTACT_M = 0.004  # finger pads may overlap a held surface by this much
FLOOR_CONTACT_M = 0.003
PRESENTED_M = 0.15  # grip centre to object centre: the hand is there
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
        self.problems = {}  # predicate -> (status, reason, ids, time, measured, threshold, units)
        self._colliders = colliders(cs)
        self._transforms = world_transforms(cs)
        self.held = self._holds()  # node -> (first sample, hand, relative)

    def flag(self, predicate, status, reason, ids, index, measured=None, threshold=None,
             units="boolean"):
        current = self.problems.get(predicate)
        if current is None or (current[0] == "unknown" and status == "fail"):
            self.problems[predicate] = (status, reason, list(ids), self.times[index], measured,
                                        threshold, units)

    def grip(self, pose, hand):
        r, p = _chain(pose)[f"{hand}_wdev"]
        return p + r @ (0, -body.GRIP_M, 0), r

    def target(self, node, angles):
        """(grip point, axis, width, half height, centre) from the node's own geometry."""
        transforms = world_transforms(self.cs, angles)
        parts = [self.cs.assets[n] for n in self.cs.node(node).collision]
        main = next((p for p in parts if p.kind == "cylinder"), None) or \
            max(parts, key=lambda p: np.prod(p.size or (0, 0, 0)))
        matrix = transforms[node] @ mat(main.transform)
        if main.kind == "cylinder":
            width, height, jaw = 2 * main.radius, main.height, None
        else:
            flat = 0 if main.size[0] <= main.size[2] else 2
            width, height, jaw = main.size[flat], main.size[1], matrix[:3, flat]
        return matrix[:3, 3], matrix[:3, 1], width, height / 2, jaw

    def holds(self, index, node, hand):
        """Is `hand` closed around `node` at this sample? (ok, reason, measured, limit)."""
        pose = self.poses[index]
        centre, axis, width, half, jaw = self.target(node, self.angles[index])
        point, r = self.grip(pose, hand)
        offset = point - centre
        along = float(offset @ axis)
        radial = float(np.linalg.norm(offset - along * axis))
        aperture = pose[f"{hand}_grip"]
        if width > body.MAX_APERTURE_M:
            return False, "object_wider_than_hand", width, body.MAX_APERTURE_M
        if radial > HOLD_TOLERANCE_M:
            return False, "grip_off_object", radial, HOLD_TOLERANCE_M
        if abs(along) > half - body.FINGER_RADIUS_M:
            return False, "grip_past_object_end", abs(along), half - body.FINGER_RADIUS_M
        if abs(r[:, 0] @ axis) > JAW_TOLERANCE or (jaw is not None and abs(r[:, 0] @ jaw) < 0.995):
            return False, "jaw_not_across_object", float(abs(r[:, 0] @ axis)), JAW_TOLERANCE
        if not width - 0.001 <= aperture <= width + 0.004:
            return False, "pads_not_on_object", aperture, width
        return True, "held", radial, HOLD_TOLERANCE_M

    def _holds(self):
        """Every object the trajectory moves must be picked up first and then stay rigid."""
        held = {}
        for index, objects in enumerate(self.objects):
            if held.keys() - objects.keys():
                raise ValueError("a moved object vanished from the record")
            for node, transform in objects.items():
                matrix = _matrix(transform)
                if node not in held:
                    before = self._transforms[node]
                    if not np.allclose(matrix, before, atol=1e-6):
                        self.flag("object_motion", "fail", "moved_before_grasp", [node], index)
                    hand = min(("r", "l"), key=lambda h: dist(
                        self.grip(self.poses[index], h)[0], self.target(node, self.angles[index])[0]))
                    ok, reason, measured, limit = self.holds(index, node, hand)
                    if not ok:
                        self.flag("grasp_geometry", "fail", reason, [node], index, measured, limit, "m")
                    relative = np.linalg.inv(_homogeneous(_chain(self.poses[index])[f"{hand}_wdev"])) @ matrix
                    held[node] = (index, hand, relative)
                else:
                    _, hand, relative = held[node]
                    expected = _homogeneous(_chain(self.poses[index])[f"{hand}_wdev"]) @ relative
                    closed = abs(self.poses[index][f"{hand}_grip"]
                                 - self.poses[held[node][0]][f"{hand}_grip"]) < 1e-9
                    if not np.allclose(matrix, expected, atol=1e-6) or not closed:
                        self.flag("object_motion", "fail", "left_the_hand", [node], index)
        return held

    def limits(self):
        envelopes = self.record.envelopes
        for i, pose in enumerate(self.poses):
            for name, (low, high) in envelopes.items():
                if not low - 1e-9 <= pose[name] <= high + 1e-9:
                    self.flag("joint_limits", "fail", "outside_envelope", [name], i, pose[name],
                              low if pose[name] < low else high, "rad")
            for name in body.GRIPS:
                if not -1e-9 <= pose[name] <= body.MAX_APERTURE_M + 1e-9:
                    self.flag("joint_limits", "fail", "aperture", [name], i, pose[name],
                              body.MAX_APERTURE_M, "m")
            for name, joint in self.scene_joints.items():
                if not joint.limits[0] - 1e-9 <= self.angles[i][name] <= joint.limits[1] + 1e-9:
                    self.flag("joint_limits", "fail", "scene_joint", [name], i)
        for i in range(1, len(self.poses)):
            a, b = self.poses[i - 1], self.poses[i]
            dt = self.times[i] - self.times[i - 1]
            walk = np.hypot(b["x"] - a["x"], b["z"] - a["z"]) / dt
            turn = max(abs((b[n] - a[n] + np.pi) % (2 * np.pi) - np.pi)
                       for n in (*body.JOINT_NAMES, "yaw")) / dt
            if walk > MAX_ROOT_M_S + 1e-9:
                self.flag("speed", "fail", "root_speed", ["actor"], i, float(walk), MAX_ROOT_M_S, "m/s")
            if turn > MAX_JOINT_RAD_S + 1e-9:
                self.flag("speed", "fail", "joint_speed", ["actor"], i, float(turn),
                          MAX_JOINT_RAD_S, "rad/s")

    def start(self):
        if self.objects[0] or any(self.angles[0][n] != j.initial for n, j in self.scene_joints.items()):
            self.flag("initial_state", "fail", "scene_already_changed", ["scene"], 0)
        for fact in self.task.initial:
            subject, _, predicate = fact.partition(".")
            if predicate.startswith("at_") and subject in self.task_actors():
                place = predicate[3:]
                pose = self.cs.sites.get(place, {}).get("pose")
                if pose is None:
                    continue
                at = site(self.cs, f"{place}.pose")
                off = float(np.hypot(self.poses[0]["x"] - at[0], self.poses[0]["z"] - at[2]))
                if off > 0.05:
                    self.flag("initial_state", "fail", "not_at_entry", [place], 0, off, 0.05, "m")

    def task_actors(self):
        return {a.id for a in self.task.actors}

    def door_motion(self):
        """A scene joint moves only while a hand holds its handle."""
        for i in range(1, len(self.poses)):
            for name, joint in self.scene_joints.items():
                if abs(self.angles[i][name] - self.angles[i - 1][name]) < 1e-12:
                    continue
                handle = next((s.via for s in self.task.steps if s.target == joint.child and s.via),
                              self.cs.node(joint.child).parameters.get("task.handle"))
                if handle is None:
                    self.flag("door_motion", "fail", "no_handle", [name], i)
                    continue
                middle = {k: (self.poses[i - 1][k] + v) / 2 for k, v in self.poses[i].items()}
                angle = {**self.angles[i], name: (self.angles[i - 1][name] + self.angles[i][name]) / 2}
                checks = ((self.poses[i - 1], self.angles[i - 1]), (middle, angle),
                          (self.poses[i], self.angles[i]))
                for hand in ("r", "l"):
                    far = max(dist(self.grip(p, hand)[0], site(self.cs, f"{handle}.grip", q))
                              for p, q in checks)
                    if far <= HOLD_TOLERANCE_M and \
                            all(self.holds(k, handle, hand)[0] for k in (i - 1, i)):
                        break
                else:
                    self.flag("door_motion", "fail", "moved_without_a_grip", [name, handle], i,
                              float(far), HOLD_TOLERANCE_M, "m")

    def gripped(self, i):
        """Nodes each hand's pads may touch during the interval ending at sample i."""
        out = set()
        for hand in ("r", "l"):
            for node in {s.via or s.target for s in self.task.steps} | {s.target for s in self.task.steps}:
                if not self.cs.node(node).collision or "graspable" not in self.cs.node(node).roles:
                    continue
                for k in (i - 1, i):
                    point = self.grip(self.poses[k], hand)[0]
                    centre, axis, width, half, _ = self.target(node, self.angles[k])
                    offset = point - centre
                    along = offset @ axis
                    if np.linalg.norm(offset - along * axis) <= HOLD_TOLERANCE_M and abs(along) <= half:
                        out |= {(f"{hand}_{part}", node) for part in HAND_PARTS}
        return out

    def sweeps(self):
        moving_nodes = {j.id: subtree(self.cs, j.child) for j in self.cs.scene.joints}
        carried_by = {n: joint for joint, nodes in moving_nodes.items() for n in nodes}
        boxes = [c.shape.aabb() for c in self._colliders]
        hinges = {}
        for joint in self.cs.scene.joints:
            parent = self._transforms[joint.parent]
            hinges[joint.id] = (parent[:3, :3] @ joint.pivot + parent[:3, 3], parent[:3, :3] @ joint.axis,
                                self.cs.joint_kinds[joint.id])
        count = len(self.poses)
        for i in range(1, count) if count > 1 else [0]:
            before = max(i - 1, 0)
            interval = _Interval(self.poses[before], self.poses[i])
            motions = interval.links()
            held = {node: h for node, h in self.held.items() if h[0] <= before}
            for node, (_, hand, relative) in held.items():
                inverse = np.linalg.inv(self._transforms[node])
                for n, c in enumerate(x for x in self._colliders if x.node == node):
                    motions[f"held:{node}:{n}"] = interval.carried(
                        f"{hand}_wdev", c.shape.moved(inverse), relative)
            allowed = self.gripped(i) if i else set()
            for c, box in zip(self._colliders, boxes):
                if c.node in held:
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
                for link, motion in motions.items():
                    if not _overlap(motion, *box):
                        continue
                    depth = None
                    if (link, c.node) in allowed:
                        depth = FINGER_CONTACT_M
                    elif c.node == "floor" and link.endswith(("leg", "foot")):
                        depth = FLOOR_CONTACT_M
                    elif link.startswith("held:"):
                        node = link.split(":")[1]
                        if c.node == self.cs.node(node).parent:
                            depth = 0.001  # still resting where it was
                    result = g.sweep(motion, other, 0.0,
                                     () if depth is None else (g.Window(0, 1, depth),))
                    if result.status != "clear":
                        name = link.split(":")[1] if link.startswith("held:") else link
                        self.flag("collision", "fail" if result.status == "hit" else "unknown",
                                  result.reason, [name, c.node], i, result.clearance, 0.0, "m")
            core = ("torso", "head", "l_leg", "r_leg")
            carried = [(name, link) for name in motions if name.startswith("held:") for link in core]
            for a, b in body.self_pairs() + carried:
                if not _overlap(motions[a], *motions[b].swept_aabb()):
                    continue
                result = g.sweep(motions[a], motions[b])
                if result.status != "clear":
                    self.flag("self_collision", "fail" if result.status == "hit" else "unknown",
                              result.reason, [a, b], i, result.clearance, 0.0, "m")
        for element in self.cs.missing_elements:
            self.flag("collision", "unknown", "element_not_converted", [element], 0)

    # steps

    def reaches(self, i, node, angles):
        """Is any part of `node` within arm's length of a shoulder?"""
        shapes = [c.shape for c in colliders(self.cs, angles, nodes={node})]
        frames = _chain(self.poses[i])
        return any(g.distance(g.sphere(frames[f"{h}_flex"][1], 0), s) <= body.ARM_REACH_M
                   for h in ("r", "l") for s in shapes)

    def happened(self, step, after):
        """(start sample, done sample) of a step, or the reason the motion does not do it.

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
                        return i, i
                return "not_reached"
            for i in range(after, len(self.poses)):
                if self.reaches(i, node, self.angles[i]):
                    return i, i
            return "not_reached"
        if step.op == "open":
            joint = next((n for n, j in self.scene_joints.items() if j.child == step.target), None)
            if joint is None:
                return "no_joint"
            values = [a[joint] for a in self.angles]
            done = next((i for i, v in enumerate(values) if v >= OPEN_MIN_RAD), None)
            if done is None:
                return "not_opened"
            start = next(i for i, v in enumerate(values) if v != values[0])
            return start - 1, done
        if step.op == "grasp_and_remove":
            node = step.target
            if self.target(node, self.angles[0])[2] > body.MAX_APERTURE_M:
                return "object_wider_than_hand"  # no motion of this hand can close on it
            if node not in self.held:
                return "never_grasped"
            start, hand, relative = self.held[node]
            support = self.cs.node(node).parent
            under = [c.shape for c in self._colliders if c.node == support]
            own = [c.shape.moved(np.linalg.inv(self._transforms[node]))
                   for c in self._colliders if c.node == node]
            rest = self._transforms[node][:3, 3]
            for i in range(start, len(self.poses)):
                matrix = _homogeneous(_chain(self.poses[i])[f"{hand}_wdev"]) @ relative
                apart = min(g.distance(s.moved(matrix), u) for s in own for u in under)
                if apart > 0.002 and np.hypot(*(matrix[:3, 3] - rest)[[0, 2]]) >= 0.1:
                    return start, i
            return "not_removed"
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
            start, done = result
            late = [d for d in step.after if times[d] > start]
            # walking up to something is part of the reach that ends the approach
            if step.op in ("open", "grasp_and_remove"):
                late = [d for d in late if not (order[d].op == "approach" and times[d] <= done)]
            if late:
                out.append((name, "fail", "before_" + "_".join(late), done))
                continue
            times[step.id] = done
            if step.op == "grasp_and_remove":
                self.grasp_checks(step, start)
            out.append((name, "pass", "done", done))
        return out

    def presented(self, step):
        """For a grip that cannot exist: did the hand get to the object all the same?"""
        for i, pose in enumerate(self.poses):
            centre = self.target(step.target, self.angles[i])[0]
            if any(dist(self.grip(pose, h)[0], centre) <= PRESENTED_M for h in ("r", "l")):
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
            self.flag("grasp_force", "unknown", "missing_" + "_".join(missing), [node], index)
        else:
            need = params["mass_kg"] * GRAVITY / (2 * params["friction"]) if params["friction"] else np.inf
            have = force[0][1]
            self.problems.setdefault("grasp_force", (
                "pass" if need <= have else "fail", "two_pad_friction_bound", [node],
                self.times[index], float(min(need, 1e9)), float(have), "N"))
        if node in step.observe:
            pose = self.poses[index]
            r, p = _chain(pose)[body.EYE[0]]
            eye = p + r @ body.EYE[1]
            blocker = first_blocker(self.cs, eye, self.target(node, self.angles[index])[0],
                                    q=self.angles[index], ignore={node})
            if blocker == UNCERTAIN:
                self.flag("visibility", "unknown", "scene_incomplete", [node], index)
            elif blocker is not None:
                self.flag("visibility", "fail", "occluded", [node, blocker], index)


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
    except (ValueError, KeyError, TypeError, IndexError, StopIteration, ArithmeticError) as exc:
        return {"status": "error", "checks": [_check("record", "error", str(exc) or type(exc).__name__,
                                                     ["actor"], 0)]}
    checks = []
    end = run.times[-1]
    for name in ("initial_state", "joint_limits", "speed", "collision", "self_collision",
                 "door_motion", "object_motion", "grasp_geometry", "grasp_force", "visibility"):
        found = run.problems.get(name)
        if found:
            checks.append(_check(name, *found))
        elif name not in ("grasp_geometry", "grasp_force", "visibility"):
            checks.append(_check(name, "pass", "verified", ["actor"], end))
        elif run.held and name != "grasp_force":
            checks.append(_check(name, "pass", "verified", sorted(run.held), end))
    for predicate, status, reason, index in steps:
        checks.append(_check(predicate, status, reason, ["actor"], run.times[index]))
    for invariant in task.invariants:
        if invariant != "allowed_contacts_only":  # that one is the two collision checks
            checks.append(_check(invariant, "unknown", "invariant_not_checked", ["actor"], end))
    ranks = {c["status"] for c in checks}
    status = "fail" if "fail" in ranks else "unknown" if "unknown" in ranks else "pass"
    return {"status": status, "checks": checks}
