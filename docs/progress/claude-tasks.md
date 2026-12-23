# Evidence log: tasks and scenarios (Claude)

Branch `claude/project-thread-50wyw1`, 23 December 2026. This file is committed with the
code it describes. Depends on world/ (PR 5) at `7ed2af1` (last code change `b0ce6c6`),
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
| Parts loading at a workstation (guard, part, start button) | implemented and tested at task level | `workstation_loading.json` on `registry://workstation/loading`. Part mass, friction and guard hinge facts are unresolved. The guard gate is a procedural rule, see limitations |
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
uv run pytest tasks studies    # 130 tests, about 2 min (door sweeps in assembly checks)
uv run pytest                  # 114 passed, 6 skipped (Codex's suite; GNM weights and mujoco not installed)
uv run pytest world            # 88 passed, 2 skipped
uv run python -m studies.scenarios.load docs/human-sim/experiment.json
```

The 130 is one full run with 127 passing and 3 failing on a mistake in the new test
itself, then a run of those 3 after correcting the test. No other file changed between.

Claude Opus 5.6 (medium effort, read only) reviewed this work six times. The last review
covered the two restored tasks and the fifth round of fixes, and found that both tasks
match their scenes. It found three medium problems: the hand-clearance quota could no
longer be listed, imported doors with an unknown hinge did not block the effort
judgement, and the handoff did not require the lift to be within capacity. Those and
four smaller ones are fixed with tests. These last fixes were not reviewed again. A
random-graph comparison in the last review (12,000 graphs, old against new compiler)
differed only where the new state rules intend it.

## Task digests

- kitchen `a4de387b3e57e3079e60e3801128ac26d9f7cd52f4dade1d92a7557a14b7647a`
- workstation `abdb8640cbd8e0f3180e2fbe1b5c3251c5b60e78a564e2e78a1a35dac6fca54a`
- parts loading `201ebc26a7a8f06c268df14fac5bcf4ad3b7861f310335bfe34bd49d8ccf6925`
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
- The workstation guard is a front panel and two posts, open at the sides and top. The
  compiler requires it open before loading, but nothing geometric stops a reach from the
  side, so treat that gate as a procedural interlock until the scene encloses it.
- world/ creates a `passing_bay` node even with no bay, so a handoff there still compiles
  if the bay depth is set to zero. A test checks the shipped mapping only.
- Scene parameter overrides are checked for impossible mass and friction, but nothing
  asks for the source of a plausible one.
- No door sweep failure was found for any kitchen design, so no test depends on sweeps.
- world/'s progress log lists open findings S1 to S5. S4 (`supported` for an object
  across two supports) and S5 (accepted patches) matter to anything that edits scenes.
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
