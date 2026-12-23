"""Check fixed-shoulder witnesses using link geometry, without invoking IK."""
from math import acos, degrees, dist, radians

from .domain import finite_number, vector
from .geometry import first_hit, lerp, segment_box


def scene(raw, variant):
    scale = {"mm": 0.001, "m": 1.0}[raw["units"]]
    body, policy = raw["body"], raw["policy"]
    dy, dz = variant["dy"], variant["target_dz"]

    def point(xyz, y=0, z=0):
        a, b, c = xyz
        return [a * scale, (b + y) * scale, (c + z) * scale]

    boxes = [(box["id"], point(box["min"]), point(box["max"]))
             for box in [*raw["fixed_boxes"], *variant.get("extra_boxes", [])]]
    shelf = raw["shelf"]
    boxes.append((shelf["id"], point(shelf["min"], dy), point(shelf["max"], dy)))
    return dict(shoulder=point(body["right_shoulder"]), eye=point(body["eye_midpoint"]),
                a=body["upper_arm"] * scale, b=body["forearm"] * scale,
                radius=body["capsule_radius"] * scale, wrist=point(raw["wrist"], dy, dz),
                mark=point(raw["mark"], dy, dz), boxes=boxes,
                limits=list(map(radians, policy["elbow_flexion_deg"])),
                clearance=policy["min_clearance"] * scale,
                tolerance=policy["wrist_tolerance"] * scale)


def sight(s):
    eye, target = s["eye"], s["mark"]
    hit = min(((t, name) for name, lo, hi in s["boxes"]
               if (t := first_hit(eye, target, lo, hi)) is not None), default=None)
    return dict(sight="fail" if hit else "pass", first_blocker=hit[1] if hit else None,
                hit_m=lerp(eye, target, hit[0]) if hit else None,
                eye_m=eye, mark_m=target)


def check_pose(s, elbow, wrist):
    shoulder = s["shoulder"]
    vector(wrist)
    vector(elbow)
    upper, lower = dist(shoulder, elbow), dist(elbow, wrist)
    if (abs(upper - s["a"]) > 1e-9 or abs(lower - s["b"]) > 1e-9
            or dist(wrist, s["wrist"]) > s["tolerance"] + 1e-12
            or max(abs(p[0] - shoulder[0]) for p in [elbow, wrist]) > 1e-9):
        return {"status": "fail", "reason": "invalid_link_geometry"}
    cosine = sum((e - a) * (w - e) for a, e, w in zip(shoulder, elbow, wrist)) / (upper * lower)
    angle = acos(max(-1, min(1, cosine)))
    elevation = acos(max(-1, min(1, (shoulder[1] - elbow[1]) / upper)))
    pairs = []
    for link, start, end in [("upper_arm", shoulder, elbow), ("forearm", elbow, wrist)]:
        for name, lo, hi in s["boxes"]:
            distance, t = segment_box(start, end, lo, hi)
            pairs.append((distance - s["radius"], link, name, lerp(start, end, t)))
    gap, link, obstacle, nearest = min(pairs)
    lo, hi = s["limits"]
    reason = None
    if not lo <= angle <= hi:
        reason = "flexion_limit"
    elif gap < s["clearance"]:
        reason = "clearance"
    return dict(status="fail" if reason else "pass", reason=reason,
                elbow_m=elbow, wrist_m=wrist, flexion_deg=round(degrees(angle), 4),
                elevation_deg=degrees(elevation), clearance_m=gap, nearest_pair=[link, obstacle],
                nearest_axis_point_m=nearest, clearance_margin_m=gap - s["clearance"])


def _same(actual, expected):
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_same(x, y) for x, y in zip(actual, expected)))
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_same(actual[k], v) for k, v in expected.items()))
    if type(expected) in (float, int):
        return finite_number(actual) and actual == expected
    return actual == expected


def branches_match(s, row, distance):
    """Check both planar solutions and deterministic choice without invoking the planner."""
    inner, outer = abs(s["a"] - s["b"]), s["a"] + s["b"]
    if distance > outer + s["tolerance"] or inner - distance > s["tolerance"]:
        return row.get("reach") == "fail" and row.get("branches") == [] and "witness" not in row
    if not distance or s["shoulder"][0] != s["wrist"][0]:
        return (row.get("reach") == "unknown" and row.get("reason") == "unsupported_direction"
                and row.get("branches") == [] and "witness" not in row)
    branches = row.get("branches")
    if not isinstance(branches, list) or len(branches) != 2:
        return False
    x, y, z = s["shoulder"]
    dy, dz = (s["wrist"][1] - y) / distance, (s["wrist"][2] - z) / distance
    length = min(outer, max(inner, distance))
    target = [x, y + length * dy, z + length * dz]
    for sign, branch in zip((1, -1), branches):
        elbow = branch["elbow_m"]
        if (not _same(branch, check_pose(s, elbow, target))
                or sign * ((elbow[2] - z) * dy - (elbow[1] - y) * dz) < -1e-12):
            return False
    passing = [b for b in branches if b["status"] == "pass"]
    if passing:
        return (row.get("reach") == "pass" and "reason" not in row
                and _same(row.get("witness"), max(passing, key=lambda b: b["elbow_m"][1])))
    return (row.get("reach") == "unknown" and row.get("reason") == "no_verified_branch"
            and "witness" not in row)


def verify_fixture(raw, result):
    """Recompute recorded endpoint witnesses, exclusions and visibility."""
    issues = []
    if not isinstance(result, dict):
        return {"status": "fail", "violations": ["invalid_result"]}
    if set(result) != {v["id"] for v in raw["variants"]}:
        issues.append("variant_ids")
    for variant in raw["variants"]:
        key = variant["id"]
        s, row = scene(raw, variant), result.get(key, {})
        if not isinstance(row, dict):
            issues.append(f"{key}.invalid_row")
            continue
        distance = dist(s["shoulder"], s["wrist"])
        margin = s["a"] + s["b"] - distance
        expected = dict(**sight(s), outer_margin_mm=round(margin * 1000, 4))
        expected.update(shoulder_m=s["shoulder"], target_m=s["wrist"], distance_m=distance,
                        arm_length_m=s["a"] + s["b"], scope="fixed_planar_endpoint")
        if any(k not in row or not _same(row[k], value) for k, value in expected.items()):
            issues.append(f"{key}.geometry")
        try:
            valid = branches_match(s, row, distance)
        except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
            valid = False
        if not valid and row.get("reach") != "fail":
            issues.append(f"{key}.pose")
            continue
        if row.get("reach") == "pass":
            try:
                pose = check_pose(s, row["witness"]["elbow_m"], row["witness"]["wrist_m"])
                elbow = [round(x * 1000, 4) for x in pose["elbow_m"]]
                if (not _same(row["witness"], pose) or pose["status"] != "pass"
                        or not _same(row["witness_elbow_mm"], elbow)
                        or not _same(row["flexion_deg"], pose["flexion_deg"])):
                    issues.append(f"{key}.pose")
            except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
                issues.append(f"{key}.pose")
        elif row.get("reach") == "fail":
            inner = abs(s["a"] - s["b"]) - dist(s["shoulder"], s["wrist"])
            if not valid or not ((margin < -s["tolerance"] and row.get("reason") == "outside_outer_bound")
                    or (inner > s["tolerance"] and row.get("reason") == "inside_inner_bound")):
                issues.append(f"{key}.exclusion")
        elif row.get("reach") != "unknown":
            issues.append(f"{key}.status")
        # a field this checker does not recompute must not pass as verified
        outcome = ({"witness", "witness_elbow_mm", "flexion_deg"} if row.get("reach") == "pass"
                   else {"reason"})
        if (not any(issue.startswith(f"{key}.") for issue in issues)
                and set(row) != {*expected, "reach", "branches", *outcome}):
            issues.append(f"{key}.fields")
    return {"status": "fail" if issues else "pass", "violations": issues}
