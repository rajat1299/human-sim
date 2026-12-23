# Claude: compiled scenes to the engine

23 December 2026. Branch `claude/project-thread-85oqcn`, from main `b14352c`.

## What runs

`hs trial <experiment-or-task.json> --output outcome.json` compiles the scene and task,
plans, verifies the motion independently and writes one `human-sim.outcome.v1`.
`hs trial <same file> --check outcome.json` re-verifies every recorded trajectory without
importing the planner.

| piece | file |
| --- | --- |
| synthetic reduced body | `engine/humans/reduced.py` |
| walk, open, grasp planner | `engine/motion/articulated.py` |
| independent continuous verifier | `engine/verify/articulated.py` |
| trial and outcome records | `runtime/trial.py` |

The verifier recomputes the pose chain itself, sweeps every capsule continuously between
samples against `world/` collision shapes (door moving with its hinge, held object moving
with the hand), and derives step completion from geometry. It refuses records that claim
contacts, predicates or other fields it does not check. It shares the capsule table and
`world.geometry` with the planner.

## What it showed

Synthetic body. These are facts about that capsule model and these authored scenes, not
about people.

- Kitchen experiment, base design: walk to the handle, open the door to 92 degrees and take
  the cup verify. Grasp force is unknown: no cup mass, friction or grip strength exists.
- Loading guard (a task authored as data only): the step stance opens it; the fixed stance
  finds no plan. No plan is not proof of impossibility, so that attempt is `unknown`.
- Loading station: the hand reaches the part, which is 100 mm across. The hand opens to
  90 mm, so the grip fails.

Every outcome is `unknown`, by rule: the body and capabilities are synthetic.

## Not done

- Ops `transport`, `fill_and_stop`, `place`, `close`, `look`, `use`, `activate`, `handoff`.
  Recoveries and alternatives are not explored: only the task's witness order runs.
- Seated policy and mobility devices. Two actors.
- Balance, gait and foot contact: walking translates a standing body. Dynamics. Gaze
  direction (visibility is one sight line). Grasp force beyond a two-pad friction bound.
- GNM body: weights are on huggingface.co, which this environment blocks, so the GNM path
  is still untested.
- The planner is a heuristic search. A step it cannot plan says nothing about feasibility.
- The design comparison, `hs run`, reports and the studio do not read these outcomes yet.

## Acceptance

Two criteria got bodies that run this path: `second_task_no_code_change` and
`reachable_wrist_impossible_grip`.

## Also fixed

`verify_run` raised `RuntimeError` instead of `ValueError` for a certificate naming an
unknown actor (found by another thread).

## Verification

Filled in after the review and the final runs.
