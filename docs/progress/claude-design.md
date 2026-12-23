# claude / design and study analysis

Owned paths: `design/`, `studies/analysis/`, `tests/design/`.

## Commit and dependency

Built on `codex/engine` at `3f460b6` (contract records from `c5d67fa` and `dece0ba`). The code commits are the ones preceding this file on the branch. No file owned by another agent is edited.

## Affected contracts

Consumed: `contracts.inputs.Experiment`, `contracts.records.Outcome`, `Patch`, `Status`. None changed. Run bundles from `runtime/execution.py` are read by `studies/analysis/runs.py`.

## Tests

`uv run pytest -q` (Python 3.13.18, default dependencies): 196 passed, 6 skipped, 1 expected failure (the provenance example), 0 failed. The skips are other owners' tests for the optional `physics` and `gnm` extras. `docs/human-sim/oracle.py` matches `expected.json`.

Every outcome the design tests use is a made-up fixture or the supplied diagnostic. **No design has been evaluated by a real simulation.**

Five Opus 5.6 reviews were run. Each found ways to get an unsupported "recommend". The reported cases were fixed and have regression tests. The fixes made after the fifth review have not been reviewed, and the review loop was stopped there (see "Open design weakness").

## Input digests (SHA-256)

| File | Digest |
| --- | --- |
| `docs/human-sim/experiment.json` | `e52f73b6f35ece21f5cacf089df5cc44ca850936281eccda6ba9dae3c6612d41` |
| `docs/human-sim/expected.json` | `7257fa1f97c97593db9a198d5975a8083710f3d2525a7002b9e4a6dc204358a3` |
| `docs/human-sim/kitchen.json` | `d0891299604827ef77f3b34a399a49e3ff244fa71db90b527775ded8b23aa7d2` |
| `uv.lock` | `ca20b196a601b762300241fb6ccb6b0cb810b7a3705621a7a0a8eff0d1f20342` |

## Status

| System | Status |
| --- | --- |
| Paired bounds, 4×4 transitions, group losses, cluster bootstrap, regression verdict | implemented and tested |
| Reading runtime run bundles | implemented and tested on the diagnostic and the unresolved full ledger. Bounds match `runtime.execution.compare` on the diagnostic |
| **Automatic recommendation** (`decision == "recommend"`) | **implemented but unverified**. Fixture tests only, unreachable under today's contract, and nothing binds a result to what produced it (see "Schema request: provenance") |
| Constraint, budget and bounds handling, Pareto front, holdout and nuisance confirmation | implemented and tested with fixture evaluators only |
| Grid enumeration, coordinate search, exclusion-bound screen with audit | implemented and tested on toy spaces |
| Patch export to `contracts.Patch` | implemented and tested. Never applied or reimported |
| Run against a real evaluator, scene compiler or constraint check | externally blocked: needs `world/` and an evaluator for edited scenes |
| `hs optimize` and `hs compare` using this code | absent: `runtime/` still has its own comparison and an optimizer that abstains |
| Gradient or mixed-integer proposals, cached reuse across scene revisions | absent |
| Exposure and throughput scores | absent: no outcome field carries them and `experiment.json` does not ask for them |
| Issue locations where trials fail | absent: patches locate the edited element only |

## Interface for integrators

Superseded on 23 December 2026 by `claude-optimize.md`.

```python
from design import CostModel, DesignSpace, Variable, optimize, export_patch
from studies.analysis import Ledger, Study, compare, ledgers_from_run

result = optimize(experiment, space, study, evaluate, check=check, cost_model=costs,
                  holdout=holdout, confirm=confirm)
```

- `evaluate(design_id, edits, study) -> Ledger`
- Every evidence digest covers all inputs, including body, policy, task, draw and nuisance. One witness never answers for two trials.
- `confirm(design_id, edits, study, nuisance) -> Ledger` for `nominal`, `stance`, `friction`, `load`, `geometry`. The ledger sets `nuisance` to the one applied. Only `geometry` may change the scene revision, so carry the others in the trial uncertainty draw.
- `check(edits) -> {constraint: "pass" | "fail" | "unknown"}` (world/)
- `screen(edits) -> trial keys proven to fail` (optional)
- `DesignSpace` comes from world/: variables, source element, allowed deltas, current value, dependent ids, locked flag, and `base_revision`, the scene revision those values were read from.
- `Patch.edits` holds absolute new values and `reverse_edits` the originals.

## Current limitations

- **Under today's contract `optimize()` cannot recommend anything.** It abstains unless every declared policy and task has at least the declared number of independent bodies, both searched (`population.identities`) and held out (`population.holdout_identities`, which `contracts/` does not have). The recommending path is exercised only by the test fixture `Sized`, which adds that field. The front and confirmations are still returned and `reasons` states what is missing. Both conditions were decided on 2026-12-23 by the project coordinator (a Claude session), not by the owner.
- The sampling interval is reported and does not gate the decision.
- The nuisance declaration is trusted. An evaluator that labels a run without applying the perturbation cannot be detected from ledgers; wholly identical evidence is only flagged.
- Study and holdout must cover exactly the declared policies, with equal weights and draws per body. Only `uniform` weighting is accepted.
- Losses are limited per policy, task, policy × task cell and prespecified group (also within each cell).
- No group loss limit or budget is declared in `experiment.json`. The default limit is zero loss. A missing cost model leaves `within_budget` unknown, so nothing is recommended.
- v1 outcomes carry no scene revision, so ledgers read from a run use a `standin:` revision and `export_patch` writes no contract patch for them.
- The coordinate search climbs on verified mass only and can miss interacting edits.

## Schema requests (codex owns contracts/)

Each example is rejected by the current models. To reproduce, validate the `contracts/examples.v1.json` payload (or the input) with the added field.

| Request | Failing example | Current error | Why |
| --- | --- | --- | --- |
| Scene revision on each outcome or run | `Outcome` + `"scene_revision": "abc"` | `extra_forbidden` | stale-base refusal and patch export |
| Pairing identity (participant, task, policy, draw, weight, cluster, groups) | not expressible: `Outcome` has one opaque `trial_key` | | pairing now relies on runtime row fields |
| Task effort and duration | `Outcome` + `"effort": 1.0, "task_time_s": 2.0` | `extra_forbidden` | `elapsed_s` is compute time, not task time |
| Stated edit semantics | `Patch` + `"edit_semantics": "absolute"` | `extra_forbidden` | the experiment uses deltas; the patch example looks absolute |
| Group loss limit | `Experiment.search` + `"max_group_loss": 0.0` | `extra_forbidden` | the declared constraint has nowhere to live |
| Categorical design edits | `Design` `{"id": "x", "edits_m": [["door.hinge_side", "left"]]}` | `float_type` | `door.hinge_side` is a declared search variable |

## What `hs optimize` and `hs compare` need to call this code

`runtime/` still uses its own comparison and an optimizer that always abstains. Codex owns it.

1. `hs compare`: build both sides with `ledgers_from_run` and call `compare`. This works on today's run bundles.
2. `hs optimize`: call `design.optimize`. It needs from `runtime/` an `evaluate` that runs an edited scene on a named cohort, a `confirm` that applies each of the five nuisances and declares it, a holdout cohort drawn with `population.holdout_seed`, and a distinct scene revision per design.
3. From `world/`: the `DesignSpace` with current values, and the constraint `check`.
4. From a registry: a `CostModel` with a budget.
5. `hs export`: call `export_patch`, which withholds the contract patch until revisions are real scene digests.

## Open design weakness: provenance

Five review rounds each found a new way to an unsupported recommendation. `optimize()` accepts loosely described inputs (free-form evidence digests and revisions, labels, a design space and cohort plans supplied separately) and checks after the fact that they belong together. Each round found another link nothing checked, and one tightening rejected valid runtime output.

### Schema request: provenance (codex: `contracts/`, `runtime/`)

`Outcome` names its inputs only through an opaque `trial_key`. `Trial` already has `scene`, `task`, `humans`, `policy`, `uncertainty_draw`, `seeds`, `solver_config` and `asset_hashes`, but no outcome carries it and nothing checks the key against it.

| Where | Field | Binds |
| --- | --- | --- |
| `Trial` | `scene_revision`: SHA-256 of the compiled scene after edits (today `scene` is a name) | geometry |
| `Trial` | `base_scene_revision` and `edits`: absolute values | which design, from which base |
| `Trial.asset_hashes` | one entry for each of `humans`, the `task` and the scene, keys fixed by the contract | body and task content |
| `Trial` | `nuisance`: name or null, with its values in `uncertainty_draw` | perturbation applied |
| `Trial` | `fidelity`: name, with budget in `solver_config` | search or detailed physics |
| `Trial.trial_key` | validator: SHA-256 of the canonical JSON of every other `Trial` field | all of the above |
| `Outcome` | `trial`: the whole `Trial`, with `trial_key` required to equal `trial.trial_key` | result to inputs |
| `Outcome.witness`, `certificate` | digest over `trial_key` and the evidence (today: evidence only) | evidence to one trial |
| `Experiment.population` | `holdout_identities` | held-out cohort size |

With these, `ledgers_from_run` can take pairing, revision and nuisance from the record instead of from caller labels, and the checks in `design/search.py` compare records instead of guessing. A digest still does not authenticate who wrote a result, and only an independent verifier can show the result is right.

Failing example, kept as a strict expected failure so it turns red once the gap closes:
`tests/design/test_run_adapter.py::test_a_result_computed_for_another_design_is_rejected`.
It files the lowered-shelf result as the baseline. `Outcome` validates it, `ledgers_from_run` accepts it, and the baseline pass mass goes from 0.0 to 1.0. `runtime.verify` does reject this one, because the diagnostic's geometry can be recomputed. A full-task result has no such check.

## Next dependency

A scene compiler that yields a `DesignSpace`, constraint check and revision digest, and an evaluator that returns outcomes for an edited scene on a named cohort.
