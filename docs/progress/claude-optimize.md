# Claude: optimize() on trial records

23 December 2026. Branched from `main` at `b14352c`. Replaces the interface in
`claude-design.md`. No file in `contracts/` changed.

## What it does

`design.optimize` writes each trial record itself. The caller gives one `contracts.Trial` per
assigned job of the base design (`cohort`, and `holdout` for confirmation), a scene compiler
and an outcome source. For each design and perturbation `optimize` derives the record,
asks for exactly those trials and accepts only `contracts.Outcome` records that name one of
them, re-read from JSON so an edited object is validated again. Search, holdout and nuisance
ledgers are built from those records. The caller can no longer supply a ledger or a label.

```python
result = optimize(experiment, space, cohort, evaluate, compile_scene,
                  check=check, cost_model=costs, holdout=holdout, confirm=confirm,
                  nuisances={"stance": {...}, "friction": {...}, "load": {...}, "geometry": {...}})
# evaluate(trials) / confirm(trials) -> contracts.Outcome records
# compile_scene(edits, geometry) -> design.Compiled(scene_revision, edits, tasks)
```

Rejected: a result for another design, cohort or perturbation; a record edited after
validation; a second answer for a trial; one evidence digest on two trials; two designs or
perturbations on one scene revision; compiled absolute values that do not match the edits;
held-out bodies that reuse a search body's name, asset hash or cluster.

`recommended` is null and no design is named best or confirmed (`NAME_DESIGNS = False`).

## What it does not show

- A digest says what a record was computed for, not who computed it. An evaluator or compiler
  that stamps a requested record on other work passes. Only an independent verifier can tell.
- The witness and certificate digests cannot be recomputed here: the outcome does not carry
  the evidence they cover.
- `check`, `screen` and the cost model are keyed by edits and are not bound to a scene.
- `input_digest` must be the same on every record. It is not recomputed from the parsed
  experiment. Task names are not compared with the experiment id; the task hash must match
  what the compiler reports.
- Perturbation values are recorded in the trial. Whether they are large enough to matter is
  not judged. The old "identical to nominal" warning is gone: every record now has its own digest.
- Every run here uses fixtures or the unresolved full ledger. No real evaluator exists.

## Callers

`runtime/design_bridge.py` passes the run's own trial and outcome records. The records
`optimize` derives for the declared designs equal the runtime's, which the CLI export test
exercises.
