"""The studio's view of one stored run.

Studio-side only and provisional. Codex owns the shared records (contracts/records.py);
reports/runs.py reads those. This adds what drawing needs that they do not carry yet:
display geometry, per-attempt violations and measured numbers on checks
(see reports/schema-requests.md).

Lengths are metres, time is seconds, angles are degrees (the check's `unit` says which).
Nothing here computes an outcome: statuses and measurements arrive already decided.
"""

from collections import Counter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from contracts import Experiment
from contracts.records import Status

Name = Annotated[str, Field(pattern=r"\S")]
Vec3 = tuple[float, float, float]
Matrix = tuple[
    float, float, float, float, float, float, float, float,
    float, float, float, float, float, float, float, float,
]  # row-major 4x4
Validity = Literal["provisional", "validated"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False,
                              frozen=True, serialize_by_alias=True)


class Unresolved(Record):
    field: Name
    reason: Name
    options: tuple[Name, ...] = ()


class Part(Record):
    id: Name
    role: Name
    unresolved: tuple[Unresolved, ...] = ()
    marker: bool = False  # a point, drawn with a size so it can be seen


class Box(Part):
    kind: Literal["box"]
    min: Vec3
    max: Vec3


class Sphere(Part):
    kind: Literal["sphere"]
    center: Vec3
    radius: PositiveFloat


class Capsule(Part):
    kind: Literal["capsule"]
    start: Vec3
    end: Vec3
    radius: PositiveFloat


class Mesh(Part):
    kind: Literal["mesh"]
    vertices: tuple[Vec3, ...]
    faces: tuple[tuple[int, int, int], ...]

    @model_validator(mode="after")
    def indices(self):
        if any(not 0 <= i < len(self.vertices) for face in self.faces for i in face):
            raise ValueError(f"mesh {self.id}: face index out of range")
        return self


Node = Annotated[Box | Sphere | Capsule | Mesh, Field(discriminator="kind")]


class Line(Record):
    start: Vec3
    end: Vec3
    label: Name


class Boundary(Record):
    """A stored reach (or similar) limit, drawn as a circle."""
    center: Vec3
    radius: PositiveFloat
    normal: Vec3
    label: Name


class Marker(Record):
    at: Vec3
    label: Name


class Check(Record):
    id: Name
    category: Literal["reach", "visibility", "clearance", "posture", "dynamics",
                      "manipulation", "task", "input"]
    predicate: Name
    status: Status
    reason: str | None = None
    measured: float | None = None
    threshold: float | None = None
    margin: float | None = None
    unit: Name | None = None
    interval: tuple[float, float] | None = None
    ids: tuple[Name, ...] = ()
    evidence: Name
    source: Name  # producer and version of this number
    lines: tuple[Line, ...] = ()
    boundary: Boundary | None = None
    markers: tuple[Marker, ...] = ()


class Force(Record):
    at: Vec3
    newtons: Vec3
    label: Name


class Frame(Record):
    t: float
    joints: dict[str, Vec3]
    transforms: dict[str, Matrix] = {}  # moving scene nodes, relative to the design scene
    forces: tuple[Force, ...] = ()


Verdict = Literal["regression", "unresolved", "no_regression", "error"]
Change = Annotated[float, Field(ge=-1, le=1)]
Share = Annotated[float, Field(ge=0, le=1)]


class Stat(Record):
    label: Name
    value: float
    unit: Name
    source: Name


class Attempt(Record):
    id: Name
    strategy: Name
    status: Status
    reason: str | None = None
    bones: tuple[tuple[Name, Name], ...]
    radius: PositiveFloat
    frames: tuple[Frame, ...] = Field(min_length=1)
    surface: Mesh | None = None
    checks: tuple[Check, ...] = ()  # violations found on this attempt
    measures: tuple[Stat, ...] = ()  # descriptive values with no pass or fail

    @model_validator(mode="after")
    def consistent(self):
        times = [f.t for f in self.frames]
        if any(a >= b for a, b in zip(times, times[1:])):
            raise ValueError(f"attempt {self.id}: timestamps must increase")
        for frame in self.frames:
            missing = {j for bone in self.bones for j in bone} - frame.joints.keys()
            if missing:
                raise ValueError(f"attempt {self.id}: unknown joints {sorted(missing)}")
        return self


class Trial(Record):
    key: Name
    design: Name
    body: Name
    policy: Name
    pair: Name | None = None  # the run's pairing key; different keys are different draws
    status: Status | None  # None: only per-check results exist
    validity: Validity
    unresolved: tuple[Name, ...] = ()
    checks: tuple[Check, ...]
    attempts: tuple[Attempt, ...] = ()
    witness: Name | None = None


class Body(Record):
    id: Name
    label: Name
    groups: dict[str, str] = {}
    eye: Vec3 | None = None
    left_eye: Vec3 | None = None
    right_eye: Vec3 | None = None
    shoulder: Vec3 | None = None
    measurements_m: dict[str, float] = {}


class Design(Record):
    id: Name
    label: Name
    edits_m: tuple[tuple[Name, float], ...]
    scene: tuple[Node, ...]


class Comparison(Record):
    baseline: Name
    candidate: Name
    recommendation: str | None = None
    stats: tuple[Stat, ...] = ()
    verdict: Verdict | None = None
    note: str | None = None  # why there is no paired analysis, when it failed


class HeldOut(Record):
    """One held-out confirmation run of a candidate, as recorded."""

    run: Name
    change_lower: Change
    lost: Share
    possibly_lost: Share
    verdict: Verdict
    publishable: bool
    worst_group: Name
    worst_group_lower: Change


class Proposal(Record):
    """One candidate edit in a design search record."""

    id: Name
    edits: tuple[tuple[Name, float | str], ...]
    constraints: dict[str, Status]
    within_space: bool
    # search-stage comparison with the unedited design
    change_lower: Change
    change_upper: Change
    lost: Share
    possibly_lost: Share
    verdict: Verdict
    on_front: bool
    confirmed: bool
    held_out: tuple[HeldOut, ...]


class Rejected(Record):
    id: Name
    edits: tuple[tuple[Name, float | str], ...]
    constraints: dict[str, Status]


class DesignSearch(Record):
    """What a design search recorded. The studio neither runs nor confirms it."""

    decision: Literal["recommend", "tradeoffs", "abstain"]
    recommended: str | None
    reasons: tuple[str, ...]
    scope: str
    candidates: tuple[Proposal, ...]
    rejected: tuple[Rejected, ...]
    screened_out: tuple[Name, ...]
    screen_valid: bool
    unsearched: tuple[str, ...]
    exhaustive: bool

    @model_validator(mode="after")
    def supported(self):
        _unique("candidate", [*(c.id for c in self.candidates), *(r.id for r in self.rejected),
                              *self.screened_out])
        if self.exhaustive and self.unsearched:
            raise ValueError("a search with unsearched variables is not exhaustive")
        for c in self.candidates:
            _unique(f"held-out run of {c.id}", (h.run for h in c.held_out))
            if c.confirmed and (not c.held_out or any(h.change_lower <= 0 for h in c.held_out)):
                raise ValueError(f"{c.id} is marked confirmed, which its held-out runs do not support")
        if (self.decision == "recommend") != (self.recommended is not None):
            raise ValueError("a recommendation names a candidate, and only a recommendation does")
        if self.recommended is not None:
            best = next((c for c in self.candidates if c.id == self.recommended), None)
            if (best is None or not best.confirmed or not best.edits or not best.within_space
                    or best.change_lower <= 0 or set(best.constraints.values()) - {"pass"}
                    or not self.screen_valid or any(c.verdict == "error" for c in self.candidates)
                    or any(not h.publishable for h in best.held_out)):
                raise ValueError("the recommended candidate is unconfirmed, unimproved, out of "
                                 "bounds or has an unmet constraint, or the search had errors")
        return self


class Run(Record):
    id: Name
    title: Name
    source: Literal["fixture", "engine"]
    fixture_label: Name | None = None
    notice: Name | None = None
    verified: bool = False  # the engine re-checked this run before it was shown
    experiment_ran: bool = False  # the attached experiment is what produced the results
    complete: bool
    code_revision: Name
    inputs_sha256: dict[str, str]
    notes: tuple[Name, ...] = ()


def _unique(kind, ids):
    counts = Counter(ids)
    repeated = sorted(i for i, n in counts.items() if n > 1)
    if repeated:
        raise ValueError(f"duplicate {kind}: {repeated}")
    return set(counts)


class Bundle(Record):
    schema_id: Literal["human-sim.studio-bundle.v0"] = Field(alias="schema")
    run: Run
    experiment: Experiment | None = None
    designs: tuple[Design, ...] = Field(min_length=1)
    bodies: tuple[Body, ...] = Field(min_length=1)
    trials: tuple[Trial, ...]
    comparisons: tuple[Comparison, ...] = ()
    search: DesignSearch | None = None

    @model_validator(mode="after")
    def references(self):
        if (self.run.source == "fixture") != (self.run.fixture_label is not None):
            raise ValueError("fixture runs, and only fixture runs, carry a fixture_label")
        designs = _unique("design", (d.id for d in self.designs))
        bodies = _unique("body", (b.id for b in self.bodies))
        nodes = {d.id: _unique(f"node in {d.id}", (n.id for n in d.scene)) for d in self.designs}
        _unique("trial key", (t.key for t in self.trials))
        _unique("trial for design, body and policy",
                (f"{t.design}/{t.body}/{t.policy}" for t in self.trials))
        for trial in self.trials:
            if trial.design not in designs or trial.body not in bodies:
                raise ValueError(f"trial {trial.key}: unknown design or body")
            _unique(f"check in {trial.key}", (c.id for c in trial.checks))
            attempts = _unique(f"attempt in {trial.key}", (a.id for a in trial.attempts))
            if trial.witness is not None and trial.witness not in attempts:
                raise ValueError(f"trial {trial.key}: unknown witness")
            for attempt in trial.attempts:
                if attempt.status == "pass" and any(c.status != "pass" for c in attempt.checks
                                                    if c.predicate != "closest_approach"):
                    raise ValueError(f"trial {trial.key}: a passing attempt has a failed check")
            if trial.status != "pass" and trial.witness is not None:
                raise ValueError(f"trial {trial.key}: only a pass has a witness")
            if trial.status == "fail" and not any(
                    c.status == "fail" for c in (*trial.checks, *(c for a in trial.attempts for c in a.checks))):
                raise ValueError(f"trial {trial.key}: a failure needs a failed check")
            if trial.status == "pass":
                if not trial.checks or trial.unresolved:
                    raise ValueError(f"trial {trial.key}: a pass needs checks and nothing unresolved")
                witness = next((a for a in trial.attempts if a.id == trial.witness), None)
                if witness is None or witness.status != "pass":
                    raise ValueError(f"trial {trial.key}: a pass needs a passing witness attempt")
                if any(c.status != "pass" for c in (*trial.checks, *witness.checks)):
                    raise ValueError(f"trial {trial.key}: a pass cannot carry a check that did not pass")
            for check in (*trial.checks, *(c for a in trial.attempts for c in a.checks)):
                dangling = set(check.ids) - nodes[trial.design]
                if dangling:
                    raise ValueError(f"check {check.id}: unknown ids {sorted(dangling)}")
            for attempt in trial.attempts:
                for frame in attempt.frames:
                    if set(frame.transforms) - nodes[trial.design]:
                        raise ValueError(f"attempt {attempt.id}: unknown moving node")
        for comparison in self.comparisons:
            if not {comparison.baseline, comparison.candidate} <= designs:
                raise ValueError("comparison names an unknown design")
        return self
