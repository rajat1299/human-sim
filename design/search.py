"""Search a design space, expose the Pareto front, and rank edits for review.

optimize() writes every trial record itself. The caller gives one contracts.Trial per assigned
job of the base design (`cohort`, and `holdout` for confirmation). From those and the compiled
scene, optimize() derives the record for each design and perturbation, asks for exactly those
trials, and accepts only contracts.Outcome records that name one of them. The trial_key digests
design, edits, scene, task, bodies, policy, cohort, seed, draw, fidelity and nuisance, so a
result computed for anything else is rejected. Ledgers are built here, never supplied.

Callables supplied by the integrator:
  compile_scene(edits, geometry) -> Compiled   `geometry` is {} unless that perturbation applies.
      Compiled.edits states the design's values, not the perturbed ones.
  evaluate(trials) -> Outcomes                 search fidelity
  confirm(trials) -> Outcomes                  detailed physics, held-out bodies
  check(edits) -> {constraint: "pass" | "fail" | "unknown"}
  screen(edits) -> studies.analysis.TrialKey values PROVEN to fail (an exclusion bound, not a
      heuristic), built with studies.analysis.ledger.assigned(trial).key

A witness or certificate must be derived from its own trial (contracts.records.outcome_reference),
so one cannot answer for two. compile_scene has no way to say "this edit does not
compile": check() must fail such an edit first, or the search stops with its error.

A digest shows what a record says it was computed for, not who computed it. An evaluator or
compiler that stamps a requested record on other work is not detected here; only an independent
verifier can do that. check, screen and the cost model are keyed by edits and are not bound.

The result never claims a global optimum.
"""

from collections.abc import Callable, Iterable
from hashlib import sha256
from itertools import product
from math import ceil, fsum, isclose, prod

import numpy as np

from contracts.inputs import Experiment, Name, Record
from contracts.provenance import Digest, Trial, canonical_digest, make_trial
from contracts.records import NOT_ASSESSED, SIMULATED_LABEL, SIMULATED_SCOPE, Outcome
from studies.analysis.ledger import Ledger, Study, TrialKey, assigned, observed, summarize
from studies.analysis.paired import EPS, compare

from .space import CostModel, DesignSpace, Edits, design_id

NUISANCES = ("nominal", "stance", "friction", "load", "geometry")
MINIMIZE = ("cost", "worst_group_loss")
PAIRED = {"effort": "effort", "time": "time_s"}  # minimized, compared trial by trial


class Compiled(Record):
    """What the scene compiler made of one set of edits."""

    scene_revision: Digest
    edits: dict[Name, float | str]  # absolute values, as contracts.Trial carries them
    tasks: dict[Name, Digest]  # task name -> digest of the task compiled on this scene


def _revalidated(model, record):
    """Construction and model_copy can skip validators, so read every record back from JSON."""
    return model.model_validate_json(record.model_dump_json())


def _derive(base, design, scene, nuisance=None, uncertainty=()):
    """The record of `base`'s job on a compiled design: the only fields a design may change."""
    if base.task not in scene.tasks:
        raise ValueError(f"the compiled scene has no task {base.task!r}")
    fields = base.model_dump(mode="json", exclude={"trial_key"})
    fields.update(design=design, edits=scene.edits, scene_revision=scene.scene_revision,
                  nuisance=nuisance, uncertainty_draw=dict(uncertainty))
    fields["asset_hashes"].update(scene=scene.scene_revision, task=scene.tasks[base.task])
    return make_trial(**fields)


def _cohort(experiment, trials, name, seed):
    """Read the base design's trial records and the frozen study they state."""
    trials = tuple(_revalidated(Trial, t) for t in trials)
    if not trials:
        raise ValueError(f"no {name} trials")
    if len({(t.input_digest, t.scene, t.base_scene_revision, t.validation_scope,
             t.fidelity, canonical_digest(t.solver_config)) for t in trials}) != 1:
        raise ValueError(f"{name} trials do not share one input, scene and solver configuration")
    first = trials[0]
    if first.scene != experiment.scene or first.base_scene_revision is None:
        raise ValueError(f"{name} trials need the experiment's scene, compiled")
    bodies, hashes, clusters = {}, {}, {}
    for t in trials:
        if t.cohort != name or t.seeds.get("cohort") != seed:
            raise ValueError(f"{name} trials must belong to the {name} cohort and use its seed {seed}")
        for human, asset in t.asset_hashes.humans.items():
            if (bodies.setdefault(human, asset) != asset
                    or (asset and hashes.setdefault(asset, human) != human)):
                raise ValueError(f"{name}: one body has two identities or two asset hashes")
            # teams that share a body are not independent units
            if clusters.setdefault(human, t.cluster) != t.cluster:
                raise ValueError(f"{name}: one body is counted in two clusters")
    study = Study(scenario=experiment.id, seed=seed, trials=tuple(assigned(t) for t in trials),
                  solver=canonical_digest([first.validation_scope, first.input_digest,
                                           first.fidelity, first.solver_config]))
    return study, trials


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


# Records are bound to their trials, but a digest does not show who computed a result. No design
# is named until physical evidence supports it (docs/progress/claude-handoff.md).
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


def _validate(experiment, space):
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


def _validate_cohorts(experiment, study, holdout):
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


def optimize(experiment: Experiment, space: DesignSpace, cohort: Iterable[Trial],
             evaluate: Callable[[tuple[Trial, ...]], Iterable[Outcome]],
             compile_scene: Callable[[Edits, dict[str, float]], Compiled], *,
             check: Callable[[Edits], dict[str, str]] | None = None,
             cost_model: CostModel | None = None,
             screen: Callable[[Edits], Iterable[TrialKey]] | None = None,
             holdout: Iterable[Trial] = (),
             confirm: Callable[[tuple[Trial, ...]], Iterable[Outcome]] | None = None,
             nuisances: dict[str, dict[str, float]] | None = None,
             max_candidates=256, max_finalists=5,
             audit_fraction=0.1, replicates=2000):
    _validate(experiment, space)
    study, cohort = _cohort(experiment, cohort, "search", experiment.seed)
    holdout = tuple(holdout)
    held_study = None
    if holdout:
        held_study, holdout = _cohort(experiment, holdout, "holdout", experiment.population.holdout_seed)
        shared = lambda t: (t.input_digest, t.scene, t.base_scene_revision, t.validation_scope)
        if shared(holdout[0]) != shared(cohort[0]):
            raise ValueError("holdout is for another input or scene than the search")
        for unit in (lambda t: [t.cluster], lambda t: t.humans,
                     lambda t: [h for h in t.asset_hashes.humans.values() if h]):
            if {x for t in cohort for x in unit(t)} & {x for t in holdout for x in unit(t)}:
                raise ValueError("holdout bodies overlap the search bodies")
    _validate_cohorts(experiment, study, held_study)
    if holdout and confirm is not None:
        unset = [n for n in NUISANCES[1:] if not (nuisances or {}).get(n)]
        if unset:
            raise ValueError(f"no values declared for the {unset} perturbations")
    max_group_loss = experiment.search.max_group_loss
    simulated = cohort[0].validation_scope == SIMULATED_SCOPE  # held-out trials share it
    said = {SIMULATED_LABEL, *(f"not_assessed:{name}" for name in NOT_ASSESSED)}
    assumed = set()  # what the outcomes used here say they assumed
    rng = np.random.default_rng(experiment.seed)
    ledgers, screened, excluded, rejected = {}, {}, {}, {}
    declared_ids = {space.edits(dict(d.edits_m)): d.id for d in reversed(experiment.designs)}
    named = lambda edits: declared_ids.get(edits, design_id(edits))  # as contracts.Trial.design
    scenes, revisions = {}, {}  # compiled once; (perturbed, revision) -> the edits it shows

    def compiled(edits, geometry=()):
        key = edits, tuple(sorted(dict(geometry).items()))
        if key in scenes:
            return scenes[key]
        scene = _revalidated(Compiled, compile_scene(edits, dict(geometry)))
        deltas = dict(edits)
        if not deltas.keys() <= scene.edits.keys():
            raise ValueError(f"the compiled scene does not state every edit of {design_id(edits)}")
        for name, value in scene.edits.items():
            variable = space.by_name.get(name)
            if variable is None or variable.original is None:
                if name not in deltas:
                    raise ValueError(f"the compiled scene changed {name}, which was not edited")
                continue
            meant = deltas.get(name, variable.original)
            if name in deltas and not isinstance(meant, str):
                meant += variable.original
            if not (value == meant if isinstance(meant, str) or isinstance(value, str)
                    else isclose(value, meant, abs_tol=1e-6)):
                raise ValueError(f"the compiled scene has {name}={value}, not {meant}")
        # two designs never share a scene, searched or perturbed. A perturbed scene may equal
        # what another design looks like unperturbed, but never its own.
        moved = bool(geometry)
        if revisions.setdefault((moved, scene.scene_revision), edits) != edits:
            raise ValueError(f"{design_id(edits)} compiled to another design's scene revision")
        if moved and scene.scene_revision == compiled(edits).scene_revision:
            raise ValueError(f"the geometry perturbation did not move the {design_id(edits)} scene")
        scenes[key] = scene
        return scene

    def answered(source, trials, edits, frozen):
        """Ask for these trials and accept outcomes for them only. A missing one is an error."""
        wanted, found = {t.trial_key: t for t in trials}, {}
        for record in source(tuple(trials)):
            outcome = _revalidated(Outcome, record)
            # the key is a digest of the whole trial record, so membership is equality
            if outcome.trial_key not in wanted or outcome.trial_key in found:
                raise ValueError("evaluator returned an outcome for a trial it was not asked for, or twice")
            if simulated:
                if outcome.status in ("pass", "fail") and not said <= set(outcome.reasons):
                    raise ValueError("a simulated verdict must say what it did not assess")
                assumed.update(r for r in outcome.reasons
                               if r.startswith(("assumption:", "published:")))
            found[outcome.trial_key] = outcome
        return Ledger(study=frozen, design=design_id(edits), revision=trials[0].scene_revision,
                      nuisance=trials[0].nuisance, results=tuple(map(observed, found.values())))

    def run(edits):
        if edits not in ledgers:
            scene = compiled(edits)
            trials = [_derive(t, named(edits), scene) for t in cohort]
            ledgers[edits] = answered(evaluate, trials, edits, study)
        return ledgers[edits]

    base = compiled(())
    for name, trials in (("search", cohort), ("holdout", holdout)):
        if any(_derive(t, named(()), base) != t or t.base_scene_revision != base.scene_revision
               for t in trials):
            raise ValueError(f"{name} trials are not records of the compiled base design")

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

    study_keys = {t.key for t in study.trials}

    def screened_keys(edits):
        keys = set(screen(edits))
        if not keys <= study_keys:
            raise ValueError("screen returned keys that are not trials of this study")
        return keys

    def score(edits):
        """Verified mass, or -1 for a candidate that was not worth simulating."""
        if edits not in ledgers:
            if not allowed(edits):
                return -1.0
            if screen is not None:
                keys = screened_keys(edits)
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
            keys = excluded[edits] if edits in excluded else screened_keys(edits)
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
    if not holdout or confirm is None:
        reasons.append("no held-out detailed confirmation was available")
    elif finalists:
        def perturbed(edits):
            out = {}
            for n in NUISANCES:
                values = {} if n == "nominal" else nuisances[n]
                scene = compiled(edits, values if n == "geometry" else ())
                trials = [_derive(t, named(edits), scene, n, values) for t in holdout]
                out[n] = answered(confirm, trials, edits, held_study)
            return out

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
    sizes = [("search", study, experiment.population.identities), ("held-out", held_study, held_out_size)]
    bodies = {name: _independent_bodies(frozen, declared_policies) if frozen else {}
              for name, frozen, _ in sizes}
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
    sizes_seen = {"declared": experiment.population.identities, "declared_holdout": held_out_size,
                  "search_by_policy": bodies["search"], "holdout_by_policy": bodies["held-out"]}

    if held_study is not None and held_study.solver == study.solver:
        reasons.append("confirmation used the same solver configuration as the search")
    if not enumerated:
        reasons.append("the search did not cover the whole grid; a better edit may exist")

    unsearched = sorted(set(experiment.search.variables) - {v.name for v in variables})
    # the same decision, under its own key and label; never as best or confirmed
    blocked = errors or short or not screen_valid  # then nothing counts as confirmed either
    verdict = {"label": SIMULATED_LABEL, "recommended": best_candidate,
               "confirmed": [] if blocked else [c["id"] for c in qualified],
               "reasons": list(reasons),
               "assumptions": sorted(assumed), "not_assessed": list(NOT_ASSESSED)} \
        if simulated else None
    if (simulated or not NAME_DESIGNS) and (best_candidate or qualified):
        best_candidate, qualified = None, []
        reasons.append("no design is named best or confirmed: no physical evidence supports these results")

    return {
        "decision": decision,
        "recommended": None,
        "best_candidate": best_candidate,
        "confirmed": [c["id"] for c in qualified],
        "simulated": verdict,
        "reasons": reasons,
        "cohort": sizes_seen,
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
        "holdout_study": held_study.digest if held_study else None,
        "input": cohort[0].input_digest,
        "scope": "best among evaluated candidates under these assumptions; no global optimum claim",
    }
