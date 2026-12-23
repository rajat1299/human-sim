import json
from pathlib import Path

import pytest

from contracts import Experiment
from tasks import Scene, TaskError, TaskSpec, compile_task, from_experiment

ROOT = Path(__file__).parents[2]
KITCHEN = Experiment.model_validate_json((ROOT / "docs/human-sim/experiment.json").read_text())
SCENE = Scene.model_validate_json((ROOT / "studies/scenarios/scenes/kitchen.json").read_text())


def step(id, op, target, after=(), **more):
    return {"id": id, "op": op, "target": target, "after": list(after), **more}


def task(steps, goals, initial=("door.closed", "cup.on_shelf"), **more):
    data = {"schema": "human-sim.task.v1", "id": "t", "initial": list(initial),
            "goals": goals, "steps": steps, **more}
    return TaskSpec.model_validate_json(json.dumps(data))


REACH = [step("go", "approach", "handle"),
         step("open", "open", "door", ["go"], via="handle"),
         step("take", "grasp_and_remove", "cup", ["open"])]


def rejects(spec, match):
    with pytest.raises(TaskError, match=match):
        compile_task(spec, SCENE)


def test_kitchen_graph_compiles_with_predicates():
    compiled = compile_task(KITCHEN, SCENE)
    by_id = {s.id: s for s in compiled.steps}
    order = compiled.witness_order
    assert sorted(order) == sorted(by_id)
    assert all(order.index(dep) < order.index(s.id) for s in compiled.steps for dep in s.after)
    assert "door.open" in by_id["take"].preconditions  # from the scene, not the step order
    assert "grasp_contact_verified" in by_id["take"].termination
    assert by_id["open"].contacts == (("hand", "handle"),)
    assert "cup.at_basin" in by_id["fill"].preconditions
    assert compiled.scene_source == "fixture"


def test_experiment_and_task_spec_compile_identically():
    assert compile_task(KITCHEN, SCENE).digest() == compile_task(from_experiment(KITCHEN), SCENE).digest()


def test_impossible_preconditions_are_rejected():
    rejects(task([step("take", "grasp_and_remove", "cup")], ["actor.holding_cup"]), "door.open")
    rejects(task(REACH, ["door.closed"]), "goals unmet")


@pytest.mark.parametrize("steps, match", [
    ([step("x", "approach", "oven")], "unresolved object oven"),
    ([step("x", "teleport", "cup")], "unknown op"),
    ([step("x", "open", "table")], "not openable"),
    ([step("x", "place", "cup", to="faucet")], "not support"),
    ([step("x", "place", "cup")], "needs to"),
    ([step("x", "approach", "cup", ["y"])], "dependency"),
    ([step("x", "approach", "cup", ["y"]), step("y", "approach", "cup", ["x"])], "dependency"),
    ([step("x", "approach", "cup"), step("x", "approach", "cup")], "duplicate"),
])
def test_bad_graphs_are_rejected(steps, match):
    rejects(task(steps, ["door.closed"]), match)


@pytest.mark.parametrize("initial, match", [
    (["door.closed", "door.open"], "both"),
    (["cup.on_shelf", "cup.on_table"], "twice"),
    (["door.ajar"], "unknown predicate"),
    (["oven.closed"], "unresolved subject"),
    (["cup.on_oven"], "unresolved object"),
])
def test_bad_initial_state_is_rejected(initial, match):
    rejects(task([step("x", "approach", "cup")], ["actor.at_cup"], initial), match)


def test_two_actors_cannot_both_take_one_cup():
    steps = [step("a_take", "grasp_and_remove", "cup", actor="a"),
             step("b_take", "grasp_and_remove", "cup", actor="b")]
    rejects(task(steps, ["a.holding_cup"], ["door.open", "cup.on_shelf"],
                 actors=[{"id": "a"}, {"id": "b"}]), "holding_cup")


def test_a_one_handed_actor_cannot_close_the_door_while_holding_the_cup():
    steps = REACH + [step("close", "close", "door", ["take"])]
    goals = ["door.closed", "actor.holding_cup"]
    rejects(task(steps, goals, actors=[{"id": "actor", "hands": 1}]), "free hand")
    compile_task(task(steps, goals), SCENE)


def test_alternatives_run_exactly_one_and_each_must_be_able_to_succeed():
    ways = [step("by_handle", "open", "door", ["go"], via="handle", choice="opening"),
            step("by_edge", "open", "door", ["go"], choice="opening")]
    steps = [REACH[0], ways[0], step("take", "grasp_and_remove", "cup", ["opening"])]
    assert compile_task(task(steps, ["actor.holding_cup"]), SCENE).witness_order == ("go", "by_handle", "take")
    # by_edge needs the actor at the door, which nothing provides
    rejects(task([REACH[0], *ways, steps[-1]], ["actor.holding_cup"]), "never succeed.*by_edge")


def test_recovery_must_leave_the_failed_step_retryable():
    goals = ["actor.holding_cup"]
    good = step("reposition", "approach", "handle", recovers="open")
    assert "reposition" not in compile_task(task(REACH + [good], goals), SCENE).witness_order
    bad = step("wander", "approach", "table", recovers="open")
    rejects(task(REACH + [bad], goals), "recovery steps")


def test_step_deadline_cannot_exceed_task_deadline():
    rejects(task([step("x", "approach", "cup", deadline_s=9.0)], ["actor.at_cup"], deadline_s=5.0), "deadline")
