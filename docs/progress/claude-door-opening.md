# Claude: opening the door, and the kitchen comparison run again

25 December 2026. Branch `claude/project-thread-dgkcbe`, from main `d325abd`.

**Simulated, not tested on real people.** Nothing here is measured or validated.

## Result

**Still no recommendation.** Same 40 bodies, six designs, assumptions, verifier and rule as in
`claude-simulated.md`. Only the motion planner changed.

| design | shown to work | before (PR 15) | proven not to | unknown | gains on base | losses |
| --- | --- | --- | --- | --- | --- | --- |
| base (shelf 1.65 m) | 25 | 5 | 1 | 14 | | |
| shelf 10 cm lower | 31 | 6 | 1 | 8 | 6 | 0 |
| shelf 20 cm lower | 32 | 6 | 1 | 7 | 7 | 0 |
| cup 10 cm forward | 32 | 7 | 1 | 7 | 7 | 0 |
| shelf 10 cm lower, cup forward | 32 | 8 | 1 | 7 | 7 | 0 |
| shelf 20 cm lower, cup forward | 32 | 9 | 0 | 8 | 7 | 0 |

- "Gains" are bodies shown to work there and not on base, where they are `unknown`, not failed.
- The seven are the bodies of 1.62 to 1.69 m that the capsule model can judge and base leaves
  open. On base each opens the door and no way to take the cup is found.
- Every body still `unknown` with the shelf 20 cm lower or the cup forward is one whose arm and
  torso the capsules cannot tell apart. No planner can resolve those. The shortest body, 1.38 m,
  is proven unable on five designs and unresolved on the sixth.
- The planner found a way to open the door for every body it tried, on every design but one body
  on one design (the 1.38 m one).

Why no recommendation: the rule counts a gain only from a body *proven* to fail on base. That is
1 of the 40 searched and 0 of the 40 held-out bodies, so no planner could have produced one.
The held-out bodies were not simulated. The rule was not changed. What could change the answer
is a proof of failure on base that reaches further than arm length, for bodies like the seven.

## What was wrong with the planner

1. It solved the grip with the feet fixed, then followed the handle with a solver that was free
   to move the feet and pulled towards a resting posture. The first step then jumped and was
   refused, so most tries ended at 0.04 rad.
2. It followed one posture at a time, and kept fingers 4 mm off the door, which leaves the hand
   about 14 degrees of turn around the bar.
3. It kept the forearm 4 mm off a held object and the object exactly at the grip centre. With a
   short hand and a thick forearm that refused every grip of the cup.

## What it does now

`engine/motion/follow.py`: the hand is placed exactly on the handle or cup and the arm follows
in closed form, so only the free numbers are searched (where to stand, lean, elbow, turn of the
hand). About 300 postures are carried along the whole path. Fingers and door, and the holding
forearm and the object, keep 1 mm; an object may sit up to 6 mm nearer the fingertips, inside
the pads' 7 mm. Everything else keeps 4 mm. Motions that face the work are tried first. The
verifier is unchanged and judges each motion.

## Tuning

- Tuned on a separate practice cohort (GNM seed 777, 24 bodies, base design). Bodies that opened
  the door went from 14 to 24, that took the cup from 2 to 20, and that passed from 2 to 15.
- The held-out cohort (seed 9084) was never planned or simulated. `hs recommend` sizes those
  bodies to count proofs on base, as before.
- **The searched bodies were looked at once.** A first run gave 23 on base and 26 on every
  other design. Six of the bodies it left open, and one that passed, were then planned again to see why,
  which exposed point 3.
  The practice bodies show the same fault (3, 11, 14 and 18), the fix has no value taken from a
  searched body, and it was checked on the practice cohort. The table above is the run after it.
  So the searched counts are not a clean test of the planner; the held-out ones still would be.

## Limits

- Practice body 18 still fails by micrometres at the 6 mm limit.
- The task does not model gaze, balance or comfort. Some motions work with the hand more than 60
  degrees off straight ahead, or the elbow above the shoulder.
- Walking is a simple leg-by-leg search. A take can depend on where the door left the body.
- A failed door attempt no longer records its partial motion, so its record stays at the entry.
- `_seg_cylinder` skips segment ends and can read up to about 0.1 mm too far; the exact test and
  the verifier follow it.
- A door that opens in the negative direction is not handled.

## Review and tests

Claude Opus 5.6, medium effort, read only, three rounds; code by Claude Sonnet 5.6, high effort.
No serious finding. Round 1 recomputed 45 motions with its own kinematics and distances and found
no pass that rests on a gap in the verifier. It found that people often worked sideways or with
their back to the cabinet, now a preference against it. Round 2: a door with nothing left to
swing could count as opened, and a facing test that proved nothing; both fixed. Round 3 covered
point 3; the open notes are in the limits.

The machine restarted after 239 of the 240 trials. The last one was run on resuming, and the 239
saved records were verified again without the planner and came out the same.

Python 986 passed, 33 skipped, run in parts; browser 74 passed; on the merge with main `365872a`.
