# Evidence log: tasks and scenarios (Claude)

Branch `claude/project-thread-50wyw1`, 23 December 2026. This file is committed with the code it describes.
Depends on Codex's `codex/engine` at `3f460b6`.

## Status by system

| system | status | evidence and limits |
| --- | --- | --- |
| Task compiler (`tasks/`) | implemented and tested | Symbolic only: facts, hands, order, access gates. No reach, collision or timing |
| Experiment and task loader, registry | implemented and tested | `studies/scenarios/load.py`, `registry.json` |
| Kitchen scenario | implemented and tested at task level | Input is `docs/human-sim/experiment.json`. No motion was planned |
| Workstation scenario | implemented and tested at task level | Loads as `human-sim.experiment.v1`; Codex's `hs validate` accepts it |
| Shared aisle scenario | implemented and tested at task level | Two actors, handoff, passing bay. Deadlock and passing are geometric and unchecked |
| Scene inventories | fixtures | Object ids, roles and parameter names only. No geometry |
| `contracts.Scene` input | implemented, unverified against world/ | Tested on a scene built from the fixture. world/ was not pushed when this was written |
| `contracts.Task` export | implemented, unverified against a consumer | No runtime code reads it yet |
| Device, capabilities, materials, initial poses, cost model, solver budgets, validation domains | externally blocked | No sourced data. Reported `missing`, so every scenario is `unresolved` |
| Task tolerances, edit bounds | provisional | Authored defaults with no measurement behind them |

## Affected contracts

Reads `Experiment` and `Scene`, writes `Task`. No file in `contracts/` changed.
Local formats: `human-sim.task-spec.v1`, `human-sim.compiled-task.v1`,
`human-sim.scene-inventory.v1`, `human-sim.registry.v1`.

## Tests

```sh
uv sync --frozen
uv run pytest tasks studies    # 93 passed
uv run pytest                  # 114 passed, 6 skipped (Codex's suite; GNM weights and mujoco not installed)
uv run python -m studies.scenarios.load docs/human-sim/experiment.json
```

Three read-only reviews by Claude Opus 5.6 (medium effort): the initial commit, then each
round of fixes. The third found that some second-round fixes had no test that would fail
without them; tests were added with the third-round fixes, which were not reviewed again.
The third reviewer's random-graph checker, updated by the author for the new location rules,
then agreed with the compiler on 60,000 graphs.

## Task digests

- kitchen `a3803642c2011da3c2c993e6c357ba971af68a6303f4b27e679c4f4a3db7c6ae`
- workstation `08e6100e6b5203560aee9e6597a05b980ee545618507b669d4b682c5bd25c812`
- shared aisle `766668fae5fe234ff22b19021915aa8c1af383935c3bf9951afff0295d58189e`

## Current limitations

- The kitchen graph allows an order that cannot finish: move, then close the door, then
  fill. The walk to the door takes the cup away from the basin and no step brings it back.
  It is reported as `dead_end_order`.
- Order search is exhaustive. About 16 mutually independent steps is the practical limit.
- Recovery covers only failures that change nothing. A dropped cup is not expressible.
- `uses` (exclusive resources) and overlap in time are left to the planner.
- `contracts.Task.loads` is exported empty. Measured masses are not carried yet.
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

world/ on the branch: point the registry's scene entries at `world.compile_scene`, pass
its editable parameter names to `tasks.inventory`, and rerun these tests.
