"""The evaluator here is a FIXTURE: body i passes once the shelf drops by needs(i)."""

import json
from pathlib import Path

import pytest
from analysis_fixtures import ledger, study

from contracts.inputs import Experiment
from design import CostModel, DesignSpace, Variable, export_patch, increments, optimize

ROOT = Path(__file__).parents[2]
EXPERIMENT = Experiment.model_validate_json((ROOT / "docs/human-sim/experiment.json").read_text())
SPACE = DesignSpace(variables=(
    Variable(name="shelf.top_y", element="shelf", values=increments(-0.15, 0, 0.05), impacted=("cup",)),
    Variable(name="door.hinge_side", element="door", values=("left", "right"), original="left"),
    Variable(name="counter.depth", element="counter", locked=True),
))
FLAT = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 0.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 0.0, 0.0)))
PRICED = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 1000.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 400.0, 0.0)))
SEARCH = study(8)
HOLDOUT = study(8, seed=9083, prefix="h")


def outcomes(edits, s):
    values = dict(edits)
    drop = -values.get("shelf.top_y", 0.0)
    mirrored = values.get("door.hinge_side") == "right"
    return ["pass" if drop >= (i % 4) * 0.05 - 1e-9 and not mirrored else "fail"
            for i in range(len(s.trials))]


def evaluate(design, edits, s):
    return ledger(s, outcomes(edits, s), design, effort=[30.0 + 100 * dict(edits).get("shelf.top_y", 0)] * len(s.trials))


def confirm(design, edits, s, nuisance):
    return evaluate(design, edits, s)


def passing_checks(edits):
    return dict.fromkeys(("valid_assembly", "preserve_storage", "fixed_structure"), "pass")


def run(**overrides):
    options = dict(check=passing_checks, cost_model=FLAT, holdout=HOLDOUT, confirm=confirm, replicates=200)
    options.update(overrides)
    return optimize(EXPERIMENT, SPACE, SEARCH, options.pop("evaluate", evaluate), **options)


def candidate(result, design):
    return next(c for c in result["candidates"] if c["id"] == design)


def test_recommends_the_dominating_edit_after_holdout_confirmation():
    result = run()
    assert result["decision"] == "recommend", result["reasons"]
    assert result["recommended"] == "shelf.top_y=-0.15"
    best = candidate(result, result["recommended"])
    assert best["comparison"]["change"]["lower"] == 0.75
    assert set(best["confirmations"]) == {"nominal", "stance", "friction", "load", "geometry"}
    assert best["objectives"]["effort"] == pytest.approx(-15)
    assert best["metric_support"] == {"effort": 2, "time": 0}
    assert result["unavailable_objectives"] == ["time"]  # never reported by the fixture
    assert not result["exhaustive"]  # the experiment declares variables this space lacks
    assert "shelf.depth" in result["unsearched_variables"]
    json.dumps(result)


def test_cost_against_completion_is_shown_as_a_tradeoff():
    result = run(cost_model=PRICED)
    assert result["decision"] == "tradeoffs" and result["recommended"] is None
    assert {"base", "shelf.top_y=-0.05", "shelf.top_y=-0.15"} <= set(result["front"])
    assert candidate(result, "cup.rest_z=+0.1")["constraints"]["within_budget"] == "pass"


@pytest.mark.parametrize("override,reason", [
    (dict(cost_model=None), "no candidate"),
    (dict(check=None), "no candidate"),
    (dict(holdout=None), "held-out"),
    (dict(confirm=None), "held-out"),
])
def test_abstains_when_evidence_is_missing(override, reason):
    result = run(**override)
    assert result["decision"] == "abstain" and result["recommended"] is None
    assert any(reason in r for r in result["reasons"])


def test_over_budget_candidates_never_reach_the_front():
    result = run(cost_model=CostModel(currency="USD", budget=120.0, rates=PRICED.rates))
    over = candidate(result, "shelf.top_y=-0.15")
    assert over["constraints"]["within_budget"] == "fail" and not over["on_front"]


def test_an_execution_error_blocks_the_recommendation():
    def flaky(design, edits, s):
        statuses = outcomes(edits, s)
        if design == "door.hinge_side=right":
            statuses[0] = None
        return ledger(s, statuses, design)

    result = run(evaluate=flaky)
    assert result["decision"] == "abstain"
    assert any("errors block" in r for r in result["reasons"])


def test_a_gain_that_fails_to_hold_out_under_a_nuisance_is_not_recommended():
    def slippery(design, edits, s, nuisance):
        return ledger(s, outcomes(() if nuisance == "friction" else edits, s), design)

    result = run(confirm=slippery)
    assert result["decision"] == "abstain"
    assert any("under friction" in r for r in result["reasons"])


def test_search_and_holdout_bodies_must_be_disjoint():
    with pytest.raises(ValueError, match="overlap"):
        run(holdout=study(8, seed=9083))
    with pytest.raises(ValueError, match="holdout seed"):
        run(holdout=study(8, seed=1, prefix="h"))


def test_evaluator_must_answer_for_the_frozen_study():
    with pytest.raises(ValueError, match="another study"):
        run(evaluate=lambda design, edits, s: ledger(study(2), ["pass"] * 2, design))


def test_budgeted_search_finds_the_edit_without_claiming_exhaustion():
    calls = []

    def counted(design, edits, s):
        calls.append(design)
        return evaluate(design, edits, s)

    result = run(evaluate=counted, max_candidates=6)
    assert not result["exhaustive"]
    assert result["recommended"] == "shelf.top_y=-0.15"
    assert len(calls) == len(set(calls))  # cached, never evaluated twice
    # 3 declared designs plus at most 6 searched
    assert len(calls) <= 9


def test_admissible_screen_skips_work_and_is_audited():
    calls = []

    def counted(design, edits, s):
        calls.append(design)
        return evaluate(design, edits, s)

    def screen(edits):
        return [t.key for t in SEARCH.trials] if dict(edits).get("door.hinge_side") == "right" else []

    result = run(evaluate=counted, screen=screen)
    assert result["screen_valid"] and result["recommended"] == "shelf.top_y=-0.15"
    assert len(result["screened_out"]) == 3 and result["screen_audit_sample"] == 1
    assert sum("hinge_side=right" in c for c in calls) == 1


def test_a_false_exclusion_bound_is_caught_by_the_audit():
    def lying(edits):
        return [t.key for t in SEARCH.trials] if edits else []

    result = run(screen=lying)
    assert not result["screen_valid"] and result["decision"] == "abstain"
    assert result["screened_out"] == {}  # everything was then evaluated


def test_patch_is_reviewable_reversible_and_unapplied():
    result = run()
    patch = export_patch(result, "shelf.top_y=-0.15", SPACE)
    assert patch["base_digest"] == "rev-base"
    assert patch["edits"] == [("shelf.top_y", -0.15)]
    assert patch["reverse_edits"] == [("shelf.top_y", 0.15)]
    assert patch["impacted_ids"] == ["cup", "shelf"]
    assert patch["status"] == "unapplied" and patch["reimport_digest"] is None
    assert patch["recommended"] and patch["evidence"]
    hinge = export_patch(result, "door.hinge_side=right", SPACE)
    assert hinge["reverse_edits"] == [("door.hinge_side", "left")]
    assert not hinge["recommended"] and hinge["unresolved_impacts"] == ["door.hinge_side"]
    with pytest.raises(ValueError):
        export_patch(result, "base", SPACE)


def test_locked_and_undeclared_variables_are_refused():
    with pytest.raises(ValueError, match="locked"):
        SPACE.edits({"counter.depth": 0.1})
    rogue = DesignSpace(variables=(Variable(name="wall.load", element="wall", values=(0.1,)),))
    with pytest.raises(ValueError, match="not declared"):
        optimize(EXPERIMENT, rogue, SEARCH, evaluate)
    assert increments(-0.1, 0.05, 0.05) == (-0.1, -0.05, 0.0, 0.05)
