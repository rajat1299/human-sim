from math import isclose, hypot
from typing import Literal

from pydantic import Field, NonNegativeFloat, PositiveFloat, model_validator

from .inputs import Name, Names, Record, Vec3, graph, unique

Status = Literal["pass", "fail", "unknown", "error"]
Bounds = tuple[float, float]
Parameters = dict[Name, str | float | bool]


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


class Joint(Record):
    schema_id: Literal["human-sim.joint.v1"] = Field(alias="schema")
    id: Name
    parent: Name
    child: Name
    pivot: Vec3
    axis: Vec3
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

    @model_validator(mode="after")
    def links(self):
        ids = unique(n.id for n in self.nodes)
        unique(j.id for j in self.joints)
        graph({n.id: (() if n.parent is None else (n.parent,)) for n in self.nodes})
        for n in self.nodes:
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


class Task(Record):
    schema_id: Literal["human-sim.task.v1"] = Field(alias="schema")
    id: Name
    actors: Names = Field(min_length=1)
    initial: Names
    goals: Names = Field(min_length=1)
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
        unique(self.actors)
        graph(self.predecessors)
        for choices in self.alternatives:
            if not unique(choices) <= self.predecessors.keys():
                raise ValueError("unknown alternative")
        return self


class Trial(Record):
    schema_id: Literal["human-sim.trial.v1"] = Field(alias="schema")
    trial_key: Name
    scene: Name
    task: Name
    humans: Names = Field(min_length=1)
    policy: Name
    uncertainty_draw: dict[Name, float]
    seeds: dict[Name, int]
    solver_config: Parameters
    validation_scope: Name
    asset_hashes: dict[Name, Name]

    @model_validator(mode="after")
    def participants(self):
        unique(self.humans)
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
    gaze: dict[Name, Vec3] = Field(default_factory=dict)
    predicates: Names = ()
    controls: dict[Name, list[float]] = Field(default_factory=dict)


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


class Outcome(Record):
    schema_id: Literal["human-sim.outcome.v1"] = Field(alias="schema")
    trial_key: Name
    status: Status
    attempts: Names
    witness: Name | None
    certificate: Name | None
    reasons: Names
    checks: tuple[Check, ...]
    elapsed_s: NonNegativeFloat | None
    resources: dict[Name, NonNegativeFloat]
    validation: Name | None

    @model_validator(mode="after")
    def evidence(self):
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
        return self


class Patch(Record):
    schema_id: Literal["human-sim.patch.v1"] = Field(alias="schema")
    base_digest: Name
    edits: Parameters
    impacted_ids: Names
    constraints: Names
    paired_outcomes: tuple[tuple[Name, Name], ...]
    evidence: Names
    reverse_edits: Parameters
    reimport_digest: Name | None

    @model_validator(mode="after")
    def reversible(self):
        unique(self.impacted_ids)
        if self.edits.keys() != self.reverse_edits.keys():
            raise ValueError("reverse edits must cover changed parameters")
        return self


class Event(Record):
    schema_id: Literal["human-sim.event.v1"] = Field(alias="schema")
    run_id: Name
    offset: int = Field(ge=0)
    kind: Name
    payload: Parameters
