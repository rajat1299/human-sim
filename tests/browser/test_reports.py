"""Python side of the studio: run adapters, exports, the local server and the api."""

import base64
import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from math import cos, sin
from threading import Thread

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.client import Client
from api.main import create_app
from reports import export, people, runs
from reports.bundle import Bundle
from reports.schema import studio_schema
from reports.serve import server, validate_experiment
from runtime.execution import evaluate, save, scenario, serialize

from .invented import invented_bundle, retrieve_bundle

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
    """Rebuild every digest after altering evidence."""
    change(result["outcomes"])
    save(tmp_path / "forged", serialize(result))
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
    with pytest.raises(ValueError):
        forged(tmp_path, make(), change)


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
    app = create_app(root=tmp_path, tokens={"t": "p", "other": "second"})
    with TestClient(app, headers={"Authorization": "Bearer t"}) as http:
        small = {**EXPERIMENT, "population": {**EXPERIMENT["population"], "identities": 3}}
        client = Client(http)
        bundle = runs.from_service(client, small)
        stored = client.run(bundle.run.id)["result"]
        assert client.input(bundle.run.id) == small
        assert client.metadata(bundle.run.id)["revision"]["code"].startswith(bundle.run.code_revision)
        for endpoint in ("input", "metadata"):
            url = f"/runs/{bundle.run.id}/{endpoint}"
            assert http.get(url, headers={"Authorization": ""}).status_code == 401
            assert http.get(url, headers={"Authorization": "Bearer other"}).status_code == 404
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


def test_a_file_missing_a_whole_policy_is_not_shown_as_complete():
    bundle = runs.diagnostic()
    completeness = lambda b: {r["complete"] for r in csv.DictReader(io.StringIO(export.checks_csv(b)))}
    assert completeness(bundle) == {"yes"}
    asked = bundle.model_copy(update={"policies": (*bundle.policies, "seated")})
    assert completeness(asked) == {"no"}
    assert completeness(bundle.model_copy(update={"policies": ()})) == {"not checked"}


def test_csv_includes_violations_found_on_attempts():
    rows = list(csv.DictReader(io.StringIO(export.checks_csv(invented_bundle()))))
    assert any(r["predicate"] == "door_clearance" and r["attempt"] == "step" for r in rows)


@built
def test_report_is_one_file_and_bundle_text_cannot_break_out():
    page = export.report_html(invented_bundle())
    assert page.count("<script") == 4 and page.count("</script>") == 4  # bundle, CSV, bodies, code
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


def test_a_design_file_reaches_the_report_unchanged(tmp_path):
    source = json.loads((Path(__file__).parent / "design-record.json").read_text())
    out = tmp_path / "bundle.json"
    subprocess.run([sys.executable, "-m", "reports", "json", "--design",
                    str(Path(__file__).parent / "design-record.json"), "-o", str(out)],
                   check=True, cwd=runs.DOCS.parents[1])
    assert Bundle.model_validate_json(out.read_bytes()).search == source


@pytest.mark.parametrize("text", ['{"result": 1}', "[1]", '{"decision": "abstain", "candidates": [NaN]}',
                                  '{"decision": "abstain", "candidates": [1e400]}', "{",
                                  '{"decision": "abstain", "candidates": [1e-400]}',
                                  '{"decision": "abstain", "candidates": [9007199254740993]}',
                                  '{"decision": "abstain", "candidates": [], "decision": "recommend"}'])
def test_the_command_line_explains_a_wrong_design_file(tmp_path, text):
    (tmp_path / "wrong.json").write_text(text)
    done = subprocess.run([sys.executable, "-m", "reports", "json", "--design", str(tmp_path / "wrong.json")],
                          cwd=runs.DOCS.parents[1], capture_output=True, text=True)
    assert done.returncode == 2 and "not a usable design.optimize result" in done.stderr
    assert "Traceback" not in done.stderr


def test_paired_analysis_from_the_design_branch_is_kept_whole():
    analysis = pytest.importorskip("studies.analysis")
    result = evaluate(json.loads((DOCS / "kitchen.json").read_text()))
    base, *others = analysis.ledgers_from_run(result).values()
    shown = {c.candidate: c.record for c in runs.diagnostic().comparisons}
    assert shown == {o.design: json.loads(json.dumps(analysis.compare(base, o))) for o in others}


def show(tmp_path, *arguments):
    out = tmp_path / "bundle.json"
    done = subprocess.run([sys.executable, "-m", "reports", "json", *arguments, "-o", str(out)],
                          cwd=runs.DOCS.parents[1], capture_output=True, text=True, check=True)
    assert "Traceback" not in done.stderr
    return Bundle.model_validate_json(out.read_bytes()).linked


def test_a_patch_report_file_is_carried_whole(tmp_path):
    source = Path(__file__).parent / "patch-record.json"
    entry, = show(tmp_path, "--patch", str(source))
    assert entry.record == json.loads(source.read_text())
    assert entry.origin == "file" and str(source.parent) not in entry.title
    # reopened from a bundle file, nothing may claim to have been computed here
    (tmp_path / "again.json").write_text((tmp_path / "bundle.json").read_text().replace('"file"', '"computed"'))
    again, = show(tmp_path, str(tmp_path / "again.json"))
    assert again.origin == "bundle"


def test_scene_checks_are_the_scene_compilers_own(tmp_path):
    world = pytest.importorskip("world")
    entry, missing = show(tmp_path, "--scene", "registry://kitchen/adjustable", "--scene", "registry://no/such")
    compiled = world.compile_scene("registry://kitchen/adjustable")
    assert entry.record["validate"] == [c.model_dump(mode="json") for c in world.validate(compiled)]
    assert "unknown" in {c["status"] for c in entry.record["validate"]}
    assert entry.record["unresolved"] == [u.model_dump(mode="json") for u in compiled.unresolved]
    assert missing.record is None and "no registered scene" in missing.unavailable


def test_every_scenario_keeps_its_own_unresolved_state(tmp_path):
    loading = pytest.importorskip("studies.scenarios.load")
    root = runs.DOCS.parents[1]
    paths = [root / "docs/human-sim/experiment.json", *(
        root / f"studies/scenarios/{name}.json" for name in (
            "workstation", "workstation_loading", "shared_aisle", "shared_aisle_bay", "shared_aisle_handoff"))]
    given = [*paths, root / "studies/scenarios/registry.json"]
    linked = show(tmp_path, *(word for path in given for word in ("--scenario", str(path))))
    reports = [e for e in linked if e.title.startswith("Scenario: ")]
    for path, entry in zip(given, reports, strict=True):
        if path not in paths:
            continue
        assert entry.record == json.loads(json.dumps(loading.load(path).report()))
        assert entry.record["status"] == "unresolved"
    # a file that cannot be loaded stays on the page with the reason
    assert reports[-1].record is None and "ScenarioError" in reports[-1].unavailable
    assert len([e for e in linked if e.title.startswith("Base scene checks")]) == len(paths)


def test_a_failing_kitchen_shows_its_failure():
    world = pytest.importorskip("world")
    from reports.links import scene_checks

    narrow = scene_checks(world.compile_scene("registry://kitchen/adjustable", {"wall_cabinet.width": 0.4}))
    assert {c["name"]: c["status"] for c in narrow["kitchen_constraints"]}["preserve_storage"] == "fail"
    aisle = scene_checks(world.compile_scene("registry://aisle/shared"))
    assert aisle["kitchen_constraints"] == "not checked: not a kitchen scene"


@built
def test_hs_exports_and_serves_the_verified_report(tmp_path, capsys, monkeypatch):
    from cli.main import main
    from http.server import ThreadingHTTPServer

    path, output = tmp_path / "run", tmp_path / "review.html"
    save(path, kitchen())
    main(["export", str(path), "--review-only", "--html", str(output)])
    result = json.loads(capsys.readouterr().out)
    assert result["review_only"] and result["verified"]
    assert output.read_text() == export.report_html(runs.load(path))

    def serve_one_request(httpd):
        httpd.timeout = 3
        thread = Thread(target=httpd.handle_request)
        thread.start()
        try:
            response = httpx.get(f"http://127.0.0.1:{httpd.server_port}/", trust_env=False, timeout=3)
            assert response.text == output.read_text()
        finally:
            thread.join(timeout=4)

    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", serve_one_request)
    main(["studio", str(path), "--port", "0"])
    assert "http://127.0.0.1:" in capsys.readouterr().err


def test_a_held_out_run_says_so():
    raw = json.loads(json.dumps(EXPERIMENT))
    raw["population"].update(identities=2, holdout_identities=2)
    bundle = runs.from_result(evaluate(raw, cohort="holdout"))
    assert "held-out" in bundle.run.title
    assert "Held-out cohort" in export.checks_csv(bundle)


def test_a_reopened_file_does_not_claim_the_engine_computed_it(tmp_path):
    from reports.__main__ import main

    source, output = tmp_path / "bundle.json", tmp_path / "out.json"
    source.write_text(runs.diagnostic().model_dump_json(by_alias=True))
    main(["json", str(source), "-o", str(output)])
    run = Bundle.model_validate_json(output.read_bytes()).run
    assert "engine computed" not in run.fixture_label and not run.verified


def embedded_people(bundle):
    page = export.report_html(bundle)
    return json.loads(page.split('id="people-data">', 1)[1].split("</script>", 1)[0])


@built
def test_no_body_surfaces_without_gnm_ids_or_weights(monkeypatch, tmp_path):
    weights = tmp_path / "gnm_body.npz"
    weights.write_bytes(b"not read: these ids are not GNM ids")
    monkeypatch.setenv("HS_GNM_WEIGHTS", str(weights))
    assert people.people(retrieve_bundle()) is None
    monkeypatch.delenv("HS_GNM_WEIGHTS")
    assert people.people(retrieve_bundle(gnm=True)) is None
    assert embedded_people(retrieve_bundle(gnm=True)) is None


@built
def test_only_a_simulated_study_has_its_bodies_rebuilt(monkeypatch, tmp_path):
    weights = tmp_path / "gnm_body.npz"
    weights.write_bytes(b"not weights")
    monkeypatch.setenv("HS_GNM_WEIGHTS", str(weights))
    bundle = retrieve_bundle(gnm=True)
    monkeypatch.setattr(people, "_surfaces", lambda *a: pytest.fail("must not be reached"))
    assert people.people(bundle.model_copy(update={"search": None})) is None


@pytest.mark.parametrize("index", [10_001, 10**30])
def test_a_wild_body_index_is_not_sampled(monkeypatch, tmp_path, capsys, index):
    weights = tmp_path / "gnm_body.npz"
    weights.write_bytes(b"not weights")
    monkeypatch.setenv("HS_GNM_WEIGHTS", str(weights))
    bundle = retrieve_bundle(gnm=True)
    body = bundle.bodies[0].model_copy(update={"id": f"gnm-v4-7-{index}"})
    assert people.people(bundle.model_copy(update={"bodies": (body,)})) is None
    assert "above 10000" in capsys.readouterr().err


@pytest.mark.parametrize("search", [{"simulated": "yes"}, {"simulated": {"label": 3}}])
def test_an_odd_simulated_record_costs_the_drawing_and_not_the_report(search):
    assert people.people(retrieve_bundle().model_copy(update={"search": search})) is None


def test_bodies_that_cannot_be_rebuilt_cost_the_drawing_and_not_the_report(monkeypatch, tmp_path, capsys):
    weights = tmp_path / "gnm_body.npz"
    weights.write_bytes(b"not weights")
    monkeypatch.setenv("HS_GNM_WEIGHTS", str(weights))
    assert embedded_people(retrieve_bundle(gnm=True)) is None
    assert "cannot be rebuilt" in capsys.readouterr().err


@pytest.mark.skipif(not os.environ.get("HS_GNM_WEIGHTS"), reason="needs the GNM weights")
def test_each_body_surface_and_its_joints_round_trip():
    pytest.importorskip("gnm")
    from engine.humans.gnm import BodyModel

    bundle = retrieve_bundle(gnm=True)
    data = embedded_people(bundle)
    assert [b["id"] for b in data["bodies"]] == [b.id for b in bundle.bodies]
    model = BodyModel.load(os.environ["HS_GNM_WEIGHTS"])
    topology = json.loads(people.TOPOLOGY.read_text())
    vertices = np.frombuffer(base64.b64decode(topology["ids"]), "<u4")
    assert len(vertices) == topology["vertex_count"]

    def unpack(text):
        return np.frombuffer(base64.b64decode(text), "<i2").reshape(-1, 3) * data["step_m"]

    for index, body in enumerate(data["bodies"]):
        posed = model.pose(model.sample(index + 1, 7).coefficients[index], surface=True)
        assert unpack(body["positions"]) == pytest.approx(posed.vertices[vertices], abs=people.STEP)
        joints = np.stack([posed.landmarks[name] for name in topology["joint_names"]])
        assert unpack(body["joints"]) == pytest.approx(joints, abs=people.STEP)
    # 40 bodies must stay under 2.5 MB of page
    assert sum(len(b["positions"]) + len(b["joints"]) for b in data["bodies"]) / len(data["bodies"]) * 40 < 2_500_000
