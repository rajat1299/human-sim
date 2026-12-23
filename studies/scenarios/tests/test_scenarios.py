import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import Experiment, Task
from studies.scenarios.load import ScenarioError, load

ROOT = Path(__file__).parents[3]
KITCHEN = ROOT / "docs/human-sim/experiment.json"
WORKSTATION = ROOT / "studies/scenarios/workstation.json"
AISLE = ROOT / "studies/scenarios/shared_aisle.json"


@pytest.mark.parametrize("path", [KITCHEN, WORKSTATION, AISLE])
def test_scenarios_compile_and_report_missing_data(path):
    scenario = load(path)
    report = scenario.report()
    assert scenario.task.witness_order and report["status"] == "unresolved"
    assert report["requirements"]["capabilities"]["status"] == "missing"
    assert report["requirements"]["scene"]["status"] == "fixture"
    for requirement in report["requirements"].values():
        assert requirement["note"], requirement
    # a fixture has no geometry, so nothing that needs the scene can be evaluated
    assert report["unevaluable_invariants"]["allowed_contacts_only"] == ["scene"]
    assert set(report["unevaluable_invariants"]) == set(scenario.task.invariants)


def test_dropping_a_requirement_does_not_hide_it(tmp_path):
    scenario = load(variant(tmp_path, lambda d: d.update(requires_registry=[])))
    assert scenario.status == "unresolved"
    assert {"scene", "device", "capabilities", "initial_poses", "cost_model", "edit_bounds",
            "solver_budgets", "validation_domains"} <= set(scenario.requirements)


def test_a_non_scene_reference_is_a_missing_scene(tmp_path):
    scenario = load(variant(tmp_path, lambda d: d.update(scene="registry://tolerances/authored-v1")))
    assert scenario.task is None and scenario.requirements["scene"]["status"] == "missing"


@pytest.mark.parametrize("text", ["[]", "{", '{"schema": []}', "{}"])
def test_unreadable_input_raises_scenario_error(tmp_path, text):
    path = tmp_path / "bad.json"
    path.write_text(text)
    with pytest.raises(ScenarioError):
        load(path)


def test_workstation_is_a_valid_experiment_for_codex():
    Experiment.model_validate_json(WORKSTATION.read_text())


@pytest.mark.parametrize("path", [KITCHEN, WORKSTATION, AISLE])
def test_scenarios_export_the_shared_task_record(path):
    scenario = load(path)
    record = scenario.task_record()  # contracts.Task validates the graph itself
    assert set(record.predecessors) == {s.id for s in scenario.task.steps}
    assert record.timeout_s == (60.0 if path == AISLE else 300)
    assert record.tolerances["cup_tilt_max_rad"] > 0 and "task_timeout_s" not in record.tolerances


@pytest.mark.parametrize("field", ["steps", "invariants", "gates"])
def test_the_shared_task_record_cannot_carry_these_yet(field):
    """Schema request to Codex: a planner and verifier need each of these."""
    data = load(AISLE).task_record().model_dump(mode="json", by_alias=True)
    with pytest.raises(ValidationError, match=f"{field}\n.*Extra inputs"):
        Task.model_validate_json(json.dumps({**data, field: []}))


@pytest.mark.parametrize("field, value", [
    ("actor", "a"), ("choice", "c"), ("recovers", "open"), ("deadline_s", 5.0), ("uses", ["floor"])])
def test_the_shared_contract_cannot_express_these_yet(field, value):
    """Schema request to Codex: Action needs these. Delete each once it has it."""
    data = json.loads(KITCHEN.read_text())
    data["actions"][0][field] = value
    with pytest.raises(ValidationError, match=f"actions.0.{field}\n.*Extra inputs"):
        Experiment.model_validate_json(json.dumps(data))


def variant(tmp_path, change):
    data = json.loads(KITCHEN.read_text())
    change(data)
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize("change, match", [
    (lambda d: d["designs"][1].update(edits_m=[["shelf.top_y", -0.9]]), "outside its bounds"),
    (lambda d: d["designs"][1].update(edits_m=[["shelf.color", 0.1]]), "unknown parameter"),
    (lambda d: d["bindings"].append("oven"), "oven is not in the scene"),
    (lambda d: d["actions"][2].update(op="levitate"), "unknown op"),
    (lambda d: d["search"].update(primary="vibes"), "unknown objective"),
])
def test_contradictory_input_raises(tmp_path, change, match):
    with pytest.raises(ScenarioError, match=match):
        load(variant(tmp_path, change))


@pytest.mark.parametrize("name", ["aisle.width", "cup.rest_z"])  # searched, and only edited
def test_a_parameter_without_bounds_leaves_edit_bounds_missing(tmp_path, name):
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    del registry["entries"]["registry://edit-bounds/kitchen-authored-v1"]["data"][name]
    registry["entries"]["registry://kitchen/adjustable"]["scene"] = str(
        ROOT / "studies/scenarios/scenes/kitchen.json")
    other = tmp_path / "registry.json"
    other.write_text(json.dumps(registry))
    assert load(KITCHEN, other).requirements["edit_bounds"]["status"] == "missing"


def with_registry(tmp_path, change):
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    for found in registry["entries"].values():
        if "scene" in found:
            found["scene"] = str(ROOT / "studies/scenarios" / found["scene"])
    change(registry)
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    return path


def bounds(registry):
    return registry["entries"]["registry://edit-bounds/kitchen-authored-v1"]["data"]


@pytest.mark.parametrize("name, entry", [("aisle.width", {}), ("cup.rest_z", {"source": "tbd"})])
def test_a_bounds_entry_that_says_nothing_is_missing(tmp_path, name, entry):
    path = with_registry(tmp_path, lambda r: bounds(r).update({name: entry}))
    assert load(KITCHEN, path).requirements["edit_bounds"]["status"] == "missing"


@pytest.mark.parametrize("entry", [{"delta_m": None}, {"delta_m": 0.1}, {"delta_m": [1, 0]},
                                   {"choices": []}])
def test_a_malformed_bounds_entry_raises(tmp_path, entry):
    path = with_registry(tmp_path, lambda r: bounds(r).update({"aisle.width": entry}))
    with pytest.raises(ScenarioError, match="bounds for aisle.width"):
        load(KITCHEN, path)


@pytest.mark.parametrize("value", [None, "1cm", -1, float("nan"), float("inf")])
def test_a_bad_tolerance_raises(tmp_path, value):
    def change(registry):
        registry["entries"]["registry://tolerances/authored-v1"]["data"]["place_position_m"] = {
            "value": value}

    with pytest.raises(ScenarioError, match="place_position_m"):
        load(KITCHEN, with_registry(tmp_path, change))


def test_a_value_the_shared_record_rejects_raises_scenario_error(tmp_path):
    def change(registry):
        registry["entries"]["registry://tolerances/authored-v1"]["data"]["task_timeout_s"] = {
            "value": 0}

    with pytest.raises(ScenarioError, match="timeout_s"):
        load(KITCHEN, with_registry(tmp_path, change)).task_record()


def test_the_least_available_device_is_the_one_reported(tmp_path):
    def change(registry):
        registry["entries"]["registry://devices/known"] = {"status": "provisional"}

    spec = variant(tmp_path, lambda d: d["policies"][0].update(device="registry://devices/known"))
    found = load(spec, with_registry(tmp_path, change)).requirements["device"]
    assert found["ref"] == "registry://devices/powered-chair" and found["status"] == "missing"


def test_unknown_scene_is_unresolved_not_an_error(tmp_path):
    scenario = load(variant(tmp_path, lambda d: d.update(scene="registry://kitchen/nowhere")))
    assert scenario.task is None and scenario.status == "unresolved"
    assert scenario.report()["witness_order"] is None


def test_command_line_report():
    out = subprocess.run([sys.executable, "-W", "error", "-m", "studies.scenarios.load", str(KITCHEN)],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["id"] == "kitchen-retrieve-fill-serve"
