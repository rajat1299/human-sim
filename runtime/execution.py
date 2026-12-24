"""Versioned local runs and portable, content-addressed replay bundles."""
import json
from functools import lru_cache
from itertools import islice, product
from math import dist
import platform
import sys
from collections import Counter
from importlib.util import find_spec
from pathlib import Path

import numpy as np
from contracts import Attempt, Check, Experiment, Fixture, Outcome, outcome_reference
from contracts.provenance import evidence_digest, make_trial

from .store import digest, encode, publish

SCHEMA = "human-sim.run.v1"
FIXTURE_SCOPE = "fixed_stance_wrist_and_point_visibility"
STATES = ("pass", "fail", "unknown", "error")


def revision():
    files = {}
    for package in ("contracts", "runtime", "engine",
                    "world", "tasks", "studies.scenarios"):
        try:
            spec = find_spec(package)
        except ModuleNotFoundError:
            continue
        if spec:
            # an editable install adds a placeholder entry that is not a directory
            found = {Path(d).resolve() for d in spec.submodule_search_locations or [] if Path(d).is_dir()}
            if len(found) > 1:
                raise RuntimeError(f"{package} is split across {sorted(map(str, found))}; "
                                   "the code digest cannot say which one runs")
            for directory in found:
                if package == "studies.scenarios":
                    for name in ("registry.json", "sourced.json"):
                        files[name] = (Path(directory) / name).read_text()
                for path in Path(directory).rglob("*.py"):
                    files[package + "/" + str(path.relative_to(directory))] = path.read_text()
    return {"code": digest(files), "python": sys.version, "numpy": np.__version__,
            "machine": platform.machine(), "platform": platform.platform(), "precision": "float64"}


def validate(raw):
    if not isinstance(raw, dict):
        raise ValueError("expected a JSON object")
    cls = Fixture if raw.get("schema") == "human-sim.fixture.v1" else Experiment
    model = cls.model_validate_json(encode(raw))
    if isinstance(model, Experiment):
        count = model.population.identities * len(model.policies) * len(model.designs)
        if count > 100_000:
            raise ValueError("local ledger limit exceeded")
    return model


@lru_cache(maxsize=16)
def compile_designs(spec_json, code_revision):
    """Resolve only through the bundled registry. No caller-controlled filesystem paths."""
    model = Experiment.model_validate_json(spec_json)
    if not all(find_spec(name) for name in ("world", "tasks", "studies")):
        return encode([{}, list(model.requires_registry)])
    if not find_spec("studies.scenarios"):
        return encode([{}, list(model.requires_registry)])

    from studies.scenarios.load import AVAILABLE, resolve
    from tasks import compile_task

    scenario = resolve(model)
    missing = [key for key, item in scenario.requirements.items() if item["status"] not in AVAILABLE]
    designs = {}
    if scenario.scene is not None:
        for design in model.designs:
            scene = scenario.designs[design.id]
            task = scenario.task if scene.digest == scenario.scene.digest else compile_task(
                model, scene.scene, scene_digest=scene.digest)
            designs[design.id] = {
                "base_scene_revision": scenario.scene.digest,
                "scene_revision": scene.digest,
                "edits": {name: scene.parameter(name) for name, _ in design.edits_m},
                "task_hash": task.digest(),
            }
    return encode([designs, missing])


def trial_for(result, row):
    raw = result["input"]
    design = row["design"]
    if "body" in raw:
        from engine.verify.fixture import scene as fixture_scene

        variant = next(v for v in raw["variants"] if v["id"] == design)
        geometry = fixture_scene(raw, variant)
        base = fixture_scene(raw, {"dy": 0, "target_dz": 0})
        compiled = {
            "base_scene_revision": digest(base["boxes"]),
            "scene_revision": digest(geometry["boxes"]),
            "task_hash": digest([FIXTURE_SCOPE, geometry["wrist"], geometry["mark"], raw["policy"]]),
            "edits": {"shelf.top_y": geometry["boxes"][-1][2][1],
                      "wrist.z": geometry["wrist"][2]},
        }
        cohort, seed = "fixture", 0
        scene, task = raw["source"], FIXTURE_SCOPE
        policy = raw["policy"]["id"]
        humans = {raw["body"]["id"]: digest(raw["body"])}
        fidelity, settings = "analytic_fixture", {}
    elif "actors" in raw:
        revision = digest({"boxes": raw.get("boxes", []), "doors": raw.get("doors", [])})
        compiled = {"base_scene_revision": revision, "scene_revision": revision,
                    "task_hash": digest([raw["actors"], raw["deadline_s"]])}
        cohort, seed = "synthetic_motion", 0
        scene = task = raw["id"]
        policy = "synthetic_motion"
        humans = {actor["id"]: digest(actor) for actor in raw["actors"]}
        fidelity, settings = "synthetic_motion", {"budget": raw.get("budget", 64)}
    else:
        cohort = result["cohort"]
        population = raw["population"]
        seed = raw["seed"] if cohort == "search" else population["holdout_seed"]
        scene, task, policy = raw["scene"], raw["id"], row["policy"]
        body = [population["generator"], seed, row["identity"]]
        if not population["pair_across_designs"]:
            body.append(design)
        humans = {digest(body): None}
        fidelity, settings = "unresolved", {}
        compiled = result["compiled_designs"].get(design, {})
    settings["producer"] = digest(result["revision"])
    return make_trial(
        input_digest=result["source"], scene=scene, task=task, policy=policy,
        cohort=cohort, humans=list(humans), cluster=next(iter(humans)),
        groups=[f"policy={policy}"], draw=0, weight=1.0, seeds={"cohort": seed},
        nuisance=None, uncertainty_draw={}, validation_scope=result["scope"],
        design=design, scene_revision=compiled.get("scene_revision"),
        base_scene_revision=compiled.get("base_scene_revision"), edits=compiled.get("edits", {}),
        asset_hashes={"scene": compiled.get("scene_revision"),
                      "task": compiled.get("task_hash"), "humans": humans},
        fidelity=fidelity, solver_config=settings,
    )


def measured_check(scope, ref, predicate, status, ids, reason, measured=None,
                   threshold=None, margin=None, units="boolean", interval=(0, 0)):
    return dict(schema="human-sim.check.v1", scope=scope, predicate=predicate, status=status,
                interval=interval, measured=measured, threshold=threshold, units=units,
                margin=margin, involved_ids=ids, evidence=ref, reason=reason)


def fixture_records(raw, trial, evidence, ref):
    body = raw["body"]["id"]
    reach = evidence["reach"]
    distance = evidence["distance_m"]
    limit = evidence["arm_length_m"] + raw["policy"]["wrist_tolerance"] / 1000
    margin = limit - distance
    if evidence.get("reason") == "inside_inner_bound":
        limit = (abs(raw["body"]["upper_arm"] - raw["body"]["forearm"])
                 - raw["policy"]["wrist_tolerance"]) / 1000
        margin = distance - limit
    checks = [measured_check(FIXTURE_SCOPE, ref, "reach", reach, [body, raw["shelf"]["id"]],
                             evidence.get("reason", reach), distance, limit, margin, "m")]
    blocker = evidence["first_blocker"]
    length = dist(evidence["eye_m"], evidence["mark_m"])
    visible = dist(evidence["eye_m"], evidence["hit_m"]) if blocker else length
    checks.append(measured_check(FIXTURE_SCOPE, ref, "sight", evidence["sight"],
                                 [body, blocker or raw["shelf"]["id"]],
                                 "occluded" if blocker else "clear", visible, length,
                                 visible - length, "m"))
    attempts = []
    for i, branch in enumerate(evidence["branches"]):
        key = evidence_digest(trial.trial_key, [i, branch])
        gap = branch["clearance_m"]
        bound = raw["policy"]["min_clearance"] / 1000
        low, high = raw["policy"]["elbow_flexion_deg"]
        angle = branch["flexion_deg"]
        limit = low if angle - low < high - angle else high
        flex = branch["reason"] == "flexion_limit"
        tests = [
            measured_check(FIXTURE_SCOPE, key, "clearance", "fail" if gap < bound else "pass",
                           branch["nearest_pair"], "clearance", gap, bound, gap - bound, "m"),
            measured_check(FIXTURE_SCOPE, key, "flexion", "fail" if flex else "pass",
                           [body], "flexion_limit", angle, limit, min(angle-low, high-angle), "deg"),
        ]
        attempts.append(dict(id=key, strategy=f"elbow-{i}", status=branch["status"],
                             reasons=[branch["reason"]] if branch["reason"] else [],
                             trajectory=None, checks=tests))
    return checks, attempts


def motion_records(raw, trial, row, ref):
    evidence = row["evidence"]
    actors = list(trial.humans)
    attempts = []
    for index, item in enumerate(evidence["attempts"]):
        key = evidence_digest(trial.trial_key, [index, item])
        report = item["check"]
        end = item["duration_s"]
        violations = report["violations"] + report.get("unresolved", [])
        checks = []
        for issue in violations or [report.get("closest") or {}]:
            reason = issue.get("reason", "verified")
            state = "unknown" if reason.startswith("uncertain_") else (
                "fail" if reason != "verified" else "pass")
            time = issue.get("t", end)
            if "clearance_m" in issue:
                value, limit, units = issue["clearance_m"], 0., "m"
                margin = value
            elif reason in ("deadline", "verified"):
                value, limit, units = end, raw["deadline_s"], "s"
                margin = limit - value
            else:
                value = limit = margin = None
                units = "boolean"
            ids = issue.get("pair", [issue["actor"]] if "actor" in issue else actors)
            checks.append(measured_check("synthetic_motion", key, reason, state, ids, reason,
                                         value, limit, margin, units, (time, time)))
        attempts.append(dict(id=key, strategy=" + ".join(item["strategy"]), status=report["status"],
                             reasons=[v["reason"] for v in violations], checks=checks,
                             trajectory={**item["trajectory"], "trial_key": trial.trial_key}))
    if certificate := evidence["certificate"]:
        actor = next((a for a in raw["actors"] if a["id"] == certificate["actor"]), None)
        if actor is None:  # a StopIteration here would vanish into a caller's generator
            raise ValueError("certificate names an unknown actor")
        check = measured_check("synthetic_motion", ref, "goal", row["status"], [actor["id"]],
                               certificate["reason"], dist(actor["start"], actor["goal"]),
                               actor.get("goal_radius_m", 0), certificate["margin_m"], "m")
    else:
        end = evidence["trajectory"]["samples"][-1]["t"] if evidence["trajectory"] else None
        check = measured_check("synthetic_motion", ref, "motion", row["status"], actors,
                               row["reason"], end, raw["deadline_s"],
                               raw["deadline_s"] - end if end is not None else None,
                               "s", (0, end or 0))
    return [check], attempts


def record(result, row):
    trial = trial_for(result, row)
    status = row["status"]
    evidence = row.get("evidence")
    ref = "uncited"  # replaced below by the digest of what the outcome says
    reason = row.get("reason", (evidence or {}).get("reason", "no_verified_witness"))
    checks, attempts = [], []
    if evidence:
        if "reach" in evidence:
            checks, attempts = fixture_records(result["input"], trial, evidence, ref)
        else:
            checks, attempts = motion_records(result["input"], trial, row, ref)
    raw_digest = digest(evidence) if evidence else None
    reasons = [reason] if status in ("error", "unknown") else []
    if evidence:
        ref = outcome_reference(trial.trial_key, status,
                                [Check.model_validate_json(encode(c)) for c in checks],
                                [Attempt.model_validate_json(encode(a)) for a in attempts], raw_digest,
                                reasons=reasons)
        checks = [{**c, "evidence": ref} for c in checks]
    data = {"schema": "human-sim.outcome.v1",
            "trial": trial.model_dump(mode="json"), "trial_key": trial.trial_key,
            "status": status, "attempts": attempts,
            "witness": ref if status == "pass" else None,
            "certificate": ref if status == "fail" else None, "evidence_sha256": raw_digest,
            "reasons": reasons, "checks": checks,
            "elapsed_s": None, "resources": {}, "validation": None}
    return Outcome.model_validate_json(encode(data)).model_dump(mode="json")


def serialize(result):
    for row in result["outcomes"]:
        row["outcome"] = record(result, row)
    return result


def fixture_pair(raw):
    """Designs differ only in their variant, so everything else must match to pair two runs."""
    return digest({k: v for k, v in raw.items() if k != "variants"})


def evaluate(raw, *, cohort="search"):
    return _evaluate(raw, cohort, revision())


def _evaluate(raw, cohort, producer):
    model = validate(raw)
    if cohort not in ("search", "holdout") or (cohort == "holdout" and isinstance(model, Fixture)):
        raise ValueError("unsupported cohort")
    rows = []
    result = {"schema": SCHEMA, "revision": producer, "input": raw, "source": digest(raw), "outcomes": rows,
              "validation": "unvalidated"}
    if isinstance(model, Fixture):
        from engine.motion.diagnostic import evaluate_fixture
        result["scope"] = FIXTURE_SCOPE
        for name, evidence in evaluate_fixture(raw).items():
            status = "pass" if evidence["reach"] == evidence["sight"] == "pass" else (
                "fail" if "fail" in (evidence["reach"], evidence["sight"]) else "unknown")
            rows.append({"design": name, "pair": fixture_pair(raw),
                         "policy": model.policy.id, "status": status, "evidence": evidence})
    else:
        count, seed = model.population.identities, model.seed
        if cohort == "holdout":
            count, seed = model.population.holdout_identities, model.population.holdout_seed
            if not count or seed == model.seed:
                raise ValueError("holdout requires a size and independent seed")
            if count * len(model.policies) * len(model.designs) > 100_000:
                raise ValueError("local ledger limit exceeded")
        designs, missing = json.loads(compile_designs(model.model_dump_json(), producer["code"]))
        reason = "registry_unavailable" if missing else "full_task_evaluator_unavailable"
        result.update(scope="full_task", cohort=cohort, unresolved=missing,
                      compiled_designs=designs, reason=reason, feasible_mass_bounds=[0, 1])
        task = digest({k: v for k, v in raw.items() if k != "designs"})
        for identity in range(count):
            for policy in model.policies:
                pair = digest([task, cohort, seed, identity, policy.id])
                for design in model.designs:
                    trial_pair = pair if model.population.pair_across_designs else digest([pair, design.id])
                    rows.append({"design": design.id, "pair": trial_pair, "identity": identity,
                                 "policy": policy.id, "status": "unknown",
                                 "reason": reason})
    return serialize(result)


def fixed_exclusion(trial):
    from engine.verify.domain import validate_trial
    validate_trial(trial)
    if any(type(actor.get("fixed", False)) is not bool for actor in trial["actors"]):
        raise ValueError("fixed must be boolean")
    for actor in trial["actors"]:
        margin = actor.get("goal_radius_m", 0) - dist(actor["start"], actor["goal"])
        if actor.get("fixed") and margin < -trial.get("uncertainty_m", 0) - 1e-9:
            return {"actor": actor["id"], "margin_m": margin, "reason": "fixed_root_outside_goal"}
    return None


def scenario(name):
    from engine.motion import plan
    from engine.motion.examples import scenarios
    from engine.verify import verify as check
    trial = scenarios()[name]
    proposal = plan(trial)
    trajectory = proposal.get("trajectory")
    report = check(trial, trajectory) if trajectory is not None else None
    status = "pass" if report and report["status"] == "pass" else "unknown"
    certificate = fixed_exclusion(trial)
    if certificate:
        status = "fail"
    return serialize({"schema": SCHEMA, "revision": revision(), "scope": "synthetic_motion", "validation": "unvalidated",
            "input": trial, "source": digest(trial), "outcomes": [
                {"design": name, "pair": digest(trial), "status": status,
                 "reason": proposal.get("reason", status),
                 "evidence": {"trajectory": trajectory, "verification": report, "certificate": certificate,
                              "attempts": proposal["attempts"]}}]})


def save(path, result):
    path = Path(path)
    key = digest(result)
    publish(path / "blobs" / key, encode(result))
    publish(path / "manifest.json", encode({"schema": SCHEMA, "result": key}))
    return key


def replay(path):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_bytes())
    key = manifest["result"]
    if manifest["schema"] != SCHEMA or len(key) != 64 or not all(c in "0123456789abcdef" for c in key):
        raise ValueError("invalid manifest")
    data = (path / "blobs" / key).read_bytes()
    result = json.loads(data)
    if (digest(result) != key or encode(result) != data or result["schema"] != SCHEMA
            or digest(result["input"]) != result["source"]):
        raise ValueError("invalid run digest")
    return result


def _only(item, fields):
    if set(item) != set(fields.split()):
        raise ValueError(f"unexpected or missing fields: {sorted(set(item) ^ set(fields.split()))}")


def verify_motion(trial, row):
    from engine.verify import verify as check
    from engine.verify.domain import stop_radius
    from engine.verify.trajectory import verify_route

    certificate = fixed_exclusion(trial)
    if row["pair"] != digest(trial) or row["design"] != trial["id"]:
        raise ValueError("motion identity mismatch")
    evidence = row["evidence"]
    _only(evidence, "trajectory verification certificate attempts")
    if certificate != evidence["certificate"]:
        raise ValueError("invalid exclusion")
    attempts = evidence["attempts"]
    choices = []
    for actor in trial["actors"]:
        if dist(actor["start"], actor["goal"]) <= stop_radius(trial, actor) + 1e-9:
            choices.append([("stay", 0., [])])
        elif actor.get("fixed"):
            choices.append([])
        else:
            choices.append([(f"route-{i}/wait-{delay:g}", delay, route)
                            for delay in trial.get("waits_s", [0., 1., 2.])
                            for i, route in enumerate([[], *actor.get("routes", [])])])
    strategies = product(*choices)
    expected = [] if certificate else list(islice(strategies, trial.get("budget", 64)))
    if len(attempts) != len(expected):
        raise ValueError("invalid attempt sequence")
    passes = []
    for attempt, routes in zip(attempts, expected, strict=True):
        _only(attempt, "strategy duration_s check trajectory")
        if attempt["strategy"] != [label for label, _, _ in routes]:
            raise ValueError("invalid attempt strategy")
        trajectory = attempt["trajectory"]
        verify_route(trial, trajectory, routes)
        end = trajectory["samples"][-1]["t"]
        if end > trial["deadline_s"]:
            report = {"status": "fail", "violations": [{"reason": "deadline"}]}
        else:
            report = check(trial, trajectory)
        if (report["status"] == "error" or report != attempt["check"]
                or end != attempt["duration_s"]):
            raise ValueError("attempt evidence mismatch")
        if report["status"] == "pass":
            passes.append(trajectory)
    motion = evidence["trajectory"]
    if motion is None:
        if passes or evidence["verification"] is not None:
            raise ValueError("unreported witness")
        if row["status"] != ("fail" if certificate else "unknown"):
            raise ValueError("missing witness")
        reason = certificate["reason"] if certificate else (
            "budget_exhausted" if next(strategies, None) is not None else "no_verified_route")
        if row["reason"] != reason:
            raise ValueError("unsupported outcome reason")
    else:
        report = check(trial, motion)
        if (certificate or not passes or motion != min(passes, key=lambda t: t["samples"][-1]["t"])
                or report != evidence["verification"]
                or report["status"] != "pass" or row["status"] != "pass" or row["reason"] != "pass"):
            raise ValueError("witness rejected")


def verify(path):
    return verify_run(replay(path))


def verify_run(result):
    """Check a decoded bundle against its input, including the independent evidence checks."""
    try:
        return _verify_run(result)
    except (KeyError, IndexError, TypeError, AttributeError, StopIteration) as error:
        raise ValueError("malformed run") from error


def _verify_run(result):
    if result["schema"] != SCHEMA or digest(result["input"]) != result["source"]:
        raise ValueError("invalid run source")
    producer = result["revision"]
    local = revision()
    if (producer.keys() != local.keys() or producer["code"] != local["code"]
            or producer["precision"] != local["precision"]
            or any(not isinstance(v, str) or not v.strip() for v in producer.values())):
        raise ValueError("producer revision mismatch")
    rows = result["outcomes"]
    scope = result["scope"]
    if result.get("validation") != "unvalidated":
        raise ValueError("unsupported validation claim")
    if scope != "full_task" and "compiled_designs" in result:
        raise ValueError("unexpected scene claims")
    if scope != "full_task" and any(encode(r.get("outcome")) != encode(record(result, r)) for r in rows):
        raise ValueError("outcome mismatch")
    # an added claim must not ride along with verified evidence (full_task is compared whole)
    if scope != "full_task":
        _only({k: v for k, v in result.items() if k != "optimization"},
              "schema revision scope validation input source outcomes")
        extra = "policy" if scope == FIXTURE_SCOPE else "reason"
        for row in rows:
            _only(row, f"design pair status evidence outcome {extra}")
    if scope == "synthetic_motion":
        row, = rows
        verify_motion(result["input"], row)
    elif scope == "full_task":
        if not isinstance(validate(result["input"]), Experiment):
            raise ValueError("expected an experiment")
        expected = _evaluate(result["input"], result["cohort"], producer)
        if encode({k: v for k, v in result.items() if k != "optimization"}) != encode(expected):
            raise ValueError("ledger mismatch")
    elif scope == FIXTURE_SCOPE:
        from engine.verify.fixture import verify_fixture
        model = validate(result["input"])
        if not isinstance(model, Fixture):
            raise ValueError("expected a diagnostic fixture")
        pair = fixture_pair(result["input"])
        if [r["design"] for r in rows] != [variant.id for variant in model.variants]:
            raise ValueError("fixture variant mismatch")
        if any(r["pair"] != pair or r["policy"] != model.policy.id for r in rows):
            raise ValueError("fixture identity mismatch")
        evidence = {r["design"]: r["evidence"] for r in rows}
        report = verify_fixture(result["input"], evidence)
        if report["status"] != "pass":
            raise ValueError(f"fixture rejected: {report['violations']}")
        for row in rows:
            checks = [row["evidence"][k] for k in ("reach", "sight")]
            status = "fail" if "fail" in checks else "unknown" if "unknown" in checks else "pass"
            if row["status"] != status or "reason" in row:
                raise ValueError("diagnostic status mismatch")
    else:
        raise ValueError("unsupported verification scope")
    if "optimization" in result and result["optimization"] != optimize(result)["optimization"]:
        raise ValueError("unsupported optimization claim")
    return {"integrity": "valid", "scope": result["scope"],
            "verified_witnesses": sum(r["status"] == "pass" for r in rows),
            "counts": dict(Counter(r["status"] for r in rows))}


def compare(a, b):
    if a["scope"] != b["scope"]:
        raise ValueError("scope mismatch")
    if a["revision"]["code"] != b["revision"]["code"]:
        raise ValueError("runs were produced by different code")
    if a["scope"] == "full_task" and any(
            not run["input"]["population"]["pair_across_designs"] for run in (a, b)):
        raise ValueError("paired comparison requires paired cohorts")
    base = a["outcomes"][0]["design"]
    before = {r["pair"]: r for r in a["outcomes"] if r["design"] == base}
    reports = {}
    for design in dict.fromkeys(r["design"] for r in b["outcomes"]):
        after = {r["pair"]: r for r in b["outcomes"] if r["design"] == design}
        if before.keys() != after.keys():
            raise ValueError("unpaired cohorts")
        table = {s: dict.fromkeys(STATES, 0) for s in STATES}
        lo = hi = 0
        for key, left in before.items():
            right = after[key]
            x, y = left["status"], right["status"]
            table[x][y] += 1
            if left != right or a["source"] != b["source"]:
                lo += (y == "pass") - (x != "fail")
                hi += (y != "fail") - (x == "pass")
        reports[design] = {"n": len(before), "transitions": table,
                           "delta_bounds": [lo / len(before), hi / len(before)]}
    return {"baseline": base, "comparisons": reports}


def optimize(result):
    if result["scope"] == "full_task" and not result["input"]["population"]["pair_across_designs"]:
        return {**result, "optimization": {"status": "unknown", "pareto_set": [],
                "reason": "paired optimization requires paired cohorts"}}
    return {**result, "optimization": {"status": "unknown", "pareto_set": [],
            "reason": "missing validated task outcomes, costs and edit constraints",
            "paired": compare(result, result)}}
