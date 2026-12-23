"""Locked evaluation: compare four models on identical held-out trials.

    python -m studies.measurement.evaluate register REGISTRATION LEDGER_DIR   # before fitting
    python -m studies.measurement.evaluate run REGISTRATION DATA_DIR LEDGER_DIR CONSENTS PREDICTIONS.json...

The ledger records the registration, every import and deletion, and every look at
the locked split. It cannot stop someone deleting it and starting again from the
raw exports, so keep it under version control or other append-only storage. Because
of this no metric is `eligible` until something outside the tool vouches for the
ledger, and nothing does yet (PROTOCOL.md).
"""
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .ingest import check_consent, check_lock, digest
from .records import METRICS, MODELS, MeasuredTrial, Prediction, Registration

BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 230126
MIN_PROBABILITY = 1e-12  # floor for log loss; zero-probability observations are counted
MIN_GROUP_PARTICIPANTS = 5  # smaller groups are not reported, to limit re-identification
# Unfilled requirement: something outside this tool must show that the ledger is the only
# one ever used for the registration and has lost nothing. There is no way to show that
# yet, so this stays False; setting it True does not meet the requirement.
# Coordinator's call, 2026-12-23.
LEDGER_VOUCHED = False
FALSE_RATES = ("false_feasible_rate", "false_infeasible_rate")
# Metrics in [0, 1], where a bootstrap over all-zero errors would claim certainty.
BOUNDED = (*FALSE_RATES, "abstention_rate", "brier_score", "design_ranking_discordance")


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
    """metric -> error term for one trial.

    A metric is absent when the observation cannot inform it, and None when it could
    but the model gave nothing usable.
    """
    verdict = prediction.verdict if prediction else "error"  # missing stays in the denominator
    decided = verdict in ("pass", "fail")
    row = {"abstention_rate": float(not decided)}
    # Not completing is not proof of impossibility, so refusals and abandonments
    # are never counted against a "pass".
    if trial.outcome == "failed":
        row["false_feasible_rate"] = float(verdict == "pass") if decided else None
    if trial.outcome == "completed":
        row["false_infeasible_rate"] = float(verdict == "fail") if decided else None
    if trial.endpoint_m:
        row["endpoint_error_m"] = (math.dist(prediction.endpoint_m, trial.endpoint_m)
                                   if prediction and prediction.endpoint_m else None)
    for metric, field, prefix in (("trajectory_error_m", "wrist_m", "wrist"),
                                  ("force_residual_n", "force_n", "force")):
        t, columns = observed_series(trial, [f"{prefix}_{axis}" for axis in "xyz"])
        if t:
            row[metric] = series_error(getattr(prediction, field, None), t, columns)
    probs = prediction.strategy_probs if prediction else None
    chosen = "refuse" if trial.outcome == "refused" else trial.strategy
    row["strategy_log_loss"] = (None if probs is None
                                else -math.log(max(probs.get(chosen, 0), MIN_PROBABILITY)))
    p = prediction.p_completion if prediction else None
    row["brier_score"] = None if p is None else (p - (trial.outcome == "completed")) ** 2
    return row


def ranking_terms(trials, predictions):
    """For each layout/task/policy and design pair with different observed completion, 1 if misordered.

    Only participants who tried both designs count, so the comparison is paired.
    A missing or abstaining prediction becomes NaN, which counts as misordered: a
    model cannot improve its ranking score by skipping hard trials.
    Returns (shared participants, trials of design a, trials of design b, cell, a, b).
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
    for cell, designs in cells.items():
        names = sorted(designs)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                shared = sorted(designs[a].keys() & designs[b].keys())
                if shared:
                    pairs.append((shared, designs[a], designs[b], cell, a, b))
    return pairs


def discordance(pairs, weights):
    """Fraction of observably different design pairs that the model ties or reverses."""
    terms = []
    for shared, a, b, *_ in pairs:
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


def independent_comparisons(pairs):
    """Edges in a spanning forest of the (cell, design a, design b) comparisons."""
    parent = {}

    def root(node):
        while parent.setdefault(node, node) != node:
            node = parent[node]
        return node

    count = 0
    for cell, a, b in pairs:
        first, second = root((cell, a)), root((cell, b))
        if first != second:
            parent[first] = second
            count += 1
    return count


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


def wilson_upper(rate, n, z=1.96):
    """Upper 95% bound treating each participant as one observation (conservative)."""
    centre = rate + z * z / (2 * n)
    spread = z * math.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n))
    return (centre + spread) / (1 + z * z / n)


def summarize(trials, predictions):
    rows = [(t.participant_id, score(t, predictions.get(t.trial_id))) for t in trials]
    pairs = ranking_terms(trials, predictions)
    result = {}
    for metric in METRICS:
        if metric == "design_ranking_discordance":
            # only participants in observably different pairs inform the ranking
            informative = [pair for pair in pairs
                           if discordance([pair], dict.fromkeys(pair[0], 1)) is not None]
            people = sorted({p for pair in informative for p in pair[0]})
            scored = scorable = len(informative)
            value = discordance(informative, dict.fromkeys(people, 1))
            statistic = lambda w: discordance(informative, w)
        else:
            by_person = {}
            for person, row in rows:
                if row.get(metric) is not None:
                    by_person.setdefault(person, []).append(row[metric])
            people = sorted(by_person)
            scorable = sum(metric in row for _, row in rows)
            scored = sum(map(len, by_person.values()))

            def statistic(w, by_person=by_person):
                n = sum(w.get(p, 0) * len(v) for p, v in by_person.items())
                return sum(w.get(p, 0) * sum(v) for p, v in by_person.items()) / n if n else None

            value = statistic(dict.fromkeys(people, 1))
        result[metric] = summary = {"value": value, "scored": scored, "scorable": scorable}
        evidence = len(people)  # observations behind the Wilson bound
        if metric in FALSE_RATES and scorable:
            # For the bound an undecided trial is an error, so abstaining is never better
            # than being wrong. Set even when nothing was decided, for the group gate.
            worst_by_person = {}
            for person, row in rows:
                if metric in row:
                    worst_by_person.setdefault(person, []).append(
                        1.0 if row[metric] is None else row[metric])
            summary["worst_case"] = worst = (
                sum(map(sum, worst_by_person.values())) / scorable)
        else:
            worst = value
        if value is None:
            continue
        summary["participants"] = len(people)
        if metric in FALSE_RATES:
            bound_people, evidence = sorted(worst_by_person), len(worst_by_person)
            # Counting only decided people would let abstention shrink a group below
            # min_participants and so stop it gating.
            summary["participants"] = evidence

            def statistic(w, by_person=worst_by_person):
                n = sum(w.get(p, 0) * len(v) for p, v in by_person.items())
                return sum(w.get(p, 0) * sum(v) for p, v in by_person.items()) / n if n else None
        else:
            bound_people = people
        if metric == "design_ranking_discordance":
            # Pairs sharing a design are not independent, and each needs its own people.
            summary["participants"] = min(len(pair[0]) for pair in informative)
            comparisons = independent_comparisons([pair[3:] for pair in informative])
            evidence = min(summary["participants"], comparisons)
        bounds = interval(bound_people, statistic)
        if bounds and metric in BOUNDED:
            bounds[1] = max(bounds[1], wilson_upper(worst, evidence))
        summary["interval_95"] = bounds
    return result


def eligibility(registration, metric, summary):
    budget = next((b for b in registration.error_budgets if b.metric == metric), None)
    if summary["value"] is None:
        return "missing"
    if registration.evidence_source != "measured":
        return "not_eligible_synthetic_fixture"
    if budget is None:
        return "no_predeclared_budget"
    # Skipped trials would make models incomparable. The false rates instead carry
    # undecided trials into their upper bound (see summarize).
    if metric not in FALSE_RATES and summary["scored"] < summary["scorable"]:
        return "incomplete_coverage"
    if summary["participants"] < budget.min_participants or summary["interval_95"] is None:
        return "insufficient_sample"
    # Judge the unfavourable end of the interval, not the point estimate.
    return "eligible" if summary["interval_95"][1] <= budget.max_value else "outside_error_budget"


def judge(registration, metrics):
    for metric, summary in metrics.items():
        summary["status"] = eligibility(registration, metric, summary)
    return metrics


def gate_on_groups(registration, metrics, groups):
    """A metric is not eligible while any reported group is visibly outside its budget."""
    limits = {b.metric: b.max_value for b in registration.error_budgets}
    for metric, summary in metrics.items():
        failing, unassessed = [], []
        for name, group in groups.items():
            part = group.get("metrics", {}).get(metric, {})
            status = part.get("status")
            seen = part.get("worst_case", part.get("value"))
            # A small group can fail on its point estimate even without enough people for a bound.
            if status == "outside_error_budget" or (
                    seen is not None and metric in limits and seen > limits[metric]):
                failing.append(name)
            elif status != "eligible":
                unassessed.append(name)
        summary["groups_not_assessed"] = unassessed
        if summary["status"] == "eligible" and failing:
            summary |= {"status": "group_outside_error_budget", "failing_groups": failing}


def in_domain(domain, trial):
    low, high = domain.stature_m
    return (trial.task_id in domain.tasks and trial.layout_id in domain.layouts
            and trial.policy_id in domain.policies and low <= trial.stature_m <= high)


def reused(log, entry):
    """True if an earlier look at the locked split saw other data or other predictions.

    Repeating a look exactly shows nothing new, so it does not count.
    """
    def seen(record):
        return (sorted(record["data_sha256"]), sorted(sha for _, sha in record["predictions"]))

    return any(seen(json.loads(line)) != seen(entry) for line in log)


def reconcile(data, ledger):
    """The imported files must be exactly what the ledger says, unchanged.

    Returns the number of trials that were deliberately deleted, and the number of imports that
    put different content under a trial id the ledger had already seen.
    """
    expected, deleted, first, replaced = {}, 0, {}, 0
    log = Path(ledger) / "data.jsonl"
    for line in log.read_text().splitlines() if log.exists() else []:
        entry = json.loads(line)
        if entry["op"] == "import":
            replaced += first.setdefault(entry["trial_id"], entry["sha256"]) != entry["sha256"]
            expected[entry["trial_id"]] = entry["sha256"]
        else:
            expected.pop(entry["trial_id"], None)
            deleted += 1
    paths = list(Path(data).glob("trials/*.json"))
    present = {p.stem.split("__", 1)[-1]: digest(p) for p in paths}
    if len(present) != len(paths):
        raise ValueError("data does not match the import ledger: a trial id appears twice")
    if present != expected:
        differing = sorted(k for k in present.keys() | expected.keys() if present.get(k) != expected.get(k))
        raise ValueError(f"data does not match the import ledger: {differing}")
    return deleted, replaced


def load_trials(registration, registration_sha256, data):
    trials, seen = [], set()
    for path in sorted(Path(data).glob("trials/*.json")):
        trial = MeasuredTrial.model_validate_json(path.read_text())
        if path.name != f"{trial.participant_id}__{trial.trial_id}.json" or trial.trial_id in seen:
            raise ValueError(f"file name does not match its record, or trial id repeats: {path.name}")
        seen.add(trial.trial_id)
        if (trial.registration_sha256, trial.evidence_source) != (
                registration_sha256, registration.evidence_source):
            raise ValueError(f"imported under a different registration: {path.name}")
        split = registration.participant_splits.get(trial.participant_id)
        if split is None or split != registration.layout_splits.get(trial.layout_id):
            raise ValueError(f"split leakage or unregistered record: {path.name}")
        if split == "locked":
            trials.append((trial, path))
    return trials


def load_predictions(paths, trial_ids):
    by_model, files = {}, []
    for path in paths:
        files.append([str(path), digest(path)])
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


def evaluate(registration_path, data, ledger, consents_path, prediction_paths):
    registration, lock = check_lock(registration_path, ledger)
    ledger = Path(ledger)
    deleted, replaced = reconcile(data, ledger)
    loaded = load_trials(registration, lock["sha256"], data)
    trials = [t for t, _ in loaded]
    for participant in sorted({t.participant_id for t in trials}):
        check_consent(consents_path, participant)  # withdrawn: delete before evaluating
    by_model, prediction_files = load_predictions(prediction_paths, {t.trial_id for t in trials})

    log = ledger / "evaluations.jsonl"
    earlier = log.read_text().splitlines() if log.exists() else []
    run = 1 + len(earlier)
    data_digests = [digest(p) for _, p in loaded]
    entry = {"run": run, "at": _now(), "registration_sha256": lock["sha256"],
             "data_sha256": data_digests, "predictions": prediction_files}
    line = json.dumps(entry)
    with open(log, "a") as f:  # logged before any result is computed or shown
        f.write(line + "\n")
    # read again, so that a run started at the same time cannot be missed
    logged = log.read_text().splitlines()
    earlier = logged[:logged.index(line)]

    # None of these can be shown not to have helped a model, so no metric is eligible after one.
    withheld = ("not_eligible_after_deletion" if deleted
                else "not_eligible_after_replacement" if replaced
                else "not_eligible_split_reused" if reused(earlier, entry)
                else None if LEDGER_VOUCHED else "not_eligible_ledger_not_vouched")

    domain = [t for t in trials if in_domain(registration.validated_domain, t)]
    warnings = []
    if run > 1:
        warnings.append(f"locked split has been evaluated {run} times; results are no longer unseen")
    if deleted:
        warnings.append(f"{deleted} imported trials were deleted before this run")
    if replaced:
        warnings.append(f"{replaced} imports replaced a trial that had already been imported")
    if not trials:
        warnings.append("no locked trials: physical validity evidence is missing")
    report = {
        "registration": registration.id,
        "registration_sha256": lock["sha256"],
        "registered_at": lock["registered_at"],
        "data_sha256": data_digests,
        "evidence_source": registration.evidence_source,
        "locked_run_number": run,
        "ledger_vouched": LEDGER_VOUCHED,
        "warnings": warnings,
        "trials": {"locked": len(trials), "in_validated_domain": len(domain),
                   "outside_validated_domain": len(trials) - len(domain),
                   "participants": len({t.participant_id for t in trials}),
                   "outcomes": {o: sum(t.outcome == o for t in trials)
                                for o in ("completed", "failed", "abandoned", "refused")}},
        "models": {},
    }
    for model in MODELS:
        if model not in by_model:
            report["models"][model] = {"status": "missing"}
            continue
        predictions = by_model[model]
        metrics = judge(registration, summarize(domain, predictions))
        groups = {}
        for variable, levels in registration.group_levels.items():
            for level in levels:
                members = [t for t in domain if t.groups[variable] == level]
                groups[f"{variable}={level}"] = (
                    {"status": "suppressed_small_group"}
                    if len({t.participant_id for t in members}) < MIN_GROUP_PARTICIPANTS
                    else {"status": "reported",
                          "metrics": judge(registration, summarize(members, predictions))})
        gate_on_groups(registration, metrics, groups)
        if withheld:
            for part in (metrics, *(g["metrics"] for g in groups.values() if "metrics" in g)):
                for summary in part.values():
                    if summary["status"] == "eligible":
                        summary["status"] = withheld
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
            "groups_not_assessed": [n for n, g in groups.items() if g["status"] != "reported"],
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
    run.add_argument("consents")
    run.add_argument("predictions", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "register":
        print(json.dumps(register(args.registration, args.ledger)))
    else:
        print(json.dumps(evaluate(args.registration, args.data, args.ledger, args.consents, args.predictions), indent=2))


if __name__ == "__main__":
    main()
