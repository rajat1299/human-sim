import json

import numpy as np
import pytest
from pydantic import ValidationError

from world import (Allowance, KitchenParams, apply_design, compile_scene, first_blocker,
                   kitchen_constraints, load_device, nearest, place_device, site, sweep_joint,
                   sweep_link, validate, world_transforms)
from world import geometry as g
from world.frames import pose
from world.kitchen import FIELD_OF
from world.records import CompiledScene

KITCHEN = "registry://kitchen/adjustable"


def statuses(scene):
    return {c.name: c.status for c in (*validate(scene), *kitchen_constraints(scene))}


def test_experiment_references_resolve(experiment):
    scene = compile_scene(experiment.scene)
    ids = {n.id for n in scene.scene.nodes}
    assert set(experiment.bindings + experiment.additional_bindings) <= ids
    names = [name for design in experiment.designs for name, _ in design.edits_m]
    assert set(names + list(experiment.search.variables)) <= scene.parameter_specs.keys()
    assert set(FIELD_OF) == scene.parameter_specs.keys()


def test_baseline_and_designs_are_valid(experiment):
    base = KitchenParams()
    for design in experiment.designs:
        scene = compile_scene(apply_design(base, design.edits_m))
        result = statuses(scene)
        assert result.pop("missing_facts") == "unknown"
        assert set(result.values()) == {"pass"}, (design.id, result)


def test_shelf_and_contents_move_together():
    base = compile_scene(KITCHEN)
    lower = compile_scene(KITCHEN, {"shelf.top_y": 1.5})
    moved = site(base, "cup.grasp") - site(lower, "cup.grasp")
    assert moved == pytest.approx((0, 0.15, 0))
    assert base.digest != lower.digest
    assert base.digest == compile_scene(KITCHEN).digest


def test_missing_facts_can_be_supplied():
    scene = compile_scene(KITCHEN, {"cup.mass_kg": 0.3})
    assert scene.node("cup").parameters["mass_kg"] == 0.3
    assert not any(u.node == "cup" and u.fact == "mass_kg" for u in scene.unresolved)
    with pytest.raises(KeyError):
        compile_scene(KITCHEN, {"cup.colour": 1.0})


@pytest.mark.parametrize("overrides", [{"shelf.top_y": 1.652}, {"shelf.top_y": 3.0},
                                       {"shelf.top_y": float("nan")},
                                       {"door.hinge_side": "top"}])
def test_unmanufacturable_edits_are_refused(overrides):
    with pytest.raises((ValueError, ValidationError)):
        compile_scene(KITCHEN, overrides)


@pytest.mark.parametrize("overrides,check", [
    ({"shelf.depth": 0.43}, "intersecting_solids"),  # through the closed door
    ({"cup.rest_z": 0.4}, "supported"),  # off the front of the shelf
    ({"shelf.top_y": 2.1}, "clear_opening"),
    ({"wall_cabinet.bottom_y": 1.5, "shelf.top_y": 1.5}, "intersecting_solids"),
])
def test_broken_assemblies_are_caught(overrides, check):
    result = statuses(compile_scene(KITCHEN, overrides))
    assert result[check] == "fail", result


def test_narrowest_aisle_still_assembles():
    result = statuses(compile_scene(KITCHEN, {"aisle.width": 0.9, "counter.depth": 0.55}))
    assert result["intersecting_solids"] == "pass", result


def test_orphaned_hinge():
    scene = compile_scene(KITCHEN)
    data = json.loads(scene.model_dump_json())
    data["scene"]["joints"][1]["pivot"] = [1.0, 0.0, 0.0]
    broken = CompiledScene.model_validate_json(json.dumps(data))
    check = {c.name: c for c in validate(broken, sweeps=False)}["hinges_attached"]
    assert check.status == "fail" and "orphaned" in check.detail


def test_dangling_references_are_rejected():
    data = json.loads(compile_scene(KITCHEN).model_dump_json())
    for edit in (lambda d: d["scene"]["nodes"][0].update(render=["nope"]),
                 lambda d: d["scene"]["nodes"][0].update(dependencies=["nope"]),
                 lambda d: d["scene"]["nodes"].append(d["scene"]["nodes"][0])):
        copy = json.loads(json.dumps(data))
        edit(copy)
        with pytest.raises(ValidationError):
            CompiledScene.model_validate_json(json.dumps(copy))


@pytest.mark.parametrize("side", ["left", "right"])
def test_door_opens_toward_the_room(side):
    scene = compile_scene(KITCHEN, {"door.hinge_side": side})
    closed = site(scene, "handle.grip")
    opened = site(scene, "handle.grip", {"door_hinge": 1.4})
    assert opened[2] > closed[2] + 0.4
    status, found = sweep_joint(scene, "door_hinge")
    assert status == "clear", found


def test_door_and_chair_conflict_only_when_open():
    scene = compile_scene(KITCHEN)
    blocked = place_device(scene, load_device(), 0.3, 1.3)
    assert {c.name: c.status for c in validate(blocked, sweeps=False)}[
        "intersecting_solids"] == "pass"
    assert sweep_joint(scene, "appliance_hinge")[0] == "clear"
    status, found = sweep_joint(blocked, "appliance_hinge")
    assert status == "hit"
    assert {contact.node for _, contact in found} == {"device.powered-chair"}
    assert any(u.node == "device.powered-chair" for u in blocked.unresolved)


def test_door_hides_the_cup_until_opened():
    scene = compile_scene(KITCHEN)
    eye, cup = (0.0, 1.6, 1.0), site(scene, "cup.grasp") + (0, 0, 0.035)
    assert first_blocker(scene, eye, cup) == "door"
    assert first_blocker(scene, eye, cup, q={"door_hinge": 1.9}) is None
    with pytest.raises(ValueError):
        world_transforms(scene, {"door_hinge": 5.0})


def test_hand_may_touch_the_handle_but_wrist_may_not_cross_the_panel():
    scene = compile_scene(KITCHEN)
    grip = site(scene, "handle.grip")
    reach = g.rigid(g.sphere((0, 0, 0), 0.012), pose(grip + (0, 0, 0.3)),
                    pose(grip + (0, 0, 0.016)))
    status, _ = sweep_link(scene, "hand", reach, mode="grasp")
    assert status == "hit"
    allow = [Allowance("hand", "handle", "grasp", 0.8, 1.0, penetration=0.006)]
    assert sweep_link(scene, "hand", reach, mode="grasp", allowances=allow)[0] == "clear"
    # the same allowance does not cover another link, another mode, or the panel behind
    assert sweep_link(scene, "wrist", reach, mode="grasp", allowances=allow)[0] == "hit"
    assert sweep_link(scene, "hand", reach, mode="move", allowances=allow)[0] == "hit"
    through = g.rigid(g.sphere((0, 0, 0), 0.012), pose(grip + (0, 0, 0.3)),
                      pose(grip - (0, 0, 0.1)))
    status, contacts = sweep_link(scene, "hand", through, mode="grasp", allowances=allow)
    assert status == "hit" and "door" in {c.node for c in contacts}


def test_nearest_reports_signed_clearance():
    scene = compile_scene(KITCHEN)
    clearance, node = nearest(scene, g.sphere((1.3, 0.85, 1.0), 0.05))
    assert node == "table" and clearance == pytest.approx(0.05)


@pytest.mark.parametrize("ref", ["registry://workstation/desk", "registry://aisle/shared"])
def test_other_scenes_compile_and_validate(ref):
    scene = compile_scene(ref)
    assert {c.status for c in validate(scene)} == {"pass"}, validate(scene)


def test_passing_bay_widens_the_aisle_locally():
    scene = compile_scene("registry://aisle/shared", {"width": 0.8, "bay_depth": 0.6})
    assert {c.status for c in validate(scene)} == {"pass"}
    assert nearest(scene, g.sphere((0, 1, 1.1), 0.1))[0] > 0.1
    assert nearest(scene, g.sphere((2, 1, 0.85), 0.01))[0] <= 0


def test_diagnostic_fixture_sight_matches_expected(diagnostic):
    """The oracle's classifications, reproduced by world's own ray queries."""
    from .conftest import DOCS
    expected = json.loads((DOCS / "expected.json").read_text())
    eye = np.array(diagnostic.body.eye_midpoint) / 1000
    for variant in diagnostic.variants:
        scene = compile_scene(diagnostic, {"variant": variant.id})
        blocker = first_blocker(scene, eye, site(scene, "shelf.mark"))
        assert ("pass" if blocker is None else "fail") == expected[variant.id]["sight"]
        assert blocker == ("screen" if variant.id == "screen" else None)


def test_diagnostic_witness_capsules_are_clear_and_a_blocked_elbow_is_not(diagnostic):
    from .conftest import DOCS
    expected = json.loads((DOCS / "expected.json").read_text())
    body = diagnostic.body
    shoulder, radius = np.array(body.right_shoulder) / 1000, body.capsule_radius / 1000
    for variant in diagnostic.variants:
        row = expected[variant.id]
        if row["reach"] != "pass":
            continue
        scene = compile_scene(diagnostic, {"variant": variant.id})
        elbow = np.array(row["witness_elbow_mm"]) / 1000
        wrist = site(scene, "shelf.wrist")
        arm = [g.capsule(shoulder, elbow, radius), g.capsule(elbow, wrist, radius)]
        assert all(nearest(scene, part, ignore=("screen",))[0] > 0 for part in arm)
        blocked = g.sphere(elbow + (0.02, 0, 0), 0.03)
        assert g.distance(arm[0], blocked) < 0


def test_fixture_millimetres_become_metres_once(diagnostic):
    scene = compile_scene(diagnostic, {"variant": "forward"})
    assert site(scene, "shelf.wrist") == pytest.approx((0, 1.9, 0.3))
    assert site(scene, "shelf.mark") == pytest.approx((0, 1.9, 0.3))
    lower = compile_scene(diagnostic, {"variant": "lower"})
    assert site(lower, "shelf.wrist") == pytest.approx((0, 1.75, 0.2))


def test_task_facts_the_task_compiler_reads():
    scene = compile_scene(KITCHEN)
    roles = {n.id: set(n.roles) for n in scene.scene.nodes}
    assert "openable" in roles["door"] and {"graspable", "container"} <= roles["cup"]
    assert all("support" in roles[n] for n in ("shelf", "table", "floor"))
    assert {"water_source", "operable"} <= roles["faucet"]
    assert scene.parameter("shelf.depth") == 0.3
    assert scene.node("shelf").parameters["task.requires"] == "door.open"
    assert scene.node("door").parameters["task.handle"] == "handle"
    assert scene.node("faucet").parameters["task.station"] == "basin"
    editable = {f"{n.id}.{k}" for n in scene.scene.nodes for k in n.parameters
                if not k.startswith("task.")}
    assert editable == scene.parameter_specs.keys()
