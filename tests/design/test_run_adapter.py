"""Cross-check against the run bundles Codex's runtime writes today."""

import json
from pathlib import Path

import pytest

from runtime.execution import compare as runtime_compare
from runtime.execution import evaluate, serialize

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
    assert {g for g in result["groups"] if g.startswith("policy=")} == {"policy=standing", "policy=seated"}


def test_rows_keep_their_outcome_reference_and_reason():
    run = evaluate(json.loads((DOCS / "kitchen.json").read_text()))
    ledgers = ledgers_from_run(run)
    result, = ledgers["base"].results
    assert result.outcome == run["outcomes"][0]["outcome"]["trial_key"] and result.evidence
    assert ledgers["base"].revision == run["outcomes"][0]["outcome"]["trial"]["scene_revision"]
    assert ledgers["base"].revision != ledgers["lower"].revision


def test_runs_with_different_frozen_inputs_do_not_pair():
    raw = json.loads((DOCS / "experiment.json").read_text())
    raw["population"]["identities"] = 2
    base = ledgers_from_run(evaluate(raw))["base"]
    changed = json.loads(json.dumps(raw))
    changed["goals"] = changed["goals"][:1]
    with pytest.raises(ValueError, match="different frozen studies"):
        compare(base, ledgers_from_run(evaluate(changed))["base"])
    held_out = ledgers_from_run(evaluate({**raw, "seed": 9083}))["base"]
    assert not {t.cluster for t in base.study.trials} & {t.cluster for t in held_out.study.trials}
    assert held_out.revision == base.revision  # same scene, so confirmation can be matched
    for field, value in (("pair_across_designs", False), ("weighting", "custom")):
        other = json.loads(json.dumps(raw))
        other["population"][field] = value
        with pytest.raises(ValueError):
            ledgers_from_run(evaluate(other))


def test_evidence_uses_the_verified_trial_bound_reference():
    raw = json.loads((DOCS / "kitchen.json").read_text())
    run = evaluate(raw)
    ledgers = ledgers_from_run(run)
    mine, = ledgers["base"].results
    assert mine.evidence == run["outcomes"][0]["outcome"]["certificate"]
    assert ledgers["base"].study.solver == ledgers_from_run(evaluate(raw))["base"].study.solver


def test_a_result_computed_for_another_design_is_rejected():
    """Even reserializing a misfiled result cannot make it valid for the baseline."""
    run = evaluate(json.loads((DOCS / "kitchen.json").read_text()))
    base, lower = run["outcomes"][0], run["outcomes"][1]
    base.update(status=lower["status"], evidence=lower["evidence"])
    serialize(run)  # builds a valid contracts.Outcome for the misfiled result
    with pytest.raises(ValueError):
        ledgers_from_run(run)


def test_cli_compares_diagnostic_evidence_without_exporting_a_patch(tmp_path, capsys):
    from cli.main import main
    from runtime.execution import save

    path = str(tmp_path / "fixture")
    save(path, evaluate(json.loads((DOCS / "kitchen.json").read_text())))
    main(["compare", path, path, "--paired"])
    comparison = json.loads(capsys.readouterr().out)["comparisons"]["lower"]
    assert comparison["analysis"]["change"]["gained"] == 1
    main(["export", path, "--review-only"])
    assert not json.loads(capsys.readouterr().out).get("previews")


def test_cli_exports_only_verified_declared_edits_for_review(tmp_path, capsys):
    pytest.importorskip("studies.scenarios.load")
    from cli.main import main
    from runtime.execution import save

    raw = json.loads((DOCS / "experiment.json").read_text())
    raw["population"].update(identities=2, holdout_identities=1)
    path, output = str(tmp_path / "study"), str(tmp_path / "designs")
    run = evaluate(raw)
    save(path, run)
    main(["optimize", path, "--output", output])
    result = json.loads(capsys.readouterr().out)
    assert result["analysis"]["decision"] == "abstain"
    assert result["analysis"]["recommended"] is None
    main(["export", output, "--review-only"])
    previews = json.loads(capsys.readouterr().out)["previews"]
    assert len(previews) == 2
    for preview, design in zip(previews, ("lower", "forward")):
        patch, review = preview["patch"], preview["review"]
        assert patch["base_digest"] == run["compiled_designs"]["base"]["scene_revision"]
        assert patch["edits"] == run["compiled_designs"][design]["edits"]
        assert patch["edit_semantics"] == "absolute"
        assert review["status"] == "unapplied" and not review["recommended"]
        assert review["comparison"]["candidate_revision"] == run["compiled_designs"][design]["scene_revision"]

    run["compiled_designs"]["lower"]["edits"]["shelf.top_y"] = 9.0
    path = str(tmp_path / "forged")
    save(path, run)
    with pytest.raises(SystemExit):
        main(["export", path, "--review-only"])
