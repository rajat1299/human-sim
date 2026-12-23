"""Records for measured trials. Local to measurement: Codex owns the shared contracts."""
from typing import Annotated, Literal

from pydantic import Field, NonNegativeFloat, PositiveFloat, PositiveInt, model_validator

from contracts.inputs import Name, Names, Record, Vec3, unique
from contracts.records import Trajectory

Split = Literal["train", "tune", "locked"]
Verdict = Literal["pass", "fail", "unknown", "error"]
ModelName = Literal["height_only", "linked_arm", "gnm_geometry", "full_dynamics"]
MODELS = ("height_only", "linked_arm", "gnm_geometry", "full_dynamics")
# Every metric is "lower is better", so one budget rule covers all of them.
METRICS = ("false_feasible_rate", "false_infeasible_rate", "abstention_rate",
           "endpoint_error_m", "trajectory_error_m", "force_residual_n",
           "strategy_log_loss", "brier_score", "design_ranking_discordance")
Metric = Literal["false_feasible_rate", "false_infeasible_rate", "abstention_rate",
                 "endpoint_error_m", "trajectory_error_m", "force_residual_n",
                 "strategy_log_loss", "brier_score", "design_ranking_discordance"]
# Pseudonyms only, so a name or email cannot be used as an identifier by accident.
PARTICIPANT = r"^p[0-9]{3,}$"
# Used in output file names, so no separators or dots.
SAFE_ID = r"^[A-Za-z0-9_-]+$"
Label = Annotated[str, Field(pattern=SAFE_ID)]  # never free text: these reach reports


class Instrument(Record):
    id: Name
    kind: Literal["motion_capture", "camera", "force_plate", "load_cell", "object_tracker"]
    model: Name
    calibration_ref: Name


class Budget(Record):
    metric: Metric
    max_value: NonNegativeFloat
    min_participants: PositiveInt


class Domain(Record):
    tasks: Names = Field(min_length=1)
    layouts: Names = Field(min_length=1)
    policies: Names = Field(min_length=1)
    stature_m: tuple[PositiveFloat, PositiveFloat]


class Registration(Record):
    """Everything that must be fixed before any model is fitted."""
    schema_id: Literal["human-sim.measurement.registration.v1"] = Field(alias="schema")
    id: Name
    evidence_source: Literal["measured", "synthetic_fixture"]
    ethics_review_ref: Name
    target_population: Name
    tasks: Names = Field(min_length=1)
    stopping_rules: Names = Field(min_length=1)
    instruments: tuple[Instrument, ...] = Field(min_length=1)
    reference_measurements: Names = Field(min_length=1)
    sample_size_basis: Name
    group_levels: dict[Label, tuple[Label, ...]]  # prespecified groups and their only values
    error_budgets: tuple[Budget, ...] = Field(min_length=1)
    validated_domain: Domain
    participant_splits: dict[str, Split]
    layout_splits: dict[str, Split]

    @model_validator(mode="after")
    def consistent(self):
        unique(i.id for i in self.instruments)
        unique(b.metric for b in self.error_budgets)
        low, high = self.validated_domain.stature_m
        if low >= high:
            raise ValueError("empty stature range")
        return self


class Stream(Record):
    instrument: Name
    sha256: Name
    t: tuple[float, ...] = ()
    columns: dict[str, tuple[float, ...]] = {}


class MeasuredTrial(Record):
    registration_sha256: Name  # both stamped by the importer
    evidence_source: Literal["measured", "synthetic_fixture"]
    trial_id: str = Field(pattern=SAFE_ID)
    participant_id: str = Field(pattern=PARTICIPANT)
    layout_id: Name
    design_id: Name
    task_id: Name
    policy_id: Name
    groups: dict[str, str]
    stature_m: PositiveFloat
    outcome: Literal["completed", "failed", "abandoned", "refused"]
    strategy: Name | None = None
    stance: Name | None = None
    duration_s: NonNegativeFloat | None = None
    reported_effort: float | None = None
    endpoint_m: Vec3 | None = None
    streams: tuple[Stream, ...] = ()

    @model_validator(mode="after")
    def refusal_has_no_strategy(self):
        refused = self.outcome == "refused"
        if refused != (self.strategy is None) or refused != (self.stance is None):
            raise ValueError("strategy and stance are recorded for every attempt, omitted for a refusal")
        unique(s.instrument for s in self.streams)
        return self


class Series(Record):
    """Timestamped xyz samples on the observed trial's synchronized clock."""
    t: tuple[float, ...] = Field(min_length=2)
    xyz: tuple[Vec3, ...]

    @classmethod
    def from_right_wrist(cls, trajectory: Trajectory, actor: str) -> "Series":
        """Use all world-space samples on the original clock, without filling gaps."""
        key = f"{actor}/right_wrist"
        if any(key not in sample.landmarks for sample in trajectory.samples):
            raise ValueError(f"incomplete wrist trajectory for {actor}")
        return cls(t=tuple(s.t for s in trajectory.samples),
                   xyz=tuple(s.landmarks[key] for s in trajectory.samples))

    @model_validator(mode="after")
    def aligned(self):
        if len(self.t) != len(self.xyz) or any(a >= b for a, b in zip(self.t, self.t[1:])):
            raise ValueError("series needs matching, strictly increasing timestamps")
        return self


class Prediction(Record):
    model: ModelName
    model_digest: Name
    trial_id: str = Field(pattern=SAFE_ID)
    verdict: Verdict
    p_completion: float | None = Field(default=None, ge=0, le=1)
    strategy_probs: dict[str, float] | None = None  # includes "refuse"
    endpoint_m: Vec3 | None = None
    wrist_m: Series | None = None
    force_n: Series | None = None

    @model_validator(mode="after")
    def probabilities(self):
        probs = self.strategy_probs
        if probs is not None and (any(not 0 <= p <= 1 for p in probs.values())
                                  or abs(sum(probs.values()) - 1) > 1e-6):
            raise ValueError("strategy probabilities must be in [0, 1] and sum to 1")
        return self
