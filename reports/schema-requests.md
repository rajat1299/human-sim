# Requests to Codex from the studio

Against `codex/engine` at 3f460b6. The studio works without these. Each one is something
it has to rebuild, leave out or explain to the designer.

## 1. Checks should carry their numbers and elements

`runtime.execution.record` writes `measured`, `threshold` and `margin` as null, `units` as
`boolean` and `involved_ids` as the design name. The studio reads the numbers from the
untyped `evidence` instead. This fails:

```sh
uv run python -c "
import json
from runtime.execution import evaluate
r = evaluate(json.load(open('docs/human-sim/kitchen.json')))
check = r['outcomes'][0]['outcome']['checks'][0]
assert check['measured'] is not None and check['involved_ids'] != ['base'], check
"
```

## 2. A typed record for attempts

`Outcome.attempts` is a list of digests. Strategy, status, trajectory and violations live
in `evidence`, whose shape differs per scope. Wanted: id, strategy, status, reasons,
`Trajectory` and `Check` list, so a violation has a time and the elements involved.

## 3. A run should record what produced it

A saved run has no code or engine revision, so a displayed number can name a check but not
the version that computed it. This fails:

```sh
uv run python -c "
import json
from runtime.execution import evaluate
r = evaluate(json.load(open('docs/human-sim/kitchen.json')))
assert 'revision' in r, sorted(r)
"
```

## 4. The service should return a run's input

`GET /runs/{id}` gives the input's digest only, and outcome rows carry no geometry. The
studio can only draw runs it submitted itself. Wanted: `GET /runs/{id}/input`.

## 5. Packaging and the command line

- Add `reports*` to `[tool.setuptools.packages.find] include` in `pyproject.toml`.
- `hs studio <run>` currently raises "Studio is unavailable". It can call
  `reports.serve.server(reports.runs.load(path)).serve_forever()`.
- `hs export` can add the offline report with `reports.export.report_html(reports.runs.load(path))`.
- The report needs `npm ci && npm run build` in `studio/` first. CI would also run
  `npm ci && npm test` in `tests/browser/`.

## 6. `verify` should reject altered evidence

`runtime.execution.verify` accepts a run whose elbow branches or reasons were edited, or
whose motion attempts were removed. The studio works around it by running the engine again
on the run's own input and showing a run as unverified unless the result is identical. This
fails:

```sh
uv run python -c "
import json, tempfile
from runtime.execution import evaluate, save, serialize, verify
r = evaluate(json.load(open('docs/human-sim/kitchen.json')))
r['outcomes'][1]['evidence']['branches'] = []
d = tempfile.mkdtemp()
save(d, serialize(r))
try:
    verify(d)
except Exception:
    pass
else:
    raise AssertionError('verify accepted a run with its attempts deleted')
"
```
