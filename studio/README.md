# Studio

Shows one stored run: 3D cutaway and plan, timeline, evidence, paired comparison, draft
editing and exports. It draws stored results and never computes an outcome.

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
cd tests/browser && npm ci && npm test       # Chromium: interaction, accessibility, offline
```
