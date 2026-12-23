"""World-side records around the shared contracts.

contracts.Scene names assets but does not carry them, so a CompiledScene pairs the
shared Scene with its geometry, local-frame targets, parameter limits and evidence.
The fields contracts lacks are listed as schema requests in
docs/progress/claude-world.md.
"""
import hashlib
import json
from typing import Literal

from pydantic import Field, NonNegativeFloat, PositiveFloat, model_validator

from contracts import Patch, Scene
from contracts.inputs import Name, Names, Record, Vec3

from .frames import IDENTITY, Matrix, check_rigid, mat


def canonical_json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def digest_of(record):
    return sha256(canonical_json(record.model_dump(mode="json")))


class Shape(Record):
    """One solid or surface. Collision, visuals and the spatial index all derive from it."""
    kind: Literal["box", "cylinder", "mesh"]
    transform: Matrix = IDENTITY  # in the owning node's frame
    size: tuple[PositiveFloat, PositiveFloat, PositiveFloat] | None = None
    radius: PositiveFloat | None = None
    height: PositiveFloat | None = None  # cylinder axis is local y
    vertices: tuple[Vec3, ...] = ()
    triangles: tuple[tuple[int, int, int], ...] = ()
    error: NonNegativeFloat = 0.0  # bound on distance between this proxy and the real surface

    @model_validator(mode="after")
    def complete(self):
        check_rigid(mat(self.transform))
        if self.kind == "box" and self.size is None:
            raise ValueError("box needs size")
        if self.kind == "cylinder" and (self.radius is None or self.height is None):
            raise ValueError("cylinder needs radius and height")
        if self.kind == "mesh":
            if not self.triangles:
                raise ValueError("mesh needs triangles")
            if any(not 0 <= i < len(self.vertices) for tri in self.triangles for i in tri):
                raise ValueError("triangle index out of range")
        return self


class Provenance(Record):
    source: Literal["parametric_default", "analytic_fixture", "authored_fixture", "ifc", "gltf",
                    "mesh", "override", "inferred"]
    confidence: float = Field(ge=0, le=1)
    evidence: str


class ParamSpec(Record):
    unit: str
    bounds: tuple[float, float] | None = None
    increment: PositiveFloat | None = None
    choices: Names = ()


class Unresolved(Record):
    """A missing fact. Checks that depend on it must report unknown."""
    node: Name
    fact: Name
    reason: str
    choices: Names = ()  # bounded scenario set; empty means unbounded


class CompiledScene(Record):
    schema_id: Literal["human-sim.world.compiled.draft-1"] = Field(
        "human-sim.world.compiled.draft-1", alias="schema")
    name: Name
    scene: Scene
    assets: dict[Name, Shape]
    joint_kinds: dict[Name, Literal["revolute", "prismatic"]] = {}
    sites: dict[Name, dict[Name, Vec3]] = {}  # node -> target name -> point in node frame
    parameter_specs: dict[Name, ParamSpec] = {}  # "node.parameter"
    evidence: dict[Name, Provenance]  # keyed by Node.provenance
    unresolved: tuple[Unresolved, ...] = ()
    expected_elements: Names = ()  # importer reconciliation
    missing_elements: Names = ()
    source_sha256: Name
    georeference: dict[str, str] = {}
    meta: dict[Name, dict[str, str]] = {}  # node -> source ids, class, type, property sets

    @model_validator(mode="after")
    def links(self):
        nodes = {n.id: n for n in self.scene.nodes}
        for n in nodes.values():
            if not {*n.render, *n.collision} <= self.assets.keys():
                raise ValueError(f"dangling asset on {n.id}")
            if n.provenance not in self.evidence:
                raise ValueError(f"dangling provenance on {n.id}")
        if self.joint_kinds.keys() != {j.id for j in self.scene.joints}:
            raise ValueError("every joint needs exactly one kind")
        if any(nodes[j.child].parent != j.parent for j in self.scene.joints):
            raise ValueError("joint child is not parented to the joint parent")
        if len({j.child for j in self.scene.joints}) != len(self.scene.joints):
            raise ValueError("a node has two joints")
        if not self.sites.keys() | self.meta.keys() <= nodes.keys():
            raise ValueError("site or metadata on unknown node")
        for name in self.parameter_specs:
            node, _, key = name.rpartition(".")
            if node not in nodes or key not in nodes[node].parameters:
                raise ValueError(f"spec for unknown parameter {name}")
        return self

    def node(self, node_id):
        for n in self.scene.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def joint(self, joint_id):
        for j in self.scene.joints:
            if j.id == joint_id:
                return j
        raise KeyError(joint_id)

    def parameter(self, name):
        node, _, key = name.rpartition(".")
        return self.node(node).parameters[key]

    @property
    def digest(self):
        return digest_of(self)


class Constraint(Record):
    name: Name
    status: Literal["pass", "fail", "unknown"]
    detail: str


class PatchReport(Record):
    """The shared Patch plus what it has no field for yet."""
    patch: Patch
    constraints: tuple[Constraint, ...]
    unapplied: tuple[str, ...] = ()  # instructions for edits the copy does not contain
    old_bounds: dict[str, tuple[Vec3, Vec3]] = {}  # both old and new, for cache invalidation
    new_bounds: dict[str, tuple[Vec3, Vec3]] = {}
    comparison: tuple[str, ...] = ()  # reimport mismatches; empty when the copy matched
    rerun: Literal["matched", "mismatched", "not_run"] = "not_run"
    candidate_digest: Name | None = None
    status: Literal["accepted", "unverified", "rejected"]
