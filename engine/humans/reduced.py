"""A synthetic reduced body: capsules on a kinematic chain.

Every number here is authored to exercise planning and verification. None is measured, and
none describes a person or a population. GNM body geometry is not used. A trial run on
this body must stay `unknown`.

Actor frame: +x is the person's right, +y up, -z forward (yaw 0 faces -z).
"""
from itertools import combinations

from contracts import Human, Transform
from contracts.provenance import canonical_digest

SOURCE = "authored_synthetic"
UPPER_M, FOREARM_M, GRIP_M = 0.31, 0.27, 0.085  # shoulder-elbow, elbow-wrist, wrist-grip
ARM_REACH_M = UPPER_M + FOREARM_M + GRIP_M
MAX_APERTURE_M = 0.09
FINGER_RADIUS_M = 0.01


def _arm(p, side):
    """(joint, parent, offset in the parent frame, rotation axis, limits)."""
    return (
        (f"{p}_flex", "lean", (0.19 * side, 0.47, 0.0), (1, 0, 0), (-0.9, 3.0)),
        (f"{p}_abd", f"{p}_flex", (0.0, 0.0, 0.0), (0, 0, side), (-0.5, 2.4)),
        (f"{p}_rot", f"{p}_abd", (0.0, 0.0, 0.0), (0, side, 0), (-1.6, 1.6)),
        (f"{p}_elbow", f"{p}_rot", (0.0, -UPPER_M, 0.0), (1, 0, 0), (0.0, 2.5)),
        (f"{p}_pron", f"{p}_elbow", (0.0, 0.0, 0.0), (0, side, 0), (-1.7, 1.7)),
        (f"{p}_wflex", f"{p}_pron", (0.0, -FOREARM_M, 0.0), (1, 0, 0), (-1.2, 1.2)),
        (f"{p}_wdev", f"{p}_wflex", (0.0, 0.0, 0.0), (0, 0, side), (-0.6, 0.6)),
    )


JOINTS = (("lean", "root", (0.0, 0.95, 0.0), (-1, 0, 0), (0.0, 0.8)), *_arm("r", 1), *_arm("l", -1))
JOINT_NAMES = tuple(j[0] for j in JOINTS)
GRIPS = ("r_grip", "l_grip")  # aperture between the finger pads, metres
EYE = ("lean", (0.0, 0.67, -0.09))

# (link, frame, end a, end b, radius). Hands are added per aperture by `shapes`.
_BODY = (
    ("torso", "lean", (0.0, 0.05, 0.0), (0.0, 0.40, 0.0), 0.13),
    ("head", "lean", (0.0, 0.66, 0.0), (0.0, 0.66, 0.0), 0.10),
    ("l_leg", "root", (-0.09, 0.09, 0.0), (-0.09, 0.88, 0.0), 0.075),
    ("r_leg", "root", (0.09, 0.09, 0.0), (0.09, 0.88, 0.0), 0.075),
    ("l_foot", "root", (-0.09, 0.04, -0.15), (-0.09, 0.04, 0.02), 0.038),
    ("r_foot", "root", (0.09, 0.04, -0.15), (0.09, 0.04, 0.02), 0.038),
    ("r_upper", "r_rot", (0.0, -0.02, 0.0), (0.0, -UPPER_M, 0.0), 0.045),
    ("r_fore", "r_pron", (0.0, 0.0, 0.0), (0.0, -FOREARM_M, 0.0), 0.032),
    ("l_upper", "l_rot", (0.0, -0.02, 0.0), (0.0, -UPPER_M, 0.0), 0.045),
    ("l_fore", "l_pron", (0.0, 0.0, 0.0), (0.0, -FOREARM_M, 0.0), 0.032),
)


def shapes(apertures):
    """All capsules for the apertures {"r_grip": m, "l_grip": m}."""
    out = list(_BODY)
    for p in ("r", "l"):
        x = apertures[f"{p}_grip"] / 2 + FINGER_RADIUS_M
        frame = f"{p}_wdev"
        out += [(f"{p}_palm", frame, (-x, -0.03, 0.0), (x, -0.03, 0.0), 0.015),
                (f"{p}_thumb", frame, (-x, -0.03, 0.0), (-x, -0.097, 0.0), FINGER_RADIUS_M),
                (f"{p}_finger", frame, (x, -0.03, 0.0), (x, -0.097, 0.0), FINGER_RADIUS_M)]
    return out


def _neighbours():
    """Links that share a joint or a socket, so their capsules always overlap."""
    out = {("torso", "head"), ("torso", "l_leg"), ("torso", "r_leg"), ("l_leg", "r_leg"),
           ("l_leg", "l_foot"), ("r_leg", "r_foot")}
    for p in ("r", "l"):
        hand = (f"{p}_palm", f"{p}_thumb", f"{p}_finger")
        out |= {(f"{p}_upper", f"{p}_fore")}
        out |= {(f"{p}_fore", part) for part in hand}
        out |= {(hand[0], hand[1]), (hand[0], hand[2]), (hand[1], hand[2])}
    return out


def self_pairs():
    """Every link pair that must not intersect: all of them but the true neighbours."""
    links = [link for link, *_ in shapes(dict.fromkeys(GRIPS, 0.05))]
    apart = _neighbours()
    return [(a, b) for a, b in combinations(links, 2)
            if (a, b) not in apart and (b, a) not in apart]


def human(grip_force_n=None):
    """The shared record. `grip_force_n` is a labeled synthetic capability, or absent."""
    identity = (0.0, 0.0, 0.0, 1.0)
    return Human(
        schema="human-sim.human.v1", id="synthetic-reduced-v1", coefficients=(),
        skeleton="synthetic-reduced-v1", surface="synthetic-capsules-v1",
        frames={name: Transform(translation=offset, rotation=identity)
                for name, _, offset, _, _ in JOINTS},
        landmarks={"eye": EYE[1]}, masses=None, inertia=None,
        envelopes={name: limits for name, _, _, _, limits in JOINTS},
        strength_curves=None if grip_force_n is None else
        {"grip_force_n": ((0.0, float(grip_force_n)),)},
        device=None, strategies=("step", "lean", "switch_hand"),
        provenance={"geometry": SOURCE, "envelopes": SOURCE,
                    **({"grip_force_n": SOURCE} if grip_force_n is not None else {})})


def digest(record):
    """Covers the capsules and chain as well as the record, which only names them."""
    return canonical_digest({"human": record.model_dump(mode="json"), "joints": JOINTS,
                             "shapes": shapes(dict.fromkeys(GRIPS, 0.05))})
