"""The trial on bodies of different sizes, with published values and declared assumptions.

The GNM tests need `HS_GNM_WEIGHTS` and the GNM source, and skip without them. Everything
here is model geometry or authored numbers, so no outcome is anything but `unknown`.
"""
import copy
import math
import os
from dataclasses import replace
from pathlib import Path

import pytest

from engine.humans import reduced
from engine.verify import articulated as verifier
from runtime.execution import revision
from runtime.trial import _body, _published, _spec, prepare, recheck, run_trial
from studies.scenarios.sourced import load_sourced

ROOT = Path(__file__).parents[2]
KITCHEN = ROOT / "docs/human-sim/experiment.json"
CUP = {"cup.mass_kg": 0.3, "cup.friction": 0.6}

gnm = pytest.mark.skipif(not os.environ.get("HS_GNM_WEIGHTS"), reason="no GNM weights")


def short(**changes):
    """An authored body about two thirds the size of the default one."""
    return reduced.build(**{**dict(
        id="authored-short", source=reduced.SOURCE, hip=0.62, shoulder=(0.13, 0.32, 0.0),
        upper=0.2, forearm=0.18, grip=0.06, torso=(0.08, 0.0), head=(0.46, 0.0, 0.08),
        eye=(0.47, -0.07), upper_r=0.03, fore_r=0.024, leg_x=0.07, leg_r=0.05,
        foot=(0.03, -0.1, 0.02), stature=1.16), **changes})


@pytest.fixture(scope="module")
def walked():
    """A verified default-body motion through the kitchen."""
    return run_trial(KITCHEN)["attempts"][0]["trajectory"]


def checks(body, trajectory, record=None):
    _, scene, task, _ = prepare(KITCHEN)
    report = verifier.verify(record or body.human(), scene, task, trajectory, body)
    return report["status"], {c["predicate"]: (c["status"], c["reason"]) for c in report["checks"]}


def test_the_verifier_refuses_a_record_of_another_body(walked):
    for body, record in ((short(), reduced.human()), (reduced.SYNTHETIC, short().human()),
                         (short(), short(upper=0.21).human())):
        status, found = checks(body, walked, record)
        assert status == "error"
        assert found["record"][1] == "the body is not the one in the human record"


def test_the_verifier_reads_dimensions_from_the_body(walked):
    """The same motion on a shorter body puts its hands somewhere else."""
    _, found = checks(short(), walked)
    assert found["step:approach"] == ("unknown", "not_reached")
    assert found["step:take"][0] == "unknown" and found["grasp_geometry"][0] == "fail"


def test_an_arm_that_cannot_clear_its_torso_is_never_clear_of_itself(walked):
    deep = short(torso=(0.2, 0.0))
    assert deep.unchecked and ("torso", "r_upper") not in deep.self_pairs()
    assert not short().unchecked and not reduced.SYNTHETIC.unchecked
    _, found = checks(deep, walked)
    assert found["self_collision"][0] != "pass"


def test_the_verifier_refuses_a_body_with_other_shapes(walked):
    """Same id, joints and limits: only the capsules or the hand differ."""
    for other in (replace(reduced.SYNTHETIC, capsules=()),
                  replace(reduced.SYNTHETIC, grip=0.09),
                  replace(reduced.SYNTHETIC, max_aperture=0.5),
                  replace(reduced.SYNTHETIC, upper=3.0)):
        status, _ = checks(other, walked, reduced.human())
        assert status == "error"


def test_a_step_is_not_shown_by_a_motion_that_broke_a_limit_first(walked):
    hurried = {**walked, "samples": [{**s, "t": s["t"] / 1000} for s in walked["samples"]]}
    _, found = checks(reduced.SYNTHETIC, hurried)
    assert found["speed"][0] == "fail"
    for step in ("step:approach", "step:open", "step:take"):
        assert found[step][0] == "unknown", step
    opened = copy.deepcopy(walked["samples"][:1])
    opened[0]["joints"]["door_hinge"] = [1.5]
    _, found = checks(reduced.SYNTHETIC, {**walked, "samples": opened})
    assert found["initial_state"][0] == "fail" and found["step:open"][0] != "pass"
    assert found["goals"][0] == "unknown"


def test_a_hand_at_something_too_wide_is_not_shown_by_a_broken_motion(walked):
    narrow = replace(reduced.SYNTHETIC, max_aperture=0.03)  # the motion opens past it
    _, scene, task, _ = prepare(KITCHEN)
    take = next(s for s in task.steps if s.id == "take").model_copy(update={"after": ()})
    alone = task.model_copy(update={"steps": (take,), "witness_order": ("take",)})
    report = verifier.verify(narrow.human(), scene, alone, walked, narrow)
    found = {c["predicate"]: (c["status"], c["reason"]) for c in report["checks"]}
    assert found["joint_limits"][0] == "fail"
    assert found["hand_at:take"] == ("unknown", "joint_limits_violated_before_it")


def test_published_values_are_the_ones_in_the_file():
    limits, grip, used, ends = _published("female:42")
    records = load_sourced().records

    def value(quantity, age):
        return next(r for r in records if r.quantity == quantity and r.sex == "female"
                    and r.age == age)

    assert grip == round(value("grip_strength", "40-44").percentiles.p5 * 9.80665, 2)
    flexion = value("rom_shoulder_flexion", "40-44").value
    assert limits["r_flex"] == limits["l_flex"] == (-0.9, round(math.radians(flexion), 4))
    supination = value("rom_forearm_supination", "20-44").value
    assert limits["r_pron"][0] == -round(math.radians(supination), 4)
    assert len(used) == 7 and all(u.startswith("published:") for u in used)
    assert ("flex", 0) not in ends and ("abd", 0) not in ends
    # nothing is published for these joints, so they keep their authored limits
    assert not {"r_rot", "r_wflex", "r_wdev", "lean"} & set(limits)
    with pytest.raises(ValueError, match="nothing is published"):
        _published("male:12")
    for bad in ("female", "other:30", "male:x"):
        with pytest.raises(ValueError, match="profile"):
            _published(bad)


def test_the_code_revision_covers_the_published_values(monkeypatch):
    before = revision()["code"]
    real = Path.read_text

    def changed(path, *args, **kwargs):
        text = real(path, *args, **kwargs)
        return text + " " if path.name == "sourced.json" else text

    monkeypatch.setattr(Path, "read_text", changed)
    assert revision()["code"] != before


@pytest.fixture(scope="module")
def profiled():
    return run_trial(KITCHEN, profile="female:42", facts=CUP)


def test_a_result_that_rests_on_assumptions_says_so(profiled):
    reasons = profiled["reasons"]
    assert profiled["status"] == "unknown"
    for expected in ("synthetic_body", "capabilities_not_measured_for_this_body",
                     "assumption:cup.mass_kg=0.3", "assumption:cup.friction=0.6",
                     "assumption:hand_max_aperture_m=0.09",
                     "assumption:authored_joint_limits=lean,flex_low,abd_low,rot,wflex,wdev",
                     "assumption:published_group_values_taken_as_this_body",
                     "assumption:grip_dynamometer_force_taken_as_each_pad_force"):
        assert expected in reasons, expected
    assert any(r.startswith("published:grip_strength p5=") for r in reasons)
    assert not any("validated" in r or "measured_for" in r.replace("not_measured_for", "")
                   for r in reasons)
    grasp = [c for a in profiled["attempts"] for c in a["checks"]
             if c["predicate"] == "grasp_force"]
    assert grasp and all(c["reason"] == "two_pad_friction_bound_on_assumed_inputs"
                         for c in grasp)
    assert recheck(KITCHEN, profiled)["integrity"] == "valid"


def test_a_published_strength_alone_does_not_decide_a_grasp():
    out = run_trial(KITCHEN, profile="male:30")
    grasp = [c for a in out["attempts"] for c in a["checks"] if c["predicate"] == "grasp_force"]
    assert grasp and all((c["status"], c["reason"]) == ("unknown", "missing_mass_kg_friction")
                         for c in grasp)


def test_the_profile_cannot_be_changed_after_the_run(profiled):
    for profile in ("female:75", None):
        forged = copy.deepcopy(profiled)
        config = forged["trial"]["solver_config"]
        del config["profile"]
        if profile:
            config["profile"] = profile
        with pytest.raises(ValueError):
            recheck(KITCHEN, forged)
    renamed = copy.deepcopy(profiled)
    renamed["trial"]["humans"] = ["gnm-v4-0-1"]
    with pytest.raises(ValueError):
        recheck(KITCHEN, renamed)


def test_a_body_is_named_by_seed_and_index(monkeypatch):
    monkeypatch.delenv("HS_GNM_WEIGHTS", raising=False)
    assert _body(None) is reduced.SYNTHETIC
    for bad in ("gnm", "gnm:0", "gnm:0:-1", "smpl:0:1"):
        with pytest.raises(ValueError, match="gnm:SEED:INDEX"):
            _body(bad)
    with pytest.raises(ValueError, match="HS_GNM_WEIGHTS"):
        _body("gnm:0:1")


@gnm
def test_gnm_bodies_differ_in_size_and_rebuild_the_same():
    small, large = _body("gnm:0:43"), _body("gnm:0:116")
    assert small.arm_reach < large.arm_reach - 0.15
    assert small.height < large.height - 0.4
    assert small == _body("gnm:0:43") and small.surface_outside_m > 0
    assert small.source == reduced.GNM_SOURCE


@gnm
def test_a_gnm_trial_is_unknown_says_why_and_rechecks():
    out = run_trial(KITCHEN, body="gnm:0:43", facts=CUP)
    assert out["status"] == "unknown"
    assert "body_dimensions_from_gnm_model_geometry" in out["reasons"]
    assert any(r.startswith("model_surface_leaves_the_capsules") for r in out["reasons"])
    assert out["trial"]["humans"] == ["gnm-v4-0-43"]
    assert recheck(KITCHEN, out)["integrity"] == "valid"
    # the cup is 1.7 m up and this body's shoulder about 1.06 m
    for attempt in out["attempts"]:
        found = {c["predicate"]: c["status"] for c in attempt["checks"]}
        assert found["step:take"] == "unknown"


def test_a_trial_names_its_body_only_in_its_humans(profiled):
    """`design.optimize` requires one solver configuration across bodies."""
    assert "body" not in profiled["trial"]["solver_config"]
    assert _spec(["synthetic-reduced-v1"]) is None and _spec(["gnm-v4-3-17"]) == "gnm:3:17"


def test_replacing_a_limit_names_a_joint():
    with pytest.raises(ValueError, match="no such joint"):
        reduced.SYNTHETIC.with_limits({"tail": (0, 1)})
    assert replace(reduced.SYNTHETIC) == reduced.SYNTHETIC
