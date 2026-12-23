# Evidence log: published body and material values (Claude)

24 December 2026 (Dubai). Data: `studies/scenarios/sourced.json`, 374 values from 16 sources.
Loader and SI conversion: `studies/scenarios/sourced.py`. Each value has its table, conditions,
sample and spread; each source has its licence and how it was read.

## What this does and does not do

- `capabilities` and `contact_materials` are now `partial` in every scenario. `partial` is not
  available: all six scenarios stay `unresolved` and the same invariants stay blocked.
- No engine or runtime code reads `sourced.json`. `runtime/execution.py` does not hash it, so
  add it to `revision()` before anything uses it in a run.
- Scene facts are unchanged. The mug, door and faucet values are comparisons or upper bounds.
- None of this is a physical trial. Design recommendations stay off.

## Sources

| Values | Source | Licence |
| --- | --- | --- |
| Grip strength, ages 20-79 | Tomkinson 2024, doi 10.1016/j.jshs.2024.101014 | CC BY 4.0 |
| Elbow, knee, shoulder-abduction force | Douma 2014, doi 10.1186/2052-1847-6-10 | CC BY 2.0 |
| Shoulder-flexion and wrist force | Nepomuceno 2026, doi 10.1590/1414-431X2026e15416 | CC BY 4.0 |
| Knee torque | Sarabon 2021, doi 10.3389/fphys.2021.767941 | CC BY 4.0 |
| Back extension torque | Anders 2026, doi 10.3390/jfmk11020212 | CC BY 4.0 |
| Shoulder range | Gill 2020, doi 10.1186/s12891-020-03665-9 | CC BY 4.0 |
| Elbow, forearm, hip, knee, ankle range | CDC joint range study | US agency page, none stated |
| Segment mass, length, centre, inertia | Kudzia 2022, doi 10.1371/journal.pone.0262296 | CC BY 4.0 |
| Usual walking speed | Murtagh 2021, doi 10.1007/s40279-020-01351-3 | CC BY 4.0 |
| Shoe-heel friction on ceramic tile | Sudoł 2021, doi 10.3390/ma14227064 | CC BY 4.0 |
| Finger friction, metal-look film and acrylic | Bergmann Tiest 2019, doi 10.1098/rsos.181563 | CC BY 4.0 |
| Finger friction, glass or acrylic | Gueorguiev 2016, doi 10.1038/srep25553 | CC BY 4.0 |
| Powered chair size and mass, chair users' grip | Lim 2021, doi 10.3390/ijerph18062840 | CC BY 4.0 |
| Cabinet door force, upper bound | Jain 2013, doi 10.1007/s10514-013-9344-1 | CC BY 2.0 |
| Mug mass | YCB object set, 2015 | paper states none; dataset CC BY 4.0 |
| Faucet flow, legal maximum | US EPA technical sheet, 2023 | US agency document, none stated |

## How it was read

- Eleven sources: tables or sentences taken from article XML in the PubMed Central open-access bucket, whose
  metadata also gave the licence. Nepomuceno: typed from the supplementary PDF.
- CDC, Jain, YCB and EPA: read through a page reader, not the raw page. The CDC tables were read
  twice with the same result. This network blocks those hosts.

## Dropped or doubtful

- Lim, mid-wheel chair unoccupied width: printed as `72 ± 248` mm. Dropped.
- Nepomuceno, women 41-50 shoulder flexion: mean is not the middle of its interval. Dropped.
- Nepomuceno's text says kgf. Table S1 (shoulder) says newtons; Table S2 (wrist) states no unit.
  Newtons are used for both because only they fit the magnitudes.
- Douma used the break method, which reads above a held isometric effort.
- Kudzia: 21 young adults, assumed tissue density. The recorded segments sum to 74.7 kg (men) and
  73.6 kg (women), above the 73.4 and 70.1 kg sample means, though the article's text says its
  method underestimates. Its mediolateral head-inertia spreads look like misprints and are left out.
- Nepomuceno, women 51-60 wrist extension: same interval fault. Dropped. The sample size per cell
  and the arm tested are unclear.
- Anders: the abstract means (162 and 241 N m) are not the centres of the paper's own intervals.
  The abstract means are recorded without an interval.
- Sudoł: the paper does not define its +/- or name the liquid in the wet friction test.
- Published in these sources but not recorded, among others: Nepomuceno's elbow and other shoulder
  directions and ages 18-20; Gill's shoulder external rotation; ages 80 and over in Tomkinson and
  Gill; Douma's non-dominant side; Lim's scooter users' grip.
- CDC intervals are for the mean, not the spread between people.
- Finger friction on metal-look film and acrylic is one person, two readings each.

## Still missing

- Joint range: wrist, neck, trunk, shoulder rotation.
- Strength: hip and ankle; torque at shoulder, elbow and wrist; strength over the joint range except at
  the knee; fatigue.
- Wheelchair users' strength beyond grip, and their reach. How strength, range and size vary together in one person.
- Friction: hand on metal, ceramic, cardboard and handles; cup on shelf, counter and table; compliance.
- Cup, parcel and part mass. These describe the scenario's own objects, so they need a choice.
- Measured faucet flow; hinge damping, friction and latch force; intervention costs.
- Start poses and solver budgets come from the engine, and validation needs a physical trial.

## Checks

- First version: Python tests 842 passed, 36 skipped, run in four parts.
- Claude Opus 5.6 (medium) compared 293 records with their tables and found no wrong number. It
  found a mislabelled material, back-extension means that were not the published ones, and notes
  that called recorded or published data missing. All are fixed.
- A second Opus check covered the 42 records added after that and found no wrong number. Its wording
  and coverage notes are fixed.
- Browser suite: 41 passed.
- After the fixes: `uv run pytest studies/scenarios/tests` 113 passed. No other code changed.
- Not checked against a primary copy: the CDC, door, mug and faucet values (39 records).
