# Claude: comparing kitchen designs on simulated bodies

24 December 2026. Branch `claude/project-thread-fx2m72`, from main `f3a84c9`.

**Simulated, not tested on real people.** Nothing here is measured or validated.

## What runs

```
export HS_GNM_WEIGHTS=runs/assets/gnm_body.npz PYTHONPATH=runs/assets/gnm-source
hs recommend studies/scenarios/kitchen_retrieve.json --output runs/kitchen-retrieve \
    --profile female:42 --assume cup.mass_kg=0.3 --assume cup.friction=0.6 --jobs 4
hs recommend studies/scenarios/kitchen_retrieve.json --check runs/kitchen-retrieve
hs studio runs/kitchen-retrieve
hs export runs/kitchen-retrieve --html report.html --review-only
```

The task is a smaller one than the full kitchen study: walk to the wall cabinet, open the
door, take the cup out. The designs are the shelf as it is, 10 cm and 20 cm lower, each with
the cup where it is or 10 cm further forward. All are tried on the same bodies.

| piece | file |
| --- | --- |
| study: task, designs, cohort sizes, seeds | `studies/scenarios/kitchen_retrieve.json` |
| scenes, cohorts, evaluator, saved records, `recommend`, `check` | `runtime/simulated.py` |
| proof that a body cannot hold the cup | `engine/verify/exclusion.py` |
| the separate simulated answer | `simulated` in the result of `design.optimize` |
| studio, HTML and CSV | `reports/simulated.py` |

## The simulated verdict

It has its own scope, `simulated_retrieve_v1`. It is not the verified pass: `hs trial` still
reads `unknown` for every body, and `recommended`, `best_candidate` and `confirmed` stay empty
for this scope. `NAME_DESIGNS` and `LEDGER_VOUCHED` stay closed. No strict acceptance entry
changed.

- `pass`: a planned motion passed every check of the independent verifier but visibility.
- `fail`: only a proof that the cup is beyond the body's reach wherever it can stand. The
  proof bounds the grip rules, arm length, lean, and where legs and torso can be.
- `unknown`: everything else. "No motion found" is always this.

Not assessed: visibility, balance and gait, dynamics, cost, and whatever else the result
lists. The label, assumptions and this list go with the answer in the JSON, the command's
output, the patch preview, the page and the CSV.

## When it recommends

The rule in `design.optimize` is the one it had. A design needs a gain that holds even if
every unknown on it is a failure and every unknown on the base is a pass, no loss for any
declared group, every declared constraint passing, and the same again on held-out bodies under
five conditions (as planned, start moved 4 cm, friction x0.7, load x1.3, cup moved 1 cm).
Tests show that a clear winner is recommended, with its label.

So only a body *proven* to fail on the base design can count as a gain. The share of those
caps what any design can show, and the command prints it before it plans anything.

## Result, 24 December 2026

**No recommendation.** 40 bodies drawn from the GNM v4 body model (seed 230127, indices 0 to
39, none left out) on six designs, 240 trials. Another 40 (seed 9084) were kept for
confirmation and were not simulated, because no design got that far.

| design | shown to work | proven not to | unknown | works here, not shown at base | works at base, not shown here |
| --- | --- | --- | --- | --- | --- |
| base (shelf 1.65 m) | 5 | 1 | 34 | | |
| shelf 10 cm lower | 6 | 1 | 33 | 2 | 1 |
| shelf 20 cm lower | 6 | 1 | 33 | 2 | 1 |
| cup 10 cm forward | 7 | 1 | 32 | 2 | 0 |
| shelf 10 cm lower, cup forward | 8 | 1 | 31 | 3 | 0 |
| shelf 20 cm lower, cup forward | 9 | 0 | 31 | 4 | 0 |

These are counts of what a heuristic planner managed to show. They are not success rates and
not a ranking: about 80% of each row is unknown. They lean towards a lower shelf with the cup
further forward, which is where to look next, not a finding. The shortest body shown to work on
any design is 1.66 m; none of the 5 bodies under 1.60 m was.

Why nothing can be recommended:

- One searched body and no held-out body is proven to fail on the base design. A gain on
  held-out bodies can therefore not be shown, whatever the planner finds. This was known from
  the seeds before the long run; seeds and rules were not changed.
- On the base design, 23 of the 34 unknown trials stop at the door and 11 at the cup. In 7 of
  the 34 the body is also one whose arm and torso the capsule model cannot tell apart, so it
  could not pass whatever the motion.

Update, 25 December: the planner now opens the door; see `claude-door-opening.md` for the new
counts, which replace the table above.

What would change it: a planner that opens the door for most bodies, a body model that
handles those arms and torsos, and either proofs of failure that reach further than arm
length or a base design that really is out of reach for more bodies.

## Limits

- One profile (published values for women of 42) is laid on every body, and body sizes are
  draws from a model, not a population of people. The cup's mass and friction are assumed.
- Friction and load perturbations cannot change a result here: the cup needs about 3.5 N at
  most and the published grip strength is far above it.
- A re-check cannot show that a motion came from the planner, nor that a found motion was not
  replaced by a worse one.
- The proof of failure is written for the parametric kitchen. Other scenes get none.
- A study whose no-edit design is not called `base` is refused, with an unclear message.
- `--check` ignores files in `outcomes/` that belong to no trial.
- `design.optimize` still names its count `verified_task_mass`; for this scope the page says
  they are simulated passes.

## Review and tests

Claude Opus 5.6, medium effort, read only, two rounds. Round 1: one serious finding (a re-check
accepted a "start moved" record whose start had not moved), 3 medium, 4 minor; all fixed with
tests. It also read the last two commits of PR 14, which had no review, and found no defect.
Round 2: no serious finding, 6 minor; the four that mislead a reader are fixed, two are listed
above. Those last fixes touch only the page, the studio text and the patch preview, and have
tests but no review. Test counts are in the pull request.
