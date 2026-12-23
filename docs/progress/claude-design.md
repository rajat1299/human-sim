# claude / design and study analysis

Owned paths: `design/`, `studies/analysis/`, `tests/design/`.

## Commit and dependency

Built on `codex/engine` at `3f460b6` (contract records from `c5d67fa` and `dece0ba`). The code commits are the ones preceding this file on the branch. No file owned by another agent is edited.

## Affected contracts

Consumed: `contracts.inputs.Experiment`, `contracts.records.Outcome`, `Patch`, `Status`. None changed. Run bundles from `runtime/execution.py` are read by `studies/analysis/runs.py`.

## Tests

`uv run pytest -q` (Python 3.13.18, default dependencies): 174 passed, 6 skipped, 0 failed. The skips are other owners' tests for the optional `physics` and `gnm` extras. `docs/human-sim/oracle.py` matches `expected.json`.

Every outcome the design tests use is a made-up fixture or the supplied diagnostic. **No design has been evaluated by a real simulation.**

Three Opus 5.6 reviews were run. Each found ways to get an unsupported "recommend". The reported cases were fixed and have regression tests. The fixes made after the third review have not been reviewed again.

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
| Constraint, budget and bounds handling, Pareto front, holdout and nuisance confirmation | implemented and tested with fixture evaluators only |
| Grid enumeration, coordinate search, exclusion-bound screen with audit | implemented and tested on toy spaces |
| Patch export to `contracts.Patch` | implemented and tested. Never applied or reimported |
| Run against a real evaluator, scene compiler or constraint check | externally blocked: needs `world/` and an evaluator for edited scenes |
| `hs optimize` and `hs compare` using this code | absent: `runtime/` still has its own comparison and an optimizer that abstains |
| Gradient or mixed-integer proposals, cached reuse across scene revisions | absent |
| Exposure and throughput scores | absent: no outcome field carries them and `experiment.json` does not ask for them |
| Issue locations where trials fail | absent: patches locate the edited element only |

## Interface for integrators

```python
from design import CostModel, DesignSpace, Variable, optimize, export_patch
from studies.analysis import Ledger, Study, compare, ledgers_from_run

result = optimize(experiment, space, study, evaluate, check=check, cost_model=costs,
                  holdout=holdout, confirm=confirm)
```

- `evaluate(design_id, edits, study) -> Ledger`
- `confirm(design_id, edits, study, nuisance) -> Ledger` for `nominal`, `stance`, `friction`, `load`, `geometry`. The ledger sets `nuisance` to the one applied. Only `geometry` may change the scene revision, so carry the others in the trial uncertainty draw.
- `check(edits) -> {constraint: "pass" | "fail" | "unknown"}` (world/)
- `screen(edits) -> trial keys proven to fail` (optional)
- `DesignSpace` comes from world/: variables, source element, allowed deltas, current value, dependent ids, locked flag.
- `Patch.edits` holds absolute new values and `reverse_edits` the originals.

## Current limitations

- No recommendation is made when any declared policy has fewer bodies than `population.identities`. The front and confirmations are still returned and `reasons` states the shortfall. This was decided on 2026-12-23 by the project coordinator (a Claude session), not by the owner, and is one condition in `design/search.py`. No minimum is applied to the holdout cohort.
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

## Next dependency

A scene compiler that yields a `DesignSpace`, constraint check and revision digest, and an evaluator that returns outcomes for an edited scene on a named cohort.
