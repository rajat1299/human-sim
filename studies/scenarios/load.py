"""Load an experiment or multi-actor task, resolve its registry references, validate it
and compile its task graph.

Contradictory input raises. Missing data does not: it is listed and the scenario is
reported unresolved (if_missing: report_unresolved).

    python -m studies.scenarios.load docs/human-sim/experiment.json
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from contracts import Experiment
from tasks import CompiledTask, Scene, TaskError, TaskSpec, compile_task
from tasks.ops import INVARIANTS

HERE = Path(__file__).parent
REGISTRY = HERE / "registry.json"
# what a multi-actor TaskSpec needs; an Experiment lists its own in requires_registry
TASK_REQUIRES = ("scene", "capabilities", "contact_materials", "task_tolerances",
                 "initial_poses", "solver_budgets", "validation_domains")


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True)
class Scenario:
    spec: Experiment | TaskSpec
    scene: Scene | None
    task: CompiledTask | None  # None when the scene itself is missing
    requirements: dict  # key -> {"status", "ref", "note"}

    @property
    def status(self):
        found = {r["status"] for r in self.requirements.values()}
        if "missing" in found:
            return "unresolved"
        return "provisional" if found - {"resolved"} else "resolved"

    def report(self):
        missing = {k for k, r in self.requirements.items() if r["status"] == "missing"}
        return {
            "id": self.spec.id,
            "status": self.status,
            "task_digest": self.task.digest() if self.task else None,
            "witness_order": list(self.task.witness_order) if self.task else None,
            "requirements": self.requirements,
            "unevaluable_invariants": {
                name: sorted(missing & set(INVARIANTS[name]))
                for name in (self.task.invariants if self.task else ())
                if missing & set(INVARIANTS[name])},
        }


def load(path, registry=REGISTRY) -> Scenario:
    registry = Path(registry)
    book = json.loads(registry.read_text())
    if book.get("schema") != "human-sim.registry.v1":
        raise ScenarioError("unsupported registry schema")
    text = Path(path).read_text()
    kind = {"human-sim.experiment.v1": Experiment, "human-sim.task.v1": TaskSpec}.get(
        json.loads(text).get("schema"))
    if kind is None:
        raise ScenarioError("unsupported scenario schema")
    spec = kind.model_validate_json(text)

    mapping = book["scenarios"].get(spec.id, {})
    experiment = spec if kind is Experiment else None
    keys = experiment.requires_registry if experiment else TASK_REQUIRES
    scene_ref = experiment.scene if experiment else mapping.get("scene")

    def entry(ref):
        return book["entries"].get(ref, {"status": "missing"})

    def requirement(key, ref):
        found = entry(ref)
        note = found.get("note") if found["status"] != "missing" else book["needs"].get(key)
        return {"status": found["status"], "ref": ref, "note": note}

    refs = {**mapping, "scene": scene_ref}
    if experiment:
        devices = [p.device for p in experiment.policies if p.device]
        if devices:  # ponytail: reports the first unresolved device; list them all if a study has several
            refs["device"] = next((d for d in devices if entry(d)["status"] == "missing"), devices[0])
    requirements = {key: requirement(key, refs.get(key)) for key in keys}
    requirements.setdefault("scene", requirement("scene", scene_ref))

    scene = task = None
    if file := entry(scene_ref).get("scene"):
        scene = Scene.model_validate_json((registry.parent / file).read_text())
        if experiment:
            bounds = entry(mapping.get("edit_bounds")).get("data", {})
            _validate(experiment, scene, bounds)
            unbounded = [v for v in experiment.search.variables if v not in bounds]
            if unbounded and "edit_bounds" in requirements:
                requirements["edit_bounds"] = {
                    "status": "missing", "ref": mapping.get("edit_bounds"),
                    "note": f"no bounds for {unbounded}"}
        try:
            task = compile_task(spec, scene)
        except TaskError as error:
            raise ScenarioError(f"{spec.id}: {error}") from None
    return Scenario(spec, scene, task, requirements)


def _validate(experiment, scene, bounds):
    problems = []
    for name in (*experiment.bindings, *experiment.additional_bindings):
        if name not in scene.objects:
            problems.append(f"binding {name} is not in the scene")
    for name in experiment.search.variables:
        if name not in scene.parameters:
            problems.append(f"search variable {name} is not a scene parameter")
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
