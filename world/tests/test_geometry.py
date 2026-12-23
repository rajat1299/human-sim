import numpy as np
import pytest

from world import geometry as g
from world.frames import axis_angle, check_rigid, pose, quat_to_rotation, rotation_to_quat


def test_distances_match_closed_form():
    unit = g.box(pose(), (1, 1, 1))
    assert g.distance(unit, g.box(pose((1.5, 0, 0)), (1, 1, 1))) == pytest.approx(0.5)
    assert g.distance(unit, g.box(pose((0.9, 0, 0)), (1, 1, 1))) == pytest.approx(-0.1)
    assert g.distance(unit, g.sphere((1, 1, 1), 0.1)) == pytest.approx(np.sqrt(3) / 2 - 0.1)
    assert g.distance(g.capsule((0, 0, 0), (1, 0, 0), 0.1),
                      g.capsule((0.5, 1, -1), (0.5, 1, 1), 0.2)) == pytest.approx(0.7)
    assert g.distance(g.cylinder(pose(), 0.1, 1), g.sphere((1, 0, 0), 0.1)) == pytest.approx(0.8)
    # signed: a ball overlapping a face reports its penetration
    assert g.distance(unit, g.sphere((0.55, 0, 0), 0.1)) == pytest.approx(-0.05)


def test_random_sphere_to_rotated_box():
    rng = np.random.default_rng(7)
    for _ in range(300):
        rotation = axis_angle(rng.normal(size=3), rng.uniform(0, 3))
        center, size = rng.uniform(-1, 1, 3), rng.uniform(0.01, 1, 3)
        point = rng.uniform(-2, 2, 3)
        local = rotation.T @ (point - center)
        outside = np.linalg.norm(local - np.clip(local, -size / 2, size / 2))
        got = g.distance(g.box(pose(center, rotation), size), g.sphere(point, 0))
        assert got == pytest.approx(outside, abs=1e-7)


def test_thin_obstacle_crossed_between_samples():
    plate = g.static(g.box(pose((0.3137, 0, 0)), (0.001, 1, 1)))
    ball = g.sphere((0, 0, 0), 0.01)
    motion = g.rigid(ball, pose((-1, 0, 0)), pose((1, 0, 0)))
    for t in (0, 1):
        assert g.distance(motion.at(t), plate.at(t)) > 0
    result = g.sweep(motion, plate)
    assert result.status == "hit"
    assert -1 + 2 * result.time == pytest.approx(0.3137 - 0.0005 - 0.01, abs=1e-3)


def test_swinging_door_with_clear_endpoints():
    door = g.box(pose((0.5, 0, 0)), (1, 1, 0.02))
    post = g.static(g.box(pose((0.6, 0, -0.6)), (0.05, 1, 0.05)))
    swing = g.hinge(door, (0, 0, 0), (0, 1, 0), 0, np.pi / 2)
    assert g.distance(swing.at(0), post.at(0)) > 0 and g.distance(swing.at(1), post.at(1)) > 0
    assert g.sweep(swing, post).status == "hit"
    far = g.static(g.box(pose((1.3, 0, -1.3)), (0.05, 1, 0.05)))
    assert g.sweep(swing, far).status == "clear"


def test_unbounded_proxy_error_is_unknown_not_a_verdict():
    wall = g.static(g.box(pose((0.1, 0, 0)), (0.02, 1, 1)))
    rough = g.static(g.sphere((0, 0, 0), 0.085, error=0.02))
    assert g.sweep(rough, wall).status == "unknown"
    assert g.sweep(g.static(g.sphere((0, 0, 0), 0.085)), wall).status == "clear"
    assert g.sweep(rough, wall, budget=0).reason == "budget_exhausted"


def test_allowed_contact_window_and_depth():
    handle = g.static(g.box(pose(), (0.02, 0.2, 0.02)))
    hand = g.rigid(g.sphere((0, 0, 0), 0.04), pose((0.2, 0, 0)), pose((0.048, 0, 0)))
    assert g.sweep(hand, handle).status == "hit"
    assert g.sweep(hand, handle, windows=[g.Window(0.5, 1, 0.005)]).status == "clear"
    too_deep = g.rigid(g.sphere((0, 0, 0), 0.04), pose((0.2, 0, 0)), pose((0.03, 0, 0)))
    assert g.sweep(too_deep, handle, windows=[g.Window(0.5, 1, 0.005)]).status == "hit"
    early = g.sweep(hand, handle, windows=[g.Window(0.99, 1, 0.005)])
    assert early.status == "hit" and early.time < 0.99


def test_deforming_surface_between_clear_frames():
    cube = g.box(pose(), (0.02, 0.02, 0.02)).points
    frames = np.stack([cube - (0.5, 0, 0), cube + (0.5, 0, 0)])
    wall = g.static(g.box(pose(), (0.002, 1, 1)))
    assert g.sweep(g.deforming(frames, convex=True), wall).status == "hit"
    assert g.sweep(g.deforming(frames), wall).status == "unknown"


def test_bvh_matches_brute_force():
    rng = np.random.default_rng(3)
    triangles = rng.uniform(-1, 1, (200, 1, 3)) + rng.uniform(-0.2, 0.2, (200, 3, 3))
    tree = g.BVH(triangles)
    for _ in range(100):
        origin, direction = rng.uniform(-2, 2, 3), rng.normal(size=3)
        brute = g._ray_triangles(origin, direction, triangles)
        brute = np.where(brute > 1e-9, brute, np.inf)
        hit = tree.raycast(origin, direction)
        assert (hit is None) == np.isinf(brute.min())
        if hit:
            assert hit[0] == pytest.approx(brute.min())


def test_parallel_and_tangent_rays():
    triangle = [[(0, 0, 0), (1, 0, 0), (0, 1, 0)]]
    tree = g.BVH(triangle)
    assert tree.raycast((0, 0, 1), (1, 0, 0)) is None
    assert tree.raycast((0.25, 0.25, 1), (0, 0, -1))[0] == pytest.approx(1)


def test_frame_round_trips_and_rejections():
    rng = np.random.default_rng(11)
    for angle in (0, 1e-10, 1.0, np.pi - 1e-9, np.pi, *rng.uniform(0, np.pi, 50)):
        rotation = axis_angle(rng.normal(size=3), angle)
        assert np.allclose(quat_to_rotation(rotation_to_quat(rotation)), rotation, atol=1e-7)
    for bad in (np.diag([2, 1, 1, 1]), np.diag([-1, 1, 1, 1]), pose((np.nan, 0, 0))):
        with pytest.raises(ValueError):
            check_rigid(bad)


@pytest.mark.parametrize("hand", [g.box(pose(), (0.08, 0.08, 0.08)),
                                  g.capsule((0, -0.02, 0), (0, 0.02, 0), 0.004)])
def test_contact_window_never_lets_a_proxy_pass_through(hand):
    handle = g.static(g.box(pose(), (0.02, 0.2, 0.02)))
    through = g.rigid(hand, pose((0.2, 0, 0)), pose((-0.2, 0, 0)))
    assert g.sweep(through, handle, windows=[g.Window(0, 1, 0.005)]).status != "clear"
    assert g.sweep(through, handle, windows=[g.Window(0, 1, 0.0)]).status == "hit"


def test_penetration_depth_is_signed():
    a = g.box(pose(), (1, 1, 1))
    assert g.distance(a, g.box(pose((0.99, 0, 0)), (1, 1, 1))) == pytest.approx(-0.01)
    assert g.distance(a, g.capsule((0, -0.2, 0), (0, 0.2, 0), 0.1)) == pytest.approx(-0.6)
    slab = g.box(pose(), (6, 0.02, 6))
    assert g.distance(slab, g.box(pose((0, 0.01999, 0)), (6, 0.02, 6))) == pytest.approx(-1e-5)


def test_concave_deforming_surface_is_not_a_proven_hit():
    u = np.array([(x, y, z) for x, y in ((-.3, 0), (-.2, .3), (.2, .3), (.3, 0))
                  for z in (-.05, .05)])
    assert g.sweep(g.deforming(np.stack([u, u])), g.static(g.sphere((0, 0.2, 0), 0.02))
                   ).status == "unknown"


@pytest.mark.parametrize("sheet", [0.0008, 0.001, 0.002])
def test_no_floor_lets_a_proxy_through_a_thin_sheet(sheet):
    panel = g.static(g.box(pose(), (1, 1, sheet)))
    ball = g.rigid(g.sphere((0, 0, 0), 0.005), pose((0, 0, 0.2)), pose((0, 0, -0.2)))
    assert g.sweep(ball, panel, windows=[g.Window(0, 1, 0.006)]).status != "clear"
    slider = g.slide(g.box(pose((-0.2, 0, 0)), (0.1, 0.1, sheet)), (1, 0, 0), 0, 0.4)
    in_the_way = g.static(g.box(pose(), (0.05, 0.1, sheet)))
    assert g.sweep(slider, in_the_way, -0.001).status != "clear"


def test_cylinder_depth_bound_is_not_a_proof():
    peg = g.cylinder(pose(), 0.035, 0.1)
    assert g.distance(g.eroded(peg, 0.001), g.box(pose((0.0849, 0, 0)), (0.1, 0.1, 0.1))) > 0
    assert g.distance(g.eroded(peg, 0.001), g.box(pose((0.08, 0, 0)), (0.1, 0.1, 0.1))) < 0


@pytest.mark.parametrize("size,panel,allowance", [((0.10, 0.08, 0.008), 0.003, 0.006),
                                                  ((0.18, 0.09, 0.02), 0.018, 0.020)])
def test_oblique_plate_without_faces_cannot_use_an_allowance_to_pass(size, panel, allowance):
    turned = pose(rotation=axis_angle((0, 1, 0), .5) @ axis_angle((1, 0, 0), .3))
    normal = turned[:3, 2]
    wall = g.static(g.box(turned, (1, 1, panel)))
    corners = g.box(turned, size).points
    frames = np.stack([corners - 0.3 * normal, corners + 0.3 * normal])
    window = [g.Window(0, 1, allowance)]
    for motion in (g.deforming(frames, convex=True),
                   g.rigid(g.hull(corners), pose(-0.3 * normal), pose(0.3 * normal))):
        assert g.sweep(motion, wall, windows=window).status != "clear"


def test_width_is_never_overstated():
    rng = np.random.default_rng(17)
    for _ in range(100):
        points = rng.uniform(-1, 1, (8, 3))
        assert g.inradius(g.hull(points)) == 0
    box = g.box(pose(rotation=axis_angle((1, 1, 1), 1)), (0.2, 0.1, 0.02))
    assert g.inradius(box) == pytest.approx(0.01)
