"""Read a run bundle from runtime/execution.py into one paired ledger per design."""

import json
from hashlib import sha256

from contracts.records import Outcome

from .ledger import Ledger, Result, Study, Trial, TrialKey


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def ledgers_from_run(run):
    """{design: Ledger}. Only a witness or exclusion certificate counts as cached evidence,
    so unresolved rows are never cancelled as unchanged. The runtime hashes the result alone,
    so the row's pairing digest (shared across designs) is mixed in to identify the trial."""
    source = run["input"]
    population = source.get("population")
    if population and not population["pair_across_designs"]:
        raise ValueError("the run did not pair its population across designs")
    if population and population["weighting"] != "uniform":
        raise ValueError(f"unsupported weighting {population['weighting']}")
    scenario = source.get("id", run["scope"])
    seed = source.get("seed", 0)
    # everything but the designs is held fixed, so it belongs to the study identity
    # the seed is already part of the study digest; leaving it out here lets equal solvers compare equal
    frozen = {k: v for k, v in source.items() if k not in ("designs", "variants", "seed")}
    designs = {d["id"]: d for d in source.get("designs", source.get("variants", []))}
    trials, results = {}, {}
    for row in run["outcomes"]:
        outcome = Outcome.model_validate_json(json.dumps(row["outcome"]))
        policy = row.get("policy", "default")
        # one body keeps one cluster across its policies and designs
        body = f"identity-{seed}-{row['identity']}" if "identity" in row else row["pair"]
        key = TrialKey(participant=body, task=scenario, policy=policy, draw=0)
        trials[key] = Trial(key=key, weight=1.0, cluster=body, groups=(("policy", policy),))
        reference = outcome.witness or outcome.certificate
        results.setdefault(row["design"], []).append(Result(
            key=key, status=outcome.status, evidence=_digest([row["pair"], reference]) if reference else None,
            reason=";".join(outcome.reasons) or None, outcome=outcome.trial_key))
    study = Study(scenario=scenario, solver=f"{run['scope']}:{_digest(frozen)}", seed=seed,
                  trials=tuple(trials.values()))

    def revision(design):
        # ponytail: v1 outcomes carry no scene revision. This names the scene reference and
        # edit so ledgers stay distinct; the "standin:" prefix keeps it out of patches.
        edit = {k: v for k, v in designs.get(design, {}).items() if k != "id"}
        return "standin:" + _digest([source.get("scene", _digest(frozen)), edit or design])

    return {design: Ledger(study=study, design=design, revision=revision(design), results=tuple(rows))
            for design, rows in results.items()}
