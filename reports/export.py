"""Exports of a stored run: a flat check table and a self-contained offline report."""

import csv
import io
import json
from pathlib import Path

from .bundle import Bundle

STUDIO = Path(__file__).resolve().parents[1] / "studio"
COLUMNS = ("trial", "design", "body", "policy", "trial_status", "validity", "attempt", "check",
           "predicate", "status", "reason", "measured", "threshold", "margin", "unit",
           "source", "evidence")


def _cell(value):
    # Spreadsheets run text that starts like a formula. Numbers are left as numbers.
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def checks_csv(bundle: Bundle) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for trial in bundle.trials:
        head = (trial.key, trial.design, trial.body, trial.policy,
                trial.status or "not assessed", trial.validity)
        rows = [("", c) for c in trial.checks] + [(a.id, c) for a in trial.attempts for c in a.checks]
        for attempt, c in rows:
            writer.writerow([_cell(v) for v in (
                *head, attempt, c.id, c.predicate, c.status, c.reason, c.measured, c.threshold,
                c.margin, c.unit, c.source, c.evidence)])
        if not rows:  # a trial with no checks still counts
            writer.writerow([_cell(v) for v in head] + [""] * (len(COLUMNS) - len(head)))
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
