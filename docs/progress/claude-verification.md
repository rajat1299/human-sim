# Claude: verification of the combined branch

23 December 2026. Started from `codex/integration` at `c28845d`, which holds all five Claude
PRs and Codex's connecting work. Tested code commit: `082eeb9`. Only this log follows it.

## Counts

| run | unchanged `c28845d` | `082eeb9` |
| --- | --- | --- |
| `python -m pytest` | 663 passed, 31 skipped | 697 passed, 31 skipped |
| `tests/browser`, `npm test` (Chromium) | 41 passed | 41 passed |
| `HS_REQUIRE_ACCEPTANCE=1` acceptance | 6 passed, 28 failed | 6 passed, 28 failed |
| `oracle.py` against `expected.json` | not run | matches |

Environment: Linux, Python 3.12.3, `uv sync --locked` with the physics, gnm and ifc extras,
Node 22. Both Python runs and both browser runs had no source change while running.

The 31 skips are 28 acceptance entries and 3 tests in `tests/humans/test_body.py`.
**GNM body weights could not be downloaded** (`huggingface.co` is not allowed from this
environment), so model loading, landmark fitting and posed surfaces are untested. The pinned
GNM source (`69a73d4`) was installed.

## Review

Claude Opus 5.6, medium effort, read only.

| round | scope | result |
| --- | --- | --- |
| 1 | five reviewers over every package | serious findings in runtime, engine, design and world |
| 2 | the fixes | 4 serious gaps or new faults |
| 3 | those fixes | 1 serious (re-saved captures), 3 smaller |
| 4 | those fixes | no serious finding; 2 medium that refuse honest input |

The last change (`082eeb9`, the code digest skipping an editable install's placeholder path)
came after round 4. The browser suite found the fault it fixes. It has a test and no review.

Reused measurement captures were found bypassable in rounds 2 and 3. The cause is that the
importer trusts the export: comparing content cannot prove two captures are independent.
Another round of matching rules would not close that.

## Design recommendations

`recommended` is always null. `optimize()` now also names no best or confirmed design
(`design.search.NAME_DESIGNS = False`), because its ledgers keep only labels: a custom
evaluator could swap designs, pass a different setup as the holdout or skip a nuisance. Fix:
rebuild `optimize()` on typed trial records. Do not patch these one at a time; that was tried
for five rounds.

## Known and not fixed

Update: patch replay, borrowed outcome evidence, re-run or deleted measurement data and the missing
policy were addressed afterwards; see `claude-faults.md` for what is left of each.

None is graded serious, except the first, which is a limit rather than a defect that code
here can remove.

- A capture that was trimmed, resampled, coarsely rounded or given noise imports again.
- Re-running an evaluation, or deleting participants, can turn a metric `eligible`. The
  report warns, the status does not change.
- `world.export_patch` defaults to delta edits. Replaying `reverse_edits` without
  `edit_semantics="absolute"` gives a wrong scene marked accepted.
- A standalone `Outcome` accepts another design's evidence. No code reads one that way today.
- A long-running process stamps results with the code now on disk, not the code it loaded.
- Cancelled jobs keep running and delay other projects' runs.
- The kitchen diagnostic's verifier shares its geometry functions with its solver.
- Motion replay compares floats exactly, so another machine may reject an honest bundle.
- `grasp()` takes no force uncertainty.
- An idle sensor with sub-micro noise can be refused as a reused capture.
- A part-assembled element whose shape is in its children blocks contact invariants.
- Moving `appliance.x` now leaves a patch `unverified` (the counter cannot be proven steady).
- Small studio and world faults: looser parsing inside bundle files, a file missing a whole
  policy shown complete, a patch source race, a crash that leaves a candidate file.

## The 28 strict failures

27 are acceptance bodies nobody has written. 1 is the physical trial.

**Constructed fixtures are enough to write the check (14).** The engine part exists, mostly as
translating spheres or the planar arm, so a pass would be proxy evidence. Whether proxy
evidence may clear a full-system criterion is a choice to make first:
`step_resolves_fixed_stance_failure`, `valid_pose_blocked_approach`, `moving_door_conflict`,
`two_people_narrow_aisle`, `paired_design_comparison`, `replay_without_solver`,
`reproduce_failure_and_unknown`, `validity_labels`, `recover_known_trajectories`,
`impossible_with_certificate`, `mid_swing_collision`, `chair_blocked_footrests`,
`edit_harms_subgroup`, `mirrored_and_equivalent_units`.

Since this count, `second_task_no_code_change` and `reachable_wrist_impossible_grip` got
bodies that run the compiled-scene path (claude-scene-trial.md).

**Needs new engine capability (12).** Most need the missing link from a compiled `world/`
scene and task to an evaluator:
`seated_route` (chair steering and envelope), `object_transfer` and
`reachable_wrist_impossible_grip` (grasp checks joined to motion), `thousand_identities`,
`every_required_policy`, `second_task_no_code_change`, `cli_and_studio_same_hashes`,
`review_patch_roundtrip` (rerun the task on the patched scene), `incremental_rerun`
(dependency tracking), `cross_machine_replay` (tolerances, then a second machine),
`foot_sliding` (feet and gait), `resource_contention` (exclusive resources).

**Needs outside data or physical trials (2).** `resolve_all_assets` (sourced body,
capability and material data) and `test_held_out_physical_trial`.
