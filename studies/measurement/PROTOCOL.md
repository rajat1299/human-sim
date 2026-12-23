# Collection protocol (template, not approved, never run)

No participants have been recruited and no measured data exists. Every physical
validity result is **missing** until the steps below are carried out by people
with the authority to do so. This document is not an ethics approval.

## Before any data

1. Obtain review by an appropriate ethics body. Record its reference in `ethics_review_ref`.
2. Fill in `registration.template.json`. It does not validate while any field is `null`.
   Fix the target population, tasks, stopping rules, instruments, reference measurements,
   group variables, error budgets (with a minimum participant count per metric), the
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
  `python -m studies.measurement.ingest delete DATA p001` (removes imported trials and all
  reports), then delete that person's raw captures, backups and any logs or caches that
  hold them. The importer cannot reach those. Re-run the evaluation.

## Rig and instruments

- Adjustable kitchen rig: shelf height and depth, counter depth, door hinge side, handle
  position, aisle width. Measure each configuration independently and give it a layout id.
- Motion capture or calibrated cameras, force plates, handle load cells, object tracking.
  Record a calibration reference per instrument per session. A session with a failed
  calibration check is excluded and the exclusion is reported.
- One shared sync event visible to every stream. Each stream records its own clock time
  of that event (`sync_event`). Clock drift over a trial is not corrected by the importer:
  measure it and reject trials where it exceeds the registered limit.
- Canonical frame: x right, y up, z toward the observer, origin on the floor. Export in
  this frame and declare it. The importer does not transform frames.

## Each trial

Randomise the order of layouts per participant. Record every attempt, including ones that
fail, are abandoned or are refused, with chosen strategy, stance, duration and reported
effort (scale fixed in the stopping rules). Do not coach toward a strategy. Stop for pain,
loss of balance, or any registered stopping rule.

## Export format (one folder per trial)

`session.json`:

```json
{
  "frame": "x_right_y_up_z_toward_user",
  "trial_id": "t0001", "participant_id": "p001", "layout_id": "layout-a",
  "design_id": "base", "task_id": "kitchen-retrieve-fill-serve", "policy_id": "standing",
  "groups": {"stature_band": "..."}, "stature_m": 1.7,
  "outcome": "completed", "strategy": "step", "duration_s": 12.5,
  "reported_effort": 3, "endpoint_m": [0, 1.2, 0.3],
  "streams": [
    {"instrument": "mocap", "file": "mocap.csv", "sync_event": 1500,
     "time": ["time_ms", "ms"],
     "columns": {"RWR_X": ["wrist_x", "mm"], "RWR_Y": ["wrist_y", "mm"], "RWR_Z": ["wrist_z", "mm"]}}
  ]
}
```

`endpoint_m` is in metres. Evaluation reads columns named `wrist_x/y/z` and
`force_x/y/z`. Camera streams are hashed and not copied. Vendor formats (C3D, force plate
binaries) have no adapter yet; export to CSV.

    python -m studies.measurement.ingest import EXPORT --registration registration.json \
        --consents consents.json --out /secure/outside-the-repo/data

## Locked evaluation

Predictions from the four models (`height_only`, `linked_arm`, `gnm_geometry`,
`full_dynamics`) are JSON lists of `records.Prediction`, made for every locked trial.

    python -m studies.measurement.evaluate run registration.json DATA ledger/ *.predictions.json

- A missing prediction counts as an error and stays in the denominator.
- False feasible: predicted pass, participant attempted and failed. Refusals and
  abandonments are excluded because not completing does not prove impossibility; they
  count in strategy log loss and calibration.
- False infeasible: predicted fail, participant completed.
- Intervals are bootstrap over participants. A metric is eligible only if the data is
  measured, it has a predeclared budget, enough participants, and the upper end of the
  interval is inside the budget. Trials outside the validated domain do not count.
- Every run is logged; a second look at the locked split is flagged in the report.
- Explaining the listed mismatches is a human task. The tool only finds them.
