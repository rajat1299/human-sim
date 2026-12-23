"""Search a design space, expose the Pareto front, and recommend only on held-out evidence.

Callables supplied by the integrator:
  evaluate(design_id, edits, study) -> Ledger          search fidelity
  confirm(design_id, edits, study, nuisance) -> Ledger detailed physics, held-out bodies
  check(edits) -> {constraint: "pass" | "fail" | "unknown"}
  screen(edits) -> trial keys PROVEN to fail (an exclusion bound, not a heuristic)

The result never claims a global optimum.
"""

from itertools import product
from math import ceil, fsum

import numpy as np

from studies.analysis.ledger import summarize
from studies.analysis.paired import EPS, compare

from .space import design_id

NUISANCES = ("nominal", "stance", "friction", "load", "geometry")
MINIMIZE = ("cost", "worst_group_loss")
PAIRED = {"effort": "effort", "time": "time_s"}  # minimized, compared trial by trial


def _group_loss(comparison):
    """Worst conservative loss over prespecified groups (the whole study if none)."""
    groups = comparison["groups"].values() or [comparison["change"]]
    return max(0.0, *(-g["lower"] for g in groups))


def _search(space, run, budget, seeds, rng):
    """Enumerate when the grid fits the budget, else coordinate search with restarts."""
    variables = space.searchable
    if space.size <= budget:
        for values in product(*(v.choices for v in variables)):
            run(space.edits({v.name: x for v, x in zip(variables, values)}))
        return True

    # ponytail: coordinate descent on verified mass alone; switch to a MILP or
    # surrogate proposer if interacting variables make it miss candidates.
    seen = {}

    def score(edits):
        if edits not in seen:
            if len(seen) >= budget:
                return None
            seen[edits] = summarize(run(edits))["mass"]["pass"]
        return seen[edits]

    starts = list(seeds)
    stale = 0
    while len(seen) < budget and stale < 100:
        before = len(seen)
        point = dict(starts.pop(0)) if starts else {v.name: v.choices[rng.integers(len(v.choices))]
                                                     for v in variables}
        current = {v.name: point.get(v.name, v.noop) for v in variables}
        best = score(space.edits(current))
        improved = best is not None
        while improved:
            improved = False
            for v in variables:
                for value in v.choices:
                    trial = score(space.edits({**current, v.name: value}))
                    if trial is not None and trial > best + EPS:
                        current[v.name], best, improved = value, trial, True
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


def _dominates(a, b, objectives, ledgers):
    """a is no worse on every objective and better on one. A missing value blocks dominance."""
    gains = []
    for name in objectives:
        if name in PAIRED:
            # ponytail: each pair uses its own common support, so this is not strictly
            # transitive; fit a shared outcome model if fronts start looking inconsistent.
            difference, _ = _paired_metric(ledgers[a["edits"]], ledgers[b["edits"]], PAIRED[name])
            if difference is None:
                if b["objectives"]["verified_task_mass"] == 0:
                    continue  # nothing was completed, so there is nothing to measure
                return False
            gains.append(-difference)
            continue
        x, y = a["objectives"][name], b["objectives"][name]
        if x is None or y is None:
            return False
        gains.append(y - x if name in MINIMIZE else x - y)
    return all(g >= -EPS for g in gains) and any(g > EPS for g in gains)


def _diverse(candidates, limit):
    """Best verified mass first, then whichever differs most from those already kept."""
    remaining = sorted(candidates, key=lambda c: (-c["objectives"]["verified_task_mass"], c["id"]))
    kept = remaining[:1]
    while len(kept) < min(limit, len(remaining)):
        rest = [c for c in remaining if c not in kept]
        kept.append(max(rest, key=lambda c: min(len(set(c["edits"]) ^ set(k["edits"])) for k in kept)))
    return kept


def optimize(experiment, space, study, evaluate, *, check=None, cost_model=None, screen=None,
             holdout=None, confirm=None, max_candidates=256, max_finalists=5,
             max_group_loss=0.0, audit_fraction=0.1, replicates=2000):
    if experiment.search.primary != "verified_task_mass":
        raise ValueError(f"unsupported primary objective {experiment.search.primary}")
    undeclared = set(space.by_name) - set(experiment.search.variables)
    if undeclared:
        raise ValueError(f"variables not declared by the experiment: {sorted(undeclared)}")
    if study.seed != experiment.seed:
        raise ValueError("search study does not use the experiment seed")
    if holdout is not None:
        if holdout.seed != experiment.population.holdout_seed:
            raise ValueError("holdout does not use the experiment holdout seed")
        for unit in (lambda t: t.cluster, lambda t: t.key.participant):
            if {unit(t) for t in study.trials} & {unit(t) for t in holdout.trials}:
                raise ValueError("holdout bodies overlap the search bodies")

    rng = np.random.default_rng(experiment.seed)
    ledgers = {}
    screened = {}

    def checked(ledger, edits, expected):
        if ledger.study.digest != expected.digest or ledger.design != design_id(edits):
            raise ValueError("evaluator returned a ledger for another study or design")
        return ledger

    def run(edits):
        if edits not in ledgers:
            ledgers[edits] = checked(evaluate(design_id(edits), edits, study), edits, study)
        return ledgers[edits]

    baseline = run(())
    base_pass = summarize(baseline)["mass"]["pass"]
    total_weight = fsum(t.weight for t in study.trials)

    excluded = {}

    def gated(edits):
        """Full evaluation unless the exclusion bound already rules out any improvement."""
        if screen is None or edits in ledgers:
            return run(edits)
        keys = set(screen(edits))
        upper = 1 - fsum(t.weight for t in study.trials if t.key in keys) / total_weight
        if upper > base_pass + EPS:
            return run(edits)
        excluded[edits] = keys
        screened[edits] = upper
        # search only needs a score it cannot improve on
        return type(baseline)(study=study, design=design_id(edits), revision="screened", results=())

    declared = [space.edits(dict(d.edits_m)) for d in experiment.designs]
    for edits in declared:
        run(edits)
    exhaustive = _search(space, gated, max_candidates, declared, rng)

    # audit the screen: a seeded sample of what it removed plus everything evaluated anyway.
    # One proven-excluded trial that passes voids the whole screen.
    screen_valid, audited = True, 0
    if screened:
        names = sorted(screened, key=design_id)
        size = max(1, ceil(audit_fraction * len(names)))
        for i in rng.choice(len(names), size=size, replace=False):
            run(names[i])
        audited = size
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
        cost = cost_model.cost(edits) if cost_model else None
        reported = dict(check(edits)) if check else {}
        constraints = {}
        for name in experiment.search.constraints:
            if name == "within_budget":
                if cost is None or cost_model.budget is None:
                    constraints[name] = "unknown"
                else:
                    constraints[name] = "pass" if cost <= cost_model.budget else "fail"
            else:
                constraints[name] = reported.get(name, "unknown")
        comparison = compare(baseline, ledger, replicates=replicates)
        candidates.append({
            "id": design_id(edits), "edits": edits, "cost": cost, "constraints": constraints,
            "summary": summarize(ledger), "comparison": comparison,
            "objectives": {"verified_task_mass": summarize(ledger)["mass"]["pass"], "cost": cost,
                           "worst_group_loss": _group_loss(comparison)},
            "evidence": sorted({r.evidence for r in ledger.results if r.evidence}
                               - {r.evidence for r in baseline.results}),
            "on_front": False, "confirmations": {},
        })

    eligible = [c for c in candidates
                if "fail" not in c["constraints"].values() and c["summary"]["publishable"]]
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
        c["on_front"] = not any(_dominates(other, c, objectives, ledgers)
                                for other in eligible if other is not c)

    reasons = []
    finalists = _diverse([
        c for c in eligible
        if c["on_front"] and c["edits"]
        and set(c["constraints"].values()) <= {"pass"}
        and c["comparison"]["change"]["lower"] > EPS
        and _group_loss(c["comparison"]) <= max_group_loss + EPS
    ], max_finalists)
    if not finalists:
        reasons.append("no candidate has a positive conservative improvement with every constraint met")

    errors = [c["id"] for c in candidates if not c["summary"]["publishable"]]
    qualified = []
    if holdout is None or confirm is None:
        reasons.append("no held-out detailed confirmation was available")
    elif finalists:
        def confirmed(edits, nuisance):
            return checked(confirm(design_id(edits), edits, holdout, nuisance), edits, holdout)

        references = {n: confirmed((), n) for n in NUISANCES}
        errors += [f"base/{n}" for n, ledger in references.items() if not summarize(ledger)["publishable"]]
        for c in finalists:
            ok = True
            for nuisance in NUISANCES:
                result = compare(references[nuisance], confirmed(c["edits"], nuisance),
                                 replicates=replicates)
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

    decision, recommended = "abstain", None
    if errors:
        reasons.append(f"execution errors block a final recommendation: {errors}")
    elif not screen_valid:
        reasons.append("the screening bound was contradicted by a full evaluation; fix it and rerun")
    elif qualified:
        best = [c for c in qualified
                if all(c is o or _dominates(c, o, objectives, ledgers) for o in qualified)]
        if best:
            decision, recommended = "recommend", best[0]["id"]
        else:
            decision = "tradeoffs"
            reasons.append("several confirmed candidates trade objectives against each other")

    return {
        "decision": decision,
        "recommended": recommended,
        "confirmed": [c["id"] for c in qualified],
        "reasons": reasons,
        "candidates": candidates,
        "front": [c["id"] for c in candidates if c["on_front"]],
        "objectives": objectives,
        "unavailable_objectives": [n for n in wanted if n not in objectives],
        "screened_out": {design_id(e): {"verified_upper_bound": u} for e, u in screened.items()},
        "screen_valid": screen_valid,
        "screen_audit_sample": audited,
        "exhaustive": exhaustive and set(experiment.search.variables) <= set(space.by_name),
        "unsearched_variables": sorted(set(experiment.search.variables)
                                       - {v.name for v in space.searchable}),
        "study": study.digest,
        "holdout_study": holdout.digest if holdout else None,
        "scope": "best among evaluated candidates under these assumptions; no global optimum claim",
    }
