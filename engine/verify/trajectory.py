"""Replay piecewise constant translation controls for sphere assemblies.

Roots and devices retain their orientation. All tracks share a time grid.
This checker makes no claim about gait, balance, forces or skin surfaces.
"""
from heapq import heappop, heappush
from itertools import combinations
from math import cos, dist, hypot, isfinite, sin

from .domain import finite_number, stop_radius, validate_trial, vector
from .geometry import lerp, segment_box

EPS = 1e-9
ZERO = [0., 0., 0.]


def _shift(p, velocity, time):
    return [x + v * time for x, v in zip(p, velocity, strict=True)]


def _parts(actor, start, end):
    yield actor["id"], start, end, actor["radius_m"]
    for part in actor.get("parts", []):
        offset = part["offset_m"]
        yield actor["id"] + "/" + part["id"], _shift(start, offset, 1), _shift(end, offset, 1), part["radius_m"]


def _door_bound(door, a, b, radius, start, end, threshold=0.):
    """A rotating vertical panel. Bound the gap with a relative speed limit.

    Returns the smallest gap measured (an actual distance at an actual time, within
    0.1 mm of the minimum unless the budget runs out), its time, and "pass" only when
    the whole interval is proven at least `threshold` clear.
    """
    pivot, width = door["pivot_m"], door["width_m"]
    omega = door["omega_rad_s"]
    half = door["thickness_m"] / 2
    rate = dist(a, b) / (end - start) + abs(omega) * hypot(width, half)

    def gap(t):
        x, y, z = _shift(lerp(a, b, (t - start) / (end - start)), pivot, -1)
        angle = door["initial_rad"] + omega * t
        u = x * cos(angle) + z * sin(angle)
        v = z * cos(angle) - x * sin(angle)
        return hypot(max(0, -u, u - width), max(0, -y, y - door["height_m"]),
                     max(0, abs(v) - half)) - radius

    best = min((gap(start), start), (gap(end), end))
    pending = []

    def push(lo, hi):
        nonlocal best
        mid = (lo + hi) / 2
        measured = gap(mid)
        best = min(best, (measured, mid))
        heappush(pending, (measured - rate * (hi - lo) / 2, lo, hi))

    push(start, end)
    for _ in range(4096):
        lower, lo, hi = pending[0]
        if (lower >= best[0] - 1e-4 and (lower >= threshold or best[0] < threshold)) or hi - lo < 1e-8:
            break
        heappop(pending)
        push(lo, (lo + hi) / 2)
        push((lo + hi) / 2, hi)
    lower = pending[0][0]
    status = "pass" if lower >= threshold else "fail" if best[0] < 0 else "unknown"
    return (*best, status)


def _validate(trial, trajectory):
    if trajectory["schema"] != "human-sim.trajectory.v1" or trajectory["trial_key"] != trial["id"]:
        raise ValueError("trajectory identity")
    samples = trajectory["samples"]
    if not isinstance(samples, list):
        raise ValueError("invalid samples")
    ids = {a["id"] for a in trial["actors"]}
    if (not ids or len(ids) != len(trial["actors"]) or len(samples) < 2
            or samples[0]["t"] != 0 or samples[-1]["t"] > trial["deadline_s"]):
        raise ValueError("invalid actors or time range")
    for sample in samples:
        # this model checks roots and controls only, so it must not certify anything else
        claims = [k for k, v in sample.items()
                  if k not in ("t", "roots", "controls") and v not in (None, [], (), {})]
        if claims:
            raise ValueError(f"unverified sample fields {sorted(claims)}")
        if (not isinstance(sample["roots"], dict) or not isinstance(sample["controls"], dict)
                or set(sample["roots"]) != ids or set(sample["controls"]) != ids
                or not finite_number(sample["t"])):
            raise ValueError("incomplete sample")
        for name, root in sample["roots"].items():
            vector(root["rotation"], 4)
            if root["rotation"] != [0, 0, 0, 1]:
                raise ValueError("unsupported orientation")
            for v in (root["translation"], sample["controls"][name]):
                vector(v)
    if any(v != ZERO for v in samples[-1]["controls"].values()):
        raise ValueError("missing terminal stop")


def _verify(trial, trajectory):
    validate_trial(trial)
    _validate(trial, trajectory)
    samples = trajectory["samples"]
    failures, pending = [], []
    positions = {a["id"]: a["start"] for a in trial["actors"]}
    closest = None
    drift = 0.
    uncertainty = trial.get("uncertainty_m", 0.)
    if uncertainty < 0 or not isfinite(uncertainty):
        raise ValueError("invalid uncertainty")

    def record(gap, time, pair, status=None):
        nonlocal closest
        if not isfinite(gap):
            raise ValueError("nonfinite separation")
        evidence = dict(pair=pair, clearance_m=gap, t=time)
        if closest is None or gap < closest["clearance_m"]:
            closest = evidence
        if status == "unknown" or abs(gap) < uncertainty:
            pending.append(dict(evidence, reason="uncertain_separation"))
        elif gap < 0:
            failures.append(dict(evidence, reason="collision"))

    # the world keeps moving after arrival, so hold the stopped actors until the deadline
    last = samples[-1]
    held = [{**last, "t": trial["deadline_s"]}] if last["t"] < trial["deadline_s"] else []
    for sample, following in zip(samples, [*samples[1:], *held]):
        start, end = sample["t"], following["t"]
        dt = end - start
        if dt <= 0:
            raise ValueError("nonmonotonic time")
        assemblies = []
        for actor in trial["actors"]:
            name = actor["id"]
            a = positions[name]
            v = sample["controls"][name]
            b = _shift(a, v, dt)
            drift = max(drift, dist(a, sample["roots"][name]["translation"]),
                        dist(b, following["roots"][name]["translation"]))
            if actor.get("fixed") and dist(b, actor["start"]) > EPS:
                failures.append(dict(reason="fixed_root", actor=name, t=end))
            if abs(v[1]) > EPS or dist(v, ZERO) > actor["speed_m_s"] + EPS:
                failures.append(dict(reason="velocity_limit", actor=name, t=start))
            positions[name] = b
            parts = list(_parts(actor, a, b))
            assemblies.append(parts)
            for part, p, q, radius in parts:
                for box in trial.get("boxes", []):
                    velocity = box.get("velocity_m_s", ZERO)
                    gap, u = segment_box(_shift(p, velocity, -start), _shift(q, velocity, -end),
                                         box["min"], box["max"])
                    record(gap - radius, start + dt * u, [part, box["id"]])
                for door in trial.get("doors", []):
                    gap, t, status = _door_bound(door, p, q, radius, start, end, uncertainty)
                    record(gap, t, [part, door["id"]], status)
        for first, second in combinations(assemblies, 2):
            for name, p, q, r in first:
                for other, x, y, s in second:
                    gap, u = segment_box(_shift(p, x, -1), _shift(q, y, -1), ZERO, ZERO)
                    record(gap - r - s, start + dt * u, [name, other])
    if drift > EPS:
        failures.append(dict(reason="replay_drift", drift_m=drift))
    for actor in trial["actors"]:
        name = actor["id"]
        margin = actor.get("goal_radius_m", 0) - dist(positions[name], actor["goal"])
        if margin < -uncertainty - EPS:
            failures.append(dict(reason="goal", actor=name, t=samples[-1]["t"]))
        elif margin < uncertainty - EPS:
            pending.append(dict(reason="uncertain_goal", actor=name, t=samples[-1]["t"]))
    return dict(status="fail" if failures else "unknown" if pending else "pass",
                violations=failures, unresolved=pending, closest=closest, max_drift_m=drift,
                min_clearance_m=closest["clearance_m"] if closest else None,
                scope="continuous_translating_spheres_v1")


def verify(trial, trajectory):
    """Verify a recorded attempt, without drawing conclusions about other routes."""
    try:
        return _verify(trial, trajectory)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
        return dict(status="error", violations=[{"reason": str(exc)}], min_clearance_m=None)


def verify_route(trial, trajectory, choices):
    """Check the declared joint route, even if its duration precludes a witness."""
    samples = trajectory["samples"]
    end = samples[-1]["t"]
    _validate({**trial, "deadline_s": max(end, trial["deadline_s"])}, trajectory)
    times = {0.}
    for actor, (_, delay, waypoints) in zip(trial["actors"], choices, strict=True):
        name = actor["id"]
        point = actor["start"]
        events = [(0., point)]
        if delay:
            events.append((delay, point))
        # Only the final approach may stop at the goal radius.
        for index, target in enumerate([*waypoints, actor["goal"]]):
            final = index == len(waypoints)
            radius = stop_radius(trial, actor) if final else 0.
            distance = dist(point, target)
            if distance <= radius + (EPS if final else 0):
                continue
            arrival = events[-1][0] + (distance - radius) / actor["speed_m_s"]
            point = ([a + (b - a) * (1 - radius / distance) for a, b in zip(point, target)]
                     if final else target)
            events.append((arrival, point))
        times.update(t for t, _ in events)
        segment = 0
        for sample in samples:
            t = sample["t"]
            while segment + 1 < len(events) and events[segment + 1][0] <= t:
                segment += 1
            start, origin = events[segment]
            velocity = ZERO
            if segment + 1 < len(events):
                finish, target = events[segment + 1]
                velocity = [(b - a) / (finish - start) for a, b in zip(origin, target)]
            if (dist(sample["roots"][name]["translation"], _shift(origin, velocity, t - start)) > EPS
                    or dist(sample["controls"][name], velocity) > EPS):
                raise ValueError("trajectory does not follow declared route")
    if len(times) == 1:
        times.add(trial["deadline_s"])
    if [sample["t"] for sample in samples] != sorted(times):
        raise ValueError("trajectory does not follow declared timing")
