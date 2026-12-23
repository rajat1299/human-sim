"""One trial: a compiled scene and task, planned, independently verified and recorded.

The body is the synthetic reduced one, so every outcome is `unknown`. What the geometry
did show is in each attempt's checks.
"""
import json
from pathlib import Path

import world
from contracts import Attempt, Check, Outcome, Trajectory, outcome_reference
from contracts.provenance import canonical_digest, evidence_digest, make_trial
from engine.humans import reduced
from engine.verify.articulated import verify
from studies.scenarios.load import REGISTRY, Registry, _check_measurements, load
from tasks import compile_task
from world.scene import site

from .execution import revision

SCOPE = "kinematic_reduced_body_v1"
FACT = "fact:"  # solver_config keys for supplied synthetic scene facts
MEASURED = ("mass_kg", "friction")  # the only facts a caller may supply; geometry is the design's
# what a re-check cannot establish from a record and its inputs
NOT_REVERIFIED = ("that the motions came from the planner", "that the planner used this seed")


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
        for name, value in facts.items():
            if name.rpartition(".")[2] not in MEASURED or type(value) not in (int, float):
                raise ValueError(f"only {MEASURED} may be supplied, not {name}={value!r}")
        # measured facts are scene overrides; rebuild with them on top of the design
        book = Registry.model_validate_json(REGISTRY.read_text())
        reference = getattr(scenario.spec, "scene", None) \
            or book.scenarios[scenario.spec.id]["scene"]
        entry = book.entries[reference]
        scene = world.compile_scene(entry.world, {**entry.overrides, **edits, **facts})
        _check_measurements(scenario.spec.id, scene)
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


class _Trial:
    """Everything about a trial that follows from its inputs alone."""

    def __init__(self, source, design, policy, stances, facts, grip_force_n, seed):
        scenario, self.scene, self.task, edits = prepare(source, design, facts)
        spec = scenario.spec
        policies = {p.id: p for p in getattr(spec, "policies", ())}
        if policy not in (policies or ("standing",)):
            raise ValueError(f"unknown policy {policy}")
        chosen = policies.get(policy)
        if grip_force_n is not None and (type(grip_force_n) not in (int, float)
                                         or not grip_force_n > 0):
            raise ValueError("grip force must be a positive number")
        if not stances or set(stances) - {"step", "fixed"}:
            raise ValueError("stances are 'step' and 'fixed'")
        record = self.record = reduced.human(grip_force_n)
        self.facts = dict(facts or {})
        settings = {"planner": "articulated-v1", "stances": ",".join(stances),
                    **{FACT + k: v for k, v in self.facts.items()}}
        if grip_force_n is not None:
            settings["grip_force_n"] = float(grip_force_n)
        self.trial = make_trial(
            input_digest=canonical_digest(spec.model_dump(mode="json", by_alias=True)),
            scene=self.scene.name, scene_revision=self.scene.digest,
            base_scene_revision=scenario.scene.digest, design=design, edits=edits, task=spec.id,
            humans=[record.id], policy=policy, cohort="fixture", draw=0, weight=1.0,
            cluster=record.id, groups=[f"policy={policy}"], nuisance=None, uncertainty_draw={},
            seeds={"planner": seed}, fidelity="synthetic_reduced_body", validation_scope=SCOPE,
            solver_config={**settings, "producer": canonical_digest(revision())},
            asset_hashes={"scene": self.scene.digest, "task": self.task.digest(),
                          "humans": {record.id: reduced.digest(record)}})
        self.unsupported = []
        if len(self.task.actors) != 1:
            self.unsupported.append("multiple_actors_not_implemented")
        if chosen and chosen.device:
            self.unsupported.append("mobility_device_not_implemented")
        elif chosen and not {"step", "turn", "lean"} <= set(chosen.strategies):
            self.unsupported.append("policy_restricting_motion_not_implemented")
        hands = ("r", "l") if not chosen or "switch_hand" in chosen.strategies else ("r",)
        self.strategies = [] if self.unsupported else \
            [(stance, hand) for stance in stances for hand in hands]

    def attempt(self, stance, hand, trajectory):
        """Verify one motion and wrap it as a contracts attempt. How far it got is read from
        the verifier's checks; nothing the planner says is recorded."""
        report = verify(self.record, self.scene, self.task, trajectory)
        strategy = f"{stance}/{hand}"
        key = evidence_digest(self.trial.trial_key, canonical_digest([strategy, trajectory]))
        checks = [dict(schema="human-sim.check.v1", scope=SCOPE, **check, evidence=key)
                  for check in report["checks"]]
        stopped = next((c for c in checks if c["predicate"].startswith("step:")
                        and c["status"] != "pass"), None)
        reasons = [f"{stopped['predicate']}:{stopped['reason']}"] \
            if stopped and stopped["reason"] != "op_not_implemented" else []
        return dict(id=key, strategy=strategy, status=report["status"], reasons=reasons,
                    trajectory=trajectory, checks=checks)

    def outcome(self, attempts):
        """The record these attempts support. Always `unknown`: the body is synthetic."""
        best = max(attempts, key=_score, default=None)
        reasons = ["synthetic_body", "capabilities_unsourced", "dynamics_not_checked",
                   "balance_and_gait_not_modelled"]
        reasons += [f"synthetic_fact:{name}" for name in sorted(self.facts)]
        if self.record.strength_curves:
            reasons.append("synthetic_grip_force")
        if best:
            reasons += [f"{c['predicate']}:{c['reason']}" for c in best["checks"]
                        if c["status"] != "pass"]
        if any(a["reasons"] for a in attempts):
            reasons.append("search_is_not_exhaustive")
        reasons = list(dict.fromkeys(reasons + self.unsupported))
        checks = best["checks"] if best else []
        # the outcome's own checks cite all it says; an attempt's checks cite that attempt
        cited = outcome_reference(
            self.trial.trial_key, "unknown",
            [Check.model_validate_json(json.dumps(c)) for c in checks],
            [Attempt.model_validate_json(json.dumps(a)) for a in attempts], reasons=reasons)
        data = {"schema": "human-sim.outcome.v1", "trial_key": self.trial.trial_key,
                "trial": self.trial.model_dump(mode="json", by_alias=True), "status": "unknown",
                "attempts": attempts, "witness": None, "certificate": None,
                "reasons": reasons, "checks": [{**c, "evidence": cited} for c in checks],
                "elapsed_s": None, "resources": {},
                "validation": None}
        return _record(data)


def _record(data):
    """An outcome in the one form that is written and compared."""
    return Outcome.model_validate_json(json.dumps(data, allow_nan=False)).model_dump(
        mode="json", by_alias=True)


def _score(attempt):
    """No physical violation first, then most verified steps. Ties keep the earlier attempt."""
    failed = [c for c in attempt["checks"] if c["status"] == "fail"]
    clean = all(c["predicate"].startswith(("step:", "grip:")) for c in failed)
    return clean, sum(c["status"] == "pass" and c["predicate"].startswith("step:")
                      for c in attempt["checks"])


def run_trial(source, *, design="base", policy="standing", stances=("step",), facts=None,
              grip_force_n=None, seed=0):
    """Returns a contracts.Outcome as JSON data.

    Every stance with every hand is attempted and recorded, so the attempts a record must
    hold follow from its inputs. `facts` and `grip_force_n` are synthetic inputs, recorded
    as such.
    """
    from engine.motion import articulated as planner

    run = _Trial(source, design, policy, tuple(dict.fromkeys(stances)), facts, grip_force_n, seed)
    attempts = []
    for stance, hand in run.strategies:
        plan = planner.attempt(run.scene, run.task, _entry(run.scene, run.task), hand,
                               stance == "fixed", seed)
        trajectory = Trajectory.model_validate_json(json.dumps(planner.trajectory(
            run.scene, plan["states"], run.trial.trial_key))).model_dump(mode="json", by_alias=True)
        attempts.append(run.attempt(stance, hand, trajectory))
    return run.outcome(attempts)


def _strategy_shown(stance, hand, trajectory, scene):
    """Does the motion contradict its label? The hand that opened or closed must include the
    named one, and a fixed stance keeps its root while a scene joint moves."""
    samples = trajectory["samples"]
    used = {h for h in ("r", "l")
            if len({s["joints"][f"actor/{h}_grip"][0] for s in samples}) > 1}
    if used and hand not in used:
        return False
    joints = [j.id for j in scene.scene.joints]
    return stance != "fixed" or all(
        a["roots"] == b["roots"] for a, b in zip(samples, samples[1:])
        if any(a["joints"].get(j) != b["joints"].get(j) for j in joints))


def recheck(source, outcome):
    """Rebuild the record from the inputs and its recorded motions. The planner is not imported.

    Raises when the inputs differ or anything but the motions does not come out the same.
    """
    given = _record(outcome)
    trial = given["trial"]
    config = trial["solver_config"]
    facts = {k[len(FACT):]: v for k, v in config.items() if k.startswith(FACT)}
    run = _Trial(source, trial["design"], trial["policy"],
                 tuple(str(config.get("stances", "")).split(",")), facts,
                 config.get("grip_force_n"), trial["seeds"].get("planner", 0))
    if trial != _record(run.outcome([]))["trial"]:
        raise ValueError("the trial was made from different inputs or code")
    if len(given["attempts"]) != len(run.strategies):
        raise ValueError(f"the trial makes {len(run.strategies)} attempts, "
                         f"the record holds {len(given['attempts'])}")
    attempts = []
    for (stance, hand), attempt in zip(run.strategies, given["attempts"]):
        if attempt["trajectory"] is None:
            raise ValueError(f"attempt {attempt['strategy']} records no motion")
        attempts.append(run.attempt(stance, hand, attempt["trajectory"]))
        if attempts[-1]["status"] == "error":
            raise ValueError(f"attempt {attempt['strategy']} is not a readable motion")
        if not _strategy_shown(stance, hand, attempt["trajectory"], run.scene):
            raise ValueError(f"the motion is not a {stance}/{hand} attempt")
    expected = run.outcome(attempts)
    wrong = sorted(k for k in expected if json.dumps(expected[k], sort_keys=True)
                   != json.dumps(given.get(k), sort_keys=True))
    if wrong:
        raise ValueError(f"the record does not reproduce: {wrong}")
    return {"integrity": "valid", "scope": SCOPE, "attempts": len(attempts),
            "not_reverified": list(NOT_REVERIFIED)}


def write(outcome, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        json.dump(outcome, output, allow_nan=False)
