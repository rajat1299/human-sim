from math import isclose, hypot
from typing import Literal

from pydantic import Field, NonNegativeFloat, PositiveFloat, model_validator

from .geometry import Shape
from .provenance import Digest, Trial, evidence_digest
from .inputs import Action, Name, Names, Record, Vec3, graph, unique

Status = Literal["pass", "fail", "unknown", "error"]
Bounds = tuple[float, float]
Parameters = dict[Name, str | float | bool]

# A verdict on simulated bodies, kept apart from the verified pass: its scope, the words that
# go with it wherever it is shown, and what it never assesses.
SIMULATED_SCOPE = "simulated_retrieve_v1"
SIMULATED_LABEL = "simulated, not tested on real people"
NOT_ASSESSED = ("visibility", "balance_and_gait", "dynamics", "cost")


class Transform(Record):
    translation: Vec3
    rotation: tuple[float, float, float, float]

    @model_validator(mode="after")
    def rotation_valid(self):
        if not isclose(hypot(*self.rotation), 1, abs_tol=1e-8):
            raise ValueError("expected unit xyzw quaternion")
        return self


class Node(Record):
    id: Name
    parent: Name | None
    local: Transform
    render: Names
    collision: Names
    material: Name | None
    roles: Names
    provenance: Name
    uncertainty_m: NonNegativeFloat | None
    parameters: Parameters
    dependencies: Names
    sites: dict[Name, Vec3] = Field(default_factory=dict, description="Points in the node frame, in metres.")
    parameter_bounds: dict[Name, Bounds] = Field(default_factory=dict)
    parameter_units: dict[Name, Name] = Field(default_factory=dict)
    parameter_increments: dict[Name, PositiveFloat] = Field(default_factory=dict)
    parameter_choices: dict[Name, Names] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_parameters(self):
        for low, high in self.parameter_bounds.values():
            if low > high:
                raise ValueError("inverted parameter bounds")
        for choices in self.parameter_choices.values():
            if not unique(choices):
                raise ValueError("empty parameter choices")
        return self


class Joint(Record):
    schema_id: Literal["human-sim.joint.v1"] = Field(alias="schema")
    id: Name
    parent: Name
    child: Name
    kind: Literal["revolute", "prismatic"] = "revolute"
    pivot: Vec3 = Field(description="Joint pivot in the parent node frame, in metres.")
    axis: Vec3 = Field(description="Unit axis in the parent node frame.")
    limits: Bounds
    initial: float
    damping: NonNegativeFloat | None
    friction: NonNegativeFloat | None
    drive: Parameters | None
    latch: Parameters | None
    contact_sites: dict[Name, Vec3]

    @model_validator(mode="after")
    def valid(self):
        if self.parent == self.child or not isclose(hypot(*self.axis), 1, abs_tol=1e-8):
            raise ValueError("invalid joint links or axis")
        if not self.limits[0] <= self.initial <= self.limits[1]:
            raise ValueError("joint outside limits")
        return self


class Scene(Record):
    schema_id: Literal["human-sim.scene.v1"] = Field(alias="schema")
    units: Literal["si"]
    source_frame: Name
    scale: PositiveFloat
    origin_shift: Vec3
    inverse: Transform
    nodes: tuple[Node, ...] = Field(min_length=1)
    joints: tuple[Joint, ...]
    assets: dict[Name, Shape] = Field(default_factory=dict)

    @model_validator(mode="after")
    def links(self):
        ids = unique(n.id for n in self.nodes)
        unique(j.id for j in self.joints)
        graph({n.id: (() if n.parent is None else (n.parent,)) for n in self.nodes})
        for n in self.nodes:
            if not {*n.render, *n.collision} <= self.assets.keys():
                raise ValueError("unknown geometry asset")
            if not unique(n.dependencies) <= ids:
                raise ValueError("unknown node dependency")
        for j in self.joints:
            if not {j.parent, j.child} <= ids:
                raise ValueError("unknown joint endpoint")
        return self


class Human(Record):
    schema_id: Literal["human-sim.human.v1"] = Field(alias="schema")
    id: Name
    coefficients: tuple[float, ...]
    skeleton: Name
    surface: Name
    frames: dict[Name, Transform]
    landmarks: dict[Name, Vec3]
    masses: dict[Name, PositiveFloat] | None
    inertia: dict[Name, tuple[Vec3, Vec3, Vec3]] | None
    envelopes: dict[Name, Bounds] | None
    strength_curves: dict[Name, tuple[tuple[float, float], ...]] | None
    device: Name | None
    strategies: Names
    provenance: dict[Name, Name]


class CompiledStep(Action):
    preconditions: Names
    reaches: Names  # also needs the gates of these and of whatever they rest on
    absent: Names  # fact patterns that must not match
    add: Names
    delete: Names  # fact patterns removed before `add`
    # (link, object) pairs this step adds. A verifier must also allow what a hand already
    # holds, each object on its current support, and each actor on the floor.
    contacts: tuple[tuple[Name, Name], ...]
    observe: Names  # objects the actor must see
    controls: Names
    termination: Names
    failure_evidence: Names
    free_hands: int = Field(ge=0)


class Task(Record):
    schema_id: Literal["human-sim.task.v1"] = Field(alias="schema")
    id: Name
    actors: Names = Field(min_length=1)
    initial: Names
    goals: Names = Field(min_length=1)
    hands: dict[Name, int] = Field(default_factory=dict)
    steps: tuple[CompiledStep, ...] = ()
    invariants: Names = ()
    gates: tuple[tuple[Name, Name], ...] = ()
    tolerance_units: dict[Name, Name] = Field(default_factory=dict)
    predecessors: dict[Name, Names]
    alternatives: tuple[Names, ...]
    allowed_contacts: tuple[tuple[Name, Name], ...]
    loads: dict[Name, float]
    observations: Names
    tolerances: dict[Name, NonNegativeFloat]
    timeout_s: PositiveFloat
    scoring: Name

    @model_validator(mode="after")
    def links(self):
        actors = unique(self.actors)
        if self.tolerances.keys() != self.tolerance_units.keys():
            raise ValueError("each tolerance needs a unit")
        if self.hands or self.steps:
            if self.hands.keys() != actors or any(n < 1 for n in self.hands.values()):
                raise ValueError("each actor needs a positive hand count")
        if self.steps:
            ids = unique(step.id for step in self.steps)
            if ids != self.predecessors.keys():
                raise ValueError("steps must cover the predecessor graph")
            choices = {}
            recoveries = {step.id for step in self.steps if step.recovers}
            for step in self.steps:
                if step.actor not in actors or (step.op == "handoff" and step.to not in actors):
                    raise ValueError("unknown step actor")
                if step.recovers and (step.recovers not in ids - recoveries or step.after or step.choice):
                    raise ValueError("invalid recovery")
                if step.choice:
                    choices.setdefault(step.choice, []).append(step.id)
                if step.deadline_s and step.deadline_s > self.timeout_s:
                    raise ValueError("step exceeds task deadline")
            if choices.keys() & ids or tuple(map(tuple, choices.values())) != self.alternatives:
                raise ValueError("inconsistent step alternatives")
            for step in self.steps:
                deps = tuple(d for name in step.after for d in choices.get(name, (name,)))
                if set(deps) & recoveries or deps != self.predecessors[step.id]:
                    raise ValueError("inconsistent step predecessors")
        graph(self.predecessors)
        for choices in self.alternatives:
            if not unique(choices) <= self.predecessors.keys():
                raise ValueError("unknown alternative")
        return self


class Contact(Record):
    pair: tuple[Name, Name]
    point: Vec3
    normal: Vec3
    force: Vec3
    torque: Vec3

    @model_validator(mode="after")
    def valid(self):
        if not isclose(hypot(*self.normal), 1, abs_tol=1e-8):
            raise ValueError("expected unit contact normal")
        return self


class Sample(Record):
    t: NonNegativeFloat
    roots: dict[Name, Transform] = Field(min_length=1)
    joints: dict[Name, list[float]] = Field(default_factory=dict)
    velocities: dict[Name, list[float]] = Field(default_factory=dict)
    objects: dict[Name, Transform] = Field(default_factory=dict)
    devices: dict[Name, Transform] = Field(default_factory=dict)
    contacts: tuple[Contact, ...] = ()
    landmarks: dict[Name, Vec3] = Field(default_factory=dict,
        description="World positions in metres keyed by actor/landmark, e.g. actor/right_wrist.")
    gaze: dict[Name, Vec3] = Field(default_factory=dict)
    predicates: Names = ()
    controls: dict[Name, list[float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def landmark_actors(self):
        for key in self.landmarks:
            actor, _, landmark = key.rpartition("/")
            if actor not in self.roots or not landmark.strip():
                raise ValueError("expected a known actor/landmark")
        return self


class Trajectory(Record):
    schema_id: Literal["human-sim.trajectory.v1"] = Field(alias="schema")
    trial_key: Name
    samples: tuple[Sample, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered(self):
        for a, b in zip(self.samples, self.samples[1:]):
            if b.t <= a.t or a.roots.keys() != b.roots.keys():
                raise ValueError("non-increasing time or inconsistent actors")
        return self


class Check(Record):
    schema_id: Literal["human-sim.check.v1"] = Field(alias="schema")
    predicate: Name
    scope: Name
    interval: Bounds
    measured: float | None
    threshold: float | None
    units: Name
    margin: float | None
    involved_ids: Names
    evidence: Name | None
    status: Status
    reason: Name

    @model_validator(mode="after")
    def interval_valid(self):
        if not 0 <= self.interval[0] <= self.interval[1]:
            raise ValueError("invalid check interval")
        if self.status in ("pass", "fail") and not self.evidence:
            raise ValueError("missing evidence")
        return self


class Attempt(Record):
    id: Name
    strategy: Name
    status: Status
    reasons: Names
    trajectory: Trajectory | None
    checks: tuple[Check, ...]


def outcome_reference(trial_key, status, checks, attempts, evidence_sha256=None, *, effort=None,
                      task_time_s=None, reasons=(), elapsed_s=None, resources=None, validation=None):
    """The one digest an outcome's witness, certificate and checks may cite.

    It covers the trial, the producer's raw evidence (by digest) and every other field of the
    outcome, so in an outcome that cites it none of those can be taken from another trial's. An
    outcome that cites nothing is not checked. It does not show that the work was really done.
    """
    number = lambda x: None if x is None else float(x)
    return evidence_digest(trial_key, {
        "status": status, "evidence": evidence_sha256, "reasons": list(reasons),
        "effort": number(effort), "task_time_s": number(task_time_s), "elapsed_s": number(elapsed_s),
        "resources": {k: float(v) for k, v in (resources or {}).items()}, "validation": validation,
        "checks": [c.model_dump(mode="json", exclude={"evidence"}) for c in checks],
        "attempts": [a.model_dump(mode="json") for a in attempts]})


class Outcome(Record):
    schema_id: Literal["human-sim.outcome.v1"] = Field(alias="schema")
    trial_key: Digest
    trial: Trial
    effort: NonNegativeFloat | None = None
    task_time_s: NonNegativeFloat | None = None
    status: Status
    attempts: tuple[Attempt, ...]
    witness: Digest | None
    certificate: Digest | None
    evidence_sha256: Digest | None = None  # of the producer's raw evidence
    reasons: Names
    checks: tuple[Check, ...]
    elapsed_s: NonNegativeFloat | None
    resources: dict[Name, NonNegativeFloat]
    validation: Name | None

    @model_validator(mode="after")
    def evidence(self):
        if self.trial_key != self.trial.trial_key:
            raise ValueError("outcome trial key mismatch")
        unique(a.id for a in self.attempts)
        for attempt in self.attempts:
            if attempt.trajectory and attempt.trajectory.trial_key != self.trial_key:
                raise ValueError("attempt trajectory belongs to another trial")
        assets = self.trial.asset_hashes
        if self.status in ("pass", "fail") and None in (assets.scene, assets.task, *assets.humans.values()):
            raise ValueError("decisive outcome requires resolved scene, task and human assets")
        if self.certificate and self.status != "fail":
            raise ValueError("exclusion certificate requires failure")
        if self.witness and self.status != "pass":
            raise ValueError("verified witness requires pass")
        if self.status == "pass" and (not self.witness or not self.checks or
                                     any(c.status != "pass" for c in self.checks)):
            raise ValueError("pass requires witness and passing checks")
        if self.status == "fail" and not self.certificate:
            raise ValueError("exclusion requires certificate")
        if self.status in ("unknown", "error") and not self.reasons:
            raise ValueError("missing reason")
        cited = [x for x in (self.witness, self.certificate, *(c.evidence for c in self.checks)) if x]
        if cited and set(cited) != {outcome_reference(
                self.trial_key, self.status, self.checks, self.attempts, self.evidence_sha256,
                effort=self.effort, task_time_s=self.task_time_s, reasons=self.reasons,
                elapsed_s=self.elapsed_s, resources=self.resources, validation=self.validation)}:
            raise ValueError("cited evidence was not derived from this trial and outcome")
        return self


class Patch(Record):
    schema_id: Literal["human-sim.patch.v1"] = Field(alias="schema")
    edit_semantics: Literal["absolute"] = "absolute"
    base_digest: Name
    edits: Parameters
    impacted_ids: Names
    constraints: Names
    paired_outcomes: tuple[tuple[Name, Name], ...]
    evidence: Names
    reverse_edits: Parameters
    reimport_digest: Name | None
    unapplied: Names = ()
    candidate_digest: Digest | None = None
    constraint_statuses: dict[Name, Literal["pass", "fail", "unknown"]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def reversible(self):
        unique(self.impacted_ids)
        if self.constraint_statuses and self.constraint_statuses.keys() != set(self.constraints):
            raise ValueError("constraint statuses must match declared constraints")
        if self.edits.keys() != self.reverse_edits.keys():
            raise ValueError("reverse edits must cover changed parameters")
        return self


class Event(Record):
    schema_id: Literal["human-sim.event.v1"] = Field(alias="schema")
    run_id: Name
    offset: int = Field(ge=0)
    kind: Name
    payload: Parameters
