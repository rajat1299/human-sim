import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.client import Client
from api.main import create_app
from contracts import Event, Outcome
from runtime.execution import compare, evaluate, replay, save, scenario, serialize, verify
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
