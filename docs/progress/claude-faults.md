# Claude: four known faults

23 December 2026. Branched from `main` at `3458dcd`. These were listed under "Known and not
fixed" in `claude-verification.md`.

| fault | now | what is still not covered |
| --- | --- | --- |
| Replaying a patch's reverse edits as deltas gave a wrong scene marked accepted | `world.export_patch` has no default for `edit_semantics`, so every caller states it | a caller that states `delta_from_base` for absolute values is still obeyed |
| A standalone `Outcome` accepted another design's evidence | a witness, certificate or check reference must equal `outcome_reference` of the outcome's own trial, status, checks, attempts and `evidence_sha256` | a producer that computes a new reference over borrowed work passes; only `runtime` re-verification catches that |
| Re-running or deleting could turn a metric `eligible` | the status is withheld after any deletion, and after any earlier run on other data or predictions | deleting the ledger itself still resets it; keep it in append-only storage |
| A file missing a whole policy showed as complete | bundles list the policies asked for; a missing one counts, and a file that lists none is "not checked" | a file that attaches no run experiment and lists too few policies is believed |

## Behaviour changes to know about

- `contracts.Outcome` has a new optional field, `evidence_sha256`, and a new rule. Schema and
  TypeScript files are regenerated. A record whose reference was written any other way no
  longer validates, so old run bundles must be recreated (they already had to be, since the
  code digest changed).
- One withdrawal ends eligibility for that registration, even when it was not selective.
- A run without predictions counts as a look at the locked split.
- Repeating a run with the same data and predictions keeps its statuses.
- The invented browser bundle attaches an experiment with two policies and holds one. It now
  shows 7 of 16 trials, not 7 of 8.
