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

import world
from contracts import Experiment
from contracts.inputs import Record
from tasks import CompiledTask, TaskError, TaskSpec, compile_task, inventory, to_record
from tasks.ops import INVARIANTS
from world.patch import _changed_nodes

REGISTRY = Path(__file__).parent / "registry.json"
# needed to run any task, whether or not an Experiment lists them in requires_registry
TASK_REQUIRES = ("scene", "capabilities", "contact_materials", "task_tolerances",
                 "initial_poses", "solver_budgets", "validation_domains")
# a fixture is a stand-in and a partial entry lacks values the need requires: neither is
AVAILABLE = {"resolved", "provisional"}
# measured facts an invariant needs from the scene, as world/ names them when unresolved
SCENE_FACTS = {
    "allowed_contacts_only": ("geometry",),
    "support_valid": ("geometry",),
    "no_interpersonal_contact": ("geometry",),
    "spill_screen_passed": ("flow_m3_s",),
    "no_drops": ("mass_kg", "friction"),
    "within_capacity": ("mass_kg",),
}
# assembly checks an invariant rests on: undecided means it cannot be judged either
SCENE_CHECKS = {
    "allowed_contacts_only": ("intersecting_solids",),
    "support_valid": ("intersecting_solids", "supported"),
    "no_interpersonal_contact": ("intersecting_solids",),
}
LIFTS = ("grasp_and_remove", "transport", "place", "handoff")
QUOTAS = ("preserve_storage", "clear_opening")  # world.kitchen_constraints
# names the optimiser is expected to implement; a typo here must not pass silently
CONSTRAINTS = {"valid_assembly", "preserve_storage", "clear_opening", "fixed_structure",
               "within_budget"}
OBJECTIVES = {"verified_task_mass", "effort", "time", "cost", "worst_group_loss"}


class ScenarioError(ValueError):
    pass


class Entry(Record):
    status: Literal["resolved", "provisional", "partial", "fixture", "missing"]
    note: str | None = None
    world: str | None = None  # reference world.compile_scene understands
    overrides: dict[str, float] = Field(default_factory=dict)  # scene parameters
    data: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Registry(Record):
    schema_id: Literal["human-sim.registry.v1"] = Field(alias="schema")
    needs: dict[str, str]
    entries: dict[str, Entry]
    scenarios: dict[str, dict[str, str]]


@dataclass(frozen=True)
class Scenario:
    spec: Experiment | TaskSpec
    scene: world.CompiledScene | None
    task: CompiledTask | None  # None when the scene itself is missing
    requirements: dict  # key -> {"status", "ref", "note"}
    tolerances: dict
    tolerance_units: dict[str, str]
    designs: dict[str, world.CompiledScene]
    unchecked_assembly: dict  # design id, or "(scene)" -> checks world/ could not decide
    assembly_warnings: dict  # same keys -> assumed limits missed that no listed constraint needs

    def task_record(self):
        """The shared contracts.Task. Tolerances and a missing deadline are provisional."""
        if self.task is None or "task_timeout_s" not in self.tolerances:
            raise ScenarioError(f"{self.spec.id}: needs a compiled task and task tolerances")
        values = dict(self.tolerances)
        timeout = values.pop("task_timeout_s")
        search = getattr(self.spec, "search", None)
        try:
            return to_record(self.task, tolerances=values, timeout_s=timeout,
                             tolerance_units=self.tolerance_units,
                             scoring=search.primary if search else "all_goals")
        except ValueError as error:  # TaskError, or contracts rejecting a value
            raise ScenarioError(f"{self.spec.id}: {error}") from None

    @property
    def blocked(self):
        """invariant -> why it cannot be evaluated yet."""
        if self.task is None:
            return {}
        absent = {k for k, r in self.requirements.items() if r["status"] not in AVAILABLE}
        moved = {s.target for s in self.task.steps if s.op in ("open", "close")}
        nodes = {n.id: n for n in self.scene.scene.nodes}
        # an importer need not list what it lacks, so also ask what the task will touch
        touched = [s.target for s in self.task.steps if s.op in LIFTS]
        poured = [s.via for s in self.task.steps if s.op == "fill_and_stop"]
        lacking = [(thing, fact)
                   for things, facts in ((touched, ("mass_kg", "friction")), (poured, ("flow_m3_s",)))
                   for thing in things for fact in facts if fact not in nodes[thing].parameters]
        unjointed = moved - {j.child for j in self.scene.scene.joints}
        unsure = {check for found in self.unchecked_assembly.values() for check in found}
        # a jointed door's swing check is named after the joint
        swings = moved | {j.id for j in self.scene.scene.joints if j.child in moved}
        # anything but a bare frame can be touched, whether or not a step names it
        shapeless = [n.id for n in self.scene.scene.nodes
                     if not n.collision and "frame" not in n.roles]
        found = {}
        for name in self.task.invariants:
            facts = SCENE_FACTS.get(name, ())
            why = sorted(absent & set(INVARIANTS[name]))
            why += [f"scene:{u.node}.{u.fact}" for u in self.scene.unresolved
                    if u.fact in facts
                    # a door or guard the task moves needs its hinge to judge the effort
                    or (name == "within_capacity" and u.node in moved
                        # "<joint>.<fact>" from world/ scenes, "hinge_*" from imported ones
                        and ("." in u.fact or u.fact.startswith("hinge_")))]
            why += [f"scene:{thing}.{fact}" for thing, fact in lacking if fact in facts]
            if name == "within_capacity":
                why += [f"scene:{thing}.joint" for thing in sorted(unjointed)]
            if "geometry" in facts:
                why += [f"scene:{element}.geometry" for element in self.scene.missing_elements]
            why += [f"check:{c}" for c in SCENE_CHECKS.get(name, ()) if c in unsure]
            if name == "allowed_contacts_only":
                why += [f"check:{c}" for c in sorted(unsure)
                        if c == "hinges_attached" or c.partition(":")[0] == "sweep" and c[6:] in swings]
            if "geometry" in facts:
                why += [f"scene:{thing}.geometry" for thing in shapeless]
            if why:
                found[name] = list(dict.fromkeys(why))
        return found

    @property
    def status(self):
        found = {r["status"] for r in self.requirements.values()}
        if self.task is None or found - AVAILABLE or self.blocked:
            return "unresolved"
        return "provisional" if "provisional" in found else "resolved"

    def report(self):
        task, scene = self.task, self.scene
        return {
            "id": self.spec.id,
            "status": self.status,
            "task_digest": task.digest() if task else None,
            "witness_order": list(task.witness_order) if task else None,
            "dead_end_order": list(task.dead_end_order) if task else None,
            "scene_digest": scene.digest if scene else None,
            "unresolved_scene_facts": [f"{u.node}.{u.fact}" for u in scene.unresolved]
            if scene else None,
            "unchecked_assembly": self.unchecked_assembly if scene else None,
            "assembly_warnings": self.assembly_warnings if scene else None,
            "requirements": self.requirements,
            "unevaluable_invariants": self.blocked if task else None,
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

    return resolve(spec, book)


def resolve(spec: Experiment | TaskSpec, book: Registry | None = None) -> Scenario:
    if book is None:
        book = Registry.model_validate_json(REGISTRY.read_text())
    mapping = book.scenarios.get(spec.id, {})
    experiment = spec if isinstance(spec, Experiment) else None
    scene_ref = experiment.scene if experiment else mapping.get("scene")
    devices = [p.device for p in experiment.policies if p.device] if experiment else []

    def entry(ref):
        return book.entries.get(ref) or Entry(status="missing")

    def requirement(key, ref):
        found = entry(ref)
        status = found.status
        if key == "scene" and not found.world:
            status = "missing"
        note = found.note if status != "missing" else book.needs.get(key)
        return {"status": status, "ref": ref, "note": note}

    refs = {**mapping, "scene": scene_ref}
    if devices:  # ponytail: one row for all devices, showing the least available one
        rank = ["missing", "partial", "fixture", "provisional", "resolved"]
        refs["device"] = min(devices, key=lambda d: rank.index(entry(d).status))
    keys = [*TASK_REQUIRES, *(experiment.requires_registry if experiment else ())]
    keys += ["edit_bounds", "cost_model"] * bool(experiment) + ["device"] * bool(devices)
    keys += [need for name in spec.invariants for need in INVARIANTS.get(name, ())]
    requirements = {key: requirement(key, refs.get(key)) for key in dict.fromkeys(keys)}

    scene = task = None
    designs, unchecked, warnings = {}, {}, {}
    if source := entry(scene_ref).world:
        overrides = entry(scene_ref).overrides
        try:
            scene = world.compile_scene(source, overrides)
        except Exception as error:  # importers raise their own types, so wrap them all
            raise ScenarioError(f"{spec.id}: cannot build {source}: {error}") from error
        _check_measurements(spec.id, scene)
        _check_initial_supports(spec, scene)
        listed = experiment.search.constraints if experiment else ()
        unchecked["(scene)"], warnings["(scene)"] = _assembly(spec.id, "base scene", scene, listed)
        if experiment:
            designs, built = _validate(experiment, scene, source, overrides)
            unchecked.update({name: found[0] for name, found in built.items()})
            warnings.update({name: found[1] for name, found in built.items()})
            edited = [name for d in experiment.designs for name, _ in d.edits_m]
            limits = scene.parameter_specs
            unbounded = [v for v in dict.fromkeys((*experiment.search.variables, *edited))
                         if v not in limits or not (limits[v].bounds or limits[v].choices)]
            requirements["edit_bounds"] = {
                "status": "missing" if unbounded else "provisional", "ref": scene_ref,
                "note": f"no limits for {unbounded}" if unbounded else "limits declared by world/"}
        try:
            task = compile_task(spec, scene.scene, scene_digest=scene.digest)
        except TaskError as error:
            raise ScenarioError(f"{spec.id}: {error}") from None
    tolerances, units = {}, {}
    for name, item in entry(mapping.get("task_tolerances")).data.items():
        value = item.get("value")
        if type(value) not in (int, float) or not 0 <= value < math.inf:
            raise ScenarioError(f"tolerance {name} needs a non-negative number, not {value!r}")
        unit = item.get("unit")
        if not isinstance(unit, str) or not unit.strip() or (name == "task_timeout_s" and unit != "s"):
            raise ScenarioError(f"invalid tolerance unit for {name}")
        if name != "task_timeout_s":
            units[name] = unit
        tolerances[name] = value
    warnings = {name: found for name, found in warnings.items() if found}
    return Scenario(spec, scene, task, requirements, tolerances, units, designs, unchecked, warnings)


def _check_measurements(scenario_id, scene):
    """A mass or friction that cannot be true must not count as supplied."""
    for node in scene.scene.nodes:
        for name, least in (("mass_kg", math.ulp(0)), ("friction", 0)):
            value = node.parameters.get(name)
            if value is not None and not (type(value) in (int, float) and least <= value < math.inf):
                raise ScenarioError(f"{scenario_id}: {node.id}.{name} cannot be {value!r}")


def _check_initial_supports(spec, scene):
    """An authored starting support must not contradict what the scene rests it on."""
    nodes = {n.id: n for n in scene.scene.nodes}
    for fact in spec.initial:
        thing, _, predicate = fact.partition(".")
        node = nodes.get(thing)
        if not node or "graspable" not in node.roles or node.parent not in nodes:
            continue
        for relation in ("stable_on_", "on_", "at_"):
            if (predicate.startswith(relation) and "support" in nodes[node.parent].roles
                    and predicate.removeprefix(relation) != node.parent):
                raise ScenarioError(f"{spec.id}: {fact} but the scene rests {thing} on {node.parent}")


def _assembly(scenario_id, what, scene, listed):
    """world/ owns the assembly rules. A failed geometry check raises. Its kitchen
    constraints rest on assumed quotas, so they raise only if the study lists them.
    Returns (checks it could not decide, assumed limits missed)."""
    judged = ()
    try:
        checks = world.validate(scene)
        if {"wall_cabinet", "shelf", "cup"} <= {n.id for n in scene.scene.nodes}:
            try:
                judged = world.kitchen_constraints(scene)
            except KeyError:  # a foreign scene may lack the parametric kitchen's dimensions
                pass
    except Exception as error:
        raise ScenarioError(f"{scenario_id}: cannot check {what}: {error}") from error
    failed = [c for c in checks if c.status == "fail"]
    missed = []
    for check in judged:
        if check.status == "fail":
            (failed if check.name in listed else missed).append(check)
    if failed:
        why = "; ".join(f"{c.name} ({c.detail})" for c in failed)
        raise ScenarioError(f"{scenario_id}: {what} cannot be assembled: {why}")
    unjudged = set(listed) & set(QUOTAS) - {c.name for c in judged}
    return ([c.name for c in checks if c.status == "unknown"] + sorted(unjudged),
            [f"{c.name}: {c.detail}" for c in missed])


def _validate(experiment, scene, source, base):
    problems, built, designs = [], {}, {}
    names = inventory(scene.scene, editable=scene.parameter_specs)
    for name in (*experiment.bindings, *experiment.additional_bindings):
        if name not in names.objects:
            problems.append(f"binding {name} is not in the scene")
    search = experiment.search
    for name in search.variables:
        if name not in names.parameters:
            problems.append(f"search variable {name} is not a scene parameter")
    problems += [f"unknown search constraint {c}" for c in search.constraints if c not in CONSTRAINTS]
    problems += [f"unknown objective {o}" for o in (search.primary, *search.secondary)
                 if o not in OBJECTIVES]
    for design in experiment.designs:
        overrides = {}
        for name, delta in design.edits_m:
            if name not in names.parameters:
                problems.append(f"design {design.id} edits unknown parameter {name}")
            elif isinstance(scene.parameter(name), str):
                if delta not in scene.parameter_specs[name].choices:
                    problems.append(f"design {design.id}: {name} is a choice, got {delta!r}")
                else:
                    overrides[name] = delta
            elif isinstance(delta, str):
                problems.append(f"design {design.id}: {name} requires a numeric delta")
            else:
                overrides[name] = round(scene.parameter(name) + delta, 9)
        candidate = scene
        if overrides:
            try:
                candidate = world.compile_scene(source, {**base, **overrides})
            except Exception as error:
                problems.append(f"design {design.id} cannot be built: {error}")
                continue
            try:
                built[design.id] = _assembly(experiment.id, f"design {design.id}", candidate,
                                             search.constraints)
            except ScenarioError as error:
                problems.append(str(error))
            if "fixed_structure" in search.constraints:
                structural = {n.id for n in scene.scene.nodes if "structural" in n.roles}
                if moved := sorted(structural & _changed_nodes(scene, candidate)):
                    problems.append(f"design {design.id} fails fixed_structure: {moved} changed")
        designs[design.id] = candidate
    if problems:
        raise ScenarioError(f"{experiment.id}: " + "; ".join(problems))
    return designs, built


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m studies.scenarios.load SCENARIO.json")
    print(json.dumps(load(sys.argv[1]).report(), indent=2))
