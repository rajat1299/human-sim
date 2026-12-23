# Claude: proxy checks for the strict acceptance failures

23 December 2026. Branch `claude/project-thread-wca071`, from main at `b14352c`, then updated to `3458dcd` (the `optimize()` rebuild); the design
check was rewritten for its trial-record interface.

## What this is

`tests/integration/test_acceptance_proxy.py` holds a proxy check for each of the 14 strict
entries that `claude-verification.md` lists as checkable with constructed fixtures. Each
function is `test_proxy_<strict id>`, so its body can later move into `test_acceptance.py`.

**No strict entry changed.** All 28 still fail under `HS_REQUIRE_ACCEPTANCE=1`. The stand-ins
are translating spheres, a planar two-link arm and hand-written cohorts, with no compiled
scene or body. Treating proxy evidence as acceptance was decided against by the project
coordinator (not by Rajat).

## What each proxy leaves out

| strict id | not shown by the proxy |
| --- | --- |
| `step_resolves_fixed_stance_failure` | a step: the sphere's root translates, reach is a goal radius |
| `valid_pose_blocked_approach` | a body pose or a searched approach |
| `moving_door_conflict`, `mid_swing_collision` | a compiled door; the panel turns at constant speed |
| `two_people_narrow_aisle` | negotiation or proof of deadlock: one route is authored, three start delays are tried |
| `paired_design_comparison` | a task, a population or a compiled edit; 8 bodies, each counted under 2 policies that do nothing |
| `replay_without_solver` | physics replay; kinematics only |
| `reproduce_failure_and_unknown` | another machine |
| `validity_labels` | a validated output for contrast; none exists, and the labels checked are fixed values |
| `recover_known_trajectories` | search: the waypoint is offered to the planner |
| `impossible_with_certificate` | certificates beyond a fixed root and the two-link annulus |
| `chair_blocked_footrests` | steering, wheels, envelope |
| `edit_harms_subgroup` | the recommendation step: `recommended` is always null today; the harmed subgroup is one body |
| `mirrored_and_equivalent_units` | units for motion trials (SI only); metre fixtures reach the diagnostic function but `hs` accepts only mm; mirroring the arm can only change sight |

## Controls

To see that the checks can fail, faults were put into a copy of the source one at a time (for
example no door collisions, fixed root ignored, optimistic paired bounds, group-loss limit
ignored). The script was a throwaway and is not committed.

The Opus review found faults that survived. Fixed since: `hs verify` not recomputing motion,
a door sampled only at start, middle and end, the goal ignored, and the speed limit ignored.

**Still not caught by any proxy:** the verifier stopping at arrival instead of holding to the
deadline, door thickness ignored, only one person's radius counted between people, moving
boxes frozen. No claim about these is made by the 14.

## Found

`runtime.execution.verify_run` raises `RuntimeError: generator raised StopIteration`, not
`ValueError`, when a bundle's exclusion certificate names an actor the input does not have.
Reproduce: `r = scenario("fixed")`, set
`r["outcomes"][0]["evidence"]["certificate"]["actor"] = "nobody"`, call `verify_run(r)`.
The bundle is still refused and `hs verify` catches `RuntimeError`, but callers that expect
`ValueError` will not. It is in `runtime/`, so it was reported to the thread connecting
scenes to the engine and not changed here.

## Runs

Tested code commit `d781da1` (main `3458dcd` plus this branch). Only this section follows it.

| run | result |
| --- | --- |
| `python -m pytest` | 799 passed, 31 skipped |
| `tests/browser` (Chromium) | 41 passed |
| `HS_REQUIRE_ACCEPTANCE=1` acceptance | 6 passed, 28 failed |

Linux, Python 3.12.3, `uv sync --locked` with the physics, gnm and ifc extras, Node 22. The
browser suite pins Playwright 1.63.0, whose Chromium is not installed here, so it ran with a
temporary config that points at the preinstalled Chromium. The 31 skips are the 28 strict
entries and 3 GNM body tests skipped because I did not download
or point to the body weights.

Review: one round by Claude Opus 5.6, medium effort, read only, of the first version of the
checks: one serious finding (the replay control passed with `hs verify` recomputing nothing),
three medium, several minor. The serious one and the mid-swing one were fixed and confirmed
by injecting the reviewer's faults. The fixes and the later rewrite of the subgroup check had
no second review.
