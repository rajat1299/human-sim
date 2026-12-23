from graphlib import TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, model_validator

Name = Annotated[str, Field(pattern=r"\S")]
Vec3 = tuple[float, float, float]
Names = tuple[Name, ...]


def unique(values):
    values = tuple(values)
    if len(set(values)) != len(values):
        raise ValueError("duplicate identifier")
    return set(values)


def graph(edges):
    if any(dep not in edges for deps in edges.values() for dep in deps):
        raise ValueError("dangling dependency")
    TopologicalSorter(edges).prepare()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False,
                              frozen=True, serialize_by_alias=True)


class Population(Record):
    generator: Name
    identities: int = Field(gt=0)
    pair_across_designs: bool
    weighting: Name
    holdout_identities: int | None = Field(default=None, gt=0)
    holdout_seed: int = Field(ge=0)


class Policy(Record):
    id: Name
    strategies: Names = Field(min_length=1)
    device: Name | None = None
    transfer: bool = False


class Action(Record):
    id: Name
    op: Name
    target: Name
    after: Names = ()
    actor: Name = "actor"
    choice: Name | None = None
    recovers: Name | None = None
    deadline_s: PositiveFloat | None = None
    uses: Names = ()
    via: Name | None = None
    to: Name | None = None
    volume_m3: PositiveFloat | None = None


class Design(Record):
    id: Name
    edits_m: tuple[tuple[Name, float | Name], ...]


class Search(Record):
    variables: Names
    constraints: Names
    primary: Name
    secondary: Names
    max_group_loss: float = Field(default=0.0, ge=0, le=1)


class Experiment(Record):
    schema_id: Literal["human-sim.experiment.v1"] = Field(alias="schema")
    id: Name
    mode: Literal["synthetic_study", "measured_individual", "population_study"]
    units: Literal["si"]
    seed: int = Field(ge=0)
    scene: Name
    roundtrip: Name
    bindings: Names = Field(min_length=1)
    additional_bindings: Names = ()
    population: Population
    policies: tuple[Policy, ...] = Field(min_length=1)
    diagnostics: Names
    initial: Names
    actions: tuple[Action, ...] = Field(min_length=1)
    goals: Names = Field(min_length=1)
    invariants: Names
    designs: tuple[Design, ...] = Field(min_length=1)
    edit_semantics: Literal["delta_from_base"]
    search: Search
    requires_registry: Names
    if_missing: Literal["report_unresolved"]
    outputs: Names

    @model_validator(mode="after")
    def references(self):
        bindings = unique(self.bindings + self.additional_bindings)
        for group in (self.policies, self.actions, self.designs):
            unique(item.id for item in group)
        for policy in self.policies:
            unique(policy.strategies)
        for design in self.designs:
            unique(key for key, _ in design.edits_m)
        actors = {a.actor for a in self.actions}
        choices = {}
        for action in self.actions:
            if action.choice:
                choices.setdefault(action.choice, []).append(action.id)
            unique(action.uses)
            unique(action.after)
            destination = action.to if action.op != "handoff" else None
            if action.op == "handoff" and action.to not in actors:
                raise ValueError("unknown handoff recipient")
            for ref in (action.target, action.via, destination):
                if ref is not None and ref not in bindings:
                    raise ValueError(f"unbound object {ref}")
        edges = {a.id: a.after for a in self.actions}
        if choices.keys() & edges.keys():
            raise ValueError("choice collides with action")
        graph({**edges, **choices})
        return self


class Body(Record):
    id: Name
    right_shoulder: Vec3
    eye_midpoint: Vec3
    upper_arm: PositiveFloat
    forearm: PositiveFloat
    capsule_radius: PositiveFloat


class FixturePolicy(Record):
    id: Name
    wrist_tolerance: NonNegativeFloat
    elbow_flexion_deg: tuple[float, float]
    min_clearance: NonNegativeFloat
    stance: Literal["fixed"]


class Box(Record):
    id: Name
    min: Vec3
    max: Vec3

    @model_validator(mode="after")
    def ordered(self):
        if any(a >= b for a, b in zip(self.min, self.max)):
            raise ValueError("empty or inverted box")
        return self


class Variant(Record):
    id: Name
    dy: float
    target_dz: float
    extra_boxes: tuple[Box, ...] = ()


class Fixture(Record):
    schema_id: Literal["human-sim.fixture.v1"] = Field(alias="schema")
    units: Literal["mm"]
    frame: Literal["x_right_y_up_z_toward_user"]
    source: Literal["analytic_fixture"]
    body: Body
    policy: FixturePolicy
    fixed_boxes: tuple[Box, ...]
    shelf: Box
    wrist: Vec3
    mark: Vec3
    variants: tuple[Variant, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def geometry(self):
        low, high = self.policy.elbow_flexion_deg
        if not 0 <= low <= high <= 180:
            raise ValueError("invalid flexion limits")
        unique(v.id for v in self.variants)
        for variant in self.variants:
            unique(b.id for b in (*self.fixed_boxes, self.shelf, *variant.extra_boxes))
        return self
