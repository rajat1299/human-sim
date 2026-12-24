"""Compiled scenes and tasks through planning and the independent verifier.

The body is synthetic (engine/humans/reduced.py), so these show what the machinery
detects, not what any person can do, and every outcome here is `unknown`.
"""
import copy
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from engine.humans import reduced
from engine.motion import articulated as planner
from engine.verify import articulated as verifier
from runtime.trial import prepare, recheck, run_trial

ROOT = Path(__file__).resolve().parents[2]
KITCHEN = ROOT / "docs/human-sim/experiment.json"
GUARD = ROOT / "studies/scenarios/loading_guard.json"
LOADING = ROOT / "studies/scenarios/workstation_loading.json"


def checks(attempt):
    return {c["predicate"]: (c["status"], c["reason"]) for c in attempt["checks"]}


@pytest.fixture(scope="module")
def kitchen():
    return run_trial(KITCHEN)


@pytest.fixture(scope="module")
def walked(kitchen):
    """The kitchen scene, task and recorded samples, for seeding defects."""
    _, scene, task, _ = prepare(KITCHEN)
    return scene, task, kitchen["attempts"][0]["trajectory"]


def verdict(walked, samples):
    scene, task, trajectory = walked
    report = verifier.verify(reduced.human(), scene, task, {**trajectory, "samples": samples})
    return {c["predicate"]: (c["status"], c["reason"]) for c in report["checks"]}


def test_planner_and_verifier_pose_the_same_body():
    """Two separate implementations of the chain must agree, or one of them is wrong."""
    rng = np.random.default_rng(1)
    for _ in range(20):
        q = planner.REST.copy()
        q[:3] = rng.uniform(-2, 2, 3)
        q[3:] = rng.uniform(*planner.limits(reduced.SYNTHETIC).T)
        theirs = planner.frames(reduced.SYNTHETIC, q)
        pose = {"x": q[0], "z": q[1], "yaw": q[2],
                **{name: q[i] for name, i in planner.INDEX.items()}}
        for name, (rotation, position) in verifier._chain(reduced.SYNTHETIC, pose).items():
            assert np.allclose(theirs[name][:3, :3], rotation, atol=1e-12)
            assert np.allclose(theirs[name][:3, 3], position, atol=1e-12)


def test_kitchen_walk_open_and_grasp_are_verified_but_the_trial_stays_unknown(kitchen):
    assert kitchen["status"] == "unknown" and kitchen["witness"] is None
    assert "synthetic_body" in kitchen["reasons"]
    found = checks(kitchen["attempts"][0])
    for name in ("initial_state", "joint_limits", "speed", "collision", "self_collision",
                 "door_motion", "object_motion", "grasp_geometry",
                 "step:approach", "step:open", "step:take"):
        assert found[name][0] == "pass", (name, found[name])
    # nobody supplied the cup's mass or friction, or a grip strength
    assert found["grasp_force"] == ("unknown", "missing_mass_kg_friction_grip_force_n")
    assert found["within_capacity"][0] == "unknown"
    assert found["visibility"] == ("unknown", "body_facing_and_gaze_not_modelled")
    assert found["step:fill"] == ("unknown", "waits_for_move")
    assert found["step:move"] == ("unknown", "op_not_implemented")


def test_recorded_checks_reproduce_without_the_planner(kitchen, tmp_path):
    path = tmp_path / "outcome.json"
    path.write_text(json.dumps(kitchen))
    code = ("import sys, json; sys.modules['engine.motion.articulated'] = None\n"
            "from runtime.trial import recheck\n"
            "print(recheck(sys.argv[1], json.load(open(sys.argv[2])))['integrity'])")
    done = subprocess.run([sys.executable, "-c", code, str(KITCHEN), str(path)], cwd=ROOT,
                          capture_output=True, text=True, timeout=600)
    assert done.stdout.strip() == "valid", done.stderr

    forged = copy.deepcopy(kitchen)
    forged["attempts"][-1]["checks"][0]["reason"] = "looks_fine"
    forged["checks"] = []
    with pytest.raises(ValueError, match="does not reproduce"):
        recheck(KITCHEN, forged)
    with pytest.raises(ValueError, match="different inputs"):
        recheck(GUARD, kitchen)


def test_supplied_synthetic_facts_decide_grasp_force_and_are_recorded():
    facts = {"cup.mass_kg": 0.3, "cup.friction": 0.6}
    strong = run_trial(KITCHEN, facts=facts, grip_force_n=30)
    found = checks(strong["attempts"][0])
    assert found["grasp_force"] == ("pass", "two_pad_friction_bound_on_assumed_inputs")
    assert strong["status"] == "unknown" and "assumption:grip_force_n=30.0" in strong["reasons"]
    assert strong["trial"]["solver_config"]["fact:cup.mass_kg"] == 0.3
    _, scene, task, _ = prepare(KITCHEN, facts=facts)
    trajectory = strong["attempts"][0]["trajectory"]
    weak = verifier.verify(reduced.human(1.0), scene, task, trajectory)
    assert {c["predicate"]: c["status"] for c in weak["checks"]}["grasp_force"] == "fail"


def test_walking_through_furniture_between_clear_samples_is_caught(walked):
    scene, task, trajectory = walked
    first = trajectory["samples"][0]
    across = copy.deepcopy(first)
    across["t"] = 6.0
    across["roots"]["actor"]["translation"] = [2.3, 0.0, 1.0]  # the far side of the table
    assert verdict(walked, [first])["collision"][0] == "pass"
    there = copy.deepcopy(across)
    there["t"] = 0.0
    assert verdict(walked, [there])["collision"][0] == "pass"
    assert verdict(walked, [first, across])["collision"][0] == "fail"


def test_seeded_trajectory_defects_are_caught(walked):
    samples = walked[2]["samples"]
    first = samples[0]

    def later(t=1.0):
        sample = copy.deepcopy(first)
        sample["t"] = t
        return sample

    alone = later()
    alone["joints"]["door_hinge"] = [0.2]
    assert verdict(walked, [first, alone])["door_motion"] == ("fail", "moved_without_a_grip")

    floating = later()
    floating["objects"] = {"cup": {"translation": [0.0, 1.9, 0.2], "rotation": [0, 0, 0, 1]}}
    found = verdict(walked, [first, floating])
    assert found["object_motion"] == ("fail", "moved_before_grasp")
    assert found["grasp_geometry"][0] == "fail"

    bent = later()
    bent["joints"]["actor/r_elbow"] = [3.0]
    assert verdict(walked, [first, bent])["joint_limits"][0] == "fail"

    fast = later(0.01)
    fast["roots"]["actor"]["translation"][0] += 0.5
    assert verdict(walked, [first, fast])["speed"] == ("fail", "root_speed")

    claims = later()
    claims["predicates"] = ["cup.stable_on_table"]
    assert verdict(walked, [first, claims])["record"][0] == "error"


def test_a_carried_cup_cannot_leave_the_hand(walked):
    samples = copy.deepcopy(walked[2]["samples"])
    carried = next(i for i, s in enumerate(samples) if s["objects"])
    samples = samples[:carried + 4]
    samples[-1]["objects"]["cup"]["translation"][1] += 0.05
    assert verdict(walked, samples)["object_motion"] == ("fail", "left_the_hand")
    samples[-1]["objects"] = copy.deepcopy(samples[-2]["objects"])
    samples[-1]["joints"]["actor/r_grip"] = [0.09]
    assert verdict(walked, samples)["object_motion"] == ("fail", "left_the_hand")


def test_recheck_rejects_edited_records(kitchen):
    def relabelled(o):
        o["attempts"][0]["strategy"] = "step/l"

    def dropped(o):
        o["attempts"], o["checks"] = [], []

    def reason(o):
        o["reasons"].remove("synthetic_body")

    def effort(o):
        o["resources"] = {"cpu_s": 1.0}

    def setting(o):
        o["trial"]["solver_config"]["grip_force_n"] = 99.0

    for forge in (relabelled, dropped, reason, effort, setting):
        forged = copy.deepcopy(kitchen)
        forge(forged)
        with pytest.raises(ValueError):
            recheck(KITCHEN, forged)


def test_only_mass_and_friction_may_be_supplied():
    with pytest.raises(ValueError, match="only"):
        prepare(KITCHEN, facts={"cabinet.width": 2.0})


def test_scene_parts_cannot_be_carried_off_and_an_object_still_inside_is_not_taken(walked):
    samples = copy.deepcopy(walked[2]["samples"])
    carried = next(i for i, s in enumerate(samples) if s["objects"])
    assert verdict(walked, samples[:carried + 3])["step:take"][0] != "pass"
    moved = copy.deepcopy(samples[0])
    moved["t"] = 1.0
    moved["objects"] = {"table": {"translation": [0.0, 1.0, 0.0], "rotation": [0, 0, 0, 1]}}
    assert verdict(walked, [samples[0], moved])["object_motion"] == ("fail", "not_a_loose_object")


def test_jaws_have_a_speed_limit_and_every_non_neighbour_pair_is_swept(walked):
    first = walked[2]["samples"][0]
    snapped = copy.deepcopy(first)
    snapped["t"] = 0.01
    snapped["joints"]["actor/r_grip"] = [first["joints"]["actor/r_grip"][0] + 0.05]
    assert verdict(walked, [first, snapped])["speed"] == ("fail", "grip_speed")
    pairs = {frozenset(p) for p in reduced.self_pairs()}
    assert {frozenset(("l_upper", "r_upper")), frozenset(("l_foot", "r_foot"))} <= pairs
