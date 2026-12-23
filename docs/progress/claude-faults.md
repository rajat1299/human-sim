# Claude: four known faults

23 December 2026. Branched from `main` at `3458dcd`. These were listed under "Known and not
fixed" in `claude-verification.md`.

| fault | now | what is still not covered |
| --- | --- | --- |
| Replaying a patch's reverse edits as deltas gave a wrong scene marked accepted | `world.export_patch` has no default for `edit_semantics`, so every caller states it | a caller that states `delta_from_base` for absolute values is still obeyed |
| A standalone `Outcome` accepted another design's evidence | a witness, certificate or check reference must equal `outcome_reference` over the outcome's own trial and every other field | a producer that computes a new reference over borrowed work passes; an outcome that cites nothing (no pass or fail can) is not checked |
| Re-running or deleting could turn a metric `eligible` | the status is withheld after any deletion, after a trial id is imported again with other content, after any earlier run on other data or predictions, and for now always, because nothing vouches for the ledger (below) | until that is filled, the finer rules only choose which reason is shown |
| A file missing a whole policy showed as complete | bundles list the policies asked for; a missing one counts, and a file that lists none is "not checked" | a file that attaches no run experiment and lists too few policies is believed; missing designs or bodies are not looked for |

## Closed by abstaining: a second ledger

A new or emptied ledger still reads as a first look, and the tool has nothing outside the ledger
to compare with. So no measured metric is `eligible`: an otherwise passing one is
`not_eligible_ledger_not_vouched`, and the report says `"ledger_vouched": false`.

This is the coordinator's call of 23 December 2026, not Rajat's, and it is easy to reverse
(`LEDGER_VOUCHED` in `studies/measurement/evaluate.py`). No measured data exists yet, so no
result is lost.

**Unfilled requirement.** Before a metric can be `eligible`, something outside the tool must
vouch that the ledger is the only one ever used for the registration and has lost nothing. No
mechanism for that is built or designed here.

## Review

Claude Opus 5.6, medium effort, read only, on `7d211eb`: 1 serious (a trial imported again with
other content left the metric `eligible`), 2 medium (the second ledger; effort and time could be
borrowed) and 4 minor. The serious one and the effort and time gap are fixed with tests in
`f6155b4`; the concurrent-run gap is fixed there with no test.

A second round on `f6155b4` found nothing serious and three points that stay open:

- Medium, older than these fixes: one capture can count as two people if it is imported into two
  folders on one ledger and a trial file is then copied across by hand. The duplicate-capture
  check looks only at the folder being imported into.
- Minor: two runs started together can share a run number, so one report file overwrites the
  other and neither warns. The metric statuses are still right.
- Minor: the concurrent-run fix has no test.

## Behaviour changes to know about

- `contracts.Outcome` has a new optional field, `evidence_sha256`, and a new rule. Schema and
  TypeScript files are regenerated. A record whose reference was written any other way no
  longer validates, so old run bundles must be recreated (they already had to be, since the
  code digest changed).
- One withdrawal ends eligibility for that registration, even when it was not selective.
- No measured metric is `eligible` until the ledger is vouched for (above).
- A run without predictions counts as a look at the locked split.
- Repeating a run with the same data and predictions keeps its statuses if no different run
  came before it.
- The invented browser bundle attaches an experiment with two policies and holds one. It now
  shows 7 of 16 trials, not 7 of 8.
