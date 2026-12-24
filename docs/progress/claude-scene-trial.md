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

These read `unknown`, each with a test that it cannot pass:

- A side grip with the fingers more than about 10 degrees off square to the object.
- A hand change while a door is moving, and a handle that is not part of the door.
- Grasping an object whose support is being carried.
- Grip force for an object with parts attached to it, a second object in the same hand, or a
  mass or friction that is not positive.
- Any step or goal of an actor the record does not move.
- A step or joint goal resting on a door or object motion that did not verify (since widened to
  the start state, limits, speed and collisions; see `claude-bodies.md`).

Known false `fail`s, not fixed: a long handle held far from its middle with the hand
slightly turned reads off centre; the hand judged at a grasp is the one nearest the object's
origin, which can be the idle one; releasing or handing over an object reads as it leaving
the hand.

Also open:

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
- GNM body dimensions are used since the change logged in `claude-bodies.md`.
- The planner is a heuristic search.
- The design comparison, `hs run`, reports and the studio do not read these outcomes yet.

## Reviews

Opus 5.6, read-only. The first two rounds each found serious false passes, and three kinds
came back in the second: visibility, moving doors escaping the collision checks, and a
re-check that accepted a record with a failed plan and attempts removed. The cause was that
"nothing found" read as pass over a hand-written list of things to look at. The redesign
above replaced the lists.

The third, after the redesign, found visibility and the re-check holding and three faults:
a hand turned along an object could hold it from any distance, a carried object counted as
held although its grip failed, and a moving part starting inside a solid was swept as
clear. All three were fixed.

The fourth looked at the three fixes and all grip and holding logic. It confirmed the fixes
and found eight more cases where a step or goal passed without the grip or motion that
should carry it. All eight now read `unknown` (above; the 10 degree limit covers the grips
on a rim). No review has seen these last changes.

Each finding has a test in `tests/integration/test_scene_trial_faults.py` or
`test_scene_trial.py`, except two round-1 ones tested only indirectly: grasp force keeping
the worst of several objects, and resting contact with a support that is not the parent.

A recorded attempt can be replaced by a single standing sample and still re-check as valid.
That falls under "cannot show that the motions came from the planner".

## Acceptance

Two criteria got bodies that run this path: `second_task_no_code_change` and
`reachable_wrist_impossible_grip`.

## Also fixed

`verify_run` raised `RuntimeError` instead of `ValueError` for a certificate naming an
unknown actor (found by another thread).

## Verification

See the pull request for the full Python and browser results on the merged commit.
