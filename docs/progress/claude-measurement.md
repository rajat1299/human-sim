# Claude evidence log: measurement and integration tests

Owner paths: `studies/measurement/`, `tests/integration/`.

## Build

| | |
| --- | --- |
| Code commit | `87d4542` |
| Depends on | `codex/engine` at `3f460b6` |
| Contracts consumed | `contracts.inputs` (`Record`, `Name`, `Names`, `Vec3`, `unique`), `Trajectory` v1 in the schema request, `hs` CLI |
| Contracts changed | none |

## Tests run (Python 3.13, `uv sync` without the physics and gnm extras)

`uv run pytest -q`: 185 passed, 35 skipped, 1 expected failure, 0 failed.

- 29 skips are mine: 28 full-system acceptance criteria and the physical trial. Each says why
  it is not yet runnable. `HS_REQUIRE_ACCEPTANCE=1` turns them into failures.
- 6 skips are in Codex's tests: GNM weights and MuJoCo are not installed here.
- The expected failure is the schema request below.

## Input and artifact digests (SHA-256)

| File | Digest |
| --- | --- |
| `docs/human-sim/experiment.json` | `e52f73b6f35ece21f5cacf089df5cc44ca850936281eccda6ba9dae3c6612d41` |
| `docs/human-sim/kitchen.json` | `d0891299604827ef77f3b34a399a49e3ff244fa71db90b527775ded8b23aa7d2` |
| `studies/measurement/PROTOCOL.md` | `68147f542f735f6809ef95e9b138bf9f66fa8ed7d4c1c85d8c10f62b25e6e8be` |
| `studies/measurement/registration.template.json` | `301437d3c389f3fc54003c09f5c0529203eab0f76095c092ca77008fb466b0e3` |

No measured data, predictions or evaluation reports exist.

## Status by system

| System | Status | Limits |
| --- | --- | --- |
| Collection protocol | Implemented, unverified | A template. No ethics review, pilot, rig or instruments. |
| Import tools | Implemented and tested on synthetic fixtures | CSV only. No C3D or vendor adapters, no clock-drift or calibration checks. |
| Locked evaluation | Implemented and tested on synthetic fixtures | No model produces `records.Prediction` yet. Statistics not reviewed by a statistician. Deleting the ledger and reimporting from raw exports is not detectable. |
| Engine checks through `hs` | Implemented and tested at proxy level | Translating spheres, planar arm, unsolved ledger. Not acceptance evidence. |
| Full-system acceptance | Absent | Needs `world`, `tasks`, `design`, `studies.analysis` and written checks. |
| Physical validity | Externally blocked | No approval, participants, instruments or data. |

## Review

Four read-only reviews by Claude Opus 5.6 (medium effort). Each of the first three found
ways an unsupported result could still read as eligible, including in fixes made after the
review before it. The fourth found two more and one wrong sentence in the protocol.
The fixes for the fourth review have tests but have not been reviewed.

Known and kept by design: an acceptance criterion whose packages exist but whose check is
unwritten still skips unless `HS_REQUIRE_ACCEPTANCE` is set. Failing by default would turn
the shared suite red as other owners add packages.

The reviews are by another Claude model. No human or statistician has reviewed this.

## Schema request

`Sample` needs world-space landmarks (at least the wrist) so predicted and measured
trajectories can be compared without rerunning a producer's kinematics. Failing example:
`tests/integration/test_schema_requests.py`.

## Next dependency

`world` and `tasks` exports connected to Codex's planner, and `design` / `studies.analysis`.
Then write the acceptance bodies, starting with the fixed-stance versus stepping case on
the real kitchen. CI should set `HS_REQUIRE_ACCEPTANCE=1` for the completion gate only.
