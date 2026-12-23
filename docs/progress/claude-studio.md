# Claude studio evidence

Owns studio/, reports/ and tests/browser/. Code commit cf325ff, based on
main 8dfa3fa. It runs only together with codex/engine 3f460b6. Paired analysis also needs
`claude/project-thread-4zq6l4` at fa3f4af (PR #2); without it the studio runs and omits those
figures. Scene checks need `claude/project-thread-tu4yiv` at eeca85d (PR #5), and scenario
state `claude/project-thread-50wyw1` at b6737b9 (PR #3). Without them those flags are refused.

## Affected contracts

Reads `contracts.Experiment`, `Fixture` and `Status`, and Codex's `human-sim.run.v1` records
through `runtime.execution` and `api.client`. Changes no shared schema.
`human-sim.studio-bundle.v0` (reports/bundle.py) is a studio-side view and is provisional.
Requests to Codex, with failing examples: [schema-requests.md](../../reports/schema-requests.md).

## Tests run

| Suite | 3f460b6 only | with PR #2, #5 and #3 too |
| --- | --- | --- |
| `pytest` on the whole merged repository | 157 passed, 10 skipped | 243 passed, 6 skipped, 1 expected failure (PR #2's) |
| `tests/browser: npm test` (Chromium) | 40 passed, 1 skipped | 41 passed |
| `npm run check` in studio/ | clean | clean |

The skips in `tests/browser` are tests that need the other branches. `pytest tests/browser`
alone: 43 passed, 4 skipped with the engine only; 47 passed with everything.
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

The loop was stopped there. The cause was the studio's own summaries of the design records, so
they were removed: each record is now shown field by field under its own names, and the
studio no longer checks whether a recommendation in a file is supported. One more review of
that view found 1 serious problem (deep values pushed out of view), 4 medium and 3 smaller.
**The fixes for that review are not re-reviewed**, and neither are those for the third studio
review above.

The links to PR #5 and #3 had one review: 3 serious (a reopened bundle still saying "computed
here", scenario records not marked stale, the kitchen's own constraints left out), 5 medium and
4 smaller. The serious and medium ones are fixed with tests, except that edited designs get no
scene checks of their own. **Those fixes are not re-reviewed.**

Still open:

- The 3D camera is framed from the first trial shown.
- A run loaded from a file may claim a pass with a margin far past the limit. It is shown
  with that margin and marked unverified, not rejected.
- A search record file is shown as written, including one that contradicts itself.
- A record's names that look like whole numbers are listed first, in number order.
- Scene checks cover a scenario's base scene only. Edited designs show just the names of
  unchecked checks, in the scenario report.
- A `--patch` file is shown as written; it is not checked against `world.PatchReport`.
- `/bundle.json` and `/checks.csv` on the server always serve the run it started with.

## Reproduce

```sh
git merge origin/codex/engine        # 3f460b6
uv sync --locked
git merge origin/claude/project-thread-4zq6l4   # fa3f4af, optional
git merge origin/claude/project-thread-tu4yiv   # eeca85d, optional
git merge origin/claude/project-thread-50wyw1   # b6737b9, optional
uv sync --locked
cd studio && npm ci && npm run build && cd ..
uv run pytest tests/browser
cd tests/browser && npm ci && npm test
```

## Artifact digests (SHA-256)

Built in the cloud session, not committed. The report was rebuilt at the current code with PR #2, #5 and
#3 merged, with the six scenarios loaded; the screenshots are from commit d8cf9d0, before the third review.

| Artifact | SHA-256 |
| --- | --- |
| kitchen-report.html | `9e538b076140efe27756e28365a8b0839c52dd7cabce27713dc27e1a346b57e9` |
| studio-door-collision.png | `89adcb2998382774bed9304dcc1facec251d5035d09a3efee947ec6a6453311f` |
| studio-shelf-lowered.png | `c7c27bbe3500f2c1d8c849cd5a53cf1d783ce95f9973cea529c7111aa005b2c3` |

## Status by system

| System | Status | Evidence and limits |
| --- | --- | --- |
| Run adapters | Implemented and tested | Fixed-stance diagnostic, all nine motion scenarios and the full-task ledger. Saved runs are checked by `runtime.execution.verify` and shown as verified only if running the engine again gives the same result. Service results must rebuild to the stored digest first. |
| 3D cutaway, plan, eye view | Implemented and tested | Boxes, spheres, capsules, meshes and a planar arm. No human surface exists to show. |
| Timeline and replay | Implemented and tested | Synthetic motion only. Poses are interpolated between stored samples. Violation times are the engine's recorded times, not first contact. |
| Evidence inspector | Implemented and tested | Numbers name their check and source. The run records no engine version. Body measurements and descriptive angles name a source but no check. |
| Paired comparison | Implemented and tested | Counts per check or outcome, refusal to pair unpaired runs, bounds from the runtime. With PR #2, its whole record is listed below the comparison. |
| Design records | Implemented and tested | Every field of the paired analysis and of a `--design` file, on the page and in the offline report, not in the CSV. Search records have come from fixture evaluators only. |
| Draft authoring | Implemented and tested | Design edits, identities, seed and raw JSON, validated by the contract. A draft run on the service returns only unknown results. |
| Offline report and CSV | Implemented and tested | One HTML file that makes no network requests. |
| Accessibility | Implemented and tested, partly | axe-core reports no violations and keyboard paths are tested. Nobody has tried it with a screen reader. |
| Forces, verified surface, left and right eye, body groups, ambiguous scene facts | Implemented and tested on invented data only | No engine or scene record supplies them yet. |
| Scene checks, patch reports, scenario state | Implemented and tested | `--scene`, `--patch`, `--scenario`, shown field by field. No studio page applies a patch or runs a scenario. |
| Patch preview, run events and cancellation | Absent | PR #2 withholds a patch for today's runs. |
| Opening an earlier service run | Externally blocked | The api does not return a run's input. |
| `hs studio`, `hs export` of the report | Externally blocked | cli/ and pyproject.toml are Codex's. Use `python -m reports`. |

## Next dependency

Typed checks with numbers and element ids, a run input endpoint and an engine revision from
Codex. An adapter to draw world/ scenes in the 3D view.
