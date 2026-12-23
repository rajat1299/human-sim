import json
import time
from pathlib import Path

import importlib
import os
from concurrent.futures.process import BrokenProcessPool

import pytest
from fastapi.testclient import TestClient

from api.client import Client
from api.main import create_app
from contracts import Event, Outcome
from runtime.execution import (compare, evaluate, replay, revision, save, scenario, serialize,
                               verify, verify_run)
from runtime.store import Store, encode

DOCS = Path(__file__).resolve().parents[2] / "docs/human-sim"


def read(name="kitchen"):
    return json.loads((DOCS / f"{name}.json").read_bytes())


def test_recovery_fences_late_writer_and_resumes_events(tmp_path):
    now = [0]
    store = Store(tmp_path, clock=lambda: now[0])
    run = store.submit({"a": 1}, "version", "request")
    assert store.submit({"a": 1}, "version", "request") == run
    with pytest.raises(ValueError):
        store.submit({"a": 2}, "version", "request")
    old = store.claim(ttl=2)
    now[0] = 1
    assert store.heartbeat(*old, ttl=3)
    now[0] = 3
    assert store.claim() is None
    now[0] = 4
    reopened = Store(tmp_path, clock=lambda: now[0])
    new = reopened.claim()
    assert new[0] == run
    assert not store.finish(*old, {"stale": True})
    assert reopened.finish(*new, {"answer": 3})
    assert store.get(run)["attempt"] == 2
    cursor = store.events(run, limit=2)[-1]["offset"]
    assert [e["kind"] for e in store.events(run, cursor)] == ["running", "complete"]
    assert store.lookup(store.submit({"a": 1}, "version")) == {"answer": 3}
    assert store.lookup(store.submit({"a": 1}, "other version")) is None


def test_cancel_prevents_publish(tmp_path):
    store = Store(tmp_path)
    run = store.submit({}, "v1")
    claim = store.claim()
    assert store.cancel(run)["state"] == "cancelled"
    assert not store.heartbeat(*claim)
    assert not store.finish(*claim, {"answer": 2})
    assert store.lookup(run) is None
    assert store.claim() is None


def test_ledger_and_pairing():
    raw = read("experiment")
    result = evaluate(raw)
    assert len(result["outcomes"]) == 6000
    assert {r["status"] for r in result["outcomes"]} == {"unknown"}
    comparisons = compare(result, result)["comparisons"]
    assert comparisons["lower"]["transitions"]["unknown"]["unknown"] == 2000
    assert comparisons["lower"]["delta_bounds"] == [-1, 1]
    assert comparisons["base"]["delta_bounds"] == [0, 0]
    other = read()
    other["body"]["upper_arm"] += 1
    with pytest.raises(ValueError):
        compare(evaluate(read()), evaluate(other))


def test_immutable_and_independent_replay(tmp_path):
    value = evaluate(read())
    path = tmp_path / "good"
    key = save(path, value)
    assert verify(path)["verified_witnesses"] == 2
    assert replay(path) == value
    value["outcomes"][1]["evidence"]["witness"]["elbow_m"][1] += 0.05
    serialize(value)
    with pytest.raises(ValueError):
        save(path, value)
    save(tmp_path / "bad", value)
    with pytest.raises(ValueError):
        verify(tmp_path / "bad")
    (path / "blobs" / key).write_bytes(b"{}")
    with pytest.raises(ValueError):
        replay(path)


@pytest.mark.parametrize("name,status", [("fixed", "fail"), ("blocked", "unknown"),
                                         ("workstation", "pass"), ("aisle", "pass")])
def test_scenario_replay(tmp_path, name, status):
    save(tmp_path, scenario(name))
    assert verify(tmp_path)["counts"] == {status: 1}


def test_service_and_project_isolation(tmp_path):
    app = create_app(tmp_path, {"a": "alpha", "b": "beta"})
    with TestClient(app) as http:
        assert http.get("/runs/x").status_code == 401
        http.headers["Authorization"] = "Bearer a"
        sdk = Client(http)
        run = sdk.submit(read(), "same")["id"]
        assert sdk.submit(read(), "same")["id"] == run
        assert http.post("/experiments", json=read("experiment"),
                         headers={"Idempotency-Key": "same"}).status_code == 409
        until = time.monotonic() + 15
        while time.monotonic() < until and sdk.run(run)["state"] in ("queued", "running"):
            time.sleep(.05)
        assert sdk.run(run)["state"] == "complete"
        events = sdk.events(run)
        for event in events:
            Event.model_validate_json(encode(event))
        assert sdk.events(run, events[0]["offset"]) == events[1:]
        rows = list(sdk.outcomes(run, limit=1, status="pass"))
        assert len(rows) == 2
        for row in rows:
            Outcome.model_validate_json(encode(row["outcome"]))
            assert sdk.witness(row["witness_id"])["reach"] == "pass"
        http.headers["Authorization"] = "Bearer b"
        assert http.get(f"/runs/{run}").status_code == 404
        assert http.get("/witnesses/" + rows[0]["witness_id"]).status_code == 404


@pytest.mark.parametrize("field,bogus", [
    ("scope", "observed_humans"), ("validation", "validated"),
    ("pair", "other"), ("policy", "other"), ("schema", "human-sim.fixture.v99"),
])
def test_rehashed_diagnostic_cannot_change_scope_or_identity(tmp_path, field, bogus):
    from runtime.store import digest
    data = evaluate(read())
    if field == "schema":
        data["input"][field] = bogus
        data["source"] = digest(data["input"])
    elif field in {"pair", "policy"}:
        for row in data["outcomes"]:
            row[field] = bogus
    else:
        data[field] = bogus
    save(tmp_path, serialize(data))
    with pytest.raises(ValueError):
        verify(tmp_path)


@pytest.mark.parametrize("field,bogus", [("fixed", "false"), ("radius_m", -1)])
def test_rehashed_invalid_exclusion(tmp_path, field, bogus):
    from runtime.store import digest
    data = scenario("fixed")
    data["input"]["actors"][0][field] = bogus
    data["source"] = data["outcomes"][0]["pair"] = digest(data["input"])
    save(tmp_path, serialize(data))
    with pytest.raises(ValueError):
        verify(tmp_path)


def test_rehashed_attempt_check_rejected(tmp_path):
    data = scenario("blocked")
    data["outcomes"][0]["evidence"]["attempts"][0]["check"]["violations"] = []
    save(tmp_path, serialize(data))
    with pytest.raises(ValueError):
        verify(tmp_path)


def test_unpaired_study_cannot_claim_paired_transitions():
    from runtime.execution import optimize
    raw = read("experiment")
    raw["population"].update(pair_across_designs=False, identities=1)
    study = evaluate(raw)
    assert len({row["pair"] for row in study["outcomes"]}) == len(study["outcomes"])
    with pytest.raises(ValueError, match="paired cohorts"):
        compare(study, study)
    assert "paired" not in optimize(study)["optimization"]


@pytest.mark.parametrize("field,bogus", [
    ("unresolved", []), ("reason", "observed"), ("feasible_mass_bounds", [1, 1]),
])
def test_rehashed_registry_claim_rejected(tmp_path, field, bogus):
    raw = read("experiment")
    raw["population"]["identities"] = 1
    result = evaluate(raw)
    result[field] = bogus
    save(tmp_path, result)
    with pytest.raises(ValueError):
        verify(tmp_path)


def test_evidence_and_attempts_belong_to_the_trial():
    from contracts import Outcome, outcome_reference
    from runtime.execution import verify_run
    from runtime.store import digest, encode

    run = evaluate(read())
    assert len(run["revision"]["code"]) == 64
    base, lower = run["outcomes"][:2]
    check = base["outcome"]["checks"][0]
    assert check["measured"] > check["threshold"] and check["margin"] < 0
    assert check["units"] == "m" and "shelf" in check["involved_ids"]
    for row in (base, lower):
        outcome = row["outcome"]
        assert outcome["witness"] or outcome["certificate"]
        assert outcome["evidence_sha256"] == digest(row["evidence"])
        record = Outcome.model_validate_json(encode(outcome))
        assert (outcome["witness"] or outcome["certificate"]) == outcome_reference(
            record.trial_key, record.status, record.checks, record.attempts, record.evidence_sha256)
    assert len(lower["outcome"]["attempts"]) == 2
    base.update(status=lower["status"], evidence=lower["evidence"])
    with pytest.raises(ValueError):
        verify_run(serialize(run))


@pytest.mark.parametrize("mutation", ["branches", "reason", "revision"])
def test_rehashed_diagnostic_cannot_remove_branches_or_invent_reasons(mutation):
    from runtime.execution import verify_run

    run = evaluate(read())
    if mutation == "branches":
        run["outcomes"][1]["evidence"]["branches"].clear()
    elif mutation == "reason":
        run["outcomes"][1]["evidence"]["reason"] = "invented"
    else:
        run["revision"]["code"] = "0" * 64
    with pytest.raises(ValueError):
        verify_run(serialize(run))


def test_motion_replay_requires_the_attempt_sequence_and_reason():
    from runtime.execution import verify_run

    run = scenario("blocked")
    row, = run["outcomes"]
    first = row["outcome"]["attempts"][0]
    assert first["trajectory"]["trial_key"] == row["outcome"]["trial_key"]
    assert "panel" in first["checks"][0]["involved_ids"]
    assert first["checks"][0]["margin"] < 0
    row["reason"] = "budget_exhausted"
    with pytest.raises(ValueError):
        verify_run(serialize(run))
    row["reason"] = "no_verified_route"
    row["evidence"]["attempts"].pop()
    with pytest.raises(ValueError):
        verify_run(serialize(run))


def test_holdout_assignments_remain_unknown_without_human_assets():
    from runtime.execution import verify_run

    raw = read("experiment")
    raw["scene"] = "/untrusted/path.json"
    raw["population"].update(identities=1, holdout_identities=2)
    search = evaluate(raw)
    holdout = evaluate(raw, cohort="holdout")
    assert verify_run(holdout)["counts"] == {"unknown": 12}
    trial = holdout["outcomes"][0]["outcome"]["trial"]
    assert trial["seeds"]["cohort"] == raw["population"]["holdout_seed"]
    assert trial["cluster"] != search["outcomes"][0]["outcome"]["trial"]["cluster"]
    assert trial["scene_revision"] is trial["asset_hashes"]["task"] is None
    assert set(trial["asset_hashes"]["humans"].values()) == {None}
    holdout["outcomes"][0]["outcome"] = search["outcomes"][0]["outcome"]
    with pytest.raises(ValueError):
        verify_run(holdout)


@pytest.mark.parametrize("name", ["workstation", "blocked"])
def test_attempts_cannot_reuse_another_routes_failure(name):
    from runtime.execution import verify_run

    run = scenario(name)
    row, = run["outcomes"]
    evidence = row["evidence"]
    attempts = evidence["attempts"]
    evidence["attempts"] = [{**attempts[0], "strategy": a["strategy"]} for a in attempts]
    evidence.update(trajectory=None, verification=None)
    row.update(status="unknown", reason="no_verified_route")
    with pytest.raises(ValueError):
        verify_run(serialize(run))


def test_over_deadline_attempt_still_requires_the_declared_controls():
    from runtime.execution import verify_run
    from runtime.store import digest

    run = scenario("blocked")
    row, = run["outcomes"]
    run["input"]["deadline_s"] = 0.5
    row["pair"] = run["source"] = digest(run["input"])
    for attempt in row["evidence"]["attempts"]:
        attempt["check"] = {"status": "fail", "violations": [{"reason": "deadline"}]}
    assert verify_run(serialize(run))["counts"] == {"unknown": 1}
    attempt["trajectory"]["samples"][0]["controls"]["worker"][0] = 1.
    with pytest.raises(ValueError):
        verify_run(serialize(run))


def test_revision_describes_only_the_code_that_runs(tmp_path, monkeypatch):
    before = revision()["code"]
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "shadow.py").write_text("x = 1")
    monkeypatch.syspath_prepend(str(tmp_path / "nothing"))
    monkeypatch.setattr("sys.path", [*__import__("sys").path, str(tmp_path)])
    importlib.invalidate_caches()
    assert revision()["code"] == before


def test_different_diagnostics_are_not_paired():
    easier = read()
    for point in (easier["wrist"], easier["mark"], easier["shelf"]["min"], easier["shelf"]["max"]):
        point[1] -= 250
    with pytest.raises(ValueError, match="unpaired"):
        compare(evaluate(read()), evaluate(easier))


def test_extra_claims_in_a_bundle_are_refused():
    result = evaluate(read())
    result["outcomes"][0]["evidence"]["grasp"] = "pass"
    serialize(result)
    with pytest.raises(ValueError):
        verify_run(result)
    result = scenario("step")
    result["recommendation"] = "lower"
    with pytest.raises(ValueError):
        verify_run(result)


def test_one_dead_worker_does_not_stop_the_service(tmp_path):
    app = create_app(tmp_path, {"a": "alpha"})
    with TestClient(app) as http:
        http.headers["Authorization"] = "Bearer a"
        with pytest.raises(BrokenProcessPool):
            app.state.executor.submit(os._exit, 1).result()
        response = http.post("/experiments", json=read(), headers={"Idempotency-Key": "after"})
        assert response.status_code == 202


@pytest.mark.parametrize("name,change,status", [
    ("step", dict(uncertainty_m=.2), "pass"),
    ("fixed", dict(uncertainty_m=.2), "unknown"),
])
def test_uncertain_motion_bundles_stay_honest(monkeypatch, name, change, status):
    from engine.motion import examples

    trial = dict(examples.scenarios()[name], **change)
    monkeypatch.setattr(examples, "scenarios", lambda: {name: trial})
    run = scenario(name)
    row, = run["outcomes"]
    assert row["status"] == status
    assert verify_run(run)["counts"] == {status: 1}
    failed = [c for c in row["outcome"]["checks"] if c["status"] == "fail"]
    assert not failed


def test_an_undecided_goal_is_not_a_failed_check(monkeypatch):
    from engine.motion import examples

    trial = examples.scenarios()["blocked"]
    trial = dict(trial, boxes=[], uncertainty_m=.01)
    monkeypatch.setattr(examples, "scenarios", lambda: {"blocked": trial})
    run = scenario("blocked")
    checks = [c for a in run["outcomes"][0]["outcome"]["attempts"] for c in a["checks"]]
    assert {c["status"] for c in checks if c["predicate"] == "uncertain_goal"} == {"unknown"}
    assert verify_run(run)["counts"] == {"unknown": 1}

def test_an_editable_install_placeholder_is_not_a_second_package(monkeypatch):
    import runtime.execution as execution

    real = execution.find_spec

    def installed(name):
        spec = real(name)
        if name == "engine":
            spec.submodule_search_locations = [*spec.submodule_search_locations,
                                               "__editable__.human_sim-0.1.0.finder.__path_hook__"]
        return spec

    before = revision()["code"]
    monkeypatch.setattr(execution, "find_spec", installed)
    assert revision()["code"] == before
