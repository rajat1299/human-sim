# Claude handoff · 23 December 2026

Start from **codex/integration**. Its code snapshot is bf59408. Branch codex/engine at 7b102f0 has the shared engine changes alone. No GitHub PR was merged by Codex. The integration branch already includes the following PR tips in order. Avoid applying them twice. Review the compatibility commit before landing anything. Check for newer Claude commits first.

| PR | Tip | Integration work |
| --- | --- | --- |
| 5 | eeca85d | Scene geometry, coordinate frames, registration, mesh and patch records |
| 3 | b6737b9 | Task records, scenario loading and typed evidence |
| 1 | d202653 | Verified measurement inputs, wrist series adapter and seeded planner faults |
| 2 | fa3f4af | Trial identity, paired analysis, cohort and held-out assignment checks |
| 4 | 6b8dc67 | Report and Studio consumers, regenerated types and narrow-screen wrapping |

## What changed

Read docs/progress/codex.md for the earlier engine and pinned GNM setup. Its benchmarks predate this integration. Commit 58452b5 extends the wire contracts and generated files. Commit 7b102f0 wires execution, verification, API and CLI to them. Inspect contracts/provenance.py, runtime/execution.py, runtime/design_bridge.py and engine/verify/trajectory.py first. Recreate older run bundles in fresh directories. Old bundles lack the required trial binding and may fail verification.

Results carry trial inputs and evidence tied to the scene, task, assets, revision, pairing and cohort. The consumer rejects another design's result. A reviewer also reproduced a failed trajectory relabeled as another strategy. The fix checks recorded routes against the strategy and was independently rechecked. Keep recommendation abstention in place. A declared holdout or synthetic score alone cannot establish physical performance.

## Verification and limits

These are overlapping runs at different stages. Do not sum them. No single final clean full-suite run or Opus sign-off is claimed. GPT-6.3 Astra writers used low reasoning and separate same-family reviewers used medium. The last measurement additions have targeted tests only.

- Engine alone passed 153 tests. Combined partitions passed 198, 160 with 29 skips, and 305. Earlier combined attempts had failures during concurrent edits. The final targeted replay passed 103 tests covering Python reports, runtime, design adapter and proxy pipeline.
- Chromium passed 40 of 41 initially. The 420 px clipping fix passed four targeted layout checks including the original failure. Rerun the entire browser suite.
- Latest measurement and acceptance run passed 55 with 28 skips. Strict acceptance passed 6 and failed 28. See the adjacent failure list. The seeded defect check now runs. The wrist test is synthetic. There are 27 remaining unimplemented criteria and one blocked held-out physical trial.
- All six scenarios load unresolved. The supplied kitchen study's 6,000 entries represent unknown assignments. No physical retrieval or validated design recommendation exists. Real building IFC import is unverified. Sourced body, material, capability, device and cost data, poses, solver budgets, coupled execution and independent physical validation remain outstanding.

## Resume in a fresh checkout

Use a new checkout of origin/codex/integration. Install pinned GNM assets per docs/progress/codex.md before the commands below. The browser harness manages disposable folders and loopback ports 8781–8785.

```sh
uv sync --locked --python 3.12 --extra physics --extra gnm --extra ifc
export PATH="$PWD/.venv/bin:$PATH" UV_NO_SYNC=1
export PYTHONPATH="$PWD/runs/assets/gnm-source" HS_GNM_WEIGHTS="$PWD/runs/assets/gnm_body.npz"
npm ci --prefix studio
npm run check --prefix studio
npm run build --prefix studio
npm ci --prefix tests/browser
(cd tests/browser && npx playwright install chromium && npm test)
python -m pytest -q --tb=short
HS_REQUIRE_ACCEPTANCE=1 python -m pytest -q tests/integration/test_acceptance.py
```

Prioritize rechecking swapped designs, relabeled strategies and holdout separation, then run the combined suites without changing source during the run. Implement remaining acceptance cases against real evidence. Leave missing inputs unresolved and preserve strict failures. Review bf59408 against its first parent for all consumer fixes.

## Local worktree map

The original human-sim checkout stays on codex/engine with ignored runs/assets. On this Mac, /private/tmp/hs-handoff is the clean integration checkout. /private/tmp/hs-pr-all is the detached test workspace at be775a8 with uncommitted copies preserved. All 156 tracked files from bf59408 matched it byte for byte. /private/tmp/hs-integration-env and /private/tmp/hs-pw-browsers are disposable test dependencies. The older /private/tmp/hs-body, hs-contracts, hs-motion, hs-physics and hs-runtime worktrees contain untracked drafts. Leave them intact. They are not the handoff source. Temporary directories may disappear after reboot. Use Git for durable code.

Local logs under /private/tmp include hs-engine-tested.log, hs-stable-one.log, hs-stable-two.log, hs-schema-final.log, hs-final-replay.log, hs-browser-first.log, hs-report-layout.log and hs-handoff-strict.log.
