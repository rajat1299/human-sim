# Claude: world and scene compiler

Owner paths: `world/`, `assets/scenes/`. Date: 2026-12-23.

## Commit and dependency

Code at `587d4ff` on `claude/project-thread-tu4yiv`, built on `codex/engine` `3f460b6`.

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

Review round 5 found S1 to S3 on `587d4ff`, and each was rerun by the author. All three were
introduced by the support rebuild in that commit, and in several of these cases the older
`b0ce6c6` answered `fail` or `unknown` correctly. Do not rely on `supported` or on accepted
patches until they are fixed.

| id | input | wrong answer | narrow fix |
|---|---|---|---|
| S1 | a lid, saucer or spoon on a cup; edit `cup.rest_x` | patch `accepted` with the lid held by a few mm of its edge | `world/patch.py` `_holding`: also compare `stands` before and after |
| S2 | two touching cups past a table edge, a parcel against a side panel, a cup floating in a corner | `supported: pass` (side and bottom faces count as support) | `world/scene.py` `contact_points`: only upward-facing triangles |
| S3 | a pan or long-handled measuring cup in the middle of a table | `supported: fail` "overhangs", so patches on the scene are rejected | `world/scene.py` `stands`: use the volume centroid, `unknown` when unsure |

Smaller ones from round 5: a sealed cavity still reads solid when a glTF splits inside and
outside by material; an inward-wound solid core now reads as hollow; an opening with two body
representations, a missing face, or a `Clearance` shape listed first is cut wrongly without
being reported; a `Reference`-only opening marks its wall missing although it was cut; furniture
3 mm above the floor is `unknown`; a floating shelf passes if the cup on it touches a wall; a
jar hanging by its rim is `fail`. From round 4, still open: moving a shelf that another is placed
against is rejected on derived parameters; a georeferenced file is rejected if the edit moves
the lowest point past a whole metre; `mass_kg` accepts negative or non-numeric values;
`validate` is quadratic in triangles (two 1152-triangle concave meshes take 11 s).

## Tests run

| command | result |
|---|---|
| `uv run --no-sync python -m pytest tests world` | 272 passed, 6 skipped, 1 warning |
| `./ci/check.sh` | 114 passed, 6 skipped. It does not collect `world/tests` |
| `python3 docs/human-sim/oracle.py` | matches `expected.json` |

The 6 skips are Codex tests that need GNM weights or mujoco. `world/tests` alone holds 158 tests.
They do not cover S1 to S3. Environment: Python 3.13.18, numpy 2.5.5, pydantic 2.14.4,
ifcopenshell 0.9.0.post1. Python 3.12, which Codex's log uses, was not run. Python 3.11.18 was
last run at 104 world tests, not at this commit.

IFC tests need `uv pip install -r world/requirements-ifc.txt`; without it they skip.

## Review

Five read-only passes by an Opus 5.6 subagent.

| round | reviewed | serious findings | fixed in |
|---|---|---|---|
| 1 | `d78e497` | 5 blockers, 15 should-fix | `b7f9a66` |
| 2 | `b7f9a66` | 4 blockers | `d44f883` |
| 3 | `d44f883` | 7 | `beb8f42` |
| 4 | `b0ce6c6` | 5 | `587d4ff`, by rebuilding support, IFC completeness and cavity handling |
| 5 | `587d4ff` | 3 (S1 to S3 above), all in the support rebuild | open |

Round 5 found no serious bug in the IFC, cavity or loading station changes. No further round
was run, as agreed beforehand.

## Artifact digests

| artifact | sha256 |
|---|---|
| `assets/scenes/kitchen-adjustable.json` | `5d1b6da06cad7c591a50611f58330f024f3dc89bc93e279ba0fcc0c0c5e68ea7` |
| `assets/scenes/kitchen.synthetic.ifc` | `b67b575d042237d7429ac5a6cfc15cc1bb5347b13f509d0093d77a8e09ff5eaa` |
| `assets/scenes/devices/powered-chair.fixture.json` | `b5f3563b913709456e635dc9437f46657cfe520fd44f8088439dea45f7a571ac` |
| compiled kitchen, design `base` | `7fe5570047ce5110562b3545aba7c326dc799fbb478d5d5c81854eeaf5d4dde4` |
| compiled kitchen, design `lower` | `4ecfdf91f17dbdb3d04dae237985c628a87434cb5d8f32f668c3c69127cc6882` |
| compiled kitchen, design `forward` | `c9a00bf88c9abb3ba2afdf903cb39ec7204537554c8c96993a70ee6b9c456fd9` |

The loading station digest changed with its new side screens and roof. All three designs pass every geometric check and report `missing_facts: unknown` (9 facts:
masses, friction, damping, latch, faucet flow).

## Status by system

| system | status | limits |
|---|---|---|
| Parametric kitchen, workstation, loading station, shared aisle | implemented and tested | every dimension, limit and increment is an authored assumption |
| Diagnostic fixture scene | implemented and tested | sight results match `expected.json`; reach margins are the engine's job |
| Convex distance, swept tests, contact windows | implemented and tested | curved and many-edged meshes give depth bounds, so can report unknown |
| Visibility rays (triangle BVH) | implemented and tested | ignores proxy error; BVH is rebuilt per call |
| Pre-trial validation | implemented but unverified | S2, S3 (support); hinge checks are proximity tests |
| Devices in scenes | implemented and tested with an invented envelope | measured chair envelope is externally blocked |
| OBJ, STL, glTF import; GLB export | implemented and tested on synthetic files | GLB carries no joints or proxy error; concave OBJ faces are refused |
| IFC import, export, reimport | implemented and tested on files we authored | openings can be cut wrongly in odd cases; no export from a real design tool (externally blocked); IFC2X3 untested |
| IFC mapped items with a non-zero `MappingOrigin` | implemented but unverified | needs a known-good export to settle the convention |
| Georeferencing | implemented and tested for recording and origin shift | the map conversion is recorded, never applied |
| Copy-only patches | implemented but unverified | S1; IFC supports translations only (`top_y`, `rest_x`, `rest_z`); other edits become instructions |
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
  running any of the 158 world tests.

## Next dependency

The engine's registry resolver can call `compile_scene` for `registry://kitchen/adjustable`.
Still needed from outside: a real IFC export, a measured chair envelope, a cost model, and
measured masses and friction.
