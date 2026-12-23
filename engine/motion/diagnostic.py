"""Static planar wrist IK. This scope excludes path, grasp and dynamics."""
from math import dist, sqrt

from engine.verify.fixture import check_pose, scene, sight


def _solve(s):
    shoulder, target = s["shoulder"], s["wrist"]
    a, b = s["a"], s["b"]
    d = dist(shoulder, target)
    margin = a + b - d
    row = dict(**sight(s), outer_margin_mm=round(margin * 1000, 4),
               shoulder_m=shoulder, target_m=target, distance_m=d,
               arm_length_m=a + b, branches=[], scope="fixed_planar_endpoint")
    if margin < -s["tolerance"]:
        return dict(row, reach="fail", reason="outside_outer_bound")
    if abs(a - b) - d > s["tolerance"]:
        return dict(row, reach="fail", reason="inside_inner_bound")
    if d == 0 or shoulder[0] != target[0]:
        return dict(row, reach="unknown", reason="unsupported_direction")
    length = min(a + b, max(d, abs(a - b)))
    uy, uz = [(q - p) / d for p, q in zip(shoulder[1:], target[1:])]
    x, y, z = shoulder
    wrist = [x, y + length * uy, z + length * uz]
    along = (length * length + a * a - b * b) / (2 * length)
    offset = sqrt(max(0, a * a - along * along))
    for k in (offset, -offset):
        elbow = [x, y + along * uy - k * uz, z + along * uz + k * uy]
        row["branches"].append(check_pose(s, elbow, wrist))
    for pose in sorted(row["branches"], key=lambda p: -p["elbow_m"][1]):
        if pose["status"] == "pass":
            return dict(row, reach="pass", witness=pose, flexion_deg=pose["flexion_deg"],
                        witness_elbow_mm=[round(v * 1000, 4) for v in pose["elbow_m"]])
    return dict(row, reach="unknown", reason="no_verified_branch")


def evaluate_fixture(raw_dict):
    return {v["id"]: _solve(scene(raw_dict, v)) for v in raw_dict["variants"]}
