# Evidence log: tasks and scenarios (Claude)

Branch `claude/project-thread-50wyw1`, 23 December 2026. This file is committed with the
code it describes. Depends on world/ (PR 5) at `6e6712f`,
which includes Codex's `codex/engine` at `3f460b6`.

## Status by system

| system | status | evidence and limits |
| --- | --- | --- |
| Task compiler (`tasks/`) | implemented and tested | Symbolic only: facts, hands, order, access gates. No reach, collision or timing |
| Experiment and task loader, registry | implemented and tested | `studies/scenarios/load.py`, `registry.json` |
| Scenario validation on world/ scenes | implemented and tested | Base and each design are built and checked with `world.validate`; kitchens also with `kitchen_constraints`. A `fail` rejects the scenario, an `unknown` is listed |
| Kitchen scenario | implemented and tested at task level | `docs/human-sim/experiment.json` on `registry://kitchen/adjustable`. No motion was planned |
| Workstation scenario | implemented and tested at task level | Look at the monitor and use the keyboard at `registry://workstation/desk` |
| Shared aisle, narrow and with bay | implemented and tested at task level | Two actors cross a 0.8 m aisle, without and with a 0.6 m bay. Deadlock and passing are geometric and unchecked |
| Parts loading at a workstation (guard, part, start button) | implemented and tested at task level | `workstation_loading.json` on `registry://workstation/loading`. Part mass, friction and guard hinge facts are unresolved. The guard now has sides and a roof, see limitations |
| Parcel handoff in the shared aisle | implemented and tested at task level | `shared_aisle_handoff.json` on `registry://aisle/narrow-with-bay`. Parcel mass and friction are unresolved. The transfer itself is not verified: `receiver_grasp_verified` is a condition left for a verifier |
| `contracts.Scene` input | implemented and tested | Same kitchen steps and gates as the unit test inventory |
| `contracts.Task` export | implemented, unverified against a consumer | No runtime code reads it yet |
| Capabilities, materials, initial poses, cost model, solver budgets, validation domains | externally blocked | No sourced data. Reported `missing`, so every scenario is `unresolved` |
| Powered chair | fixture | world/'s invented envelope. Not placed in any scenario scene |
| Scene geometry, task tolerances, edit limits | provisional | Design assumptions and authored defaults, none measured |

## Affected contracts

Reads `Experiment` and `Scene`, writes `Task`. No file in `contracts/` changed.
Local formats: `human-sim.task-spec.v1`, `human-sim.compiled-task.v1`,
`human-sim.scene-inventory.v1`, `human-sim.registry.v1`.

## Tests

```sh
uv sync --frozen
uv run pytest tasks studies    # 136 passed, about 2.5 min (door sweeps in assembly checks)
uv run pytest                  # 114 passed, 6 skipped (Codex's suite; GNM weights and mujoco not installed)
uv run pytest world            # 100 passed, 2 skipped (IFC tests skip without ifcopenshell)
uv run python -m studies.scenarios.load docs/human-sim/experiment.json
```

Claude Opus 5.6 (medium effort, read only) reviewed this work seven times. The last review
covered the sixth round of fixes together with the rebuilt scenes. It found the six
scenarios holding, and gaps for imported scenes: missing geometry, undecided checks and
facts an importer did not list could leave an invariant looking judgeable, one broad
`except` hid tracebacks, and three earlier fixes had no test that failed without them.
Those are fixed with tests. These last fixes were not reviewed again.

## Task digests

- kitchen `a4de387b3e57e3079e60e3801128ac26d9f7cd52f4dade1d92a7557a14b7647a`
- workstation `abdb8640cbd8e0f3180e2fbe1b5c3251c5b60e78a564e2e78a1a35dac6fca54a`
- parts loading `87370e4ec4818c329ec3702e59993e6e1d401fccc878159dafe2f14b52009884`
- shared aisle `34a4fd985dc2a6e897c28ebda1981754941bfa89d792b9f32e2320de68e2284f`
- shared aisle with bay `64be4a5421a227f9428e2135cb5d6d2cb6e747095666935eee2d8ec26e1f5d65`
- parcel handoff `35ce427799a29dd36fa3c417be36bbe2f9b2562d45a2dc24c44714c0ba46c566`

## Current limitations

- The kitchen graph allows an order that cannot finish: move, then close the door, then
  fill. The walk to the door takes the cup away from the basin and no step brings it back.
  It is reported as `dead_end_order`.
- Order search is exhaustive. About 16 mutually independent steps is the practical limit.
- Recovery covers only failures that change nothing. A dropped cup is not expressible.
- `uses` (exclusive resources) and overlap in time are left to the planner.
- `contracts.Task.loads` is exported empty. Measured masses are not carried yet.
- The workstation guard leaves a 20 mm gap under its panel, and no opening angle is stated
  for `guard.open`: the reviewer's swept spheres got in at 0.1 to 0.3 rad. A planner or
  verifier has to set both limits. The reviewer also found the guard handle inside the
  panel's swing for the invented powered chair; the loader checks no body or chair reach.
- world/ creates a `passing_bay` node even with no bay, so a handoff there still compiles
  if the bay depth is set to zero. A test checks the shipped mapping only.
- Mass and friction on the built scene are checked for impossible values, but nothing asks
  for the source of a plausible one.
- No door sweep failure was found for any kitchen design, so no test depends on sweeps.
- world/'s progress log lists three wrong answers in `supported` and patch acceptance (its
  S1 to S3). `6e6712f` changes that code afterwards; the log does not yet say they are
  closed, so treat those results with caution. The six scenarios have no failed check.
- An imported IFC cup with no declared support that only touches a wall sideways is
  rejected rather than listed (reproduced on `6e6712f`; reported to world/).
- `tasks.inventory` treats a scene role `control` as also `operable`.
- Initial facts are checked against the scene only for what a graspable object rests on.
- The handoff mentions four fixture files. `kitchen.json`, `expected.json` and `oracle.py`
  were found, plus `experiment.json`. No fourth file was invented.

## Schema and build requests for Codex

Each schema gap has a failing example in `studies/scenarios/tests/test_scenarios.py`.

1. `Action` needs `actor`, `choice`, `recovers`, `deadline_s`, `uses`
   (`test_the_shared_contract_cannot_express_these_yet`).
2. `Task` needs per-step actions with preconditions and effects, `invariants` and access
   `gates` (`test_the_shared_task_record_cannot_carry_these_yet`). It also cannot carry
   hand counts, recovery or step deadlines, so `to_record` refuses those.
3. `Task.tolerances` has no units. Names carry them for now (`cup_tilt_max_rad`).
4. `pyproject.toml`: a built wheel leaves out `registry.json` and the scenario JSON
   (checked with `uv build`). Editable installs work. Add them as package data.
5. `testpaths` is `tests` only, so a bare `pytest` skips `tasks/` and `studies/`.

## Next dependency

1. A consumer of the compiled task or `contracts.Task` in the planner.
2. Sourced capabilities, materials, masses and initial poses.
