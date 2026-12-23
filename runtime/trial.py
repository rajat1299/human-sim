"""One trial: a compiled scene and task, planned, independently verified and recorded.

The body is the synthetic reduced one, so every outcome is `unknown`. What the geometry
did show is in each attempt's checks.
"""
import json
from pathlib import Path

import world
from contracts import Outcome, Trajectory
from contracts.provenance import canonical_digest, evidence_digest, make_trial
from engine.humans import reduced
from engine.verify.articulated import verify
from studies.scenarios.load import load
from tasks import compile_task
from world.scene import site

from .execution import revision

SCOPE = "kinematic_reduced_body_v1"
FACT = "fact:"  # solver_config keys for supplied synthetic scene facts


def prepare(source, design="base", facts=None):
    """(scenario, compiled scene, compiled task, edits) for one design of a study or task."""
    scenario = load(source)
    if scenario.scene is None or scenario.task is None:
        raise ValueError(f"{scenario.spec.id}: no registered scene to compile")
    scene, edits = scenario.scene, {}
    if scenario.designs:
        if design not in scenario.designs:
            raise ValueError(f"unknown design {design}")
        scene = scenario.designs[design]
        chosen = next(d for d in scenario.spec.designs if d.id == design)
        edits = {name: scene.parameter(name) for name, _ in chosen.edits_m}
    elif design != "base":
        raise ValueError("this task declares no designs")
    task = scenario.task
    if facts:
        # measured facts are scene overrides; rebuild with them on top of the design
        reference = scenario.spec.scene if hasattr(scenario.spec, "scene") else scene.name
        if not str(reference).startswith("registry://"):
            raise ValueError("facts need a study that names its scene")
        scene = world.compile_scene(reference, {**edits, **facts})
    if facts or scenario.designs:
        task = compile_task(scenario.spec, scene.scene, scene_digest=scene.digest)
    return scenario, scene, task, edits


def _entry(scene, task):
    for fact in task.initial:
        subject, at, place = fact.partition(".at_")
        if at and subject == task.actors[0].id and "pose" in scene.sites.get(place, {}):
            point = site(scene, f"{place}.pose")
            return float(point[0]), float(point[2])
    raise ValueError("the task does not say where the actor starts")


def _reasons(record, task, checks):
    """Why this can never read `pass`, whatever the geometry showed."""
    out = ["synthetic_body", "capabilities_unsourced", "dynamics_not_checked",
           "balance_and_gait_not_modelled"]
    if record.strength_curves:
        out.append("synthetic_grip_force")
    out += [f"{c['predicate']}:{c['reason']}" for c in checks if c["status"] != "pass"]
    return list(dict.fromkeys(out))


def _attempt_id(trial_key, strategy, trajectory):
    return evidence_digest(trial_key, canonical_digest([strategy, trajectory]))


def _checks(attempt_id, found):
    return [dict(schema="human-sim.check.v1", scope=SCOPE, **check, evidence=attempt_id)
            for check in found]


def run_trial(source, *, design="base", policy="standing", stances=("step",), facts=None,
              grip_force_n=None, seed=0):
    """Returns a contracts.Outcome as JSON data.

    Attempts run in order (stance mode, then hand) and stop at the first one with no
    failed or unplanned step that this engine implements. `facts` and `grip_force_n` are
    synthetic inputs, recorded as such.
    """
    from engine.motion import articulated as planner

    scenario, scene, task, edits = prepare(source, design, facts)
    spec = scenario.spec
    policies = {p.id: p for p in getattr(spec, "policies", ())}
    if policies and policy not in policies:
        raise ValueError(f"unknown policy {policy}")
    chosen = policies.get(policy)
    record = reduced.human(grip_force_n)
    settings = {"planner": "articulated-v1", "stances": ",".join(stances),
                **{FACT + k: v for k, v in (facts or {}).items()}}
    if grip_force_n is not None:
        settings["grip_force_n"] = float(grip_force_n)
    base = scenario.scene.digest
    trial = make_trial(
        input_digest=canonical_digest(spec.model_dump(mode="json", by_alias=True)),
        scene=scene.name, scene_revision=scene.digest, base_scene_revision=base,
        design=design, edits=edits, task=spec.id, humans=[record.id], policy=policy,
        cohort="fixture", draw=0, weight=1.0, cluster=record.id, groups=[f"policy={policy}"],
        nuisance=None, uncertainty_draw={}, seeds={"planner": seed},
        fidelity="synthetic_reduced_body", validation_scope=SCOPE,
        solver_config={**settings, "producer": canonical_digest(revision())},
        asset_hashes={"scene": scene.digest, "task": task.digest(),
                      "humans": {record.id: reduced.digest(record)}})

    unsupported = []
    if len(task.actors) != 1:
        unsupported.append("multiple_actors_not_implemented")
    if chosen and chosen.device:
        unsupported.append("mobility_device_not_implemented")
    attempts, best, best_score = [], None, None
    hands = ("r", "l") if not chosen or "switch_hand" in chosen.strategies else ("r",)
    for stance in () if unsupported else stances:
        for hand in hands:
            plan = planner.attempt(scene, task, _entry(scene, task), hand, stance == "fixed", seed)
            trajectory = Trajectory.model_validate_json(json.dumps(planner.trajectory(
                scene, plan["states"], trial.trial_key))).model_dump(mode="json", by_alias=True)
            report = verify(record, scene, task, trajectory)
            failed = plan["failed"]
            reasons = [f"planner:{failed[0]}:{failed[1]}"] if failed else []
            strategy = f"{stance}/{hand}"
            key = _attempt_id(trial.trial_key, strategy, trajectory)
            attempts.append(dict(id=key, strategy=strategy, status=report["status"],
                                 reasons=reasons, trajectory=trajectory,
                                 checks=_checks(key, report["checks"])))
            done = sum(c["status"] == "pass" and c["predicate"].startswith("step:")
                       for c in report["checks"])
            score = (not any(c["status"] == "fail" for c in report["checks"]), done)
            if best_score is None or score > best_score:
                best, best_score = (report, attempts[-1]), score
            if score[0] and not failed:
                break
        else:
            continue
        break

    found = best[0]["checks"] if best else []
    reasons = _reasons(record, task, found) + unsupported
    if best:
        reasons += best[1]["reasons"]
    data = {"schema": "human-sim.outcome.v1", "trial_key": trial.trial_key,
            "trial": trial.model_dump(mode="json"), "status": "unknown", "attempts": attempts,
            "witness": None, "certificate": None, "reasons": reasons,
            "checks": best[1]["checks"] if best else [], "elapsed_s": None, "resources": {},
            "validation": None}
    return Outcome.model_validate_json(json.dumps(data, allow_nan=False)).model_dump(mode="json")


def recheck(source, outcome):
    """Re-verify every recorded trajectory. The planner is not imported.

    Raises when the record was made from other inputs or its checks do not reproduce.
    """
    outcome = Outcome.model_validate_json(json.dumps(outcome))
    trial = outcome.trial
    config = trial.solver_config
    facts = {k[len(FACT):]: v for k, v in config.items() if k.startswith(FACT)}
    scenario, scene, task, edits = prepare(source, trial.design, facts)
    record = reduced.human(config.get("grip_force_n"))
    if (trial.input_digest != canonical_digest(scenario.spec.model_dump(mode="json", by_alias=True))
            or trial.scene_revision != scene.digest or trial.edits != edits
            or trial.base_scene_revision != scenario.scene.digest
            or trial.asset_hashes.task != task.digest()
            or trial.asset_hashes.humans != {record.id: reduced.digest(record)}):
        raise ValueError("outcome was made from different inputs")
    if config.get("producer") != canonical_digest(revision()):
        raise ValueError("producer revision mismatch")
    if outcome.status != "unknown" or outcome.validation is not None:
        raise ValueError("a synthetic-body trial cannot be decisive")
    recorded = []
    for attempt in outcome.attempts:
        trajectory = attempt.trajectory.model_dump(mode="json", by_alias=True)
        report = verify(record, scene, task, trajectory)
        key = _attempt_id(trial.trial_key, attempt.strategy, trajectory)
        if attempt.id != key:
            raise ValueError(f"attempt {attempt.strategy} is not the recorded motion")
        expected = _checks(key, report["checks"])
        given = [c.model_dump(mode="json", by_alias=True) for c in attempt.checks]
        if attempt.status != report["status"] or \
                json.dumps(given, sort_keys=True) != json.dumps(
                    json.loads(json.dumps(expected)), sort_keys=True):
            raise ValueError(f"checks do not reproduce for {attempt.strategy}")
        recorded.append(given)
    if outcome.checks and [c.model_dump(mode="json", by_alias=True) for c in outcome.checks] \
            not in recorded:
        raise ValueError("outcome checks belong to no attempt")
    return {"integrity": "valid", "scope": SCOPE, "attempts": len(outcome.attempts)}


def write(outcome, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        json.dump(outcome, output, allow_nan=False)
