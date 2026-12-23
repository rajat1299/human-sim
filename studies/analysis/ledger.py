"""Frozen trial assignments and their outcomes."""

from hashlib import sha256
from json import dumps
from math import fsum
from typing import get_args

from pydantic import NonNegativeFloat, NonNegativeInt, PositiveFloat, model_validator

from contracts.inputs import Name, Record, unique
from contracts.records import Status

STATUSES = get_args(Status)


class TrialKey(Record):
    participant: Name  # body-device pair, or the group in a multi-actor encounter
    task: Name
    policy: Name
    draw: NonNegativeInt


class Trial(Record):
    key: TrialKey
    weight: PositiveFloat
    cluster: Name  # independent unit that the bootstrap resamples
    groups: tuple[tuple[Name, Name], ...] = ()  # prespecified (dimension, value)

    @model_validator(mode="after")
    def labels(self):
        if any("=" in dimension for dimension, _ in self.groups):
            raise ValueError("a group dimension cannot contain '='")  # labels are dimension=value
        return self


class Result(Record):
    key: TrialKey
    status: Status
    # cache-key digest of every input and the witness: equal digests mean identical evidence
    evidence: Name | None = None
    effort: NonNegativeFloat | None = None
    time_s: NonNegativeFloat | None = None
    reason: Name | None = None
    outcome: Name | None = None  # trial_key of the contracts.Outcome this came from

    @model_validator(mode="after")
    def decided_needs_evidence(self):
        if self.status in ("pass", "fail") and self.evidence is None:
            raise ValueError(f"{self.status} requires evidence")
        return self


class Study(Record):
    """Everything held fixed across designs. The scene revision is deliberately absent."""

    scenario: Name
    solver: Name  # solver configuration and budget digest
    seed: NonNegativeInt
    trials: tuple[Trial, ...]

    @model_validator(mode="after")
    def assigned(self):
        if not self.trials:
            raise ValueError("a study needs at least one assigned trial")
        unique(t.key for t in self.trials)
        # repeated observations of one body must be resampled together
        if len({(t.key.participant, t.cluster) for t in self.trials}) > len({t.key.participant for t in self.trials}):
            raise ValueError("a participant belongs to more than one cluster")
        return self

    @property
    def digest(self):
        rows = sorted(t.model_dump_json() for t in self.trials)
        return sha256("\n".join([self.scenario, self.solver, str(self.seed), *rows]).encode()).hexdigest()


class Ledger(Record):
    study: Study
    design: Name
    revision: Name  # scene revision digest this design was evaluated on
    nuisance: Name | None = None  # perturbation applied in a confirmation run
    results: tuple[Result, ...]

    @model_validator(mode="after")
    def assigned_only(self):
        keys = unique(r.key for r in self.results)
        if keys - {t.key for t in self.study.trials}:
            raise ValueError("result for an unassigned trial")
        return self

    def rows(self):
        """(trial, result) for every assigned trial, in key order so ledgers of one study align.

        A missing job is an error, never dropped.
        """
        found = {r.key: r for r in self.results}
        return [(t, found.get(t.key) or Result(key=t.key, status="error", reason="missing_result"))
                for t in sorted(self.study.trials, key=lambda t: t.key.model_dump_json())]


def assigned(record):
    """The paired assignment a contracts.Trial record states."""
    return Trial(
        key=TrialKey(participant=dumps(record.humans, separators=(",", ":")), task=record.task,
                     policy=record.policy, draw=record.draw),
        weight=record.weight, cluster=record.cluster,
        groups=tuple(tuple(g.split("=", 1)) if "=" in g else ("group", g) for g in record.groups))


def observed(outcome):
    """The result a contracts.Outcome states, under the assignment its own trial record names."""
    return Result(
        key=assigned(outcome.trial).key, status=outcome.status,
        evidence=outcome.witness or outcome.certificate,
        effort=outcome.effort, time_s=outcome.task_time_s,
        reason=";".join(outcome.reasons) or None, outcome=outcome.trial_key)


def summarize(ledger):
    rows = ledger.rows()
    total = fsum(t.weight for t, _ in rows)
    mass = {s: fsum(t.weight for t, r in rows if r.status == s) / total for s in STATUSES}
    return {
        "assigned": len(rows),
        "count": {s: sum(r.status == s for _, r in rows) for s in STATUSES},
        "mass": mass,
        "feasible_bounds": (mass["pass"], 1 - mass["fail"]),
        "publishable": mass["error"] == 0,
    }
