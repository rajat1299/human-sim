import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

import world
from contracts import Experiment, Task
from world.records import Unresolved
from studies.scenarios.load import ScenarioError, load
from tasks import SceneInventory, compile_task

ROOT = Path(__file__).parents[3]
KITCHEN = ROOT / "docs/human-sim/experiment.json"
WORKSTATION = ROOT / "studies/scenarios/workstation.json"
AISLE = ROOT / "studies/scenarios/shared_aisle.json"
BAY = ROOT / "studies/scenarios/shared_aisle_bay.json"
LOADING = ROOT / "studies/scenarios/workstation_loading.json"
HANDOFF = ROOT / "studies/scenarios/shared_aisle_handoff.json"
RETRIEVE = ROOT / "studies/scenarios/kitchen_retrieve.json"
EVERY = [KITCHEN, WORKSTATION, AISLE, BAY, LOADING, HANDOFF, RETRIEVE]


@pytest.mark.parametrize("path", EVERY)
def test_scenarios_compile_and_report_missing_data(path):
    scenario = load(path)
    report = scenario.report()
    assert scenario.task.witness_order and report["status"] == "unresolved"
    for need in ("capabilities", "contact_materials"):
        assert report["requirements"][need]["status"] == "partial"
    assert report["requirements"]["scene"]["status"] == "provisional"
    assert report["scene_digest"] == scenario.scene.digest
    for requirement in report["requirements"].values():
        assert requirement["note"], requirement
    # real geometry exists, so only the unsourced inputs block an invariant
    blocked = report["unevaluable_invariants"]
    assert "allowed_contacts_only" not in blocked
    for name, missing in (("no_drops", "contact_materials"), ("within_capacity", "capabilities")):
        if name in scenario.task.invariants:
            assert missing in blocked[name]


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
    Experiment.model_validate_json(LOADING.read_text())


@pytest.mark.parametrize("path", EVERY)
def test_scenarios_export_the_shared_task_record(path):
    scenario = load(path)
    record = scenario.task_record()  # contracts.Task validates the graph itself
    assert set(record.predecessors) == {s.id for s in scenario.task.steps}
    assert record.timeout_s == (60.0 if path in (AISLE, BAY, HANDOFF) else 300)
    assert record.tolerances["cup_tilt_max_rad"] > 0 and "task_timeout_s" not in record.tolerances


    restored = Task.model_validate_json(record.model_dump_json())
    assert restored.steps == scenario.task.steps
    assert restored.invariants == scenario.task.invariants
    assert restored.gates == scenario.task.gates
    assert restored.tolerance_units["cup_tilt_max_rad"] == "rad"
    assert restored.tolerance_units["fill_volume_relative"] == "1"


@pytest.mark.parametrize("field, value", [
    ("actor", "a"), ("choice", "c"), ("recovers", "open"), ("deadline_s", 5.0), ("uses", ["floor"])])
def test_experiment_preserves_action_fields(field, value):
    data = json.loads(KITCHEN.read_text())
    data["actions"][0][field] = value
    experiment = Experiment.model_validate_json(json.dumps(data))
    assert experiment.actions[0].model_dump(mode="json")[field] == value


def test_designs_include_absolute_choices_and_numeric_deltas(tmp_path):
    path = variant(tmp_path, lambda d: d["designs"][2].update(edits_m=[["door.hinge_side", "right"]]))
    scenario = load(path)
    assert scenario.designs["base"].digest == scenario.scene.digest
    assert scenario.designs["lower"].parameter("shelf.top_y") == pytest.approx(
        scenario.scene.parameter("shelf.top_y") - 0.15)
    assert scenario.designs["forward"].parameter("door.hinge_side") == "right"
    assert scenario.designs["forward"].digest != scenario.scene.digest


def variant(tmp_path, change):
    data = json.loads(KITCHEN.read_text())
    change(data)
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize("change, match", [
    (lambda d: d["designs"][1].update(edits_m=[["shelf.top_y", -0.9]]), "cannot be built"),
    (lambda d: d["designs"][1].update(edits_m=[["shelf.top_y", -0.151]]), "cannot be built"),
    (lambda d: d["designs"][1].update(edits_m=[["shelf.color", 0.1]]), "unknown parameter"),
    (lambda d: d["designs"][1].update(edits_m=[["door.hinge_side", 0.1]]), "is a choice"),
    (lambda d: d["search"]["variables"].append("cup.mass_kg"), "not a scene parameter"),
    (lambda d: d["bindings"].append("oven"), "oven is not in the scene"),
    (lambda d: d["actions"][2].update(op="levitate"), "unknown op"),
    (lambda d: d["search"].update(primary="vibes"), "unknown objective"),
])
def test_contradictory_input_raises(tmp_path, change, match):
    with pytest.raises(ScenarioError, match=match):
        load(variant(tmp_path, change))


def test_the_world_kitchen_gives_the_same_steps_as_the_unit_test_inventory():
    fixture = SceneInventory.model_validate_json(
        (ROOT / "tasks/tests/kitchen_inventory.json").read_text())
    spec = Experiment.model_validate_json(KITCHEN.read_text())
    real = world.compile_scene(spec.scene)
    got, want = compile_task(spec, real.scene), compile_task(spec, fixture)
    assert (got.steps, got.dead_end_order) == (want.steps, want.dead_end_order)
    assert sorted(got.gates) == sorted(want.gates)


def test_limits_come_from_the_scene_and_missing_facts_are_listed():
    scenario = load(KITCHEN)
    assert scenario.requirements["edit_bounds"]["status"] == "provisional"
    report = scenario.report()
    assert "cup.mass_kg" in report["unresolved_scene_facts"]
    blocked = report["unevaluable_invariants"]
    assert "scene:faucet.flow_m3_s" in blocked["spill_screen_passed"]
    assert "scene:cup.friction" in blocked["no_drops"]
    assert scenario.task.scene_digest == report["scene_digest"]
    assert set(report["unchecked_assembly"]) == {"(scene)", "lower", "forward"}
    assert "scene:cup.mass_kg" in blocked["within_capacity"]
    assert "scene:door.door_hinge.latch" in blocked["within_capacity"]
    assert "missing_facts" in report["unchecked_assembly"]["(scene)"]


@pytest.mark.parametrize("edits", [
    [["shelf.depth", 0.13]], [["shelf.top_y", 0.45]], [["cup.rest_z", 0.2]], [["cup.rest_x", 0.25]]])
def test_a_design_that_cannot_be_assembled_raises(tmp_path, edits):
    path = variant(tmp_path, lambda d: d["designs"][1].update(edits_m=edits))
    with pytest.raises(ScenarioError, match="design lower cannot be assembled"):
        load(path)


def test_an_assumed_quota_rejects_only_a_study_that_lists_it(tmp_path):
    def narrow(data):
        data["designs"][1].update(edits_m=[["wall_cabinet.width", -0.2]])

    with pytest.raises(ScenarioError, match="preserve_storage"):
        load(variant(tmp_path, narrow))

    def unlisted(data):
        narrow(data)
        data["search"]["constraints"] = ["valid_assembly"]

    report = load(variant(tmp_path, unlisted)).report()
    assert report["assembly_warnings"]["lower"][0].startswith("preserve_storage")


def test_the_hand_clearance_quota_can_be_listed(tmp_path):
    def tight(data):
        data["designs"][1].update(edits_m=[
            ["wall_cabinet.height", -0.2], ["shelf.top_y", 0.2], ["wall_cabinet.width", 0.3]])

    report = load(variant(tmp_path, tight)).report()
    assert report["assembly_warnings"]["lower"][0].startswith("clear_opening")

    def listed(data):
        tight(data)
        data["search"]["constraints"].append("clear_opening")

    with pytest.raises(ScenarioError, match="cannot be assembled: clear_opening"):
        load(variant(tmp_path, listed))


@pytest.mark.parametrize("fact", ["hinge_side", "hinge_leaf", "hinge_limits"])
def test_an_imported_door_with_an_unknown_hinge_blocks_the_effort_judgement(fact):
    scenario = load(KITCHEN)
    doubt = scenario.scene.model_copy(update={"unresolved": (Unresolved(node="door", fact=fact, reason="test"),)})
    blocked = replace(scenario, scene=doubt).blocked
    assert f"scene:door.{fact}" in blocked["within_capacity"]


@pytest.mark.parametrize("name, value", [("cup.mass_kg", 0), ("cup.friction", -1)])
def test_an_impossible_fact_does_not_clear_a_blocker(tmp_path, name, value):
    def change(registry):
        registry["entries"]["registry://kitchen/adjustable"]["overrides"] = {name: value}

    with pytest.raises(ScenarioError, match=name):
        load(KITCHEN, with_registry(tmp_path, change))


def test_an_importer_error_reaches_the_caller_as_a_scenario_error(monkeypatch):
    def broken(source, overrides=None):
        raise IndexError("missing node")

    monkeypatch.setattr(world, "compile_scene", broken)
    with pytest.raises(ScenarioError, match="cannot build"):
        load(KITCHEN)


def test_a_design_an_importer_cannot_build_raises_scenario_error(tmp_path, monkeypatch):
    build = world.compile_scene

    def broken_design(source, overrides=None):
        if overrides:
            raise IndexError("missing node")
        return build(source, overrides)

    monkeypatch.setattr(world, "compile_scene", broken_design)
    with pytest.raises(ScenarioError, match="design lower cannot be built: missing node"):
        load(KITCHEN)


def test_the_handoff_lift_needs_the_parcel_mass():
    assert "scene:parcel.mass_kg" in load(HANDOFF).blocked["within_capacity"]


def test_what_the_task_touches_is_needed_even_if_the_scene_lists_nothing():
    scenario = load(KITCHEN)
    bare = scenario.scene.scene.model_copy(update={"joints": ()})
    silent = scenario.scene.model_copy(update={"unresolved": (), "scene": bare})
    blocked = replace(scenario, scene=silent).blocked
    assert "scene:cup.mass_kg" in blocked["within_capacity"]
    assert "scene:door.joint" in blocked["within_capacity"]
    assert "scene:cup.friction" in blocked["no_drops"]
    assert "scene:faucet.flow_m3_s" in blocked["spill_screen_passed"]


def test_missing_geometry_and_undecided_checks_block():
    scenario = load(KITCHEN)
    holed = scenario.scene.model_copy(update={"missing_elements": ("opening",)})
    assert "scene:opening.geometry" in replace(scenario, scene=holed).blocked["allowed_contacts_only"]
    unsure = replace(scenario, unchecked_assembly={"(scene)": ["supported"]}).blocked
    assert "check:supported" in unsure["support_valid"]
    assert "allowed_contacts_only" not in unsure


def test_a_quota_that_cannot_be_judged_is_listed_as_unchecked(tmp_path):
    data = json.loads(LOADING.read_text())
    data["search"]["constraints"].append("clear_opening")
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(data))
    assert "clear_opening" in load(path).report()["unchecked_assembly"]["(scene)"]


def test_an_unbuildable_base_scene_raises(tmp_path):
    def change(registry):
        registry["entries"]["registry://kitchen/adjustable"]["overrides"] = {"shelf.depth": 0.43}

    with pytest.raises(ScenarioError, match="base scene cannot be assembled"):
        load(KITCHEN, with_registry(tmp_path, change))


def test_designs_keep_the_registry_overrides(tmp_path, monkeypatch):
    build, seen = world.compile_scene, []

    def spy(source, overrides=None):
        seen.append(overrides or {})
        return build(source, overrides)

    def change(registry):
        registry["entries"]["registry://kitchen/adjustable"]["overrides"] = {"counter.depth": 0.65}

    monkeypatch.setattr(world, "compile_scene", spy)
    load(KITCHEN, with_registry(tmp_path, change))
    assert len(seen) == 3 and all(o["counter.depth"] == 0.65 for o in seen)


def test_blocked_invariants_keep_the_status_unresolved():
    scenario = load(KITCHEN)
    for requirement in scenario.requirements.values():
        requirement["status"] = "provisional"
    assert scenario.blocked and scenario.status == "unresolved"  # scene facts still missing


def test_a_start_that_contradicts_the_scene_raises(tmp_path):
    def change(data):
        data["initial"] = [f.replace("cup.on_shelf", "cup.on_table") for f in data["initial"]]

    with pytest.raises(ScenarioError, match="rests cup on shelf"):
        load(variant(tmp_path, change))


def test_a_parameter_without_limits_leaves_edit_bounds_missing(monkeypatch):
    build = world.compile_scene

    def unbounded(source, overrides=None):
        scene = build(source, overrides)
        specs = {k: v.model_copy(update={"bounds": None}) if k == "shelf.depth" else v
                 for k, v in scene.parameter_specs.items()}
        return scene.model_copy(update={"parameter_specs": specs})

    monkeypatch.setattr(world, "compile_scene", unbounded)
    assert load(KITCHEN).requirements["edit_bounds"]["status"] == "missing"


@pytest.mark.parametrize("reference", ["registry://kitchen/nowhere", "nowhere.json", "x.foo"])
def test_a_bad_world_reference_raises_scenario_error(tmp_path, reference):
    def change(registry):
        registry["entries"]["registry://kitchen/adjustable"]["world"] = reference

    with pytest.raises(ScenarioError, match="cannot build"):
        load(KITCHEN, with_registry(tmp_path, change))


def test_a_stand_in_device_keeps_the_status_unresolved(tmp_path):
    def change(registry):
        registry["entries"]["registry://devices/powered-chair"]["status"] = "fixture"

    spec = variant(tmp_path, lambda d: d.update(requires_registry=["scene", "device"]))
    scenario = load(spec, with_registry(tmp_path, change))
    for key, requirement in scenario.requirements.items():
        if key != "device":
            requirement["status"] = "resolved"
    assert scenario.status == "unresolved"


def test_the_handoff_scene_really_has_a_bay():
    # world/ creates a passing_bay node even at zero depth, so the compiler cannot notice
    assert load(HANDOFF).scene.parameter("aisle.bay_depth") > 0


def test_the_narrow_aisle_scenes_differ_only_by_the_bay():
    plain, bay = load(AISLE), load(BAY)
    assert plain.scene.parameter("aisle.width") == bay.scene.parameter("aisle.width") == 0.8
    assert (plain.scene.parameter("aisle.bay_depth"), bay.scene.parameter("aisle.bay_depth")) == (0, 0.6)


def with_registry(tmp_path, change):
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    change(registry)
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    return path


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
    assert found["ref"] == "registry://devices/powered-chair" and found["status"] == "fixture"


def test_unknown_scene_is_unresolved_not_an_error(tmp_path):
    scenario = load(variant(tmp_path, lambda d: d.update(scene="registry://kitchen/nowhere")))
    assert scenario.task is None and scenario.status == "unresolved"
    report = scenario.report()
    assert report["witness_order"] is None and report["unresolved_scene_facts"] is None
    assert report["unevaluable_invariants"] is None


def test_command_line_report():
    out = subprocess.run([sys.executable, "-W", "error", "-m", "studies.scenarios.load", str(KITCHEN)],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["id"] == "kitchen-retrieve-fill-serve"


def test_a_foreign_kitchen_without_quota_dimensions_still_loads(monkeypatch):
    def unmeasurable(scene):
        raise KeyError("width")

    monkeypatch.setattr(world, "kitchen_constraints", unmeasurable)
    assert "preserve_storage" in load(KITCHEN).unchecked_assembly["(scene)"]


def test_a_handled_object_without_geometry_and_an_unchecked_swing_block_judgement():
    loaded = load(KITCHEN)
    hinge, = [j.id for j in loaded.scene.scene.joints if j.child == "door"]
    nodes = tuple(n.model_copy(update={"collision": ()}) if n.id in ("cup", "table") else n
                  for n in loaded.scene.scene.nodes)
    scene = loaded.scene.model_copy(
        update={"scene": loaded.scene.scene.model_copy(update={"nodes": nodes})})
    blocked = replace(loaded, scene=scene, unchecked_assembly={"base": [f"sweep:{hinge}"]}).blocked
    assert {"scene:cup.geometry", "scene:table.geometry",
            f"check:sweep:{hinge}"} <= set(blocked["allowed_contacts_only"])


def test_a_listed_fixed_structure_constraint_is_judged(tmp_path):
    data = json.loads(WORKSTATION.read_text())
    data.update(
        id="shared-aisle-wider", scene="registry://aisle/narrow",
        bindings=["aisle", "floor", "wall", "end_east"], additional_bindings=["end_west"],
        initial=["actor.at_end_west"], goals=["actor.at_end_east"],
        invariants=["allowed_contacts_only"],
        actions=[{"id": "go", "op": "navigate", "target": "end_east"}],
        designs=[{"id": "base", "edits_m": []}, {"id": "wide", "edits_m": [["aisle.width", 0.3]]}])
    data["search"].update(variables=["aisle.width"],
                          constraints=["valid_assembly", "fixed_structure"])
    path = tmp_path / "aisle.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ScenarioError, match="fixed_structure"):
        load(path)


def test_a_solid_wall_with_a_clearance_role_still_needs_a_shape():
    loaded = load(AISLE)
    nodes = tuple(n.model_copy(update={"collision": ()}) if n.id == "aisle" else n
                  for n in loaded.scene.scene.nodes)
    scene = loaded.scene.model_copy(
        update={"scene": loaded.scene.scene.model_copy(update={"nodes": nodes})})
    blocked = replace(loaded, scene=scene).blocked
    assert "scene:aisle.geometry" in blocked["allowed_contacts_only"]
