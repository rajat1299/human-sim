"""Versioned local runs and portable, content-addressed replay bundles."""
import json
from math import dist
import platform
import sys
from collections import Counter
from importlib.util import find_spec
from pathlib import Path

import numpy as np
from contracts import Experiment, Fixture, Outcome

from .store import digest, encode, publish

SCHEMA = "human-sim.run.v1"
STATES = ("pass", "fail", "unknown", "error")


def revision():
    files = {}
    for package in ("contracts", "runtime", "engine.motion", "engine.verify"):
        spec = find_spec(package)
        if spec:
            for directory in spec.submodule_search_locations or []:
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


def record(result, row):
    status = row["status"]
    evidence = row.get("evidence")
    ref = digest(evidence) if evidence else None
    reason = row.get("reason", "no_verified_witness")
    checks = []
    if evidence:
        predicates = {"motion": status}
        if "reach" in evidence:
            predicates = {p: evidence[p] for p in ("reach", "sight")}
        for predicate, state in predicates.items():
            end = evidence["trajectory"]["samples"][-1]["t"] if evidence.get("trajectory") else 0
            checks.append({"schema": "human-sim.check.v1", "scope": result["scope"],
                           "predicate": predicate, "status": state, "interval": [0, end],
                           "measured": None, "threshold": None, "units": "boolean",
                           "margin": None, "involved_ids": [row["design"]], "evidence": ref,
                           "reason": evidence.get("reason", state) if predicate == "reach" else state})
    data = {"schema": "human-sim.outcome.v1",
            "trial_key": digest([result["source"], row["pair"], row["design"]]),
            "status": status, "attempts": [digest(a) for a in (evidence or {}).get("attempts", [])],
            "witness": ref if status == "pass" else None,
            "certificate": ref if status == "fail" else None,
            "reasons": [reason] if status in ("error", "unknown") else [], "checks": checks,
            "elapsed_s": None, "resources": {}, "validation": None}
    return Outcome.model_validate_json(encode(data)).model_dump(mode="json")


def serialize(result):
    for row in result["outcomes"]:
        row["outcome"] = record(result, row)
    return result


def evaluate(raw):
    model = validate(raw)
    rows = []
    result = {"schema": SCHEMA, "input": raw, "source": digest(raw), "outcomes": rows,
              "validation": "unvalidated"}
    if isinstance(model, Fixture):
        from engine.motion.diagnostic import evaluate_fixture
        result["scope"] = "fixed_stance_wrist_and_point_visibility"
        for name, evidence in evaluate_fixture(raw).items():
            status = "pass" if evidence["reach"] == evidence["sight"] == "pass" else (
                "fail" if "fail" in (evidence["reach"], evidence["sight"]) else "unknown")
            rows.append({"design": name, "pair": digest([model.body.model_dump(), model.policy.model_dump()]),
                         "policy": model.policy.id, "status": status, "evidence": evidence})
    else:
        result.update(scope="full_task", unresolved=list(model.requires_registry),
                      reason="registry_unavailable", feasible_mass_bounds=[0, 1])
        task = digest({k: v for k, v in raw.items() if k != "designs"})
        for identity in range(model.population.identities):
            for policy in model.policies:
                pair = digest([task, model.seed, identity, policy.id])
                for design in model.designs:
                    rows.append({"design": design.id, "pair": pair, "identity": identity,
                                 "policy": policy.id, "status": "unknown",
                                 "reason": "registry_unavailable"})
    return serialize(result)


def fixed_exclusion(trial):
    for actor in trial["actors"]:
        margin = actor.get("goal_radius_m", 0) - dist(actor["start"], actor["goal"])
        if actor.get("fixed") and margin < -1e-9:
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
    return serialize({"schema": SCHEMA, "scope": "synthetic_motion", "validation": "unvalidated",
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


def verify(path):
    result = replay(path)
    rows = result["outcomes"]
    if any(r.get("outcome") != record(result, r) for r in rows):
        raise ValueError("outcome mismatch")
    if result["scope"] == "synthetic_motion":
        from engine.verify import verify as check
        row, = rows
        motion = row["evidence"]["trajectory"]
        if motion is None:
            certificate = fixed_exclusion(result["input"])
            if certificate != row["evidence"]["certificate"]:
                raise ValueError("invalid exclusion")
            if row["status"] != ("fail" if certificate else "unknown"):
                raise ValueError("missing witness")
        else:
            report = check(result["input"], motion)
            if report != row["evidence"]["verification"] or report["status"] != "pass" or row["status"] != "pass":
                raise ValueError("witness rejected")
    elif result["scope"] == "full_task":
        expected = evaluate(result["input"])
        if rows != expected["outcomes"]:
            raise ValueError("ledger mismatch")
    else:
        from engine.verify.fixture import verify_fixture
        evidence = {r["design"]: r["evidence"] for r in rows}
        report = verify_fixture(result["input"], evidence)
        if report["status"] != "pass" or len(rows) != len(evidence):
            raise ValueError(f"fixture rejected: {report['violations']}")
        for row in rows:
            checks = [row["evidence"][k] for k in ("reach", "sight")]
            status = "fail" if "fail" in checks else "unknown" if "unknown" in checks else "pass"
            if row["status"] != status:
                raise ValueError("diagnostic status mismatch")
    return {"integrity": "valid", "scope": result["scope"],
            "verified_witnesses": sum(r["status"] == "pass" for r in rows),
            "counts": dict(Counter(r["status"] for r in rows))}


def compare(a, b):
    if a["scope"] != b["scope"]:
        raise ValueError("scope mismatch")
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
    return {**result, "optimization": {"status": "unknown", "pareto_set": [],
            "reason": "missing validated task outcomes, costs and edit constraints",
            "paired": compare(result, result)}}
