import json
from math import sqrt
from pathlib import Path

import pytest

from contracts.records import Trajectory
from engine.motion import plan
from engine.motion.diagnostic import evaluate_fixture
from engine.motion.examples import scenarios
from engine.verify import verify
from engine.verify.fixture import verify_fixture
from engine.verify.geometry import first_hit, segment_box

DOCS = Path(__file__).resolve().parents[2] / "docs" / "human-sim"


def kitchen():
    return json.loads((DOCS / "kitchen.json").read_text())


def test_kitchen_and_forged_witness():
    raw = kitchen()
    result = evaluate_fixture(raw)
    for key, fields in json.loads((DOCS / "expected.json").read_text()).items():
        assert {k: result[key][k] for k in fields} == fields
    assert result["screen"]["first_blocker"] == "screen"
    assert {p["status"] for p in result["lower"]["branches"]} == {"pass", "fail"}
    assert verify_fixture(raw, result)["status"] == "pass"
    result["lower"]["witness"]["elbow_m"][1] += .01
    result["screen"]["sight"] = "pass"
    result["forward"].update(reach="fail", reason="outside_outer_bound")
    assert set(verify_fixture(raw, result)["violations"]) == {
        "lower.pose", "screen.geometry", "forward.exclusion"}


def test_units_and_reflection():
    raw = kitchen()
    original = evaluate_fixture(raw)
    raw["units"] = "m"
    for key in ("upper_arm", "forearm", "capsule_radius"):
        raw["body"][key] /= 1000
    raw["policy"]["wrist_tolerance"] /= 1000
    for point in [raw["body"]["right_shoulder"], raw["body"]["eye_midpoint"],
                  raw["wrist"], raw["mark"]]:
        point[:] = [-point[0] / 1000, point[1] / 1000, point[2] / 1000]
    for v in raw["variants"]:
        v["dy"] /= 1000
        v["target_dz"] /= 1000
    for box in [*raw["fixed_boxes"], raw["shelf"], *raw["variants"][-1]["extra_boxes"]]:
        box["min"][0], box["max"][0] = -box["max"][0], -box["min"][0]
        for key in ("min", "max"):
            box[key] = [x / 1000 for x in box[key]]
    for name, row in evaluate_fixture(raw).items():
        for field in ["reach", "sight", "outer_margin_mm", "first_blocker"]:
            assert row[field] == original[name][field]


def test_closest_corner_and_tangent_ray():
    low, high = [0, 0, 0], [1, 1, 1]
    assert segment_box([-2, 0, .5], [0, -2, .5], low, high) == pytest.approx((sqrt(2), .5))
    assert first_hit([-1, 0, 0], [1, 0, 0], low, high) == .5
    assert first_hit([0, 0, 0], [0, 0, 0], low, high) == 0
    assert first_hit([-1, 0, 0], [-1, 1, 1], low, high) is None


@pytest.mark.parametrize("name", ["step", "aisle", "yield", "workstation"])
def test_replay_verified_routes(name):
    trial = scenarios()[name]
    result = plan(trial)
    assert result["status"] == "pass"
    stored = Trajectory.model_validate_json(json.dumps(result["trajectory"]))
    track = stored.model_dump(mode="json", by_alias=True)
    assert verify(trial, track)["status"] == "pass"
    if name != "step":
        assert any(a["check"]["status"] == "fail" for a in result["attempts"])
    actor = trial["actors"][0]["id"]
    track["samples"][-1]["roots"][actor]["translation"][0] += .05
    assert verify(trial, track)["status"] == "fail"


@pytest.mark.parametrize("name,blocker", [
    ("deadlock", "west"), ("chair", "curb"), ("door", "door"), ("blocked", "panel")])
def test_collision_is_not_global_exclusion(name, blocker):
    trial = scenarios()[name]
    result = plan(trial)
    assert result["status"] == "unknown"
    trajectory = result["attempts"][0]["trajectory"]
    check = verify(trial, trajectory)
    assert check["status"] == "fail"
    assert check["closest"]["pair"][1] == blocker
    assert 0 < check["closest"]["t"] < trajectory["samples"][-1]["t"]
    if name == "door":
        trial["doors"][0]["omega_rad_s"] = 0
        assert verify(trial, trajectory)["status"] == "pass"


def test_boundary_and_budget():
    cases = scenarios()
    assert plan(cases["fixed"])["status"] == "fail"
    assert plan(dict(cases["step"], budget=0))["reason"] == "budget_exhausted"
    assert plan(dict(cases["workstation"], uncertainty_m=.2))["status"] == "unknown"
    assert plan(dict(cases["step"], deadline_s=float("nan")))["status"] == "error"
    trajectory = plan(cases["step"])["trajectory"]
    trajectory["trial_key"] = "fixed"
    assert verify(cases["fixed"], trajectory)["status"] == "fail"
    trajectory["samples"][1]["t"] = 0
    assert verify(cases["fixed"], trajectory)["status"] == "error"


@pytest.mark.parametrize("field", ["rotation", "translation", "controls", "t"])
def test_boolean_is_not_a_recorded_number(field):
    trial = scenarios()["step"]
    track = plan(trial)["trajectory"]
    sample = track["samples"][0]
    if field == "t":
        sample["t"] = False
    elif field == "controls":
        sample["controls"]["shoulder"][0] = True
    else:
        sample["roots"]["shoulder"][field][0] = False
    assert verify(trial, track)["status"] == "error"


@pytest.mark.parametrize("bad", [
    {"id": 1}, {"id": " "}, {"fixed": "false"}, {"fixed": 1}, {"speed_m_s": False},
    {"radius_m": -.01}, {"goal": [1, 2]}, {"start": [0, False, 0]},
    {"parts": [{"id": 0, "offset_m": [0, 0, 0], "radius_m": .1}]},
    {"parts": [{"id": "shoe", "offset_m": [0, 0, 0], "radius_m": .1}] * 2},
])
def test_invalid_actor_cannot_generate_exclusion(bad):
    trial = scenarios()["fixed"]
    trial["actors"][0].update(bad)
    assert plan(trial)["status"] == "error"


@pytest.mark.parametrize("angle", ["initial_rad", "omega_rad_s"])
def test_door_rejects_boolean_angle(angle):
    trial = scenarios()["door"]
    trial["doors"][0][angle] = True
    assert plan(trial)["status"] == "error"


@pytest.mark.parametrize("key,value", [
    ("distance_m", .01), ("arm_length_m", .2), ("target_m", [False, 1.75, .2]),
    ("shoulder_m", [0, 1., 1.]), ("scope", "whole_body"),
])
def test_reject_false_geometry(key, value):
    raw = kitchen()
    result = evaluate_fixture(raw)
    result["lower"][key] = value
    assert verify_fixture(raw, result)["status"] == "fail"


@pytest.mark.parametrize("point", [[0], [0, 0, 0, 0], [False, 1., .5], None])
def test_reject_malformed_witness(point):
    raw = kitchen()
    result = evaluate_fixture(raw)
    result["lower"]["witness"]["elbow_m"] = point
    assert verify_fixture(raw, result)["status"] == "fail"


def test_inner_exclusion_and_outer_tangency():
    raw = kitchen()
    raw["wrist"] = [0, 1450, 699]
    result = evaluate_fixture(raw)
    assert result["base"]["reason"] == "inside_inner_bound"
    assert verify_fixture(raw, result)["status"] == "pass"
    raw["wrist"] = [0, 2100, 700]
    result = evaluate_fixture(raw)
    assert result["base"]["reach"] == "pass"
    assert result["base"]["outer_margin_mm"] == 0.
    assert verify_fixture(raw, result)["status"] == "pass"
