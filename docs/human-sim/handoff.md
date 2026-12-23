# human sim / agent handoff

unpack this directory as docs/human-sim in a shared repository. commit the handoff once. run the agents in separate worktrees from the same commit. do not overwrite existing repository instructions. each agent should read context.md, implementation.md, experiment.json and the four fixture files. the experiment is a target specification with registry references to implement. the numerical fixture is self-contained.

## paste into codex desktop

> own the full human simulation engine core. read docs/human-sim/handoff.md, context.md, implementation.md and both json inputs. inspect the existing repository, preserve unrelated work, and implement all codex-owned systems in the table. publish a small shared contract commit immediately so claude code can consume it. then build the body, motion, physics, population, execution and verification systems against those interfaces. run the supplied oracle and build independent tests. keep moving across unblocked work until the full acceptance demonstration works. do not stop after planning, fixtures, scaffolding or a kitchen demo. integrate the other branch by reviewed commits, run the complete benchmark and report actual evidence, unresolved research dependencies and exact reproduction commands.

## paste into claude code

> own the world, authoring, design and evidence experience for human sim. read docs/human-sim/handoff.md, context.md, implementation.md and both json inputs. inspect the repository and implement all claude-owned systems in the table. begin with the scene compiler, task graph, experiment loader, study tools and replay inspector using explicitly labeled fixtures. consume codex's shared contract commit as soon as available. replace fixture transport with the real service, run live paired comparisons, exercise review patches and ifc round trips and verify in a browser. keep working through every unblocked system. do not stop at a mockup, a viewer or a reduced release. deliver tested commits with reproducible evidence and explicit gaps.

## ownership and integration

| owner | paths under repo root | deliverable and acceptance evidence |
|---|---|---|
| codex | contracts/, root build files, ci/ | schema, generators, public python interfaces, locks and conformance tests. accept experiment.json, reject malformed variants |
| codex | engine/humans/, engine/population/ | pinned gnm integration, capabilities, devices, cohort registry and calibration. show fitted landmarks and covariance tests |
| codex | engine/motion/, engine/physics/ | planning, contact, strategy choice, concurrent actors and fatigue. show tracked trajectories and alternate strategies |
| codex | engine/verify/, tests/reference/ | independent checker, mathematical properties, uncertainty, adversarial planner failures and recorded replay |
| codex | runtime/, api/, cli/ | durable execution, cache, service, sdk and command surface. show recovery, cancellation and cold versus warm benchmarks |
| claude | world/, assets/scenes/ | parametric and imported scenes, spatial queries, devices in scenes, source provenance and copy-only patch application |
| claude | tasks/, studies/scenarios/ | task compiler, kitchen, workstation, shared aisle, fixtures, registry entries and scenario validation |
| claude | design/, studies/analysis/ | paired statistics, uncertainty, optimization, cost constraints, holdouts and regression comparisons |
| claude | studio/, reports/, tests/browser/ | authoring, replay, 3d inspection, accessibility, exports and browser evidence |
| claude | studies/measurement/, tests/integration/ | collection protocol, import tools, locked evaluation and full-system acceptance tests |

codex owns shared schema edits. claude owns generated consumer integration and sends any schema requests with a failing example. each side owns its module tests and local package manifests. codex integrates shared dependency declarations. keep geometry query implementations in world and independent verification queries in engine/verify. exchange meshes and transforms rather than inferred pass flags.

## dependency map

- the shared boundary consists of the records in section 01, the experiment input, fixture input, events and outcome status semantics. publish example payloads with every schema revision. use a versioned branch or commit hash in each integration note.
- world and humans can work independently. combine them at the landmark-in-scene test. verify metres, handedness, eye origin, floor contact and moving target transforms before debugging ik.
- tasks and motion meet at an action trace with preconditions, state effects and interval contacts. physics and verification meet at a recorded trajectory. service and studio meet at an immutable outcome plus evidence references.
- optimization and cohort generation meet at a stable paired trial key. the study pipeline and verifier meet at a versioned validation scope. synthetic and observed manifests stay separate.
- integrate continuously. if a dependency is unavailable, use a contract fixture only in tests and continue other work. never mark a stub, simulated instrument reading or unsupported capability as a verified result.

## operating rules

use local resources by default. keep private data and credentials out of commits. do not incur paid compute, recruit participants or modify external design files without authorization. for missing assets, implement the adapter and explicit missing-data behavior, document the exact asset required and proceed on independent tests.

each worktree maintains a separate evidence log under docs/progress/ named for its owner. include commit, affected contracts, tests run, counts and failures, artifact digests, current limitations and next dependency. classify each system as implemented and tested, implemented but unverified, externally blocked or absent. review each other's assumptions at integration. a green fixture suite alone is insufficient.

## verify the supplied diagnostic

from this directory run the following with python 3. the expected file was generated from the oracle. it checks fixture consistency. the production solver must reproduce its classifications independently.

```sh
python3 oracle.py | diff -u expected.json -
```

the baseline misses reach by 22.6812 mm. lowering and moving forward each permit at least one clear pose. the screen blocks sight alone. these are constructed examples, unrelated to measured users or the outcome of the full experiment.
