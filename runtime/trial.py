"""One trial: a compiled scene and task, planned, independently verified and recorded.

The body is a reduced one, authored or sized from GNM model geometry, and neither is a
measured person, so every outcome is `unknown`. What the geometry did show is in each
attempt's checks. Whatever the run assumed is named in the outcome's reasons.
"""
import json
import math
import os
from functools import lru_cache
from pathlib import Path

import world
from contracts import Attempt, Check, Outcome, Trajectory, outcome_reference
from contracts.provenance import canonical_digest, evidence_digest, make_trial
from engine.humans import reduced
from engine.verify.articulated import MAX_GRIP_M_S, MAX_JOINT_RAD_S, MAX_ROOT_M_S, verify
from studies.scenarios.load import REGISTRY, Registry, _check_measurements, load
from studies.scenarios.sourced import load_sourced, si
from tasks import compile_task
from world.scene import site

from .execution import revision

SCOPE = "kinematic_reduced_body_v1"
FACT = "fact:"  # solver_config keys for supplied synthetic scene facts
MEASURED = ("mass_kg", "friction")  # the only facts a caller may supply; geometry is the design's
# what a re-check cannot establish from a record and its inputs
NOT_REVERIFIED = ("that the motions came from the planner", "that the planner used this seed")
# published quantity -> (source, joint, which end of its range)
RANGES = {"rom_shoulder_flexion": ("gill2020", "flex", 1),
          "rom_shoulder_abduction": ("gill2020", "abd", 1),
          "rom_elbow_flexion": ("cdc_rom", "elbow", 1),
          "rom_elbow_extension": ("cdc_rom", "elbow", 0),
          "rom_forearm_pronation": ("cdc_rom", "pron", 1),
          "rom_forearm_supination": ("cdc_rom", "pron", 0)}
GRIP_SOURCE = "tomkinson2024"
GRIP_PERCENTILE = "p5"  # the weak end of the published group, a choice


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


@lru_cache(maxsize=1)
def _model(path):
    from engine.humans import BodyModel

    return BodyModel.load(path)


def _body(spec):
    """The authored body, or `gnm:SEED:INDEX` sized from that GNM model body."""
    if spec is None:
        return reduced.SYNTHETIC
    kind, *rest = str(spec).split(":")
    if kind != "gnm" or len(rest) != 2 or not all(x.isdecimal() for x in rest):
        raise ValueError("a body is gnm:SEED:INDEX")
    path = os.environ.get("HS_GNM_WEIGHTS")
    if not path:
        raise ValueError("set HS_GNM_WEIGHTS to the GNM v4 body weights")
    return reduced.from_gnm(_model(path), *map(int, rest))


def _spec(humans):
    """The `body` argument that made a trial's one human."""
    if humans == [reduced.SYNTHETIC.id]:
        return None
    return "gnm:" + ":".join(str(humans[0]).removeprefix("gnm-v4-").split("-")) \
        if len(humans) == 1 else str(humans)


def _published(profile):
    """(joint limits, grip force in N or None, what was used, the limit ends replaced) for
    `female:42` or `male:70`.

    These are values published for a group of people. Taking them for this body is an
    assumption, which the caller states by naming the profile.
    """
    sex, _, years = str(profile).partition(":")
    if sex not in ("female", "male") or not years.isdecimal():
        raise ValueError("a profile is female:AGE or male:AGE")
    records = {}
    for r in load_sourced().records:
        if r.sex != sex or not r.age:
            continue
        low, _, high = r.age.partition("-")
        if not (low.isdecimal() and high.isdecimal() and int(low) <= int(years) <= int(high)):
            continue
        wanted = GRIP_SOURCE if r.quantity == "grip_strength" else \
            RANGES.get(r.quantity, (None,))[0]
        if r.source == wanted:
            if r.quantity in records:
                raise ValueError(f"two published values for {r.quantity}, {sex} {years}")
            records[r.quantity] = r
    if not records:
        raise ValueError(f"nothing is published for a {sex} of {years}")
    limits, used, grip, ends = {}, [], None, set()
    for quantity, record in sorted(records.items()):
        where = f"{record.source} {sex} {record.age} {record.locator}"
        if quantity == "grip_strength":
            grip = round(si(getattr(record.percentiles, GRIP_PERCENTILE), record.unit)[0], 2)
            used.append(f"published:grip_strength {GRIP_PERCENTILE}={grip} N ({where})")
            continue
        _, joint, end = RANGES[quantity]
        radians = round(math.radians(record.value), 4)
        bounds = list(limits.get(joint, reduced.LIMITS[joint]))
        bounds[end] = radians if end else -radians  # extension and supination are negative
        limits[joint] = tuple(bounds)
        ends.add((joint, end))
        used.append(f"published:{quantity}={record.value} deg, group mean ({where})")
    named = {f"{side}_{joint}": bounds for joint, bounds in limits.items() for side in "rl"}
    return named, grip, used, ends


class _Trial:
    """Everything about a trial that follows from its inputs alone."""

    scope = SCOPE

    def __init__(self, source, design, policy, stances, facts, grip_force_n, seed,
                 body=None, profile=None):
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
        self.facts = dict(facts or {})
        settings = {"planner": "articulated-v1", "stances": ",".join(stances),
                    **{FACT + k: v for k, v in self.facts.items()}}
        model = _body(body)  # which body is the record's `humans`, not a solver setting
        if profile is not None:
            settings["profile"] = profile
        if grip_force_n is not None:
            settings["grip_force_n"] = float(grip_force_n)
        record = self._equip(model, profile, grip_force_n)
        model = self.body
        self.trial = make_trial(
            input_digest=canonical_digest(spec.model_dump(mode="json", by_alias=True)),
            scene=self.scene.name, scene_revision=self.scene.digest,
            base_scene_revision=scenario.scene.digest, design=design, edits=edits, task=spec.id,
            humans=[record.id], policy=policy, cohort="fixture", draw=0, weight=1.0,
            cluster=record.id, groups=[f"policy={policy}"], nuisance=None, uncertainty_draw={},
            seeds={"planner": seed}, fidelity="synthetic_reduced_body", validation_scope=SCOPE,
            solver_config={**settings, "producer": canonical_digest(revision())},
            asset_hashes={"scene": self.scene.digest, "task": self.task.digest(),
                          "humans": {record.id: model.digest(record)}})
        self._strategies(chosen, stances)

    def _equip(self, model, profile, grip_force_n):
        """Give the body its profile's limits and strength; returns its shared record."""
        limits, published_grip, used, ends = {}, None, [], set()
        if profile is not None:
            limits, published_grip, used, ends = _published(profile)
            if grip_force_n is not None:  # a supplied force replaces the published one
                published_grip, used = None, [u for u in used if "grip_strength" not in u]
        self.body = model = model.with_limits(limits)
        force = grip_force_n if grip_force_n is not None else published_grip
        self.record = model.human(
            force, reduced.SOURCE if published_grip is None else "published_group_value",
            "published_group_values_and_authored" if limits else reduced.SOURCE)
        self.declared = self._declared(model, profile, ends, grip_force_n, published_grip, used)
        return self.record

    def _strategies(self, chosen, stances):
        """What the policy allows to be attempted, and what of it is not modelled."""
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

    def _declared(self, body, profile, ends, grip_force_n, published_grip, used):
        """Every value the run used that is not this body's own measured one."""
        out = ["synthetic_body"]
        if body.source == reduced.GNM_SOURCE:
            out += ["body_dimensions_from_gnm_model_geometry",
                    f"model_surface_leaves_the_capsules_by_up_to_{body.surface_outside_m}_m"
                    "_hands_aside"]
        if any(link.endswith("_socket") for link, *_ in body.capsules):
            out.append("assumption:top_of_upper_arm_counts_as_torso_in_self_collision")
        if body.unchecked:
            out.append("arm_against_torso_not_modelled")
        out.append("capabilities_not_measured_for_this_body" if profile else
                   "capabilities_unsourced")
        out += [f"assumption:{name}={value}" for name, value in sorted(self.facts.items())]
        if grip_force_n is not None:
            out.append(f"assumption:grip_force_n={float(grip_force_n)}")
        authored, wider = [], []
        for joint, limits in reduced.LIMITS.items():
            published = [end for end in (0, 1) if (joint, end) in ends]
            if not published:
                authored.append(joint)
                continue
            for end, name in enumerate(("low", "high")):
                value = next(j[4] for j in body.joints if j[0] in (joint, f"r_{joint}"))[end]
                if end not in published:
                    authored.append(f"{joint}_{name}")
                elif value < limits[0] if end == 0 else value > limits[1]:
                    wider.append(f"{joint}_{name}")
        if wider:
            out.append(f"published_limits_wider_than_authored={','.join(wider)}")
        out += [f"assumption:authored_joint_limits={','.join(authored)}",
                f"assumption:hand_max_aperture_m={body.max_aperture}",
                f"assumption:finger_radius_m={body.finger_radius}",
                "assumption:palm_radius_0.015_m_and_fingers_0.012_m_past_the_grip",
                f"assumption:speed_limits_root_{MAX_ROOT_M_S}_m/s_joint_{MAX_JOINT_RAD_S}"
                f"_rad/s_grip_{MAX_GRIP_M_S}_m/s"]
        if profile:
            out += [f"assumption:profile={profile} (neither body has a sex or an age)",
                    "assumption:published_group_values_taken_as_this_body"]
            if ends:
                out.append("assumption:published_joint_ranges_apply_to_both_sides")
        if published_grip is not None:
            out.append("assumption:grip_dynamometer_force_taken_as_each_pad_force")
        return out + used

    def attempt(self, stance, hand, trajectory):
        """Verify one motion and wrap it as a contracts attempt. How far it got is read from
        the verifier's checks; nothing the planner says is recorded."""
        report = verify(self.record, self.scene, self.task, trajectory, self.body)
        strategy = f"{stance}/{hand}"
        key = evidence_digest(self.trial.trial_key, canonical_digest([strategy, trajectory]))
        checks = [dict(schema="human-sim.check.v1", scope=self.scope, **check, evidence=key)
                  for check in report["checks"]]
        for c in checks:  # no mass, friction or strength here was measured for this trial
            if c["predicate"] == "grasp_force" and c["status"] != "unknown":
                c["reason"] += "_on_assumed_inputs"
        stopped = next((c for c in checks if c["predicate"].startswith("step:")
                        and c["status"] != "pass"), None)
        reasons = [f"{stopped['predicate']}:{stopped['reason']}"] \
            if stopped and stopped["reason"] != "op_not_implemented" else []
        return dict(id=key, strategy=strategy, status=report["status"], reasons=reasons,
                    trajectory=trajectory, checks=checks)

    def outcome(self, attempts):
        """The record these attempts support. Always `unknown`: the body is synthetic."""
        best = max(attempts, key=_score, default=None)
        reasons = [*self.declared, "dynamics_not_checked", "balance_and_gait_not_modelled"]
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
              grip_force_n=None, seed=0, body=None, profile=None):
    """Returns a contracts.Outcome as JSON data.

    Every stance with every hand is attempted and recorded, so the attempts a record must
    hold follow from its inputs. `facts` and `grip_force_n` are assumed values, recorded
    as such. `body` is None for the authored body or `gnm:SEED:INDEX`; `profile` takes
    published joint ranges and grip strength of a group, as an assumption about this body.
    """
    from engine.motion import articulated as planner

    run = _Trial(source, design, policy, tuple(dict.fromkeys(stances)), facts, grip_force_n, seed,
                 body, profile)
    attempts = []
    for stance, hand in run.strategies:
        plan = planner.attempt(run.scene, run.task, _entry(run.scene, run.task), hand,
                               stance == "fixed", seed, run.body)
        trajectory = Trajectory.model_validate_json(json.dumps(planner.trajectory(
            run.scene, plan["states"], run.trial.trial_key, run.body))).model_dump(
                mode="json", by_alias=True)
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
                 config.get("grip_force_n"), trial["seeds"].get("planner", 0),
                 _spec(trial["humans"]), config.get("profile"))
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
