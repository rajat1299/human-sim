"""Adapters to Codex's shared records (contracts/records.py)."""

import contracts

from .compile import TaskError
from .spec import CompiledTask, SceneInventory, SceneObject

# contracts.Node has no fields for these, so world/ carries them as string parameters
HINTS = ("task.requires", "task.handle", "task.station")


def inventory(scene: contracts.Scene, editable=None) -> SceneInventory:
    """Node ids and roles, plus the `task.*` hints. A scene may also carry measured facts
    (cup.mass_kg) as parameters, so pass `editable` names to say which may be edited."""
    objects = {}
    for node in scene.nodes:
        for key, value in node.parameters.items():
            if key.startswith("task.") and (key not in HINTS or not isinstance(value, str)
                                            or not value.strip()):
                raise TaskError(f"{node.id}: bad task hint {key}={value!r}")
        # world/ calls the workstation keyboard a "control"; that is what operating needs
        roles = (*node.roles, "operable") if "control" in node.roles else node.roles
        objects[node.id] = SceneObject(
            roles=tuple(dict.fromkeys(roles)),
            requires=tuple(node.parameters.get("task.requires", "").split()),
            handle=node.parameters.get("task.handle"),
            station=node.parameters.get("task.station"))
    if editable is None:
        editable = (f"{n.id}.{key}" for n in scene.nodes for key in n.parameters if key not in HINTS)
    return SceneInventory(
        schema="human-sim.scene-inventory.v1", source="contracts.Scene", objects=objects,
        parameters=tuple(editable))


def to_record(task: CompiledTask, *, tolerances: dict, timeout_s: float,
              scoring: str, tolerance_units: dict | None = None) -> contracts.Task:
    """Export the compiled step rules alongside the expanded dependency graph."""
    ids = {s.id for s in task.steps}
    choices = {}
    for step in task.steps:
        if step.choice:
            choices.setdefault(step.choice, []).append(step.id)
    predecessors = {}
    for step in task.steps:
        # a choice name expands to its members, of which exactly one runs
        predecessors[step.id] = tuple(
            name for dep in step.after for name in ([dep] if dep in ids else choices[dep]))
    return contracts.Task(
        schema="human-sim.task.v1", id=task.task_id, actors=tuple(a.id for a in task.actors),
        hands={a.id: a.hands for a in task.actors}, steps=task.steps,
        invariants=task.invariants, gates=task.gates, tolerance_units=tolerance_units or {},
        initial=task.initial, goals=task.goals, predecessors=predecessors,
        alternatives=tuple(tuple(members) for members in choices.values()),
        allowed_contacts=tuple(dict.fromkeys(pair for s in task.steps for pair in s.contacts)),
        loads={},  # no sourced masses yet
        observations=tuple(dict.fromkeys(o for s in task.steps for o in s.observe)),
        tolerances=tolerances, timeout_s=task.deadline_s or timeout_s, scoring=scoring)
