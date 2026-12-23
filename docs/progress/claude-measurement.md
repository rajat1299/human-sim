# Claude evidence log: measurement and integration tests

Owner paths: `studies/measurement/`, `tests/integration/`.

## Build

| | |
| --- | --- |
| Code commit | `7ce37a4` |
| Depends on | `codex/engine` at `3f460b6` |
| Contracts consumed | `contracts.inputs` (`Record`, `Name`, `Names`, `Vec3`, `unique`), `Trajectory` v1 in the schema request, `hs` CLI |
| Contracts changed | none |

## Tests run (Python 3.13, `uv sync` without the physics and gnm extras)

`uv run pytest -q`: 172 passed, 35 skipped, 1 expected failure, 0 failed.

- 29 skips are mine: 28 full-system acceptance criteria and the physical trial. Each says why
  it is not yet runnable. `HS_REQUIRE_ACCEPTANCE=1` turns them into failures.
- 6 skips are in Codex's tests: GNM weights and MuJoCo are not installed here.
- The expected failure is the schema request below.

## Input and artifact digests (SHA-256)

| File | Digest |
| --- | --- |
| `docs/human-sim/experiment.json` | `e52f73b6f35ece21f5cacf089df5cc44ca850936281eccda6ba9dae3c6612d41` |
| `docs/human-sim/kitchen.json` | `d0891299604827ef77f3b34a399a49e3ff244fa71db90b527775ded8b23aa7d2` |
| `studies/measurement/PROTOCOL.md` | `e86ef138248964ff09ad32df3e550ccbe0a0c1e0f4683476e81927c8b2623841` |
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

Two read-only reviews by Claude Opus 5.6 (medium effort). The first found five ways an
unsupported result could read as eligible, the second found four more that survived or
were introduced. All findings were addressed except one low one (the schema xfail only
checks the public `contracts` names). The fixes after the second review were tested but
not reviewed again.

## Schema request

`Sample` needs world-space landmarks (at least the wrist) so predicted and measured
trajectories can be compared without rerunning a producer's kinematics. Failing example:
`tests/integration/test_schema_requests.py`.

## Next dependency

`world` and `tasks` exports connected to Codex's planner, and `design` / `studies.analysis`.
Then write the acceptance bodies, starting with the fixed-stance versus stepping case on
the real kitchen. CI should set `HS_REQUIRE_ACCEPTANCE=1` for the completion gate only.
