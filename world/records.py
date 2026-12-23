"""World compilation metadata and export reports."""
import hashlib
import json
from typing import Literal

from pydantic import Field, PositiveFloat, model_validator

from contracts import Patch, Scene, Shape
from contracts.inputs import Name, Names, Record, Vec3



def canonical_json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def digest_of(record):
    return sha256(canonical_json(record.model_dump(mode="json")))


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


def parameter_fields(specs):
    """Expand local parameter specifications into the shared node fields."""
    return {
        "parameter_units": {k: v.unit for k, v in specs.items()},
        "parameter_bounds": {k: v.bounds for k, v in specs.items() if v.bounds is not None},
        "parameter_increments": {k: v.increment for k, v in specs.items() if v.increment is not None},
        "parameter_choices": {k: v.choices for k, v in specs.items() if v.choices},
    }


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
        if self.assets != self.scene.assets:
            raise ValueError("compiled assets differ from the shared scene")
        if self.joint_kinds != {j.id: j.kind for j in self.scene.joints}:
            raise ValueError("joint kinds differ from the shared scene")
        by_node = {}
        for name, spec in self.parameter_specs.items():
            node, _, key = name.rpartition(".")
            if node not in nodes or key not in nodes[node].parameters:
                raise ValueError(f"spec for unknown parameter {name}")
            by_node.setdefault(node, {})[key] = spec
        for n in nodes.values():
            if n.sites != self.sites.get(n.id, {}):
                raise ValueError(f"sites differ on {n.id}")
            fields = parameter_fields(by_node.get(n.id, {}))
            if any(getattr(n, key) != value for key, value in fields.items()):
                raise ValueError(f"parameter specifications differ on {n.id}")
            if n.provenance not in self.evidence:
                raise ValueError(f"dangling provenance on {n.id}")
        if any(nodes[j.child].parent != j.parent for j in self.scene.joints):
            raise ValueError("joint child is not parented to the joint parent")
        if len({j.child for j in self.scene.joints}) != len(self.scene.joints):
            raise ValueError("a node has two joints")
        if not self.sites.keys() | self.meta.keys() <= nodes.keys():
            raise ValueError("site or metadata on unknown node")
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
    """Patch with detailed constraint findings and reimport comparisons."""
    patch: Patch
    constraints: tuple[Constraint, ...]
    unapplied: tuple[str, ...] = ()  # instructions for edits the copy does not contain
    old_bounds: dict[str, tuple[Vec3, Vec3]] = {}  # both old and new, for cache invalidation
    new_bounds: dict[str, tuple[Vec3, Vec3]] = {}
    comparison: tuple[str, ...] = ()  # reimport mismatches; empty when the copy matched
    rerun: Literal["matched", "mismatched", "not_run"] = "not_run"
    candidate_digest: Name | None = None
    status: Literal["accepted", "unverified", "rejected"]
