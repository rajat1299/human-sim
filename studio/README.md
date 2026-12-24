# Studio

Shows one stored run: 3D cutaway and plan, timeline, evidence, paired comparison, draft
editing and exports. It draws stored results and never computes an outcome.

A simulated take-a-cup study (`hs recommend`, one policy, its own search record) opens on a
plain-English page instead: a scroll-driven 3D story (the question, one person's stored attempt,
who managed it, the changed kitchens, the verdict, then a room to look around), followed by the
same results set out in 2D. The studio above sits behind "Show the technical details", or
`#technical`; every other run opens straight to it. The page changes no result.

Room sizes and the stored pelvis, arm, hand and foot points are drawn as stored. The cabinet door
and near side are drawn as glass, though solid in the study. Clothes, hair, skin colours, walking
steps, finger curl, the cup going back to the shelf, the side wall and its window, decorations and waiting places are illustration,
and the page says so. A person the computer could not decide about is drawn
as an unpainted plaster figure. `src/words.ts` holds wording and counts, `src/plain.ts` the page, `src/story.ts`
the chapters, `src/world.ts` and `src/set.ts` the 3D, `src/people.ts` and `src/retarget.ts` the
figures. `?quality=high|medium|low` overrides the picture quality (software rendering starts low).

Bodies are Google GNM v4 (Apache 2.0). `reports/people.py` embeds each body's surface when
`HS_GNM_WEIGHTS` is set, the GNM source is importable and the ids are `gnm-v4-SEED-INDEX`;
otherwise the page draws clothed stand-ins and says so. `tools/people_topology.py` rebuilds the
shared topology in `assets/people.json`, needed only if the GNM weights change.

```sh
cd studio && npm ci && npm run build && cd ..

python -m reports serve                      # the constructed kitchen, computed by the engine
hs scenario chair --output runs/chair
python -m reports serve runs/chair           # a saved run, checked before it is shown
python -m reports html runs/chair -o chair.html   # one offline file
python -m reports csv runs/chair

# Show a design.optimize result (saved as JSON) beside a run, as that file's claim.
# Every field is shown under its own name; the studio does not interpret or check it.
# The design branch writes these results. Merging it also adds paired analysis to comparisons.
python -m reports serve --design search.json

# Scene checks, saved patch reports and scenario state, each shown field by field.
# These need the world/ branch, and --scenario also the tasks branch.
python -m reports serve --scene registry://kitchen/adjustable --patch patch.json \
  --scenario docs/human-sim/experiment.json --scenario studies/scenarios/shared_aisle.json

# Edit an experiment and run it on the api
HS_PROJECT_TOKENS='{"<token>":"local"}' uvicorn --factory api.main:create_app
HS_TOKEN=<token> python -m reports serve --service http://127.0.0.1:8000
```

After changing `reports/bundle.py`, run `npm run types`. Tests:

```sh
pytest tests/browser                         # adapters, exports, server, api round trip
# with PYTHONPATH=.:<gnm source> HS_GNM_WEIGHTS=<gnm_body.npz>, both suites also test real bodies
cd tests/browser && npm ci && npm test       # Chromium: interaction, accessibility, offline
```
