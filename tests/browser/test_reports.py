"""Python side of the studio: run adapters, exports, the local server and the api."""

import csv
import io
import json
import shutil
import subprocess
import sys
from math import cos, sin
from threading import Thread

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.client import Client
from api.main import create_app
from reports import export, runs
from reports.bundle import Bundle, DesignSearch
from reports.schema import studio_schema
from reports.serve import server, validate_experiment
from runtime.execution import evaluate, save, scenario, serialize, verify

from .invented import invented_bundle

DOCS = runs.DOCS
STUDIO = export.STUDIO
EXPECTED = json.loads((DOCS / "expected.json").read_text())
EXPERIMENT = json.loads((DOCS / "experiment.json").read_text())
built = pytest.mark.skipif(not (STUDIO / "dist" / "studio.js").exists(), reason="studio not built")


def checks(bundle, design):
    trial, = [t for t in bundle.trials if t.design == design]
    return trial, {c.predicate: c for c in trial.checks}


def test_diagnostic_matches_the_supplied_oracle_results():
    bundle = runs.diagnostic()
    assert bundle.run.source == "fixture" and "No person was measured" in bundle.run.fixture_label
    for design, row in EXPECTED.items():
        trial, found = checks(bundle, design)
        assert found["reach"].status == row["reach"]
        assert found["sight"].status == row["sight"]
        assert found["reach"].margin * 1000 == pytest.approx(row["outer_margin_mm"], abs=0.01)
        assert trial.validity == "provisional"
        if "flexion_deg" in row:
            measures = [{m.label: m.value for m in a.measures} for a in trial.attempts]
            assert any(m["elbow flexion"] == pytest.approx(row["flexion_deg"], abs=0.01) for m in measures)
        else:
            assert not trial.attempts


def altered_fixture(change):
    raw = json.loads((DOCS / "kitchen.json").read_text())
    change(raw)
    return runs.from_result(evaluate(raw))


def test_labels_come_from_the_variant_numbers():
    bundle = altered_fixture(lambda raw: raw["variants"][1].update(dy=-40))
    assert [d.label for d in bundle.designs][:2] == ["Base", "Shelf 40 mm lower"]


def test_rejected_elbow_positions_are_kept_with_what_blocks_them():
    wall = {"id": "wall", "min": [-10, 1200, 450], "max": [100, 1800, 650]}
    bundle = altered_fixture(lambda raw: raw["fixed_boxes"].append(wall))
    trial, found = checks(bundle, "lower")
    assert found["reach"].status == "unknown" and found["reach"].margin is None
    assert trial.status == "unknown" and trial.witness is None
    assert [a.status for a in trial.attempts] == ["fail", "fail"]
    assert all("wall" in a.checks[0].ids and a.checks[0].status == "fail" for a in trial.attempts)


def test_an_inner_bound_failure_does_not_carry_the_outer_margin():
    bundle = altered_fixture(lambda raw: raw["body"].update(upper_arm=900, forearm=100))
    _, found = checks(bundle, "base")
    assert found["reach"].status == "fail" and found["reach"].reason == "inside_inner_bound"
    assert found["reach"].margin is None and found["reach"].threshold is None


def test_goal_regions_are_the_size_that_was_verified():
    bundle = runs._checked(scenario("step"))
    goal, = [n for n in bundle.designs[0].scene if n.role == "goal"]
    assert goal.radius == 0.65 and not goal.marker


def test_passing_motion_keeps_its_stored_closest_approach():
    result = scenario("workstation")
    trial, = runs._checked(result).trials
    witness, = [a for a in trial.attempts if a.id == trial.witness]
    closest, = [c for c in witness.checks if c.predicate == "closest_approach"]
    assert closest.measured == result["outcomes"][0]["evidence"]["verification"]["closest"]["clearance_m"]


def test_unpaired_cohorts_keep_their_different_keys():
    small = {**EXPERIMENT, "population": {**EXPERIMENT["population"], "identities": 2,
                                          "pair_across_designs": False}}
    bundle = runs.from_result(evaluate(small))
    assert len({t.pair for t in bundle.trials}) == len(bundle.trials)
    assert all("Not comparable" in c.recommendation and not c.stats for c in bundle.comparisons)


def forged(tmp_path, result, change):
    """Edit a result, rebuild its records and digests, and check the engine's verifier
    still accepts it. What is left to stop it being shown as verified is the studio."""
    change(result["outcomes"])
    save(tmp_path / "forged", serialize(result))
    verify(tmp_path / "forged")
    return runs.load(tmp_path / "forged")


def kitchen():
    return evaluate(json.loads((DOCS / "kitchen.json").read_text()))


def invented_pose(rows):
    rows[0]["evidence"]["branches"] = [{
        "status": "pass", "reason": None, "elbow_m": [0, 1.7, 0.5], "wrist_m": [0, 1.9, 0.2],
        "flexion_deg": 12.0, "elevation_deg": 90.0, "clearance_m": 0.25,
        "nearest_pair": ["forearm", "shelf"], "clearance_margin_m": 0.25}]


def relabelled_unknown(rows):
    rows[0]["evidence"].update(reach="unknown", reason="Cleared by lab")
    rows[0].update(status="unknown", reason="Cleared by lab")


def dropped_attempts(rows):
    rows[0]["evidence"].update(attempts=[], trajectory=None, verification=None)
    rows[0].update(status="unknown", reason="no_verified_route")


@pytest.mark.parametrize("make, change", [
    (kitchen, invented_pose),
    (kitchen, relabelled_unknown),
    (lambda: scenario("workstation"), dropped_attempts),
], ids=["invented elbow pose", "failure relabelled unknown", "motion attempts removed"])
def test_what_the_engine_cannot_reproduce_is_not_called_verified(tmp_path, make, change):
    bundle = forged(tmp_path, make(), change)
    assert bundle.run.verified is False
    assert "The engine computed" not in (bundle.run.fixture_label or "")


def test_saved_run_is_verified_before_it_is_shown(tmp_path):
    result = evaluate(json.loads((DOCS / "kitchen.json").read_text()))
    save(tmp_path / "good", result)
    assert [t.status for t in runs.load(tmp_path / "good").trials] == ["fail", "pass", "pass", "fail"]
    result["outcomes"][0]["status"] = "pass"  # a relabeled result with a matching digest
    save(tmp_path / "forged", result)
    with pytest.raises(ValueError):
        runs.load(tmp_path / "forged")


@pytest.mark.parametrize("name", ["fixed", "step", "blocked", "door", "chair", "workstation",
                                  "deadlock", "aisle", "yield"])
def test_every_motion_scenario_can_be_shown(tmp_path, name):
    result = scenario(name)
    save(tmp_path / name, result)
    bundle = runs.load(tmp_path / name)
    assert bundle.run.verified
    trial, = bundle.trials
    assert trial.status == result["outcomes"][0]["status"]
    assert len(trial.attempts) == len(result["outcomes"][0]["evidence"]["attempts"])
    nodes = {n.id: n for n in bundle.designs[0].scene}
    given = result["input"]
    for attempt, stored in zip(trial.attempts, result["outcomes"][0]["evidence"]["attempts"]):
        samples = stored["trajectory"]["samples"]
        assert attempt.status == stored["check"]["status"]
        assert attempt.frames[-1].t == samples[-1]["t"]
        for frame in attempt.frames:
            def apply(ident, point):
                m = frame.transforms[ident]
                return [sum(m[4 * r + c] * p for c, p in enumerate((*point, 1))) for r in range(3)]

            # Integrate the stored controls, the way the verifier replays them.
            for actor in given["actors"]:
                at = list(actor["start"])
                for a, b in zip(samples, samples[1:]):
                    dt = max(0, min(frame.t, b["t"]) - a["t"])
                    at = [x + v * dt for x, v in zip(at, a["controls"][actor["id"]])]
                assert apply(actor["id"], actor["start"]) == pytest.approx(at, abs=1e-9)
                for part in actor.get("parts", []):
                    ident = f"{actor['id']}/{part['id']}"
                    assert apply(ident, nodes[ident].center) == pytest.approx(
                        [x + o for x, o in zip(at, part["offset_m"])], abs=1e-9)
            for box in given.get("boxes", []):
                if "velocity_m_s" in box:
                    assert apply(box["id"], box["min"]) == pytest.approx(
                        [x + v * frame.t for x, v in zip(box["min"], box["velocity_m_s"])])
            # Map each door corner back into the panel's own frame, as _door_bound does.
            for door in given.get("doors", []):
                angle = door["initial_rad"] + door["omega_rad_s"] * frame.t
                for vertex in nodes[door["id"]].vertices:
                    x, y, z = (a - b for a, b in zip(apply(door["id"], vertex), door["pivot_m"]))
                    u = x * cos(angle) + z * sin(angle)
                    v = z * cos(angle) - x * sin(angle)
                    assert min(abs(u), abs(u - door["width_m"])) < 1e-9
                    assert abs(v) == pytest.approx(door["thickness_m"] / 2)


def test_service_runs_are_read_back_through_the_api(tmp_path):
    app = create_app(root=tmp_path, tokens={"t": "p"})
    with TestClient(app, headers={"Authorization": "Bearer t"}) as http:
        small = {**EXPERIMENT, "population": {**EXPERIMENT["population"], "identities": 3}}
        client = Client(http)
        bundle = runs.from_service(client, small)
        stored = client.run(bundle.run.id)["result"]
        assert bundle.run.inputs_sha256["run result (canonical JSON)"] == stored
        assert bundle.run.verified
        assert len(bundle.trials) == 3 * 2 * 3
        assert {t.status for t in bundle.trials} == {"unknown"}
        assert not bundle.run.complete and "No solver ran" in bundle.run.notice
        bounds = [s.value for s in bundle.comparisons[0].stats if s.source == "runtime.execution.compare"]
        assert bounds == [-1, 1]  # all unknown: nothing about the change is established
        kitchen = json.loads((DOCS / "kitchen.json").read_text())
        shown = runs.from_service(client, kitchen)
        assert [t.status for t in shown.trials] == ["fail", "pass", "pass", "fail"]
        assert shown.run.inputs_sha256["run result (canonical JSON)"] == client.run(shown.run.id)["result"]

        huge = {**EXPERIMENT, "population": {**EXPERIMENT["population"], "identities": 16_000}}
        with pytest.raises(RuntimeError, match="more than the studio can show"):
            runs.from_service(client, huge)

        client.outcomes = lambda run, **filters: []  # an api that returns less than it stored
        with pytest.raises(RuntimeError, match="not what it stored"):
            runs.from_service(client, small)


def test_bundle_rejects_contradictions():
    data = invented_bundle().model_dump(mode="json", by_alias=True)

    def broken(change):
        copy = json.loads(json.dumps(data))
        change(copy)
        with pytest.raises(ValidationError):
            Bundle.model_validate_json(json.dumps(copy))

    broken(lambda d: d["trials"][0].update(design="nowhere"))
    broken(lambda d: d["trials"][0].update(status="pass", witness=None))
    broken(lambda d: d["trials"][0].update(status="pass", witness="lean"))  # failing checks
    broken(lambda d: d["trials"][0]["checks"][0].update(ids=["ghost"]))
    broken(lambda d: d["trials"][0]["attempts"][0]["checks"][0].update(ids=["ghost"]))
    broken(lambda d: d["trials"][0]["attempts"][0]["frames"][1].update(t=0))
    broken(lambda d: d["run"].update(fixture_label=None))
    passing = next(i for i, t in enumerate(data["trials"]) if t["status"] == "pass")
    broken(lambda d: d["trials"][passing].update(checks=[]))
    broken(lambda d: d["trials"][passing].update(unresolved=["not searched"]))
    broken(lambda d: d["trials"][0].update(witness="step"))  # a witness without a pass
    broken(lambda d: d["trials"][0]["attempts"][0].update(status="pass"))  # with a failed check
    broken(lambda d: d["bodies"].append(d["bodies"][0]))
    unassessed = dict(status=None, witness="step")
    broken(lambda d: d["trials"][0].update(unassessed))
    failing = next(i for i, t in enumerate(data["trials"]) if t["status"] == "fail")
    broken(lambda d: d["trials"][failing].update(checks=[], attempts=[]))


def test_csv_keeps_trials_without_checks_and_disarms_formulas():
    data = invented_bundle().model_dump(mode="json", by_alias=True)
    bare = next(t for t in data["trials"] if t["status"] in ("unknown", "error"))
    bare["checks"] = []
    bare["attempts"][0]["checks"] = []
    data["trials"][1]["checks"][0]["reason"] = "=1+1"
    rows = list(csv.DictReader(io.StringIO(export.checks_csv(Bundle.model_validate_json(json.dumps(data))))))
    assert {r["trial"] for r in rows} == {t["key"] for t in data["trials"]}
    assert "'=1+1" in {r["reason"] for r in rows}
    assert export._cell(" =1") == "' =1" and export._cell("\n@x") == "'\n@x"
    margins = {r["margin"] for r in rows}
    assert "-0.05" in margins  # negative numbers are left as numbers


def test_every_csv_row_says_what_the_run_is():
    bundle = invented_bundle()
    rows = list(csv.DictReader(io.StringIO(export.checks_csv(bundle))))
    assert {(r["verified"], r["complete"], r["fixture_label"]) for r in rows} == {
        ("no", "no", bundle.run.fixture_label)}
    assert {r["pair"] for r in rows} == {"b1", "b2", "b3", "b4"}
    assert "validated" not in {r["validity"] for r in rows}
    assert "claimed validated, not checked" in {r["validity"] for r in rows}
    # An attempt with no checks of its own still has a row, with its outcome.
    lean = [r for r in rows if r["attempt"] == "lean"]
    assert lean and {r["attempt_status"] for r in lean} == {"unknown"}
    assert {r["attempt_reason"] for r in lean} == {"budget_exhausted"}
    real = list(csv.DictReader(io.StringIO(export.checks_csv(runs.diagnostic()))))
    assert {r["verified"] for r in real} == {"yes"}


def test_csv_includes_violations_found_on_attempts():
    rows = list(csv.DictReader(io.StringIO(export.checks_csv(invented_bundle()))))
    assert any(r["predicate"] == "door_clearance" and r["attempt"] == "step" for r in rows)


@built
def test_report_is_one_file_and_bundle_text_cannot_break_out():
    page = export.report_html(invented_bundle())
    assert page.count("<script") == 3 and page.count("</script>") == 3
    assert "src=" not in page.split("<script")[0]
    assert "</script><b>" not in page


def test_validation_uses_the_experiment_contract():
    assert validate_experiment(json.dumps(EXPERIMENT).encode()) == []
    bad = {**EXPERIMENT, "population": {**EXPERIMENT["population"], "identities": 0}}
    assert any("population.identities" in e for e in validate_experiment(json.dumps(bad).encode()))
    loop = json.loads(json.dumps(EXPERIMENT))
    loop["actions"][0]["after"] = ["return"]
    assert validate_experiment(json.dumps(loop).encode())
    assert validate_experiment(b"not json")


@built
def test_server_refuses_other_hosts_and_types():
    httpd = server(runs.diagnostic(), 0)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{httpd.server_port}") as http:
            assert http.get("/").headers["X-Frame-Options"] == "DENY"
            assert http.get("/", headers={"Host": "evil.example"}).status_code == 403
            assert http.get("/../pyproject.toml").status_code == 404
            assert http.post("/validate", content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
            assert http.get("/capabilities").json() == {"run": False}
            answer = http.post("/run", json=EXPERIMENT).json()
            assert answer["errors"] == ["no service is configured"]
    finally:
        httpd.shutdown()


def test_a_bundle_file_is_never_shown_as_verified(tmp_path):
    claimed = runs.diagnostic()
    assert claimed.run.verified
    (tmp_path / "bundle.json").write_text(claimed.model_dump_json(by_alias=True))
    out = tmp_path / "again.json"
    subprocess.run([sys.executable, "-m", "reports", "json", str(tmp_path / "bundle.json"),
                    "-o", str(out)], check=True, cwd=runs.DOCS.parents[1])
    assert Bundle.model_validate_json(out.read_bytes()).run.verified is False


def test_command_line_exports_a_run(tmp_path):
    out = tmp_path / "checks.csv"
    subprocess.run([sys.executable, "-m", "reports", "csv", "-o", str(out)], check=True,
                   cwd=runs.DOCS.parents[1])
    assert "lower.reach" in out.read_text()


def test_committed_types_match_the_bundle_model():
    stored = json.loads((STUDIO / "src" / "bundle.schema.json").read_text())
    assert stored == studio_schema(), "run `npm run types` in studio/"


installed = pytest.mark.skipif(not shutil.which("npx") or not (STUDIO / "node_modules").exists(),
                               reason="studio dependencies not installed")


@installed
def test_generated_typescript_is_current(tmp_path):
    out = tmp_path / "bundle.d.ts"
    subprocess.run(["npx", "json2ts", "-i", "src/bundle.schema.json", "-o", str(out)],
                   check=True, cwd=STUDIO)
    assert out.read_text() == (STUDIO / "src" / "bundle.d.ts").read_text(), "run `npm run types`"


@installed
def test_studio_type_checks():
    subprocess.run(["npx", "tsc", "--noEmit"], check=True, cwd=STUDIO)


def test_a_design_record_cannot_recommend_what_it_does_not_support():
    change = {"lower": 0.5, "upper": 0.5, "lost": 0.0, "possibly_lost": 0.0}
    run = {"change": change, "publishable": True, "verdict": "no_regression",
           "groups": {"policy=standing": {"lower": 0.5}}}
    held = {"nominal": run}
    best = {"id": "a", "edits": [["shelf.top_y", -0.1]], "constraints": {"fixed_structure": "pass"},
            "within_space": True, "on_front": True, "confirmations": held,
            "comparison": {"change": change, "verdict": "no_regression"}}
    found = {"decision": "recommend", "recommended": "a", "reasons": [], "scope": "s",
             "confirmed": ["a"], "candidates": [best], "rejected": [], "screened_out": {}, "screen_valid": True,
             "unsearched_variables": [], "exhaustive": True}

    def read(**changed):
        record = runs.search_record({**found, **changed})
        return DesignSearch.model_validate_json(json.dumps(record))

    assert read().recommended == "a"
    worse = {"load": {**run, "change": {**change, "lower": -0.5, "lost": 0.5}}}
    assert runs.search_record({**found, "candidates": [{**best, "confirmations": {**held, **worse}}]})[
        "candidates"][0]["held_out"][1]["change_lower"] == -0.5
    for broken in (dict(confirmed=[]), dict(recommended="b"), dict(decision="abstain"), dict(screen_valid=False),
                   dict(screened_out={"a": {}}), dict(unsearched_variables=["x"])):
        with pytest.raises(ValidationError):
            read(**broken)
    for flaw in (dict(constraints={"fixed_structure": "unknown"}), dict(within_space=False),
                 dict(confirmations={}), dict(confirmations={**held, **worse}), dict(edits=[]),
                 *(dict(confirmations={**held, "load": {**run, **bad}}) for bad in (
                     dict(publishable="no"), dict(publishable=False),
                     dict(change={**change, "lower": float("nan")}), dict(change={**change, "lost": 7}))),
                 dict(constraints={"fixed_structure": "certified safe"}),
                 dict(comparison={"change": {**change, "lower": 7}, "verdict": "no_regression"})):
        with pytest.raises(ValidationError):
            read(candidates=[{**best, **flaw}])
    with pytest.raises(ValueError):
        runs.search_record({**found, "confirmed": "a"})
    errored = {**best, "confirmations": {**held, "load": {**run, "publishable": False}}}
    assert read(decision="abstain", recommended=None, candidates=[errored]).candidates[0].confirmed
    with pytest.raises(ValueError):
        runs.search_record({**found, "candidates": [{**best, "confirmations": {
            "nominal": {**run, "groups": {"a=1": {"lower": 0.5}, "b=1": {"lower": float("nan")}}}}}]})


def test_the_command_line_explains_a_wrong_design_file(tmp_path):
    (tmp_path / "wrong.json").write_text('{"result": 1}')
    done = subprocess.run([sys.executable, "-m", "reports", "json", "--design", str(tmp_path / "wrong.json")],
                          cwd=runs.DOCS.parents[1], capture_output=True, text=True)
    assert done.returncode == 2 and "not a usable design.optimize result" in done.stderr
    assert "Traceback" not in done.stderr


def test_paired_analysis_from_the_design_branch_is_shown():
    pytest.importorskip("studies.analysis")
    lower = next(c for c in runs.diagnostic().comparisons if c.candidate == "lower")
    assert lower.verdict == "no_regression"
    values = {(s.source, s.label): s.value for s in lower.stats}
    assert values[("studies.analysis.compare", "Proved fail became verified pass")] == 1.0
