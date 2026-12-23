# Evidence log: tasks and scenarios (Claude)

Branch `claude/project-thread-50wyw1`, 23 December 2026. This file is committed with the
code it describes. Depends on world/ (PR 5) at `7f87df9`, which includes Codex's
`codex/engine` at `3f460b6`.

## Status by system

| system | status | evidence and limits |
| --- | --- | --- |
| Task compiler (`tasks/`) | implemented and tested | Symbolic only: facts, hands, order, access gates. No reach, collision or timing |
| Experiment and task loader, registry | implemented and tested | `studies/scenarios/load.py`, `registry.json` |
| Scenario validation on world/ scenes | implemented and tested | Base and each design are built and checked with `world.validate`; kitchens also with `kitchen_constraints`. A `fail` rejects the scenario, an `unknown` is listed |
| Kitchen scenario | implemented and tested at task level | `docs/human-sim/experiment.json` on `registry://kitchen/adjustable`. No motion was planned |
| Workstation scenario | implemented and tested at task level | Look at the monitor and use the keyboard at `registry://workstation/desk` |
| Shared aisle, narrow and with bay | implemented and tested at task level | Two actors cross a 0.8 m aisle, without and with a 0.6 m bay. Deadlock and passing are geometric and unchecked |
| Parts loading at a workstation (guard, part, start button) | absent | No world/ scene has its objects. Removed in this branch; the earlier fixture version is in commit `e11a040`. Requested from world/ |
| Parcel handoff in the shared aisle | absent | No world/ scene has its objects. The `handoff` op and its unit tests remain; no shipped scenario uses it. Requested from world/ |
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
uv run pytest tasks studies    # 112 passed, about 70 s (door sweeps in assembly checks)
uv run pytest                  # 114 passed, 6 skipped (Codex's suite; GNM weights and mujoco not installed)
uv run pytest world            # 70 passed, 2 skipped
uv run python -m studies.scenarios.load docs/human-sim/experiment.json
```

Claude Opus 5.6 (medium effort, read only) reviewed this work four times: the first
commit, two rounds of fixes, then the third-round fixes together with the world/
integration. Some earlier fixes had no test that would fail without them; tests were added.
The fixes from the fourth review have tests and were not reviewed again. A random-graph
checker written by the third reviewer, updated by the author for the current state rules,
agreed with the compiler on 48,000 graphs. It shares the author's reading of those rules.

## Task digests

- kitchen `03ee3b34948522d8eefa04e44fb85ae9afaa6ab3c18cc9d5fcd5bac5c23933c7`
- workstation `8ceb549da7383f74c8e1066e1b1a5d515abe7f4dff8bc5332c68509dd3da4445`
- shared aisle `b9f503886c1dabe4b545b1ee87858acb96a4fecec213270c5504f529330fbdc1`
- shared aisle with bay `6f8c258bffe649c9bd9c8f7949b81099602bd31a3aff0d89c64141c94174f59e`

## Current limitations

- The kitchen graph allows an order that cannot finish: move, then close the door, then
  fill. The walk to the door takes the cup away from the basin and no step brings it back.
  It is reported as `dead_end_order`.
- Order search is exhaustive. About 16 mutually independent steps is the practical limit.
- Recovery covers only failures that change nothing. A dropped cup is not expressible.
- `uses` (exclusive resources) and overlap in time are left to the planner.
- `contracts.Task.loads` is exported empty. Measured masses are not carried yet.
- Two tasks are absent until world/ has their objects: parts loading and parcel handoff
  (see the table). The acceptance demonstration's object transfer between people is one of
  them. No shipped scenario uses exclusive resources either.
- world/'s keyboard has the role `control` but not `operable`; `tasks.inventory` treats a
  control as operable.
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

1. world/ scenes for parts loading and parcel handoff; then restore both tasks.
2. A consumer of the compiled task or `contracts.Task` in the planner.
