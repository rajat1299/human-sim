# Claude: world and scene compiler

Owner paths: `world/`, `assets/scenes/`. Date: 2026-12-23.

## Commit and dependency

Code at `d44f883` on `claude/project-thread-tu4yiv`, built on `codex/engine` `3f460b6`.

## Affected contracts

- Consumed: `contracts.Scene`, `Node`, `Joint`, `Transform`, `Patch`, `Experiment`, `Fixture`, `Record`.
- No file under `contracts/` or any other Codex path changed.
- World-side records that wrap them are in `world/records.py`: `CompiledScene` and `PatchReport`.

## How to use it

```python
from world import compile_scene, validate, meshes
compiled = compile_scene("registry://kitchen/adjustable")
compiled.scene            # contracts.Scene
meshes(compiled)          # node id -> (world vertices, triangles), for independent checks
validate(compiled)        # pass / fail / unknown before a trial
```

Conventions the shared schema does not state, and world/ assumes: `Joint.pivot` and `axis` are
in the parent frame; `Node.local` is the pose at joint value 0; `Node.parameters` keys starting
`task.` are fixed facts, every other declared key is editable.

## Tests run

| command | result |
|---|---|
| `uv run --no-sync python -m pytest tests world` | 218 passed, 6 skipped, 1 warning |
| `./ci/check.sh` | 114 passed, 6 skipped. It does not collect `world/tests` |
| `python3 docs/human-sim/oracle.py` | matches `expected.json` |

The 6 skips are Codex tests that need GNM weights or mujoco. `world/tests` alone holds 104 tests.
Environment: Python 3.13.18, numpy 2.5.5, pydantic 2.14.4, ifcopenshell 0.9.0.post1. Python 3.12,
which Codex's log uses, was not run; the 104 world tests also pass on Python 3.11.18.

IFC tests need `uv pip install -r world/requirements-ifc.txt`; without it they skip.

## Review

Two read-only passes by an Opus 5.6 subagent.

1. On `d78e497`: 5 blockers, 15 should-fix, 5 minor. Blockers included legal-contact windows that
   let a proxy pass through a solid, and patches accepted when validity was unknown. Fixed in
   `b7f9a66`.
2. On `b7f9a66`: 4 more blockers reproduced (two introduced by the first fix), 5 should-fix,
   3 minor. Fixed in `d44f883`.

**The second round of fixes has tests and a random-shape fuzz, but no independent review.**
Treat the contact, containment and patch-acceptance code as the place to look first.

## Artifact digests

| artifact | sha256 |
|---|---|
| `assets/scenes/kitchen-adjustable.json` | `5d1b6da06cad7c591a50611f58330f024f3dc89bc93e279ba0fcc0c0c5e68ea7` |
| `assets/scenes/kitchen.synthetic.ifc` | `cf6b0d5f0e498eccbb274160a2a0cb212d10fb7c7bbb1928e090dcf8c871b148` |
| `assets/scenes/devices/powered-chair.fixture.json` | `b5f3563b913709456e635dc9437f46657cfe520fd44f8088439dea45f7a571ac` |
| compiled kitchen, design `base` | `9d96996a051591655af394152b4d0d98cab9140390fb7a2544a33da2109ce3d1` |
| compiled kitchen, design `lower` | `24ff13ff1c3e45dda907844aa250e0effa6cf29d56f46e6a037959d1b95d1c08` |
| compiled kitchen, design `forward` | `e82b0c5795f98cfb793310506a301ddfe03c4424a085b1f8fb96981757147258` |

All three designs pass every geometric check and report `missing_facts: unknown` (9 facts:
masses, friction, damping, latch, faucet flow).

## Status by system

| system | status | limits |
|---|---|---|
| Parametric kitchen, workstation, shared aisle | implemented and tested | every dimension, limit and increment is an authored assumption |
| Diagnostic fixture scene | implemented and tested | sight results match `expected.json`; reach margins are the engine's job |
| Convex distance, swept tests, contact windows | implemented and tested | curved and many-edged meshes give depth bounds, so can report unknown |
| Visibility rays (triangle BVH) | implemented and tested | ignores proxy error; BVH is rebuilt per call |
| Pre-trial validation | implemented and tested | hinge and support checks are proximity tests |
| Devices in scenes | implemented and tested with an invented envelope | measured chair envelope is externally blocked |
| OBJ, STL, glTF import; GLB export | implemented and tested on synthetic files | GLB carries no joints or proxy error; concave OBJ faces are refused |
| IFC import, export, reimport | implemented and tested on files we authored | no export from a real design tool (externally blocked); IFC2X3 and openings untested |
| IFC mapped items with a non-zero `MappingOrigin` | implemented but unverified | needs a known-good export to settle the convention |
| Georeferencing | implemented and tested for recording and origin shift | the map conversion is recorded, never applied |
| Copy-only patches | implemented and tested | IFC supports translations only (`top_y`, `rest_x`, `rest_z`); other edits become instructions |
| Budget constraint | externally blocked | no cost model, so always `unknown` |
| Escalation to finer geometry | absent | unbounded separation is reported `unknown` |
| Sweeping against a moving scene object | absent | `sweep_link` holds the scene at fixed joint values |
| BVH broad phase for collision | absent | every collider is visited after a box reject |

## Schema requests for Codex

Each line fails today against `contracts` at `3f460b6`, starting from the rows in
`contracts/examples.v1.json`. All four raise `extra_forbidden`.

| request | failing example | carried meanwhile in |
|---|---|---|
| Geometry behind `render` and `collision` names, and named targets on local frames | `Node` with `"sites": {"grip": [0,0,0]}` | `CompiledScene.assets`, `.sites` |
| Joint kind (spec 05 needs drawer slides) | `Joint` with `"kind": "prismatic"` | `CompiledScene.joint_kinds` |
| Parameter units, bounds and increments | `Node` with `"parameter_bounds": {"top_y": [1.45, 2.1]}` | `CompiledScene.parameter_specs` |
| Unapplied edits, constraint statuses, candidate digest | `Patch` with `"unapplied": ["x"]` | `PatchReport` |

Please also document the frame of `Joint.pivot` and `axis`.

## Requests for Codex's build files

- `pyproject.toml`: add an extra `ifc = ["ifcopenshell==0.9.0.post1"]` and lock it.
  Failing example: after `uv sync --locked`, `python -m world.assets` raises `ImportError`.
- `pyproject.toml`: add `world` to `testpaths`. Failing example: `ci/check.sh` passes without
  running any of the 104 world tests.

## Next dependency

The engine's registry resolver can call `compile_scene` for `registry://kitchen/adjustable`.
Still needed from outside: a real IFC export, a measured chair envelope, a cost model, and
measured masses and friction.
