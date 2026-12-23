# Claude studio evidence

Owns studio/, reports/ and tests/browser/. Code commit 8f9afc9, based on
main 8dfa3fa. It runs only together with codex/engine 3f460b6. Paired analysis also needs
`claude/project-thread-4zq6l4` at fa3f4af (PR #2); without it the studio runs and omits those
figures.

## Affected contracts

Reads `contracts.Experiment`, `Fixture` and `Status`, and Codex's `human-sim.run.v1` records
through `runtime.execution` and `api.client`. Changes no shared schema.
`human-sim.studio-bundle.v0` (reports/bundle.py) is a studio-side view and is provisional.
Requests to Codex, with failing examples: [schema-requests.md](../../reports/schema-requests.md).

## Tests run

| Suite | With 3f460b6 | With 3f460b6 and fa3f4af |
| --- | --- | --- |
| `pytest tests/browser` (adapters, exports, server, api round trip) | 35 passed, 1 skipped (needs PR #2) | all passed |
| `tests/browser: npm test` (Chromium) | 39 passed | 39 passed |
| `pytest` on the whole merged repository | 149 passed, 7 skipped | 232 passed, 6 skipped, 1 expected failure (PR #2's) |
| `npm run check` in studio/ | clean | clean |

`oracle.py | diff expected.json` matched when the studio was first built.

## Review

Opus 5.6 read and ran the code without editing it, six times in all.

Studio, on 3f460b6:

1. 19 numbered problems and several smaller ones, mostly places a screen could mislead.
2. 5 serious, 6 medium and several smaller ones, including altered evidence shown as verified.
3. No serious problem, 4 medium and 9 smaller ones. These were then fixed, not re-reviewed.

The connection to PR #2, written after that:

1. 1 serious: a row marked confirmed showed the search-stage change, not the held-out one.
2. 1 serious: an unresolved verdict was replaced by "none could be lost".
3. 1 serious: a real loss was rounded to 0.000 beside a recommendation.

**The loop was stopped here, as the coordinator set it, without a clean review.** The third
round's findings are fixed and tested; no reviewer has checked those fixes. What kept
recurring: the studio condenses a loosely typed search result into short wording, and each
time a qualifier was lost or softened. Treat the search record panel as the least proven part.
A typed record from design/ would remove most of that guesswork.

Still open:

- The 3D camera is framed from the first trial shown.
- A run loaded from a file may claim a pass with a margin far past the limit. It is shown
  with that margin and marked unverified, not rejected.
- A hand-edited search record can still hold contradictions, such as a held-out verdict that
  disagrees with its own figures.
- `/bundle.json` and `/checks.csv` on the server always serve the run it started with.

## Reproduce

```sh
git merge origin/codex/engine        # 3f460b6
uv sync --locked
git merge origin/claude/project-thread-4zq6l4   # fa3f4af, optional
uv sync --locked
cd studio && npm ci && npm run build && cd ..
uv run pytest tests/browser
cd tests/browser && npm ci && npm test
```

## Artifact digests (SHA-256)

Built in the cloud session, not committed. The report was rebuilt at the current code with PR #2
merged; the screenshots are from commit d8cf9d0, before the third review.

| Artifact | SHA-256 |
| --- | --- |
| kitchen-report.html | `a090a3d87e4367cc249251e0cf78e6d0bd944b734a7fea8a03559610fe52a57d` |
| studio-door-collision.png | `89adcb2998382774bed9304dcc1facec251d5035d09a3efee947ec6a6453311f` |
| studio-shelf-lowered.png | `c7c27bbe3500f2c1d8c849cd5a53cf1d783ce95f9973cea529c7111aa005b2c3` |

## Status by system

| System | Status | Evidence and limits |
| --- | --- | --- |
| Run adapters | Implemented and tested | Fixed-stance diagnostic, all nine motion scenarios and the full-task ledger. Saved runs are checked by `runtime.execution.verify` and shown as verified only if running the engine again gives the same result. Service results must rebuild to the stored digest first. |
| 3D cutaway, plan, eye view | Implemented and tested | Boxes, spheres, capsules, meshes and a planar arm. No human surface exists to show. |
| Timeline and replay | Implemented and tested | Synthetic motion only. Poses are interpolated between stored samples. Violation times are the engine's recorded times, not first contact. |
| Evidence inspector | Implemented and tested | Numbers name their check and source. The run records no engine version. Body measurements and descriptive angles name a source but no check. |
| Paired comparison | Implemented and tested | Counts per check or outcome, refusal to pair unpaired runs, bounds from the runtime. With PR #2, its verdict, lost and gained shares, worst group and sampling interval. |
| Design search record | Implemented and tested on fixture evaluators only | `--design` shows a `design.optimize` result as that file's claim. Nothing ties it to the run shown. No real simulation has produced one. |
| Draft authoring | Implemented and tested | Design edits, identities, seed and raw JSON, validated by the contract. A draft run on the service returns only unknown results. |
| Offline report and CSV | Implemented and tested | One HTML file that makes no network requests. |
| Accessibility | Implemented and tested, partly | axe-core reports no violations and keyboard paths are tested. Nobody has tried it with a screen reader. |
| Forces, verified surface, left and right eye, body groups, ambiguous scene facts | Implemented and tested on invented data only | No engine or scene record supplies them yet. |
| World and task results from other Claude branches | Absent | PR #5 and #3 were still changing. |
| Patch preview, run events and cancellation | Absent | PR #2 withholds a patch for today's runs. |
| Opening an earlier service run | Externally blocked | The api does not return a run's input. |
| `hs studio`, `hs export` of the report | Externally blocked | cli/ and pyproject.toml are Codex's. Use `python -m reports`. |

## Next dependency

Typed checks with numbers and element ids, a run input endpoint and an engine revision from
Codex. Scene records from world/ to draw the real kitchen.
