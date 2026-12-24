"""The simulated answer of design.optimize. The evaluator is a FIXTURE: statuses are made up."""
import json

import pytest
from test_design_search import (BASE_SCENE, EXPERIMENT, FLAT, HOLDOUT, NUISANCE_VALUES, SEARCH,
                                SPACE, compiler, deltas, outcomes, passing_checks, records, sized)

from contracts.records import (NOT_ASSESSED, SIMULATED_LABEL, SIMULATED_SCOPE, Check, Outcome,
                               outcome_reference)
from design import export_patch, optimize
from studies.analysis.ledger import assigned

SAID = [SIMULATED_LABEL, *(f"not_assessed:{n}" for n in NOT_ASSESSED)]
ASSUMED = ["assumption:synthetic fact", "published:synthetic value"]
SIMULATED = dict(validation_scope=SIMULATED_SCOPE, fidelity="simulated_reduced_body")
BEST = "shelf.top_y=-0.15"


def made(trial, status, reasons):
    """FIXTURE outcome with a made-up status, bound to its real trial."""
    check = {"schema": "human-sim.check.v1", "predicate": "fixture", "scope": SIMULATED_SCOPE,
             "interval": [0, 0], "measured": None, "threshold": None, "units": "boolean",
             "margin": None, "involved_ids": [], "evidence": None, "status": "unknown",
             "reason": "fixture"}
    checked = Check.model_validate_json(json.dumps(check)).model_copy(update={"status": status})
    cited = outcome_reference(trial.trial_key, status, [checked], [], reasons=reasons)
    check.update(evidence=cited, status=status)
    return Outcome.model_validate_json(json.dumps({
        "schema": "human-sim.outcome.v1", "trial": trial.model_dump(mode="json"),
        "trial_key": trial.trial_key, "status": status, "attempts": [],
        "witness": cited if status == "pass" else None,
        "certificate": cited if status == "fail" else None, "reasons": reasons,
        "checks": [check], "elapsed_s": None, "resources": {}, "validation": None}))


def source(status_of, said=SAID):
    """`status_of(edits, i)` for the i-th trial of a batch."""
    def evaluate(trials):
        edits = deltas(trials[0], SPACE)
        return [made(t, status_of(edits, i), [*ASSUMED, *said]) for i, t in enumerate(trials)]

    return evaluate


def winner(edits, i):
    drop = -dict(edits).get("shelf.top_y", 0.0)
    return "pass" if drop >= (i % 4) * 0.05 - 1e-9 and dict(edits).get("door.hinge_side") is None \
        else "fail"


def run(evaluate, scope=SIMULATED, experiment=EXPERIMENT, **options):
    return optimize(experiment, SPACE, records(SEARCH, **scope), evaluate, compiler(SPACE),
                    check=passing_checks, cost_model=FLAT,
                    holdout=records(HOLDOUT, "holdout", **scope), confirm=evaluate,
                    nuisances=NUISANCE_VALUES, replicates=50, **options)


@pytest.mark.parametrize("named", [False, True])
def test_a_clear_winner_is_only_ever_the_simulated_recommendation(monkeypatch, named):
    monkeypatch.setattr("design.search.NAME_DESIGNS", named)
    result = run(source(winner))
    verdict = result["simulated"]
    assert verdict["recommended"] == BEST and BEST in verdict["confirmed"]
    assert verdict["label"] == SIMULATED_LABEL and verdict["not_assessed"] == list(NOT_ASSESSED)
    assert verdict["assumptions"] == sorted(ASSUMED)
    assert result["recommended"] is None and result["best_candidate"] is None
    assert result["confirmed"] == [] and result["decision"] == "abstain"
    assert any("no physical evidence" in r for r in result["reasons"])

    preview = export_patch(result, BEST, SPACE)["review"]
    assert preview["recommended"] is False
    assert preview["simulated"] == {
        "label": SIMULATED_LABEL, "recommended": True,
        "assumptions": sorted(ASSUMED), "not_assessed": list(NOT_ASSESSED),
        "reasons": verdict["reasons"]}
    other = export_patch(result, "shelf.top_y=-0.05", SPACE)["review"]
    assert other["simulated"]["recommended"] is False


def test_mostly_unknown_recommends_nothing_and_says_why():
    def mostly(edits, i):
        return "pass" if edits and i % 4 == 0 else "unknown"

    result = run(source(mostly))
    verdict = result["simulated"]
    assert verdict["recommended"] is None and verdict["confirmed"] == []
    assert any("no candidate has a positive conservative improvement" in r
               for r in verdict["reasons"])
    assert export_patch(result, BEST, SPACE)["review"]["simulated"]["reasons"] == verdict["reasons"]


@pytest.mark.parametrize("status", ["pass", "fail"])
def test_a_decision_that_does_not_say_what_it_left_out_is_refused(status):
    with pytest.raises(ValueError, match="what it did not assess"):
        run(source(lambda edits, i: status, said=[SIMULATED_LABEL]))


def test_other_scopes_have_no_simulated_answer():
    result = run(source(winner), scope={})
    assert result["simulated"] is None
    assert "simulated" not in export_patch(result, BEST, SPACE)["review"]


def broken_base(edits, i):
    return "error" if not edits and i == 0 else winner(edits, i)


def everywhere(edits):
    """A screen claiming every trial of every edit fails, which the passes contradict."""
    return [assigned(t).key for t in records(SEARCH, **SIMULATED)] if edits else []


@pytest.mark.parametrize("status_of,options,reason", [
    (winner, dict(experiment=sized(4, 1000)), "too few held-out bodies"),
    (broken_base, {}, "execution errors"),
    (winner, dict(screen=everywhere), "screening bound was contradicted"),
])
def test_a_study_that_may_not_recommend_confirms_nothing(status_of, options, reason):
    result = run(source(status_of), **options)
    verdict = result["simulated"]
    assert verdict["recommended"] is None and verdict["confirmed"] == []
    assert any(reason in r for r in verdict["reasons"])
    assert any(c["confirmations"] for c in result["candidates"])  # some finalist did confirm
