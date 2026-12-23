# Claude studio evidence

Owns studio/, reports/ and tests/browser/. Code commit fc60b8e, based on
main 8dfa3fa. It runs only together with codex/engine 3f460b6. Tested as that merge, from a
fresh clone.

## Affected contracts

Reads `contracts.Experiment`, `Fixture` and `Status`, and Codex's `human-sim.run.v1` records
through `runtime.execution` and `api.client`. Changes no shared schema.
`human-sim.studio-bundle.v0` (reports/bundle.py) is a studio-side view and is provisional.
Requests to Codex, with failing examples: [schema-requests.md](../../reports/schema-requests.md).

## Tests run

| Suite | Result |
| --- | --- |
| `pytest tests/browser` (adapters, exports, server, api round trip) | 33 passed |
| `tests/browser: npm test` (Chromium) | 32 passed |
| `pytest` on the whole merged repository | 147 passed, 6 skipped (none of them in tests/browser) |
| `oracle.py \| diff expected.json` | match |
| `npm run check` in studio/ | clean |

## Review

Opus 5.6 reviewed the code twice, reading and running it without editing.

1. The first review reported 19 numbered problems and several smaller ones, mostly places
   where a screen could mislead.
2. The second review checked those fixes and found 5 serious, 6 medium and several smaller
   problems. The serious ones: a redefined design shown as current, altered evidence shown as
   verified, a CSV without the run's labels, a stale "Valid" message and one tab's run
   replacing another's.

The fixes for the second review are in this commit, with tests for the serious ones and most
of the rest. **No reviewer has checked those last fixes.** The author reran the second
review's forged-run cases: each loads as unverified or is rejected.

Still open:

- The 3D camera is framed from the first trial shown.
- A run loaded from a file may claim a pass with a margin far past the limit. It is shown
  with that margin and marked unverified, not rejected.

## Reproduce

```sh
git merge origin/codex/engine        # 3f460b6
uv sync --locked
cd studio && npm ci && npm run build && cd ..
uv run pytest tests/browser
cd tests/browser && npm ci && npm test
```

## Artifact digests (SHA-256)

Built in the cloud session, not committed. Rebuilding changes the revision shown on the page.

| Artifact | SHA-256 |
| --- | --- |
| kitchen-report.html | `8094f6dc8b99625df6cfde738e3b02b33c2d274a802c4dae9eee098ced57b593` |
| studio-door-collision.png | `89adcb2998382774bed9304dcc1facec251d5035d09a3efee947ec6a6453311f` |
| studio-shelf-lowered.png | `c7c27bbe3500f2c1d8c849cd5a53cf1d783ce95f9973cea529c7111aa005b2c3` |

## Status by system

| System | Status | Evidence and limits |
| --- | --- | --- |
| Run adapters | Implemented and tested | Fixed-stance diagnostic, all nine motion scenarios and the full-task ledger. Saved runs are checked by `runtime.execution.verify` and shown as verified only if running the engine again gives the same result. Service results must rebuild to the stored digest first. |
| 3D cutaway, plan, eye view | Implemented and tested | Boxes, spheres, capsules, meshes and a planar arm. No human surface exists to show. |
| Timeline and replay | Implemented and tested | Synthetic motion only. Poses are interpolated between stored samples. Violation times are the engine's recorded times, not first contact. |
| Evidence inspector | Implemented and tested | Numbers name their check and source. The run records no engine version. Body measurements and descriptive angles name a source but no check. |
| Paired comparison | Implemented and tested | Counts per check or outcome, refusal to pair unpaired runs, bounds from the runtime. |
| Draft authoring | Implemented and tested | Design edits, identities, seed and raw JSON, validated by the contract. A draft run on the service returns only unknown results. |
| Offline report and CSV | Implemented and tested | One HTML file that makes no network requests. |
| Accessibility | Implemented and tested, partly | axe-core reports no violations and keyboard paths are tested. Nobody has tried it with a screen reader. |
| Forces, verified surface, left and right eye, body groups, ambiguous scene facts | Implemented and tested on invented data only | No engine or scene record supplies them yet. |
| World, task and design results from other Claude branches | Absent | The studio does not yet read their scenes, tasks, patches or paired statistics. |
| Patch preview, optimization view, run events and cancellation | Absent | The optimizer abstains, and its reason is shown as text. |
| Opening an earlier service run | Externally blocked | The api does not return a run's input. |
| `hs studio`, `hs export` of the report | Externally blocked | cli/ and pyproject.toml are Codex's. Use `python -m reports`. |

## Next dependency

Typed checks with numbers and element ids, a run input endpoint and an engine revision from
Codex. Scene records from world/ to draw the real kitchen.
