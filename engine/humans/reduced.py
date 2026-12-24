"""A reduced body: capsules on a kinematic chain, sized by whoever builds it.

`SYNTHETIC` has authored numbers. `from_gnm` takes lengths and radii from a GNM v4 body,
which is model geometry and not a measured person. Either way a trial on it must stay
`unknown`. The joint limits and the two-pad hand are authored for every body.

Actor frame: +x is the person's right, +y up, -z forward (yaw 0 faces -z).
"""
from dataclasses import dataclass, replace
from itertools import combinations
from math import sin

import numpy as np

from contracts import Human, Transform
from contracts.provenance import canonical_digest

SOURCE = "authored_synthetic"
GNM_SOURCE = "gnm_v4_model_geometry"
MAX_APERTURE_M = 0.09  # authored: no published value
FINGER_RADIUS_M = 0.01
ARMS_OUT_RAD = 0.6  # the most a resting arm is held out to clear the torso
GRIPS = ("r_grip", "l_grip")  # aperture between the finger pads, metres
# authored joint limits, radians. A trial may replace some with published ranges.
LIMITS = {"lean": (0.0, 0.8), "flex": (-0.9, 3.0), "abd": (-0.5, 2.4), "rot": (-1.6, 1.6),
          "elbow": (0.0, 2.5), "pron": (-1.7, 1.7), "wflex": (-1.2, 1.2), "wdev": (-0.6, 0.6)}
JOINT_NAMES = ("lean", *(f"{p}_{n}" for p in ("r", "l") for n in list(LIMITS)[1:]))


@dataclass(frozen=True)
class Body:
    id: str
    source: str
    joints: tuple  # (joint, parent, offset in the parent frame, rotation axis, limits)
    capsules: tuple  # (link, frame, end a, end b, radius), without the hands
    eye: tuple
    upper: float  # shoulder to elbow
    forearm: float  # elbow to wrist
    grip: float  # wrist to the centre of the grip
    shoulder_x: float
    footprint: float  # radius of the walking disc
    height: float  # of the walking disc
    surface_outside_m: float | None = None  # how far the model leaves them, hands aside
    max_aperture: float = MAX_APERTURE_M
    finger_radius: float = FINGER_RADIUS_M
    unchecked: tuple = ()  # link pairs this shape cannot tell apart, so they are never `pass`

    @property
    def arm_reach(self):
        return self.upper + self.forearm + self.grip

    def shapes(self, apertures):
        """All capsules for the apertures {"r_grip": m, "l_grip": m}."""
        out = list(self.capsules)
        tip = -round(self.grip + 0.012, 4)
        for p in ("r", "l"):
            x = apertures[f"{p}_grip"] / 2 + self.finger_radius
            frame = f"{p}_wdev"
            out += [(f"{p}_palm", frame, (-x, -0.03, 0.0), (x, -0.03, 0.0), 0.015),
                    (f"{p}_thumb", frame, (-x, -0.03, 0.0), (-x, tip, 0.0), self.finger_radius),
                    (f"{p}_finger", frame, (x, -0.03, 0.0), (x, tip, 0.0), self.finger_radius)]
        return out

    def self_pairs(self):
        """Every link pair that must not intersect: all of them but the true neighbours."""
        links = [link for link, *_ in self.shapes(dict.fromkeys(GRIPS, 0.05))]
        apart = _neighbours() | set(self.unchecked)
        return [(a, b) for a, b in combinations(links, 2)
                if (a, b) not in apart and (b, a) not in apart]

    def with_limits(self, limits):
        """This body with some joint limits replaced, named as in `JOINT_NAMES`."""
        unknown = set(limits) - {j[0] for j in self.joints}
        if unknown:
            raise ValueError(f"no such joint: {sorted(unknown)}")
        return replace(self, joints=tuple((*j[:4], tuple(limits.get(j[0], j[4])))
                                          for j in self.joints))

    @property
    def surface(self):
        """Names the shapes, so that a human record cannot pass for another body's."""
        return "capsules-" + canonical_digest({
            "shapes": self.shapes(dict.fromkeys(GRIPS, 0.05)), "grip": self.grip,
            "hand": (self.max_aperture, self.finger_radius), "unchecked": self.unchecked})

    def human(self, grip_force_n=None, force_source=SOURCE, limit_source=SOURCE):
        """The shared record. `grip_force_n` is a capability someone supplied, or absent."""
        identity = (0.0, 0.0, 0.0, 1.0)
        return Human(
            schema="human-sim.human.v1", id=self.id, coefficients=(), skeleton=self.id,
            surface=self.surface,
            frames={name: Transform(translation=offset, rotation=identity)
                    for name, _, offset, _, _ in self.joints},
            landmarks={"eye": self.eye}, masses=None, inertia=None,
            envelopes={name: limits for name, _, _, _, limits in self.joints},
            strength_curves=None if grip_force_n is None else
            {"grip_force_n": ((0.0, float(grip_force_n)),)},
            device=None, strategies=("step", "lean", "switch_hand"),
            provenance={"geometry": self.source, "envelopes": limit_source,
                        **({"grip_force_n": force_source} if grip_force_n is not None else {})})

    def digest(self, record):
        """Covers the capsules and chain as well as the record, which only names them."""
        return canonical_digest({
            "human": record.model_dump(mode="json"), "joints": self.joints,
            "shapes": self.shapes(dict.fromkeys(GRIPS, 0.05)),
            "walking": (self.footprint, self.height), "surface_outside": self.surface_outside_m,
            "hand": (self.max_aperture, self.finger_radius), "unchecked": self.unchecked})


def build(id, source, *, hip, shoulder, upper, forearm, grip, torso, head, eye, upper_r,
          fore_r, leg_x, leg_r, foot, stature, surface_outside_m=None):
    """A body from its dimensions, in metres.

    `shoulder` is (half width, height, depth) from the lean pivot, which is `hip` above the
    floor; `torso` is (radius, depth); `head` is (height, depth, radius) and `eye`
    (height, depth) from the pivot; `foot` is (radius, toe depth, heel depth).
    """
    x, up, back = shoulder

    def arm(p, side):
        chain = (("flex", None, (x * side, up, back), (1, 0, 0)),
                 ("abd", "flex", (0.0, 0.0, 0.0), (0, 0, side)),
                 ("rot", "abd", (0.0, 0.0, 0.0), (0, side, 0)),
                 ("elbow", "rot", (0.0, -upper, 0.0), (1, 0, 0)),
                 ("pron", "elbow", (0.0, 0.0, 0.0), (0, side, 0)),
                 ("wflex", "pron", (0.0, -forearm, 0.0), (1, 0, 0)),
                 ("wdev", "wflex", (0.0, 0.0, 0.0), (0, 0, side)))
        return tuple((f"{p}_{n}", f"{p}_{parent}" if parent else "lean", offset, axis, LIMITS[n])
                     for n, parent, offset, axis in chain)

    torso_r, torso_z = torso
    head_y, head_z, head_r = head
    foot_r, toe, heel = foot
    joints = (("lean", "root", (0.0, hip, 0.0), (-1, 0, 0), LIMITS["lean"]),
              *arm("r", 1), *arm("l", -1))
    ankle = round(foot_r + 0.002, 4)
    shin = max(0.09, leg_r)  # a thick leg's end cap must not go into the floor

    def upper_arm(p):
        top = (0.0, -0.02, 0.0)
        if x - upper_r >= torso_r + 0.004:
            return ((f"{p}_upper", f"{p}_rot", top, (0.0, -upper, 0.0), upper_r),)
        # the shoulder sits inside the torso: the first part of the arm belongs to it
        armpit = (0.0, -round(0.35 * upper, 4), 0.0)
        return ((f"{p}_socket", f"{p}_rot", top, armpit, upper_r),
                (f"{p}_upper", f"{p}_rot", armpit, (0.0, -upper, 0.0), upper_r))

    capsules = (
        ("torso", "lean", (0.0, 0.05, torso_z), (0.0, round(up - 0.07, 4), torso_z), torso_r),
        ("head", "lean", (0.0, head_y, head_z), (0.0, head_y, head_z), head_r),
        ("l_leg", "root", (-leg_x, shin, 0.0), (-leg_x, round(hip - 0.07, 4), 0.0), leg_r),
        ("r_leg", "root", (leg_x, shin, 0.0), (leg_x, round(hip - 0.07, 4), 0.0), leg_r),
        ("l_foot", "root", (-leg_x, ankle, toe), (-leg_x, ankle, heel), foot_r),
        ("r_foot", "root", (leg_x, ankle, toe), (leg_x, ankle, heel), foot_r),
        *upper_arm("r"),
        ("r_fore", "r_pron", (0.0, 0.0, 0.0), (0.0, -forearm, 0.0), fore_r),
        *upper_arm("l"),
        ("l_fore", "l_pron", (0.0, 0.0, 0.0), (0.0, -forearm, 0.0), fore_r),
    )
    # where even a held-out arm cannot hang beside so deep a torso, nothing is claimed
    armpit_x = x + 0.35 * upper * sin(ARMS_OUT_RAD)
    unchecked = () if armpit_x >= torso_r + upper_r + 0.004 else \
        (("torso", "r_upper"), ("torso", "l_upper"))
    return Body(id=id, source=source, unchecked=unchecked, joints=joints, capsules=capsules,
                eye=(0.0, eye[0], eye[1]), upper=upper, forearm=forearm, grip=grip,
                shoulder_x=x, footprint=round(x + upper_r + 0.035, 4),
                height=round(stature - 0.06, 4), surface_outside_m=surface_outside_m)


SYNTHETIC = build(
    "synthetic-reduced-v1", SOURCE, hip=0.95, shoulder=(0.19, 0.47, 0.0), upper=0.31,
    forearm=0.27, grip=0.085, torso=(0.13, 0.0), head=(0.66, 0.0, 0.10), eye=(0.67, -0.09),
    upper_r=0.045, fore_r=0.032, leg_x=0.09, leg_r=0.075, foot=(0.038, -0.15, 0.02),
    stature=1.71)
shapes, human, self_pairs = SYNTHETIC.shapes, SYNTHETIC.human, SYNTHETIC.self_pairs


def from_gnm(model, seed, index):
    """Body `index` of the GNM cohort `seed`, standing: joint distances give the lengths,
    the model's surface the radii. `model` is an `engine.humans.BodyModel`."""
    coefficients = model.sample(index + 1, seed).coefficients[index]
    posed = model.pose(coefficients, surface=True)
    at, vertices = posed.landmarks, posed.vertices
    weights = np.asarray(model.rig.skinning_weights)
    if weights.shape[0] != len(vertices):
        weights = weights.T
    bone = np.array(model.rig.joint_names)[weights.argmax(1)]
    floor, pivot = vertices[:, 1].min(), at["hips"]

    def of(*names):
        return vertices[np.isin(bone, names)]

    def sides(a, b):
        return float(np.mean([np.linalg.norm(at[f"{s}_{a}"] - at[f"{s}_{b}"])
                              for s in ("right", "left")]))

    def limb(bones, a, b):
        """(radius, furthest) over the middle of both sides' segment."""
        found = []
        for s in ("right", "left"):
            points, axis = of(*(f"{s}_{n}" for n in bones)), at[f"{s}_{b}"] - at[f"{s}_{a}"]
            along = (points - at[f"{s}_{a}"]) @ axis / (axis @ axis)
            off = np.linalg.norm(points - at[f"{s}_{a}"] - np.outer(along, axis), axis=1)
            found.append(off[(along >= 0.2) & (along <= 0.8)])
        off = np.concatenate(found)
        return float(np.percentile(off, 95)), float(off.max())

    upper_r, upper_far = limb(("arm",), "arm", "elbow")
    fore_r, fore_far = limb(("elbow",), "elbow", "hand")
    leg_r, leg_far = limb(("leg", "knee"), "leg", "foot")
    shoulder_x = float(abs(at["right_arm"][0] - at["left_arm"][0]) / 2)
    up = float((at["right_arm"][1] + at["left_arm"][1]) / 2 - pivot[1])
    spine = of("spine_1", "spine_2", "spine_3")
    # as deep as the model's trunk; one round capsule cannot also be as wide
    torso_r = float(np.ptp(spine[:, 2])) / 2
    torso_z = float((spine[:, 2].max() + spine[:, 2].min()) / 2 - pivot[2])
    head = of("head", "left_eye", "right_eye")
    middle = (head.max(0) + head.min(0)) / 2
    feet = of("right_foot", "right_toe_base")
    foot_r = float(np.ptp(feet[:, 1])) / 2

    def mm(value):  # derived numbers are rounded so that a rebuilt body is the same body
        return round(float(value), 3)

    def beyond(points, a, b, radius):
        """How far the furthest of `points` is outside the capsule from `a` to `b`."""
        a, b = np.asarray(a, float), np.asarray(b, float)
        axis = b - a
        t = np.clip((points - a) @ axis / max(axis @ axis, 1e-12), 0, 1)
        return float(np.linalg.norm(points - a - np.outer(t, axis), axis=1).max()) - radius

    def placed(y, z=0.0, x=0.0):  # from the lean pivot into the model's coordinates
        return (pivot[0] + x, pivot[1] + y, pivot[2] + z)

    trunk = of("hips", "spine_1", "spine_2", "spine_3", "neck", "right_shoulder", "left_shoulder")
    head_at = placed(middle[1] - pivot[1], middle[2] - pivot[2])
    outside = [beyond(trunk, placed(0.05, torso_z), placed(up - 0.07, torso_z), torso_r),
               beyond(head, head_at, head_at, float(np.ptp(head[:, 0]) / 2))]
    for s in ("right", "left"):
        # limbs as they would be posed like the model's; hands are a two-pad gripper
        for bones, a, b, radius in ((("arm",), "arm", "elbow", upper_r),
                                    (("elbow",), "elbow", "hand", fore_r),
                                    (("leg", "knee"), "leg", "foot", leg_r)):
            outside.append(beyond(of(*(f"{s}_{n}" for n in bones)), at[f"{s}_{a}"],
                                  at[f"{s}_{b}"], radius))
        foot = of(f"{s}_foot", f"{s}_toe_base")
        low, high = foot[:, 2].min() + foot_r, foot[:, 2].max() - foot_r
        centre = at[f"{s}_foot"][0]
        outside.append(beyond(foot, (centre, floor + foot_r, low), (centre, floor + foot_r, high),
                              foot_r))

    return build(
        f"gnm-v4-{seed}-{index}", GNM_SOURCE, hip=mm(pivot[1] - floor),
        shoulder=(mm(shoulder_x), mm(up), mm(at["right_arm"][2] - pivot[2])),
        upper=mm(sides("arm", "elbow")), forearm=mm(sides("elbow", "hand")),
        grip=mm(sides("hand", "hand_middle_1")), torso=(mm(torso_r), mm(torso_z)),
        head=(mm(middle[1] - pivot[1]), mm(middle[2] - pivot[2]), mm(np.ptp(head[:, 0]) / 2)),
        eye=(mm(at["eye_midpoint"][1] - pivot[1]), mm(at["eye_midpoint"][2] - pivot[2])),
        upper_r=mm(upper_r), fore_r=mm(fore_r),
        leg_x=mm(abs(at["right_leg"][0] - at["left_leg"][0]) / 2), leg_r=mm(leg_r),
        foot=(mm(foot_r), mm(feet[:, 2].min() + foot_r - pivot[2]),
              mm(feet[:, 2].max() - foot_r - pivot[2])),
        stature=mm(vertices[:, 1].max() - floor), surface_outside_m=mm(max(outside)))


def _neighbours():
    """Links that share a joint or a socket, so their capsules always overlap."""
    out = {("torso", "head"), ("torso", "l_leg"), ("torso", "r_leg"), ("l_leg", "r_leg"),
           ("l_leg", "l_foot"), ("r_leg", "r_foot")}
    for p in ("r", "l"):
        hand = (f"{p}_palm", f"{p}_thumb", f"{p}_finger")
        socket = f"{p}_socket"  # only a body whose shoulders sit inside its torso has one
        out |= {(f"{p}_upper", f"{p}_fore"), (socket, f"{p}_upper"), (socket, "torso")}
        out |= {(f"{p}_fore", part) for part in hand}
        out |= {(hand[0], hand[1]), (hand[0], hand[2]), (hand[1], hand[2])}
    return out


