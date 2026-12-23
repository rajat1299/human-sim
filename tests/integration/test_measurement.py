"""Module tests for studies/measurement.

Everything here is a SYNTHETIC FIXTURE generated in this file. No person was measured.
"""
import json

import pytest

from studies.measurement import evaluate as ev
from studies.measurement.ingest import delete_participant, import_export
from studies.measurement.records import METRICS, Registration

FRAME = "x_right_y_up_z_toward_user"


def registration(source="synthetic_fixture", **changes):
    record = {
        "schema": "human-sim.measurement.registration.v1", "id": "fixture-registration",
        "evidence_source": source, "ethics_review_ref": "none-fixture",
        "target_population": "synthetic fixture", "tasks": ["retrieve"],
        "stopping_rules": ["none-fixture"],
        "instruments": [{"id": "mocap", "kind": "motion_capture", "model": "fixture",
                         "calibration_ref": "fixture"}],
        "reference_measurements": ["fixture"], "sample_size_basis": "fixture",
        "group_variables": ["band"],
        "error_budgets": [{"metric": "false_feasible_rate", "max_value": 0.5, "min_participants": 2},
                          {"metric": "endpoint_error_m", "max_value": 0.001, "min_participants": 2}],
        "validated_domain": {"tasks": ["retrieve"], "layouts": ["a"], "policies": ["standing"],
                             "stature_m": [1.0, 2.2]},
        "participant_splits": {"p001": "locked", "p002": "locked", "p003": "train"},
        "layout_splits": {"a": "locked", "b": "train"},
    }
    return {**record, **changes}


class Study:
    def __init__(self, tmp_path, **kwargs):
        self.root = tmp_path
        self.data = tmp_path / "data"
        self.ledger = tmp_path / "ledger"
        self.registration = tmp_path / "registration.json"
        self.registration.write_text(json.dumps(registration(**kwargs)))
        self.consents = tmp_path / "consents.json"
        self.consent({p: {"consented": True, "withdrawn": False} for p in ("p001", "p002", "p003")})

    def consent(self, records):
        self.consents.write_text(json.dumps(records))

    def add(self, trial_id, participant="p001", design="base", outcome="completed",
            layout="a", csv="time_ms,X,Y,Z\n1000,0,1000,0\n2000,100,1000,0\n", **changes):
        export = self.root / f"export-{trial_id}"
        export.mkdir()
        (export / "mocap.csv").write_text(csv)
        session = {
            "frame": FRAME, "trial_id": trial_id, "participant_id": participant,
            "layout_id": layout, "design_id": design, "task_id": "retrieve",
            "policy_id": "standing", "groups": {"band": "x"}, "stature_m": 1.7,
            "outcome": outcome, "strategy": None if outcome == "refused" else "step",
            "endpoint_m": [0.1, 1.0, 0.0],
            "streams": [{"instrument": "mocap", "file": "mocap.csv", "sync_event": 1000,
                         "time": ["time_ms", "ms"],
                         "columns": {a: [f"wrist_{a.lower()}", "mm"] for a in "XYZ"}}],
            **changes,
        }
        (export / "session.json").write_text(json.dumps(session))
        return import_export(export, self.registration, self.consents, self.data)

    def predict(self, verdicts, model="linked_arm"):
        path = self.root / f"{model}.json"
        path.write_text(json.dumps([
            {"model": model, "model_digest": "fixture", "trial_id": trial_id, "verdict": verdict,
             "p_completion": {"pass": 1.0, "fail": 0.0}.get(verdict),
             "endpoint_m": [0.1, 1.0, 0.03],
             "strategy_probs": {"step": 0.5, "refuse": 0.5},
             "wrist_m": {"t": [0, 1], "xyz": [[0, 1, 0.02], [0.1, 1, 0.02]]}}
            for trial_id, verdict in verdicts.items()]))
        return path

    def run(self, *predictions):
        return ev.evaluate(self.registration, self.data, self.ledger, predictions)


def test_import_converts_units_and_synchronizes(tmp_path):
    trial = json.loads(Study(tmp_path).add("t1").read_text())
    stream = trial["streams"][0]
    assert stream["t"] == [0.0, 1.0]
    assert stream["columns"]["wrist_x"] == [0.0, 0.1]
    assert stream["columns"]["wrist_y"] == [1.0, 1.0]
    assert len(stream["sha256"]) == 64


@pytest.mark.parametrize("change, message", [
    ({"frame": "z_up"}, "frame"),
    ({"participant_id": "Jane"}, "pseudonym"),
    ({"layout": "b"}, "same split"),
    ({"csv": "time_ms,X,Y,Z\n2000,0,0,0\n1000,0,0,0\n"}, "increasing"),
    ({"csv": "time_ms,X,Y,Z\n1000,nan,0,0\n"}, "nonfinite"),
    ({"csv": "time_ms,X\n1000,0\n"}, "lacks columns"),
    ({"outcome": "refused", "strategy": "step"}, "strategy"),
    ({"streams": [{"instrument": "mocap", "file": "../registration.json"}]}, "escapes"),
    ({"streams": [{"instrument": "phone", "file": "mocap.csv"}]}, "unregistered instrument"),
])
def test_import_rejects_bad_exports(tmp_path, change, message):
    change = dict(change)
    study = Study(tmp_path)
    participant = change.pop("participant_id", "p001")
    with pytest.raises(ValueError, match=message):
        study.add("t1", participant=participant, **change)
    assert not list(study.data.glob("trials/*"))


@pytest.mark.parametrize("record", [None, {"consented": False, "withdrawn": False},
                                    {"consented": True, "withdrawn": True}])
def test_import_requires_current_consent(tmp_path, record):
    study = Study(tmp_path)
    study.consent({} if record is None else {"p001": record})
    with pytest.raises(ValueError, match="consent"):
        study.add("t1")


def test_import_refuses_duplicate_trial_and_git_tree(tmp_path):
    study = Study(tmp_path)
    study.add("t1")
    export = study.root / "export-t1"
    with pytest.raises(ValueError, match="duplicate"):
        import_export(export, study.registration, study.consents, study.data)
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="git"):
        import_export(export, study.registration, study.consents, tmp_path / "repo" / "data")


def test_template_does_not_validate_while_blank():
    text = (ev.Path(ev.__file__).with_name("registration.template.json")).read_text()
    with pytest.raises(ValueError):
        Registration.model_validate_json(text)


def test_locked_evaluation_numbers(tmp_path):
    study = Study(tmp_path)
    for trial_id, participant, design, outcome in [
            ("t1", "p001", "base", "failed"), ("t2", "p001", "lower", "completed"),
            ("t3", "p002", "base", "failed"), ("t4", "p002", "lower", "completed"),
            ("t5", "p002", "other", "refused")]:
        study.add(trial_id, participant, design, outcome)
    study.add("train", "p003", layout="b")  # not locked, so it never enters the report
    ev.register(study.registration, study.ledger)
    # t1 false feasible, t3 correct, t4 has no prediction
    report = study.run(study.predict({"t1": "pass", "t2": "pass", "t3": "fail", "t5": "pass"}))

    assert report["trials"]["locked"] == 5
    assert report["locked_run_number"] == 1 and not report["warnings"]
    assert report["models"]["full_dynamics"] == {"status": "missing"}
    model = report["models"]["linked_arm"]
    metrics = model["metrics"]
    assert set(metrics) == set(METRICS)
    assert model["missing_predictions"] == 1
    assert metrics["false_feasible_rate"]["value"] == 0.5  # the refusal is not counted
    assert metrics["false_infeasible_rate"]["value"] == 0
    assert metrics["abstention_rate"]["value"] == pytest.approx(0.2)
    assert metrics["endpoint_error_m"]["value"] == pytest.approx(0.03)
    assert metrics["trajectory_error_m"]["value"] == pytest.approx(0.02)
    assert metrics["force_residual_n"] == {"value": None, "status": "missing"}
    assert metrics["strategy_log_loss"]["value"] == pytest.approx(0.6931, abs=1e-4)
    assert metrics["design_ranking_discordance"]["value"] == 1  # p001 tied, t4 unpredicted
    assert model["mismatches_to_explain"]["contradicted_verdicts"] == ["t1"]
    assert all(m["status"] in ("missing", "not_eligible_synthetic_fixture") for m in metrics.values())
    assert "band=x" in model["groups"]

    again = study.run()
    assert again["locked_run_number"] == 2 and again["warnings"]


def test_eligibility_uses_interval_and_budget(tmp_path):
    study = Study(tmp_path, source="measured")  # labelled measured only to reach the gate
    study.add("t1", "p001", outcome="failed")
    study.add("t2", "p002", outcome="failed")
    ev.register(study.registration, study.ledger)
    metrics = study.run(study.predict({"t1": "fail", "t2": "fail"}))["models"]["linked_arm"]["metrics"]
    assert metrics["false_feasible_rate"]["status"] == "eligible"
    assert metrics["endpoint_error_m"]["status"] == "outside_error_budget"
    assert metrics["abstention_rate"]["status"] == "no_predeclared_budget"


def test_lock_and_input_refusals(tmp_path):
    study = Study(tmp_path)
    study.add("t1")
    with pytest.raises(ValueError, match="register"):
        study.run()
    ev.register(study.registration, study.ledger)
    with pytest.raises(FileExistsError):
        ev.register(study.registration, study.ledger)
    with pytest.raises(ValueError, match="outside the locked split"):
        study.run(study.predict({"nope": "pass"}))
    study.registration.write_text(json.dumps(registration(stopping_rules=["changed"])))
    with pytest.raises(ValueError, match="changed"):
        study.run()


def test_no_data_reports_missing(tmp_path):
    study = Study(tmp_path)
    ev.register(study.registration, study.ledger)
    report = study.run()
    assert report["trials"]["locked"] == 0 and "missing" in report["warnings"][0]
    assert all(m == {"status": "missing"} for m in report["models"].values())


def test_withdrawal_removes_trials_and_reports(tmp_path):
    study = Study(tmp_path)
    study.add("t1", "p001")
    study.add("t2", "p002")
    ev.register(study.registration, study.ledger)
    study.run()
    assert delete_participant(study.data, "p001") == 1
    assert not (study.data / "reports").exists()
    assert [p.name for p in study.data.glob("trials/*")] == ["p002__t2.json"]


def test_sample_size():
    assert ev.participants_needed(pilot_sd=0.02, half_width=0.01) == 16
