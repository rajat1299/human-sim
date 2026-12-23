"""Full-system acceptance ledger (implementation.md 08 suite 2 and 09, context.md demonstration).

A skip here means NOT YET RUNNABLE, never pass. Each entry becomes a real test once the
systems it needs exist and publish the records it must read; until the body is written the
entry stays a skip even when the packages are present.

The completion gate turns every remaining skip into a failure:

    HS_REQUIRE_ACCEPTANCE=1 pytest tests/integration
"""
from copy import deepcopy
import json
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENT = ROOT / "docs/human-sim/experiment.json"


def present(module):
    try:
        return find_spec(module) is not None
    except ModuleNotFoundError:  # parent package is absent
        return False


def not_runnable(reason):
    if os.environ.get("HS_REQUIRE_ACCEPTANCE"):
        pytest.fail(f"acceptance incomplete: {reason}")
    pytest.skip(f"not yet runnable: {reason}")


def require(*modules):
    missing = [m for m in modules if not present(m)]
    if missing:
        not_runnable(f"missing {', '.join(missing)}")


def hs(*args, cwd):
    code = "import sys; from cli.main import main; sys.exit(main())"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
    return subprocess.run([sys.executable, "-c", code, *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=600)


# The only command whose success and failure can be judged from the exit code alone.
def test_cli_validate_accepts_the_experiment(tmp_path):
    require("cli.main")
    result = hs("validate", str(EXPERIMENT), cwd=tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("key, value", [
    ("units", "mm"), ("actions", []), ("schema", "human-sim.experiment.v0"), ("seed", -1)])
def test_cli_validate_rejects_malformed_variants(tmp_path, key, value):
    require("cli.main")
    good = hs("validate", str(EXPERIMENT), cwd=tmp_path)
    assert good.returncode == 0, "a validator that rejects everything proves nothing: " + good.stderr
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**json.loads(EXPERIMENT.read_text()), key: value}))
    result = hs("validate", str(bad), cwd=tmp_path)
    assert result.returncode != 0
    assert "Traceback" not in result.stderr, "a crash is not a rejection"


ENGINE = ("world", "tasks", "engine.motion", "engine.physics", "engine.verify", "runtime", "cli.main")
PEOPLE = (*ENGINE, "engine.humans")
STUDY = (*PEOPLE, "engine.population", "design", "studies.analysis")

# id -> (packages that must exist first, what the test has to show)
CRITERIA = {
    # context.md: full-system acceptance demonstration
    "step_resolves_fixed_stance_failure": (PEOPLE, "same design, fixed-stance and free-strategy: one person's failure is resolved by stepping"),
    "valid_pose_blocked_approach": (PEOPLE, "a valid final pose whose approach is blocked"),
    "moving_door_conflict": (PEOPLE, "a conflict that a closed-door test does not see"),
    "seated_route": (PEOPLE, "seated route with the actual powered-chair envelope"),
    "object_transfer": (PEOPLE, "object transfer with verified grasp and release"),
    "two_people_narrow_aisle": (PEOPLE, "negotiation, symmetric deadlock and a feasible passing bay"),
    "thousand_identities": (STUDY, "1,000 saved identities, baseline and candidate, full status matrix and compute cost"),
    "review_patch_roundtrip": (STUDY, "element-level patch applied to a copy, reimported, result reproduced"),
    "incremental_rerun": (STUDY, "second run identifies only changed dependencies and matches a clean run"),
    # implementation.md 09: end-to-end
    "resolve_all_assets": (("world", "cli.main"), "imports the kitchen and resolves every referenced asset"),
    "every_required_policy": (PEOPLE, "whole task under standing and seated policies"),
    "paired_design_comparison": (STUDY, "paired cohorts, 4 by 4 transition table, bounds [p, 1-f]"),
    "replay_without_solver": (PEOPLE, "witness replays with the planner unavailable"),
    "reproduce_failure_and_unknown": (PEOPLE, "one failure and one unknown reproduce"),
    "validity_labels": (PEOPLE, "unsupported and unvalidated outputs are labelled as such"),
    "second_task_no_code_change": (ENGINE, "a second authored task runs with no code changes"),
    "cross_machine_replay": (PEOPLE, "replay on a different machine matches within tolerances"),
    # implementation.md 08 suite 2: integrated simulation
    "recover_known_trajectories": (PEOPLE, "forward-constructed solvable trajectories are recovered"),
    "impossible_with_certificate": (PEOPLE, "impossible cases fail with an analytical certificate"),
    "reachable_wrist_impossible_grip": (PEOPLE, "reachable wrist, impossible grip, is not a pass"),
    "mid_swing_collision": (PEOPLE, "collision between clear door endpoints is found"),
    "foot_sliding": (PEOPLE, "foot sliding is rejected"),
    "chair_blocked_footrests": (PEOPLE, "blocked footrests stop the chair"),
    "resource_contention": (PEOPLE, "two agents cannot use one resource at once"),
    "edit_harms_subgroup": (STUDY, "an edit that harms a subgroup is reported and not auto-recommended"),
    "seeded_planner_defects": (("engine.motion", "engine.verify"), "the independent verifier catches every seeded planner defect"),
    "mirrored_and_equivalent_units": (ENGINE, "mirrored scenes and equivalent unit systems agree"),
    "cli_and_studio_same_hashes": ((*PEOPLE, "api"), "kitchen, workstation and shared aisle through CLI and studio from the same artifact hashes"),
}


def check_seeded_planner_defects():
    """Every faulty witness must fail for the seeded reason in the original SI proxy case."""
    from engine.motion import plan
    from engine.motion.examples import scenarios
    from engine.verify import verify

    cases = scenarios()
    for name, obstacle in (("blocked", "panel"), ("door", "door"), ("fixed", None)):
        original = cases[name]
        planner_input = deepcopy(original)
        if name == "fixed":
            planner_input["actors"][0]["fixed"] = False
        else:
            del planner_input["boxes" if name == "blocked" else "doors"]
        proposal = plan(planner_input)
        assert proposal["status"] == "pass" and proposal["attempts"], name
        for attempt in proposal["attempts"]:
            trajectory = attempt["trajectory"]
            assert verify(planner_input, trajectory)["status"] == "pass", name
            report = verify(original, trajectory)
            assert report["status"] == "fail", (name, report)
            if obstacle:
                assert any(v["reason"] == "collision" and obstacle in v["pair"]
                           for v in report["violations"]), (name, report)
            else:
                assert any(v["reason"] == "fixed_root" for v in report["violations"]), report

    trial = cases["step"]
    witness = plan(trial)["trajectory"]
    assert verify(trial, witness)["status"] == "pass"
    forged_control, forged_pose = deepcopy(witness), deepcopy(witness)
    for sample in forged_control["samples"]:
        sample["controls"]["shoulder"] = [0., 0., 0.]
    forged_pose["samples"][-1]["roots"]["shoulder"]["translation"][0] += 0.25
    for forged in (forged_control, forged_pose):
        report = verify(trial, forged)
        assert report["status"] == "fail", report
        assert any(v["reason"] == "replay_drift" for v in report["violations"]), report


def statuses(attempt):
    return {c["predicate"]: c["status"] for c in attempt["checks"]}


def check_second_task_no_code_change():
    """A task authored as data, on another scene, goes through the same planner and verifier."""
    from runtime.trial import recheck, run_trial

    task = ROOT / "studies/scenarios/loading_guard.json"
    outcome = run_trial(task)
    found = statuses(outcome["attempts"][-1])
    assert found["step:go"] == found["step:open"] == "pass"
    assert found["collision"] == found["self_collision"] == found["door_motion"] == "pass"
    assert found["goals"] == "pass"
    assert outcome["status"] == "unknown", "a synthetic body decides nothing"
    assert recheck(task, outcome)["integrity"] == "valid"


def check_reachable_wrist_impossible_grip():
    """The aisle parcel is over 90 mm every way, the most the synthetic hand opens. The hand
    gets to it without a collision, and no grip exists."""
    from runtime.trial import run_trial

    outcome = run_trial(ROOT / "studies/scenarios/aisle_parcel.json")
    assert len(outcome["attempts"]) == 2, "both hands are tried"
    best = statuses(outcome["attempts"][0])
    assert best["hand_at:take"] == "pass" and best["grip:take"] == "fail"
    assert best["step:take"] != "pass", "a two-handed carry is not modelled, so not a fail"
    assert best["collision"] == best["self_collision"] == "pass"
    assert best.get("grasp_geometry") is None, "nothing was ever held"
    assert outcome["status"] != "pass" and outcome["witness"] is None


FULL_PATH = {
    "seeded_planner_defects": check_seeded_planner_defects,
    "second_task_no_code_change": check_second_task_no_code_change,
    "reachable_wrist_impossible_grip": check_reachable_wrist_impossible_grip,
}


@pytest.mark.parametrize("criterion", CRITERIA)
def test_acceptance(criterion):
    needs, shows = CRITERIA[criterion]
    require(*needs)
    if criterion in FULL_PATH:
        FULL_PATH[criterion]()
        return
    not_runnable(f"packages exist but this check is not written yet: {shows}")


def test_held_out_physical_trial():
    """Synchronized predicted and observed trajectories, a mismatch explained, validity limits shown."""
    not_runnable("externally blocked: no ethics approval, participants, instruments or measured data")
