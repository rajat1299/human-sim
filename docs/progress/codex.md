# Codex engine evidence

The goal is to verify a whole task against a versioned scene, body and policy. This branch currently verifies particular geometric and dynamics checks. The supplied kitchen experiment cannot yet execute a retrieval. Its ledger contains 6,000 unknown assignments across 1,000 identity slots, two policies and three designs. No solver ran for those assignments. The ledger checks assignment and pairing logic only.

## Integration

Use branch `codex/engine` based on handoff `8dfa3fa`. The v1 records in `c5d67fa` gained nullable elapsed time in `dece0ba`. Use `contracts/v1.ts`, `contracts/v1.schema.json`, `contracts/examples.v1.json` and the two supplied inputs. Python validation also checks references and cross-field invariants. The synthetic motion route input is a local proxy format. Only its sampled trajectory uses the shared trajectory schema.

The local API accepts a token-to-project JSON map in `HS_PROJECT_TOKENS`. Run `.venv/bin/uvicorn --factory api.main:create_app` on loopback. Supply a Bearer token and an Idempotency-Key for POST /experiments. Poll GET /runs/{id}, then request its events and outcomes. Each result row wraps a v1 outcome and pairing metadata. The service accepts synthetic inputs only. Keep tokens and run folders out of Git.

## Reproduce locally

Run these commands in a fresh checkout with uv, Git, curl and Python 3.12 available. The optional GNM backend uses the pinned source checkout. The loader checks the weight digest. Check the source revision separately. This machine already has an offline copy under runs/assets.

```sh
uv sync --locked --python 3.12 --extra physics --extra gnm
mkdir -p runs/assets
git clone --filter=blob:none --sparse https://github.com/google/GNM.git runs/assets/gnm-source
git -C runs/assets/gnm-source sparse-checkout set gnm/shape
git -C runs/assets/gnm-source checkout --detach 69a73d4e70c0daacdb2af9e71cc8e52260868781
curl -fL https://huggingface.co/google/gnm-v4/resolve/8d61589a34a9d2edbaf29a36bf280421f3aab632/v4_0/gnm_body.npz -o runs/assets/gnm_body.npz
```

Use a new destination for each changed input. The cohort writer refuses to overwrite an existing directory.

```sh
export PATH="$PWD/.venv/bin:$PATH"
export HS_GNM_WEIGHTS="$PWD/runs/assets/gnm_body.npz"
export PYTHONPATH="$PWD/runs/assets/gnm-source"
python docs/human-sim/oracle.py | diff -u docs/human-sim/expected.json -
python -m pytest -q
python -m engine.population.probe "$HS_GNM_WEIGHTS" runs/gnm-probe
hs validate docs/human-sim/experiment.json
hs run docs/human-sim/kitchen.json --output runs/fixture
hs verify runs/fixture --independent
hs replay runs/fixture
hs run docs/human-sim/experiment.json --output runs/kitchen
hs verify runs/kitchen --independent
hs optimize runs/kitchen --output runs/designs
hs compare runs/kitchen runs/designs --paired
hs export runs/designs --review-only
for name in fixed step blocked door chair workstation deadlock aisle yield; do
    hs scenario "$name" --output "runs/$name"
    hs verify "runs/$name" --independent
done
hs benchmark --suite complete > runs/benchmark.json
```

## What the checks establish

| Component | Status | Evidence and limits |
| --- | --- | --- |
| Contracts and generated types | Implemented and tested | The conformance tests compare regenerated files, round-trip payloads and reject malformed variants. The schemas cannot establish the truth of supplied evidence. |
| Body and population | Implemented and tested for synthetic geometry | `17369ea` fits registered bind landmarks, loads named controls and checks poses, surface changes, chair rolling, weighted covariance and missing capacity. No licensed reference distribution or validated capability set is available. |
| Motion and verification | Implemented and tested for bounded proxies | `eb07fe6` reproduces all diagnostic fields. A fixed root excludes the goal and a translating root reaches it. Moving panels, footrests and simultaneous actors can invalidate attempts. A failed search leaves other possibilities unresolved. |
| Physics | Implemented and tested for isolated checks | `385d584` replays motor and free-body controls in MuJoCo and checks supplied grip wrenches, fill, slip and fatigue inputs. No whole-body contact model connects these checks to the route planner. |
| Local execution | Implemented and tested | `bf3da02` covers SQLite leases, cache, recovery, cancellation fencing, immutable replay, a process pool, SDK and project isolation. Cancellation prevents publication. It may leave an in-flight calculation running. |
| Full study | Externally blocked and partly absent | Connect Claude's scene and task compilers, device geometry, contact materials, tolerances, initial poses, solver budgets and design data. The registry resolver, whole-body planning, learned strategy models, measured validation, OpenSim comparison, distributed storage and cross-machine replay remain absent. The optimizer abstains. Export previews input edits only. Studio and IFC round trips are pending. |

The saved cohort uses a constructed target and two edits. The two-link distance test admitted 158, 528 and 479 identities respectively. It ignores motion, grip, sight and collision. See [the targets and counts](gnm-probe.json). A second offline run reproduced the coefficients and margins byte for byte. The SHA-256 digests are `fdece51b12db7c8a4a86d0efce2f2a648960ee3996d785e4e8cccf89f4d31728` for the cohort and `927e7e08f2174f6a1ff62107e7cdfe239dc8bfe9e03d83815dde77e4803e9da1` for the margins.

The benchmark reports `complete=false`. It samples independent arm lengths for the planar diagnostic. Each of five repetitions uses a new SQLite store and then reads the cached batch. Timings include serialization, publication and readback. The process pool persists across batches. The first cold sample also includes worker startup. Compare output hashes within each size. These timings cannot predict full-task cost or population coverage.

## Reviewed build

At `50db78b`, the integrated suite passed 120 tests with no skips. Starlette warned that its test client deprecated the installed httpx adapter. The supplied oracle matched exactly and TypeScript compiled in strict mode. All nine synthetic scenarios round-tripped through the installed CLI. The tests include changed evidence with recomputed digests, an invalid fixed-root flag, nonnumeric controls, invalid actuator states and a request to pair unpaired cohorts. A digest establishes content identity. It does not authenticate whoever created a result.

| Artifact | SHA-256 |
| --- | --- |
| Kitchen diagnostic bundle payload | `65896c78940d1048fd14bea64bacfa1b8d95e5ead15840629152a9ae889db5fb` |
| Unresolved full-task ledger payload | `cb58b79da79cd70c74afbfb98f69cb2ac03c10143e69dab2fa2c12afaee65ef1` |
| [Diagnostic benchmark](diagnostic-benchmark.json) | `d14b7d89b29932499e61a4de73128b46bc882a9a67b2349f3ebbe883a92d7a10` |

The next integration check needs Claude's scene and task exports. Confirm the floor, eye midpoint, handedness and moving target transform against the same scene revision before treating motion as a task witness.
