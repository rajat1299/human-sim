"""Paired comparison of two ledgers from one frozen study.

Solver uncertainty (the lower/upper change) and sampling uncertainty (the bootstrap
intervals) are reported separately and never combined.
"""

from json import dumps
from math import fsum

import numpy as np

from .ledger import STATUSES, summarize

EPS = 1e-12


def change_bounds(a, b):
    """Conservative (lower, upper) change in feasibility from baseline a to candidate b."""
    if a.evidence is not None and a.evidence == b.evidence:
        if a.status != b.status:
            raise ValueError(f"identical evidence with different status: {a.key}")
        return 0, 0
    low = lambda r: int(r.status == "pass")
    high = lambda r: int(r.status != "fail")
    return low(b) - high(a), high(b) - low(a)


def _change(pairs):
    total = fsum(t.weight for t, *_ in pairs)

    def mass(value):
        return fsum(t.weight * value(a, b, lo, hi) for t, a, b, lo, hi in pairs) / total

    return {
        "trials": len(pairs),
        "clusters": len({t.cluster for t, *_ in pairs}),
        "lower": mass(lambda a, b, lo, hi: lo),
        "upper": mass(lambda a, b, lo, hi: hi),
        "lost": mass(lambda a, b, lo, hi: a.status == "pass" and b.status == "fail"),
        "possibly_lost": mass(lambda a, b, lo, hi: a.status == "pass" and b.status in ("unknown", "error")),
        "gained": mass(lambda a, b, lo, hi: a.status == "fail" and b.status == "pass"),
    }


def _bootstrap(pairs, replicates, seed, level):
    """Percentile intervals for the lower and upper change, resampling whole clusters."""
    clusters = sorted({t.cluster for t, *_ in pairs})
    if len(clusters) < 2:
        return None
    index = {c: i for i, c in enumerate(clusters)}
    sums = np.zeros((3, len(clusters)))  # weight, weight*lower, weight*upper
    for t, _, _, lo, hi in pairs:
        sums[:, index[t.cluster]] += (t.weight, t.weight * lo, t.weight * hi)
    rng = np.random.default_rng(seed)
    means = np.empty((replicates, 2))
    for i in range(replicates):
        weight, lower, upper = sums[:, rng.integers(len(clusters), size=len(clusters))].sum(axis=1)
        means[i] = lower / weight, upper / weight
    tails = [(1 - level) / 2, (1 + level) / 2]
    return {name: tuple(float(q) for q in np.quantile(means[:, i], tails))
            for i, name in enumerate(("lower", "upper"))}


def compare(a, b, *, replicates=2000, seed=None, level=0.95):
    """Paired change from ledger a (baseline) to ledger b (candidate)."""
    if a.study.digest != b.study.digest:
        raise ValueError("ledgers come from different frozen studies and cannot be paired")
    pairs = [(t, ra, rb, *change_bounds(ra, rb)) for (t, ra), (_, rb) in zip(a.rows(), b.rows())]
    total = fsum(t.weight for t, *_ in pairs)

    transitions = {}
    for before in STATUSES:
        transitions[before] = {}
        for after in STATUSES:
            cell = [p[0] for p in pairs if (p[1].status, p[2].status) == (before, after)]
            transitions[before][after] = {
                "count": len(cell),
                "mass": fsum(t.weight for t in cell) / total,
                "trials": [t.key.model_dump() for t in cell],
            }

    # Gains in one place must not hide losses in another, so policy, task, each policy x task
    # cell and each prespecified group within its cell are all groups.
    def labels(trial):
        policy, task = trial.key.policy, trial.key.task
        # lists, not joined strings: names may contain any separator
        return {("policy", policy), ("task", task), ("policy/task", dumps([policy, task])), *trial.groups,
                *((f"cell/{dimension}", dumps([policy, task, value])) for dimension, value in trial.groups)}

    members = [labels(p[0]) for p in pairs]
    groups = {}
    for name in sorted(set().union(*members)):
        groups["=".join(name)] = _change([p for p, mine in zip(pairs, members) if name in mine])

    overall = _change(pairs)
    publishable = summarize(a)["publishable"] and summarize(b)["publishable"]
    # one lost assertion is a regression even when the net change is positive
    if not publishable:
        verdict = "error"
    elif overall["lost"] > 0:
        verdict = "regression"
    elif any(lo < 0 for *_, lo, _ in pairs):
        verdict = "unresolved"
    else:
        verdict = "no_regression"

    return {
        "baseline": a.design,
        "candidate": b.design,
        "study": a.study.digest,
        "baseline_revision": a.revision,
        "candidate_revision": b.revision,
        "change": overall,
        "transitions": transitions,
        "groups": groups,
        "sampling_interval": _bootstrap(pairs, replicates, a.study.seed if seed is None else seed, level),
        "interval_note": f"cluster bootstrap over the sampled units at level {level}; "
                         "not demographic confidence and not solver uncertainty",
        "publishable": publishable,
        "verdict": verdict,
    }
