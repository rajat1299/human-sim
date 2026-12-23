"""The evaluator here is a FIXTURE: body i passes once the shelf drops by needs(i)."""

import json
from pathlib import Path

import pytest
from analysis_fixtures import ledger, study

from contracts.inputs import Experiment
from contracts.provenance import canonical_digest, make_trial
from contracts.records import Check, Outcome, Patch, outcome_reference
from design import Compiled, CostModel, DesignSpace, Variable, design_id, export_patch, increments, optimize
from studies.analysis import Study, compare
from studies.analysis.ledger import assigned

ROOT = Path(__file__).parents[2]
DECLARED = Experiment.model_validate_json((ROOT / "docs/human-sim/experiment.json").read_text())


def sized(identities, holdout):
    population = DECLARED.population.model_copy(update={
        "identities": identities, "holdout_identities": holdout})
    return DECLARED.model_copy(update={"population": population})


# the supplied experiment declares 1,000 identities; fixtures use 4 per policy
EXPERIMENT = sized(4, 4)
BASE_SCENE = canonical_digest([{}, {}])
SPACE = DesignSpace(variables=(
    Variable(name="shelf.top_y", element="shelf", values=increments(-0.15, 0, 0.05),
             original=1.65, impacted=("cup",)),
    Variable(name="door.hinge_side", element="door", values=("left", "right"), original="left"),
    Variable(name="counter.depth", element="counter", locked=True),
), base_revision=BASE_SCENE)
FLAT = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 0.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 0.0, 0.0)))
PRICED = CostModel(currency="USD", budget=500.0, rates=(
    ("shelf.top_y", 100.0, 1000.0), ("door.hinge_side", 50.0, 0.0), ("cup.rest_z", 400.0, 0.0)))
POLICIES = ("standing", "seated")
SEARCH = study(8, policies=POLICIES)
HOLDOUT = study(8, seed=9083, prefix="h", policies=POLICIES)
NUISANCE_VALUES = {"stance": {"stance.offset_m": 0.02}, "friction": {"friction.scale": 0.8},
                   "load": {"load.scale": 1.2}, "geometry": {"shelf.error_m": 0.003}}


@pytest.fixture(autouse=True)
def name_designs(monkeypatch):
    """The naming logic stays tested although it is switched off for real callers."""
    monkeypatch.setattr("design.search.NAME_DESIGNS", True)


def records(cohort, name="search", **changes):
    """FIXTURE: the base design's contracts.Trial records for a study's assignments."""
    out = []
    for t in cohort.trials:
        human = t.key.participant
        out.append(make_trial(**{
            "input_digest": canonical_digest("fixture input"), "scene": EXPERIMENT.scene,
            "scene_revision": BASE_SCENE, "base_scene_revision": BASE_SCENE, "design": "base", "edits": {},
            "task": t.key.task, "humans": [human], "policy": t.key.policy, "cohort": name,
            "draw": t.key.draw, "weight": t.weight, "cluster": t.cluster,
            "groups": [f"{d}={v}" for d, v in t.groups], "nuisance": None, "uncertainty_draw": {},
            "seeds": {"cohort": cohort.seed}, "fidelity": "fixture", "solver_config": {},
            "validation_scope": "fixture",
            "asset_hashes": {"scene": BASE_SCENE, "task": canonical_digest(["task", t.key.task]),
                             "humans": {human: canonical_digest(human)}},
            **changes}))
    return out


def rewritten(trial, **changes):
    """A validly keyed record that says something else."""
    return make_trial(**{**trial.model_dump(mode="json", exclude={"trial_key"}), **changes})


def compiler(space):
    """FIXTURE scene compiler: every distinct set of values is its own scene."""
    def compile_scene(edits, geometry):
        values = {}
        for name, value in edits:
            variable = space.by_name.get(name)
            numeric = variable and variable.original is not None and not isinstance(value, str)
            values[name] = variable.original + value if numeric else value
        return Compiled(scene_revision=canonical_digest([values, geometry]), edits=values,
                        tasks={t: canonical_digest(["task", t]) for t in ("t", "t1", "t2", "wave")})

    return compile_scene


def outcome(trial, status, effort=None, time_s=None):
    """FIXTURE outcome: the status is made up, the binding to the trial is real."""
    check = {"schema": "human-sim.check.v1", "predicate": "fixture", "scope": "fixture", "interval": [0, 0],
             "measured": None, "threshold": None, "units": "boolean", "margin": None, "involved_ids": [],
             "evidence": None, "status": "unknown", "reason": "fixture"}
    made = Check.model_validate_json(json.dumps(check)).model_copy(update={"status": status})
    reasons = [] if status in ("pass", "fail") else ["fixture"]
    reference = outcome_reference(trial.trial_key, status, [made], [], effort=effort, task_time_s=time_s,
                                  reasons=reasons)
    check.update(evidence=reference, status=status)
    return Outcome.model_validate_json(json.dumps({
        "schema": "human-sim.outcome.v1", "trial": trial.model_dump(mode="json"),
        "trial_key": trial.trial_key, "status": status, "effort": effort, "task_time_s": time_s,
        "attempts": [], "witness": reference if status == "pass" else None,
        "certificate": reference if status == "fail" else None,
        "reasons": reasons, "checks": [check],
        "elapsed_s": None, "resources": {}, "validation": None}))


def deltas(trial, space):
    """The delta edits a trial record states, for fixtures that decide from them."""
    out = []
    for name, value in sorted(trial.edits.items()):
        variable = space.by_name.get(name)
        if variable and variable.original is not None and not isinstance(value, str):
            value = round(value - variable.original, 9)
        out.append((name, value))
    return tuple(out)


def adapt(fixture, space):
    """Turn a fixture that writes a Ledger of made-up statuses into an outcome source."""
    def source(trials):
        first = trials[0]
        keys = [assigned(t).key.model_copy(update={"participant": t.humans[0]}) for t in trials]
        cohort = Study(scenario=EXPERIMENT.id, solver="fixture", seed=first.seeds["cohort"], trials=tuple(
            assigned(t).model_copy(update={"key": key}) for t, key in zip(trials, keys)))
        edits = deltas(first, space)
        nuisance = (first.nuisance,) if first.nuisance else ()
        found = {r.key: r for r in fixture(design_id(edits), edits, cohort, *nuisance).results}
        return [outcome(t, found[k].status, found[k].effort, found[k].time_s)
                for t, k in zip(trials, keys) if k in found]

    return source


def search_with(experiment, space, search, evaluate, *, holdout=None, confirm=None, **options):
    return optimize(experiment, space, records(search), adapt(evaluate, space), compiler(space),
                    holdout=records(holdout, "holdout") if holdout else (),
                    confirm=adapt(confirm, space) if confirm else None,
                    nuisances=NUISANCE_VALUES, **options)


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
    return search_with(EXPERIMENT, SPACE, SEARCH, options.pop("evaluate", evaluate), **options)


def everyone():
    return [assigned(t).key for t in records(SEARCH)]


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
    with pytest.raises(ValueError, match="use its seed"):
        run(holdout=study(8, seed=1, prefix="h", policies=POLICIES))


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

    result = search_with(EXPERIMENT, fine, SEARCH, counted, check=passing_checks, cost_model=FLAT,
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
        return everyone() if dict(edits).get("door.hinge_side") == "right" else []

    result = run(evaluate=counted, screen=screen)
    assert result["screen_valid"] and result["best_candidate"] == "shelf.top_y=-0.15"
    assert len(result["screened_out"]) == 3 and result["screen_audit_sample"] == 1
    assert sum("hinge_side=right" in c for c in calls) == 1


def test_a_false_exclusion_bound_is_caught_by_the_audit():
    def lying(edits):
        return everyone() if edits else []

    result = run(screen=lying)
    assert not result["screen_valid"] and result["decision"] == "abstain"
    assert result["screened_out"] == {}  # everything was then evaluated


def test_patch_matches_the_shared_contract_and_is_reversible():
    result = run()
    exported = export_patch(result, "shelf.top_y=-0.15", SPACE)
    patch, review = exported["patch"], exported["review"]
    assert Patch.model_validate_json(patch.model_dump_json()) == patch
    assert patch.base_digest == BASE_SCENE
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
        search_with(EXPERIMENT, rogue, SEARCH, evaluate)
    assert increments(-0.1, 0.05, 0.05) == (-0.1, -0.05, 0.0, 0.05)


def test_a_partial_enumeration_is_not_exhaustive_and_a_full_one_is():
    every = tuple(Variable(name=n, element=n, values=(0.05,)) for n in EXPERIMENT.search.variables)
    full = search_with(EXPERIMENT, DesignSpace(variables=every), SEARCH, evaluate, replicates=20)
    assert full["exhaustive"] and full["unsearched_variables"] == []
    assert not run()["exhaustive"]


def test_a_design_outside_declared_bounds_is_shown_but_never_recommended():
    tight = DesignSpace(variables=(
        Variable(name="shelf.top_y", element="shelf", values=increments(-0.08, 0, 0.04)),))
    result = search_with(EXPERIMENT, tight, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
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
        return search_with(experiment, SPACE, search, lopsided, check=passing_checks, cost_model=FLAT,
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

    result = search_with(EXPERIMENT, SPACE, search, evaluate, check=passing_checks, cost_model=FLAT,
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

    result = search_with(EXPERIMENT, three, s, cyclic, check=passing_checks, cost_model=FLAT, replicates=20)
    assert {"shelf.top_y=-0.05", "shelf.top_y=-0.1", "shelf.top_y=-0.15"} <= set(result["front"])


def test_holdout_and_study_must_cover_what_was_searched():
    with pytest.raises(ValueError, match="declared policies"):
        search_with(EXPERIMENT, SPACE, study(8), evaluate)
    with pytest.raises(ValueError, match="holdout trials must cover"):
        run(holdout=study(8, seed=9083, prefix="h"))
    other_task = study(8, seed=9083, prefix="h", policies=POLICIES)
    other_task = Study(**{**dict(other_task), "trials": tuple(
        t.model_copy(update={"key": t.key.model_copy(update={"task": "wave"})}) for t in other_task.trials)})
    with pytest.raises(ValueError, match="task and policy"):
        run(holdout=other_task)
    grouped = study(8, groups=["a"] * 8, policies=POLICIES)
    with pytest.raises(ValueError, match="group"):
        search_with(EXPERIMENT, SPACE, grouped, evaluate, holdout=HOLDOUT)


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
    result = search_with(experiment, space, SEARCH, mixed, check=passing_checks, cost_model=Cost(),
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
    result = search_with(EXPERIMENT, space, SEARCH, sparse, check=passing_checks, cost_model=FLAT,
                      replicates=20)
    assert "shelf.top_y=-0.1" in result["front"]


def test_the_study_must_belong_to_the_experiment():
    with pytest.raises(ValueError, match="experiment.s scene"):
        optimize(EXPERIMENT, SPACE, records(SEARCH, scene="other"), honest(), compiler(SPACE))
    with pytest.raises(ValueError, match="use its seed"):
        search_with(EXPERIMENT, SPACE, study(8, seed=1, policies=POLICIES), evaluate)
    with pytest.raises(ValueError, match="another input or scene"):
        optimize(EXPERIMENT, SPACE, records(SEARCH), honest(), compiler(SPACE),
                 holdout=records(HOLDOUT, "holdout", input_digest=canonical_digest("other")))
    unpaired = EXPERIMENT.model_copy(update={
        "population": EXPERIMENT.population.model_copy(update={"pair_across_designs": False})})
    with pytest.raises(ValueError, match="paired"):
        search_with(unpaired, SPACE, SEARCH, evaluate)


def test_patch_states_constraint_statuses_and_respects_bounds():
    def unsure(edits):
        return {**passing_checks(edits), "preserve_storage": "unknown"}

    exported = export_patch(run(check=unsure), "shelf.top_y=-0.15", SPACE)
    assert exported["patch"].constraint_statuses["preserve_storage"] == "unknown"
    tight = DesignSpace(variables=(Variable(name="shelf.top_y", element="shelf", original=1.65,
                                            values=increments(-0.08, 0, 0.04)),), base_revision=BASE_SCENE)
    result = search_with(EXPERIMENT, tight, SEARCH, evaluate, check=passing_checks, replicates=20)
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
    result = search_with(experiment, SPACE, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=HOLDOUT, confirm=confirm, replicates=50)
    assert result["decision"] == "abstain" and result["recommended"] is None
    assert result["confirmed"] and result["front"]  # the evidence is still shown
    assert any(reason in r for r in result["reasons"])
    assert not export_patch(result, "shelf.top_y=-0.15", SPACE)["review"]["recommended"]


def test_one_thin_policy_is_a_shortfall():
    base = study(8, policies=POLICIES)
    lopsided = Study(**{**dict(base), "trials": tuple(
        t for t in base.trials if t.key.policy == "standing" or t.key.participant == "p1")})
    result = search_with(EXPERIMENT, SPACE, lopsided, evaluate, check=passing_checks, cost_model=FLAT,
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
        search_with(EXPERIMENT, SPACE, study(9, policies=(*POLICIES, "crawl")), evaluate)
    skewed = study(8, policies=POLICIES, weights=[1000.0] + [1.0] * 7)
    with pytest.raises(ValueError, match="is not uniform"):
        search_with(EXPERIMENT, SPACE, skewed, evaluate)


def test_a_reported_failure_counts_even_if_the_experiment_did_not_declare_it():
    def extra(edits):
        return {**passing_checks(edits), "clear_opening": "fail" if edits else "pass"}

    result = run(check=extra)
    assert result["decision"] == "abstain" and result["rejected"]


def test_bodies_that_share_a_cluster_are_one_independent_unit():
    def clustered(cohort):
        return Study(**{**dict(cohort), "trials": tuple(
            t.model_copy(update={"cluster": f"{cohort.seed}-{t.key.policy}"}) for t in cohort.trials)})

    result = search_with(EXPERIMENT, SPACE, clustered(SEARCH), evaluate, check=passing_checks,
                      cost_model=FLAT, holdout=clustered(HOLDOUT), confirm=confirm, replicates=20)
    assert result["decision"] == "abstain"
    assert result["cohort"]["search_by_policy"] == {"standing": 1, "seated": 1}


def test_extra_draws_for_one_body_are_not_uniform():
    heavy = Study(**{**dict(SEARCH), "trials": SEARCH.trials + tuple(
        SEARCH.trials[0].model_copy(update={"key": SEARCH.trials[0].key.model_copy(update={"draw": d})})
        for d in range(1, 9))})
    with pytest.raises(ValueError, match="is not uniform"):
        search_with(EXPERIMENT, SPACE, heavy, evaluate)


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

    result = search_with(EXPERIMENT, SPACE, two_tasks(SEARCH), crossed, check=passing_checks,
                      cost_model=FLAT, holdout=two_tasks(HOLDOUT), confirm=crossed, replicates=20)
    assert result["decision"] == "abstain" and result["confirmed"] == []


def test_budget_failures_are_never_dropped():
    def over(edits):
        return {**passing_checks(edits), "within_budget": "fail" if edits else "pass"}

    assert run(check=over)["decision"] == "abstain"
    assert run(check=lambda e: {**passing_checks(e), "within_budget": "unknown"})["decision"] == "abstain"
    undeclared = EXPERIMENT.model_copy(update={"search": EXPERIMENT.search.model_copy(update={
        "constraints": ("valid_assembly",)})})
    result = search_with(undeclared, SPACE, SEARCH, evaluate, check=passing_checks, replicates=20,
                      cost_model=CostModel(currency="USD", budget=10.0, rates=FLAT.rates))
    assert result["rejected"] and not result["confirmed"]


def test_the_holdout_seed_must_differ_from_the_search_seed():
    same = EXPERIMENT.model_copy(update={"population": EXPERIMENT.population.model_copy(update={
        "holdout_seed": EXPERIMENT.seed})})
    with pytest.raises(ValueError, match="repeats the search seed"):
        search_with(same, SPACE, SEARCH, evaluate)


def test_only_uniform_weighting_is_supported():
    custom = EXPERIMENT.model_copy(update={"population": EXPERIMENT.population.model_copy(update={
        "weighting": "custom"})})
    with pytest.raises(ValueError, match="unsupported weighting"):
        search_with(custom, SPACE, SEARCH, evaluate)


def test_no_patch_is_written_against_a_different_design_space():
    result = run()
    locked = DesignSpace(variables=(Variable(name="shelf.top_y", element="shelf", locked=True, original=1.65),))
    exported = export_patch(result, "shelf.top_y=-0.15", locked)
    assert exported["patch"] is None and "differs" in exported["review"]["patch_withheld"]


def test_the_holdout_needs_every_group_in_every_cell():
    everywhere = ["short"] * 4 + ["long"] * 4
    by_policy = ["short", "long"] * 4  # short bodies only stand, long bodies only sit
    search = study(8, groups=everywhere, policies=POLICIES)
    holdout = study(8, seed=9083, prefix="h", groups=by_policy, policies=POLICIES)
    with pytest.raises(ValueError, match="group in every task and policy"):
        search_with(EXPERIMENT, SPACE, search, evaluate, holdout=holdout)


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
    result = search_with(sized(4, 0), SPACE, SEARCH, evaluate, check=passing_checks, cost_model=FLAT,
                      holdout=HOLDOUT, confirm=confirm, replicates=20)
    assert result["decision"] == "abstain"


@pytest.mark.parametrize("revision", [None, "rev-older"])
def test_no_patch_is_written_from_values_of_another_scene(revision):
    space = DesignSpace(variables=SPACE.variables, base_revision=revision)
    result = search_with(EXPERIMENT, space, SEARCH, evaluate, check=passing_checks, replicates=20)
    exported = export_patch(result, "shelf.top_y=-0.15", space)
    assert exported["patch"] is None and "not read from" in exported["review"]["patch_withheld"]


# Binding: what optimize() accepts from a caller.

def honest(space=SPACE, fixture=evaluate):
    return adapt(fixture, space)


def bound(source=None, *, compile_scene=None, **options):
    """A full run through the real signature, with confirmation."""
    options.setdefault("confirm", honest())
    return optimize(EXPERIMENT, SPACE, options.pop("cohort", records(SEARCH)), source or honest(),
                    compile_scene or compiler(SPACE), check=passing_checks, cost_model=FLAT,
                    holdout=records(HOLDOUT, "holdout"),
                    nuisances=options.pop("nuisances", NUISANCE_VALUES), replicates=20, **options)


def test_no_design_is_named_or_recommended(monkeypatch):
    monkeypatch.setattr("design.search.NAME_DESIGNS", False)
    result = bound()
    assert result["recommended"] is None and result["best_candidate"] is None and result["confirmed"] == []
    assert any("no physical evidence" in r for r in result["reasons"])


def test_each_perturbation_is_requested_in_the_trial_record():
    asked = []

    def watching(trials):
        asked.append(trials)
        return honest()(trials)

    bound(confirm=watching)
    by_nuisance = {t[0].nuisance: t[0] for t in asked if t[0].design != "base"}
    assert set(by_nuisance) == {"nominal", "stance", "friction", "load", "geometry"}
    for name, trial in by_nuisance.items():
        assert trial.cohort == "holdout" and trial.uncertainty_draw == NUISANCE_VALUES.get(name, {})
        assert (trial.scene_revision == by_nuisance["nominal"].scene_revision) == (name != "geometry")


def test_results_of_another_design_are_rejected():
    first = []

    def stale(trials):
        if not first:
            first.extend(honest()(trials))
        return first  # the baseline's records, whatever was asked

    with pytest.raises(ValueError, match="not asked for"):
        bound(stale)


def test_search_results_cannot_answer_for_the_holdout():
    seen = []

    def searching(trials):
        seen.extend(honest()(trials))
        return seen[-len(trials):]

    with pytest.raises(ValueError, match="not asked for"):
        bound(searching, confirm=lambda trials: seen[:len(trials)])


@pytest.mark.parametrize("skipped", ["stance", "friction", "load", "geometry"])
def test_a_skipped_nuisance_is_rejected(skipped):
    nominal = {}

    def lazy(trials):
        answer = honest()(trials)
        design, nuisance = trials[0].design, trials[0].nuisance
        if nuisance == "nominal":
            nominal[design] = answer
        return nominal[design] if nuisance == skipped else answer

    with pytest.raises(ValueError, match="not asked for"):
        bound(confirm=lazy)


@pytest.mark.parametrize("edit", [
    lambda a, b: {"status": "pass", "certificate": None, "witness": "0" * 64, "checks": ()},
    lambda a, b: {"trial": b.trial},
    lambda a, b: {"trial": a.trial.model_copy(update={"design": "lower"})},
])
def test_a_record_edited_after_validation_is_rejected(edit):
    def edited(trials):
        first, second, *rest = honest()(trials)
        return [first.model_copy(update=edit(first, second)), second, *rest]

    with pytest.raises(ValueError):
        bound(edited)


def test_one_trial_cannot_be_answered_twice():
    with pytest.raises(ValueError, match="twice"):
        bound(lambda trials: honest()(trials) * 2)


def test_one_witness_cannot_stand_for_two_trials():
    def shared(trials):
        return [r.model_copy(update={"witness": "1" * 64}) if r.witness else r for r in honest()(trials)]

    with pytest.raises(ValueError, match="not derived"):
        bound(shared)


def moved_edits(scene):
    return {n: "left" if isinstance(v, str) else v + 0.01 for n, v in scene.edits.items()}


@pytest.mark.parametrize("spoil,match", [
    # an edit that never reached the scene
    (lambda e, g, s: {"scene_revision": BASE_SCENE} if e else {}, "another design's"),
    # a geometry perturbation that moved nothing
    (lambda e, g, s: {"scene_revision": compiler(SPACE)(e, {}).scene_revision} if g else {}, "did not move"),
    # two designs on one perturbed scene
    (lambda e, g, s: {"scene_revision": "2" * 64} if g else {}, "another design's"),
    (lambda e, g, s: {"edits": moved_edits(s)} if e else {}, "the compiled scene has"),
    (lambda e, g, s: {"edits": {}} if e else {}, "does not state every edit"),
    (lambda e, g, s: {"edits": {**s.edits, "wall.height": 3.0}} if e else {}, "which was not edited"),
    (lambda e, g, s: {"tasks": {}}, "has no task"),
])
def test_a_scene_that_does_not_match_the_edits_is_rejected(spoil, match):
    def compile_scene(edits, geometry):
        scene = compiler(SPACE)(edits, geometry)
        return scene.model_copy(update=spoil(edits, geometry, scene))

    with pytest.raises(ValueError, match=match):
        bound(compile_scene=compile_scene)


@pytest.mark.parametrize("changes,match", [
    (dict(design="lower"), "not records of the compiled base"),
    (dict(edits={"shelf.top_y": 1.5}), "not records of the compiled base"),
    (dict(nuisance="geometry"), "not records of the compiled base"),
    (dict(seeds={"cohort": 1}), "use its seed"),
    (dict(cohort="holdout"), "search cohort"),
    (dict(scene="other"), "experiment.s scene"),
])
def test_cohort_records_must_be_the_compiled_base(changes, match):
    with pytest.raises(ValueError, match=match):
        bound(cohort=[rewritten(t, **changes) for t in records(SEARCH)])


@pytest.mark.parametrize("changes", [dict(fidelity="other"), dict(input_digest="4" * 64)])
def test_cohort_records_must_share_one_input_and_solver(changes):
    cohort = records(SEARCH)
    with pytest.raises(ValueError, match="do not share"):
        bound(cohort=[*cohort[:-1], rewritten(cohort[-1], **changes)])


def test_a_renamed_search_body_is_not_a_held_out_body():
    search = records(SEARCH)
    renamed = [rewritten(t, asset_hashes={**t.asset_hashes.model_dump(), "humans": {
        t.humans[0]: seen.asset_hashes.humans[seen.humans[0]]}})
        for t, seen in zip(records(HOLDOUT, "holdout"), search)]
    with pytest.raises(ValueError, match="overlap"):
        optimize(EXPERIMENT, SPACE, search, honest(), compiler(SPACE), holdout=renamed)


def test_one_body_under_many_names_is_not_a_larger_cohort():
    one = canonical_digest("one body")
    cloned = [rewritten(t, asset_hashes={**t.asset_hashes.model_dump(), "humans": {t.humans[0]: one}})
              for t in records(SEARCH)]
    with pytest.raises(ValueError, match="two identities"):
        bound(cohort=cloned)


@pytest.mark.parametrize("cluster", ["own", "partner"])
def test_teams_that_share_a_body_are_not_independent_units(cluster):
    teams = []
    for i, t in enumerate(records(SEARCH)):
        partner = f"partner-{i}"
        teams.append(rewritten(t, humans=["shared", partner], cluster=partner if cluster == "partner" else t.cluster,
                               asset_hashes={**t.asset_hashes.model_dump(), "humans": {
                                   "shared": canonical_digest("shared"), partner: canonical_digest(partner)}}))
    with pytest.raises(ValueError, match="two clusters"):
        bound(cohort=teams)


@pytest.mark.parametrize("offset", [-0.05, 0.05])
def test_a_perturbed_scene_may_equal_another_designs_unperturbed_one(offset):
    def on_the_grid(edits, geometry):
        # the revision depends on scene content only, so a 5 cm error lands on a neighbour
        height = round(1.65 + dict(edits).get("shelf.top_y", 0.0) + (offset if geometry else 0.0), 9)
        content = [height, dict(edits).get("door.hinge_side"), dict(edits).get("cup.rest_z")]
        return compiler(SPACE)(edits, {}).model_copy(update={"scene_revision": canonical_digest(content)})

    base = canonical_digest([1.65, None, None])
    moved = [rewritten(t, scene_revision=base, base_scene_revision=base,
                       asset_hashes={**t.asset_hashes.model_dump(), "scene": base})
             for t in records(SEARCH)]
    held = [rewritten(t, scene_revision=base, base_scene_revision=base,
                      asset_hashes={**t.asset_hashes.model_dump(), "scene": base})
            for t in records(HOLDOUT, "holdout")]
    result = optimize(EXPERIMENT, SPACE, moved, honest(), on_the_grid, check=passing_checks, cost_model=FLAT,
                      holdout=held, confirm=honest(), nuisances=NUISANCE_VALUES, replicates=20)
    assert result["confirmed"]


@pytest.mark.parametrize("wrong", [lambda t: t.trial_key, lambda t: assigned(t).key.model_copy(
    update={"participant": t.humans[0]})])
def test_a_screen_that_names_no_trial_of_the_study_is_refused(wrong):
    with pytest.raises(ValueError, match="not trials of this study"):
        bound(screen=lambda edits: [wrong(t) for t in records(SEARCH)] if edits else [])


def test_the_base_scene_is_its_own_base():
    cohort = [rewritten(t, base_scene_revision="5" * 64) for t in records(SEARCH)]
    with pytest.raises(ValueError, match="not records of the compiled base"):
        optimize(EXPERIMENT, SPACE, cohort, honest(), compiler(SPACE))
    with pytest.raises(ValueError, match="no search trials"):
        bound(cohort=[])


def test_confirmation_needs_a_value_for_every_perturbation():
    with pytest.raises(ValueError, match="no values declared"):
        bound(nuisances={**NUISANCE_VALUES, "load": {}})
