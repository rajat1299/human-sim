# Collection protocol (template, not approved, never run)

No participants have been recruited and no measured data exists. Every physical
validity result is **missing** until the steps below are carried out by people
with the authority to do so. This document is not an ethics approval.

## Before any data

1. Obtain review by an appropriate ethics body. Record its reference in `ethics_review_ref`.
2. Fill in `registration.template.json`. It does not validate while any field is `null`.
   Fix the target population, tasks, stopping rules, instruments, reference measurements,
   group variables and their allowed values, error budgets (with a minimum participant
   count per metric), the
   validated domain and the split of participants **and** layouts into train, tune, locked.
3. Justify the sample size from pilot variance, desired precision and subgroup coverage
   (`evaluate.participants_needed` gives the normal-approximation count). Pilot
   participants and layouts must not be reused in the locked split.
4. Lock it: `python -m studies.measurement.evaluate register registration.json ledger/`.
   Do this before fitting any model.

## Consent and data separation

- `consents.json` maps a pseudonym (`p001`) to
  `{"consented": true, "withdrawn": false, "record_ref": "..."}`. The link from pseudonym
  to identity is held elsewhere by the study custodian and never enters this repository.
- Consent records, raw video and raw captures stay outside the repository and apart from
  shareable results. The importer refuses to write into a git working tree.
- Participants may stop at any time without giving a reason.
- Withdrawal: set `withdrawn: true`, run
  `python -m studies.measurement.ingest delete DATA ledger/ p001` (removes imported trials
  and all reports, and records the deletion by trial id and hash), then delete that person's raw captures, backups and any logs or caches that
  hold them. The importer cannot reach those. Re-run the evaluation.

## Rig and instruments

- Adjustable kitchen rig: shelf height and depth, counter depth, door hinge side, handle
  position, aisle width. A `layout_id` names a base environment and is what the splits
  separate. A `design_id` names one edit of it (a shelf height, a hinge side). Design
  ranking only compares designs within one layout. Measure each configuration independently.
- Motion capture or calibrated cameras, force plates, handle load cells, object tracking.
  Record a calibration reference per instrument. A session with a failed calibration
  check is excluded and the exclusion is reported.
- One shared sync event visible to every stream. Each stream records its own clock time
  of that event (`sync_event`). The importer does not correct or check clock drift.
- Canonical frame: x right, y up, z toward the observer, origin on the floor. Export in
  this frame and declare it. The importer does not transform frames.

## Each trial

Randomise the order of layouts per participant. Record every attempt, including ones that
fail, are abandoned or are refused, with chosen strategy, stance, duration and reported
effort (scale fixed in the stopping rules). Do not coach toward a strategy. Stop for pain,
loss of balance, or any registered stopping rule.

**Not recorded by the tools.** Per-session calibration results, excluded sessions, clock
drift and its limit have no field here. Keep them in the study log and report them by hand.

## Export format (one folder per trial)

`session.json`:

```json
{
  "frame": "x_right_y_up_z_toward_user",
  "trial_id": "t0001", "participant_id": "p001", "layout_id": "layout-a",
  "design_id": "base", "task_id": "kitchen-retrieve-fill-serve", "policy_id": "standing",
  "groups": {"stature_band": "..."}, "stature_m": 1.7,
  "outcome": "completed", "strategy": "step", "stance": "facing", "duration_s": 12.5,
  "reported_effort": 3, "endpoint_m": [0, 1.2, 0.3],
  "streams": [
    {"instrument": "mocap", "file": "mocap.csv", "sync_event": 1500,
     "time": ["time_ms", "ms"],
     "columns": {"RWR_X": ["wrist_x", "mm"], "RWR_Y": ["wrist_y", "mm"], "RWR_Z": ["wrist_z", "mm"]}}
  ]
}
```

`endpoint_m` is in metres. Column names are `wrist_x/y/z` (length), `force_x/y/z` (N),
`torque_x/y/z` (Nm) or `angle_x/y/z`; evaluation reads wrist and force. Camera streams are hashed and not copied. Vendor formats (C3D, force plate
binaries) have no adapter yet; export to CSV.

    python -m studies.measurement.ingest import EXPORT --registration registration.json \
        --consents consents.json --out /secure/outside-the-repo/data --ledger ledger/

## Locked evaluation

Predictions from the four models (`height_only`, `linked_arm`, `gnm_geometry`,
`full_dynamics`) are JSON lists of `records.Prediction`, made for every locked trial.

    python -m studies.measurement.evaluate run registration.json DATA ledger/ consents.json \
        *.predictions.json

- A missing prediction counts as an error in the abstention rate.
- False feasible: predicted pass, participant attempted and failed. Refusals and
  abandonments are excluded because not completing does not prove impossibility; they
  count in strategy log loss and calibration.
- False infeasible: predicted fail, participant completed.
- Both false rates are reported over trials the model decided (pass or fail). For the
  interval every undecided or missing trial counts as an error (`worst_case`), so
  abstaining is never better than being wrong.
- Every other metric is eligible only if the model covered every trial that could inform it,
  so eligible values of different models are over identical trials.
- Intervals are bootstrap over participants. For metrics between 0 and 1 the upper end is
  at least the Wilson bound with one observation per participant. For design ranking the
  observations are the independent comparisons (the edges of a spanning forest of the
  compared designs in each layout, task and policy) and `min_participants` applies to every
  design pair, so a study with few independent comparisons cannot establish a ranking.
- A metric is eligible only if the data is measured, it has a predeclared budget, enough
  participants, the upper end of the interval is inside the budget, and no reported group
  is outside it. A group is judged on its bound when it has enough participants for one and
  always on its point estimate (`worst_case` for the false rates); a small group whose
  bound alone exceeds the budget does not block. Trials outside the validated domain
  do not count. Groups under five participants are suppressed. Each metric lists the groups
  it could not assess, and can be eligible while that list is not empty: read it.
- The data must match the import ledger. Every run is logged; a second look at the locked
  split is flagged in the report.
- No metric is `eligible` once any imported trial has been deleted
  (`not_eligible_after_deletion`) or imported again with different content
  (`not_eligible_after_replacement`), or once an earlier run used other data or other predictions
  (`not_eligible_split_reused`). Predict with every model before the first run, and do not make a dry run without predictions. A withdrawal
  therefore ends eligibility for that registration, even when it was not selective: the tool
  cannot tell. A run repeated with the same data and predictions, with no different run before it, keeps
  its statuses.
- **No metric is `eligible` at present** (`not_eligible_ledger_not_vouched`). The points above
  hold for one ledger only, and a second or emptied ledger reads as a first look. Before any
  metric can be eligible, something outside the tool must vouch that the ledger is the only
  one ever used for the registration and has lost nothing. Nothing does that yet, and no way
  to do it is built. Until then, still use one ledger per registration and keep it in
  append-only storage.
- Explaining the listed mismatches is a human task. The tool only finds them.
