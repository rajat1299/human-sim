"""Search a design space, expose the Pareto front, and rank edits for review.

Callables supplied by the integrator:
  evaluate(design_id, edits, study) -> Ledger          search fidelity
  confirm(design_id, edits, study, nuisance) -> Ledger detailed physics, held-out bodies
  check(edits) -> {constraint: "pass" | "fail" | "unknown"}
  screen(edits) -> trial keys PROVEN to fail (an exclusion bound, not a heuristic)

An evidence digest must cover every input, including body, policy, task, draw and nuisance,
so one witness never answers for two trials. Every edited scene needs its own revision. A confirmation ledger declares the nuisance it
applied. Geometry must report a moved scene revision; the others must report the one that
was searched, so carry them in the trial's uncertainty draw rather than in the scene. The
declaration is trusted: identical evidence is flagged but cannot prove a run was skipped.

The result never claims a global optimum.
"""

from collections.abc import Callable, Iterable
from hashlib import sha256
from itertools import product
from math import ceil, fsum, prod

import numpy as np

from contracts.inputs import Experiment
from studies.analysis.ledger import Ledger, Study, TrialKey, summarize
from studies.analysis.paired import EPS, compare

from .space import CostModel, DesignSpace, Edits, design_id

NUISANCES = ("nominal", "stance", "friction", "load", "geometry")
MINIMIZE = ("cost", "worst_group_loss")
PAIRED = {"effort": "effort", "time": "time_s"}  # minimized, compared trial by trial


def _group_loss(comparison):
    """Worst conservative loss over the policies and prespecified groups."""
    return max(0.0, *(-g["lower"] for g in comparison["groups"].values()))


def _search(variables, space, score, budget, seeds, rng):
    """Enumerate when the grid fits the budget, else coordinate search with restarts."""
    if prod(len(v.choices) for v in variables) <= budget:
        for values in product(*(v.choices for v in variables)):
            score(space.edits({v.name: x for v, x in zip(variables, values)}))
        return True

    # ponytail: coordinate descent on verified mass alone; switch to a MILP or
    # surrogate proposer if interacting variables make it miss candidates.
    seen = {}

    def visit(edits):
        if edits not in seen:
            if len(seen) >= budget:
                return None
            seen[edits] = score(edits)
        return seen[edits]

    starts = list(seeds)
    stale = 0
    while len(seen) < budget and stale < 100:
        before = len(seen)
        point = dict(starts.pop(0)) if starts else {v.name: v.choices[rng.integers(len(v.choices))]
                                                     for v in variables}
        current = {v.name: point.get(v.name, v.noop) for v in variables}
        best = visit(space.edits(current))
        improved = best is not None
        while improved:
            improved = False
            for v in variables:
                for value in v.choices:
                    found = visit(space.edits({**current, v.name: value}))
                    if found is not None and found > best + EPS:
                        current[v.name], best, improved = value, found, True
        stale = stale + 1 if len(seen) == before else 0
    return False


def _paired_metric(a, b, field):
    """Mean a - b over the trials that pass with a value in both ledgers, and their number."""
    pairs = [(t.weight, getattr(x, field) - getattr(y, field))
             for (t, x), (_, y) in zip(a.rows(), b.rows())
             if x.status == y.status == "pass"
             and getattr(x, field) is not None and getattr(y, field) is not None]
    if not pairs:
        return None, 0
    return fsum(w * d for w, d in pairs) / fsum(w for w, _ in pairs), len(pairs)


def _passed(ledger):
    return {t.key for t, r in ledger.rows() if r.status == "pass"}


def _dominates(a, b, objectives, ledgers):
    """a is no worse on every objective and better on one. A missing value blocks dominance.

    Effort and time are compared trial by trial over common passes. They alone decide only
    between designs that pass the same trials, which keeps the relation free of cycles.
    """
    mine, theirs = ledgers[a["edits"]], ledgers[b["edits"]]
    scalar, paired = [], []
    for name in objectives:
        if name in PAIRED:
            difference, support = _paired_metric(mine, theirs, PAIRED[name])
            if support < len(_passed(mine) & _passed(theirs)):
                return False  # some shared passes are unmeasured
            if difference is None:
                if b["objectives"]["verified_task_mass"] == 0:
                    continue  # nothing was completed, so there is nothing to measure
                return False
            paired.append((-difference, support))
            continue
        x, y = a["objectives"][name], b["objectives"][name]
        if x is None or y is None:
            return False
        scalar.append(y - x if name in MINIMIZE else x - y)
    if any(g < -EPS for g in scalar) or any(g < -EPS for g, _ in paired):
        return False
    if any(g > EPS for g in scalar):
        return True
    passed = _passed(mine)
    return passed == _passed(theirs) and any(g > EPS and n == len(passed) for g, n in paired)


# ponytail: a Ledger keeps only labels, so nothing ties its results to the edits, cohort or
# nuisance they claim. Rebuild optimize() on typed trial records before turning this on.
NAME_DESIGNS = False


def _recommendable(candidate):
    """Every constraint passed and every edit inside the declared bounds and increments."""
    return candidate["within_space"] and set(candidate["constraints"].values()) <= {"pass"}


def _diverse(candidates, limit):
    """Best verified mass first, then whichever differs most from those already kept."""
    remaining = sorted(candidates, key=lambda c: (-c["objectives"]["verified_task_mass"], c["id"]))
    kept = remaining[:1]
    while len(kept) < min(limit, len(remaining)):
        rest = [c for c in remaining if c not in kept]
        kept.append(max(rest, key=lambda c: min(len(set(c["edits"]) ^ set(k["edits"])) for k in kept)))
    return kept


def _validate(experiment, space, study, holdout):
    if experiment.population.weighting != "uniform":
        raise ValueError(f"unsupported weighting {experiment.population.weighting}")
    if experiment.population.holdout_seed == experiment.seed:
        raise ValueError("the holdout seed repeats the search seed")
    if experiment.search.primary != "verified_task_mass":
        raise ValueError(f"unsupported primary objective {experiment.search.primary}")
    declared = {name for d in experiment.designs for name, _ in d.edits_m}
    undeclared = set(space.by_name) - set(experiment.search.variables) - declared
    if undeclared:
        raise ValueError(f"variables not declared by the experiment: {sorted(undeclared)}")
    if not experiment.population.pair_across_designs:
        raise ValueError("designs can only be compared when the population is paired across them")
    if study.scenario != experiment.id:
        raise ValueError("search study is for another scenario than the experiment")
    if study.seed != experiment.seed:
        raise ValueError("search study does not use the experiment seed")
    declared_policies = {p.id for p in experiment.policies}
    for name, cohort in (("study", study), ("holdout", holdout)):
        if cohort is None:
            continue
        if {t.key.policy for t in cohort.trials} != declared_policies:
            raise ValueError(f"{name} trials must cover exactly the declared policies")
        draws = {}
        for t in cohort.trials:
            draws.setdefault((t.key.participant, t.key.task, t.key.policy), set()).add(t.key.draw)
        if len({t.weight for t in cohort.trials}) > 1 or len(set(map(frozenset, draws.values()))) > 1:
            raise ValueError(f"{name} is not uniform: every body needs the same weight and draws")
    if holdout is None:
        return
    if holdout.seed != experiment.population.holdout_seed:
        raise ValueError("holdout does not use the experiment holdout seed")
    for unit in (lambda t: t.cluster, lambda t: t.key.participant):
        if {unit(t) for t in study.trials} & {unit(t) for t in holdout.trials}:
            raise ValueError("holdout bodies overlap the search bodies")
    if holdout.scenario != study.scenario:
        raise ValueError("holdout is for another scenario")
    for what, have in (("task and policy", lambda t: [(t.key.task, t.key.policy)]),
                       ("group in every task and policy",
                        lambda t: [(t.key.task, t.key.policy, g) for g in t.groups])):
        wanted = {x for t in study.trials for x in have(t)}
        if wanted - {x for t in holdout.trials for x in have(t)}:
            raise ValueError(f"holdout does not cover every searched {what}")


def _independent_bodies(cohort, policies):
    """Per policy, the fewest independent units any searched task has."""
    units = {}
    for t in cohort.trials:
        units.setdefault((t.key.policy, t.key.task), set()).add(t.cluster)
    tasks = {task for _, task in units}
    return {p: min(len(units.get((p, task), ())) for task in tasks) for p in policies}


def optimize(experiment: Experiment, space: DesignSpace, study: Study,
             evaluate: Callable[[str, Edits, Study], Ledger], *,
             check: Callable[[Edits], dict[str, str]] | None = None,
             cost_model: CostModel | None = None,
             screen: Callable[[Edits], Iterable[TrialKey]] | None = None,
             holdout: Study | None = None,
             confirm: Callable[[str, Edits, Study, str], Ledger] | None = None,
             max_candidates=256, max_finalists=5,
             audit_fraction=0.1, replicates=2000):
    _validate(experiment, space, study, holdout)
    max_group_loss = experiment.search.max_group_loss
    rng = np.random.default_rng(experiment.seed)
    ledgers, screened, excluded, rejected = {}, {}, {}, {}

    verdicts, witnesses = {}, {}  # evidence -> its status, and the trial a witness was produced for

    def checked(ledger, edits, expected):
        if ledger.study.digest != expected.digest or ledger.design != design_id(edits):
            raise ValueError("evaluator returned a ledger for another study or design")
        for trial, result in ledger.rows():
            if result.evidence and verdicts.setdefault(result.evidence, result.status) != result.status:
                raise ValueError("one evidence digest was reported with two different statuses")
            # exclusion certificates may honestly repeat; a witness may not
            if result.status == "pass" and witnesses.setdefault(result.evidence, trial.key) != trial.key:
                raise ValueError("one witness was reported for two different trials")
        return ledger

    def run(edits):
        if edits not in ledgers:
            ledger = checked(evaluate(design_id(edits), edits, study), edits, study)
            if ledger.nuisance is not None:
                raise ValueError("a search ledger cannot carry a nuisance perturbation")
            if any(ledger.revision == other.revision for other in ledgers.values()):
                raise ValueError(f"{design_id(edits)} was evaluated on another design's scene revision")
            ledgers[edits] = ledger
        return ledgers[edits]

    def constraints_of(edits):
        cost = cost_model.cost(edits) if cost_model else None
        reported = dict(check(edits)) if check else {}
        constraints = dict(reported)  # a reported failure counts even if undeclared
        for name in experiment.search.constraints:
            constraints.setdefault(name, "unknown")
        budget = cost_model.budget if cost_model else None
        if budget is not None or "within_budget" in constraints:
            if budget is None or cost is None:
                priced = "unknown"
            else:
                priced = "pass" if cost <= budget else "fail"
            # a supplied budget is enforced, and a worse verdict reported by check still stands
            verdicts = (priced, reported.get("within_budget", "pass"))
            constraints["within_budget"] = ("fail" if "fail" in verdicts else
                                            "pass" if verdicts == ("pass", "pass") else "unknown")
        return cost, constraints

    def allowed(edits):
        """A known constraint violation is rejected before anything is simulated."""
        cost, constraints = constraints_of(edits)
        if edits and "fail" in constraints.values():
            rejected[edits] = {"id": design_id(edits), "edits": edits, "cost": cost,
                               "constraints": constraints}
            return False
        return True

    baseline = run(())
    base_pass = summarize(baseline)["mass"]["pass"]
    total_weight = fsum(t.weight for t in study.trials)

    def score(edits):
        """Verified mass, or -1 for a candidate that was not worth simulating."""
        if edits not in ledgers:
            if not allowed(edits):
                return -1.0
            if screen is not None:
                keys = set(screen(edits))
                upper = 1 - fsum(t.weight for t in study.trials if t.key in keys) / total_weight
                if upper <= base_pass + EPS:
                    excluded[edits], screened[edits] = keys, upper
                    return -1.0
        return summarize(run(edits))["mass"]["pass"]

    declared = [space.edits(dict(d.edits_m)) for d in experiment.designs]
    for edits in declared:
        if allowed(edits):
            run(edits)
    variables = [v for v in space.searchable if v.name in experiment.search.variables]
    enumerated = _search(variables, space, score, max_candidates, declared, rng)

    # audit the screen: a seeded sample of what it removed plus everything evaluated anyway.
    # One proven-excluded trial that passes voids the whole screen.
    screen_valid, audited = True, 0
    if screened:
        names = sorted(screened, key=design_id)
        audited = max(1, ceil(audit_fraction * len(names)))
        for i in rng.choice(len(names), size=audited, replace=False):
            run(names[i])
        for edits, ledger in ledgers.items():
            keys = excluded[edits] if edits in excluded else set(screen(edits))
            if any(t.key in keys and r.status == "pass" for t, r in ledger.rows()):
                screen_valid = False
        if not screen_valid:
            for edits in names:
                run(edits)
        for edits in list(screened):
            if edits in ledgers:
                del screened[edits]

    candidates = []
    for edits, ledger in ledgers.items():
        cost, constraints = constraints_of(edits)
        comparison = compare(baseline, ledger, replicates=replicates)
        summary = summarize(ledger)
        candidates.append({
            "id": design_id(edits), "edits": edits, "cost": cost, "constraints": constraints,
            # inside declared bounds and increments; anything else is shown but never recommended
            "within_space": space.permits(edits),
            "summary": summary, "comparison": comparison,
            "objectives": {"verified_task_mass": summary["mass"]["pass"], "cost": cost,
                           "worst_group_loss": _group_loss(comparison)},
            "evidence": sorted({r.evidence for r in ledger.results if r.evidence}
                               - {r.evidence for r in baseline.results}),
            "paired_outcomes": tuple((a.outcome, b.outcome)
                                     for (_, a), (_, b) in zip(baseline.rows(), ledger.rows())
                                     if a.outcome and b.outcome),
            "on_front": False, "confirmations": {},
        })

    eligible = [c for c in candidates if c["summary"]["publishable"]]
    for c in candidates:
        c["metric_support"] = {}
        for name, field in PAIRED.items():
            # reported as change from base; dominance compares candidates directly
            c["objectives"][name], c["metric_support"][name] = _paired_metric(
                ledgers[c["edits"]], baseline, field)

    def measured(name):
        if name in PAIRED:
            return any(r.status == "pass" and getattr(r, PAIRED[name]) is not None
                       for c in eligible for r in ledgers[c["edits"]].results)
        return any(c["objectives"].get(name) is not None for c in eligible)

    wanted = ("verified_task_mass", *experiment.search.secondary)
    objectives = [name for name in wanted if measured(name)]
    for c in eligible:
        # a design that could never be recommended cannot push one that could off the front
        c["on_front"] = not any(
            (_recommendable(o) or not _recommendable(c)) and _dominates(o, c, objectives, ledgers)
            for o in eligible if o is not c)

    reasons = []
    improving = [c for c in eligible
                 if c["edits"] and _recommendable(c)
                 and c["comparison"]["change"]["lower"] > EPS
                 and _group_loss(c["comparison"]) <= max_group_loss + EPS]
    finalists = _diverse([c for c in improving if c["on_front"]], max_finalists)
    if not finalists:
        reasons.append("no candidate has a positive conservative improvement with every constraint met")

    errors = [c["id"] for c in candidates if not c["summary"]["publishable"]]
    qualified = []
    if holdout is None or confirm is None:
        reasons.append("no held-out detailed confirmation was available")
    elif finalists:
        def confirmed(edits, nuisance):
            ledger = checked(confirm(design_id(edits), edits, holdout, nuisance), edits, holdout)
            if ledger.nuisance != nuisance:
                raise ValueError(f"evaluator did not declare the {nuisance} perturbation")
            # a geometry perturbation moves the scene and nothing else may
            if (ledger.revision == ledgers[edits].revision) == (nuisance == "geometry"):
                raise ValueError(f"{nuisance} confirmation ran on the wrong scene revision")
            return ledger

        def perturbed(edits):
            out = {n: confirmed(edits, n) for n in NUISANCES}
            for n, ledger in out.items():
                if scenes.setdefault((n, ledger.revision), edits) != edits:
                    raise ValueError(f"two designs share a scene revision in the {n} confirmation")
            nominal = [(r.key, r.evidence) for _, r in out[NUISANCES[0]].rows()]
            for n in NUISANCES[1:]:
                if [(r.key, r.evidence) for _, r in out[n].rows()] == nominal:
                    reasons.append(f"{design_id(edits)}: every {n} result is identical to nominal; "
                                   "check that the evaluator applied it")
            return out

        scenes = {}  # (nuisance, revision) -> design

        references = perturbed(())
        errors += [f"base/{n}" for n, ledger in references.items() if not summarize(ledger)["publishable"]]
        for c in finalists:
            ok = True
            for nuisance, ledger in perturbed(c["edits"]).items():
                result = compare(references[nuisance], ledger, replicates=replicates)
                c["confirmations"][nuisance] = result
                if not result["publishable"]:
                    errors.append(f"{c['id']}/{nuisance}")
                if result["change"]["lower"] <= EPS:
                    ok = False
                    reasons.append(f"{c['id']}: no held-out improvement under {nuisance}")
                if _group_loss(result) > max_group_loss + EPS:
                    ok = False
                    reasons.append(f"{c['id']}: group loss limit exceeded under {nuisance}")
            if ok:
                qualified.append(c)

    # enough independent bodies in every declared policy, both searched and held out
    declared_policies = [p.id for p in experiment.policies]
    held_out_size = experiment.population.holdout_identities
    sizes = [("search", study, experiment.population.identities), ("held-out", holdout, held_out_size)]
    bodies = {name: _independent_bodies(cohort, declared_policies) if cohort else {}
              for name, cohort, _ in sizes}
    short = []
    if not held_out_size:
        short.append("no edit can be recommended: the experiment declares no held-out size "
                     "(population.holdout_identities)")
    for name, _, needed in sizes:
        few = {p: n for p, n in bodies[name].items() if needed is not None and n < needed}
        if few:
            short.append(f"too few {name} bodies to recommend: {few} of {needed} declared per policy")
    reasons += short

    decision, best_candidate = "abstain", None
    if errors:
        reasons.append(f"execution errors block a final recommendation: {errors}")
    elif not screen_valid:
        reasons.append("the screening bound was contradicted by a full evaluation; fix it and rerun")
    elif qualified and not short:
        # A winner must also beat every improvement that was never confirmed, including ones
        # a failed finalist had kept off the front or the finalist limit cut.
        rivals = qualified + [c for c in improving if c not in finalists]
        best = [c for c in qualified
                if all(c is o or _dominates(c, o, objectives, ledgers) for o in rivals)]
        if best:
            best_candidate = best[0]["id"]
            reasons.append("independent verification of full-task search and confirmation evidence is unavailable")
        else:
            decision = "tradeoffs"
            reasons.append("no candidate dominates the others: they tie, trade objectives "
                           "or improvements were left unconfirmed")

    # flags that do not change the decision but that a reader needs beside it
    for winner in (c for c in candidates if c["id"] == best_candidate):
        ahead = [o["id"] for o in eligible
                 if not _recommendable(o) and _dominates(o, winner, objectives, ledgers)]
        if ahead:
            reasons.append(f"{ahead} score at least as well but have unresolved constraints "
                           "or lie outside declared bounds")
    if not any(t.groups for t in study.trials):
        reasons.append("no prespecified groups: losses were limited by policy only")
    cohort = {"declared": experiment.population.identities, "declared_holdout": held_out_size,
              "search_by_policy": bodies["search"], "holdout_by_policy": bodies["held-out"]}

    if holdout is not None and holdout.solver == study.solver:
        reasons.append("confirmation used the same solver configuration as the search")
    if not enumerated:
        reasons.append("the search did not cover the whole grid; a better edit may exist")

    unsearched = sorted(set(experiment.search.variables) - {v.name for v in variables})
    if not NAME_DESIGNS and (best_candidate or qualified):
        best_candidate, qualified = None, []
        reasons.append("no design is named best or confirmed: the results are not bound to typed trials")

    return {
        "decision": decision,
        "recommended": None,
        "best_candidate": best_candidate,
        "confirmed": [c["id"] for c in qualified],
        "reasons": reasons,
        "cohort": cohort,
        "candidates": candidates,
        "rejected": list(rejected.values()),
        "front": [c["id"] for c in candidates if c["on_front"]],
        "objectives": objectives,
        "unavailable_objectives": [n for n in wanted if n not in objectives],
        "screened_out": {design_id(e): {"verified_upper_bound": u} for e, u in screened.items()},
        "screen_valid": screen_valid,
        "screen_audit_sample": audited,
        "exhaustive": enumerated and not unsearched,
        "unsearched_variables": unsearched,
        "study": study.digest,
        "space": sha256(space.model_dump_json().encode()).hexdigest(),
        "holdout_study": holdout.digest if holdout else None,
        "scope": "best among evaluated candidates under these assumptions; no global optimum claim",
    }
