import numpy as np
import pytest

from world import StaleBase, apply_design, compile_scene, export_patch, site
from world.compile import load_params, params_document
from world.kitchen import ASSETS, KitchenParams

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
    report = export_patch(params_file, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out")
    assert report.status == "accepted", report
    assert params_file.read_bytes() == before
    assert report.patch.edits == {"shelf.top_y": 1.5}
    assert report.patch.reverse_edits == {"shelf.top_y": 1.65}
    assert {"shelf", "cup"} <= set(report.patch.impacted_ids)
    assert "table" not in report.patch.impacted_ids
    assert report.old_bounds["cup"][0][1] - report.new_bounds["cup"][0][1] == pytest.approx(0.15)
    assert report.patch.reimport_digest == report.candidate_digest
    assert {c.name: c.status for c in report.constraints}["within_budget"] == "unknown"
    copy = load_params(tmp_path / "out" / "kitchen.candidate.json")
    assert copy == apply_design(KitchenParams(), (("shelf.top_y", -0.15),))
    assert compile_scene(apply_design(copy, (("shelf.top_y", 0.15),))).digest == base.digest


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
                          base.digest, tmp_path / "out")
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
    patched = compile_scene(tmp_path / "out" / "kitchen.candidate.ifc")
    assert patched.parameter("shelf.depth") == 0.3


def test_foreign_ifc_shelf_moves_with_what_rests_on_it(tmp_path):
    pytest.importorskip("ifcopenshell")
    from .test_ifc import Model
    m = Model("MILLI")
    shelf = m.element("IfcFurniture", "shelf", m.place((0, 0, 1500)),
                      m.shape(m.box((600, 300, 20))))
    cup = m.element("IfcFurniture", "cup", m.place((200, 100, 1520)),  # not nested in the shelf
                    m.shape(m.box((60, 60, 100))))
    other = m.element("IfcFurniture", "crate", m.place((2000, 0, 0)), m.shape(m.box((100, 100, 100))))
    source = m.save(tmp_path / "foreign.ifc")
    ids = {"bindings": {"shelf": shelf.GlobalId, "cup": cup.GlobalId}}
    base = compile_scene(source, ids)
    assert base.parameter("shelf.top_y") == pytest.approx(1.52)
    report = export_patch(source, {"shelf.top_y": -0.15}, base.digest, tmp_path / "out",
                          overrides=ids)
    assert report.status == "accepted", report
    assert set(report.patch.impacted_ids) == {"shelf", "cup"}
    patched = compile_scene(tmp_path / "out" / "foreign.candidate.ifc", ids)
    assert patched.parameter("shelf.top_y") == pytest.approx(1.37)
    assert patched.node(other.GlobalId) == base.node(other.GlobalId)
