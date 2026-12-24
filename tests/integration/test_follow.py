"""The motion search: its closed-form arm, its batched clearance, and two whole plans.

The GNM test needs `HS_GNM_WEIGHTS` and skips without them.
"""
import json
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from engine.humans import reduced
from engine.motion import articulated as planner
from engine.motion import follow
from engine.verify import articulated as verifier
from runtime.trial import _body, _entry, prepare
from world import geometry as g
from world.records import CompiledScene

STUDY = Path(__file__).resolve().parents[2] / "studies/scenarios/kitchen_retrieve.json"


@pytest.fixture(scope="module")
def kitchen():
    _, scene, task, _ = prepare(STUDY)
    return scene, task


def postures(hand, count=4000, seed=1, point=(0.1, 1.3, 0.2)):
    """Random hands and places to stand around a point, and the postures that reach it."""
    body, rng = reduced.SYNTHETIC, np.random.default_rng(seed)
    point = np.array(point)
    reach = follow.Reach(body, hand, planner.rest(body), rng, lambda angle: (point, 0.3),
                         None, None)
    layer = follow.Layer(0.0, 0.05, back=0.03, lift=0.01)
    rows = np.zeros((count, 9))
    low = (-1.4, -0.15, -0.04, -0.7, 0.1, -1.5, 0.0, -3.1, 0)  # about the point, in x and z
    high = (1.4, 0.15, 0.04, 0.7, 0.9, 2.1, 0.8, 3.1, 4)
    rows[:] = rng.uniform(low, high, (count, 9))
    rows[:, [follow.X, follow.Z]] += point[[0, 2]]
    rows[:, follow.BRANCH] = np.floor(rows[:, follow.BRANCH])
    q, ok = reach.postures(rows, layer)
    return reach, layer, rows[ok], q[ok]


@pytest.mark.parametrize("hand", ["r", "l"])
def test_the_closed_form_arm_puts_the_hand_exactly_where_asked(hand):
    reach, layer, rows, q = postures(hand, 20000)
    assert len(rows) > 100 and set(rows[:, follow.BRANCH]) == {0, 1, 2, 3}
    grip, rotation = reach.hands(rows, layer)
    low, high = planner.limits(reduced.SYNTHETIC).T
    for i in range(len(rows)):
        frame = planner.frames(reduced.SYNTHETIC, q[i])[f"{hand}_wdev"]
        assert np.allclose(planner.grip_frame(reduced.SYNTHETIC, q[i], hand)[0], grip[i], atol=1e-9)
        assert np.allclose(frame[:3, :3], rotation[i], atol=1e-9)
        assert np.all(q[i, 3:] >= low - 1e-12) and np.all(q[i, 3:] <= high + 1e-12)


def test_what_is_carried_comes_straight_out_of_the_face():
    """Backing out along a turned hand left the cup still inside the cabinet."""
    reach, _, rows, _ = postures("r")
    grips = [reach.hands(rows, follow.Layer(0.0, 0.05, back=back, level=True))[0]
             for back in (0.0, 0.2)]
    out = 0.2 * np.array((np.sin(0.3), 0.0, np.cos(0.3)))  # the face of `postures` is turned 0.3
    assert np.abs(rows[:, follow.PHI]).max() > 1 and np.allclose(grips[1] - grips[0], out)


def agrees(q, colliders, centres):
    """Batched clearance against the exact distances, with a cup at `centres` in the right hand.
    Returns how many postures were clear, how many overlapped something, and how many of those
    overlapped a collider and nothing of their own."""
    body, radius, half, reach = reduced.SYNTHETIC, 0.035, 0.05, 0.3
    mine = {f"r_{part}" for part in follow.HAND_PARTS}
    found = follow.clearance(body, q, follow.Room(colliders), held=(centres, radius, half),
                             hand="r", reach=reach)
    apart = overlapping = into = 0
    for i in range(len(q)):
        parts = {link: shape for link, (_, shape) in planner.capsules(body, q[i]).items()}
        held = g.cylinder(np.array(((1, 0, 0, centres[i, 0]), (0, 1, 0, centres[i, 1]),
                                    (0, 0, 1, centres[i, 2]), (0, 0, 0, 1.0))), radius, 2 * half)
        exact = [g.distance(part, c.shape) - c.shape.error - follow.MARGIN
                 for part in parts.values() for c in colliders]
        exact += [g.distance(held, c.shape) - c.shape.error - follow.MARGIN for c in colliders]
        own = [g.distance(parts[a], parts[b]) - follow.SELF_MARGIN for a, b in body.self_pairs()]
        own += [g.distance(part, held) - (follow.NEAR if link == "r_fore" else follow.SELF_MARGIN)
                for link, part in parts.items() if link not in mine]
        into += min(exact, default=reach) < -follow.MARGIN and min(own) > 0
        exact = min(min(exact + own), reach)
        if exact > 0:
            apart += 1
            assert found[i] <= exact + 0.001 and found[i] >= exact - 0.001, i
        elif exact < -follow.MARGIN:  # overlapping: any depth will do, as long as it is seen
            overlapping += 1
            assert found[i] < 0, i
    return apart, overlapping, into


def scenery(scene):
    """The kitchen with its door part open, less the floor the legs stand on and the cup."""
    world = planner.World(scene, reduced.SYNTHETIC)
    return world.colliders({"door_hinge": 0.7}, ("cup", "floor"))


def test_batched_clearance_agrees_with_the_exact_distances(kitchen):
    scene, _ = kitchen
    body = reduced.SYNTHETIC
    rng = np.random.default_rng(3)
    q = np.tile(planner.rest(body), (60, 1))
    low, high = planner.limits(body).T
    q[:, 3:-2] = np.clip(q[:, 3:-2] + rng.uniform(-0.7, 0.7, q[:, 3:-2].shape), low[:-2], high[:-2])
    q[:, :3] = rng.uniform((-1.2, 0.5, -1.0), (1.2, 1.5, 1.0), (60, 3))
    centres = rng.uniform((-0.3, 1.5, 0.1), (0.3, 1.9, 0.6), (60, 3))  # a cup carried about
    apart = agrees(q, scenery(scene), centres)[0]
    assert 10 < apart < 55  # some clear, some touching


def test_batched_clearance_sees_the_round_things(kitchen):
    """Hands at the faucet and the handle bar, with nothing else there to be too close to."""
    scene, _ = kitchen
    round_ = [c for c in scenery(scene) if c.shape.disk]
    assert {c.node for c in round_} == {"faucet", "handle"}
    rng = np.random.default_rng(5)
    for c in round_:
        q = postures("r", point=c.shape.points.mean(0))[3][:30]
        q[:, :2] += rng.uniform(-0.05, 0.05, (len(q), 2))  # off the thing and into it
        apart, _, into = agrees(q, round_, np.full((len(q), 3), 5.0))  # the cup far off
        assert apart > 3 and into > 3, (c.node, apart, into)


def test_batched_clearance_sees_what_is_carried_against_the_body():
    body, rng = reduced.SYNTHETIC, np.random.default_rng(4)
    q = np.tile(planner.rest(body), (60, 1))
    links = [part for part in planner.capsules(body, q[0]).items() if not part[0].startswith("r_")]
    centres = np.empty((len(q), 3))
    for i in range(len(q)):
        _, (_, shape) = links[rng.integers(len(links))]
        turn = rng.uniform(0, 2 * np.pi)
        out = shape.radius + 0.035 + rng.uniform(-0.02, 0.02)
        centres[i] = shape.points.mean(0) + out * np.array((np.cos(turn), 0.0, np.sin(turn)))
    apart, overlapping, _ = agrees(q, [], centres)
    assert apart > 3 and overlapping > 10


def checks(scene, task, plan, body):
    motion = planner.trajectory(scene, plan["states"], "0" * 64, body)
    report = verifier.verify(body.human(), scene, task, motion, body)
    return {c["predicate"]: c["status"] for c in report["checks"]}


def only(task, *steps):
    return task.model_copy(update={
        "steps": tuple(s for s in task.steps if s.id in steps), "witness_order": steps,
        "goals": ("door.open",), "invariants": ()})


@pytest.mark.skipif(not os.environ.get("HS_GNM_WEIGHTS"), reason="no GNM weights")
def test_a_body_the_old_search_could_not_move_opens_the_door(kitchen):
    """Practice group (seed 777), body 0: no hand got the door past its first 0.04 rad."""
    scene, task = kitchen
    body = _body("gnm:777:0")
    task = only(task, "approach", "open")
    plan = planner.attempt(scene, task, _entry(scene, task), "l", False, 0, body)
    assert plan["failed"] is None and plan["completed"] == ["approach", "open"]
    found = checks(scene, task, plan, body)
    for name in ("collision", "self_collision", "door_motion", "speed", "joint_limits",
                 "step:open", "goals"):
        assert found[name] == "pass", name


def short_handed(fore_r):
    """`SYNTHETIC` with a hand of 80 mm, whose wrist is then 45 mm from the cup it holds, and
    forearms of radius `fore_r`."""
    body = reduced.SYNTHETIC
    capsules = tuple((*c[:4], fore_r) if c[0].endswith("_fore") else c for c in body.capsules)
    return replace(body, id="short-handed", grip=0.08, capsules=capsules)


@pytest.mark.parametrize("hand, fore_r", [("r", 0.043), ("l", 0.048)])
def test_a_short_hand_on_a_thick_arm_takes_the_cup(kitchen, hand, fore_r):
    """Held at the grip centre, the forearm's end would be 2 mm from the cup, or 3 mm inside."""
    scene, task = kitchen
    body = short_handed(fore_r)
    plan = planner.attempt(scene, task, _entry(scene, task), hand, False, 0, body)
    assert plan["failed"] is None and plan["completed"] == ["approach", "open", "take"]
    found = checks(scene, task, plan, body)
    for name in ("grasp_geometry", "object_motion", "collision", "self_collision", "step:take",
                 "goals"):
        assert found[name] == "pass", name
    # no grip force or cup mass is supplied here, and visibility is not modelled
    assert {name for name, status in found.items() if status != "pass"} \
        == {"grasp_force", "visibility"}


def test_a_forearm_too_thick_for_the_set_back_leaves_the_cup(kitchen):
    """15 mm inside the cup, where the pads only reach a few millimetres further."""
    scene, task = kitchen
    plan = planner.attempt(scene, task, _entry(scene, task), "r", False, 0, short_handed(0.06))
    assert plan["completed"] == ["approach", "open"] and plan["failed"][0] == "take"


def test_how_far_the_hand_is_off_straight_ahead():
    """Yaw 0 faces -z and yaw turns about +y; the angle is unsigned and wraps at pi."""
    point = np.array((0.4, 1.2, -0.3))
    reach = follow.Reach(reduced.SYNTHETIC, "r", planner.rest(reduced.SYNTHETIC), None,
                         lambda angle: (point, 0.0), None, None)
    # (bearing of the grip from the root, yaw, how far off), bearings counted as yaw is
    cases = np.array(((0, 0, 0), (0.3, 0.3, 0), (np.pi / 2, 0, np.pi / 2), (0.5, -0.2, 0.7),
                      (-0.5, 0.2, 0.7), (np.pi, 0, np.pi), (3.1, -3.1, 2 * np.pi - 6.2),
                      (-3.1, 3.1, 2 * np.pi - 6.2), (0.1, 2 * np.pi, 0.1)))
    bearing, yaw, off = cases.T
    paths = np.zeros((len(cases), 2, 9))
    paths[:, :, follow.X] = (point[0] + 0.5 * np.sin(bearing))[:, None]
    paths[:, :, follow.Z] = (point[2] + 0.5 * np.cos(bearing))[:, None]
    paths[:, :, follow.YAW] = yaw[:, None]
    layers = [follow.Layer(0.0, 0.05)] * 2
    assert np.allclose(reach.off_front(paths, layers), off)
    paths[0, 1, follow.YAW] = 1.0  # the most over the layers
    assert np.isclose(reach.off_front(paths, layers)[0], 1.0)


@pytest.mark.parametrize("front", [planner.FRONT, 0.0, np.inf])
def test_the_hand_is_kept_in_front_of_the_body_where_it_can_be(kitchen, monkeypatch, front):
    """The order is by comfort alone when no motion counts as in front (0), where one is still
    found, or every motion does (inf). This hand then swings the door well off to the side."""
    scene, task = kitchen
    preferred = front == planner.FRONT
    monkeypatch.setattr(planner, "FRONT", front)
    task = only(task, "approach", "open")
    body = reduced.SYNTHETIC
    plan = planner.attempt(scene, task, _entry(scene, task), "r", False)
    assert plan["failed"] is None and plan["completed"] == ["approach", "open"]
    off = []
    for before, state in zip(plan["states"], plan["states"][1:]):
        if state["angles"] != before["angles"]:  # while the door swings
            q = state["q"]
            to = planner.grip_frame(body, q, "r")[0][[0, 2]] - q[:2]
            ahead = -np.array((np.sin(q[2]), np.cos(q[2])))
            off.append(np.degrees(np.arccos(to @ ahead / np.linalg.norm(to))))
    assert off and (max(off) < 65 if preferred else max(off) > 70)


@pytest.mark.parametrize("initial, limits", [(1.8, (0.0, 1.8)), (1.5, (0.0, 1.5)),
                                             (0.0, (-1.6, 0.0))])
def test_a_door_with_nothing_to_swing_is_not_claimed_opened(kitchen, initial, limits):
    """Past the angle asked, at its limit short of it, and one whose limits are all below."""
    scene, task = kitchen
    data = scene.model_dump(mode="json", by_alias=True)
    for joint in data["scene"]["joints"]:
        joint["initial"], joint["limits"] = initial, list(limits)
    opened = CompiledScene.model_validate_json(json.dumps(data))
    plan = planner.attempt(opened, task, _entry(opened, task), "r", False)
    assert plan["completed"] == ["approach"] and plan["failed"][:2] == ("open", "nothing_to_swing")


def test_a_handle_behind_a_screen_stays_unresolved(kitchen):
    scene, task = kitchen
    data = scene.model_dump(mode="json", by_alias=True)
    screen = json.loads(json.dumps(next(n for n in data["scene"]["nodes"] if n["id"] == "table")))
    screen.update(id="screen", parent=None, collision=["screen/b"], render=[], sites={},
                  parameters={}, parameter_units={}, parameter_bounds={}, parameter_increments={},
                  parameter_choices={}, dependencies=[])
    screen["local"]["translation"] = [0.0, 0.0, 0.0]
    data["scene"]["nodes"].append(screen)
    box = json.loads(json.dumps(data["scene"]["assets"]["cup/body"]))
    where = np.eye(4)
    where[:3, 3] = 0.0, 1.3, 0.45  # a pane a few centimetres in front of the handle
    box.update(kind="box", size=[3.0, 2.6, 0.01], radius=None, height=None,
               transform=where.reshape(-1).tolist())
    data["scene"]["assets"]["screen/b"] = box
    data["assets"] = data["scene"]["assets"]
    data["sites"] = {n["id"]: n["sites"] for n in data["scene"]["nodes"] if n["sites"]}
    data["joint_kinds"] = {j["id"]: j["kind"] for j in data["scene"]["joints"]}
    screened = CompiledScene.model_validate_json(json.dumps(data))
    plan = planner.attempt(screened, task, _entry(screened, task), "r", False)
    assert plan["completed"] == ["approach"] and plan["failed"][0] == "open"
    assert plan["failed"][1] in ("unreachable", "path_blocked")
    assert all(state["angles"]["door_hinge"] == 0 for state in plan["states"])
    again = planner.attempt(screened, task, _entry(screened, task), "r", False)
    assert again["failed"] == plan["failed"] and len(again["states"]) == len(plan["states"])
