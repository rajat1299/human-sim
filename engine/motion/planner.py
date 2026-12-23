"""Bounded joint route search with synchronized waits and optional waypoints."""
from itertools import islice, product
from math import dist

from engine.verify import verify
from engine.verify.domain import stop_radius, validate_trial


def _routes(actor, waits, reach):
    start, goal = actor["start"], actor["goal"]
    length = dist(start, goal)
    if length <= reach + 1e-9:
        yield "stay", [(0., start)]
        return
    if actor.get("fixed"):
        return
    for delay in waits:
        for i, waypoints in enumerate([[], *actor.get("routes", [])]):
            knots = [(0., start)]
            if delay:
                knots.append((delay, start))
            for target in [*waypoints, goal]:
                t, p = knots[-1]
                d = dist(p, target)
                if d == 0:
                    continue
                if target is goal:
                    if d <= reach + 1e-9:
                        break
                    target = [x + (y - x) * (1 - reach / d) for x, y in zip(p, target)]
                    d -= reach
                knots.append((t + d / actor["speed_m_s"], target))
            yield f"route-{i}/wait-{delay:g}", knots


def _sample(knots, t):
    for (t0, p), (t1, q) in zip(knots, knots[1:]):
        if t0 <= t < t1:
            v = [(y - x) / (t1 - t0) for x, y in zip(p, q)]
            return [x + speed * (t - t0) for x, speed in zip(p, v)], v
    return knots[-1][1], [0., 0., 0.]


def _trajectory(trial, choice):
    times = sorted({t for _, knots in choice for t, _ in knots})
    if len(times) == 1:
        times.append(trial["deadline_s"])
    samples = []
    for t in times:
        roots, controls = {}, {}
        for actor, (_, knots) in zip(trial["actors"], choice):
            p, velocity = _sample(knots, t)
            roots[actor["id"]] = dict(translation=p, rotation=[0, 0, 0, 1])
            controls[actor["id"]] = velocity
        samples.append(dict(t=t, roots=roots, controls=controls))
    return dict(schema="human-sim.trajectory.v1", trial_key=trial["id"], samples=samples)


def plan(trial):
    """Minimize makespan among verified proposals. Unsearched paths stay unknown."""
    try:
        validate_trial(trial)
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        return dict(status="error", reason=str(exc), trajectory=None, attempts=[])
    attempts = []
    best = None
    budget = trial.get("budget", 64)
    waits = trial.get("waits_s", [0., 1., 2.])
    for actor in trial["actors"]:
        radius = actor.get("goal_radius_m", 0.)
        if actor.get("fixed") and dist(actor["start"], actor["goal"]) > radius + trial.get("uncertainty_m", 0) + 1e-9:
            return dict(status="fail", reason="fixed_root_outside_goal", actor=actor["id"],
                        trajectory=None, attempts=[])
    choices = product(*(_routes(actor, waits, stop_radius(trial, actor))
                       for actor in trial["actors"]))
    for choice in islice(choices, budget):
        trajectory = _trajectory(trial, choice)
        duration = trajectory["samples"][-1]["t"]
        strategy = [label for label, _ in choice]
        if duration > trial["deadline_s"]:
            check = dict(status="fail", violations=[dict(reason="deadline")])
        else:
            check = verify(trial, trajectory)
        attempts.append(dict(strategy=strategy, duration_s=duration, check=check,
                             trajectory=trajectory))
        if check["status"] == "pass" and (best is None or duration < best["duration_s"]):
            best = attempts[-1]
    if best:
        return dict(status="pass", attempts=attempts, **best)
    reason = "budget_exhausted" if next(choices, None) is not None else "no_verified_route"
    return dict(status="unknown", reason=reason, trajectory=None, attempts=attempts)
