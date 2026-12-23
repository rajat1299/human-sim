import json
from functools import partial

import numpy as np
import pytest

import world
from world import StaleBase, apply_design, compile_scene, site
from world.compile import load_params, params_document
from world.kitchen import ASSETS, KitchenParams


export_patch = partial(world.export_patch, edit_semantics="delta_from_base")


def cup_position(scene):
    return np.round(site(scene, "cup.grasp"), 6).tolist()

from .test_ifc import assert_same_geometry


@pytest.fixture
def params_file(tmp_path):
    path = tmp_path / "kitchen.json"
    path.write_text(params_document(KitchenParams()))
    return path


@pytest.fixture
def ifc_file(tmp_path):
    pytest.importorskip("ifcopenshell")
    path = tmp_path / "kitchen.ifc"
    path.write_bytes((ASSETS / "kitchen.synthetic.ifc").read_bytes())
    return path


def test_parametric_patch_writes_a_copy_and_reverses(tmp_path, params_file):
    before = params_file.read_bytes()
    base = compile_scene(params_file)
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          rerun=cup_position)
    assert report.status == "accepted", report
    assert params_file.read_bytes() == before
    assert report.patch.edits == {"shelf.top_y": 1.5}
    assert report.patch.reverse_edits == {"shelf.top_y": pytest.approx(1.65)}
    assert report.patch.candidate_digest == report.candidate_digest
    assert report.patch.constraint_statuses == {c.name: c.status for c in report.constraints}
    assert {"shelf", "cup"} <= set(report.patch.impacted_ids)
    assert "table" not in report.patch.impacted_ids
    assert report.old_bounds["cup"][0][1] - report.new_bounds["cup"][0][1] == pytest.approx(0.15)
    assert report.patch.reimport_digest == report.candidate_digest
    assert {c.name: c.status for c in report.constraints}["within_budget"] == "unknown"
    copy = load_params(tmp_path / "out" / "kitchen.candidate.json")
    assert copy == apply_design(KitchenParams(), (("shelf.top_y", -0.15),))
    # the reverse patch goes through the same entry point and restores the base
    candidate = tmp_path / "out" / "kitchen.candidate.json"
    back = export_patch(candidate, report.patch.reverse_edits, compile_scene(candidate).digest,
                        tmp_path / "back", rerun=cup_position, edit_semantics=report.patch.edit_semantics)
    assert back.status == "accepted"
    restored = load_params(tmp_path / "back" / "kitchen.candidate.candidate.json")
    assert restored == KitchenParams()


def test_stale_base_and_overwrite_are_refused(tmp_path, params_file):
    base = compile_scene(params_file)
    with pytest.raises(StaleBase):
        export_patch(params_file, {"shelf.top_y": -0.15}, "0" * 64, tmp_path / "out")
    export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out")
    with pytest.raises(FileExistsError):
        export_patch(params_file, {"shelf.top_y": -0.05}, base.digest, tmp_path / "out")


@pytest.mark.parametrize("edits,constraint", [
    ({"shelf.depth": 0.13}, "valid_assembly"),
    ({"shelf.top_y": 0.45}, "clear_opening"),
])
def test_patch_that_breaks_a_constraint_is_rejected(tmp_path, params_file, edits, constraint):
    base = compile_scene(params_file)
    report = export_patch(params_file, edits, base.digest, tmp_path / "out")
    assert report.status == "rejected"
    assert {c.name: c.status for c in report.constraints}[constraint] == "fail"


def test_aisle_and_hinge_edits_leave_structure_alone(tmp_path, params_file):
    base = compile_scene(params_file)
    report = export_patch(params_file, {"aisle.width": 0.1, "door.hinge_side": "right"},
                          base.digest, tmp_path / "out", rerun=cup_position)
    assert report.status == "accepted", report


def test_rerun_mismatch_rejects(tmp_path, params_file):
    base = compile_scene(params_file)
    answers = iter([1, 2])
    report = export_patch(params_file, {"cup.rest_z": 0.1}, base.digest, tmp_path / "out",
                          rerun=lambda scene: next(answers))
    assert report.rerun == "mismatched" and report.status == "rejected"


@pytest.mark.parametrize("design", [("shelf.top_y", -0.15), ("cup.rest_z", 0.1)])
def test_ifc_patch_matches_the_parametric_design(tmp_path, ifc_file, design):
    before = ifc_file.read_bytes()
    base = compile_scene(ifc_file)
    report = export_patch(ifc_file, dict([design]), base.digest, tmp_path / "out",
                          rerun=lambda scene: np.round(site(scene, "cup.grasp"), 6).tolist())
    assert report.status == "accepted", report
    assert report.rerun == "matched" and report.comparison == ()
    assert ifc_file.read_bytes() == before
    patched = compile_scene(tmp_path / "out" / "kitchen.candidate.ifc")
    intended = compile_scene(apply_design(KitchenParams(), (design,)))
    assert_same_geometry(intended, patched)
    assert patched.parameter(design[0]) == pytest.approx(intended.parameter(design[0]))
    assert "table" not in report.patch.impacted_ids


def test_unsupported_ifc_edit_is_left_as_an_instruction(tmp_path, ifc_file):
    base = compile_scene(ifc_file)
    report = export_patch(ifc_file, {"shelf.top_y": -0.15, "shelf.depth": -0.05}, base.digest,
                          tmp_path / "out")
    assert report.status == "rejected"
    assert len(report.unapplied) == 1 and "shelf.depth" in report.unapplied[0]
    assert report.patch.edits == {"shelf.top_y": 1.5}
    assert not (tmp_path / "out" / "kitchen.candidate.ifc").exists()
    patched = compile_scene(tmp_path / "out" / "kitchen.rejected.ifc")
    assert patched.parameter("shelf.depth") == 0.3


def room(m):
    """A floor and a back wall (mm), so that a shelf on the wall traces to structure."""
    m.element("IfcSlab", "floor", m.place((-1000, -1000, -100)), m.shape(m.box((4000, 2000, 100))))
    m.element("IfcWall", "back", m.place((-1000, 300, 0)), m.shape(m.box((3000, 100, 2500))))


def test_foreign_ifc_shelf_moves_with_what_rests_on_it(tmp_path):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    m = Model("MILLI")
    shelf = m.element("IfcFurniture", "shelf", m.place((0, 0, 1500)),
                      m.shape(m.box((600, 300, 20))))
    cup = m.element("IfcFurniture", "cup", m.place((200, 100, 1520)),  # not nested in the shelf
                    m.shape(m.box((60, 60, 100))))
    other = m.element("IfcFurniture", "crate", m.place((2000, 0, 0)), m.shape(m.box((100, 100, 100))))
    room(m)
    source = m.save(tmp_path / "foreign.ifc")
    ids = {"bindings": {"shelf": shelf.GlobalId, "cup": cup.GlobalId}}
    base = compile_scene(source, ids)
    assert base.parameter("shelf.top_y") == pytest.approx(1.52)
    report = export_patch(source, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          overrides=ids, rerun=lambda s: s.parameter("shelf.top_y"))
    assert report.status == "accepted", report
    assert set(report.patch.impacted_ids) == {"shelf", "cup"}
    patched = compile_scene(tmp_path / "out" / "foreign.candidate.ifc", ids)
    assert patched.parameter("shelf.top_y") == pytest.approx(1.37)
    assert patched.node(other.GlobalId) == base.node(other.GlobalId)


def test_without_a_rerun_a_patch_is_unverified(tmp_path, params_file):
    base = compile_scene(params_file)
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out")
    assert report.status == "unverified" and report.rerun == "not_run"
    with pytest.raises(ValueError):
        export_patch(params_file, {}, base.digest, tmp_path / "other")


def test_overrides_are_written_into_the_copy_not_reapplied(tmp_path, params_file):
    overrides = {"shelf.top_y": 1.6}
    base = compile_scene(params_file, overrides)
    report = export_patch(params_file, {"shelf.top_y": -0.1}, base.digest, tmp_path / "out",
                          overrides=overrides, rerun=cup_position)
    assert report.status == "accepted" and "shelf" in report.patch.impacted_ids
    assert load_params(tmp_path / "out" / "kitchen.candidate.json").shelf_top_y == 1.5


def test_dangling_symlink_target_is_refused(tmp_path, params_file):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "kitchen.candidate.json").symlink_to(tmp_path / "elsewhere.json")
    with pytest.raises(FileExistsError):
        export_patch(params_file, {"shelf.top_y": -0.15}, compile_scene(params_file).digest,
                     tmp_path / "out")
    assert not (tmp_path / "elsewhere.json").exists()


def test_compare_sees_semantic_changes():
    from world.patch import _changed_nodes, _compare
    base = compile_scene("registry://kitchen/adjustable")
    sites = {**base.sites, "cup": {**base.sites["cup"], "grasp": (1.0, 1.0, 1.0)}}
    moved = base.model_copy(update={"sites": sites})
    assert _changed_nodes(base, moved) == {"cup"} and _compare(base, moved)
    kinds = {**base.joint_kinds, "door_hinge": "prismatic"}
    assert _compare(base, base.model_copy(update={"joint_kinds": kinds}))


def test_small_move_far_from_the_origin_is_still_seen(tmp_path):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    from world.patch import _changed_nodes, _translated
    m = Model()
    crate = m.element("IfcFurniture", "crate", m.place((9000, 0, 0)),
                      m.shape(m.box((0.1, 0.1, 0.1))))
    base = compile_scene(m.save(tmp_path / "a.ifc"))
    moved = _translated(base, {crate.GlobalId: (np.array([0.05, 0, 0]), {})})
    assert _changed_nodes(base, moved) == {crate.GlobalId}


def test_patch_into_a_non_convex_surface_is_not_accepted(tmp_path):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    m = Model()
    table = m.element("IfcFurniture", "table", m.place((0, 0, 0)), m.shape(m.box((1, 1, 0.5))))
    cup = m.element("IfcFurniture", "cup", m.place((0.1, 0.1, 0.5)),
                    m.shape(m.box((0.06, 0.06, 0.1))))
    l_shape = [(0, 0), (0.3, 0), (0.3, 0.1), (0.1, 0.1), (0.1, 0.3), (0, 0.3)]
    profile = m.f.create_entity(
        "IfcArbitraryClosedProfileDef", ProfileType="AREA",
        OuterCurve=m.f.create_entity(
            "IfcPolyline", Points=[m.f.create_entity("IfcCartesianPoint", p)
                                   for p in [(float(x), float(y)) for x, y in l_shape + l_shape[:1]]]))
    solid = m.f.create_entity(
        "IfcExtrudedAreaSolid", SweptArea=profile, Position=m.axes((0, 0, 0)),
        ExtrudedDirection=m.f.create_entity("IfcDirection", (0.0, 0.0, 1.0)), Depth=0.3)
    m.element("IfcFurniture", "island", m.place((0.7, 0.05, 0.5)), m.shape(solid))
    source = m.save(tmp_path / "island.ifc")
    ids = {"bindings": {"table": table.GlobalId, "cup": cup.GlobalId}}
    base = compile_scene(source, ids)
    report = export_patch(source, {"cup.rest_x": 0.545}, base.digest, tmp_path / "out",
                          overrides=ids, rerun=lambda s: s.parameter("cup.rest_x"))
    assert report.status != "accepted", report
    assert {c.name: c.status for c in report.constraints}["valid_assembly"] != "pass"


@pytest.mark.parametrize("name", ["teacup", "crate"])
def test_moving_a_shelf_out_from_under_something_is_not_accepted(tmp_path, name):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    m = Model("MILLI")
    shelf = m.element("IfcFurniture", "shelf", m.place((0, 0, 1500)),
                      m.shape(m.box((600, 300, 20))))
    m.element("IfcFurniture", name, m.place((200, 100, 1520)), m.shape(m.box((60, 60, 100))))
    room(m)
    source = m.save(tmp_path / "f.ifc")
    ids = {"bindings": {"shelf": shelf.GlobalId}}
    base = compile_scene(source, ids)
    report = export_patch(source, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          overrides=ids, rerun=lambda s: s.parameter("shelf.top_y"))
    checks = {c.name: c.status for c in report.constraints}
    if name == "teacup":  # recognised as resting, so it travels with the shelf
        assert report.status == "accepted" and len(report.patch.impacted_ids) == 2
    else:
        assert report.status == "unverified" and checks["support_contacts"] == "unknown"


def test_unknown_hinge_limits_block_acceptance(tmp_path):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    m = Model()
    wall = m.place((0, 0, 0))
    m.element("IfcWall", "wall", wall, m.shape(m.box((0.1, 0.1, 2))))
    m.element("IfcDoor", "leaf", m.place((0.1, 0, 0), wall), m.shape(m.box((0.8, 0.04, 2))),
              OperationType="SINGLE_SWING_LEFT")
    shelf = m.element("IfcFurniture", "shelf", m.place((2, 2, 1)), m.shape(m.box((0.5, 0.3, 0.02))))
    source = m.save(tmp_path / "f.ifc")
    base = compile_scene(source)
    report = export_patch(source, {f"{shelf.GlobalId}.top_y": -0.1}, base.digest, tmp_path / "out",
                          rerun=lambda s: 1)
    facts = {c.name: c for c in report.constraints}["missing_facts"]
    assert report.status == "unverified" and "hinge_limits" in facts.detail


def test_empty_or_crashing_rerun_is_not_a_match(tmp_path, params_file):
    base = compile_scene(params_file)
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "a",
                          rerun=lambda s: None)
    assert report.status == "unverified"
    with pytest.raises(ZeroDivisionError):
        export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "b",
                     rerun=lambda s: 1 / 0)
    assert not list((tmp_path / "b").iterdir())


def accepted_or_not(tmp_path, build, edits, bind):
    from .test_ifc import Model
    m = Model()
    elements = build(m)
    source = m.save(tmp_path / "f.ifc")
    ids = {"bindings": {k: elements[k].GlobalId for k in bind}}
    base = compile_scene(source, ids)
    return export_patch(source, edits, base.digest, tmp_path / "out", overrides=ids,
                        rerun=lambda s: 1)


def block(m, name, at, size):
    return m.element("IfcFurniture", name, m.place(at), m.shape(m.box(size)))


@pytest.mark.parametrize("case", ["wall", "side_panels"])
def test_shelf_lifted_off_what_holds_its_side_is_not_accepted(tmp_path, case):
    pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"shelf": block(m, "shelf", (0, 0, 1.5), (0.6, 0.3, 0.02))}
        if case == "wall":
            block(m, "wall", (0, 0.3, 0), (1, 0.1, 2.5))
        else:
            block(m, "left", (-0.05, 0, 0), (0.05, 0.3, 2))
            block(m, "right", (0.6, 0, 0), (0.05, 0.3, 2))
        return parts

    report = accepted_or_not(tmp_path, build, {"shelf.top_y": 1.2 if case == "wall" else 0.6},
                             ["shelf"])
    assert report.status == "unverified", report


def test_lid_left_behind_is_not_accepted(tmp_path):
    pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"table": block(m, "table", (0, 0, 0), (1, 1, 0.5)),
                 "cup": block(m, "cup", (0.4, 0.4, 0.5), (0.06, 0.06, 0.1))}
        block(m, "lid", (0.4, 0.4, 0.6), (0.06, 0.06, 0.01))
        return parts

    report = accepted_or_not(tmp_path, build, {"cup.rest_x": 0.055}, ["table", "cup"])
    assert report.status != "accepted", report


def test_cup_past_the_edge_of_a_turned_table_is_not_accepted(tmp_path):
    pytest.importorskip("ifcopenshell")
    c = np.cos(np.pi / 4)

    def build(m):
        table = m.element("IfcFurniture", "table", m.place((0, 0, 0), x=(c, c, 0)),
                          m.shape(m.box((1, 1, 0.5))))
        return {"table": table, "cup": block(m, "cup", (-0.05, 0.66, 0.5), (0.1, 0.1, 0.1))}

    report = accepted_or_not(tmp_path, build, {"cup.rest_x": 0.385, "cup.rest_z": 0.385},
                             ["table", "cup"])
    assert report.status == "rejected", report
    assert {c_.name: c_.status for c_ in report.constraints}["valid_assembly"] == "fail"


@pytest.mark.parametrize("answer", [[], {}, "", False, None])
def test_empty_answers_do_not_count_as_a_match(tmp_path, params_file, answer):
    base = compile_scene(params_file)
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          rerun=lambda s: answer)
    assert report.status == "unverified"


def test_rerun_may_return_arrays(tmp_path, params_file):
    base = compile_scene(params_file)
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          rerun=lambda s: site(s, "cup.grasp"))
    assert report.status == "accepted"


def test_shelf_and_cup_left_in_mid_air_are_not_accepted(tmp_path):
    pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"shelf": block(m, "shelf", (0, 0, 1.5), (0.6, 0.3, 0.02)),
                 "cup": block(m, "cup", (0.2, 0.1, 1.52), (0.06, 0.06, 0.1))}
        m.element("IfcSlab", "floor", m.place((-1, -1, -0.1)), m.shape(m.box((3, 3, 0.1))))
        block(m, "left", (-0.053, 0, 0), (0.05, 0.3, 2))  # 3 mm modelling gaps
        block(m, "right", (0.603, 0, 0), (0.05, 0.3, 2))
        return parts

    report = accepted_or_not(tmp_path, build, {"shelf.top_y": 0.2}, ["shelf", "cup"])
    assert report.status == "unverified", report


@pytest.mark.parametrize("shift", [0.035, 0.055])
def test_lid_left_hanging_by_its_edge_is_not_accepted(tmp_path, shift):
    pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"table": block(m, "table", (0, 0, 0), (1, 1, 0.5)),
                 "cup": block(m, "cup", (0.4, 0.4, 0.5), (0.06, 0.06, 0.1))}
        block(m, "lid", (0.4, 0.4, 0.6), (0.06, 0.06, 0.01))
        m.element("IfcSlab", "floor", m.place((-1, -1, -0.1)), m.shape(m.box((3, 3, 0.1))))
        return parts

    report = accepted_or_not(tmp_path, build, {"cup.rest_x": shift}, ["table", "cup"])
    assert report.status == "unverified", report


def test_ladle_that_would_tip_off_the_moved_cup_is_not_accepted(tmp_path):
    """Before the edit its steadiness cannot be proven; after it, it provably tips."""
    pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"table": block(m, "table", (0, 0, 0), (1, 1, 0.5)),
                 "cup": block(m, "cup", (0.4, 0.4, 0.5), (0.06, 0.06, 0.1))}
        m.element("IfcSlab", "floor", m.place((-1, -1, -0.1)), m.shape(m.box((3, 3, 0.1))))
        bowl, handle = m.box((0.05, 0.05, 0.02)), m.box((0.15, 0.01, 0.01))
        handle.Position = m.axes((0.05, 0.02, 0.01))
        shape = m.shape(bowl)
        shape.Representations[0].Items = [bowl, handle]
        m.element("IfcFurniture", "ladle", m.place((0.4, 0.4, 0.6)), shape)
        return parts

    report = accepted_or_not(tmp_path, build, {"cup.rest_x": -0.02}, ["table", "cup"])
    assert report.status == "unverified", report


def test_a_declared_support_does_not_excuse_a_new_fall(tmp_path):
    ifcopenshell = pytest.importorskip("ifcopenshell")

    def build(m):
        parts = {"table": block(m, "table", (0, 0, 0), (1, 1, 0.5)),
                 "cup": block(m, "cup", (0.4, 0.4, 0.5), (0.06, 0.06, 0.1))}
        m.element("IfcSlab", "floor", m.place((-1, -1, -0.1)), m.shape(m.box((3, 3, 0.1))))
        bowl, handle = m.box((0.05, 0.05, 0.02)), m.box((0.15, 0.01, 0.01))
        handle.Position = m.axes((0.05, 0.02, 0.01))
        shape = m.shape(bowl)
        shape.Representations[0].Items = [bowl, handle]
        ladle = m.element("IfcFurniture", "ladle", m.place((0.4, 0.4, 0.6)), shape)
        record = json.dumps({"node_id": "ladle", "roles": ["utensil"], "deps": ["cup"]})
        prop = m.f.create_entity("IfcPropertySingleValue", Name="record",
                                 NominalValue=m.f.create_entity("IfcText", record))
        pset = m.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                 Name="HumanSim", HasProperties=[prop])
        m.f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                          RelatedObjects=[ladle], RelatingPropertyDefinition=pset)
        return parts

    report = accepted_or_not(tmp_path, build, {"cup.rest_x": -0.02}, ["table", "cup"])
    assert report.status == "unverified", report


def test_reverse_edits_cannot_be_replayed_without_saying_what_they_are(tmp_path, params_file):
    base = compile_scene(params_file)
    with pytest.raises(TypeError, match="edit_semantics"):
        world.export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out")
    assert not (tmp_path / "out").exists()
