"""Read a run bundle from runtime/execution.py into one paired ledger per design."""

import json

from contracts.records import Outcome

from .ledger import Ledger, Result, Study, Trial, TrialKey


def ledgers_from_run(run):
    """{design: Ledger}. Only a witness or exclusion certificate counts as cached evidence,
    so unresolved rows are never cancelled as unchanged."""
    source = run["input"]
    scenario = source.get("id", run["scope"])
    trials, results = {}, {}
    for row in run["outcomes"]:
        outcome = Outcome.model_validate_json(json.dumps(row["outcome"]))
        policy = row.get("policy", "default")
        # one body keeps one cluster across its policies and designs
        body = f"identity-{row['identity']}" if "identity" in row else row["pair"]
        key = TrialKey(participant=body, task=scenario, policy=policy, draw=0)
        trials[key] = Trial(key=key, weight=1.0, cluster=body, groups=(("policy", policy),))
        results.setdefault(row["design"], []).append(Result(
            key=key, status=outcome.status, evidence=outcome.witness or outcome.certificate,
            reason=";".join(outcome.reasons) or None, outcome=outcome.trial_key))
    study = Study(scenario=scenario, solver=run["scope"], seed=source.get("seed", 0),
                  trials=tuple(trials.values()))
    # ponytail: v1 outcomes carry no scene revision, so source + design stands in for it
    return {design: Ledger(study=study, design=design, revision=f"{run['source']}:{design}",
                           results=tuple(rows))
            for design, rows in results.items()}
