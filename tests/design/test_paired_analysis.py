import json
from pathlib import Path

import pytest
from analysis_fixtures import ledger, study

from studies.analysis import Ledger, Result, Study, TrialKey, compare, summarize

EXPECTED = json.loads((Path(__file__).parents[2] / "docs/human-sim/expected.json").read_text())


def kitchen(variant):
    """The supplied diagnostic's classifications, used here as a one-body fixture."""
    row = EXPECTED[variant]
    status = "pass" if row["reach"] == row["sight"] == "pass" else "fail"
    return ledger(study(1), [status], design=variant)


def test_kitchen_diagnostic_transitions():
    lowered = compare(kitchen("base"), kitchen("lower"))
    assert lowered["change"]["lower"] == lowered["change"]["upper"] == 1
    assert lowered["verdict"] == "no_regression"
    assert lowered["transitions"]["fail"]["pass"]["count"] == 1
    assert lowered["sampling_interval"] is None  # one body says nothing about sampling
    screened = compare(kitchen("lower"), kitchen("screen"))
    assert screened["verdict"] == "regression"
    assert screened["change"]["lost"] == 1


def test_missing_and_failed_jobs_stay_in_the_denominator():
    summary = summarize(ledger(study(5), ["pass", "fail", "unknown", "error", None]))
    assert summary["assigned"] == 5
    assert summary["mass"] == {"pass": 0.2, "fail": 0.2, "unknown": 0.2, "error": 0.4}
    assert summary["feasible_bounds"] == (0.2, 0.8)
    assert not summary["publishable"]
    s = study(2)
    assert compare(ledger(s, ["pass", "pass"]), ledger(s, ["pass", None], "b"))["verdict"] == "error"


def test_unknown_is_bounded_and_identical_evidence_is_no_change():
    s = study(2)
    a = ledger(s, ["unknown", "unknown"])
    fresh = compare(a, ledger(s, ["unknown", "unknown"], "b"))
    assert (fresh["change"]["lower"], fresh["change"]["upper"]) == (-1, 1)
    assert fresh["verdict"] == "unresolved"
    cached = compare(a, a)
    assert (cached["change"]["lower"], cached["change"]["upper"]) == (0, 0)
    assert cached["verdict"] == "no_regression"


def test_identical_evidence_with_different_status_is_rejected():
    s = study(1)
    key = s.trials[0].key
    make = lambda status: Ledger(study=s, design=status, revision="r",
                                 results=(Result(key=key, status=status, evidence="same"),))
    with pytest.raises(ValueError, match="identical evidence"):
        compare(make("pass"), make("fail"))


def test_a_net_gain_that_harms_a_group_is_still_a_regression():
    s = study(4, groups=["short", "short", "short", "long"])
    result = compare(ledger(s, ["fail", "fail", "fail", "pass"]),
                     ledger(s, ["pass", "pass", "pass", "fail"], "b"))
    assert result["change"]["lower"] == 0.5
    assert result["groups"]["arm=long"]["lower"] == -1
    assert result["groups"]["arm=short"]["lower"] == 1
    assert result["verdict"] == "regression"
    cells = [cell for row in result["transitions"].values() for cell in row.values()]
    assert len(cells) == 16 and sum(c["count"] for c in cells) == 4
    json.dumps(result)  # reports consume this


def test_bootstrap_resamples_clusters_and_is_reproducible():
    s = study(6, draws=3)
    a = ledger(s, ["fail"] * 18)
    b = ledger(s, ["pass"] * 9 + ["fail"] * 9, "b")
    first = compare(a, b, seed=1)
    assert first == compare(a, b, seed=1)
    assert first["change"]["clusters"] == 6 and first["change"]["trials"] == 18
    low, high = first["sampling_interval"]["lower"]
    assert 0 <= low < 0.5 < high <= 1
    everyone = compare(a, ledger(s, ["pass"] * 18, "c"), seed=1)
    assert everyone["sampling_interval"]["lower"] == (1, 1)


def test_only_one_frozen_study_can_be_paired():
    with pytest.raises(ValueError, match="different frozen studies"):
        compare(ledger(study(2), ["pass"] * 2), ledger(study(2, seed=1), ["pass"] * 2))
    s = study(4, groups=["a", "a", "b", "b"])
    flipped = Study(**{**dict(s), "trials": s.trials[::-1]})
    assert s.digest == flipped.digest
    # the same outcomes listed in another order must still pair body with body
    a = ledger(s, ["pass", "pass", "fail", "fail"])
    b = ledger(flipped, ["pass", "pass", "fail", "fail"], "b")  # p3 and p2 now pass
    result = compare(a, b)
    assert result["change"]["lost"] == 0.5 and result["groups"]["arm=a"]["lower"] == -1


def test_unassigned_duplicate_and_unevidenced_results_are_rejected():
    s = study(1)
    stray = Result(key=TrialKey(participant="x", task="t", policy="standing", draw=0), status="unknown")
    with pytest.raises(ValueError, match="unassigned"):
        Ledger(study=s, design="base", revision="r", results=(stray,))
    with pytest.raises(ValueError, match="duplicate"):
        Study(**{**dict(s), "trials": s.trials * 2})
    with pytest.raises(ValueError, match="requires evidence"):
        Result(key=s.trials[0].key, status="pass")


def test_bootstrap_uses_trial_weights():
    s = study(2, weights=[9.0, 1.0])
    result = compare(ledger(s, ["fail", "fail"]), ledger(s, ["pass", "fail"], "b"))
    assert result["change"]["lower"] == 0.9
    # resamples are all-first (1), mixed (0.9) or all-second (0); unweighted would give 0.5
    assert result["sampling_interval"]["lower"] == (0, 1)
    values = compare(ledger(s, ["fail", "fail"]), ledger(s, ["pass", "fail"], "b"), level=0.2)
    assert values["sampling_interval"]["lower"] == (0.9, 0.9)


def test_split_clusters_and_colliding_group_labels_are_rejected():
    s = study(1, draws=2)
    split = (s.trials[0], s.trials[1].model_copy(update={"cluster": "other"}))
    with pytest.raises(ValueError, match="more than one cluster"):
        Study(**{**dict(s), "trials": split})
    with pytest.raises(ValueError, match="cannot contain"):
        type(s.trials[0])(**{**dict(s.trials[0]), "groups": (("a=b", "c"),)})
