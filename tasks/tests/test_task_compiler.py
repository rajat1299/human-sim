import json
from pathlib import Path

import pytest

import contracts
from contracts import Experiment
from tasks import (SceneInventory, SceneObject, TaskError, TaskSpec, compile_task, from_experiment,
                   inventory, to_record)

ROOT = Path(__file__).parents[2]
KITCHEN = Experiment.model_validate_json((ROOT / "docs/human-sim/experiment.json").read_text())
SCENE = SceneInventory.model_validate_json((ROOT / "tasks/tests/kitchen_inventory.json").read_text())


def step(id, op, target, after=(), **more):
    return {"id": id, "op": op, "target": target, "after": list(after), **more}


def task(steps, goals, initial=("door.closed", "cup.on_shelf"), **more):
    data = {"schema": "human-sim.task-spec.v1", "id": "t", "initial": list(initial),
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
    # from the scene, not the step order: only while the cup rests on the shelf
    assert ("shelf", "door.open") in compiled.gates and by_id["take"].reaches == ("cup",)
    assert "door.open" not in by_id["fill"].preconditions
    assert by_id["close"].contacts == (("actor.hand", "handle"),)
    assert "grasp_contact_verified" in by_id["take"].termination
    assert by_id["open"].contacts == (("actor.hand", "handle"),)
    assert "cup.at_basin" in by_id["fill"].preconditions
    assert compiled.scene_source == "fixture"


def test_experiment_and_task_spec_compile_identically():
    assert compile_task(KITCHEN, SCENE).digest() == compile_task(from_experiment(KITCHEN), SCENE).digest()


def test_kitchen_reports_the_order_that_strands_the_cup():
    # closing the door between the walk to the basin and filling leaves the cup at the door
    order = compile_task(KITCHEN, SCENE).dead_end_order
    assert order.index("move") < order.index("close") and "fill" not in order


def test_door_may_close_before_the_cup_is_filled():
    data = json.loads((ROOT / "docs/human-sim/experiment.json").read_text())
    data["actions"][3]["after"] = ["take", "close"]
    order = compile_task(Experiment.model_validate_json(json.dumps(data)), SCENE).witness_order
    assert order.index("close") < order.index("fill")


def test_a_held_object_moves_with_its_holder():
    fill = step("fill", "fill_and_stop", "cup", via="faucet", volume_m3=0.0002)
    start = ["actor.holding_cup", "cup.empty", "faucet.off"]
    goal = ["cup.contains_requested_volume"]
    walk = step("walk", "navigate", "basin")
    compile_task(task([walk, {**fill, "after": ["walk"]}], goal, start), SCENE)
    away = step("away", "navigate", "table", ["walk"])
    rejects(task([walk, away, {**fill, "after": ["away"]}], goal, start), "cup.at_basin")


def test_impossible_preconditions_are_rejected():
    rejects(task([step("take", "grasp_and_remove", "cup")], ["actor.holding_cup"]), "door.open")
    put = step("put", "place", "cup", to="shelf")
    rejects(task([put], ["cup.stable_on_shelf"], ["door.closed", "actor.holding_cup"]), "door.open")
    rejects(task(REACH, ["door.closed"]), "goals unmet")


@pytest.mark.parametrize("steps, match", [
    ([step("x", "approach", "oven")], "unresolved object oven"),
    ([step("x", "teleport", "cup")], "unknown op"),
    ([step("x", "open", "table")], "not openable"),
    ([step("x", "place", "cup", to="faucet")], "not support"),
    ([step("x", "place", "cup")], "needs to"),
    ([step("x", "open", "door", via="table")], "not the handle"),
    ([step("x", "approach", "cup", to="table")], "does not take to"),
    ([step(f"s{i}", "approach", "cup") for i in range(201)], "more than"),
    ([step("x", "approach", "cup", ["y"])], "dependency"),
    ([step("x", "approach", "cup", ["y"]), step("y", "approach", "cup", ["x"])], "dependency"),
    ([step("x", "approach", "cup"), step("x", "approach", "cup")], "duplicate"),
    ([step("x", "approach", "cup"), step("y", "approach", "cup", ["x", "x"])], "duplicate"),
])
def test_bad_graphs_are_rejected(steps, match):
    rejects(task(steps, ["door.closed"]), match)


@pytest.mark.parametrize("initial, match", [
    (["door.closed", "door.open"], "both"),
    (["cup.on_shelf", "cup.on_table"], "twice"),
    (["door.ajar"], "unknown predicate"),
    (["oven.closed"], "unresolved subject"),
    (["cup.on_oven"], "unresolved object"),
    (["cup.on_shelf", "actor.holding_cup"], "from the holder"),
    (["table.holding_cup"], "only actors"),
    (["actor.holding_cup", "actor.holding_handle", "actor.holding_basin"], "hands"),
])
def test_bad_initial_state_is_rejected(initial, match):
    rejects(task([step("x", "approach", "cup")], ["actor.at_cup"], initial), match)


@pytest.mark.parametrize("initial", [["cup.on_shelf"], ["cup.at_shelf"],
                                     ["cup.on_table", "table.on_shelf"]])
def test_the_gate_follows_whatever_the_object_rests_on(initial):
    spec = task([step("take", "grasp_and_remove", "cup")], ["actor.holding_cup"],
                ["door.closed", *initial])
    rejects(spec, "door.open")


def test_an_object_with_no_location_cannot_be_taken():
    rejects(task([step("take", "grasp_and_remove", "cup")], ["actor.holding_cup"], ["door.open"]),
            "on or at something")


def test_grasping_leaves_the_holder_where_the_object_was():
    steps = [step("a_go", "approach", "table", actor="a"), step("b_go", "approach", "table", actor="b"),
             step("take", "grasp_and_remove", "cup", ["a_go"], actor="a"),
             step("give", "handoff", "cup", ["take", "b_go"], actor="a", to="b", via="table")]
    compile_task(task(steps, ["b.holding_cup"], ["cup.on_table"],
                      actors=[{"id": "a"}, {"id": "b"}]), SCENE)


TWO = {"actors": [{"id": "a"}, {"id": "b"}]}


def test_recovery_verdict_ignores_the_order_recoveries_are_listed_in():
    nominal = [step("p", "activate", "faucet", actor="a"),
               step("go", "approach", "basin", ["p"], actor="a")]
    fixes = [step("r1", "open", "door", recovers="go", actor="b"),
             step("r2", "approach", "handle", recovers="p", actor="b")]
    for listed in (fixes, fixes[::-1]):
        rejects(task(nominal + listed, ["a.at_basin"], ["faucet.off", "door.closed"], **TWO),
                "recovery steps.*r1")


def test_stranding_that_only_a_recovery_opens_up_is_reported():
    steps = [step("s0", "approach", "basin"),
             step("x", "approach", "entry", ["s0"], actor="b", choice="c"),
             step("y", "approach", "entry", ["s0"], choice="c"),
             step("fix", "approach", "table", actor="b", recovers="s0")]
    both = {"actors": [{"id": "actor"}, {"id": "b"}]}
    compiled = compile_task(task(steps, ["b.at_entry"], ["b.at_entry"], **both), SCENE)
    assert compiled.dead_end_order == ("fix", "s0", "y")  # s0 failed, fix ran, s0 retried


def test_a_blocked_retry_is_not_listed_as_a_step_that_ran():
    steps = [step("t", "grasp_and_remove", "cup"), step("on", "activate", "faucet"),
             step("fix", "grasp_and_remove", "basin", recovers="on")]
    two_things = SCENE.model_copy(update={"objects": {
        **SCENE.objects, "basin": SceneObject(roles=("graspable",))}})
    compiled = compile_task(task(steps, ["faucet.on"],
                                 ["cup.on_table", "basin.on_table", "faucet.off"]), two_things)
    assert compiled.dead_end_order == ("t", "fix")


def with_things(**things):
    return SCENE.model_copy(update={"objects": {**SCENE.objects, **{
        name: SceneObject(**fields) for name, fields in things.items()}}})


def test_what_is_in_a_hand_is_no_longer_behind_the_gate():
    # `table` stands in for a tray: actor a holds it next to the closed, gated shelf
    scene = with_things(basin={"roles": ("graspable",)})
    start = ["a.holding_table", "a.at_shelf", "basin.on_table", "door.closed"]
    take = step("take", "grasp_and_remove", "basin", actor="b")
    compile_task(task([take], ["b.holding_basin"], start, **TWO), scene)
    phone = with_things(phone={"roles": ("graspable", "operable")})
    steps = [step("take", "grasp_and_remove", "phone"), step("shut", "close", "door", ["take"]),
             step("use", "use", "phone", ["shut"])]
    compiled = compile_task(task(steps, ["phone.used"], ["door.open", "phone.on_shelf"]), phone)
    assert compiled.dead_end_order == ()


@pytest.mark.parametrize("extra", [[], [step("l", "close", "door", actor="d")]])
def test_a_start_at_something_in_a_hand_is_rejected(extra):
    start = ["a.holding_cup", "a.at_tray", "b.at_tray", "c.holding_tray", "door.open"]
    give = step("give", "handoff", "cup", actor="a", to="b", via="table")
    actors = [{"id": name} for name in "abcd"]
    scene = with_things(tray={"roles": ("graspable", "support")})
    with pytest.raises(TaskError, match="in a hand"):
        compile_task(task([give, *extra], ["b.holding_cup"], start, actors=actors), scene)


def test_taking_a_tray_leaves_what_is_on_it_on_it():
    scene = with_things(tray={"roles": ("graspable", "support")})
    steps = [step("lift", "grasp_and_remove", "tray"), step("set", "place", "tray", ["lift"], to="table"),
             step("shut", "close", "door", ["set"]), step("g", "grasp_and_remove", "cup", ["shut"])]
    compile_task(task(steps, ["actor.holding_cup"], ["door.open", "tray.on_shelf", "cup.at_tray"]),
                 scene)


def test_taking_from_a_tray_does_not_move_the_actor_onto_it():
    steps = [step("take", "grasp_and_remove", "cup", actor="a"),
             step("give", "handoff", "cup", ["take"], actor="a", to="b", via="shelf")]
    start = ["cup.on_table", "table.on_shelf", "a.at_shelf", "b.at_shelf", "door.open"]
    compile_task(task(steps, ["b.holding_cup"], start, **TWO), SCENE)


def test_nothing_can_end_up_resting_on_itself():
    rejects(task([step("x", "approach", "cup")], ["actor.at_cup"], ["table.on_table"]), "itself")
    put = step("put", "place", "cup", to="table")
    rejects(task([put], ["cup.stable_on_table"], ["actor.holding_cup", "table.on_cup"]),
            "does not rest on")


def test_nobody_is_at_something_in_a_hand():
    held = ["actor.holding_cup", "actor.at_shelf"]
    walk = step("x", "approach", "cup")
    compile_task(task([walk], ["actor.at_shelf"], held), SCENE)
    rejects(task([walk], ["actor.at_cup"], held), "goals unmet")
    # whoever was at the cup stays behind when someone else carries it off
    steps = [step("go", "approach", "cup", actor="a"),
             step("take", "grasp_and_remove", "cup", ["go"], actor="b"),
             step("carry", "transport", "cup", ["take"], actor="b", to="basin")]
    start = ["cup.on_table"]
    compile_task(task(steps, ["a.at_table", "cup.at_basin"], start, **TWO), SCENE)
    rejects(task(steps, ["a.at_cup", "cup.at_basin"], start, **TWO), "goals unmet")


def test_taking_from_something_in_an_unlocated_hand_moves_nobody():
    steps = [step("take", "grasp_and_remove", "cup", actor="a")]
    start = ["b.holding_table", "cup.on_table", "a.at_basin"]
    compile_task(task(steps, ["a.at_basin", "a.holding_cup"], start, **TWO), SCENE)


def test_placing_does_not_export_the_holder_onto_a_movable_thing():
    put = step("put", "place", "cup", to="table")
    compiled = compile_task(task([put], ["actor.at_shelf"],
                                 ["actor.holding_cup", "table.on_shelf", "door.open"]), SCENE)
    assert compiled.steps[0].add == ("cup.stable_on_table",)


@pytest.mark.parametrize("initial", [["actor.holding_cup", "actor.at_cup"],
                                     ["actor.holding_cup", "actor.at_table", "table.on_cup"]])
def test_self_support_through_a_hand_is_rejected(initial):
    rejects(task([step("x", "approach", "basin")], ["actor.at_basin"], initial), "itself")


@pytest.mark.parametrize("op, target, match", [
    ("look", "table", "not display"), ("use", "table", "not operable"),
    ("use", "faucet", "free hand")])
def test_look_and_use_are_checked(op, target, match):
    start = ["actor.holding_cup"]
    rejects(task([step("x", op, target)], ["actor.holding_cup"], start,
                 actors=[{"id": "actor", "hands": 1}]), match)


def test_stranding_after_a_blocked_retry_is_reported():
    phone = SCENE.model_copy(update={"objects": {
        **SCENE.objects, "phone": SceneObject(roles=("operable",)),
        "pen": SceneObject(roles=("graspable",)), "tray": SceneObject(roles=("graspable", "support"))}})
    start = ["a.holding_cup", "tray.on_shelf", "door.open", "phone.on_table", "pen.on_table"]
    steps = [step("on", "use", "phone", actor="a"), step("shut", "close", "door", actor="b"),
             step("put0", "place", "cup", actor="a", to="table", choice="c"),
             step("put1", "place", "cup", ["shut"], actor="a", to="table", choice="c"),
             step("z", "grasp_and_remove", "pen", ["c", "shut"], actor="a"),
             step("fix", "grasp_and_remove", "tray", actor="a", recovers="on")]
    compiled = compile_task(task(steps, ["phone.used"], start, **TWO), phone)
    assert compiled.dead_end_order


def test_the_handle_and_the_station_are_gated_too():
    def gated(name):
        return SCENE.model_copy(update={"objects": {**SCENE.objects, name: SCENE.objects[name]
                                        .model_copy(update={"requires": ("faucet.on",)})}})

    with pytest.raises(TaskError, match="faucet.on"):
        compile_task(task(REACH, ["actor.holding_cup"]), gated("handle"))
    fill = step("fill", "fill_and_stop", "cup", via="faucet", volume_m3=0.0002)
    start = ["actor.holding_cup", "actor.at_basin", "cup.empty", "faucet.off"]
    with pytest.raises(TaskError, match="faucet.on"):
        compile_task(task([fill], ["cup.contains_requested_volume"], start), gated("basin"))


def test_an_object_cannot_be_placed_on_itself():
    rejects(task([step("x", "place", "table", to="table")], ["table.stable_on_table"]), "itself")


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
            step("unaided", "open", "door", ["go"], choice="opening")]
    steps = [REACH[0], ways[0], step("take", "grasp_and_remove", "cup", ["opening"])]
    assert compile_task(task(steps, ["actor.holding_cup"]), SCENE).witness_order == ("go", "by_handle", "take")
    # a door cannot be opened by closing it, so that alternative is an authoring error
    broken = step("by_closing", "close", "door", ["go"], choice="opening")
    rejects(task([REACH[0], ways[0], broken, steps[-1]], ["actor.holding_cup"]),
            "never succeed.*by_closing")


def test_alternative_branches_may_have_several_steps():
    steps = [
        step("to_table", "navigate", "table", choice="where"),
        step("to_basin", "navigate", "basin", choice="where"),
        step("table_then", "navigate", "entry", ["to_table"], choice="leave"),
        step("basin_then", "navigate", "entry", ["to_basin"], choice="leave"),
        step("last", "approach", "handle", ["leave"]),
    ]
    compiled = compile_task(task(steps, ["actor.at_handle"]), SCENE)
    assert compiled.witness_order == ("to_table", "table_then", "last")
    assert compiled.dead_end_order == ()


def test_recovery_must_leave_the_failed_step_retryable():
    goals = ["actor.holding_cup"]
    good = step("reposition", "approach", "handle", recovers="open")
    assert "reposition" not in compile_task(task(REACH + [good], goals), SCENE).witness_order
    bad = step("wander", "approach", "table", recovers="open")
    rejects(task(REACH + [bad], goals), "recovery steps")


def test_recovery_must_not_make_the_goals_unreachable():
    close = step("close", "close", "door", ["take"])
    tap = step("tap", "activate", "faucet", recovers="close")
    goals = ["door.closed", "faucet.off"]
    rejects(task(REACH + [close, tap], goals, ["door.closed", "cup.on_shelf", "faucet.off"]),
            "recovery steps")


def test_step_deadline_cannot_exceed_task_deadline():
    rejects(task([step("x", "approach", "cup", deadline_s=9.0)], ["actor.at_cup"], deadline_s=5.0), "deadline")


def shared_scene(extra=None):
    """contracts.Scene built from the kitchen fixture, in the shape world/ is asked to emit."""
    nodes = []
    for name, thing in SCENE.objects.items():
        hints = {"task.requires": " ".join(thing.requires), "task.handle": thing.handle,
                 "task.station": thing.station}
        nodes.append({"id": name, "parent": None,
                      "local": {"translation": [0, 0, 0], "rotation": [0, 0, 0, 1]},
                      "render": [], "collision": [], "material": None, "roles": list(thing.roles),
                      "provenance": "fixture", "uncertainty_m": None, "dependencies": [],
                      "parameters": {**{k: v for k, v in hints.items() if v},
                                     **(extra or {}).get(name, {})}})
    return contracts.Scene.model_validate_json(json.dumps({
        "schema": "human-sim.scene.v1", "units": "si", "source_frame": "fixture", "scale": 1,
        "origin_shift": [0, 0, 0], "inverse": {"translation": [0, 0, 0], "rotation": [0, 0, 0, 1]},
        "nodes": nodes, "joints": []}))


def test_a_shared_scene_compiles_to_the_same_predicates():
    compiled = compile_task(KITCHEN, shared_scene())
    assert compiled.steps == compile_task(KITCHEN, SCENE).steps
    assert compiled.scene_source == "contracts.Scene"


def test_shared_scene_parameters_and_bad_hints():
    scene = shared_scene({"shelf": {"top_y": 1.65}, "cup": {"mass_kg": 0.3}})
    assert inventory(scene).parameters == ("shelf.top_y", "cup.mass_kg")
    assert inventory(scene, editable=["shelf.top_y"]).parameters == ("shelf.top_y",)
    moved = shared_scene({"shelf": {"top_y": 1.5}, "cup": {"mass_kg": 0.3}})
    assert compile_task(KITCHEN, scene).scene_digest != compile_task(KITCHEN, moved).scene_digest
    for bad in ({"task.require": "door.open"}, {"task.handle": 1.0}):
        with pytest.raises(TaskError, match="bad task hint"):
            inventory(shared_scene({"shelf": bad}))


def export(spec):
    return to_record(compile_task(spec, SCENE), tolerances={}, timeout_s=10.0, scoring="all_goals")


def test_shared_record_preserves_choices_recovery_deadlines_and_hands():
    ways = [step("by_handle", "open", "door", ["go"], via="handle", choice="opening"),
            step("unaided", "open", "door", ["go"], choice="opening")]
    steps = [REACH[0], *ways, step("take", "grasp_and_remove", "cup", ["opening"])]
    record = export(task(steps, ["actor.holding_cup"]))
    assert record.predecessors["take"] == ("by_handle", "unaided")
    assert record.alternatives == (("by_handle", "unaided"),)
    fix = step("reposition", "approach", "handle", recovers="open")
    fix["deadline_s"] = 4.0
    recovery = export(task(REACH + [fix], ["actor.holding_cup"]))
    assert recovery.steps[-1].recovers == "open"
    assert recovery.steps[-1].deadline_s == 4.0
    single = export(task(REACH, ["actor.holding_cup"], actors=[{"id": "actor", "hands": 1}]))
    assert single.hands == {"actor": 1}
