"""Canonical trial inputs and references to evidence produced for one trial."""
import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, PositiveFloat, model_validator

from .inputs import Name, Names, Record, unique

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def canonical_digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def evidence_digest(trial_key, evidence):
    return canonical_digest({"trial_key": trial_key, "evidence": evidence})


class AssetHashes(Record):
    scene: Digest | None
    task: Digest | None
    humans: dict[Name, Digest | None]


class TrialInputs(Record):
    schema_id: Literal["human-sim.trial.v1"] = Field("human-sim.trial.v1", alias="schema")
    input_digest: Digest
    scene: Name
    scene_revision: Digest | None
    base_scene_revision: Digest | None
    design: Name
    edits: dict[Name, float | str]
    task: Name
    humans: Names = Field(min_length=1)
    policy: Name
    cohort: Literal["search", "holdout", "fixture", "synthetic_motion"]
    draw: int = Field(ge=0)
    weight: PositiveFloat
    cluster: Name
    groups: Names
    nuisance: Literal["nominal", "stance", "friction", "load", "geometry"] | None
    uncertainty_draw: dict[Name, float]
    seeds: dict[Name, int]
    fidelity: Name
    solver_config: dict[Name, str | int | float | bool]
    validation_scope: Name
    asset_hashes: AssetHashes

    @model_validator(mode="after")
    def consistent_inputs(self):
        if unique(self.humans) != self.asset_hashes.humans.keys():
            raise ValueError("expected one asset entry per participant")
        unique(self.groups)
        if self.scene_revision != self.asset_hashes.scene:
            raise ValueError("scene hash does not match revision")
        if (self.scene_revision is None) != (self.base_scene_revision is None):
            raise ValueError("scene and base revisions must resolve together")
        if self.edits and self.base_scene_revision is None:
            raise ValueError("absolute edits require a resolved base")
        if self.nuisance not in (None, "nominal", "geometry") and not self.uncertainty_draw:
            raise ValueError("missing nuisance values")
        return self


class Trial(TrialInputs):
    trial_key: Digest

    @model_validator(mode="after")
    def authentic_key(self):
        if self.trial_key != canonical_digest(self.model_dump(mode="json", exclude={"trial_key"})):
            raise ValueError("trial key mismatch")
        return self


def make_trial(**fields) -> Trial:
    """Normalize wire values before computing the key, including integer-valued floats."""
    inputs = TrialInputs.model_validate_json(json.dumps(fields, allow_nan=False))
    data = inputs.model_dump(mode="json")
    return Trial.model_validate_json(json.dumps({**data, "trial_key": canonical_digest(data)}))
