"""PROXY CHECKS. Nothing here satisfies a criterion in test_acceptance.py.

Each `test_proxy_<id>` prepares the strict entry `test_acceptance[<id>]`. It runs on constructed
fixtures: translating spheres, a planar two-link arm and hand-written cohorts. There are no
compiled scenes, bodies, gait, grasps, forces or measured data here, so a pass says only that
this stand-in engine handles the case. The strict entry keeps failing until its own body runs
on real compiled scenes and bodies; move the body over then and replace the stand-ins.

Every check carries a control: the same case with the constraint removed or falsified, which
must come out differently.
"""
import copy
import csv
import io
import json
import subprocess
import sys
from math import cos, dist, pi, radians, sin, sqrt
from pathlib import Path

import numpy as np
import pytest
from test_acceptance import CRITERIA  # the strict ledger these checks point at

from contracts.inputs import Experiment
from contracts.provenance import canonical_digest, make_trial
from contracts.records import Check, Outcome, outcome_reference
from design import Compiled, CostModel, DesignSpace, Variable, optimize
from engine.motion import plan
from engine.motion.diagnostic import evaluate_fixture
from engine.motion.examples import scenarios
from engine.physics import capacity
from engine.verify import verify
from engine.verify.fixture import verify_fixture
from reports.export import checks_csv
from reports.runs import load
from runtime.execution import evaluate, fixed_exclusion, save, scenario, serialize, verify_run
from runtime.store import digest
from studies.analysis import Ledger, Result, Study, Trial, TrialKey, compare, summarize

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/human-sim"


def solve(trial):
    """Plan, then check the witness again. The planner's own word is not taken for a pass."""
    result = plan(trial)
    assert result["status"] != "error", result
    if result["status"] == "pass":
        report = verify(trial, result["trajectory"])
        assert report["status"] == "pass", report
    else:
        assert result["trajectory"] is None
    return result


def colliding_pairs(result):
    return [v["pair"] for attempt in result["attempts"]
            for v in attempt["check"]["violations"] if v["reason"] == "collision"]


def without(trial, *keys):
    return {k: v for k, v in copy.deepcopy(trial).items() if k not in keys}


# --- stance, approach, moving geometry -------------------------------------------------

def test_proxy_step_resolves_fixed_stance_failure():
    """Spheres: `goal_radius_m` stands in for arm reach, a translating root for a step."""
    free = scenarios()["step"]
    fixed = copy.deepcopy(free)
    fixed["actors"][0]["fixed"] = True
    failed, stepped = solve(fixed), solve(free)
    assert (failed["status"], failed["reason"]) == ("fail", "fixed_root_outside_goal")
    assert stepped["status"] == "pass"
    # the step is what resolves it: the same witness is illegal for the fixed stance
    report = verify(fixed, stepped["trajectory"])
    assert "fixed_root" in {v["reason"] for v in report["violations"]}
    # control: a longer reach needs no step, so a fixed stance alone is not a failure
    long_arm = copy.deepcopy(fixed)
    long_arm["actors"][0]["goal_radius_m"] = 0.85
    assert solve(long_arm)["status"] == "pass"


def test_proxy_valid_pose_blocked_approach():
    blocked = scenarios()["blocked"]
    final = copy.deepcopy(blocked)
    final["actors"][0]["start"] = final["actors"][0]["goal"]
    assert solve(final)["status"] == "pass"  # the final pose alone is valid
    result = solve(blocked)
    assert result["status"] == "unknown"  # not "fail": other routes were never searched
    assert ["worker", "panel"] in colliding_pairs(result)
    assert solve(without(blocked, "boxes"))["status"] == "pass"


def test_proxy_moving_door_conflict():
    moving = scenarios()["door"]
    closed = copy.deepcopy(moving)
    closed["doors"][0]["omega_rad_s"] = 0.0
    tested_closed = solve(closed)
    assert tested_closed["status"] == "pass"
    result = solve(moving)
    assert result["status"] == "unknown"
    assert ["worker", "door"] in colliding_pairs(result)
    assert verify(moving, tested_closed["trajectory"])["status"] == "fail"


OFF_CENTRE = (0.85 * cos(radians(20)), 0.8, 0.85 * sin(radians(20)))  # not where a midpoint sample looks


def swinging_door(initial_rad, omega_rad_s, obstacle_at=OFF_CENTRE):
    """A standing sphere and a door that turns a quarter circle in the one-second deadline."""
    return dict(id="swing", deadline_s=1.0,
                actors=[dict(id="worker", start=list(obstacle_at), goal=list(obstacle_at),
                             radius_m=0.1, speed_m_s=1.0)],
                doors=[dict(id="door", pivot_m=[0.0, 0.0, 0.0], width_m=1.0, height_m=2.0,
                            thickness_m=0.04, initial_rad=initial_rad, omega_rad_s=omega_rad_s)])


@pytest.mark.parametrize("quarter_turns", [1, 9])  # nine quarter turns in 1 s: a fast panel
def test_proxy_mid_swing_collision(quarter_turns):
    swing = swinging_door(0.0, quarter_turns * pi / 2)
    # both endpoints are clear
    assert solve(swinging_door(0.0, 0.0))["status"] == "pass"
    assert solve(swinging_door(pi / 2, 0.0))["status"] == "pass"
    result = solve(swing)
    assert result["status"] == "unknown"
    hit = result["attempts"][0]["check"]
    assert ["worker", "door"] in [v["pair"] for v in hit["violations"]]
    assert 0 < hit["violations"][0]["t"] < 1  # found between the endpoints
    # control: the same swing passes something standing beyond the panel
    assert solve(swinging_door(0.0, quarter_turns * pi / 2, (1.2, 0.8, 1.2)))["status"] == "pass"


def test_proxy_chair_blocked_footrests():
    """A sphere chair with one footrest sphere. No steering, wheels or envelope."""
    blocked = scenarios()["chair"]
    result = solve(blocked)
    assert result["status"] == "unknown"
    pairs = colliding_pairs(result)
    assert pairs and all(pair == ["chair/footrest", "curb"] for pair in pairs)  # the body clears
    no_footrest = copy.deepcopy(blocked)
    del no_footrest["actors"][0]["parts"]
    footless = solve(no_footrest)
    assert footless["status"] == "pass"
    assert verify(blocked, footless["trajectory"])["status"] == "fail"
    assert solve(without(blocked, "boxes"))["status"] == "pass"


# --- two people ------------------------------------------------------------------------

def narrow_aisle(bay):
    """Walls 0.5 m apart for 0.38 m wide people. `bay` opens a pocket in the far wall."""
    def wall(name, x0, x1, z0, z1):
        return dict(id=name, min=[x0, 0.0, z0], max=[x1, 2.0, z1])

    def person(name, x0, x1):
        return dict(id=name, start=[x0, 0.8, 0.0], goal=[x1, 0.8, 0.0], radius_m=0.19, speed_m_s=1.0)

    far = ([wall("far-left", -2, -0.25, 0.25, 0.3), wall("far-right", 0.25, 2, 0.25, 0.3)] if bay
           else [wall("far", -2, 2, 0.25, 0.3)])
    return dict(id="narrow-aisle", deadline_s=8.0, boxes=[wall("near", -2, 2, -0.3, -0.25), *far],
                actors=[person("east", -1.5, 1.5), person("west", 1.5, -1.5)])


@pytest.mark.parametrize("yielder", [0, 1])  # either person can be the one who steps aside
def test_proxy_two_people_narrow_aisle(yielder):
    pocket = [[0.0, 0.8, 0.0], [0.0, 0.8, 1.2], [0.0, 0.8, 0.0]]
    deadlock, passing = narrow_aisle(False), narrow_aisle(True)
    for trial in (deadlock, passing):
        trial["actors"][yielder]["routes"] = [pocket]
    stuck = solve(deadlock)
    assert stuck["status"] == "unknown"  # none of the offered waits or routes gets both across
    assert ["east", "west"] in colliding_pairs(stuck)
    negotiated = solve(passing)
    assert negotiated["status"] == "pass"
    routes = negotiated["strategy"]
    assert routes[yielder].startswith("route-1/") and routes[1 - yielder].startswith("route-0/")
    assert routes[1 - yielder] != "route-0/wait-0"  # the one who keeps to the aisle has to wait
    # control: each person alone gets through without the bay, so the other person is the block
    for one in deadlock["actors"]:
        assert solve({**deadlock, "actors": [one]})["status"] == "pass"


# --- forward construction and certificates ---------------------------------------------

def forward(start, legs):
    """Integrate (velocity, duration) legs into a trajectory, independently of the planner."""
    point, t, samples = list(start), 0.0, []
    for velocity, duration in legs:
        samples.append(dict(t=t, roots={"a": dict(translation=list(point), rotation=[0, 0, 0, 1])},
                            controls={"a": list(velocity)}))
        point = [p + v * duration for p, v in zip(point, velocity)]
        t += duration
    samples.append(dict(t=t, roots={"a": dict(translation=list(point), rotation=[0, 0, 0, 1])},
                        controls={"a": [0.0, 0.0, 0.0]}))
    return point, samples


@pytest.mark.parametrize("seed", range(8))
def test_proxy_recover_known_trajectories(seed):
    """The waypoint is offered to the planner: this recovers timing and pose, it does not search."""
    rng = np.random.default_rng(seed)
    def draw(low, high):
        return float(rng.uniform(low, high))  # the engine refuses numpy scalars

    x0, x1, speed = -draw(1, 1.5), draw(1, 1.5), draw(0.5, 1.5)
    start, via = [x0, 0.8, 0.0], [0.0, 0.8, (-1 if seed % 2 else 1) * draw(1.0, 1.5)]
    finish = [x1, 0.8, 0.0]
    legs = []
    for a, b in ((start, via), (via, finish)):
        duration = dist(a, b) / speed
        legs.append(([(q - p) / duration for p, q in zip(a, b)], duration))
    goal, samples = forward(start, legs)
    panel = dict(id="panel", min=[-0.05, 0.0, -0.3], max=[0.05, 2.0, 0.3])
    trial = dict(id="constructed", deadline_s=20.0, boxes=[panel],
                 actors=[dict(id="a", start=start, goal=goal, radius_m=0.19, speed_m_s=speed,
                              routes=[[via]])])
    truth = dict(schema="human-sim.trajectory.v1", trial_key="constructed", samples=samples)
    assert verify(trial, truth)["status"] == "pass"
    found = solve(trial)
    assert found["status"] == "pass"
    for mine, theirs in zip(samples, found["trajectory"]["samples"], strict=True):
        assert theirs["t"] == pytest.approx(mine["t"], abs=1e-9)
        assert theirs["roots"]["a"]["translation"] == pytest.approx(mine["roots"]["a"]["translation"], abs=1e-9)
    # controls: the obstacle is real, and a path that differs from its controls is refused
    direct = copy.deepcopy(trial)
    del direct["actors"][0]["routes"]
    assert solve(direct)["status"] == "unknown"
    forged = copy.deepcopy(truth)
    forged["samples"][1]["roots"]["a"]["translation"][0] += 0.01
    assert "replay_drift" in {v["reason"] for v in verify(trial, forged)["violations"]}
    further, slower = copy.deepcopy(trial), copy.deepcopy(trial)
    further["actors"][0]["goal"][0] += 0.1  # the same path now stops short
    slower["actors"][0]["speed_m_s"] = speed * 0.9
    assert {v["reason"] for v in verify(further, truth)["violations"]} == {"goal"}
    assert {v["reason"] for v in verify(slower, truth)["violations"]} == {"velocity_limit"}


def arm(targets, shoulder=(0.0, 1.4, 0.0), a=0.32, b=0.33, boxes=(), scale="m"):
    """A planar-arm fixture. `targets` are (design id, wrist y, wrist z)."""
    x, y0, z0 = shoulder[0], targets[0][1], targets[0][2]
    return dict(
        schema="human-sim.fixture.v1", units=scale, frame="x_right_y_up_z_toward_user",
        source="constructed",
        body=dict(id="body", right_shoulder=list(shoulder), eye_midpoint=[x - 0.16, shoulder[1] + 0.15, shoulder[2]],
                  upper_arm=a, forearm=b, capsule_radius=0.001),
        policy=dict(id="planar", wrist_tolerance=1e-6, elbow_flexion_deg=[0, 150], min_clearance=0,
                    stance="fixed"),
        fixed_boxes=list(boxes), shelf=dict(id="shelf", min=[-0.5, 5.0, 0.0], max=[0.5, 5.1, 0.1]),
        wrist=[x, y0, z0], mark=[x, y0, z0],
        variants=[dict(id=name, dy=y - y0, target_dz=z - z0) for name, y, z in targets])


@pytest.mark.parametrize("shoulder_deg, elbow_deg", [
    (s, e) for s in (-150, -90, -20, 45, 135) for e in (-140, -75, -5, 5, 60, 149)])
def test_proxy_recover_known_trajectories_arm(shoulder_deg, elbow_deg):
    """Forward kinematics builds a pose; inverse kinematics must return that elbow."""
    a, b, s, e = 0.32, 0.33, radians(shoulder_deg), radians(elbow_deg)
    elbow = [0.0, 1.4 + a * sin(s), a * cos(s)]
    wrist = [0.0, elbow[1] + b * sin(s + e), elbow[2] + b * cos(s + e)]
    row = evaluate_fixture(arm([("base", wrist[1], wrist[2])]))["base"]
    assert row["reach"] == "pass"
    assert any(branch["elbow_m"] == pytest.approx(elbow, abs=1e-6) for branch in row["branches"])
    assert row["witness"]["flexion_deg"] == pytest.approx(abs(elbow_deg), abs=1e-3)
    tighter = arm([("base", wrist[1], wrist[2])])  # control: the same pose past the elbow limit
    tighter["policy"]["elbow_flexion_deg"] = [0, abs(elbow_deg) - 1]
    assert evaluate_fixture(tighter)["base"]["reach"] == "unknown"


@pytest.mark.parametrize("distance, reason", [(0.66, "outside_outer_bound"), (0.19, "inside_inner_bound")])
def test_proxy_impossible_with_certificate(distance, reason):
    """Analytical bounds |a-b| <= distance <= a+b: beyond 0.65 m for arms of 0.45+0.2 m,
    inside 0.2 m for arms of 0.45+0.25 m."""
    raw = arm([("base", 1.4, -distance)], a=0.45, b=0.25 if distance < 0.3 else 0.2)
    rows = evaluate_fixture(raw)
    assert (rows["base"]["reach"], rows["base"]["reason"]) == ("fail", reason)
    assert verify_fixture(raw, rows)["status"] == "pass"
    # control: a target inside the annulus passes, and a claim
    # that it cannot is refused
    possible = arm([("base", 1.4, -0.4)], a=0.45, b=0.25)
    good = evaluate_fixture(possible)
    assert good["base"]["reach"] == "pass"
    forged = copy.deepcopy(good)
    forged["base"] = {**forged["base"], "reach": "fail", "reason": reason, "branches": []}
    del forged["base"]["witness"], forged["base"]["witness_elbow_mm"], forged["base"]["flexion_deg"]
    assert verify_fixture(possible, forged)["status"] == "fail"


def test_proxy_impossible_with_certificate_stance():
    result = scenario("fixed")
    row = result["outcomes"][0]
    certificate = row["evidence"]["certificate"]
    assert row["status"] == "fail" and certificate["margin_m"] == pytest.approx(0.65 - 0.8)
    assert verify_run(result)["counts"] == {"fail": 1}
    free = copy.deepcopy(result["input"])
    free["actors"][0]["fixed"] = False
    assert fixed_exclusion(free) is None and solve(free)["status"] == "pass"
    forged = copy.deepcopy(result)  # keep the certificate, drop the constraint it rests on
    forged["input"] = free
    forged["source"] = forged["outcomes"][0]["pair"] = digest(free)
    with pytest.raises(ValueError, match="invalid exclusion"):
        verify_run(serialize(forged))


# --- records: replay, reproduction, labels ---------------------------------------------

def hs(tmp_path, *args, block_planner=False):
    """Run `hs` in its own process, optionally with the motion planner unimportable."""
    code = ("import sys; %sfrom cli.main import main; sys.exit(main())"
            % ("sys.modules['engine.motion'] = None; " if block_planner else ""))
    return subprocess.run([sys.executable, "-c", code, *map(str, args)], cwd=tmp_path,
                          env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)},
                          capture_output=True, text=True, timeout=600)


def ok(tmp_path, *args, **options):
    done = hs(tmp_path, *args, **options)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_proxy_replay_without_solver(tmp_path):
    """`hs replay` returns the recorded bytes; the recomputation is `hs verify`."""
    ok(tmp_path, "scenario", "step", "--output", "run")
    assert ok(tmp_path, "verify", "run", block_planner=True)["verified_witnesses"] == 1
    replayed = ok(tmp_path, "replay", "run", block_planner=True)
    # control: the block is real, the planner cannot run in that process
    assert hs(tmp_path, "scenario", "step", "--output", "again", block_planner=True).returncode != 0
    # control: a wall added to the input leaves every stored path and report consistent with
    # each other, so only computing the motion again can show that it now collides
    forged = copy.deepcopy(replayed)
    forged["input"]["boxes"] = [dict(id="wall", min=[0.05, 0.0, -1.0], max=[0.1, 2.0, 1.0])]
    forged["source"] = forged["outcomes"][0]["pair"] = digest(forged["input"])
    save(tmp_path / "forged", serialize(forged))
    refused = hs(tmp_path, "verify", "forged", block_planner=True)
    assert refused.returncode != 0 and "attempt evidence mismatch" in refused.stderr, refused.stderr


@pytest.mark.parametrize("name, status, lift", [
    ("fixed", "fail", lambda t: t["actors"][0].update(fixed=False)),
    ("blocked", "unknown", lambda t: t.pop("boxes"))])
def test_proxy_reproduce_failure_and_unknown(tmp_path, name, status, lift):
    """Same machine and code only; cross-machine replay is a separate strict entry."""
    first = ok(tmp_path, "scenario", name, "--output", "one")
    second = ok(tmp_path, "scenario", name, "--output", "two")
    assert first == second and first["status"] == status
    stored = ok(tmp_path, "replay", "one")
    again = plan(stored["input"])
    assert again["attempts"] == stored["outcomes"][0]["evidence"]["attempts"]
    assert ok(tmp_path, "verify", "one")["counts"] == {status: 1}
    # control: lifting the constraint changes what is reproduced
    changed = copy.deepcopy(stored["input"])
    lift(changed)
    assert solve(changed)["status"] == "pass"


def test_proxy_validity_labels(tmp_path):
    for result in (scenario("step"), evaluate(json.loads((DOCS / "kitchen.json").read_text()))):
        assert result["validation"] == "unvalidated"
        assert all(row["outcome"]["validation"] is None for row in result["outcomes"])
        save(tmp_path / result["scope"], result)
        table = list(csv.DictReader(io.StringIO(checks_csv(load(tmp_path / result["scope"])))))
        assert table and {row["validity"] for row in table} == {"provisional"}
        # control: a claim of validation is refused
        with pytest.raises(ValueError):
            verify_run({**result, "validation": "validated"})
    # unsupported inputs say so instead of passing
    sideways = arm([("base", 1.4, -0.4)])
    sideways["wrist"] = [0.1, 1.4, -0.4]
    row = evaluate_fixture(sideways)["base"]
    assert (row["reach"], row["reason"]) == ("unknown", "unsupported_direction")
    step = scenarios()["step"]
    turned = plan(step)["trajectory"]
    turned["samples"][0]["roots"]["shoulder"]["rotation"] = [0, 1, 0, 0]
    assert verify(step, turned)["status"] == "error"
    assert verify(step, plan(step)["trajectory"])["status"] == "pass"
    assert capacity(10.0, None)["status"] == "unknown"
    assert capacity(10.0, 20.0)["status"] == "pass"


# --- paired designs --------------------------------------------------------------------

SEATED, STANDING = 1.1, 1.5
EXPERIMENT = Experiment.model_validate_json((DOCS / "experiment.json").read_text())
EXPERIMENT = EXPERIMENT.model_copy(update={"population": EXPERIMENT.population.model_copy(
    update={"identities": 3, "holdout_identities": 1})})


def arm_study(people):
    """One trial per (shoulder height, arm segment, posture) under each declared policy.
    The planar arm ignores the policy, so the rows of one body are identical."""
    bodies, trials = {}, []
    for i, (shoulder, segment, posture) in enumerate(people):
        for policy in EXPERIMENT.policies:
            key = TrialKey(participant=f"p{i}", task="reach", policy=policy.id, draw=0)
            bodies[key] = (shoulder, segment)
            trials.append(Trial(key=key, weight=1.0, cluster=f"p{i}", groups=(("posture", posture),)))
    return Study(scenario=EXPERIMENT.id, solver="planar-proxy", seed=EXPERIMENT.seed,
                 trials=tuple(trials)), bodies


def arm_status(body, target_y):
    """Reach from the planar engine, not from a table written here."""
    shoulder, segment = body
    raw = arm([("base", target_y, -0.3)], shoulder=(0.0, shoulder, 0.0), a=segment, b=segment)
    rows = evaluate_fixture(raw)
    assert verify_fixture(raw, rows)["status"] == "pass"
    return rows["base"]["reach"]


def arm_ledger(study, bodies, design, target_y):
    results = tuple(Result(key=t.key, status=arm_status(bodies[t.key], target_y),
                           evidence=f"{design}:{t.key.participant}:{t.key.policy}") for t in study.trials)
    return Ledger(study=study, design=design, revision=f"rev-{design}", results=results)


def test_proxy_paired_design_comparison():
    """Eight bodies, each counted under two policies that have no effect on the arm (16 rows).
    The expected table is worked out by hand from the reach annulus and the 150 degree elbow
    limit (a target too close to fold onto is unknown). "posture" is only a group label."""
    people = [(SEATED, 0.32, "seated")] * 3 + [(STANDING, 0.32, "standing")] * 2 + [
        (STANDING, 0.4, "standing"), (0.82, 0.6, "seated"), (1.85, 0.6, "standing")]
    study, bodies = arm_study(people)
    base = arm_ledger(study, bodies, "base", 1.85)
    low = arm_ledger(study, bodies, "low", 0.82)
    report = compare(base, low, replicates=200)
    table = {(a, b): cell["count"] for a, row in report["transitions"].items() for b, cell in row.items()}
    assert len(table) == 16
    assert {k: v for k, v in table.items() if v} == {
        ("fail", "pass"): 6, ("pass", "fail"): 4, ("pass", "pass"): 2,
        ("pass", "unknown"): 2, ("unknown", "pass"): 2}
    for ledger, p, f in ((base, 8 / 16, 6 / 16), (low, 10 / 16, 4 / 16)):
        assert summarize(ledger)["feasible_bounds"] == pytest.approx((p, 1 - f))
    # an unknown widens the change: it may have been, or become, either verdict
    assert (report["change"]["lower"], report["change"]["upper"]) == pytest.approx((0.0, 0.25))
    # pairing is by key, so reordering a ledger changes nothing
    shuffled = low.model_copy(update={"results": low.results[::-1]})
    assert compare(base, shuffled, replicates=200)["transitions"] == report["transitions"]
    # controls: no edit, no change; and a missing job is counted as an error, not dropped
    same = compare(base, base, replicates=200)
    assert same["change"]["lower"] == same["change"]["upper"] == 0
    dropped = low.model_copy(update={"results": low.results[1:]})
    lost = summarize(dropped)
    assert lost["assigned"] == 16 and lost["count"]["error"] == 1 and not lost["publishable"]


BASE_SCENE = canonical_digest("planar base scene")
TASK = canonical_digest("planar reach task")


def arm_trial(human, policy, posture):
    """The base design's trial record for one body under one policy."""
    return make_trial(
        input_digest=canonical_digest("planar proxy input"), scene=EXPERIMENT.scene,
        scene_revision=BASE_SCENE, base_scene_revision=BASE_SCENE, design="base", edits={}, task="reach",
        humans=[human], policy=policy, cohort="search", draw=0, weight=1.0, cluster=human,
        groups=[f"posture={posture}"], nuisance=None, uncertainty_draw={},
        seeds={"cohort": EXPERIMENT.seed}, fidelity="planar", solver_config={}, validation_scope="proxy",
        asset_hashes={"scene": BASE_SCENE, "task": TASK, "humans": {human: canonical_digest(human)}})


def compile_shelf(edits, geometry):
    """Stand-in compiler: no scene is built. The shelf height is the arm's target height."""
    values = {name: 1.85 + value if name == "shelf.top_y" else value for name, value in edits}
    revision = canonical_digest([values, geometry]) if values or geometry else BASE_SCENE
    return Compiled(scene_revision=revision, edits=values, tasks={"reach": TASK})


def arm_outcome(trial, status):
    check = dict(schema="human-sim.check.v1", predicate="reach", scope="proxy", interval=[0, 0], measured=None,
                 threshold=None, units="boolean", margin=None, involved_ids=[], evidence=None,
                 status="unknown", reason="planar_reach")
    made = Check.model_validate_json(json.dumps(check)).model_copy(update={"status": status})
    reasons = [] if status in ("pass", "fail") else ["planar_reach"]
    reference = outcome_reference(trial.trial_key, status, [made], [], reasons=reasons)
    check.update(evidence=reference, status=status)
    return Outcome.model_validate_json(json.dumps(dict(
        schema="human-sim.outcome.v1", trial=trial.model_dump(mode="json"), trial_key=trial.trial_key,
        status=status, attempts=[], witness=reference if status == "pass" else None,
        certificate=reference if status == "fail" else None,
        reasons=reasons, checks=[check],
        elapsed_s=None, resources={}, validation=None)))


def test_proxy_edit_harms_subgroup():
    """Net gain, but the one standing body (two identical rows) loses.

    design.search.optimize returns `recommended: None` for every input today, so that
    part of the strict entry is NOT shown here. What is shown: the harm is reported, and the
    group-loss limit alone removes the edit from the candidates for recommendation.
    """
    people = [(SEATED, 0.32, "seated")] * 3 + [(STANDING, 0.32, "standing")]
    bodies = {f"p{i}": (shoulder, segment) for i, (shoulder, segment, _) in enumerate(people)}
    trials = [arm_trial(f"p{i}", policy.id, posture)
              for i, (_, _, posture) in enumerate(people) for policy in EXPERIMENT.policies]
    population = EXPERIMENT.population.model_copy(update={"identities": 4})
    space = DesignSpace(base_revision=BASE_SCENE, variables=(
        Variable(name="shelf.top_y", element="shelf", values=(-1.03, 0.0), original=1.85),))
    cost = CostModel(currency="USD", budget=500.0, rates=(("shelf.top_y", 100.0, 0.0),))
    checks = lambda edits: dict.fromkeys(("valid_assembly", "preserve_storage", "fixed_structure"), "pass")
    nothing_qualifies = "no candidate has a positive conservative improvement with every constraint met"

    def evaluate_arms(wanted):
        return [arm_outcome(t, arm_status(bodies[t.humans[0]], t.edits.get("shelf.top_y", 1.85)))
                for t in wanted]

    def run(max_group_loss):
        experiment = EXPERIMENT.model_copy(update={
            "population": population,
            "search": EXPERIMENT.search.model_copy(update={"max_group_loss": max_group_loss})})
        return optimize(experiment, space, trials, evaluate_arms, compile_shelf,
                        check=checks, cost_model=cost, replicates=200)

    strict = run(0.0)
    edit = next(c for c in strict["candidates"] if c["edits"] == (("shelf.top_y", -1.03),))
    assert edit["comparison"]["change"]["lower"] == pytest.approx(0.5)  # net gain
    assert edit["comparison"]["groups"]["posture=standing"]["lower"] == -1
    assert edit["comparison"]["verdict"] == "regression"
    assert edit["objectives"]["worst_group_loss"] == 1
    assert nothing_qualifies in strict["reasons"] and strict["recommended"] is None
    # control: with the limit lifted the same edit does qualify
    assert nothing_qualifies not in run(1.0)["reasons"]


# --- invariance ------------------------------------------------------------------------

def mirrored(trial, axis):
    """Reflect a whole sphere scene in x (axis 0) or z (axis 2)."""
    out = copy.deepcopy(trial)

    def flip(v):
        v[axis] = -v[axis]

    for actor in out["actors"]:
        for vector in (actor["start"], actor["goal"], *(p for route in actor.get("routes", []) for p in route),
                       *(part["offset_m"] for part in actor.get("parts", []))):
            flip(vector)
    for box in out.get("boxes", []):
        low, high = box["min"][axis], box["max"][axis]
        box["min"][axis], box["max"][axis] = -high, -low
        if "velocity_m_s" in box:
            flip(box["velocity_m_s"])
    for door in out.get("doors", []):
        flip(door["pivot_m"])
        # the panel points along (cos, 0, sin) of its angle
        door["initial_rad"] = pi - door["initial_rad"] if axis == 0 else -door["initial_rad"]
        door["omega_rad_s"] = -door["omega_rad_s"]
    return out


@pytest.mark.parametrize("axis", [0, 2])
@pytest.mark.parametrize("name", sorted(scenarios()))
def test_proxy_mirrored_and_equivalent_units(name, axis):
    original = scenarios()[name]
    # scenario lists share some vectors, so copy through JSON before mirroring in place
    original = json.loads(json.dumps(original))
    a, b = solve(original), solve(mirrored(original, axis))
    assert (a["status"], a.get("reason"), a.get("strategy")) == (b["status"], b.get("reason"), b.get("strategy"))
    assert [x["check"]["status"] for x in a["attempts"]] == [x["check"]["status"] for x in b["attempts"]]
    if a["status"] == "pass":
        for p, q in zip(a["trajectory"]["samples"], b["trajectory"]["samples"], strict=True):
            for actor, root in p["roots"].items():
                expected = list(root["translation"])
                expected[axis] = -expected[axis]
                assert q["roots"][actor]["translation"] == pytest.approx(expected, abs=1e-9)


def test_proxy_mirrored_control():
    """Mirroring only part of a scene must change the answer."""
    original = json.loads(json.dumps(scenarios()["door"]))
    half = mirrored(original, 2)
    half["doors"] = original["doors"]
    assert solve(original)["status"] == "unknown" and solve(half)["status"] == "pass"


def mirrored_fixture(raw):
    out = copy.deepcopy(raw)
    for point in (out["body"]["right_shoulder"], out["body"]["eye_midpoint"], out["wrist"], out["mark"]):
        point[0] = -point[0]
    boxes = [*out["fixed_boxes"], out["shelf"], *(b for v in out["variants"] for b in v.get("extra_boxes", []))]
    for box in boxes:
        box["min"][0], box["max"][0] = -box["max"][0], -box["min"][0]
    return out


def in_metres(raw):
    out = copy.deepcopy(raw)
    out["units"] = "m"
    scale = lambda values: [v / 1000 for v in values]
    for key in ("right_shoulder", "eye_midpoint"):
        out["body"][key] = scale(out["body"][key])
    for key in ("upper_arm", "forearm", "capsule_radius"):
        out["body"][key] /= 1000
    for key in ("wrist_tolerance", "min_clearance"):
        out["policy"][key] /= 1000
    out["wrist"], out["mark"] = scale(out["wrist"]), scale(out["mark"])
    for box in [*out["fixed_boxes"], out["shelf"], *(b for v in out["variants"] for b in v.get("extra_boxes", []))]:
        box["min"], box["max"] = scale(box["min"]), scale(box["max"])
    for variant in out["variants"]:
        variant["dy"] /= 1000
        variant["target_dz"] /= 1000
    return out


@pytest.mark.parametrize("transform", [mirrored_fixture, in_metres])
def test_proxy_mirrored_and_equivalent_units_arm(transform):
    """The planar arm is the only part with a unit switch; sphere trials are SI only."""
    raw = json.loads((DOCS / "kitchen.json").read_text())
    other = transform(raw)
    a, b = evaluate_fixture(raw), evaluate_fixture(other)
    assert verify_fixture(other, b)["status"] == "pass"
    for design, row in a.items():
        assert (row["reach"], row["sight"]) == (b[design]["reach"], b[design]["sight"]), design
        assert row["outer_margin_mm"] == pytest.approx(b[design]["outer_margin_mm"], abs=0.01)
        if "flexion_deg" in row:
            assert row["flexion_deg"] == pytest.approx(b[design]["flexion_deg"], abs=1e-3)
    assert {row["sight"] for row in a.values()} == {"pass", "fail"}  # both verdicts are exercised
    # controls: relabelling the units without converting, or mirroring without the boxes
    wrong = copy.deepcopy(raw)
    if transform is in_metres:
        wrong["units"] = "m"
    else:
        wrong = mirrored_fixture(raw)
        for variant, original in zip(wrong["variants"], raw["variants"]):
            variant.update(copy.deepcopy(original))
    c = evaluate_fixture(wrong)
    assert any((a[d]["reach"], a[d]["sight"], a[d]["outer_margin_mm"])
               != (c[d]["reach"], c[d]["sight"], c[d]["outer_margin_mm"]) for d in a)


# --- the link to the strict ledger -----------------------------------------------------

PROXIED = {
    "step_resolves_fixed_stance_failure", "valid_pose_blocked_approach", "moving_door_conflict",
    "two_people_narrow_aisle", "paired_design_comparison", "replay_without_solver",
    "reproduce_failure_and_unknown", "validity_labels", "recover_known_trajectories",
    "impossible_with_certificate", "mid_swing_collision", "chair_blocked_footrests",
    "edit_harms_subgroup", "mirrored_and_equivalent_units",
}


def test_every_proxy_names_a_strict_entry():
    assert PROXIED <= CRITERIA.keys()
    prefix = "test_proxy_"
    for criterion in PROXIED:
        assert any(name.startswith(prefix + criterion) for name in globals()), criterion
