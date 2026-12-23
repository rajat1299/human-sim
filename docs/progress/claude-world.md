# Claude: world and scene compiler

Owner paths: `world/`, `assets/scenes/`. Date: 2026-12-23.

## Commit and dependency

Code at `b0ce6c6` on `claude/project-thread-tu4yiv`, built on `codex/engine` `3f460b6`.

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

Other references: `registry://workstation/desk`, `registry://workstation/loading` and
`registry://aisle/shared`. `part` and `parcel` mass and friction are unresolved unless supplied
as overrides. The loading station has no patch export.

Conventions the shared schema does not state, and world/ assumes: `Joint.pivot` and `axis` are
in the parent frame; `Node.local` is the pose at joint value 0; `Node.parameters` keys starting
`task.` are fixed facts, every other declared key is editable.

## Known wrong answers (open)

Review round 4 found these on `b0ce6c6`, and each was rerun by the author. None is fixed. Each
gives a confident answer that is wrong. None showed up in the authored scenes' geometry checks.

| id | input | wrong answer | where |
|---|---|---|---|
| S1 | IFC element with a `Clearance`, `Reference` or `Lighting` solid beside its `Body` | the extra solid is a real obstacle: `nearest` -0.15 m, certain | `world/ifc.py`, geometry loop ignores `NOT_SOLID` |
| S2 | IFC wall whose opening does not convert, or with an `IfcProjectionElement` | doorway reads solid; a sweep through the pilaster is `clear`; nothing marked missing | `world/ifc.py`, features never reconciled |
| S3 | one solid with a sealed cavity (hollow room in OBJ or IFC) | the cavity reads as solid: cup on the floor `fail`, `nearest` in mid-room certain | `world/mesh.py` `components`, outer shell becomes a filled proxy |
| S4 | cup across two slats, board across two trestles | `supported: fail`, patches rejected | `world/scene.py` `rests_over`, one ray per support |
| S5 | shelf 3 mm off its uprights with a cup on it, edit `shelf.top_y` | patch `accepted` with the shelf in mid-air | `world/patch.py`, shelf and cup count as holding each other |

Smaller ones from the same round: moving a shelf that another is placed against is rejected on
derived parameters; a georeferenced file is rejected if the edit moves the lowest point past a
whole metre; many `basin.x` or `appliance.x` kitchen edits end `unverified` ("counter on
base_cabinet"); `mass_kg` accepts negative or non-numeric values; `validate` is quadratic in
triangles (two 1152-triangle concave meshes take 12 s); a floating base object with no
recognised role is not reported.

## Tests run

| command | result |
|---|---|
| `uv run --no-sync python -m pytest tests world` | 252 passed, 6 skipped, 1 warning |
| `./ci/check.sh` | 114 passed, 6 skipped. It does not collect `world/tests` |
| `python3 docs/human-sim/oracle.py` | matches `expected.json` |

The 6 skips are Codex tests that need GNM weights or mujoco. `world/tests` alone holds 138 tests.
They do not cover S1 to S5. Environment: Python 3.13.18, numpy 2.5.5, pydantic 2.14.4,
ifcopenshell 0.9.0.post1. Python 3.12, which Codex's log uses, was not run. Python 3.11.18 was
last run at 104 world tests, not at this commit.

IFC tests need `uv pip install -r world/requirements-ifc.txt`; without it they skip.

## Review

Four read-only passes by an Opus 5.6 subagent. The last one was the limit set for this work.

| round | reviewed | serious findings | fixed in |
|---|---|---|---|
| 1 | `d78e497` | 5 blockers, 15 should-fix | `b7f9a66` |
| 2 | `b7f9a66` | 4 blockers | `d44f883` |
| 3 | `d44f883` | 7 | `beb8f42` |
| 4 | `b0ce6c6` | 5 (S1 to S5) | open |

Round 4 reproduced no false `clear` from the swept tests themselves (2,652 random pass-through
sweeps and 824 deforming ones). The other three classes keep coming back, each from one design
choice:

| class | cause | change that would end it |
|---|---|---|
| IFC partly or wrongly converted | conversion and the completeness check are separate code with different rules | one list per element of bodies, openings and projections, used by both; anything unknown marks it missing |
| support and patch acceptance | support is inferred from local tests (touching, one ray, "was true before") | one contact graph in which everything must trace to a floor or wall; `accepted` needs that proof |
| containment | solids are judged after splitting into connected pieces | keep the source solid whole; filled convex proxy only for a single convex shell |

## Artifact digests

| artifact | sha256 |
|---|---|
| `assets/scenes/kitchen-adjustable.json` | `5d1b6da06cad7c591a50611f58330f024f3dc89bc93e279ba0fcc0c0c5e68ea7` |
| `assets/scenes/kitchen.synthetic.ifc` | `b67b575d042237d7429ac5a6cfc15cc1bb5347b13f509d0093d77a8e09ff5eaa` |
| `assets/scenes/devices/powered-chair.fixture.json` | `b5f3563b913709456e635dc9437f46657cfe520fd44f8088439dea45f7a571ac` |
| compiled kitchen, design `base` | `7fe5570047ce5110562b3545aba7c326dc799fbb478d5d5c81854eeaf5d4dde4` |
| compiled kitchen, design `lower` | `4ecfdf91f17dbdb3d04dae237985c628a87434cb5d8f32f668c3c69127cc6882` |
| compiled kitchen, design `forward` | `c9a00bf88c9abb3ba2afdf903cb39ec7204537554c8c96993a70ee6b9c456fd9` |

All three designs pass every geometric check and report `missing_facts: unknown` (9 facts:
masses, friction, damping, latch, faucet flow).

## Status by system

| system | status | limits |
|---|---|---|
| Parametric kitchen, workstation, loading station, shared aisle | implemented and tested | every dimension, limit and increment is an authored assumption |
| Diagnostic fixture scene | implemented and tested | sight results match `expected.json`; reach margins are the engine's job |
| Convex distance, swept tests, contact windows | implemented and tested | curved and many-edged meshes give depth bounds, so can report unknown |
| Visibility rays (triangle BVH) | implemented and tested | ignores proxy error; BVH is rebuilt per call |
| Pre-trial validation | implemented but unverified | S3, S4; hinge and support checks are proximity tests |
| Devices in scenes | implemented and tested with an invented envelope | measured chair envelope is externally blocked |
| OBJ, STL, glTF import; GLB export | implemented and tested on synthetic files | GLB carries no joints or proxy error; concave OBJ faces are refused |
| IFC import, export, reimport | implemented but unverified | S1, S2; no export from a real design tool (externally blocked); IFC2X3 untested |
| IFC mapped items with a non-zero `MappingOrigin` | implemented but unverified | needs a known-good export to settle the convention |
| Georeferencing | implemented and tested for recording and origin shift | the map conversion is recorded, never applied |
| Copy-only patches | implemented but unverified | S4, S5; IFC supports translations only (`top_y`, `rest_x`, `rest_z`); other edits become instructions |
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
  running any of the 138 world tests.

## Next dependency

The engine's registry resolver can call `compile_scene` for `registry://kitchen/adjustable`.
Still needed from outside: a real IFC export, a measured chair envelope, a cost model, and
measured masses and friction.
