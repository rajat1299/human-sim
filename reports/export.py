"""Exports of a stored run: a flat check table and a self-contained offline report."""

import csv
import io
import json
from pathlib import Path

from .bundle import Bundle
from .people import people

STUDIO = Path(__file__).resolve().parents[1] / "studio"
COLUMNS = ("run", "source", "fixture_label", "notice", "verified", "complete",
           "trial", "design", "body", "policy", "pair", "trial_status", "validity", "unresolved",
           "attempt", "attempt_status", "attempt_reason", "witness",
           "check", "predicate", "status", "reason", "measured", "threshold", "margin", "unit",
           "source_of_check", "evidence")


def _cell(value):
    # Spreadsheets run text that starts like a formula. Numbers are left as numbers.
    if isinstance(value, str) and (value.startswith(("\t", "\r")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


def checks_csv(bundle: Bundle) -> str:
    """One row per check, and one for any trial or attempt without checks.

    Every row repeats the run's labels, so a row copied elsewhere still says what it is.
    """
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    columns, limits = COLUMNS, ()
    if simulated := (bundle.search or {}).get("simulated"):
        columns += ("not_assessed_and_assumptions",)
        limits = (f"not assessed: {', '.join(simulated['not_assessed'])}. "
                  f"assumptions of the study: {'; '.join(simulated['assumptions'])}",)
    writer.writerow(columns)
    run = bundle.run
    expected = len(bundle.designs) * len(bundle.bodies) * len({*bundle.policies, *(t.policy for t in bundle.trials)})
    complete = ("no" if not run.complete or len(bundle.trials) < expected
                else "yes" if bundle.policies else "not checked")
    labels = (run.id, run.source, run.fixture_label, run.notice,
              "yes" if run.verified else "no", complete)
    for trial in bundle.trials:
        validity = trial.validity
        if validity == "validated" and not run.verified:
            validity = "claimed validated, not checked"
        head = (*labels, trial.key, trial.design, trial.body, trial.policy, trial.pair,
                trial.status or "not assessed", validity, "; ".join(trial.unresolved))
        rows = [(None, c) for c in trial.checks]
        for attempt in trial.attempts:
            rows += [(attempt, c) for c in attempt.checks] or [(attempt, None)]
        for attempt, c in rows or [(None, None)]:
            row = [*head]
            row += [attempt.id, attempt.status, attempt.reason,
                    "yes" if attempt.id == trial.witness else "no"] if attempt else [None] * 4
            row += [c.id, c.predicate, c.status, c.reason, c.measured, c.threshold, c.margin,
                    c.unit, c.source, c.evidence] if c else [None] * 10
            writer.writerow([_cell(v) for v in (*row, *limits)])
    return out.getvalue()


def _embed(value) -> str:
    # "<" only appears inside JSON strings, where this escape means the same thing
    # and cannot close the surrounding script element.
    return json.dumps(value, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


def report_html(bundle: Bundle) -> str:
    """One file holding the studio and the run. Opens from disk without a network."""
    script = STUDIO / "dist" / "studio.js"
    if not script.exists():
        raise FileNotFoundError("studio is not built: run `npm ci && npm run build` in studio/")
    page = (STUDIO / "index.html").read_text()
    parts = {
        "/*STYLE*/": (STUDIO / "src" / "style.css").read_text(),
        "__BUNDLE__": _embed(bundle.model_dump(mode="json", by_alias=True)),
        "__PEOPLE__": _embed(people(bundle)),
        "__CSV__": _embed(checks_csv(bundle)),
        "/*SCRIPT*/": script.read_text().replace("</script", "<\\/script"),
    }
    # One pass over the template, so text inside an inserted part is never substituted.
    pieces = [page]
    for marker, content in parts.items():
        template = next(p for p in pieces if isinstance(p, str) and marker in p)
        at = pieces.index(template)
        before, after = template.split(marker, 1)
        pieces[at:at + 1] = [before, (content,), after]
    return "".join(p if isinstance(p, str) else p[0] for p in pieces)
