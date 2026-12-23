"""The evaluator here is a FIXTURE: body i passes once the shelf drops by needs(i)."""

import json
from pathlib import Path

import pytest
from analysis_fixtures import ledger, study

from contracts.inputs import Experiment
from contracts.records import Patch
from design import CostModel, DesignSpace, Variable, export_patch, increments, optimize
from studies.analysis import Study, compare

ROOT = Path(__file__).parents[2]
DECLARED = Experiment.model_validate_json((ROOT / "docs/human-sim/experiment.json").read_text())


def sized(identities, holdout):
    population = DECLARED.population.model_copy(update={
        "identities": identities, "holdout_identities": holdout})
    return DECLARED.model_copy(update={"population": population})


# the supplied experiment declares 1,000 identities; fixtures use 4 per policy
EXPERIMENT = sized(4, 4)
SPACE = DesignSpace(variables=(
    Variable(name="shelf.top_y", element="shelf", values=increments(-0.15, 0, 0.05),
             original=1.65, impacted=("cup",)),
    Variable(name="door.hinge_side", element="door", values=("left", "right"), original="left"),
    Variable(name="counter.depth", element="counter", locked=True),
), base_revision="rev-base")
FLAT = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 0.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 0.0, 0.0)))
PRICED = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 1000.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 400.0, 0.0)))
POLICIES = ("standing", "seated")
SEARCH = study(8, policies=POLICIES)
HOLDOUT = study(8, seed=9083, prefix="h", policies=POLICIES)


@pytest.fixture(autouse=True)
def name_designs(monkeypatch):
    """The naming logic stays tested although it is switched off for real callers."""
    monkeypatch.setattr("design.search.NAME_DESIGNS", True)


def outcomes(edits, s):
    values = dict(edits)
    drop = -values.get("shelf.top_y", 0.0)
    mirrored = values.get("door.hinge_side") == "right"
    return ["pass" if drop >= (i % 4) * 0.05 - 1e-9 and not mirrored else "fail"
            for i in range(len(s.trials))]


def evaluate(design, edits, s, variant=""):
    effort = [30.0 + 100 * dict(edits).get("shelf.top_y", 0)] * len(s.trials)
    return ledger(s, outcomes(edits, s), design, variant=variant, effort=effort)


def confirm(design, edits, s, nuisance):
    return evaluate(design, edits, s, nuisance)


def passing_checks(edits):
    return dict.fromkeys(("valid_assembly", "preserve_storage", "fixed_structure"), "pass")


def run(**overrides):
    options = dict(check=passing_checks, cost_model=FLAT, holdout=HOLDOUT, confirm=confirm, replicates=200)
    options.update(overrides)
    return optimize(EXPERIMENT, SPACE, SEARCH, options.pop("evaluate", evaluate), **options)


def candidate(result, design):
    return next(c for c in result["candidates"] if c["id"] == design)


def test_ranks_the_dominating_fixture_edit_but_withholds_recommendation():
    result = run()
    assert result["decision"] == "abstain" and result["recommended"] is None
    assert any("independent verification" in reason for reason in result["reasons"])
    assert result["best_candidate"] == "shelf.top_y=-0.15"
    best = candidate(result, result["best_candidate"])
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
    over = next(c for c in result["rejected"] if c["id"] == "shelf.top_y=-0.15")
    assert over["constraints"]["within_budget"] == "fail"
    assert over["id"] not in [c["id"] for c in result["candidates"]]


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
        return ledger(s, outcomes(() if nuisance == "friction" else edits, s), design, variant=nuisance)

    result = run(confirm=slippery)
    assert result["decision"] == "abstain"
    assert any("under friction" in r for r in result["reasons"])


def test_search_and_holdout_bodies_must_be_disjoint():
    with pytest.raises(ValueError, match="overlap"):
        run(holdout=study(8, seed=9083, policies=POLICIES))
    with pytest.raises(ValueError, match="holdout seed"):
        run(holdout=study(8, seed=1, prefix="h", policies=POLICIES))


def test_evaluator_must_answer_for_the_frozen_study():
    with pytest.raises(ValueError, match="another study"):
        run(evaluate=lambda design, edits, s: ledger(study(2, policies=POLICIES), ["pass"] * 2, design))


def test_budgeted_search_finds_an_undeclared_edit_without_claiming_exhaustion():
    fine = DesignSpace(variables=(
        Variable(name="shelf.top_y", element="shelf", values=increments(-0.3, 0, 0.05)),
        Variable(name="door.hinge_side", element="door", values=("left", "right"), original="left"),
    ))
    needs_25cm = lambda edits, s: ["pass" if -dict(edits).get("shelf.top_y", 0) >= 0.25 - 1e-9 else "fail"
                                   for _ in s.trials]
    calls = []

    def counted(design, edits, s, variant=""):
        calls.append(design)
        return ledger(s, needs_25cm(edits, s), design, variant=variant)

    result = optimize(EXPERIMENT, fine, SEARCH, counted, check=passing_checks, cost_model=FLAT,
                      max_candidates=10, replicates=50)
    assert "shelf.top_y=-0.25" in result["front"] or "shelf.top_y=-0.3" in result["front"]
    assert not result["exhaustive"]
    assert len(calls) == len(set(calls)) <= 13  # 3 declared plus at most 10 searched, none twice


def test_admissible_screen_skips_work_and_is_audited():
    calls = []

    def counted(design, edits, s):
        calls.append(design)
        return evaluate(design, edits, s)

    def screen(edits):
        return [t.key for t in SEARCH.trials] if dict(edits).get("door.hinge_side") == "right" else []

    result = run(evaluate=counted, screen=screen)
    assert result["screen_valid"] and result["best_candidate"] == "shelf.top_y=-0.15"
    assert len(result["screened_out"]) == 3 and result["screen_audit_sample"] == 1
    assert sum("hinge_side=right" in c for c in calls) == 1


def test_a_false_exclusion_bound_is_caught_by_the_audit():
    def lying(edits):
        return [t.key for t in SEARCH.trials] if edits else []

    result = run(screen=lying)
    assert not result["screen_valid"] and result["decision"] == "abstain"
    assert result["screened_out"] == {}  # everything was then evaluated


def test_patch_matches_the_shared_contract_and_is_reversible():
    result = run()
    exported = export_patch(result, "shelf.top_y=-0.15", SPACE)
    patch, review = exported["patch"], exported["review"]
    assert Patch.model_validate_json(patch.model_dump_json()) == patch
    assert patch.base_digest == "rev-base"
    assert patch.edits == {"shelf.top_y": 1.5} and patch.reverse_edits == {"shelf.top_y": 1.65}
    assert patch.impacted_ids == ("cup", "shelf") and patch.reimport_digest is None
    assert "within_budget" in patch.constraints and patch.evidence
    assert review["status"] == "unapplied" and not review["recommended"]
    assert review["instructions"] == ["shelf: change by -0.15 m (shelf.top_y)"]

    hinge = export_patch(result, "door.hinge_side=right", SPACE)
    assert hinge["patch"].reverse_edits == {"door.hinge_side": "left"}
    assert not hinge["review"]["recommended"]
    assert hinge["review"]["unresolved_impacts"] == ["door.hinge_side"]
    with pytest.raises(ValueError):
        export_patch(result, "base", SPACE)


def test_no_patch_is_written_without_the_original_value():
    exported = export_patch(run(), "cup.rest_z=+0.1", SPACE)
    assert exported["patch"] is None and "cup.rest_z" in exported["review"]["patch_withheld"]


def test_locked_and_undeclared_variables_are_refused():
    with pytest.raises(ValueError, match="locked"):
        SPACE.edits({"counter.depth": 0.1})
    rogue = DesignSpace(variables=(Variable(name="wall.load", element="wall", values=(0.1,)),))
    with pytest.raises(ValueError, match="not declared"):
        optimize(EXPERIMENT, rogue, SEARCH, evaluate)
    assert increments(-0.1, 0.05, 0.05) == (-0.1, -0.05, 0.0, 0.05)


def test_a_partial_enumeration_is_not_exhaustive_and_a_full_one_is():
    every = tuple(Variable(name=n, element=n, values=(0.05,)) for n in EXPERIMENT.search.variables)
    full = optimize(EXPERIMENT, DesignSpace(variables=every), SEARCH, evaluate, replicates=20)
    assert full["exhaustive"] and full["unsearched_variables"] == []
    assert not run()["exhaustive"]


def test_a_design_outside_declared_bounds_is_shown_but_never_recommended():
    tight = DesignSpace(variables=(
        Variable(name="shelf.top_y", element="shelf", values=increments(-0.08, 0, 0.04)),))
    result = optimize(EXPERIMENT, tight, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=HOLDOUT, confirm=confirm, replicates=50)
    outside = candidate(result, "shelf.top_y=-0.15")  # the declared design "lower"
    assert not outside["within_space"] and outside["confirmations"] == {}
    assert result["best_candidate"] != "shelf.top_y=-0.15"


def test_a_finalist_limit_cannot_hide_a_tradeoff():
    result = run(cost_model=PRICED, max_finalists=1)
    assert result["decision"] == "tradeoffs" and result["recommended"] is None


def test_only_front_candidates_are_confirmed():
    result = run()
    assert candidate(result, "shelf.top_y=-0.05")["confirmations"] == {}


def test_a_gain_that_harms_a_group_is_not_recommended():
    groups = ["short"] * 6 + ["long"] * 2
    search = study(8, groups=groups, policies=POLICIES)
    holdout = study(8, seed=9083, prefix="h", groups=groups, policies=POLICIES)

    def lopsided(design, edits, s, variant=""):
        if edits:
            statuses = ["pass"] * 6 + ["fail"] * 2
        else:
            statuses = ["fail"] * 6 + ["pass"] * 2
        return ledger(s, statuses, design, variant=variant)

    def attempt(**options):
        experiment = EXPERIMENT.model_copy(update={"search": EXPERIMENT.search.model_copy(update=options)})
        return optimize(experiment, SPACE, search, lopsided, check=passing_checks, cost_model=FLAT,
                        holdout=holdout, confirm=lopsided, replicates=50)

    strict = attempt()
    assert strict["decision"] == "abstain" and strict["confirmed"] == []
    assert not any(c["confirmations"] for c in strict["candidates"])
    assert attempt(max_group_loss=1.0)["confirmed"]


def test_the_group_limit_also_applies_to_held_out_bodies():
    groups = ["short"] * 6 + ["long"] * 2
    search = study(8, groups=groups, policies=POLICIES)
    holdout = study(8, seed=9083, prefix="h", groups=groups, policies=POLICIES)

    def heldout_harm(design, edits, s, nuisance):
        statuses = ["pass"] * 6 + ["fail"] * 2 if edits else ["fail"] * 6 + ["pass"] * 2
        return ledger(s, statuses, design, variant=nuisance)

    result = optimize(EXPERIMENT, SPACE, search, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=holdout, confirm=heldout_harm, replicates=50)
    assert result["decision"] == "abstain"
    assert any("group loss limit" in r for r in result["reasons"])


@pytest.mark.parametrize("where", ["search", "holdout"])
def test_unresolved_outcomes_are_not_an_improvement(where):
    def vague(design, edits, s, variant=""):
        statuses = ["unknown"] * 8 if edits else outcomes(edits, s)
        return ledger(s, statuses, design, variant=variant)

    result = run(**({"evaluate": vague} if where == "search" else {"confirm": vague}))
    assert result["decision"] == "abstain" and result["confirmed"] == []


@pytest.mark.parametrize("broken", ["base", "candidate"])
def test_a_holdout_error_blocks_the_recommendation(broken):
    def crashing(design, edits, s, nuisance):
        statuses = outcomes(edits, s)
        if nuisance == "load" and (design == "base") == (broken == "base"):
            statuses[0] = None
        return ledger(s, statuses, design, variant=nuisance)

    result = run(confirm=crashing)
    assert result["decision"] == "abstain"
    assert any("errors block" in r for r in result["reasons"])


def test_an_invalid_assembly_is_rejected_before_simulation():
    calls = []

    def counted(design, edits, s):
        calls.append(design)
        return evaluate(design, edits, s)

    def checks(edits):
        verdict = passing_checks(edits)
        if dict(edits).get("door.hinge_side") == "right":
            verdict["valid_assembly"] = "fail"
        return verdict

    result = run(evaluate=counted, check=checks)
    assert result["best_candidate"] == "shelf.top_y=-0.15"
    assert not any("hinge_side=right" in c for c in calls) and len(result["rejected"]) == 4


def test_unresolved_constraints_cannot_displace_a_fully_checked_design():
    def checks(edits):
        verdict = passing_checks(edits)
        if dict(edits).get("shelf.top_y") == -0.15:
            verdict["valid_assembly"] = "unknown"
        return verdict

    result = run(check=checks)
    assert result["best_candidate"] == "shelf.top_y=-0.1"
    assert any("shelf.top_y=-0.15" in r for r in result["reasons"])  # and it says what it passed over


def test_effort_alone_cannot_make_designs_dominate_each_other_in_a_cycle():
    s = study(3, policies=POLICIES)
    passes = {0.05: (0, 1), 0.1: (1, 2), 0.15: (0, 2)}
    effort = {0.05: [1, 2, 0], 0.1: [0, 1, 2], 0.15: [2, 0, 1]}
    three = DesignSpace(variables=(
        Variable(name="shelf.top_y", element="shelf", values=tuple(-d for d in passes)),))

    def cyclic(design, edits, s):
        drop = -dict(edits).get("shelf.top_y", 0)
        statuses = ["pass" if i in passes.get(drop, ()) else "fail" for i in range(3)]
        return ledger(s, statuses, design, effort=[float(x) for x in effort.get(drop, [0, 0, 0])])

    result = optimize(EXPERIMENT, three, s, cyclic, check=passing_checks, cost_model=FLAT, replicates=20)
    assert {"shelf.top_y=-0.05", "shelf.top_y=-0.1", "shelf.top_y=-0.15"} <= set(result["front"])


def test_confirmation_must_use_the_searched_scene_and_respond_to_perturbations():
    def stale(design, edits, s, nuisance):
        return ledger(s, outcomes(edits, s), design, revision="stale", variant=nuisance)

    with pytest.raises(ValueError, match="wrong scene revision"):
        run(confirm=stale)


def test_holdout_and_study_must_cover_what_was_searched():
    with pytest.raises(ValueError, match="declared policies"):
        optimize(EXPERIMENT, SPACE, study(8), evaluate)
    with pytest.raises(ValueError, match="holdout trials must cover"):
        run(holdout=study(8, seed=9083, prefix="h"))
    other_task = study(8, seed=9083, prefix="h", policies=POLICIES)
    other_task = Study(**{**dict(other_task), "trials": tuple(
        t.model_copy(update={"key": t.key.model_copy(update={"task": "wave"})}) for t in other_task.trials)})
    with pytest.raises(ValueError, match="task and policy"):
        run(holdout=other_task)
    grouped = study(8, groups=["a"] * 8, policies=POLICIES)
    with pytest.raises(ValueError, match="group"):
        optimize(EXPERIMENT, SPACE, grouped, evaluate, holdout=HOLDOUT)


def test_a_failed_finalist_does_not_hide_what_it_displaced():
    drops = {0.05: (5, 350.0), 0.1: (7, 300.0), 0.15: (3, 100.0)}  # passes of 8, cost
    space = DesignSpace(variables=(
        Variable(name="shelf.top_y", element="shelf", values=tuple(-d for d in drops)),))

    class Cost:
        budget = 500.0

        def cost(self, edits):
            return drops[-edits[0][1]][1] if edits else 0.0

    def mixed(design, edits, s, variant=""):
        drop = -dict(edits).get("shelf.top_y", 0)
        passes = drops.get(drop, (0, 0))[0]
        return ledger(s, ["pass"] * passes + ["fail"] * (8 - passes), design, variant=variant)

    def heldout(design, edits, s, nuisance):
        unlucky = dict(edits).get("shelf.top_y") == -0.1
        return mixed(design, () if unlucky else edits, s, variant=nuisance)

    experiment = EXPERIMENT.model_copy(update={"designs": EXPERIMENT.designs[:1]})
    result = optimize(experiment, space, SEARCH, mixed, check=passing_checks, cost_model=Cost(),
                      holdout=HOLDOUT, confirm=heldout, replicates=20)
    assert result["decision"] == "tradeoffs", result["reasons"]


def test_partly_unmeasured_effort_cannot_decide_dominance():
    def sparse(design, edits, s, variant=""):
        passes = {-0.15: 6, -0.1: 4}.get(dict(edits).get("shelf.top_y"), 2)
        effort = [50.0] * 8
        if passes == 6:
            effort = [49.0] + [None] * 7
        return ledger(s, ["pass"] * passes + ["fail"] * (8 - passes), design, variant=variant,
                      effort=effort)

    space = DesignSpace(variables=(Variable(name="shelf.top_y", element="shelf", values=(-0.1, -0.15)),))
    result = optimize(EXPERIMENT, space, SEARCH, sparse, check=passing_checks, cost_model=FLAT,
                      replicates=20)
    assert "shelf.top_y=-0.1" in result["front"]


def test_every_edit_and_perturbation_must_reach_the_evaluator():
    def unedited(design, edits, s):
        return ledger(s, outcomes(edits, s), design, revision="rev-base")

    with pytest.raises(ValueError, match="another design"):
        run(evaluate=unedited)

    def moved(design, edits, s, nuisance):
        revision = "stale" if nuisance == "friction" else None
        return ledger(s, outcomes(edits, s), design, revision=revision, variant=nuisance)

    with pytest.raises(ValueError, match="friction confirmation ran"):
        run(confirm=moved)

    with pytest.raises(ValueError, match="did not declare the nominal"):
        run(confirm=lambda design, edits, s, nuisance: evaluate(design, edits, s))
    with pytest.raises(ValueError, match="did not declare the friction"):
        run(confirm=lambda design, edits, s, nuisance:
            evaluate(design, edits, s, "nominal" if nuisance == "nominal" else "stance"))


def test_two_designs_cannot_share_a_scene_revision():
    def snapped(design, edits, s):
        revision = "rev-snapped" if edits else "rev-base"
        return ledger(s, outcomes(edits, s), design, revision=revision)

    with pytest.raises(ValueError, match="another design"):
        run(evaluate=snapped)


def test_evidence_that_a_nuisance_cannot_change_is_accepted_and_flagged():
    def invariant(design, edits, s, nuisance):
        moved = {"revision": f"rev-{design}-geometry"} if nuisance == "geometry" else {}
        return evaluate(design, edits, s).model_copy(update={"nuisance": nuisance, **moved})

    result = run(confirm=invariant)
    assert result["best_candidate"] == "shelf.top_y=-0.15"
    assert any("identical to nominal" in r for r in result["reasons"])


@pytest.mark.parametrize("unmoved", ["base", "candidate"])
def test_a_geometry_perturbation_has_to_move_the_scene(unmoved):
    def frozen(design, edits, s, nuisance):
        skip = nuisance == "geometry" and (design == "base") == (unmoved == "base")
        revision = f"rev-{design}" if skip else None
        return ledger(s, outcomes(edits, s), design, revision=revision, variant=nuisance)

    with pytest.raises(ValueError, match="geometry confirmation"):
        run(confirm=frozen)


def test_the_study_must_belong_to_the_experiment():
    with pytest.raises(ValueError, match="another scenario"):
        optimize(EXPERIMENT, SPACE, study(8, policies=POLICIES, scenario="other"), evaluate)
    with pytest.raises(ValueError, match="experiment seed"):
        optimize(EXPERIMENT, SPACE, study(8, seed=1, policies=POLICIES), evaluate)
    with pytest.raises(ValueError, match="another scenario"):
        run(holdout=study(8, seed=9083, prefix="h", policies=POLICIES, scenario="other"))
    unpaired = EXPERIMENT.model_copy(update={
        "population": EXPERIMENT.population.model_copy(update={"pair_across_designs": False})})
    with pytest.raises(ValueError, match="paired"):
        optimize(unpaired, SPACE, SEARCH, evaluate)
    with pytest.raises(ValueError, match="another study or design"):
        run(evaluate=lambda design, edits, s: ledger(s, outcomes(edits, s), "wrong"))


def test_patch_states_constraint_statuses_and_respects_bounds():
    def unsure(edits):
        return {**passing_checks(edits), "preserve_storage": "unknown"}

    exported = export_patch(run(check=unsure), "shelf.top_y=-0.15", SPACE)
    assert exported["patch"].constraint_statuses["preserve_storage"] == "unknown"
    tight = DesignSpace(variables=(Variable(name="shelf.top_y", element="shelf", original=1.65,
                                            values=increments(-0.08, 0, 0.04)),), base_revision="rev-base")
    result = optimize(EXPERIMENT, tight, SEARCH, evaluate, check=passing_checks, replicates=20)
    outside = export_patch(result, "shelf.top_y=-0.15", tight)
    assert outside["patch"] is None and "bounds" in outside["review"]["patch_withheld"]
    inside = export_patch(result, "shelf.top_y=-0.08", tight)["patch"]
    assert inside.impacted_ids == ("shelf",)


@pytest.mark.parametrize("experiment,reason", [
    (sized(1000, 4), "too few search bodies"),
    (sized(4, 1000), "too few held-out bodies"),
    (sized(4, None), "population.holdout_identities"),
    (DECLARED, "population.holdout_identities"),
])
def test_an_undersized_cohort_abstains_but_still_shows_the_tradeoffs(experiment, reason):
    result = optimize(experiment, SPACE, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=HOLDOUT, confirm=confirm, replicates=50)
    assert result["decision"] == "abstain" and result["recommended"] is None
    assert result["confirmed"] and result["front"]  # the evidence is still shown
    assert any(reason in r for r in result["reasons"])
    assert not export_patch(result, "shelf.top_y=-0.15", SPACE)["review"]["recommended"]


def test_one_thin_policy_is_a_shortfall():
    base = study(8, policies=POLICIES)
    lopsided = Study(**{**dict(base), "trials": tuple(
        t for t in base.trials if t.key.policy == "standing" or t.key.participant == "p1")})
    result = optimize(EXPERIMENT, SPACE, lopsided, evaluate, check=passing_checks, cost_model=FLAT,
                      replicates=50)
    assert any("'seated': 1" in r and "standing" not in r for r in result["reasons"])
    assert result["cohort"]["search_by_policy"] == {"standing": 4, "seated": 1}


def test_a_loss_for_one_policy_blocks_without_any_declared_groups():
    def seated_loses(design, edits, s, variant=""):
        def status(t):
            number = int(t.key.participant[1:])
            if t.key.policy == "standing":
                return "pass" if edits else "fail"
            return "pass" if not edits or number < 4 else "fail"
        return ledger(s, [status(t) for t in s.trials], design, variant=variant)

    result = run(evaluate=seated_loses, confirm=seated_loses)
    assert result["decision"] == "abstain" and result["confirmed"] == []


def test_the_cohort_must_match_the_declared_policies_and_weighting():
    with pytest.raises(ValueError, match="exactly the declared policies"):
        optimize(EXPERIMENT, SPACE, study(9, policies=(*POLICIES, "crawl")), evaluate)
    skewed = study(8, policies=POLICIES, weights=[1000.0] + [1.0] * 7)
    with pytest.raises(ValueError, match="is not uniform"):
        optimize(EXPERIMENT, SPACE, skewed, evaluate)


def test_no_patch_is_written_against_a_stand_in_revision():
    def stand_in(design, edits, s):
        return ledger(s, outcomes(edits, s), design, revision=f"standin:{design}")

    result = optimize(EXPERIMENT, SPACE, SEARCH, stand_in, check=passing_checks, replicates=20)
    exported = export_patch(result, "shelf.top_y=-0.15", SPACE)
    assert exported["patch"] is None and "scene digest" in exported["review"]["patch_withheld"]


def test_a_reported_failure_counts_even_if_the_experiment_did_not_declare_it():
    def extra(edits):
        return {**passing_checks(edits), "clear_opening": "fail" if edits else "pass"}

    result = run(check=extra)
    assert result["decision"] == "abstain" and result["rejected"]


def test_bodies_that_share_a_cluster_are_one_independent_unit():
    def clustered(cohort):
        return Study(**{**dict(cohort), "trials": tuple(
            t.model_copy(update={"cluster": f"{cohort.seed}-{t.key.policy}"}) for t in cohort.trials)})

    result = optimize(EXPERIMENT, SPACE, clustered(SEARCH), evaluate, check=passing_checks,
                      cost_model=FLAT, holdout=clustered(HOLDOUT), confirm=confirm, replicates=20)
    assert result["decision"] == "abstain"
    assert result["cohort"]["search_by_policy"] == {"standing": 1, "seated": 1}


def test_extra_draws_for_one_body_are_not_uniform():
    heavy = Study(**{**dict(SEARCH), "trials": SEARCH.trials + tuple(
        SEARCH.trials[0].model_copy(update={"key": SEARCH.trials[0].key.model_copy(update={"draw": d})})
        for d in range(1, 9))})
    with pytest.raises(ValueError, match="is not uniform"):
        optimize(EXPERIMENT, SPACE, heavy, evaluate)


def test_designs_cannot_share_a_scene_during_confirmation():
    def borrowed(design, edits, s, nuisance):
        revision = None if nuisance != "geometry" else "rev-geometry"
        return ledger(s, outcomes(edits, s), design, revision=revision, variant=nuisance)

    with pytest.raises(ValueError, match="share a scene revision"):
        run(confirm=borrowed)


def test_one_edit_has_one_spelling():
    assert SPACE.edits({"shelf.top_y": -0.1 - 0.05}) == SPACE.edits({"shelf.top_y": -0.15})


def test_a_loss_in_one_policy_and_task_cell_is_not_hidden_by_gains_elsewhere():
    def two_tasks(cohort):
        return Study(**{**dict(cohort), "trials": tuple(
            t.model_copy(update={"key": t.key.model_copy(update={"task": task})})
            for t in cohort.trials for task in ("t1", "t2"))})

    def crossed(design, edits, s, variant=""):
        def status(t):
            cell = (t.key.policy, t.key.task)
            if edits:
                return "fail" if cell == ("seated", "t2") else "pass"
            return "pass" if cell in (("standing", "t1"), ("seated", "t2")) else "fail"
        return ledger(s, [status(t) for t in s.trials], design, variant=variant)

    result = optimize(EXPERIMENT, SPACE, two_tasks(SEARCH), crossed, check=passing_checks,
                      cost_model=FLAT, holdout=two_tasks(HOLDOUT), confirm=crossed, replicates=20)
    assert result["decision"] == "abstain" and result["confirmed"] == []


def test_budget_failures_are_never_dropped():
    def over(edits):
        return {**passing_checks(edits), "within_budget": "fail" if edits else "pass"}

    assert run(check=over)["decision"] == "abstain"
    assert run(check=lambda e: {**passing_checks(e), "within_budget": "unknown"})["decision"] == "abstain"
    undeclared = EXPERIMENT.model_copy(update={"search": EXPERIMENT.search.model_copy(update={
        "constraints": ("valid_assembly",)})})
    result = optimize(undeclared, SPACE, SEARCH, evaluate, check=passing_checks, replicates=20,
                      cost_model=CostModel(currency="USD", budget=10.0, rates=FLAT.rates))
    assert result["rejected"] and not result["confirmed"]


def test_one_witness_cannot_stand_for_many_bodies():
    def default_body(design, edits, s):
        real = evaluate(design, edits, s)
        same = tuple(r.model_copy(update={"evidence": f"{design}:default"}) if r.status == "pass" else r
                     for r in real.results)
        return real.model_copy(update={"results": same})

    with pytest.raises(ValueError, match="two different trials"):
        run(evaluate=default_body)


def test_the_holdout_seed_must_differ_from_the_search_seed():
    same = EXPERIMENT.model_copy(update={"population": EXPERIMENT.population.model_copy(update={
        "holdout_seed": EXPERIMENT.seed})})
    with pytest.raises(ValueError, match="repeats the search seed"):
        optimize(same, SPACE, SEARCH, evaluate)


def test_only_uniform_weighting_is_supported():
    custom = EXPERIMENT.model_copy(update={"population": EXPERIMENT.population.model_copy(update={
        "weighting": "custom"})})
    with pytest.raises(ValueError, match="unsupported weighting"):
        optimize(custom, SPACE, SEARCH, evaluate)


def test_no_patch_is_written_against_a_different_design_space():
    result = run()
    locked = DesignSpace(variables=(Variable(name="shelf.top_y", element="shelf", locked=True, original=1.65),))
    exported = export_patch(result, "shelf.top_y=-0.15", locked)
    assert exported["patch"] is None and "differs" in exported["review"]["patch_withheld"]


def test_a_witness_cannot_be_shared_across_policies_or_draws():
    def one_policy(design, edits, s):
        real = evaluate(design, edits, s)
        same = tuple(r.model_copy(update={"evidence": f"{design}:{r.key.participant}"})
                     if r.status == "pass" else r for r in real.results)
        return real.model_copy(update={"results": same})

    both = Study(**{**dict(SEARCH), "trials": tuple(
        t.model_copy(update={"key": t.key.model_copy(update={"policy": p})})
        for t in SEARCH.trials for p in POLICIES)})
    with pytest.raises(ValueError, match="two different trials"):
        optimize(EXPERIMENT, SPACE, both, one_policy)


def test_one_digest_cannot_be_both_a_pass_and_a_fail():
    def contradictory(design, edits, s):
        real = evaluate(design, edits, s)
        return real.model_copy(update={"results": tuple(
            r.model_copy(update={"evidence": f"reused:{r.key.participant}"}) for r in real.results)})

    with pytest.raises(ValueError, match="two different"):
        run(evaluate=contradictory)


def test_the_holdout_needs_every_group_in_every_cell():
    everywhere = ["short"] * 4 + ["long"] * 4
    by_policy = ["short", "long"] * 4  # short bodies only stand, long bodies only sit
    search = study(8, groups=everywhere, policies=POLICIES)
    holdout = study(8, seed=9083, prefix="h", groups=by_policy, policies=POLICIES)
    with pytest.raises(ValueError, match="group in every task and policy"):
        optimize(EXPERIMENT, SPACE, search, evaluate, holdout=holdout)


def test_names_with_separators_do_not_merge_cells():
    base = study(2)
    cells = (("a", "b/c"), ("a/b", "c"))
    s = Study(**{**dict(base), "trials": tuple(
        t.model_copy(update={"key": t.key.model_copy(update={"policy": p, "task": task})})
        for t, (p, task) in zip(base.trials, cells))})
    result = compare(ledger(s, ["pass", "fail"]), ledger(s, ["fail", "pass"], "b"))
    lows = [g["lower"] for name, g in result["groups"].items() if name.startswith("policy/task=")]
    assert sorted(lows) == [-1, 1]


def test_a_cost_is_listed_once_and_a_zero_holdout_is_no_declaration():
    with pytest.raises(ValueError, match="duplicate"):
        CostModel(currency="USD", budget=500.0, rates=(("shelf.top_y", 900.0, 0.0), ("shelf.top_y", 100.0, 0.0)))
    result = optimize(sized(4, 0), SPACE, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=HOLDOUT, confirm=confirm, replicates=20)
    assert result["decision"] == "abstain"


@pytest.mark.parametrize("revision", [None, "rev-older"])
def test_no_patch_is_written_from_values_of_another_scene(revision):
    space = DesignSpace(variables=SPACE.variables, base_revision=revision)
    result = optimize(EXPERIMENT, space, SEARCH, evaluate, check=passing_checks, replicates=20)
    exported = export_patch(result, "shelf.top_y=-0.15", space)
    assert exported["patch"] is None and "not read from" in exported["review"]["patch_withheld"]


def test_no_design_is_named_while_ledgers_are_unbound(monkeypatch):
    monkeypatch.setattr("design.search.NAME_DESIGNS", False)
    other = {"shelf.top_y=-0.15": (("door.hinge_side", "right"),),
             "door.hinge_side=right": (("shelf.top_y", -0.15),)}

    def swapped(design, edits, s, variant=""):
        answer = evaluate(design, other.get(design, edits), s, variant)
        return answer.model_copy(update={"design": design})

    result = run(evaluate=swapped, confirm=lambda d, e, s, n: swapped(d, e, s, n))
    assert result["best_candidate"] is None and result["confirmed"] == []
    assert any("not bound to typed trials" in reason for reason in result["reasons"])
