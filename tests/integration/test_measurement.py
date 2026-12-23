"""Module tests for studies/measurement.

Everything here is a SYNTHETIC FIXTURE generated in this file. No person was measured.
"""
import json

import pytest

from contracts.records import Trajectory
from studies.measurement import evaluate as ev
from studies.measurement import ingest
from studies.measurement.ingest import delete_participant, import_export
from studies.measurement.records import METRICS, MeasuredTrial, Prediction, Registration, Series

FRAME = "x_right_y_up_z_toward_user"
SHIPPED_LEDGER_VOUCHED = ev.LEDGER_VOUCHED


@pytest.fixture(autouse=True)
def vouched_ledger(monkeypatch):
    """Nothing vouches for a ledger yet; assume it here so the rest of the gate is still tested."""
    monkeypatch.setattr(ev, "LEDGER_VOUCHED", True)


def budget(metric, max_value, min_participants=2):
    return {"metric": metric, "max_value": max_value, "min_participants": min_participants}


def registration(source="synthetic_fixture", **changes):
    record = {
        "schema": "human-sim.measurement.registration.v1", "id": "fixture-registration",
        "evidence_source": source, "ethics_review_ref": "none-fixture",
        "target_population": "synthetic fixture", "tasks": ["retrieve"],
        "stopping_rules": ["none-fixture"],
        "instruments": [{"id": "mocap", "kind": "motion_capture", "model": "fixture",
                         "calibration_ref": "fixture"}],
        "reference_measurements": ["fixture"], "sample_size_basis": "fixture",
        "group_levels": {"band": ["x", "y"]},
        "error_budgets": [budget("false_feasible_rate", 0.7), budget("abstention_rate", 0.7),
                          budget("false_infeasible_rate", 0.5), budget("endpoint_error_m", 0.001),
                          budget("brier_score", 0.9)],
        "validated_domain": {"tasks": ["retrieve"], "layouts": ["a"], "policies": ["standing"],
                             "stature_m": [1.0, 2.2]},
        "participant_splits": {**{f"p{i:03}": "locked" for i in range(1, 13)}, "p099": "train"},
        "layout_splits": {"a": "locked", "b": "train"},
    }
    return {**record, **changes}


class Study:
    def __init__(self, tmp_path, **kwargs):
        self.root = tmp_path
        self.captures = {}
        self.data = tmp_path / "data"
        self.ledger = tmp_path / "ledger"
        self.registration = tmp_path / "registration.json"
        self.registration.write_text(json.dumps(registration(**kwargs)))
        self.consents = tmp_path / "consents.json"
        self.consent({p: {"consented": True, "withdrawn": False}
                      for p in registration()["participant_splits"]})

    def lock(self):
        if not (self.ledger / "registration.lock").exists():
            ev.register(self.registration, self.ledger)

    def consent(self, records):
        self.consents.write_text(json.dumps(records))

    def add(self, trial_id, participant="p001", design="base", outcome="completed",
            layout="a", csv="time_ms,X,Y,Z\n1000,0,1000,0\n2000,100,1000,0\n", capture=None,
            **changes):
        self.lock()
        export = self.root / f"export-{trial_id}"
        export.mkdir(exist_ok=True)
        header, *rows = csv.split()
        # no two real captures agree to the last digit, and these should not either
        jitter = self.captures.setdefault(capture or trial_id, len(self.captures)) * 2e-3
        # on X, across the constructed Z error, so the expected numbers do not move
        rows = [[t, str(float(x) + jitter), *rest] for t, x, *rest in (row.split(",") for row in rows)]
        newline = "\r\n" if "\r" in csv else "\n"
        (export / "mocap.csv").write_bytes(
            newline.join([header, *(",".join(row) for row in rows)]).encode() + newline.encode())
        session = {
            "frame": FRAME, "trial_id": trial_id, "participant_id": participant,
            "layout_id": layout, "design_id": design, "task_id": "retrieve",
            "policy_id": "standing", "groups": {"band": "x"}, "stature_m": 1.7,
            "outcome": outcome, "strategy": None if outcome == "refused" else "step",
            "stance": None if outcome == "refused" else "facing",
            "endpoint_m": [0.1, 1.0, 0.0],
            "streams": [{"instrument": "mocap", "file": "mocap.csv", "sync_event": 1000,
                         "time": ["time_ms", "ms"],
                         "columns": {a: [f"wrist_{a.lower()}", "mm"] for a in "XYZ"}}],
            **changes,
        }
        (export / "session.json").write_text(json.dumps(session))
        return import_export(export, self.registration, self.consents, self.data, self.ledger)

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
        self.lock()
        return ev.evaluate(self.registration, self.data, self.ledger, self.consents, predictions)


def test_import_converts_units_and_synchronizes(tmp_path):
    trial = json.loads(Study(tmp_path).add("t1").read_text())
    stream = trial["streams"][0]
    assert stream["t"] == [0.0, 1.0]
    assert stream["columns"]["wrist_x"] == [0.0, 0.1]
    assert stream["columns"]["wrist_y"] == [1.0, 1.0]
    assert len(stream["sha256"]) == 64


def mapping(columns):
    return {"streams": [{"instrument": "mocap", "file": "mocap.csv", "sync_event": 0,
                         "time": ["time_ms", "ms"], "columns": columns}]}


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
    ({"groups": {"band": "Jane Doe"}}, "prespecified"),
    ({"evidence_source": "measured"}, "cannot set"),
    (mapping({"X": ["wrist_x", "deg"], "Y": ["wrist_y", "mm"], "Z": ["wrist_z", "mm"]}), "not a length unit"),
    (mapping({"X": ["wrist_x", "mm"]}), "x, y and z"),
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
        import_export(export, study.registration, study.consents, study.data, study.ledger)
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="git"):
        import_export(export, study.registration, study.consents, tmp_path / "repo" / "data",
                      study.ledger)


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
    study.add("train", "p099", layout="b")  # not locked, so it never enters the report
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
    assert metrics["false_infeasible_rate"]["scorable"] == 2
    assert metrics["false_infeasible_rate"]["scored"] == 1  # t4 had no prediction
    assert metrics["false_infeasible_rate"]["value"] == 0
    assert metrics["abstention_rate"]["value"] == pytest.approx(0.2)
    assert metrics["endpoint_error_m"]["value"] == pytest.approx(0.03)
    assert metrics["trajectory_error_m"]["value"] == pytest.approx(0.02)
    assert metrics["force_residual_n"] == {"value": None, "scored": 0, "scorable": 0,
                                          "status": "missing",
                                          "groups_not_assessed": ["band=x", "band=y"]}
    assert metrics["strategy_log_loss"]["value"] == pytest.approx(0.6931, abs=1e-4)
    assert metrics["design_ranking_discordance"]["value"] == 1  # p001 tied, t4 unpredicted
    assert model["mismatches_to_explain"]["contradicted_verdicts"] == ["t1"]
    assert all(m["status"] in ("missing", "not_eligible_synthetic_fixture") for m in metrics.values())
    assert model["groups_not_assessed"] == ["band=x", "band=y"]  # too few people to report

    again = study.run()
    assert again["locked_run_number"] == 2 and again["warnings"]


def measured(tmp_path, people=2, **registration_changes):
    """Labelled measured only to reach the eligibility gate. Still fixture numbers."""
    study = Study(tmp_path, source="measured", **registration_changes)
    ids = [f"t{i}" for i in range(1, people + 1)]
    for number, trial_id in enumerate(ids, 1):
        study.add(trial_id, f"p{number:03}", outcome="failed")
    return study, ids


def linked_arm(study, verdicts):
    return study.run(study.predict(verdicts))["models"]["linked_arm"]


def test_no_metric_is_eligible_until_the_ledger_is_vouched_for(tmp_path, monkeypatch):
    assert not SHIPPED_LEDGER_VOUCHED
    monkeypatch.setattr(ev, "LEDGER_VOUCHED", SHIPPED_LEDGER_VOUCHED)
    study, ids = measured(tmp_path, people=5)  # enough for a group to be reported
    report = study.run(study.predict(dict.fromkeys(ids, "fail")))
    assert report["ledger_vouched"] is False
    metric = report["models"]["linked_arm"]["metrics"]["false_feasible_rate"]
    assert metric["status"] == "not_eligible_ledger_not_vouched"
    group = report["models"]["linked_arm"]["groups"]["band=x"]["metrics"]["false_feasible_rate"]
    assert group["status"] == "not_eligible_ledger_not_vouched"
    assert "eligible" not in statuses(report)


def test_eligibility_uses_interval_and_budget(tmp_path):
    study, ids = measured(tmp_path)
    metrics = linked_arm(study, dict.fromkeys(ids, "fail"))["metrics"]
    assert metrics["false_feasible_rate"]["status"] == "eligible"
    # no errors among two people is not certainty: upper bound is about 0.66
    assert metrics["false_feasible_rate"]["interval_95"][1] == pytest.approx(0.6576, abs=1e-3)
    assert metrics["endpoint_error_m"]["status"] == "outside_error_budget"
    assert metrics["strategy_log_loss"]["status"] == "no_predeclared_budget"


def statuses(report):
    model = report["models"]["linked_arm"]
    groups = [g["metrics"] for g in model["groups"].values() if "metrics" in g]
    return {summary["status"] for part in (model["metrics"], *groups) for summary in part.values()}


def test_looking_again_with_other_predictions_cannot_make_a_metric_eligible(tmp_path):
    study, ids = measured(tmp_path)
    wrong = study.predict(dict.fromkeys(ids, "pass"))
    study.run(wrong)
    better = study.predict(dict.fromkeys(ids, "fail"))  # tuned after seeing the first look
    second = study.run(better)
    assert "eligible" not in statuses(second) and "not_eligible_split_reused" in statuses(second)


def test_repeating_a_run_exactly_keeps_its_status(tmp_path):
    study, ids = measured(tmp_path)
    predictions = study.predict(dict.fromkeys(ids, "fail"))
    first = study.run(predictions)
    assert "eligible" in statuses(first) and statuses(study.run(predictions)) == statuses(first)


def test_a_dry_run_counts_as_a_look(tmp_path):
    study, ids = measured(tmp_path)
    study.run()
    assert "eligible" not in statuses(study.run(study.predict(dict.fromkeys(ids, "fail"))))


def test_no_metric_is_eligible_after_a_deletion(tmp_path):
    study, ids = measured(tmp_path, people=3)
    delete_participant(study.data, study.ledger, "p003")  # the one a model would get wrong
    report = study.run(study.predict(dict.fromkeys(ids[:2], "fail")))
    assert "eligible" not in statuses(report) and "not_eligible_after_deletion" in statuses(report)


@pytest.mark.parametrize("change", [dict(outcome="refused"), dict(participant="p099", layout="b")])
def test_no_metric_is_eligible_after_a_trial_is_imported_again_differently(tmp_path, change):
    study, ids = measured(tmp_path, people=3)
    study.data = tmp_path / "second-folder"  # the same ledger, a fresh place to import into
    for number, trial_id in enumerate(ids[:2], 1):
        study.add(trial_id, f"p{number:03}", outcome="failed")
    study.add(ids[2], **{"participant": "p003", "outcome": "failed", **change})
    locked = [i for i in ids if "layout" not in change or i != ids[2]]
    report = study.run(study.predict(dict.fromkeys(locked, "fail")))
    assert "eligible" not in statuses(report) and "not_eligible_after_replacement" in statuses(report)
    assert any("replaced" in w for w in report["warnings"])


def test_abstaining_or_skipping_never_earns_eligibility(tmp_path):
    study, ids = measured(tmp_path, people=4)
    metrics = linked_arm(study, {"t1": "fail", "t2": "unknown", "t3": "unknown"})["metrics"]
    assert metrics["false_feasible_rate"]["value"] == 0
    assert metrics["false_feasible_rate"]["status"] != "eligible"
    assert metrics["abstention_rate"]["value"] == 0.75
    assert metrics["brier_score"]["status"] == "incomplete_coverage"


def trials(study, outcomes, band=lambda i: "x"):
    for i, outcome in enumerate(outcomes, 1):
        study.add(f"t{i}", f"p{i:03}", outcome=outcome, groups={"band": band(i)})


def test_selective_abstention_cannot_hide_false_feasibles(tmp_path):
    study = Study(tmp_path, source="measured",
                  error_budgets=[budget("abstention_rate", 0.9), budget("false_feasible_rate", 0.6)])
    trials(study, ["failed"] * 4 + ["completed"] * 8)
    verdicts = {f"t{i}": "unknown" if i <= 2 else "fail" if i <= 4 else "pass" for i in range(1, 13)}
    metric = linked_arm(study, verdicts)["metrics"]["false_feasible_rate"]
    assert (metric["value"], metric["worst_case"]) == (0, 0.5)
    assert metric["status"] == "outside_error_budget"


def test_failing_group_blocks_eligibility(tmp_path):
    study = Study(tmp_path, source="measured", error_budgets=[budget("false_feasible_rate", 0.6)])
    trials(study, ["failed"] * 12, band=lambda i: "x" if i > 5 else "y")
    verdicts = {f"t{i}": "pass" if i <= 3 else "fail" for i in range(1, 13)}
    metric = linked_arm(study, verdicts)["metrics"]["false_feasible_rate"]
    assert metric["status"] == "group_outside_error_budget"
    assert metric["failing_groups"] == ["band=y"]


def test_failing_group_blocks_even_with_too_few_people_for_a_bound(tmp_path):
    study = Study(tmp_path, source="measured",
                  error_budgets=[budget("false_feasible_rate", 0.7, min_participants=8)])
    trials(study, ["failed"] * 12, band=lambda i: "x" if i > 5 else "y")
    verdicts = {f"t{i}": "pass" if i <= 5 else "fail" for i in range(1, 13)}
    metric = linked_arm(study, verdicts)["metrics"]["false_feasible_rate"]
    assert metric["status"] == "group_outside_error_budget"
    assert metric["failing_groups"] == ["band=y"] and metric["groups_not_assessed"] == ["band=x"]


def test_one_design_pair_is_little_evidence(tmp_path):
    study = Study(tmp_path, source="measured",
                  error_budgets=[budget("design_ranking_discordance", 0.5)])
    for i in range(1, 9):
        study.add(f"a{i}", f"p{i:03}", "base", "failed")
        study.add(f"b{i}", f"p{i:03}", "lower", "completed")
    verdicts = {f"a{i}": "fail" for i in range(1, 9)} | {f"b{i}": "pass" for i in range(1, 9)}
    metric = linked_arm(study, verdicts)["metrics"]["design_ranking_discordance"]
    assert metric["value"] == 0 and metric["status"] == "outside_error_budget"


def false_feasible(study, verdicts):
    return linked_arm(study, verdicts)["metrics"]["false_feasible_rate"]


def test_group_the_model_skips_entirely_still_blocks(tmp_path):
    study = Study(tmp_path, source="measured",
                  error_budgets=[budget("false_feasible_rate", 0.7)])
    trials(study, ["failed"] * 12, band=lambda i: "x" if i > 5 else "y")
    verdicts = {f"t{i}": "unknown" if i <= 5 else "fail" for i in range(1, 13)}
    metric = false_feasible(study, verdicts)
    assert metric["value"] == 0
    assert metric["status"] != "eligible"
    assert metric.get("failing_groups", ["band=y"]) == ["band=y"]


@pytest.mark.parametrize("answer", ["pass", "unknown"])
def test_abstaining_cannot_drop_a_group_out_of_the_gate(tmp_path, answer):
    study = Study(tmp_path, source="measured", participant_splits={
        f"p{i:03}": "locked" for i in range(1, 41)},
        error_budgets=[budget("false_feasible_rate", 0.5, min_participants=10)])
    study.consent({f"p{i:03}": {"consented": True, "withdrawn": False} for i in range(1, 41)})
    trials(study, ["failed"] * 40, band=lambda i: "y" if i <= 10 else "x")
    verdicts = {f"t{i}": answer if i <= 3 else "fail" for i in range(1, 41)}
    metric = false_feasible(study, verdicts)
    assert metric["status"] == "group_outside_error_budget"
    assert metric["failing_groups"] == ["band=y"]


def test_disconnected_design_pairs_are_not_overcounted():
    disjoint = [("cell", f"a{i}", f"b{i}") for i in range(5)]
    assert ev.independent_comparisons(disjoint) == 5
    triangle = [("cell", "a", "b"), ("cell", "b", "c"), ("cell", "a", "c")]
    assert ev.independent_comparisons(triangle) == 2
    assert ev.independent_comparisons([("one", "a", "b"), ("two", "a", "b")]) == 2


def test_abstaining_is_never_better_than_being_wrong(tmp_path):
    study = Study(tmp_path, source="measured", error_budgets=[budget("false_feasible_rate", 0.5)])
    for i in range(1, 41):
        study.add(f"a{i}", "p001", outcome="failed")
    for i in range(2, 11):
        study.add(f"b{i}", f"p{i:03}", outcome="failed")
    right = {f"a{i}": "fail" for i in range(1, 41)} | {f"b{i}": "fail" for i in range(2, 11)}
    wrong = false_feasible(study, right | dict.fromkeys(("b2", "b3", "b4"), "pass"))
    skipped = false_feasible(study, right | dict.fromkeys(("b2", "b3", "b4"), "unknown"))
    assert wrong["status"] == skipped["status"] == "outside_error_budget"
    assert skipped["interval_95"][1] == wrong["interval_95"][1]


@pytest.mark.parametrize("designs, people, min_participants, status", [
    (2, 12, 2, "outside_error_budget"),  # one comparison
    (5, 12, 2, "outside_error_budget"),  # ten overlapping pairs are four comparisons
    (9, 12, 2, "eligible"),
    (9, 12, 13, "insufficient_sample"),
])
def test_ranking_evidence_is_independent_comparisons(tmp_path, monkeypatch, designs, people,
                                                     min_participants, status):
    monkeypatch.setattr(ev, "BOOTSTRAP_DRAWS", 50)  # only the Wilson bound matters here
    study = Study(tmp_path, source="measured", error_budgets=[
        budget("design_ranking_discordance", 0.35, min_participants)])
    verdicts = {}
    for p in range(1, people + 1):
        for d in range(designs):
            # design d is completed by the participants numbered above d
            done = p > d
            study.add(f"t{p}-{d}", f"p{p:03}", f"design{d}", "completed" if done else "failed")
            verdicts[f"t{p}-{d}"] = "pass" if done else "fail"
    path = study.predict(verdicts)
    predictions = json.loads(path.read_text())
    for item in predictions:  # predicted completion falls with the design number, as observed
        item["p_completion"] = 1 - int(item["trial_id"].split("-")[1]) / designs
    path.write_text(json.dumps(predictions))
    metric = study.run(path)["models"]["linked_arm"]["metrics"]["design_ranking_discordance"]
    assert (metric["value"], metric["status"]) == (0, status)


def test_ledger_holds_no_pseudonym(tmp_path):
    study = Study(tmp_path)
    study.add("t1", "p001")
    delete_participant(study.data, study.ledger, "p001")
    assert "p001" not in (study.ledger / "data.jsonl").read_text()


def test_failed_report_removal_keeps_trials_so_it_can_be_rerun(tmp_path):
    study = Study(tmp_path)
    path = study.add("t1", "p001")
    (tmp_path / "elsewhere").mkdir()
    (study.data / "reports").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        delete_participant(study.data, study.ledger, "p001")
    assert path.exists()


@pytest.mark.parametrize("name, message", [("p002__t1.json", "does not match its record"),
                                           (None, "appears twice")])
def test_renamed_or_copied_trial_files_are_refused(tmp_path, name, message):
    study = Study(tmp_path)
    path = study.add("t1")
    if name:
        path.rename(path.with_name(name))
    else:
        path.with_name("p002__t1.json").write_text(path.read_text())
    with pytest.raises(ValueError, match=message):
        study.run()


def test_lock_and_input_refusals(tmp_path):
    study = Study(tmp_path)
    with pytest.raises(ValueError, match="register"):
        ev.evaluate(study.registration, study.data, study.ledger, study.consents, [])
    study.add("t1")
    with pytest.raises(FileExistsError):
        ev.register(study.registration, study.ledger)
    with pytest.raises(ValueError, match="outside the locked split"):
        study.run(study.predict({"nope": "pass"}))
    study.registration.write_text(json.dumps(registration(stopping_rules=["changed"])))
    with pytest.raises(ValueError, match="changed"):
        study.run()


@pytest.mark.parametrize("tamper", ["drop", "edit", "add"])
def test_tampered_data_is_refused(tmp_path, tamper):
    study = Study(tmp_path)
    path = study.add("t1", outcome="failed")
    if tamper == "drop":
        path.unlink()
    elif tamper == "edit":
        path.write_text(path.read_text().replace('"failed"', '"completed"'))
    else:
        path.with_name("p002__t9.json").write_text(path.read_text())
    with pytest.raises(ValueError, match="ledger"):
        study.run()


def test_synthetic_data_cannot_be_relabelled_measured(tmp_path):
    study = Study(tmp_path)
    study.add("t1")
    study.registration.write_text(json.dumps(registration("measured")))
    study.ledger = tmp_path / "second-ledger"
    study.lock()
    (study.ledger / "data.jsonl").write_text((tmp_path / "ledger" / "data.jsonl").read_text())
    with pytest.raises(ValueError, match="different registration"):
        study.run()


def test_no_data_reports_missing(tmp_path):
    report = Study(tmp_path).run()
    assert report["trials"]["locked"] == 0 and "missing" in report["warnings"][0]
    assert all(m == {"status": "missing"} for m in report["models"].values())


def test_withdrawal_blocks_evaluation_until_deleted(tmp_path):
    study = Study(tmp_path)
    study.add("t1", "p001")
    study.add("t2", "p002")
    study.run()
    study.consent({"p001": {"consented": True, "withdrawn": True},
                   "p002": {"consented": True, "withdrawn": False}})
    with pytest.raises(ValueError, match="consent"):
        study.run()
    assert delete_participant(study.data, study.ledger, "p001") == 1
    assert not (study.data / "reports").exists()
    assert [p.name for p in study.data.glob("trials/*")] == ["p002__t2.json"]
    assert any("deleted" in w for w in study.run()["warnings"])
    with pytest.raises(ValueError, match="nothing to delete"):
        delete_participant(study.data, study.ledger, "p001")


def test_sample_size():
    assert ev.participants_needed(pilot_sd=0.02, half_width=0.01) == 16


def test_command_line_register_import_run_delete(tmp_path, capsys):
    study = Study(tmp_path)
    reg, ledger, data = map(str, (study.registration, study.ledger, study.data))
    ev.main(["register", reg, ledger])
    study.add("t1")  # writes the export folder; delete that copy to import via the CLI
    delete = ["delete", data, ledger, "p001"]
    ingest.main(delete)
    ingest.main(["import", str(tmp_path / "export-t1"), "--registration", reg,
                 "--consents", str(study.consents), "--out", data, "--ledger", ledger])
    capsys.readouterr()
    ev.main(["run", reg, data, ledger, str(study.consents), str(study.predict({"t1": "pass"}))])
    assert json.loads(capsys.readouterr().out)["trials"]["locked"] == 1
    ingest.main(delete)
    assert "removed 1 trials" in capsys.readouterr().out


def test_predicted_wrist_uses_the_named_actor_and_every_timestamp(tmp_path):
    observed = MeasuredTrial.model_validate_json(Study(tmp_path).add("t1").read_bytes())
    pose = {"translation": [0, 0, 0], "rotation": [0, 0, 0, 1]}
    raw = {"schema": "human-sim.trajectory.v1", "trial_key": "fixture",
           "samples": [{"t": t, "roots": {"actor": pose, "other": pose},
                        "landmarks": {"actor/right_wrist": [0.1 * t, 1, 0.02],
                                      "other/right_wrist": [9, 9, 9]}}
                       for t in (0.0, 0.2, 1.0)]}
    trajectory = Trajectory.model_validate_json(json.dumps(raw))
    wrist = Series.from_right_wrist(trajectory, "actor")
    assert wrist.t == (0.0, 0.2, 1.0)
    assert wrist.xyz[1] == pytest.approx((0.02, 1, 0.02))
    prediction = Prediction(model="linked_arm", model_digest="fixture", trial_id="t1",
                            verdict="pass", wrist_m=wrist)
    assert ev.score(observed, prediction)["trajectory_error_m"] == pytest.approx(0.02)

    del raw["samples"][1]["landmarks"]["actor/right_wrist"]
    with pytest.raises(ValueError, match="incomplete wrist"):
        Series.from_right_wrist(Trajectory.model_validate_json(json.dumps(raw)), "actor")


def test_one_capture_cannot_count_as_two_participants(tmp_path):
    study = Study(tmp_path)
    study.add("t1", participant="p001", capture="one")
    with pytest.raises(ValueError, match="already imported"):
        study.add("t2", participant="p002", capture="one")


def test_a_resaved_capture_is_still_the_same_capture(tmp_path):
    study = Study(tmp_path)
    study.add("t1", participant="p001", capture="one")
    with pytest.raises(ValueError, match="already imported"):
        study.add("t2", participant="p002", capture="one",
                  csv="time_ms,X,Y,Z\r\n1000,0,1000,0\r\n2000,100,1000,0\r\n\r\n")


@pytest.mark.parametrize("csv,sync,columns,time", [
    ("time_ms,X,Y,Z\n5000,0,1000,0\n6000,100,1000,0\n", 5000, "mm", "ms"),
    ("time_ms,X,Y,Z\n1,0,1,0\n2,0.1,1,0\n", 1, "m", "s"),
])
def test_a_reexported_capture_is_still_the_same_capture(tmp_path, csv, sync, columns, time):
    study = Study(tmp_path)
    study.add("t1", participant="p001", capture="one")
    stream = {"instrument": "mocap", "file": "mocap.csv", "sync_event": sync,
              "time": ["time_ms", time],
              "columns": {a: [f"wrist_{a.lower()}", columns] for a in "XYZ"}}
    with pytest.raises(ValueError, match="already imported"):
        study.add("t2", participant="p002", capture="one", streams=[stream],
                  csv=csv)
