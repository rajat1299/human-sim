"""Locked evaluation: compare four models on identical held-out trials.

    python -m studies.measurement.evaluate register REGISTRATION LEDGER_DIR   # before fitting
    python -m studies.measurement.evaluate run REGISTRATION DATA_DIR LEDGER_DIR PREDICTIONS.json...

The ledger records every look at the locked split. It cannot stop someone deleting
it, so keep it under version control or other append-only storage.
"""
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .ingest import digest
from .records import METRICS, MODELS, MeasuredTrial, Prediction, Registration

BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 230126
MIN_PROBABILITY = 1e-12  # floor for log loss; zero-probability observations are counted


def participants_needed(pilot_sd, half_width, z=1.96):
    """Participants per group for a mean with the given 95% half width (normal approximation)."""
    if pilot_sd <= 0 or half_width <= 0:
        raise ValueError("pilot_sd and half_width must be positive")
    return math.ceil((z * pilot_sd / half_width) ** 2)


def register(registration_path, ledger):
    Registration.model_validate_json(Path(registration_path).read_text())
    ledger = Path(ledger)
    ledger.mkdir(parents=True, exist_ok=True)
    record = {"sha256": digest(registration_path), "registered_at": _now()}
    with open(ledger / "registration.lock", "x") as f:  # "x": never overwrite a lock
        json.dump(record, f)
    return record


def _now():
    return datetime.now(timezone.utc).isoformat()


def series_error(predicted, observed_t, observed_xyz):
    """RMS distance to observed x, y, z columns at observed times, or None if the prediction does not cover them."""
    if predicted is None or not observed_t:
        return None
    if predicted.t[0] > observed_t[0] or predicted.t[-1] < observed_t[-1]:
        return None
    xyz = np.array(predicted.xyz)
    at = np.column_stack([np.interp(observed_t, predicted.t, xyz[:, i]) for i in range(3)])
    return float(np.sqrt(np.mean(np.sum((at - np.column_stack(observed_xyz)) ** 2, axis=1))))


def observed_series(trial, names):
    for stream in trial.streams:
        if all(n in stream.columns for n in names):
            return stream.t, [stream.columns[n] for n in names]
    return (), []


def score(trial, prediction):
    """Per-trial terms: metric -> value, absent when the trial cannot inform the metric."""
    verdict = prediction.verdict if prediction else "error"  # missing stays in the denominator
    row = {"abstention_rate": float(verdict in ("unknown", "error"))}
    # Not completing is not proof of impossibility, so refusals and abandonments
    # are never counted against a "pass".
    if trial.outcome == "failed":
        row["false_feasible_rate"] = float(verdict == "pass")
    if trial.outcome == "completed":
        row["false_infeasible_rate"] = float(verdict == "fail")
    if prediction is None:
        return row
    if prediction.endpoint_m and trial.endpoint_m:
        row["endpoint_error_m"] = math.dist(prediction.endpoint_m, trial.endpoint_m)
    for metric, series, names in (
            ("trajectory_error_m", prediction.wrist_m, ("wrist_x", "wrist_y", "wrist_z")),
            ("force_residual_n", prediction.force_n, ("force_x", "force_y", "force_z"))):
        t, columns = observed_series(trial, names)
        if t:
            error = series_error(series, t, columns)
            if error is not None:
                row[metric] = error
    if prediction.strategy_probs is not None:
        chosen = "refuse" if trial.outcome == "refused" else trial.strategy
        row["strategy_log_loss"] = -math.log(max(prediction.strategy_probs.get(chosen, 0), MIN_PROBABILITY))
    if prediction.p_completion is not None:
        row["brier_score"] = (prediction.p_completion - (trial.outcome == "completed")) ** 2
    return row


def ranking_terms(trials, predictions):
    """For each layout/task/policy and design pair with different observed completion, 1 if misordered.

    Only participants who tried both designs count, so the comparison is paired.
    A missing or abstaining prediction becomes NaN, which counts as misordered: a
    model cannot improve its ranking score by skipping hard trials.
    Returns (shared participants, trials of design a, trials of design b).
    """
    cells = {}
    for trial in trials:
        prediction = predictions.get(trial.trial_id)
        value = math.nan
        if prediction is not None:
            if prediction.p_completion is not None:
                value = prediction.p_completion
            elif prediction.verdict in ("pass", "fail"):
                value = float(prediction.verdict == "pass")
        key = (trial.layout_id, trial.task_id, trial.policy_id)
        cells.setdefault(key, {}).setdefault(trial.design_id, {}).setdefault(
            trial.participant_id, []).append((float(trial.outcome == "completed"), value))
    pairs = []
    for designs in cells.values():
        names = sorted(designs)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                shared = sorted(designs[a].keys() & designs[b].keys())
                if shared:
                    pairs.append((shared, designs[a], designs[b]))
    return pairs


def discordance(pairs, weights):
    """Fraction of observably different design pairs that the model ties or reverses."""
    terms = []
    for shared, a, b in pairs:
        shared = [p for p in shared if weights.get(p, 0)]  # 0 * NaN would leak NaN
        total = sum(weights[p] for p in shared)
        if not total:
            continue
        def mean(design, index):
            return sum(weights[p] * np.mean([v[index] for v in design[p]]) for p in shared) / total
        observed = mean(a, 0) - mean(b, 0)
        if abs(observed) > 1e-12:
            predicted = mean(a, 1) - mean(b, 1)
            terms.append(float(not predicted * observed > 1e-12))
    return float(np.mean(terms)) if terms else None


def interval(participants, statistic):
    """95% percentile bootstrap over participants; repeated trials stay together."""
    if len(participants) < 2:
        return None
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = []
    for _ in range(BOOTSTRAP_DRAWS):
        counts = np.bincount(rng.integers(len(participants), size=len(participants)),
                             minlength=len(participants))
        value = statistic(dict(zip(participants, counts.tolist())))
        if value is not None:
            draws.append(value)
    if not draws:
        return None
    return [float(x) for x in np.percentile(draws, [2.5, 97.5])]


def summarize(trials, predictions):
    rows = [(t.participant_id, score(t, predictions.get(t.trial_id))) for t in trials]
    pairs = ranking_terms(trials, predictions)
    result = {}
    for metric in METRICS:
        if metric == "design_ranking_discordance":
            people = sorted({p for shared, _, _ in pairs for p in shared})
            value = discordance(pairs, dict.fromkeys(people, 1))
            count = len(pairs)
            statistic = lambda w: discordance(pairs, w)
        else:
            by_person = {}
            for person, row in rows:
                if metric in row:
                    by_person.setdefault(person, []).append(row[metric])
            people = sorted(by_person)
            count = sum(map(len, by_person.values()))

            def statistic(w, by_person=by_person):
                n = sum(w.get(p, 0) * len(v) for p, v in by_person.items())
                return sum(w.get(p, 0) * sum(v) for p, v in by_person.items()) / n if n else None

            value = statistic(dict.fromkeys(people, 1))
        if value is None:
            result[metric] = {"value": None, "status": "missing"}
        else:
            result[metric] = {"value": value, "n": count, "participants": len(people),
                              "interval_95": interval(people, statistic)}
    return result


def eligibility(registration, metric, summary):
    budget = next((b for b in registration.error_budgets if b.metric == metric), None)
    if summary["value"] is None:
        return "missing"
    if registration.evidence_source != "measured":
        return "not_eligible_synthetic_fixture"
    if budget is None:
        return "no_predeclared_budget"
    if summary["participants"] < budget.min_participants or summary["interval_95"] is None:
        return "insufficient_sample"
    # Judge the unfavourable end of the interval, not the point estimate.
    return "eligible" if summary["interval_95"][1] <= budget.max_value else "outside_error_budget"


def in_domain(domain, trial):
    low, high = domain.stature_m
    return (trial.task_id in domain.tasks and trial.layout_id in domain.layouts
            and trial.policy_id in domain.policies and low <= trial.stature_m <= high)


def load_trials(registration, data):
    trials = []
    for path in sorted(Path(data).glob("trials/*.json")):
        trial = MeasuredTrial.model_validate_json(path.read_text())
        split = registration.participant_splits.get(trial.participant_id)
        if split is None or split != registration.layout_splits.get(trial.layout_id):
            raise ValueError(f"split leakage or unregistered record: {path.name}")
        if split == "locked":
            trials.append((trial, path))
    return trials


def load_predictions(paths, trial_ids):
    by_model, files = {}, {}
    for path in paths:
        files[Path(path).name] = digest(path)
        for raw in json.loads(Path(path).read_text()):
            prediction = Prediction.model_validate_json(json.dumps(raw))
            if prediction.trial_id not in trial_ids:
                raise ValueError(f"prediction for a trial outside the locked split: {prediction.trial_id}")
            chosen = by_model.setdefault(prediction.model, {})
            if prediction.trial_id in chosen:
                raise ValueError(f"duplicate prediction: {prediction.model} {prediction.trial_id}")
            chosen[prediction.trial_id] = prediction
    for model, chosen in by_model.items():
        if len({p.model_digest for p in chosen.values()}) != 1:
            raise ValueError(f"{model} mixes predictions from different model versions")
    return by_model, files


def evaluate(registration_path, data, ledger, prediction_paths):
    registration = Registration.model_validate_json(Path(registration_path).read_text())
    ledger = Path(ledger)
    lock = ledger / "registration.lock"
    if not lock.exists():
        raise ValueError("register before evaluating")
    if json.loads(lock.read_text())["sha256"] != digest(registration_path):
        raise ValueError("registration changed after it was locked")

    loaded = load_trials(registration, data)
    trials = [t for t, _ in loaded]
    by_model, prediction_files = load_predictions(prediction_paths, {t.trial_id for t in trials})

    log = ledger / "evaluations.jsonl"
    run = 1 + (len(log.read_text().splitlines()) if log.exists() else 0)
    entry = {"run": run, "at": _now(), "registration_sha256": digest(registration_path),
             "data_sha256": [digest(p) for _, p in loaded], "predictions": prediction_files}
    with open(log, "a") as f:  # logged before any result is computed or shown
        f.write(json.dumps(entry) + "\n")

    domain = [t for t in trials if in_domain(registration.validated_domain, t)]
    report = {
        "registration": registration.id,
        "evidence_source": registration.evidence_source,
        "locked_run_number": run,
        "warnings": ([] if run == 1 else
                     [f"locked split has been evaluated {run} times; results are no longer unseen"]),
        "trials": {"locked": len(trials), "in_validated_domain": len(domain),
                   "outside_validated_domain": len(trials) - len(domain),
                   "participants": len({t.participant_id for t in trials}),
                   "outcomes": {o: sum(t.outcome == o for t in trials)
                                for o in ("completed", "failed", "abandoned", "refused")}},
        "models": {},
    }
    if not trials:
        report["warnings"].append("no locked trials: physical validity evidence is missing")
    for model in MODELS:
        if model not in by_model:
            report["models"][model] = {"status": "missing"}
            continue
        predictions = by_model[model]
        metrics = summarize(domain, predictions)
        for metric, summary in metrics.items():
            summary["status"] = eligibility(registration, metric, summary)
        groups = {}
        for variable in registration.group_variables:
            for level in sorted({t.groups[variable] for t in domain}):
                members = [t for t in domain if t.groups[variable] == level]
                groups[f"{variable}={level}"] = summarize(members, predictions)
        contradictions = [t.trial_id for t in trials
                          if (p := predictions.get(t.trial_id))
                          and (p.verdict, t.outcome) in (("pass", "failed"), ("fail", "completed"))]
        errors = {t.trial_id: score(t, predictions.get(t.trial_id)).get("trajectory_error_m")
                  for t in trials}
        measured = [k for k, v in errors.items() if v is not None]
        report["models"][model] = {
            "status": "evaluated",
            "model_digest": next(iter(predictions.values())).model_digest,
            "missing_predictions": sum(t.trial_id not in predictions for t in trials),
            "metrics": metrics,
            "groups": groups,
            "mismatches_to_explain": {
                "contradicted_verdicts": contradictions,
                "largest_trajectory_error": max(measured, key=errors.get) if measured else None},
            "zero_probability_strategies": sum(
                1 for t in domain
                if (p := predictions.get(t.trial_id)) and p.strategy_probs is not None
                and p.strategy_probs.get("refuse" if t.outcome == "refused" else t.strategy, 0) == 0),
        }
    reports = Path(data) / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / f"evaluation-{run}.json").write_text(json.dumps(report, indent=2))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    lock = commands.add_parser("register")
    lock.add_argument("registration")
    lock.add_argument("ledger")
    run = commands.add_parser("run")
    run.add_argument("registration")
    run.add_argument("data")
    run.add_argument("ledger")
    run.add_argument("predictions", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "register":
        print(json.dumps(register(args.registration, args.ledger)))
    else:
        print(json.dumps(evaluate(args.registration, args.data, args.ledger, args.predictions), indent=2))


if __name__ == "__main__":
    main()
