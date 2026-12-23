# Claude: world and scene compiler

Owner paths: `world/`, `assets/scenes/`. Date: 2026-12-23.

## Commit and dependency

Code at `01c4c95` on `claude/project-thread-tu4yiv`, built on `codex/engine` `3f460b6`.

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

Left from the review of the support code on `6e6712f`. None was graded serious there, and none
is fixed.

| check says | input |
|---|---|
| `fail` | an object wedged in a taper (a cup inside a wider tumbler, touching only the walls); new in `6e6712f` |
| `fail` | an object hung by a lip thinner than 2 mm; a board held down from above (a weight, a slot) |
| `pass` | a tray with a tall load on its overhanging end (loads on top are ignored) |
| `pass` | an object balanced on a pipe or ball |
| `pass` | a board on a trestle that declares no support and floats; a shelf held only by a cup touching a wall |
| `pass` | a centre of mass exactly on an edge; two stacked sheets 1 mm thick past a table edge |
| varies | a tilted object: `unknown` or `fail` depending on how finely its underside is meshed |

`validate` checks steadiness only for objects with the `rests` role, so a lid without it that
already tips in the source file is not reported. A patch loses `accepted` only when an edit
takes a proof of steadiness away or may have turned doubt into a fall.

Outside the support check, from earlier rounds: a sealed cavity still reads solid when a glTF
splits inside and outside by material; an inward-wound solid core reads as hollow; an opening
with two body representations, a missing face, or a `Clearance` shape listed first is cut wrongly
without being reported; a `Reference`-only opening marks its wall missing although it was cut;
furniture 3 mm above the floor is `unknown`; moving a shelf that another is placed against is
rejected on derived parameters; a georeferenced file is rejected if the edit moves the lowest
point past a whole metre; `mass_kg` accepts negative or non-numeric values; `validate` is
quadratic in triangles (two 1152-triangle concave meshes take 11 s).

## Old and new support rules

`world/tests/test_support.py` runs the `b0ce6c6` rule and the current `stands` on 4,000
generated layouts whose answer is known in closed form. The new rule gave no wrong answer (also
on four other seeds). They differ on 1,790:

| new | old | layouts | why |
|---|---|---|---|
| right | unknown | 1,377 | nothing was declared to hold the object, so the old rule did not look; nothing is under it |
| right | pass | 137 | something lay under the middle of the box, but a long part put the weight outside the object's own contact |
| right | fail | 127 | the object bridged two slats and the middle was over the gap |
| unknown | pass or fail | 149 | weight and box middle fall on different sides of the edge, so it depends on the material |

The layouts are boxes on flat tops at one height. They do not include the cases in the table
above. `validate` reports an object with no declared support and nothing under it as `unknown`
rather than using `stands`' `False`.

## Tests run

| command | result |
|---|---|
| `uv run --no-sync python -m pytest tests world` | 281 passed, 6 skipped, 1 warning |
| `./ci/check.sh` | 114 passed, 6 skipped. It does not collect `world/tests` |
| `python3 docs/human-sim/oracle.py` | matches `expected.json` |

The 6 skips are Codex tests that need GNM weights or mujoco. `world/tests` alone holds 167 tests. Environment: Python 3.13.18, numpy 2.5.5, pydantic 2.14.4,
ifcopenshell 0.9.0.post1. Python 3.12, which Codex's log uses, was not run. Python 3.11.18 was
last run at 104 world tests, not at this commit.

IFC tests need `uv pip install -r world/requirements-ifc.txt`; without it they skip.

## Review

Six read-only passes by an Opus 5.6 subagent.

| round | reviewed | serious findings | fixed in |
|---|---|---|---|
| 1 | `d78e497` | 5 blockers, 15 should-fix | `b7f9a66` |
| 2 | `b7f9a66` | 4 blockers | `d44f883` |
| 3 | `d44f883` | 7 | `beb8f42` |
| 4 | `b0ce6c6` | 5 | `587d4ff`, rebuilding support, IFC completeness and cavity handling |
| 5 | `587d4ff` | 3, all in the support rebuild | `6e6712f` |
| 6 | `6e6712f`, support code only | 1: a patch accepted when an object went from doubtful to tipping | the commit after it |

**The two changes made after round 6 have tests but no independent review:** that patch fix,
and reporting an undeclared object that is only touched from the side as `unknown`.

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
| Pre-trial validation | implemented but unverified | support cases listed above; hinge checks are proximity tests |
| Devices in scenes | implemented and tested with an invented envelope | measured chair envelope is externally blocked |
| OBJ, STL, glTF import; GLB export | implemented and tested on synthetic files | GLB carries no joints or proxy error; concave OBJ faces are refused |
| IFC import, export, reimport | implemented and tested on files we authored | openings can be cut wrongly in odd cases; no export from a real design tool (externally blocked); IFC2X3 untested |
| IFC mapped items with a non-zero `MappingOrigin` | implemented but unverified | needs a known-good export to settle the convention |
| Georeferencing | implemented and tested for recording and origin shift | the map conversion is recorded, never applied |
| Copy-only patches | implemented but unverified | inherits the support cases above; IFC supports translations only (`top_y`, `rest_x`, `rest_z`); other edits become instructions |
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
  running any of the 167 world tests.

## Next dependency

The engine's registry resolver can call `compile_scene` for `registry://kitchen/adjustable`.
Still needed from outside: a real IFC export, a measured chair envelope, a cost model, and
measured masses and friction.
