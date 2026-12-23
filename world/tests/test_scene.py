import json

import numpy as np
import pytest
from pydantic import ValidationError

from world import (Allowance, KitchenParams, apply_design, compile_scene, first_blocker,
                   kitchen_constraints, load_device, nearest, place_device, site, sweep_joint,
                   sweep_link, validate, world_transforms)
from world import geometry as g
from world.frames import pose
from world.kitchen import FIELD_OF, Builder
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
    clearance, node, certain = nearest(scene, g.sphere((1.3, 0.85, 1.0), 0.05))
    assert certain
    assert node == "table" and clearance == pytest.approx(0.05)


@pytest.mark.parametrize("ref", ["registry://workstation/desk", "registry://aisle/shared"])
def test_other_scenes_compile_and_validate(ref):
    scene = compile_scene(ref)
    assert {c.status for c in validate(scene) if c.name != "missing_facts"} == {"pass"}


def test_passing_bay_widens_the_aisle_locally():
    scene = compile_scene("registry://aisle/shared", {"aisle.width": 0.8, "aisle.bay_depth": 0.6})
    assert {c.status for c in validate(scene) if c.name != "missing_facts"} == {"pass"}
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


def mesh_scene(tmp_path, *solids, extra=""):
    """One OBJ object per solid; the L prism is closed and non-convex."""
    from world.mesh import load_obj
    path = tmp_path / "m.obj"
    path.write_text("".join(solids) + extra)
    return load_obj(path, units="m", up="y")


def l_prism(offset=0):
    outline = [(0, 0), (0.6, 0), (0.6, 0.2), (0.2, 0.2), (0.2, 0.6), (0, 0.6)]
    caps = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5)]
    lines = ["o l"] + [f"v {x} {y} {z}" for z in (0, 0.2) for x, y in outline]
    faces = [(c, b, a) for a, b, c in caps] + [(a + 6, b + 6, c + 6) for a, b, c in caps]
    for i in range(6):
        j = (i + 1) % 6
        faces += [(i, j, j + 6), (i, j + 6, i + 6)]
    lines += [f"f {a + 1 + offset} {b + 1 + offset} {c + 1 + offset}" for a, b, c in faces]
    return "\n".join(lines) + "\n"


def test_proxy_wholly_inside_a_non_convex_solid_is_a_collision(tmp_path):
    scene = mesh_scene(tmp_path, l_prism())
    assert not all(c.solid for c in __import__("world.scene", fromlist=["x"]).colliders(scene))
    inside = g.rigid(g.sphere((0, 0, 0), 0.05), pose((0.1, 0.1, 0.1)), pose((0.2, 0.1, 0.1)))
    status, contacts = sweep_link(scene, "hand", inside)
    assert status == "hit" and contacts[0].result.reason == "enclosed"
    result = nearest(scene, g.sphere((0.1, 0.1, 0.1), 0.05))
    assert result.clearance < 0 and result.certain
    # an unrelated open triangle must not hide the containment, and is itself unknown
    extra = "v 0 0 0.5\nv 1 0 0.5\nv 0 1 0.5\nf 13 14 15\n"
    scene = mesh_scene(tmp_path, l_prism(), extra=extra)
    assert nearest(scene, g.sphere((0.1, 0.1, 0.1), 0.05)).clearance < 0
    open_only = mesh_scene(tmp_path, "o t\nv 0 0 0\nv 1 0 0.4\nv 0 1 0.4\nf 1 2 3\n")
    assert not nearest(open_only, g.sphere((0.3, 0.3, 0.39), 0.001)).certain


def test_proxy_error_reaches_validation_and_nearest():
    scene = compile_scene(KITCHEN)
    assets = dict(scene.assets)
    for name in ("table/top", "cup/body"):
        assets[name] = assets[name].model_copy(update={"error": 0.05})
    rough = scene.model_copy(update={"assets": assets})
    assert nearest(rough, g.sphere((1.3, 0.85, 1.0), 0.05)).clearance == pytest.approx(0.0)
    check = {c.name: c for c in validate(rough, sweeps=False)}["intersecting_solids"]
    assert check.status == "unknown"


def test_floating_object_with_no_support_is_not_a_pass():
    scene = compile_scene(KITCHEN)
    data = json.loads(scene.model_dump_json())
    for node in data["scene"]["nodes"]:
        if node["id"] == "cup":
            node["dependencies"] = []
            node["local"]["translation"][1] += 0.1
    floating = CompiledScene.model_validate_json(json.dumps(data))
    assert {c.name: c.status for c in validate(floating, sweeps=False)}["supported"] == "unknown"


def test_sweep_margin_is_not_eroded_by_the_contact_tolerance():
    scene = compile_scene(KITCHEN)
    assert sweep_joint(scene, "door_hinge", margin=0.01)[0] == "clear"
    assert sweep_joint(scene, "appliance_hinge", margin=0.005)[0] == "hit"  # 1.7 mm counter gap


def test_joint_without_geometry_is_not_a_pass():
    scene = compile_scene(KITCHEN)
    data = json.loads(scene.model_dump_json())
    for node in data["scene"]["nodes"]:
        if node["id"] == "appliance_door":
            node["render"], node["collision"] = [], []
    bare = CompiledScene.model_validate_json(json.dumps(data))
    assert sweep_joint(bare, "appliance_hinge")[0] == "unknown"


@pytest.mark.parametrize("ref,overrides", [
    ("registry://workstation/desk", {"desk.height": 3.3}),
    ("registry://aisle/shared", {"aisle.width": 0.05}),
    ("registry://aisle/shared", {"aisle.bay_depth": -0.3}),
    (KITCHEN, {"wall_cabinet.height": 0.6, "handle.position": 0.6}),
])
def test_declared_limits_are_enforced_everywhere(ref, overrides):
    with pytest.raises(ValueError):
        compile_scene(ref, overrides)


def test_declared_parameter_names_are_accepted():
    scene = compile_scene("registry://workstation/desk", {"desk.height": 0.8})
    assert scene.parameter("desk.height") == 0.8


def test_allowance_cannot_swallow_a_proxy_into_a_non_convex_solid(tmp_path):
    scene = mesh_scene(tmp_path, l_prism())
    node = scene.scene.nodes[0].id
    motion = g.rigid(g.sphere((0, 0, 0), 0.005), pose((-0.2, 0.1, 0.1)), pose((0.1, 0.1, 0.1)))
    allow = [Allowance("finger", node, "grasp", penetration=0.005)]
    assert sweep_link(scene, "finger", motion, mode="grasp", allowances=allow)[0] != "clear"


def test_entering_an_open_surface_through_its_hole_is_not_clear(tmp_path):
    from world.mesh import load_obj
    from world.scene import tessellate
    from world.records import Shape
    v, t = tessellate(Shape(kind="box", size=(1.0, 1.0, 1.0)))
    open_faces = [tri for tri in t if not all(v[i][0] > 0 for i in tri)]
    (tmp_path / "o.obj").write_text(
        "".join(f"v {x + .5} {y + .5} {z + .5}\n" for x, y, z in v)
        + "".join(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in open_faces))
    scene = load_obj(tmp_path / "o.obj", units="m", up="y")
    enter = g.rigid(g.sphere((0, 0, 0), 0.05), pose((1.5, .5, .5)), pose((.5, .5, .5)))
    assert sweep_link(scene, "hand", enter)[0] == "unknown"


def test_enclosed_clearance_covers_the_whole_proxy(tmp_path):
    scene = mesh_scene(tmp_path, l_prism())
    small = nearest(scene, g.sphere((0.1, 0.1, 0.1), 0.001))
    assert small.clearance == pytest.approx(-0.101)


def test_ray_through_a_shared_edge_does_not_flip_the_answer():
    from world.scene import _inside_mesh, tessellate
    from world.records import Shape
    v, t = tessellate(Shape(kind="box", size=(1.0, 1.0, 1.0)))
    start = np.array([0.5, 0.5, 0.1]) - 0.2 * np.array((0.5377, 0.6721, 0.5087))
    assert _inside_mesh(v, t, start) is not False


def test_unconverted_elements_make_queries_uncertain():
    scene = compile_scene(KITCHEN).model_copy(update={"missing_elements": ("GHOST",)})
    far = g.static(g.sphere((0, 2, 1.5), 0.01))
    assert sweep_link(scene, "hand", far)[0] == "unknown"
    assert not nearest(scene, g.sphere((0, 2, 1.5), 0.01)).certain


def test_crossed_thin_sheets_intersect():
    scene = compile_scene(KITCHEN)
    from world.records import Shape
    from world.frames import flat
    assets = dict(scene.assets)
    for name, y in (("floor/slab", 2.6), ("table/top", 2.6)):
        x, z = (0, 1.5) if name == "floor/slab" else (-1.3, 0.5)
        assets[name] = Shape(kind="box", size=(0.2, 0.0008, 0.2), transform=flat(pose((x, y, z))))
    crossed = scene.model_copy(update={"assets": assets})
    check = {c.name: c for c in validate(crossed, sweeps=False)}["intersecting_solids"]
    assert check.status == "fail" and "floor x table" in check.detail


def test_door_swinging_into_an_open_surface_is_not_clear():
    from world.records import Shape
    from world.scene import tessellate
    from world.frames import flat
    scene = compile_scene(KITCHEN)
    size = (1.0, 1.2, 0.55)
    v, t = tessellate(Shape(kind="box", size=size))
    # open toward the door, so the leaf passes in through the hole and touches nothing
    faces = tuple(tuple(map(int, tri)) for tri in t if not all(v[i][2] < 0 for i in tri))
    basket = Shape(kind="mesh", vertices=tuple(tuple(map(float, p)) for p in v), triangles=faces,
                   transform=flat(pose((-1.4, 1.8, 0.025))))  # table-local: world (-0.1, 1.8, 1.025)
    changed = scene.model_copy(update={"assets": {**scene.assets, "table/top": basket}})
    status, found = sweep_joint(changed, "door_hinge")
    assert status == "unknown", found


def test_joint_that_cannot_rest_at_zero_is_unknown_not_a_crash():
    data = json.loads(compile_scene(KITCHEN).model_dump_json())
    data["scene"]["joints"][0].update(limits=[0.2, 1.0], initial=0.2)
    scene = CompiledScene.model_validate_json(json.dumps(data))
    check = {c.name: c.status for c in validate(scene)}
    assert check[f"sweep:{data['scene']['joints'][0]['id']}"] == "unknown"


def test_visibility_is_uncertain_with_unconverted_elements():
    from world.scene import UNCERTAIN
    scene = compile_scene(KITCHEN)
    partial = scene.model_copy(update={"missing_elements": ("GHOST",)})
    assert first_blocker(partial, (0, 2.4, 1.5), (0, 2.4, 1.0)) == UNCERTAIN
    assert first_blocker(scene, (0, 2.4, 1.5), (0, 2.4, 1.0)) is None


def test_cup_hung_under_its_shelf_is_not_supported():
    data = json.loads(compile_scene(KITCHEN).model_dump_json())
    for node in data["scene"]["nodes"]:
        if node["id"] == "cup":
            node["local"]["translation"][1] -= 0.118
    hung = CompiledScene.model_validate_json(json.dumps(data))
    assert {c.name: c.status for c in validate(hung, sweeps=False)}["supported"] == "fail"


def roles_and_sites(scene):
    return {n.id: (set(n.roles), set(scene.sites.get(n.id, {}))) for n in scene.scene.nodes}


@pytest.mark.parametrize("overrides", [
    {}, {"guard.hinge_side": "right"}, {"bench.depth": 0.4, "bench.top_y": 0.7},
    {"bench.depth": 0.8, "bench.top_y": 1.1}, {"rack.top_y": 1.4, "part.rest_z": 0.29},
    {"rack.top_y": 0.6, "part.rest_z": 0.06},
])
def test_loading_station_has_what_the_parts_task_needs(overrides):
    scene = compile_scene("registry://workstation/loading", overrides)
    result = {c.name: c for c in validate(scene)}
    assert result.pop("missing_facts").status == "unknown"
    assert {c.status for c in result.values()} == {"pass"}, result
    found = roles_and_sites(scene)
    for node, role, site_name in [("rack", "support", "place"), ("part", "graspable", "grasp"),
                                  ("bench", "support", "place"),
                                  ("guard_handle", "graspable", "grip"),
                                  ("start_button", "operable", "press"),
                                  ("entry", "frame", "pose")]:
        assert role in found[node][0] and site_name in found[node][1]
    assert scene.node("part").parent == "rack" and scene.node("guard_handle").parent == "guard"
    assert scene.node("bench").parameters["task.requires"] == "guard.open"
    assert scene.node("guard").parameters["task.handle"] == "guard_handle"
    assert scene.node("start_button").parameters["task.requires"] == "guard.closed"
    assert set(scene.parameter_specs) == {"rack.top_y", "part.rest_z", "bench.top_y",
                                          "bench.depth", "guard.hinge_side"}
    assert {"part.mass_kg", "part.friction"} <= {f"{u.node}.{u.fact}" for u in scene.unresolved}
    grip = "guard_handle.grip"
    assert site(scene, grip, {"guard_hinge": 1.4})[2] > site(scene, grip)[2] + 0.4


@pytest.mark.parametrize("start", [(0.6, 1.1, 1.2), (-0.1, 1.1, 0.3), (1.35, 1.1, 0.3),
                                   (0.6, 2.0, 0.3)], ids=["front", "left", "right", "above"])
def test_the_closed_loading_guard_leaves_no_way_in(start):
    scene = compile_scene("registry://workstation/loading")
    hand = g.sphere((0, 0, 0), 0.06)
    into = g.rigid(hand, pose(start), pose((0.6, 0.98, 0.3)))
    assert sweep_link(scene, "hand", into)[0] == "hit"
    opened = sweep_link(scene, "hand", into, q={"guard_hinge": 1.9})[0]
    assert opened == ("clear" if start[2] > 1 else "hit")


@pytest.mark.parametrize("overrides", [
    {}, {"aisle.width": 0.7}, {"aisle.width": 0.8, "aisle.bay_depth": 0.6},
    {"aisle.width": 2.0, "aisle.bay_depth": 1.2},
])
def test_shared_aisle_has_what_the_handoff_needs(overrides):
    scene = compile_scene("registry://aisle/shared", overrides)
    result = {c.name: c for c in validate(scene)}
    assert result.pop("missing_facts").status == "unknown"
    assert {c.status for c in result.values()} == {"pass"}, result
    found = roles_and_sites(scene)
    assert {"graspable"} <= found["parcel"][0] and {"grasp", "receive"} == found["parcel"][1]
    for node in ("shelf_west", "table_west"):
        assert "support" in found[node][0] and "place" in found[node][1]
    assert {"end_west", "end_east", "passing_bay"} <= found.keys()
    assert scene.node("parcel").parent == "shelf_west"
    meet = site(scene, "passing_bay.pose")[2]
    if overrides.get("aisle.bay_depth"):
        assert meet > overrides["aisle.width"]


def test_parcel_and_part_masses_only_exist_when_supplied():
    for ref, node in (("registry://aisle/shared", "parcel"),
                      ("registry://workstation/loading", "part")):
        assert "mass_kg" not in compile_scene(ref).node(node).parameters
        supplied = compile_scene(ref, {f"{node}.mass_kg": 0.4})
        assert supplied.node(node).parameters["mass_kg"] == 0.4
        assert supplied.digest != compile_scene(ref).digest
        with pytest.raises(KeyError):
            compile_scene(ref, {f"{node}.colour": 1.0})


def boxed(*nodes):
    """(id, roles, dependencies, low, high) boxes over a floor."""
    b = Builder("boxed")
    b.add("floor", (0, 0, 0), roles=("floor", "structural"),
          boxes=[("top", (-2, -0.1, -2), (2, 0, 2))])
    for node_id, roles, deps, *boxes in nodes:
        b.add(node_id, boxes[0][0], roles=roles, deps=deps,
              boxes=[(f"b{i}", low, high) for i, (low, high) in enumerate(boxes)])
    return {c.name: c for c in validate(b.build("0" * 64))}["supported"]


def test_cup_across_two_slats_is_supported():
    slats = [((0, 0, z), (0.6, 1.5, z + 0.02)) for z in (0, 0.05, 0.1)]
    cup = ((0.2, 1.5, 0.04), (0.26, 1.6, 0.1))  # its middle is over the gap
    result = boxed(("shelf", ("shelf", "support"), ("floor",), *slats),
                   ("cup", ("cup", "rests"), ("shelf",), cup))
    assert result.status == "pass", result


def test_board_across_two_trestles_is_supported():
    result = boxed(("l", ("support",), ("floor",), ((0, 0, 0), (0.1, 0.7, 0.5))),
                   ("r", ("support",), ("floor",), ((0.9, 0, 0), (1, 0.7, 0.5))),
                   ("board", ("rests",), ("l", "r"), ((0, 0.7, 0), (1, 0.72, 0.5))))
    assert result.status == "pass", result


def test_board_past_one_trestle_overhangs():
    result = boxed(("l", ("support",), ("floor",), ((0, 0, 0), (0.1, 0.7, 0.5))),
                   ("board", ("rests",), ("l",), ((0, 0.7, 0), (1, 0.72, 0.5))))
    assert result.status == "fail", result


def test_things_holding_only_each_other_are_not_supported():
    result = boxed(("shelf", ("shelf", "support"), (), ((0, 1.5, 0), (0.6, 1.52, 0.3))),
                   ("cup", ("cup", "rests"), ("shelf",), ((0.2, 1.52, 0.1), (0.26, 1.62, 0.16))))
    assert result.status == "unknown" and "shelf" in result.detail and "cup" in result.detail


TABLE = ("table", ("support",), ("floor",), ((-0.5, 0, -0.5), (0.5, 0.7, 0.5)))


def cup_at(name, x, *extra):
    return (name, ("rests",), ("table",), ((x, 0.7, 0), (x + 0.08, 0.8, 0.08)), *extra)


def test_touching_neighbours_do_not_hold_each_other_over_an_edge():
    result = boxed(TABLE, cup_at("a", 0.47), ("b", ("rests",), ("table",),
                                              ((0.47, 0.7, 0.08), (0.55, 0.8, 0.16))))
    assert result.status == "fail" and "a overhangs" in result.detail, result


def test_side_walls_do_not_hold_a_floating_object():
    walls = [(f"side{i}", ("support",), ("floor",), ((x, 0, 0), (x + 0.05, 2, 0.3)))
             for i, x in enumerate((0.0, 0.25))]
    result = boxed(*walls, ("parcel", ("rests",), (), ((0.05, 1.0, 0), (0.25, 1.2, 0.3))))
    assert result.status != "pass", result


def test_a_long_handle_does_not_make_a_pan_fail():
    pan = ("pan", ("rests",), ("table",), ((0, 0.7, 0), (0.2, 0.75, 0.2)),
           ((0.2, 0.72, 0.09), (0.45, 0.74, 0.11)))
    result = boxed(TABLE, pan)
    assert result.status == "unknown", result  # centres disagree: it depends on the weight


@pytest.mark.parametrize("lift", [0.003, 0.3])
def test_an_undeclared_cup_touching_only_a_wall_is_unknown_not_failed(lift):
    wall = ("side", ("support",), ("floor",), ((0, 0, -0.1), (1, 2, 0)))
    shelf = ("shelf", ("shelf",), ("side",), ((0, 1.0, 0), (1, 1.02, 0.3)))
    y = 1.02 + lift
    cup = ("cup", ("rests",), (), ((0.4, y, 0.001), (0.48, y + 0.1, 0.081)))
    result = boxed(wall, shelf, cup)
    assert result.status == "unknown" and "cup" in result.detail, result


def test_shared_scene_contains_geometry_sites_and_parameter_specs():
    compiled = compile_scene(KITCHEN)
    scene = compiled.scene
    restored = type(scene).model_validate_json(scene.model_dump_json())
    assert restored.assets == compiled.assets
    assert restored.assets
    nodes = {node.id: node for node in restored.nodes}
    assert nodes["cup"].sites["grasp"] == compiled.sites["cup"]["grasp"]
    shelf = nodes["shelf"]
    assert shelf.parameter_units["top_y"] == "m"
    assert shelf.parameter_bounds["top_y"] == compiled.parameter_specs["shelf.top_y"].bounds
    assert shelf.parameter_increments["top_y"] == compiled.parameter_specs["shelf.top_y"].increment
    assert nodes["door"].parameter_choices["hinge_side"] == ("left", "right")
    assert {j.id: j.kind for j in restored.joints} == compiled.joint_kinds


def test_shared_joint_preserves_prismatic_motion():
    builder = Builder("drawer")
    builder.add("desk", (1, 0, 0))
    builder.add("drawer", (1, 1, 0), parent="desk")
    builder.joint("slide", "drawer", (1, 1, 0), (0, 0, 1), (0, 0.3), kind="prismatic")
    joint = builder.build("fixture").scene.joints[0]
    assert joint.kind == "prismatic"
    assert joint.pivot == (0, 1, 0)
