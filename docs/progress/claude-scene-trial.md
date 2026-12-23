# Claude: compiled scenes to the engine

23 December 2026. Branch `claude/project-thread-85oqcn`, from main `b14352c`.

## What runs

`hs trial <experiment-or-task.json> --output outcome.json` compiles the scene and task,
plans, verifies the motion independently and writes one `human-sim.outcome.v1`.
`hs trial <same file> --check outcome.json` rebuilds the record from the inputs and the
recorded motions without importing the planner, and rejects any other difference. It cannot
re-establish why the planner stopped, or that the motions came from the planner.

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
- Aisle parcel (data only): the hand gets to it and `step:take` fails, because every side of
  the 200 x 120 x 200 mm box is wider than the 90 mm the hand opens.
- Loading station: the part is 120 x 80 x 100 mm. The 80 mm side would need a vertical grip,
  which is not modelled, so `step:take` is `unknown`.

Every outcome is `unknown`, by rule: the body and capabilities are synthetic.

Only `standing` runs for a task that declares no policies. Only `mass_kg` and `friction`
may be supplied as synthetic facts; each is named in the outcome's reasons.

## Not done

- Ops `transport`, `fill_and_stop`, `place`, `close`, `look`, `use`, `activate`, `handoff`.
  Recoveries and alternatives are not explored: only the task's witness order runs.
- Seated policy and mobility devices. Two actors.
- Balance, gait and foot contact: walking translates a standing body. Dynamics. Gaze
  direction (visibility is five sight lines to the object). Grasp force beyond a two-pad
  friction bound. Vertical grips.
- The initial state check covers joints, objects and where the actor stands, not every
  initial fact. Goals are `pass` only when an implemented step shows them.
- "Within reach" is a distance from a shoulder, not a planned path.
- GNM body: not used by the trial. The weights now download (checksum matches).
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
