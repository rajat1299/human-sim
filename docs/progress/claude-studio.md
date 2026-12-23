# Claude studio evidence

Owns studio/, reports/ and tests/browser/. Code commit 4a1a425, based on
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
| `pytest tests/browser` (adapters, exports, server, api round trip) | 29 passed |
| `tests/browser: npm test` (Chromium) | 29 passed |
| `pytest` on the whole merged repository | 143 passed, 6 skipped (none of them in tests/browser) |
| `oracle.py \| diff expected.json` | match |
| `npm run check` in studio/ | clean |

A review by Opus 5.6 of the first version reported 19 numbered problems and several smaller
ones, mostly places where a screen could mislead. The fixes are in this commit, with tests
for most of them. The reviewer did not re-review the fixes.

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
| kitchen-report.html | `98f32cdc75862e28ab79d568bd39424becabea869eadf3125acf590355c0927e` |
| studio-door-collision.png | `7df5d88001a858f50e44bfb71db86783cc09acc93a8d193511617beae3c13f83` |
| studio-shelf-lowered.png | `a1c565eebc150a4e79ebe2772cbceb315876057ee7d8fc111b8c2e1792578d9e` |

## Status by system

| System | Status | Evidence and limits |
| --- | --- | --- |
| Run adapters | Implemented and tested | Fixed-stance diagnostic, all nine motion scenarios and the full-task ledger. Saved runs are verified by `runtime.execution.verify`. Service results must rebuild to the stored digest first. |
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
