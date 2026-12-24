"""Every fault two reviews found in the scene trial, as a test against an edited kitchen.

The scenes here are deliberately broken. The body is synthetic.
"""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from engine.humans import reduced
from engine.motion import articulated as planner
from contracts import Attempt, Check, outcome_reference
from engine.verify import articulated as verifier
from runtime import trial as records
from runtime.trial import _entry, prepare, recheck, run_trial
from world.records import CompiledScene
from world.scene import site

KITCHEN = Path(__file__).resolve().parents[2] / "docs/human-sim/experiment.json"
BODY = reduced.human()


@pytest.fixture(scope="module")
def walked():
    _, scene, task, _ = prepare(KITCHEN)
    plan = planner.attempt(scene, task, _entry(scene, task), "r", False)
    trajectory = planner.trajectory(scene, plan["states"], "0" * 64)
    return scene, task, trajectory["samples"]


def grasped(samples):
    return next(i for i, s in enumerate(samples) if s["objects"])


def edited(scene, change):
    data = scene.model_dump(mode="json", by_alias=True)
    change(data)
    data["assets"] = data["scene"]["assets"]
    data["sites"] = {n["id"]: n["sites"] for n in data["scene"]["nodes"] if n["sites"]}
    data["joint_kinds"] = {j["id"]: j["kind"] for j in data["scene"]["joints"]}
    return CompiledScene.model_validate_json(json.dumps(data))


def node(data, name):
    return next(n for n in data["scene"]["nodes"] if n["id"] == name)


def box(data, name, size, matrix):
    """A box asset `name`, placed by `matrix` in its node's frame."""
    asset = copy.deepcopy(data["scene"]["assets"]["cup/body"])
    asset.update(kind="box", size=list(size), radius=None, height=None,
                 transform=np.asarray(matrix, float).reshape(-1).tolist())
    data["scene"]["assets"][name] = asset


def at(x, y, z):
    matrix = np.eye(4)
    matrix[:3, 3] = x, y, z
    return matrix


def add_node(data, name, size, where, parent=None):
    """A new box-shaped node, at `where` in its parent's frame."""
    new = copy.deepcopy(node(data, "table"))
    new.update(id=name, parent=parent, collision=[f"{name}/b"], render=[], sites={},
               parameters={}, parameter_units={}, parameter_bounds={}, parameter_increments={},
               parameter_choices={}, dependencies=[parent] if parent else [])
    new["local"]["translation"] = [0.0, 0.0, 0.0]
    data["scene"]["nodes"].append(new)
    box(data, f"{name}/b", size, at(*where))


def checks(scene, task, samples, record=BODY):
    report = verifier.verify(record, scene, task, {"samples": samples})
    return {c["predicate"]: c for c in report["checks"]}


def status(found, name):
    return found[name]["status"], found[name]["reason"]


def later(samples, t, index=0, **joints):
    sample = copy.deepcopy(samples[index])
    sample["t"] = t
    for name, value in joints.items():
        sample["joints"][name.replace("__", "/")] = [value]
    return sample


# visibility


def test_visibility_is_never_passed_while_body_facing_and_gaze_are_unmodelled(walked):
    scene, task, samples = walked
    assert status(checks(scene, task, samples), "visibility") == \
        ("unknown", "body_facing_and_gaze_not_modelled")
    watching = task.model_copy(update={"steps": tuple(
        s.model_copy(update={"observe": ("faucet",)}) if s.id == "open" else s
        for s in task.steps if s.id in ("approach", "open")),
        "witness_order": ("approach", "open"), "goals": ("door.open",), "invariants": ()})
    found = checks(scene, watching, samples[:grasped(samples) - 1])
    assert found["visibility"]["status"] == "unknown"


# moving things


def test_a_door_hits_what_is_later_picked_up(walked):
    scene, task, samples = walked

    def reach_into_the_swing(data):
        cup = node(data, "cup")
        cup["collision"].append("cup/flag")
        where = verifier.world_transforms(scene)["cup"]
        box(data, "cup/flag", (0.04, 0.04, 0.3), np.linalg.inv(where) @ at(-0.1, 1.55, 0.45))

    found = checks(edited(scene, reach_into_the_swing), task, samples)["collision"]
    assert found["status"] == "fail" and found["interval"][1] < samples[grasped(samples)]["t"]
    assert "cup" in found["involved_ids"] and {"door", "handle"} & set(found["involved_ids"])


def test_two_moving_doors_are_checked_against_each_other(walked):
    scene, task, samples = walked

    def second_door(data):
        add_node(data, "door2", (0.6, 0.8, 0.018), (-0.68, 0.4, 0.009))
        for key in ("local", "parent", "dependencies"):
            node(data, "door2")[key] = copy.deepcopy(node(data, "door")[key])
        hinge = copy.deepcopy(next(j for j in data["scene"]["joints"] if j["id"] == "door_hinge"))
        hinge.update(id="h2", child="door2", axis=[0, 1, 0], pivot=[-0.38, 0, 0.35])
        data["scene"]["joints"].append(hinge)

    moves = [later(samples, t, door_hinge=a, h2=b) for t, a, b in
             ((0, 0.0, 0.0), (5, 1.85, 0.0), (10, 1.85, 1.85))]
    run = verifier._Run(BODY, edited(scene, second_door), task, {"samples": moves})
    run.sweeps()
    assert run.found["collision"][0] == "fail"
    assert {"door", "door2"} & set(run.found["collision"][2])


def test_a_door_hits_a_fixed_post(walked):
    scene, task, samples = walked

    def post(data):
        add_node(data, "post", (0.05, 0.3, 0.05), (0.0, 2.05, 0.6))

    found = checks(edited(scene, post), task, samples[:grasped(samples)])["collision"]
    assert found["status"] == "fail" and "post" in found["involved_ids"]


def test_a_collision_pass_names_what_was_swept(walked):
    scene, task, samples = walked
    found = checks(scene, task, samples)["collision"]
    assert found["status"] == "pass"
    swept = set(found["involved_ids"])
    assert {n.id for n in scene.scene.nodes if n.collision} | {"actor"} <= swept


def test_what_the_sweep_cannot_bound_leaves_collision_unknown(walked):
    scene, task, samples = walked

    def shapeless(data):
        add_node(data, "ghost", (0.1, 0.1, 0.1), (5, 0, 5))
        node(data, "ghost")["collision"] = []

    assert checks(edited(scene, shapeless), task, samples[:1])["collision"]["status"] == "unknown"

    def nested(data):
        hinge = copy.deepcopy(next(j for j in data["scene"]["joints"] if j["id"] == "door_hinge"))
        hinge.update(id="latch", child="handle", parent="door", pivot=[0, 0, 0])
        data["scene"]["joints"].append(hinge)

    still = [later(samples, 0, latch=0.0)]
    assert checks(edited(scene, nested), task, still)["collision"]["status"] == "unknown"


def add_shell(data, corner):
    """A closed L-shaped prism, not convex, 4 x 4 m and 4 m tall, its outer corner at `corner`."""
    outline = [(2, 2), (0, 2), (0, 0), (4, 0), (4, 4), (2, 4)]  # from its inner corner
    corners = [(x, y, z) for y in (-1.0, 3.0) for x, z in outline]
    n = len(outline)
    faces = [t for i in range(1, n - 1) for t in ((0, i, i + 1), (n, n + i + 1, n + i))]
    for i in range(n):
        j = (i + 1) % n
        faces += [(i, n + i, n + j), (i, n + j, j)]
    add_node(data, "shell", (1, 1, 1), (0, 0, 0))
    data["scene"]["assets"]["shell/b"].update(
        kind="mesh", size=None, vertices=[list(map(float, v)) for v in corners],
        triangles=[list(t) for t in faces], transform=at(*corner).reshape(-1).tolist())


def test_a_surface_that_swallows_the_body_is_seen(walked):
    scene, task, samples = walked
    start = samples[0]["roots"]["actor"]["translation"]
    shell = edited(scene, lambda data: add_shell(data, (start[0] - 1, 0, start[2] - 1)))
    found = checks(shell, task, samples[:1])["collision"]
    assert found["status"] != "pass" and "shell" in found["involved_ids"]


def test_a_moving_part_that_starts_inside_a_solid_is_unknown(walked):
    scene, task, samples = walked

    def buried(data):
        add_node(data, "flap", (0.3, 0.4, 0.02), (11.0, 1.0, 1.0))
        hinge = copy.deepcopy(next(j for j in data["scene"]["joints"] if j["id"] == "door_hinge"))
        hinge.update(id="h2", child="flap", parent="floor", pivot=[11, 0, 1], axis=[0, 1, 0])
        node(data, "flap")["parent"], node(data, "flap")["dependencies"] = "floor", ["floor"]
        data["scene"]["joints"].append(hinge)
        add_shell(data, (10, 0, 0))

    moves = [later(samples, 0, h2=0.0), later(samples, 3, h2=1.5)]
    found = checks(edited(scene, buried), task, moves)["collision"]
    assert found["status"] == "unknown" and {"flap", "shell"} <= set(found["involved_ids"])


def test_a_held_object_is_swept_against_both_arms_and_the_feet(walked):
    """Parts are added to the cup where the holding forearm, the other forearm and a foot are
    at the grasp, so the held cup is inside all three."""
    scene, task, samples = walked
    run = verifier._Run(BODY, scene, task, {"samples": samples})
    frames = verifier._chain(reduced.SYNTHETIC, run.poses[grasped(samples)])
    ends = {link: (frame, np.add(a, b) / 2) for link, frame, a, b, _ in
            reduced.shapes(dict.fromkeys(reduced.GRIPS, 0.05))}
    reached = ("r_fore", "l_fore", "l_foot")

    def flags(data):
        rest = run._zero["cup"]
        for link in reached:
            frame, middle = ends[link]
            turn, origin = frames[frame]
            node(data, "cup")["collision"].append(f"cup/{link}")
            box(data, f"cup/{link}", (0.03, 0.03, 0.03),
                np.linalg.inv(rest) @ at(*(origin + turn @ middle)))

    run = verifier._Run(BODY, edited(scene, flags), task, {"samples": samples})
    hits, note = set(), run.note

    def record(predicate, state, reason, ids, *rest):
        hits.add((predicate, state, tuple(ids)))
        note(predicate, state, reason, ids, *rest)

    run.note = record
    run.sweeps()
    for link in reached:
        assert ("self_collision", "fail", (link, "cup")) in hits, link


# holding and reaching


def test_goals_are_about_their_subject(walked):
    scene, task, samples = walked
    asked = task.model_copy(update={"goals": ("cup.at_entry", "table.holding_cup",
                                              "actor.holding_cup")})
    assert status(checks(scene, asked, samples), "goals") == \
        ("unknown", "not_shown:cup.at_entry,table.holding_cup")


def test_one_hand_too_small_is_not_a_failed_task_for_two(walked):
    scene, task, samples = walked

    def big(data):
        box(data, "cup/body", (0.2, 0.12, 0.2), data["scene"]["assets"]["cup/body"]["transform"])

    huge = edited(scene, big)
    found = checks(huge, task, samples)
    assert status(found, "grip:take") == ("fail", "wider_than_one_hand_opens")
    assert status(found, "step:take") == ("unknown", "two_handed_carry_not_modelled")
    one = task.model_copy(update={"actors": (task.actors[0].model_copy(update={"hands": 1}),)})
    assert checks(huge, one, samples)["step:take"]["status"] == "fail"

    def strapped(data):
        big(data)
        add_node(data, "strap", (0.02, 0.06, 0.02), (0, 0.2, 0), parent="cup")
        node(data, "strap")["roles"] = ["graspable"]

    found = checks(edited(scene, strapped), task, samples)
    assert "grip:take" not in found and found["step:take"]["status"] != "fail"


def test_an_object_shape_that_is_not_modelled_is_unknown_not_an_error(walked):
    scene, task, samples = walked

    def mesh(data):
        from world.scene import tessellate
        vertices, triangles = tessellate(scene.assets["cup/body"])
        data["scene"]["assets"]["cup/body"].update(
            kind="mesh", radius=None, height=None, size=None, vertices=vertices.tolist(),
            triangles=triangles.tolist(), transform=np.eye(4).reshape(-1).tolist())

    found = checks(edited(scene, mesh), task, samples)
    assert "record" not in found
    assert found["grasp_geometry"]["status"] == "unknown"
    assert found["step:take"]["status"] != "pass"


def held_box(walked, size, offset, tilt=0.0):
    """Is a box of `size`, `offset` (jaw, up, forward) from the recorded grip, held?
    `tilt` leans the box's axis toward the fingers."""
    scene, task, samples = walked
    run = verifier._Run(BODY, scene, task, {"samples": samples})
    index = grasped(samples)
    pose = {**run.poses[index], "r_grip": size[0] + 0.001}
    point, turn = run.grip(pose, "r")
    jaw = turn[:, 0] * (1, 0, 1)
    jaw /= np.linalg.norm(jaw)
    up = np.array((0.0, 1.0, 0.0))
    ahead = np.cross(jaw, up) * np.sign(np.cross(jaw, up) @ -turn[:, 1])
    world = np.eye(4)
    world[:3, :3] = np.column_stack((jaw, up, np.cross(jaw, up)))
    world[:3, 3] = point + jaw * offset[0] + up * offset[1] + ahead * offset[2]
    lean = np.array(((1, 0, 0), (0, np.cos(tilt), -np.sin(tilt)), (0, np.sin(tilt), np.cos(tilt))))
    world[:3, :3] = world[:3, :3] @ lean

    def change(data):
        box(data, "cup/body", size, np.linalg.inv(run._zero["cup"]) @ world)

    run = verifier._Run(BODY, edited(scene, change), task, {"samples": samples})
    return run.holds(pose, run.angles[index], "cup", "r")[:2]


def test_grips_that_exist_are_accepted_and_edge_grips_are_not(walked):
    assert held_box(walked, (0.06, 0.1, 0.08), (0, 0, 0)) == (True, "held")  # deep
    assert held_box(walked, (0.06, 0.1, 0.05), (0, 0, 0)) == (True, "held")  # the wider pair
    assert held_box(walked, (0.03, 0.016, 0.03), (0, 0, 0)) == (True, "held")  # a thin bar
    assert held_box(walked, (0.06, 0.1, 0.02), (0, 0, 0.0215))[0] is False  # 0.5 mm of pad
    assert held_box(walked, (0.06, 0.1, 0.05), (0.005, 0, 0))[0] is False  # off centre


def test_a_hand_far_from_the_cup_never_holds_it_however_it_is_turned(walked):
    """Fingers nearly along the cup's axis once left one direction of the offset unchecked."""
    scene, task, samples = walked
    run = verifier._Run(BODY, scene, task, {"samples": samples})
    index = grasped(samples)
    centre = run.target("cup", run.angles[index])[0]
    zero = {**dict.fromkeys(reduced.JOINT_NAMES, 0.0), "x": 0.0, "z": 0.0, "yaw": 0.0,
            "l_grip": 0.05, "r_grip": run.poses[index]["r_grip"]}

    def raised(flex, wrist):  # elbow chosen so the fingers point up
        return {**zero, "r_flex": flex, "r_wflex": wrist, "r_elbow": np.pi - flex - wrist}

    arm = min(((f, w) for w in np.linspace(-0.6, 1.2, 19) for f in np.linspace(-0.8, 3, 100)
               if 0 <= np.pi - f - w <= 2.5),
              key=lambda a: abs(run.grip(raised(*a), "r")[0][1] - centre[1]) + 0.01 * abs(a[1]))
    for tilt in (0.0, 0.001, 0.01, 0.05):
        for away in (0.3, 0.9):
            pose = {**raised(*arm), "r_wdev": tilt}
            point = run.grip(pose, "r")[0]
            pose["x"], pose["z"] = centre[0] - point[0], centre[2] - point[2] + away
            assert run.holds(pose, run.angles[index], "cup", "r")[0] is False, (tilt, away)
        pose["z"] -= away  # touching, but no side grip is modelled from below
        assert run.holds(pose, run.angles[index], "cup", "r")[0] is not True, tilt


def test_a_grip_that_fails_holds_nothing(walked):
    scene, task, samples = walked
    index = grasped(samples)
    loose = copy.deepcopy(samples[:index + 1])
    loose[-1]["joints"]["actor/r_grip"] = [0.09]
    asked = task.model_copy(update={"goals": ("actor.holding_cup",)})
    found = checks(scene, asked, loose)
    assert found["grasp_geometry"]["status"] == "fail"
    assert found["goals"]["status"] != "pass"
    assert found["object_motion"]["status"] == "fail"
    assert found["step:take"]["status"] != "pass"


def test_a_grip_too_weak_to_lift_does_not_take(walked):
    scene, task, samples = walked

    def heavy(data):
        node(data, "cup")["parameters"].update(mass_kg=5.0, friction=0.5)

    asked = task.model_copy(update={"goals": ("actor.holding_cup",)})
    found = checks(edited(scene, heavy), asked, samples, record=reduced.human(1.0))
    assert found["grasp_force"]["status"] == "fail"
    assert found["step:take"]["status"] == "fail" and found["goals"]["status"] != "pass"


def test_a_grip_that_creeps_along_the_handle_is_not_holding_it(walked):
    scene, task, samples = walked
    index = next(i for i, s in enumerate(samples) if s["joints"]["door_hinge"][0] > 0) + 1
    creep = []
    for n in range(12):
        sample = later(samples, n, index=index, door_hinge=samples[index]["joints"]["door_hinge"][0]
                       + n * 1e-6)
        sample["roots"]["actor"]["translation"][0] += n * 0.005
        creep.append(sample)
    creep[0]["t"] = 0
    run = verifier._Run(BODY, scene, task, {"samples": creep})
    run.holds = lambda pose, angles, node, hand: (hand == "r", "held", 0.0, 0.0)
    run.door_motion()
    assert run.found["door_motion"][:2] == ("fail", "moved_without_a_grip")


def test_reaching_through_a_screen_is_not_within_reach(walked):
    scene, task, samples = walked
    handle = site(scene, "handle.grip")

    def screen(data):
        add_node(data, "screen", (3.0, 2.6, 0.01), (handle[0], 1.3, handle[2] + 0.17))

    closed = [s for s in samples if s["joints"]["door_hinge"][0] == 0]
    found = checks(edited(scene, screen), task, closed)
    assert status(found, "step:approach") == ("unknown", "reach_blocked")


# cases the last review found, each of which now reads unknown


def test_an_object_that_did_not_follow_the_hand_is_not_taken(walked):
    scene, task, samples = walked
    index = grasped(samples)
    stayed, opened = copy.deepcopy(samples), copy.deepcopy(samples)
    for sample in stayed[index:]:
        sample["objects"]["cup"] = samples[index]["objects"]["cup"]
    for sample in opened[index + 1:]:
        sample["joints"]["actor/r_grip"] = [0.09]
    for motion in (stayed, opened):
        assert checks(scene, task, motion)["step:take"]["status"] != "pass"


def opening(task, **changes):
    step = next(s for s in task.steps if s.id == "open").model_copy(
        update={"after": (), **changes})
    return task.model_copy(update={"steps": (step,), "witness_order": ("open",),
                                   "goals": ("door.open",), "invariants": ()})


def test_a_door_nobody_was_holding_was_not_opened(walked):
    scene, task, samples = walked
    found = checks(scene, opening(task), [samples[0], later(samples, 3, door_hinge=1.5)])
    assert found["step:open"]["status"] != "pass" and found["goals"]["status"] != "pass"


def test_a_handle_that_is_not_on_the_door_shows_nothing(walked):
    scene, task, samples = walked
    run = verifier._Run(BODY, scene, task, {"samples": samples[:1]})
    point, turn = run.grip(run.poses[0], "l")
    width = run.poses[0]["l_grip"] - 0.0005
    place = np.eye(4)
    place[:3, :3] = np.column_stack((turn[:, 0], turn[:, 2], np.cross(turn[:, 0], turn[:, 2])))
    place[:3, 3] = point

    def post(data):
        add_node(data, "post", (width, 0.05, 0.03), (0, 0, 0))
        node(data, "post")["roles"] = ["graspable"]
        box(data, "post/b", (width, 0.05, 0.03), place)

    found = checks(edited(scene, post), opening(task, via="post"),
                   [samples[0], later(samples, 3, door_hinge=1.5)])
    assert found["door_motion"]["status"] != "pass"
    assert found["step:open"]["status"] != "pass" and found["goals"]["status"] != "pass"


def test_nothing_passes_for_an_actor_the_record_does_not_move(walked):
    scene, task, samples = walked
    helper = task.actors[0].model_copy(update={"id": "helper"})
    theirs = task.model_copy(update={
        "actors": (*task.actors, helper), "goals": ("helper.holding_cup", "helper.at_entry"),
        "steps": tuple(s.model_copy(update={"actor": "helper"}) if s.id == "take" else s
                       for s in task.steps)})
    found = checks(scene, theirs, samples)
    assert found["step:take"]["status"] != "pass"
    assert status(found, "goals") == ("unknown", "not_shown:helper.holding_cup,helper.at_entry")


def test_an_object_whose_support_is_carried_away_is_not_judged(walked):
    scene, task, samples = walked

    def tray(data):
        add_node(data, "tray", (0.05, 0.02, 0.05), (2.0, 1.0, 2.0))
        node(data, "tray")["roles"] = ["graspable", "rests"]
        cup = node(data, "cup")
        cup["parent"], cup["dependencies"] = "tray", ["tray"]

    moved = edited(scene, tray)
    take = next(s for s in task.steps if s.id == "take")
    both = task.model_copy(update={"steps": (*task.steps, take.model_copy(
        update={"id": "take_tray", "target": "tray", "after": ()}))})
    index = grasped(samples)
    part = copy.deepcopy(samples[:index + 1])
    rest = verifier.world_transforms(moved)
    part[-1]["objects"] = {name: {"translation": rest[name][:3, 3].tolist(),
                                  "rotation": planner._quaternion(rest[name][:3, :3])}
                           for name in ("tray", "cup")}
    run = verifier._Run(BODY, moved, both, {"samples": part})
    assert run.grips["cup"] is None


def test_a_load_that_is_not_modelled_has_no_grip_force_verdict(walked):
    scene, task, samples = walked
    strong = reduced.human(30.0)

    def loaded(data):
        node(data, "cup")["parameters"].update(mass_kg=0.1, friction=0.5)
        add_node(data, "lid", (0.02, 0.01, 0.02), (0, 0.2, 0), parent="cup")
        node(data, "lid")["parameters"] = {"mass_kg": 50.0}

    def negative(data):
        node(data, "cup")["parameters"].update(mass_kg=-5.0, friction=0.5)

    for change in (loaded, negative):
        found = checks(edited(scene, change), task, samples, record=strong)
        assert found["grasp_force"]["status"] == "unknown", change.__name__


def test_a_grip_well_off_square_is_unknown(walked):
    for tilt in (0.3, -0.6, 0.77):
        assert held_box(walked, (0.06, 0.1, 0.05), (0, 0, 0), tilt)[0] is None, tilt


def test_a_hand_over_on_a_moving_door_is_unknown(walked):
    scene, task, samples = walked
    index = next(i for i, s in enumerate(samples) if s["joints"]["door_hinge"][0] > 0) + 1
    creep = []
    for n in range(12):
        sample = later(samples, n, index=index,
                       door_hinge=samples[index]["joints"]["door_hinge"][0] + n * 1e-6)
        sample["roots"]["actor"]["translation"][0] += n * 0.005
        creep.append(sample)
    creep[0]["t"] = 0
    run = verifier._Run(BODY, scene, task, {"samples": creep})
    run.holds = lambda *a: (True, "held", 0.0, 0.0)
    run.door_motion()
    assert run.found["door_motion"][:2] == ("unknown", "hand_changed_on_a_moving_handle")


# records of state


def test_a_door_past_its_limit_is_reported_as_such(walked):
    scene, task, samples = walked
    found = checks(scene, task, [samples[0], later(samples, 3, door_hinge=2.5)])
    assert status(found, "joint_limits")[0] == "fail"


def test_an_object_on_an_opened_door_is_where_the_door_put_it(walked):
    scene, task, samples = walked

    def on_the_door(data):
        cup = node(data, "cup")
        cup["parent"], cup["dependencies"] = "door", ["door"]
        cup["local"]["translation"] = [0.1, 0.2, -0.15]

    moved = edited(scene, on_the_door)
    index = next(i for i, s in enumerate(samples) if s["joints"]["door_hinge"][0] > 0.3)
    joints = {n: samples[index]["joints"][n][0] for n in ("door_hinge", "appliance_hinge")}
    matrix = verifier.world_transforms(moved, joints)["cup"]
    part = copy.deepcopy(samples[:index + 1])
    part[-1]["objects"] = {"cup": {"translation": matrix[:3, 3].tolist(),
                                   "rotation": planner._quaternion(matrix[:3, :3])}}
    found = checks(moved, task, part)
    assert found["object_motion"]["reason"] != "moved_before_grasp"


def test_a_door_that_starts_ajar_is_swept_from_where_it_starts(walked):
    scene, task, samples = walked
    moving = [copy.deepcopy(s) for s in samples[:grasped(samples)]
              if s["joints"]["door_hinge"][0] >= 0.3][:20]
    begin, angle = moving[0]["t"], moving[0]["joints"]["door_hinge"][0]
    for sample in moving:
        sample["t"] -= begin

    def ajar(data):
        next(j for j in data["scene"]["joints"] if j["id"] == "door_hinge")["initial"] = angle

    found = checks(edited(scene, ajar), task, moving)
    assert found["door_motion"]["status"] == found["collision"]["status"] == "pass"


def test_a_joint_cannot_wrap_and_an_unposed_place_is_unknown(walked):
    scene, task, samples = walked
    turned = later(samples, 1, actor__r_elbow=samples[0]["joints"]["actor/r_elbow"][0] + 2 * np.pi)
    assert status(checks(scene, task, [samples[0], turned]), "speed") == ("fail", "joint_speed")
    elsewhere = task.model_copy(update={"initial": task.initial + ("actor.at_table",)})
    assert status(checks(scene, elsewhere, samples[:1]), "initial_state") == \
        ("unknown", "place_has_no_pose")


# the record


@pytest.fixture(scope="module")
def outcome():
    return run_trial(KITCHEN)


def resealed(o):
    """Recite an edited outcome the way a forger with this code would."""
    ref = outcome_reference(
        o["trial_key"], o["status"],
        [Check.model_validate_json(json.dumps(c)) for c in o["checks"]],
        [Attempt.model_validate_json(json.dumps(a)) for a in o["attempts"]], reasons=o["reasons"])
    o["checks"] = [{**c, "evidence": ref} for c in o["checks"]]
    return o


def test_every_stance_and_hand_is_recorded_and_none_can_be_left_out(outcome):
    assert [a["strategy"] for a in outcome["attempts"]] == ["step/r", "step/l"]
    assert recheck(KITCHEN, outcome)["integrity"] == "valid"
    forged = copy.deepcopy(outcome)
    del forged["attempts"][1]
    with pytest.raises(ValueError, match="2 attempts"):
        recheck(KITCHEN, resealed(forged))


def test_attempt_reasons_come_from_the_checks_not_from_the_planner(outcome):
    assert not any("planner" in r for r in outcome["reasons"])
    forged = copy.deepcopy(outcome)
    forged["attempts"][1]["reasons"] = ["planner:open:proved_impossible_for_everyone"]
    with pytest.raises(ValueError, match="does not reproduce"):
        recheck(KITCHEN, resealed(forged))


def test_a_motion_that_cannot_be_read_is_rejected(outcome):
    forged = copy.deepcopy(outcome)
    del forged["attempts"][0]["trajectory"]["samples"][0]["joints"]["actor/r_grip"]
    with pytest.raises(ValueError, match="not a readable motion"):
        recheck(KITCHEN, resealed(forged))


def test_a_violation_outranks_more_steps_and_a_failed_grip_is_not_one():
    def attempt(*found):
        return {"checks": [{"predicate": p, "status": s} for p, s in found]}

    walked_into = attempt(("step:a", "pass"), ("collision", "fail"))
    stood_still = attempt(("step:a", "unknown"))
    reached = attempt(("step:a", "pass"), ("grip:b", "fail"), ("step:b", "fail"))
    assert records._score(stood_still) > records._score(walked_into)
    assert records._score(reached) > records._score(stood_still)


def test_bad_inputs_are_refused_before_planning(tmp_path):
    for grip in (-5.0, 0, True):
        with pytest.raises(ValueError, match="grip force"):
            records._Trial(KITCHEN, "base", "standing", ("step",), None, grip, 0)
    spec = json.loads(KITCHEN.read_text())
    next(p for p in spec["policies"] if p["id"] == "standing")["strategies"] = ["lean"]
    narrowed = tmp_path / "narrowed.json"
    narrowed.write_text(json.dumps(spec))
    run = records._Trial(narrowed, "base", "standing", ("step",), None, None, 0)
    assert run.strategies == [] and \
        run.unsupported == ["policy_restricting_motion_not_implemented"]


def test_an_existing_output_is_refused_before_planning(tmp_path):
    from cli.main import main

    existing = tmp_path / "outcome.json"
    existing.write_text("{}")
    with pytest.raises(SystemExit) as stopped:
        main(["trial", str(KITCHEN), "--output", str(existing)])
    assert stopped.value.code != 0 and existing.read_text() == "{}"
