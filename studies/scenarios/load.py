"""Load an experiment or multi-actor task, resolve its registry references, validate it
and compile its task graph.

Contradictory input raises. Missing data does not: it is listed and the scenario is
reported unresolved (if_missing: report_unresolved).

    python -m studies.scenarios.load docs/human-sim/experiment.json
"""

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from contracts import Experiment
from contracts.inputs import Record
from tasks import CompiledTask, SceneInventory, TaskError, TaskSpec, compile_task, to_record
from tasks.ops import INVARIANTS

HERE = Path(__file__).parent
REGISTRY = HERE / "registry.json"
# needed to run any task, whether or not an Experiment lists them in requires_registry
TASK_REQUIRES = ("scene", "capabilities", "contact_materials", "task_tolerances",
                 "initial_poses", "solver_budgets", "validation_domains")
AVAILABLE = {"resolved", "provisional"}  # a fixture has no geometry, so it is not
# names the optimiser is expected to implement; a typo here must not pass silently
CONSTRAINTS = {"valid_assembly", "preserve_storage", "fixed_structure", "within_budget"}
OBJECTIVES = {"verified_task_mass", "effort", "time", "cost", "worst_group_loss"}


class ScenarioError(ValueError):
    pass


class Entry(Record):
    status: Literal["resolved", "provisional", "fixture", "missing"]
    note: str | None = None
    scene: str | None = None  # inventory file, relative to the registry
    data: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Registry(Record):
    schema_id: Literal["human-sim.registry.v1"] = Field(alias="schema")
    needs: dict[str, str]
    entries: dict[str, Entry]
    scenarios: dict[str, dict[str, str]]


@dataclass(frozen=True)
class Scenario:
    spec: Experiment | TaskSpec
    scene: SceneInventory | None
    task: CompiledTask | None  # None when the scene itself is missing
    requirements: dict  # key -> {"status", "ref", "note"}
    tolerances: dict  # name_unit -> value, from the registry

    def task_record(self):
        """The shared contracts.Task. Tolerances and a missing deadline are provisional."""
        if self.task is None or "task_timeout_s" not in self.tolerances:
            raise ScenarioError(f"{self.spec.id}: needs a compiled task and task tolerances")
        values = dict(self.tolerances)
        timeout = values.pop("task_timeout_s")
        search = getattr(self.spec, "search", None)
        try:
            return to_record(self.task, tolerances=values, timeout_s=timeout,
                             scoring=search.primary if search else "all_goals")
        except ValueError as error:  # TaskError, or contracts rejecting a value
            raise ScenarioError(f"{self.spec.id}: {error}") from None

    @property
    def status(self):
        found = {r["status"] for r in self.requirements.values()}
        if self.task is None or "missing" in found:
            return "unresolved"
        return "provisional" if found - {"resolved"} else "resolved"

    def report(self):
        absent = {k for k, r in self.requirements.items() if r["status"] not in AVAILABLE}
        return {
            "id": self.spec.id,
            "status": self.status,
            "task_digest": self.task.digest() if self.task else None,
            "witness_order": list(self.task.witness_order) if self.task else None,
            "dead_end_order": list(self.task.dead_end_order) if self.task else None,
            "requirements": self.requirements,
            "unevaluable_invariants": {
                name: sorted(absent & set(INVARIANTS[name]))
                for name in (self.task.invariants if self.task else ())
                if absent & set(INVARIANTS[name])},
        }


def load(path, registry=REGISTRY) -> Scenario:
    registry = Path(registry)
    book = Registry.model_validate_json(registry.read_text())
    text = Path(path).read_text()
    try:
        schema = json.loads(text)["schema"]
        kind = {"human-sim.experiment.v1": Experiment, "human-sim.task-spec.v1": TaskSpec}[schema]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ScenarioError(f"{path}: not a JSON object with a supported schema") from None
    spec = kind.model_validate_json(text)

    mapping = book.scenarios.get(spec.id, {})
    experiment = spec if kind is Experiment else None
    scene_ref = experiment.scene if experiment else mapping.get("scene")
    devices = [p.device for p in experiment.policies if p.device] if experiment else []

    def entry(ref):
        return book.entries.get(ref) or Entry(status="missing")

    def requirement(key, ref):
        found = entry(ref)
        status = found.status
        if key == "scene" and not found.scene:
            status = "missing"
        note = found.note if status != "missing" else book.needs.get(key)
        return {"status": status, "ref": ref, "note": note}

    refs = {**mapping, "scene": scene_ref}
    if devices:  # ponytail: one row for all devices, showing the least available one
        rank = ["missing", "fixture", "provisional", "resolved"]
        refs["device"] = min(devices, key=lambda d: rank.index(entry(d).status))
    keys = [*TASK_REQUIRES, *(experiment.requires_registry if experiment else ())]
    keys += ["edit_bounds", "cost_model"] * bool(experiment) + ["device"] * bool(devices)
    keys += [need for name in spec.invariants for need in INVARIANTS.get(name, ())]
    requirements = {key: requirement(key, refs.get(key)) for key in dict.fromkeys(keys)}

    scene = task = None
    if file := entry(scene_ref).scene:
        scene = SceneInventory.model_validate_json((registry.parent / file).read_text())
        if experiment:
            bounds = _bounds(entry(mapping.get("edit_bounds")).data)
            _validate(experiment, scene, bounds)
            edited = [name for d in experiment.designs for name, _ in d.edits_m]
            unbounded = [v for v in dict.fromkeys((*experiment.search.variables, *edited))
                         if v not in bounds]
            if unbounded:
                requirements["edit_bounds"] = {
                    "status": "missing", "ref": mapping.get("edit_bounds"),
                    "note": f"no bounds for {unbounded}"}
        try:
            task = compile_task(spec, scene)
        except TaskError as error:
            raise ScenarioError(f"{spec.id}: {error}") from None
    tolerances = {}
    for name, item in entry(mapping.get("task_tolerances")).data.items():
        value = item.get("value")
        if type(value) not in (int, float) or not 0 <= value < math.inf:
            raise ScenarioError(f"tolerance {name} needs a non-negative number, not {value!r}")
        tolerances[name] = value
    return Scenario(spec, scene, task, requirements, tolerances)


def _bounds(data):
    """Entries that bound something. One that says nothing yet is left out, so reported."""
    found = {}
    for name, item in data.items():
        if "delta_m" in item:
            delta = item["delta_m"]
            if not (isinstance(delta, list) and len(delta) == 2
                    and all(type(v) in (int, float) and math.isfinite(v) for v in delta)
                    and delta[0] <= delta[1]):
                raise ScenarioError(f"bounds for {name}: delta_m must be [low, high], not {delta!r}")
        elif "choices" in item:
            if not (isinstance(item["choices"], list) and item["choices"]):
                raise ScenarioError(f"bounds for {name}: choices must be a non-empty list")
        else:
            continue
        found[name] = item
    return found


def _validate(experiment, scene, bounds):
    problems = []
    for name in (*experiment.bindings, *experiment.additional_bindings):
        if name not in scene.objects:
            problems.append(f"binding {name} is not in the scene")
    search = experiment.search
    for name in search.variables:
        if name not in scene.parameters:
            problems.append(f"search variable {name} is not a scene parameter")
    problems += [f"unknown search constraint {c}" for c in search.constraints if c not in CONSTRAINTS]
    problems += [f"unknown objective {o}" for o in (search.primary, *search.secondary)
                 if o not in OBJECTIVES]
    for design in experiment.designs:
        for name, delta in design.edits_m:
            if name not in scene.parameters:
                problems.append(f"design {design.id} edits unknown parameter {name}")
            elif name in bounds:
                low, high = bounds[name].get("delta_m", (None, None))
                if low is None or not low <= delta <= high:
                    problems.append(f"design {design.id}: {name} {delta:+} m is outside its bounds")
    if problems:
        raise ScenarioError(f"{experiment.id}: " + "; ".join(problems))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m studies.scenarios.load SCENARIO.json")
    print(json.dumps(load(sys.argv[1]).report(), indent=2))
