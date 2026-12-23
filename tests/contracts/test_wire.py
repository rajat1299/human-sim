import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import MODELS, Experiment, Fixture, Outcome, Scene, Trajectory, make_trial, outcome_reference
from contracts.generate import generate

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/human-sim"
CONTRACTS = ROOT / "contracts"


def examples():
    rows = json.loads((CONTRACTS / "examples.v1.json").read_text())
    rows.extend(json.loads((DOCS / name).read_text()) for name in ("experiment.json", "kitchen.json"))
    rows.extend([rows[0]["joints"][0], rows[5]["checks"][0]])
    return {row["schema"]: row for row in rows}


@pytest.mark.parametrize("model", MODELS)
def test_wire_round_trip(model):
    schema = model.model_json_schema()["properties"]["schema"]["const"]
    record = model.model_validate_json(json.dumps(examples()[schema]))
    assert model.model_validate_json(record.model_dump_json()) == record
    assert json.loads(record.model_dump_json())["schema"] == schema


@pytest.mark.parametrize("model,path,bad", [
    (Experiment, ("units",), "mm"),
    (Experiment, ("schema",), "human-sim.experiment.v2"),
    (Experiment, ("seed",), True),
    (Experiment, ("population", "identities"), "1"),
    (Experiment, ("population", "identities"), 0),
    (Experiment, ("policies", 1, "id"), "standing"),
    (Experiment, ("actions", 0, "target"), "absent"),
    (Experiment, ("actions", 0, "after"), ["absent"]),
    (Experiment, ("actions", 0, "after"), ["return"]),
    (Experiment, ("actions", 4, "volume_m3"), float("nan")),
    (Experiment, ("designs", 1, "edits_m"), [["shelf", float("inf")]]),
    (Fixture, ("units",), "si"),
    (Fixture, ("body", "upper_arm"), -1),
    (Fixture, ("variants", 1, "id"), "base"),
    (Fixture, ("variants", 3, "extra_boxes", 0, "id"), "counter"),
    (Fixture, ("shelf", "max"), [0,0,0]),
    (Fixture, ("policy", "elbow_flexion_deg"), [100,50]),
    (Fixture, ("wrist",), [0,0]),
    (Fixture, ("wrist", 1), float("nan")),
    (Scene, ("nodes", 0, "parent"), "door"),
    (Scene, ("assets",), {}),
    (Scene, ("nodes", 1, "parameter_bounds", "width"), [2, 1]),
    (Scene, ("nodes", 1, "parameter_increments", "width"), 0),
    (Scene, ("joints", 0, "kind"), "invalid"),
    (Outcome, ("attempts", 0, "trajectory", "trial_key"), "f" * 64),
    (Scene, ("joints", 0, "child"), "absent"),
    (Scene, ("inverse", "rotation"), [1,1,1,1]),
    (Outcome, ("trial_key",), "e" * 64),
    (Outcome, ("trial", "design"), "wrong-design"),
    (Outcome, ("effort",), -1),
    (Outcome, ("task_time_s",), -1),
    (Experiment, ("population", "holdout_identities"), 0),
    (Experiment, ("search", "max_group_loss"), 1.1),
    (Outcome, ("status",), "pass"),
    (Outcome, ("status",), "fail"),
    (Outcome, ("reasons",), []),
    (Trajectory, ("samples", 0, "t"), -1),
])
def test_reject_invalid_input(model, path, bad):
    schema = model.model_json_schema()["properties"]["schema"]["const"]
    row = examples()[schema]
    field = row
    for key in path[:-1]:
        field = field[key]
    field[path[-1]] = bad
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(row))


def test_reject_repeated_timestamp():
    row = examples()["human-sim.trajectory.v1"]
    row["samples"] *= 2
    with pytest.raises(ValidationError):
        Trajectory.model_validate_json(json.dumps(row))


def test_generated_files_are_current():
    for name, content in generate().items():
        assert (CONTRACTS / name).read_text() == content


def cite(row):
    """Fill in the reference a producer would derive from this outcome's own content."""
    unsigned = {**row, "status": "unknown", "witness": None, "certificate": None, "reasons": ["draft"],
                "checks": [{**c, "status": "unknown", "evidence": None} for c in row["checks"]]}
    draft = Outcome.model_validate_json(json.dumps(unsigned))
    checks = [c.model_copy(update={"status": row["checks"][i]["status"]}) for i, c in enumerate(draft.checks)]
    reference = outcome_reference(
        row["trial_key"], row["status"], checks, draft.attempts, row.get("evidence_sha256"),
        reasons=row["reasons"], **{k: row.get(k) for k in (
            "effort", "task_time_s", "elapsed_s", "resources", "validation")})
    row["checks"] = [{**c, "evidence": reference} for c in row["checks"]]
    return reference


@pytest.mark.parametrize("status", ["pass", "fail"])
def test_decisive_evidence_is_exclusive(status):
    row = examples()["human-sim.outcome.v1"]
    row.update(status=status, reasons=[])
    row["checks"][0].update(status=status)
    reference = cite(row)
    row.update(witness=reference, certificate=reference)
    with pytest.raises(ValidationError):
        Outcome.model_validate_json(json.dumps(row))
    row["certificate" if status == "pass" else "witness"] = None
    assert Outcome.model_validate_json(json.dumps(row)).status == status


@pytest.mark.parametrize("field,value", [
    ("resources", {"peak": float("inf")}),
    ("elapsed_s", float("nan")),
])
def test_invalid_resource_numbers(field, value):
    row = examples()["human-sim.outcome.v1"]
    row[field] = value
    with pytest.raises(ValidationError):
        Outcome.model_validate_json(json.dumps(row))


def test_nested_nonfinite_parameter():
    row = examples()["human-sim.scene.v1"]
    row["nodes"][0]["parameters"]["width"] = float("nan")
    with pytest.raises(ValidationError):
        Scene.model_validate_json(json.dumps(row))


def test_unmeasured_elapsed_time():
    row = examples()["human-sim.outcome.v1"]
    row["elapsed_s"] = None
    assert Outcome.model_validate_json(json.dumps(row)).elapsed_s is None


@pytest.mark.parametrize("missing", ["scene", "task", "human"])
@pytest.mark.parametrize("status", ["pass", "fail"])
def test_decisions_require_resolved_inputs(missing, status):
    row = examples()["human-sim.outcome.v1"]
    fields = row["trial"]
    del fields["trial_key"]
    if missing == "human":
        fields["asset_hashes"]["humans"]["actor"] = None
    else:
        fields["asset_hashes"][missing] = None
    if missing == "scene":
        fields.update(scene_revision=None, base_scene_revision=None)
    trial = make_trial(**fields)
    row.update(trial_key=trial.trial_key, trial=trial.model_dump(mode="json"), attempts=[])
    assert Outcome.model_validate_json(json.dumps(row)).status == "unknown"
    row["status"] = status
    row["checks"][0].update(status=status)
    row["witness" if status == "pass" else "certificate"] = cite(row)
    with pytest.raises(ValidationError, match="resolved"):
        Outcome.model_validate_json(json.dumps(row))


def decided(design, clearance):
    """An honestly built pass for one trial, with one measured check."""
    row = examples()["human-sim.outcome.v1"]
    fields = {k: v for k, v in row["trial"].items() if k != "trial_key"}
    trial = make_trial(**{**fields, "design": design})
    row.update(trial_key=trial.trial_key, trial=trial.model_dump(mode="json"), attempts=[],
               status="pass", reasons=[])
    row["checks"][0].update(status="pass", measured=clearance)
    row.update(effort=clearance, task_time_s=clearance, elapsed_s=clearance, validation=design)
    row["witness"] = cite(row)
    assert Outcome.model_validate_json(json.dumps(row)).status == "pass"
    return row


@pytest.mark.parametrize("borrowed", [("witness",), ("checks",), ("witness", "checks"),
                                      ("effort",), ("task_time_s",), ("elapsed_s",), ("validation",)])
def test_an_outcome_cannot_carry_another_trials_evidence(borrowed):
    mine, theirs = decided("base", 0.01), decided("lower", 0.02)
    mine.update({name: theirs[name] for name in borrowed})
    with pytest.raises(ValidationError, match="not derived"):
        Outcome.model_validate_json(json.dumps(mine))
