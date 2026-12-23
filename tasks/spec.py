"""Task-side records. TaskSpec is what an author writes beyond contracts.Experiment
(actors, alternatives, deadlines, recovery). CompiledTask carries the per-step
predicates that the shared contracts.Task record has no fields for yet."""

import hashlib
from typing import Literal

from pydantic import Field, PositiveFloat

from contracts.inputs import Name, Names, Record


class SceneObject(Record):
    roles: Names = ()
    requires: Names = ()  # must hold to reach this object, or anything resting on it
    handle: Name | None = None  # part a hand uses to open or close this object
    station: Name | None = None  # where the item being served must be, e.g. faucet -> basin


class SceneInventory(Record):
    """What the task compiler needs from a scene: ids, semantic roles, parameter names."""

    schema_id: Literal["human-sim.scene-inventory.v1"] = Field(alias="schema")
    source: Name
    objects: dict[Name, SceneObject]
    parameters: Names = ()


class Actor(Record):
    id: Name
    hands: int = Field(default=2, ge=1)


class Step(Record):
    id: Name
    op: Name
    target: Name
    actor: Name = "actor"
    via: Name | None = None
    to: Name | None = None
    after: Names = ()
    volume_m3: PositiveFloat | None = None
    deadline_s: PositiveFloat | None = None
    uses: Names = ()  # exclusive resources held while the step runs
    choice: Name | None = None  # steps sharing a choice are alternatives; exactly one runs
    recovers: Name | None = None  # runs only after that step fails, then it is retried


class TaskSpec(Record):
    schema_id: Literal["human-sim.task-spec.v1"] = Field(alias="schema")
    id: Name
    actors: tuple[Actor, ...] = Field(default=(Actor(id="actor"),), min_length=1)
    initial: Names
    goals: Names = Field(min_length=1)
    invariants: Names = ()
    steps: tuple[Step, ...] = Field(min_length=1)
    deadline_s: PositiveFloat | None = None


class CompiledStep(Step):
    preconditions: Names
    reaches: Names  # also needs the gates of these and of whatever they rest on
    absent: Names  # fact patterns that must not match
    add: Names
    delete: Names  # fact patterns removed before `add`
    # (link, object) pairs this step adds. A verifier must also allow what a hand already
    # holds, each object on its current support, and each actor on the floor.
    contacts: tuple[tuple[Name, Name], ...]
    observe: Names  # objects the actor must see
    controls: Names
    termination: Names
    failure_evidence: Names
    free_hands: int


class CompiledTask(Record):
    """State rules that `add` and `delete` do not spell out, and a consumer must apply:
    - a held object is wherever its holder is;
    - after a grasp or a place the holder is at the fixed place under the object;
    - nobody is `at` something in a hand, only at the fixed place under it;
    - a thing in a hand is no longer inside anything, so that walk down stops at it;
    - nothing rests on itself;
    - an object can only be taken while it is on or at something;
    - a step needs the `gates` of each object in `reaches`, and of everything under it
      (followed through on_, stable_on_ and at_ facts).
    Steps overlapping in time and the `uses` resources are left to the planner."""

    schema_id: Literal["human-sim.compiled-task.v1"] = Field(alias="schema")
    task_id: Name
    scene_source: Name
    scene_digest: Name
    actors: tuple[Actor, ...]
    initial: Names
    goals: Names
    invariants: Names
    gates: tuple[tuple[Name, Name], ...]  # (object, fact needed to reach it)
    steps: tuple[CompiledStep, ...]
    witness_order: Names  # one symbolically valid order, not a motion witness
    # An order, with at most one recovery, that meets every precondition yet cannot finish.
    # A recovery id in it means the step it recovers had just failed. () if none was found.
    dead_end_order: Names
    deadline_s: PositiveFloat | None = None

    def digest(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()
