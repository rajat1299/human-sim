"""Cross-check against the run bundles Codex's runtime writes today."""

import json
from pathlib import Path

from runtime.execution import compare as runtime_compare
from runtime.execution import evaluate

from studies.analysis import compare, ledgers_from_run, summarize

DOCS = Path(__file__).parents[2] / "docs/human-sim"


def test_the_diagnostic_run_gives_the_same_bounds_as_the_runtime():
    run = evaluate(json.loads((DOCS / "kitchen.json").read_text()))
    ledgers = ledgers_from_run(run)
    theirs = runtime_compare(run, run)["comparisons"]
    assert set(ledgers) == {"base", "lower", "forward", "screen"}
    for design, ledger in ledgers.items():
        mine = compare(ledgers["base"], ledger)["change"]
        assert [mine["lower"], mine["upper"]] == theirs[design]["delta_bounds"]
    assert compare(ledgers["base"], ledgers["lower"])["change"]["gained"] == 1
    assert compare(ledgers["lower"], ledgers["screen"])["verdict"] == "regression"


def test_the_unresolved_full_experiment_stays_unresolved():
    raw = json.loads((DOCS / "experiment.json").read_text())
    raw["population"]["identities"] = 4
    ledgers = ledgers_from_run(evaluate(raw))
    assert summarize(ledgers["base"])["mass"]["unknown"] == 1
    result = compare(ledgers["base"], ledgers["lower"])
    assert (result["change"]["lower"], result["change"]["upper"]) == (-1, 1)
    assert result["verdict"] == "unresolved"
    assert result["change"]["clusters"] == 4  # one per body, not one per body and policy
    assert set(result["groups"]) == {"policy=standing", "policy=seated"}
