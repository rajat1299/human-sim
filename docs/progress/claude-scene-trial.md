# Claude: compiled scenes to the engine

23 December 2026. Branch `claude/project-thread-85oqcn`, from main `b14352c`.

## What runs

`hs trial <experiment-or-task.json> --output outcome.json` compiles the scene and task,
plans, verifies each motion independently and writes one `human-sim.outcome.v1`.
`hs trial <same file> --check outcome.json` rebuilds the record from the inputs and the
recorded motions without importing the planner, and rejects any other difference. It cannot
show that the motions came from the planner or which seed made them. It also needs the same
code, Python, numpy and platform, so a record from another machine is rejected.

| piece | file |
| --- | --- |
| synthetic reduced body | `engine/humans/reduced.py` |
| walk, open, grasp planner | `engine/motion/articulated.py` |
| independent continuous verifier | `engine/verify/articulated.py` |
| trial and outcome records | `runtime/trial.py` |

The verifier recomputes the pose chain itself. In every interval it sweeps everything that
moves (body capsules, held objects, scene parts on a joint) against everything else, and a
collision pass lists what it swept. A shapeless node, an unconverted element, nested joints,
a moving open surface or an actor missing from the record leave collision unknown. It shares
the capsule table and `world.geometry` with the planner.

Every stance with every hand is attempted and recorded. An attempt's reasons come from the
verifier's checks; nothing the planner says is written down.

## What it shows

Synthetic body. These are facts about that capsule model and these authored scenes, not
about people.

- Kitchen experiment, base design, right hand: walk to the handle, open the door to 92
  degrees and take the cup verify. The left-hand attempt does not get the cup clear
  (`not_removed`). Grasp force is unknown: no cup mass, friction or grip strength exists.
- Loading guard (a task authored as data only): the step stance opens it with either hand;
  the fixed stance finds no plan. No plan is not proof of impossibility.
- Aisle parcel (data only): the hand gets to it. No two sides of the 200 x 120 x 200 mm box
  fit in one 90 mm hand, so `grip:take` fails. `step:take` stays unknown because the actor
  has two hands and a two-handed carry is not modelled.
- Loading station: the part is 120 x 80 x 100 mm. The 80 mm side would need a vertical grip,
  which is not modelled, so `step:take` is unknown.

Every outcome is `unknown`, by rule: the body and capabilities are synthetic.

Only `standing` runs for a task that declares no policies, and only a policy that allows
stepping, turning and leaning. Only `mass_kg` and `friction` may be supplied as synthetic
facts; each is named in the outcome's reasons.

## Correction

Versions of this branch before this one reported `visibility pass` for the cup in the
kitchen (and for the same grasp with supplied facts). That was false: the rays ignored the
body, which blocked two of the five, and it did not matter which way the body faced. No
merged version reported it. Visibility is now always `unknown`.

## Open capabilities

- **Visibility.** Needs the body's own occlusion, head facing and gaze. A task with an
  `observe` cannot pass until then.
- Two-handed carry and vertical grips.
- Ops `transport`, `fill_and_stop`, `place`, `close`, `look`, `use`, `activate`, `handoff`.
  Recoveries and alternatives are not explored: only the task's witness order runs.
- Seated policy and mobility devices. Two actors.
- Balance, gait and foot contact: walking translates a standing body. Dynamics. Grasp force
  beyond a two-pad friction bound.
- "Within reach" is a distance from a shoulder with a clear straight line, not a planned path.
- The initial state check covers joints, objects and where the actor stands, not every
  initial fact. Goals are `pass` only when an implemented step shows them.
- GNM body: not used by the trial. The weights now download (checksum matches).
- The planner is a heuristic search.
- The design comparison, `hs run`, reports and the studio do not read these outcomes yet.

## Reviews

Two Opus 5.6 rounds each found serious false passes, and three kinds came back in the second:
visibility, moving doors escaping the collision checks, and a re-check that accepted a record
with a failed plan and attempts removed. The cause was that "nothing found" read as pass over
a hand-written list of things to look at. The redesign above replaces the hand-written lists.
Each finding from both rounds has a test in `tests/integration/test_scene_trial_faults.py`
or `test_scene_trial.py`, except two round-1 ones tested only indirectly: grasp force keeping
the worst of several objects, and resting contact with a support that is not the parent.

## Acceptance

Two criteria got bodies that run this path: `second_task_no_code_change` and
`reachable_wrist_impossible_grip`.

## Also fixed

`verify_run` raised `RuntimeError` instead of `ValueError` for a certificate naming an
unknown actor (found by another thread).

## Verification

**Not merged.** A third Opus 5.6 review, after the redesign, found no fault in visibility or in
the record re-check beyond the stated limits, and three open faults. The first and third were
confirmed by re-running the reviewer's probes.

1. `holds()` accepts a hand nowhere near the object when the fingers are nearly parallel to
   its axis: a recorded motion "takes" the cup from 0.6 m and `step:take` passes, and
   `door_motion` passes 0.3 m from the handle. The planner's own wrist limits keep it from
   producing such motions, so the scene results above do not rest on it.
2. A `holding_` goal passes for an object listed as carried although its grip failed (from
   the review; not re-run).
3. A moving scene part that starts wholly inside a closed non-convex solid is swept as
   clear: the enclosure test skips scene parts.

So the statements above that a collision pass covers every moving thing, and that goals pass
only when shown, are not yet true. A recorded attempt can also be replaced by a single
standing sample, which falls under "cannot show that the motions came from the planner".

Test runs on this version: the 43 scene-trial and acceptance tests passed (26 unwritten
criteria skipped). The full Python and browser suites have not been run since the redesign.
