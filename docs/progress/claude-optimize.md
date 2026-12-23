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
validation; a second answer for a trial; one witness or certificate digest on two trials; two
designs on one scene revision; a geometry perturbation that moves nothing; compiled values that
do not match an edit whose original value the design space states; one body in two clusters;
held-out bodies that reuse a search body's name, asset hash or cluster.

`recommended` is null and no design is named best or confirmed (`NAME_DESIGNS = False`).

## What it does not show

- A digest says what a record was computed for, not who computed it. An evaluator or compiler
  that stamps a requested record on other work passes. Only an independent verifier can tell.
- A witness or certificate covers the outcome's own content and a digest of the producer's raw
  evidence (`claude-faults.md`). The raw evidence is not carried, so that digest is not checked here.
- `check`, `screen` and the cost model are keyed by edits and are not bound to a scene.
- An edit whose original value the space does not state is not compared with the compiled value.
  No patch is exported for it.
- The old check that the study names the experiment's scenario is gone, since trial records have
  no such field. Scene, seeds, policies and task hashes are still compared.
- `input_digest` must be the same on every record. It is not recomputed from the parsed
  experiment. Task names are not compared with the experiment id; the task hash must match
  what the compiler reports.
- Perturbation values are recorded in the trial. Whether they are large enough to matter is
  not judged. The old "identical to nominal" warning is gone: every record now has its own digest.
- Every run here uses fixtures or the unresolved full ledger. No real evaluator exists.

## Changed for integrators

- A certificate repeated across bodies used to be accepted. Every digest now has to be per trial.
- `screen` keys outside the study raise. They used to be ignored.
- An edit that cannot be compiled stops the search, so `check` has to fail it first.
- The `study` digest in an export preview no longer equals the one `hs compare` reports for the
  same run: `optimize` does not see the raw input that the run digest is built from.

## Review

Claude Opus 5.6, medium effort, read only, on `bb38d16`: no serious finding, 3 medium (one body
counted as several units across teams; a geometry perturbation landing on another design's scene
refused; a screen with the wrong key type silently ignored) and 8 minor. The medium ones and
m3, m8 are fixed with tests in the following commit; the rest are stated above. That commit is
not reviewed.

## Callers

`runtime/design_bridge.py` passes the run's own trial and outcome records. The records
`optimize` derives for the declared designs equal the runtime's, which the CLI export test
exercises.
