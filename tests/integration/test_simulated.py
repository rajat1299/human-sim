"""The simulated retrieve-only verdict, its exclusion certificate and the saved study.

One trial here is really planned, on the authored body. Everything else replays it or stands
still. No outcome says anything about a person.
"""
import copy
import csv
import io
import json
import subprocess
import sys
from dataclasses import replace
from math import cos, pi, sin
from pathlib import Path

import numpy as np
import pytest

from cli.main import main
from contracts import Experiment, Trajectory
from contracts.provenance import make_trial
from contracts.records import NOT_ASSESSED, SIMULATED_LABEL, SIMULATED_SCOPE
from design.search import _derive
from engine.humans import reduced
from engine.verify import articulated as verifier
from engine.verify.exclusion import exclusion
from reports import export, runs
from reports import simulated as page
from runtime import simulated
from runtime.trial import _Trial
from world import geometry as g
from world.scene import colliders

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / "studies/scenarios/kitchen_retrieve.json"
SETTINGS = dict(profile="female:42", facts={"cup.mass_kg": 0.3, "cup.friction": 0.6})
SAID = {SIMULATED_LABEL, *(f"not_assessed:{n}" for n in NOT_ASSESSED)}


def short(**changes):
    """An authored body too short for the shelf as built, but not for one 200 mm lower."""
    return reduced.build(**{**dict(
        id="authored-short", source=reduced.SOURCE, hip=0.74, shoulder=(0.13, 0.38, 0.0),
        upper=0.23, forearm=0.21, grip=0.07, torso=(0.09, 0.0), head=(0.52, 0.0, 0.08),
        eye=(0.53, -0.07), upper_r=0.03, fore_r=0.024, leg_x=0.07, leg_r=0.05,
        foot=(0.03, -0.1, 0.02), stature=1.42), **changes})


BODIES = {None: reduced.SYNTHETIC, "test:short": short(),
          "test:twin": replace(reduced.SYNTHETIC, id="authored-twin")}


@pytest.fixture(autouse=True)
def authored_bodies(monkeypatch):
    monkeypatch.setattr(simulated, "_sized", BODIES.__getitem__)


def standing(run):
    """A readable motion that does nothing: one sample at the start, arms down."""
    x, z = run.start
    joints = {f"actor/{n}": [0.0] for n in (*reduced.JOINT_NAMES, *reduced.GRIPS)}
    joints |= {j.id: [j.initial] for j in run.scene.scene.joints}
    return Trajectory.model_validate_json(json.dumps({
        "schema": "human-sim.trajectory.v1", "trial_key": run.trial.trial_key,
        "samples": [{"t": 0, "joints": joints, "roots": {"actor": {
            "translation": [x, 0, z], "rotation": [0, 0, 0, 1]}}}]})).model_dump(
                mode="json", by_alias=True)


def forbidden(*args):
    raise AssertionError("the planner was asked")


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    """(study directory, trial, outcome): the authored body planned once on the base kitchen."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulated, "_sized", BODIES.__getitem__)
        out = tmp_path_factory.mktemp("real")
        study = simulated.Study(STUDY, out, **SETTINGS)
        trial, = study.cohort("search", [None])
        outcome, = study.evaluate([trial])
    return out, trial, outcome.model_dump(mode="json", by_alias=True)


def checks(found):
    return {c["predicate"]: c["status"] for c in found}


def test_a_pass_is_every_check_but_visibility_and_says_what_it_left_out(real):
    _, trial, outcome = real
    assert outcome["status"] == "pass" and outcome["witness"]
    assert set(checks(outcome["checks"]).values()) == {"pass"}
    assert "visibility" not in checks(outcome["checks"]) and "goals" in checks(outcome["checks"])
    assert any(checks(a["checks"]).get("visibility") == "unknown" for a in outcome["attempts"])
    assert SAID <= set(outcome["reasons"])
    assert {"synthetic_body", "assumption:cup.mass_kg=0.3", "assumption:cup.friction=0.6"} \
        <= set(outcome["reasons"])
    assert any(r.startswith("published:grip_strength") for r in outcome["reasons"])
    assert trial.validation_scope == SIMULATED_SCOPE
    # the verified pass is another thing, and stays unknown
    existing = _Trial(STUDY, "base", "standing", ("step",), SETTINGS["facts"], None, 0,
                      profile=SETTINGS["profile"])
    record = existing.outcome([existing.attempt(s, h, a["trajectory"] | {
        "trial_key": existing.trial.trial_key}) for (s, h), a in
        zip(existing.strategies, outcome["attempts"])])
    assert record["status"] == "unknown" and record["witness"] is None
    assert record["trial"]["validation_scope"] == "kinematic_reduced_body_v1"


def test_a_saved_record_is_verified_again_without_the_planner(real):
    out, trial, outcome = real
    code = ("import sys; sys.modules['engine.motion.articulated'] = None\n"
            "from runtime import simulated\n"
            "from contracts.provenance import Trial\n"
            f"study = simulated.Study({str(STUDY)!r}, sys.argv[1], planning=False, **{SETTINGS!r})\n"
            "study.cohort('search', [None])\n"
            "print(study.evaluate([Trial.model_validate_json(sys.argv[2])])[0].status)")
    done = subprocess.run([sys.executable, "-c", code, str(out), trial.model_dump_json(by_alias=True)],
                          cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert done.stdout.strip() == "pass", done.stderr


@pytest.mark.parametrize("forge", [
    lambda o: o["reasons"].remove("not_assessed:visibility"),
    lambda o: o["attempts"][0]["checks"][0].update(reason="looks_fine"),
    lambda o: o["attempts"].pop(),
    lambda o: o.update(status="unknown", witness=None),
    lambda o: o["attempts"][0]["trajectory"]["samples"].__delitem__(slice(1, None)),
])
def test_a_tampered_saved_record_is_refused(real, tmp_path, forge):
    _, trial, outcome = real
    study = simulated.Study(STUDY, tmp_path, planning=False, **SETTINGS)
    study.cohort("search", [None])
    forged = copy.deepcopy(outcome)
    forge(forged)
    (tmp_path / "outcomes").mkdir()
    (tmp_path / "outcomes" / f"{trial.trial_key}.json").write_text(json.dumps(forged))
    with pytest.raises(ValueError):
        study.evaluate([trial])


def test_a_missing_record_is_an_error_when_checking(tmp_path):
    study = simulated.Study(STUDY, tmp_path, planning=False, **SETTINGS)
    with pytest.raises(ValueError, match="no saved record"):
        study.evaluate(study.cohort("search", [None]))


@pytest.fixture(scope="module")
def study(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulated, "_sized", BODIES.__getitem__)
        yield simulated.Study(STUDY, tmp_path_factory.mktemp("stated"), **SETTINGS)


def rewritten(trial, **changes):
    return make_trial(**{**trial.model_dump(mode="json", exclude={"trial_key"}), **changes})


def build(study, trial):
    return simulated._Run(study.spec_json, trial, None)


def test_a_record_whose_digests_differ_from_its_inputs_is_refused(study):
    trial, = study.cohort("search", [None])
    hashes = trial.asset_hashes.model_dump()
    for changes in (dict(input_digest="0" * 64), dict(base_scene_revision="0" * 64),
                    dict(asset_hashes={**hashes, "task": "0" * 64}),
                    dict(asset_hashes={**hashes, "humans": {trial.humans[0]: "0" * 64}}),
                    dict(solver_config={**trial.solver_config, "producer": "0" * 64}),
                    dict(fidelity="analytic_fixture")):
        with pytest.raises(ValueError, match="differ from what its inputs make"):
            build(study, rewritten(trial, **changes))


def test_each_perturbation_is_applied_from_the_record(study):
    trial, = study.cohort("search", [None])
    nominal = build(study, trial)
    base = study.compile_scene((), {})

    def perturbed(name, values, scene=base):
        return build(study, _derive(trial, "base", scene, name, values))

    cup = lambda run: run.scene.node("cup").parameters
    stance = perturbed("stance", {"stance.offset_m": 0.04})
    assert stance.start == pytest.approx((nominal.start[0] + 0.04, nominal.start[1]))
    assert cup(perturbed("friction", {"friction.scale": 0.7}))["friction"] == pytest.approx(0.42)
    assert cup(perturbed("load", {"load.scale": 1.3}))["mass_kg"] == pytest.approx(0.39)
    moved = {"cup.rest_x_m": 0.01}
    run = perturbed("geometry", moved, study.compile_scene((), moved))
    assert cup(run)["rest_x"] == 0.01
    assert "assumption:perturbed_cup.rest_x_m=0.01" in run.declared
    for name, values in (("stance", {"stance.offset": 0.04}), ("load", {"friction.scale": 0.7}),
                         ("nominal", {"load.scale": 1.3})):
        with pytest.raises(ValueError, match="cannot apply"):
            perturbed(name, values)


def test_a_stance_record_must_start_where_the_actor_was_moved_to(real, tmp_path, monkeypatch):
    """The nominal motion is within the verifier's 5 cm of the entry, so only replay binds it."""
    _, trial, outcome = real
    motions = {a["strategy"]: a["trajectory"] for a in outcome["attempts"]}
    making = simulated.Study(STUDY, tmp_path, **SETTINGS)
    making.cohort("search", [None])
    moved = _derive(trial, "base", making.compile_scene((), {}), "stance", {"stance.offset_m": 0.04})
    monkeypatch.setattr(simulated, "_plan", lambda run, stance, hand: motions[f"{stance}/{hand}"]
                        | {"trial_key": run.trial.trial_key})
    making.evaluate([moved])  # a record of the unmoved motion, saved as the moved trial's
    checking = simulated.Study(STUDY, tmp_path, planning=False, **SETTINGS)
    checking.cohort("search", [None])
    with pytest.raises(ValueError, match="does not start where the trial does"):
        checking.evaluate([moved])


def test_a_perturbation_of_a_fact_nobody_supplied_is_refused(tmp_path):
    study = simulated.Study(STUDY, tmp_path, profile="female:42", facts={"cup.mass_kg": 0.3})
    trial, = study.cohort("search", [None])
    base = study.compile_scene((), {})
    build(study, _derive(trial, "base", base, "load", {"load.scale": 1.3}))
    with pytest.raises(ValueError, match="cup.friction was not supplied"):
        build(study, _derive(trial, "base", base, "friction", {"friction.scale": 0.7}))


def test_an_unmodelled_policy_gets_no_certificate(tmp_path, monkeypatch):
    monkeypatch.setattr(simulated, "_plan", forbidden)
    spec = json.loads(STUDY.read_text())
    spec["policies"] = [{**spec["policies"][0], "device": "registry://devices/powered-chair"}]
    study = simulated.Study(Experiment.model_validate_json(json.dumps(spec)), tmp_path, **SETTINGS)
    outcome, = study.evaluate(study.cohort("search", ["test:short"]))
    assert outcome.status == "unknown" and outcome.certificate is None
    assert "mobility_device_not_implemented" in outcome.reasons


def test_a_recommendation_is_ruled_out_before_planning_when_nothing_fails_at_base(
        tmp_path, monkeypatch, capsys):
    def interrupted(*args):
        raise RuntimeError("planning started")

    monkeypatch.setattr(simulated, "_plan", interrupted)
    study = simulated.Study(STUDY, tmp_path, **SETTINGS)
    with pytest.raises(RuntimeError, match="planning started"):
        study.run({"search": [None], "holdout": ["test:short"]})
    said = capsys.readouterr().err
    assert "0 of 1 search trials, 1 of 1 held-out trials" in said
    assert "no search body is proven to fail on the base design" in said
    assert "no held-out body is proven" not in said


def attempt(number, **statuses):
    """A constructed attempt whose checks have these statuses."""
    listed = [{"schema": "human-sim.check.v1", "predicate": name.replace("__", ":"),
               "scope": SIMULATED_SCOPE, "interval": [0, 1], "measured": None, "threshold": None,
               "units": "boolean", "margin": None, "involved_ids": ["actor"],
               "evidence": "a" * 64, "status": status, "reason": "made_up"}
              for name, status in statuses.items()]
    return {"id": f"attempt-{number}", "strategy": f"step/{number}", "status": "unknown",
            "reasons": [], "trajectory": None, "checks": listed}


CLEAN = dict(collision="pass", step__take="pass", goals="pass")


@pytest.mark.parametrize("statuses,status", [
    ([{**CLEAN, "visibility": "unknown"}], "pass"),
    ([{**CLEAN, "visibility": "fail"}], "pass"),
    ([{**CLEAN, "grasp_force": "unknown"}], "unknown"),
    ([{**CLEAN, "collision": "fail"}], "unknown"),  # a motion found wanting is not a proof
    ([{**CLEAN, "goals": "unknown"}], "unknown"),
    ([{"collision": "pass"}], "unknown"),  # nothing shows the goals
    ([], "unknown"),
    ([{**CLEAN, "collision": "fail"}, CLEAN], "pass"),
])
def test_only_a_clean_motion_passes_and_nothing_found_never_fails(study, statuses, status):
    trial, = study.cohort("search", [None])
    outcome = build(study, trial).decide(
        [attempt(i, **s) for i, s in enumerate(statuses)])
    assert outcome["status"] == status and outcome["certificate"] is None
    assert SAID <= set(outcome["reasons"])
    assert "visibility" not in checks(outcome["checks"])


def test_a_motion_that_does_nothing_is_unknown(study, tmp_path, monkeypatch):
    monkeypatch.setattr(simulated, "_plan", lambda run, stance, hand: standing(run))
    monkeypatch.setattr(study, "output", tmp_path)
    outcome, = study.evaluate(study.cohort("search", [None]))
    assert outcome.status == "unknown" and "no_motion_passed_every_check" in outcome.reasons


def test_a_failure_cites_a_certificate_and_plans_nothing(study, tmp_path, monkeypatch):
    monkeypatch.setattr(simulated, "_plan", forbidden)
    monkeypatch.setattr(study, "output", tmp_path)
    trial, = study.cohort("search", ["test:short"])
    outcome, = study.evaluate([trial])
    assert outcome.status == "fail" and outcome.attempts == () and outcome.witness is None
    check, = outcome.checks
    assert check.predicate == "outer_reach" and check.status == "fail"
    assert check.measured > check.threshold == pytest.approx(short().arm_reach)
    assert outcome.certificate == check.evidence and SAID <= set(outcome.reasons)
    assert study.evaluate([trial])[0] == outcome  # the saved one is derived again


def scene(**values):
    return simulated._compiled(
        simulated.Experiment.model_validate_json(STUDY.read_text()).model_dump_json(by_alias=True),
        (), tuple((n.replace("__", "."), v) for n, v in values.items()), ())[0]


def test_the_certificate_holds_only_where_the_shelf_is_out_of_reach():
    assert exclusion(scene(), "cup", reduced.SYNTHETIC)["excluded"] is False
    assert exclusion(scene(), "cup", short())["excluded"] is True
    assert exclusion(scene(shelf__top_y=1.45), "cup", short())["excluded"] is False
    assert exclusion(scene(), "handle", short()) is None  # not something resting on a shelf
    # a body that could reach from behind the wall in ways the bound cannot rule out
    assert exclusion(scene(), "cup", short(shoulder=(0.3, 0.38, 0.0))) is None


@pytest.mark.parametrize("body", [reduced.SYNTHETIC, short()], ids=["authored", "short"])
def test_no_sampled_posture_clear_of_the_scene_beats_the_bound(body):
    """Legs, torso and the top of the upper arm against every static part, as the verifier's
    collision sweep would. Without the torso, legs behind the wall would do better."""
    cs = scene()
    bound = exclusion(cs, "cup", body)["measured"]
    parts = [c.shape for c in colliders(cs) if c.node != "cup"]
    centre = np.array((0.0, 1.70, 0.2))
    rng, clear, nearest = np.random.default_rng(3), 0, 9.0
    for _ in range(6000):
        pose = {"x": rng.uniform(-1.2, 1.2), "z": rng.uniform(-0.6, 1.3),
                "yaw": rng.uniform(-pi, pi), **dict.fromkeys(reduced.JOINT_NAMES, 0.0),
                "lean": rng.uniform(0, 0.8)}
        chain = verifier._chain(body, pose)
        shoulders = [chain[f"{side}_flex"][1] for side in "rl"]
        away = min(np.linalg.norm([max(np.hypot(*(s - centre)[[0, 2]]), 0),
                                   max(1.649 - s[1], s[1] - 1.751, 0)]) for s in shoulders)
        if away > bound + 0.15 or away > nearest + 0.05:
            continue  # cannot come near the bound: skip the slow collision test
        ends = [(chain[frame], a, b, radius) for name, frame, a, b, radius in body.capsules
                if name.endswith(("_leg", "torso"))]
        solid = [g.capsule(p + r @ np.array(a), p + r @ np.array(b), radius)
                 for (r, p), a, b, radius in ends]
        upper = next(c for c in body.capsules if c[0] in ("r_upper", "r_socket"))
        for shoulder in shoulders:  # every upper arm covers this much around its joint
            own = [*solid, g.sphere(shoulder, upper[4] + upper[2][1])]
            reached = np.linalg.norm([np.hypot(*(shoulder - centre)[[0, 2]]),
                                      max(1.649 - shoulder[1], shoulder[1] - 1.751, 0)])
            if reached < nearest + 0.05 and all(
                    g.distance(one, part) > 0 for one in own for part in parts
                    if (one.aabb()[0] <= part.aabb()[1]).all()
                    and (part.aabb()[0] <= one.aabb()[1]).all()):
                clear, nearest = clear + 1, min(nearest, reached)
                assert reached >= bound
    assert clear > 20 and nearest < bound + 0.25  # the sampling did come close


def test_no_grip_the_verifier_accepts_reaches_farther_than_the_bound_allows(monkeypatch, study):
    """Random hand frames around the cup, judged by the verifier's own grip rule."""
    body, cs, task = reduced.SYNTHETIC, study.base, study._scene(())[1]
    run = verifier._Run(body.human(), cs, task, standing(build(
        study, study.cohort("search", [None])[0])), body)
    cup = np.array((0.0, 1.70, 0.2))
    past = body.grip + 0.012 - verifier.MIN_PAD_OVERLAP_M
    off = np.sqrt(0.036 ** 2 - (0.0345 * 0.981) ** 2)
    rng, held, farthest = np.random.default_rng(5), 0, 0.0
    for _ in range(4000):
        roll, pitch = rng.uniform(-0.09, 0.09), rng.uniform(-0.17, 0.17)
        x = np.array((cos(roll), sin(roll), 0.0))
        y = np.array((0.0, sin(pitch), cos(pitch)))  # fingers point to -y, toward -z
        y = y - x * (x @ y)
        y /= np.linalg.norm(y)
        rotation = np.column_stack((x, y, np.cross(x, y)))
        grip = cup + rng.uniform((-0.003, -0.05, -0.04), (0.003, 0.05, 0.03))
        wrist = grip + rotation @ (0, body.grip, 0)
        monkeypatch.setattr(verifier, "_chain", lambda *a: {"r_wdev": (rotation, wrist)})
        pose = {"r_grip": rng.uniform(0.069, 0.0715)}
        if run.holds(pose, {j: 0.0 for j in run.scene_joints}, "cup", "r")[0] is True:
            held += 1
            on_axis = cup + (0, np.clip(wrist[1] - cup[1], -0.051, 0.051), 0)
            farthest = max(farthest, np.linalg.norm(wrist - on_axis))
    assert held > 50 and farthest <= past + off
    assert farthest > body.grip  # the grip point alone would not have bounded it


@pytest.fixture(scope="module")
def saved(tmp_path_factory, real):
    """A whole study: base replays the planned motion, every other design stands still."""
    _, _, outcome = real
    motions = {a["strategy"]: a["trajectory"] for a in outcome["attempts"]}
    base = real[1].asset_hashes.scene

    def replayed(run, stance, hand):
        if run.scene.digest == base:
            return motions[f"{stance}/{hand}"] | {"trial_key": run.trial.trial_key}
        return standing(run)

    out = tmp_path_factory.mktemp("saved")
    patch = pytest.MonkeyPatch()
    patch.setattr(simulated, "_sized", BODIES.__getitem__)
    patch.setattr(simulated, "_specs",
                  lambda spec, name: [None] if name == "search" else ["test:twin"])
    patch.setattr(simulated, "_plan", replayed)
    patch.setattr(page, "JOBS", 1)
    result = simulated.recommend(STUDY, out, **SETTINGS)
    patch.setattr(simulated, "_plan", forbidden)
    yield out, result
    patch.undo()


def test_a_study_with_unknown_designs_recommends_nothing_and_checks(saved):
    out, result = saved
    verdict = result["optimize"]["simulated"]
    assert result["label"] == SIMULATED_LABEL and verdict["recommended"] is None
    assert result["optimize"]["recommended"] is None and result["optimize"]["best_candidate"] is None
    assert any("no candidate" in r for r in verdict["reasons"])
    assert "assumption:cup.mass_kg=0.3" in verdict["assumptions"]
    assert {"cost", "visibility", "constraint:missing_facts"} <= set(result["not_assessed"])
    assert result["shown"]["base"] == {
        "design": "base", "pass": 1, "fail": 0, "unknown": 0, "error": 0,
        "pass_not_at_base": 0, "pass_at_base_not_here": 0}
    lowered = result["shown"]["shelf.top_y=-0.1"]
    assert lowered["design"] == "lower-10" and lowered["pass_at_base_not_here"] == 1
    gain = result["largest_conservative_gain"]
    assert gain["fraction"] == 0 and gain["search"]["of"] == gain["holdout"]["of"] == 1
    for reasons in (result["optimize"]["reasons"], verdict["reasons"]):
        assert {f"no {who} body is proven to fail on the base design, so no design can show a "
                "proven gain" for who in ("search", "held-out")} <= set(reasons)
    assert [b["group"] for b in result["bodies"]] == ["1.60_to_1.75m"] * 2
    assert simulated.check(STUDY, out) == result


def test_the_label_and_assumptions_reach_the_page_and_the_table(saved):
    out, result = saved
    bundle = runs.load(out)
    assert bundle.run.verified and SIMULATED_LABEL in bundle.run.fixture_label
    assert "assumption:cup.mass_kg=0.3" in bundle.run.notes
    assert any("visibility" in n for n in bundle.run.notes)
    assert any("verified_task_mass" in n and "simulated passes, not verified ones" in n
               and "not tested on real people" in n for n in bundle.run.notes)
    assert any(all(item in n for item in simulated.NOT_REVERIFIED) for n in bundle.run.notes)
    assert all(c.recommendation.startswith(SIMULATED_LABEL) for c in bundle.comparisons)
    assert bundle.search == result["optimize"]
    passed, = [t for t in bundle.trials if t.status == "pass"]
    witness, = passed.attempts
    assert witness.status == "pass" and len(witness.frames) <= page.FRAMES_PER_MOTION
    assert witness.frames[-1].transforms.keys() >= {"door", "cup"}
    assert SIMULATED_LABEL in witness.reason and "visibility" in witness.reason
    assert not [c for c in (*passed.checks, *witness.checks) if c.predicate == "visibility"]
    table = export.checks_csv(bundle).splitlines()[1:]
    assert table and all(SIMULATED_LABEL in row for row in table)
    if (export.STUDIO / "dist" / "studio.js").exists():
        assert SIMULATED_LABEL in export.report_html(bundle)


def test_the_limits_travel_with_the_recommendation(saved, capsys):
    out, result = saved
    verdict = result["optimize"]["simulated"]
    bundle = runs.load(out)
    for comparison in bundle.comparisons:
        assert "constraint:missing facts" in comparison.recommendation
        assert "assumptions are listed in the run notes" in comparison.recommendation
    rows = list(csv.DictReader(io.StringIO(export.checks_csv(bundle))))
    for row in rows:
        said = row["not_assessed_and_assumptions"]
        assert all(item in said for item in (*verdict["not_assessed"], *verdict["assumptions"]))

    capsys.readouterr()
    main(["recommend", str(STUDY), "--check", str(out)])
    printed = json.loads(capsys.readouterr().out)
    assert printed["assumptions"] == verdict["assumptions"]
    assert printed["not_assessed"] == verdict["not_assessed"]
    assert printed["not_reverified"] == [
        "that the motions came from the planner", "that the planner used this seed",
        "that a found motion was not replaced by a worse one"]


def test_a_recommended_design_still_shows_the_verdicts_reasons():
    said = page._recommendations({
        "optimize": {
            "simulated": {"recommended": "a", "reasons": ["only part was searched"],
                          "not_assessed": ["visibility"]},
            "candidates": [{"id": "a", "edits": [["shelf.top_y", -0.1]],
                            "comparison": {"change": {"lower": 0.1, "upper": 0.2}}}]},
        "shown": {"base": {"design": "base"}, "a": {"design": "lower"}}})
    assert said[0]["recommendation"].startswith(
        f"{SIMULATED_LABEL}: the simulation recommends lower. Noted: only part was searched.")


@pytest.mark.parametrize("declared", [["lower-10-forward-10"], ["lower-10-forward-10", "base"]],
                         ids=["base not declared", "base declared last"])
def test_grid_designs_the_experiment_did_not_name_reach_the_page(tmp_path, monkeypatch, declared):
    monkeypatch.setattr(simulated, "_specs", lambda spec, name: [None] if name == "search" else [])
    monkeypatch.setattr(simulated, "_plan", lambda run, stance, hand: standing(run))
    monkeypatch.setattr(page, "JOBS", 1)
    spec = json.loads(STUDY.read_text())
    designs = {d["id"]: d for d in spec["designs"]}
    spec["designs"] = [designs[name] for name in declared]
    simulated.recommend(Experiment.model_validate_json(json.dumps(spec)), tmp_path, **SETTINGS)
    bundle = runs.load(tmp_path)
    assert [d.id for d in bundle.designs][0] == "base"
    assert {d.id for d in bundle.designs} == {
        "base", "lower-10-forward-10", "shelf.top_y=-0.1", "cup.rest_z=+0.1"}
    assert {t.design for t in bundle.trials} == {d.id for d in bundle.designs}


def test_without_the_weights_it_is_shown_as_not_verified(saved, monkeypatch):
    out, _ = saved
    monkeypatch.setattr(page, "_missing_weights", lambda result: True)
    bundle = runs.load(out)
    assert not bundle.run.verified and SIMULATED_LABEL in bundle.run.fixture_label
    assert any("Not verified" in n for n in bundle.run.notes)


def test_an_edited_result_is_refused(saved, tmp_path):
    out, result = saved
    forged = copy.deepcopy(result)
    forged["optimize"]["simulated"]["recommended"] = "shelf.top_y=-0.1"
    path = out / "result.json"
    original = path.read_text()
    try:
        path.write_text(json.dumps(forged))
        for read in (lambda: simulated.check(STUDY, out), lambda: runs.load(out)):
            with pytest.raises(ValueError, match="does not reproduce"):
                read()
    finally:
        path.write_text(original)
