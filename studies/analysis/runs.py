"""Build paired ledgers only from independently checked runtime bundles."""

import json

from contracts.provenance import canonical_digest
from contracts.records import Outcome
from runtime.execution import verify_run

from .ledger import Ledger, Study, assigned, observed


def ledgers_from_run(run):
    """Recompute evidence before trusting any assignment or status in the bundle."""
    verify_run(run)
    source = run["input"]
    population = source.get("population")
    if population and not population["pair_across_designs"]:
        raise ValueError("the run did not pair its population across designs")
    if population and population["weighting"] != "uniform":
        raise ValueError(f"unsupported weighting {population['weighting']}")
    frozen = {k: v for k, v in source.items() if k not in ("designs", "variants", "seed")}
    designs = {d["id"]: d for d in source.get("designs", source.get("variants", []))}
    trials, results, revisions, nuisances = {}, {}, {}, {}
    settings = set()
    seeds = set()
    for row in run["outcomes"]:
        outcome = Outcome.model_validate_json(json.dumps(row["outcome"]))
        record = outcome.trial
        design = record.design
        trial = assigned(record)
        if trials.setdefault(trial.key, trial) != trial:
            raise ValueError("inconsistent paired assignment")
        settings.add(canonical_digest([record.fidelity, record.solver_config]))
        seeds.add(record.seeds["cohort"])
        revision = record.scene_revision or "standin:" + canonical_digest(
            [record.scene, designs.get(design, design)])
        if (revisions.setdefault(design, revision) != revision
                or nuisances.setdefault(design, record.nuisance) != record.nuisance):
            raise ValueError("inconsistent scene revision or nuisance")
        results.setdefault(design, []).append(observed(outcome))
    if len(seeds) != 1:
        raise ValueError("expected one cohort seed")
    study = Study(scenario=source.get("id", run["scope"]), seed=seeds.pop(),
                  solver=canonical_digest([run["scope"], frozen, sorted(settings)]),
                  trials=tuple(trials.values()))
    return {design: Ledger(study=study, design=design, revision=revisions[design],
                           nuisance=nuisances[design], results=tuple(rows))
            for design, rows in results.items()}
