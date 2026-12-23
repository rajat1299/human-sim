"""Cross-team checks through the `hs` entry function (cli.main:main) and the recorded bundles.

PROXY LEVEL ONLY. Codex's engine here is translating spheres, a planar two-link arm and an
experiment ledger with no solver. A pass in this file does not satisfy any criterion in
test_acceptance.py, which needs the connected scene, task, body and physics systems.
"""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.motion import plan
from engine.motion.examples import scenarios
from engine.verify import verify
from runtime.execution import save, serialize

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/human-sim"


def cli(tmp_path, *args, ok=True, block=()):
    """Run `hs` in its own process. `block` makes those modules unimportable there."""
    code = ("import sys; sys.modules.update(dict.fromkeys(%r)); from cli.main import main; "
            "sys.exit(main())" % list(block))
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "HS_HOME": str(tmp_path / "home")}
    done = subprocess.run([sys.executable, "-c", code, *map(str, args)], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=600)
    if not ok:
        assert done.returncode != 0, done.stdout
        return done.stderr
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def bundle(path):
    key = json.loads((path / "manifest.json").read_text())["result"]
    return json.loads((path / "blobs" / key).read_text())


@pytest.mark.parametrize("name, status", [
    ("fixed", "fail"), ("step", "pass"), ("blocked", "unknown"), ("workstation", "pass"),
    ("door", "unknown"), ("chair", "unknown"), ("deadlock", "unknown"), ("aisle", "pass"),
    ("yield", "pass")])
def test_scenario_status_survives_independent_verification(tmp_path, name, status):
    assert cli(tmp_path, "scenario", name, "--output", "run")["status"] == status
    report = cli(tmp_path, "verify", "run", "--independent")
    assert report["counts"] == {status: 1}
    assert report["verified_witnesses"] == (status == "pass")


@pytest.mark.parametrize("name, remove", [
    ("door", lambda t: t["doors"][0].update(omega_rad_s=0.0)),  # closed-door test
    ("chair", lambda t: t["actors"][0].pop("parts")),           # chair without footrest
])
def test_the_named_constraint_is_what_blocks(name, remove):
    """implementation.md 05: test a causal explanation by changing one constraint and rerunning."""
    trial = copy.deepcopy(scenarios()[name])
    assert plan(trial).get("trajectory") is None
    remove(trial)
    trajectory = plan(trial)["trajectory"]
    assert verify(trial, trajectory)["status"] == "pass"


def test_verifier_rejects_a_plan_made_without_an_obstacle():
    """Seeded planner defect: the planner is not told about the panel, the verifier is."""
    trial = scenarios()["blocked"]
    blind = {k: v for k, v in trial.items() if k != "boxes"}
    report = verify(trial, plan(blind)["trajectory"])
    assert report["status"] == "fail"
    assert "collision" in {v["reason"] for v in report["violations"]}


def test_diagnostic_run_reproduces_the_oracle(tmp_path):
    expected = json.loads((DOCS / "expected.json").read_text())
    cli(tmp_path, "run", DOCS / "kitchen.json", "--output", "run")
    cli(tmp_path, "verify", "run", "--independent")
    rows = {r["design"]: r["evidence"] for r in bundle(tmp_path / "run")["outcomes"]}
    assert rows.keys() == expected.keys()
    for design, want in expected.items():
        assert (rows[design]["reach"], rows[design]["sight"]) == (want["reach"], want["sight"])
        assert rows[design]["outer_margin_mm"] == pytest.approx(want["outer_margin_mm"], abs=0.01)


def test_recorded_runs_verify_and_replay_without_the_planner(tmp_path):
    cli(tmp_path, "scenario", "step", "--output", "run")
    assert cli(tmp_path, "verify", "run", block=["engine.motion"])["verified_witnesses"] == 1
    assert cli(tmp_path, "replay", "run", block=["engine.motion"])["outcomes"][0]["status"] == "pass"


def test_verify_rejects_a_forged_pass(tmp_path):
    """A blocked run relabelled as a pass, with every digest and record recomputed."""
    cli(tmp_path, "scenario", "blocked", "--output", "run")
    forged = bundle(tmp_path / "run")
    forged["outcomes"][0].update(status="pass", reason="pass")
    save(tmp_path / "forged", serialize(forged))
    assert "missing witness" in cli(tmp_path, "verify", "forged", ok=False)


def test_experiment_without_a_scene_is_unknown_never_pass(tmp_path):
    """The 1,000-identity ledger is assignments only. No solver runs for it."""
    cli(tmp_path, "run", DOCS / "experiment.json", "--output", "run")
    assert cli(tmp_path, "verify", "run")["counts"] == {"unknown": 6000}

    paired = cli(tmp_path, "compare", "run", "run", "--paired")["comparisons"]
    assert paired["base"]["delta_bounds"] == [0, 0]  # identical cached evidence: zero change
    for design in ("lower", "forward"):
        assert paired[design]["n"] == 2000
        assert paired[design]["transitions"]["unknown"]["unknown"] == 2000
        assert len(paired[design]["transitions"]) == 4
        assert paired[design]["delta_bounds"] == [-1, 1]

    chosen = cli(tmp_path, "optimize", "run", "--output", "designs")
    assert (chosen["status"], chosen["pareto_set"]) == ("unknown", [])
    assert cli(tmp_path, "export", "designs", "--review-only")["status"] == "unknown"


def test_studio_reports_that_it_is_unavailable_in_engine_only_build(tmp_path):
    cli(tmp_path, "scenario", "step", "--output", "run")
    error = cli(tmp_path, "studio", "run", ok=False, block=["reports"])
    assert "unavailable" in error and "Traceback" not in error
