import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import Experiment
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


def test_workstation_is_a_valid_experiment_for_codex():
    Experiment.model_validate_json(WORKSTATION.read_text())


def test_multi_actor_tasks_do_not_fit_the_shared_contract_yet():
    """Schema request to Codex: Action needs `actor`. Delete this once it has one."""
    data = json.loads(KITCHEN.read_text())
    data["actions"][0]["actor"] = "a"
    with pytest.raises(ValidationError, match="actions.0.actor\n.*Extra inputs"):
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
])
def test_contradictory_input_raises(tmp_path, change, match):
    with pytest.raises(ScenarioError, match=match):
        load(variant(tmp_path, change))


def test_unbounded_search_variable_leaves_edit_bounds_missing(tmp_path):
    path = variant(tmp_path, lambda d: d["search"]["variables"].append("cup.rest_z"))
    assert load(path).requirements["edit_bounds"]["status"] == "provisional"
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    del registry["entries"]["registry://edit-bounds/kitchen-authored-v1"]["data"]["aisle.width"]
    registry["entries"]["registry://kitchen/adjustable"]["scene"] = str(
        ROOT / "studies/scenarios/scenes/kitchen.json")
    other = tmp_path / "registry.json"
    other.write_text(json.dumps(registry))
    assert load(KITCHEN, other).requirements["edit_bounds"]["status"] == "missing"


def test_unknown_scene_is_unresolved_not_an_error(tmp_path):
    scenario = load(variant(tmp_path, lambda d: d.update(scene="registry://kitchen/nowhere")))
    assert scenario.task is None and scenario.status == "unresolved"
    assert scenario.report()["witness_order"] is None


def test_command_line_report():
    out = subprocess.run([sys.executable, "-W", "error", "-m", "studies.scenarios.load", str(KITCHEN)],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["id"] == "kitchen-retrieve-fill-serve"
