import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import MODELS, Experiment, Fixture, Outcome, Scene, Trajectory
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
    (Scene, ("joints", 0, "child"), "absent"),
    (Scene, ("inverse", "rotation"), [1,1,1,1]),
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


@pytest.mark.parametrize("status", ["pass", "fail"])
def test_decisive_evidence_is_exclusive(status):
    row = examples()["human-sim.outcome.v1"]
    row.update(status=status, reasons=[], witness="motion", certificate="exclusion")
    row["checks"][0].update(status=status, evidence="trace")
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
