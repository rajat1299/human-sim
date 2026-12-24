# Claude: the scene trial on different bodies

24 December 2026. Branch `claude/project-thread-85oqcn`, from main `1695e9f`.

Every number below is simulated on a capsule model of a body in an authored kitchen. Nothing
is measured, nothing is validated, and every outcome is `unknown`.

## What runs

```
export HS_GNM_WEIGHTS=runs/assets/gnm_body.npz PYTHONPATH=runs/assets/gnm-source
hs trial docs/human-sim/experiment.json --body gnm:0:131 --profile female:42 \
    --assume cup.mass_kg=0.3 --assume cup.friction=0.6 --output outcome.json
hs trial docs/human-sim/experiment.json --check outcome.json
```

- The planner and the verifier take the body as an input (`engine.humans.reduced.Body`). The
  verifier refuses a human record whose id, joints, limits or shapes are not that body's.
- `--body gnm:SEED:INDEX` sizes the body from GNM v4 body `INDEX` of the cohort `SEED`:
  joint distances give the lengths, the model surface gives the radii. Without it the
  authored body of PR #13 runs.
- `--profile female:42` takes published shoulder, elbow and forearm ranges and the 5th
  percentile grip strength for that sex and age from `studies/scenarios/sourced.json`.
- `--assume` and `--grip-force` supply values nobody published for this object or body.
- The outcome's `reasons` name every assumption and every published value with its source.
  `sourced.json` is part of the code revision, so a record does not re-check after it changes.

## Kitchen, base design, one draw of 200 bodies

All rows but the first use GNM bodies (cohort seed 0: the shortest, about the 5th
percentile, the median, about the 95th and the tallest of 200), with `--profile female:42`
and an assumed 0.3 kg cup with friction 0.6. The percentiles describe that draw of a model,
not a population of people.

| body | stature, shoulder, reach (m) | right hand | left hand |
| --- | --- | --- | --- |
| authored | 1.71, 1.42, 0.67 | opens, takes the cup | opens; cup not clear |
| `gnm:0:43` | 1.36, 1.06, 0.47 | no way to the handle found | same |
| `gnm:0:65` | 1.54, 1.22, 0.54 | opens; no grasp of the cup found | same |
| `gnm:0:77` | 1.71, 1.39, 0.61 | opens; no grasp of the cup found | door not opened |
| `gnm:0:131` | 1.84, 1.49, 0.66 | opens, takes the cup | door not opened |
| `gnm:0:116` | 1.94, 1.57, 0.69 | door not opened; that motion moves the door without holding it (`fail`) | door not opened |

How to read it:

- Only "takes the cup" is a positive finding, and only about that motion of that capsule
  model. "Not found" and "not opened" are `unknown`: the planner is a heuristic that tries a
  few places to stand. They are not evidence that the body cannot do it. The difference
  between the 1.71 m bodies and the 1.84 m one may be the planner's doing.
- The shortest body is the one case with a simple reason: its shoulder plus reach is about
  1.53 m and the cup is at 1.70 m. It has no tiptoe or step stool here.
- A `fail` on an attempt is about one planned motion, never about the body.
- `gnm:0:65` has a torso too deep for the capsule arm to hang beside it, so its
  self-collision is `unknown` (`arm_against_torso_not_modelled`).
- Without `--profile` and `--assume`, grasp force is `unknown`: no cup mass, friction or grip
  force. With a profile and no `--assume` it is still `unknown`.

## Declared assumptions

| assumption | where it shows |
| --- | --- |
| cup mass and friction (no source for this cup or a hand on ceramic) | `assumption:cup.…` |
| a supplied grip force | `assumption:grip_force_n=…` |
| joint limits for trunk, shoulder rotation and wrist, and the lower shoulder flexion and abduction ends; all of them without a profile | `assumption:authored_joint_limits=…` |
| palm size, finger length past the grip, and the check's speed limits | `assumption:palm_radius…`, `…speed_limits…` |
| the top of the upper arm counts as torso where the shoulder sits inside it | `assumption:top_of_upper_arm_counts_as_torso_in_self_collision` |
| 90 mm hand opening, 10 mm finger radius, two-pad grip | `assumption:hand_max_aperture_m`, `…finger_radius_m` |
| the body has the profile's sex and age (GNM bodies have neither) | `assumption:profile=…` |
| a group's published value holds for this body | `assumption:published_group_values_taken_as_this_body` |
| right-side ranges hold for both sides | `assumption:published_joint_ranges_apply_to_both_sides` |
| a hand dynamometer's force is the force at each pad; this likely overstates a pinch | `assumption:grip_dynamometer_force_taken_as_each_pad_force` |

Published elbow ranges and shoulder abduction can be wider than the authored limits;
the outcome lists those ends (`published_limits_wider_than_authored=…`). Ranges are group
means while grip strength is the group's 5th percentile.

A grasp-force verdict is labelled `two_pad_friction_bound_on_assumed_inputs`.

Not used: published segment lengths and masses (GNM gives the dimensions; mass is not
modelled), walking speed (trajectory times still use an authored 0.8 m/s), the published mug
mass (a different mug), the cabinet door force (dynamics are not checked).

## Limits of the reduced GNM body

- One round capsule per segment. The torso is as deep as the model's trunk and narrower
  than it. The model's surface leaves the capsules by about 8 to 12 cm somewhere on each body
  tried; the outcome states the number. It leaves out the hands, and measures the arms along
  the model's own bones. A clear sweep is clear for the capsules, not for the surface.
- Where the shoulder joint sits inside the torso capsule, the top third of the upper arm
  counts as part of the torso in the self-collision check.
- For 57 of the 200 bodies of cohort 0 even that leaves the arm inside the torso. Their
  self-collision is never `pass`.
- A resting arm is held out as far as it must be to clear the torso, up to 0.6 rad.
- GNM bodies are standing adults' model geometry. No children, no seated posture, no chair.
- Planner changes made for other sizes: places to stand scale with arm reach, one more
  distance, up to four places are tried for a door, and the fingers may no longer graze a
  handle on the way in.

A step or goal reads `unknown` when the motion broke the start state, a joint limit, a speed
limit or a collision check before it. Opening and taking also need the door or object motion
to verify, as do door and holding goals; a goal about where the actor stands does not. A
collision check that is only `unknown` blocks none of these, so a step can pass beside it.

## What `design.optimize` still needs to call this trial

Update: all five are done for a retrieve-only task, see `claude-simulated.md`.

1. **A verdict it can count.** Every outcome here is `unknown`, and `optimize` can rank only
   `pass` and `fail`. `contracts.Outcome` allows `pass` only with every check passing and a
   witness. So it needs a named simulated-only scope whose checks can all be decided:
   visibility would have to be modelled or left out of that scope, and the kitchen task
   needs `transport`, `fill_and_stop`, `place` and `close`, or a smaller retrieve-only task.
   `fail` needs a certificate of impossibility, which a heuristic planner cannot give, so a
   design can show more passes but never proven failures.
2. **An evaluator adapter** that takes each `contracts.Trial` `optimize` derives and returns
   an outcome with that trial key. `run_trial` builds its own trial today.
3. **A scene compiler adapter** for any edit, returning `design.Compiled`. The trial only
   knows the study's declared designs.
4. **Search and holdout cohorts** of bodies, with cohort seeds, clusters and groups, disjoint
   between the two. A body is already named by the trial's `humans`, so the solver
   configuration can be shared. One profile and one set of assumptions must then apply to
   every body, or profiles must move out of the solver configuration too.
5. **The labels.** Recommendations stay disabled (`NAME_DESIGNS = False`) until that work
   turns them on with a "simulated, not tested on real people" label.

## Review and verification

See the pull request.
