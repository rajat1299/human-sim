import os

import numpy as np
import pytest

from engine.humans import BodyModel, Capacity, Chair, Cohort, capacity_status
from engine.population import calibration, paired_probe, weighted_stats


@pytest.fixture(scope="module")
def model():
    if not os.getenv("HS_GNM_WEIGHTS"):
        pytest.skip("set HS_GNM_WEIGHTS and provide pinned GNM source")
    return BodyModel.load(os.environ["HS_GNM_WEIGHTS"])


def test_refuse_corrupt_weights(tmp_path):
    path = tmp_path / "invalid"
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        BodyModel.load(path)


def test_sampling_and_offline_replay(model, tmp_path):
    cohort = model.sample(16, 3)
    np.testing.assert_array_equal(cohort.coefficients, model.sample(16, 3).coefficients)
    np.testing.assert_allclose(cohort.coefficients[:, model.regions["skel"]],
                               cohort.latents @ model.rig.skeletal_pca_mapping)
    assert np.ptp(model.bind(cohort.coefficients)["head"][:, 1]) > .01
    path = tmp_path / "cohort.npz"
    cohort.save(path)
    np.testing.assert_array_equal(cohort.coefficients, Cohort.read(path).coefficients)
    with pytest.raises(FileExistsError):
        cohort.save(path)


def test_pose_and_surface(model):
    neutral = np.zeros(model.rig.identity_dim)
    bind = model.bind(neutral)
    rest = model.pose(neutral, surface=True)
    for name, point in bind.items():
        np.testing.assert_allclose(rest.landmarks[name], point, atol=1e-6)
    assert abs(rest.vertices[:, 1].min()) < .001
    assert 1.70 < rest.vertices[:, 1].max() < 1.72
    assert bind["right_arm"][0] > 0 > bind["left_arm"][0]
    bent = model.pose(neutral, {"right_elbow": [.5, .2, .3]}, surface=True)
    np.testing.assert_allclose(bent.landmarks["left_hand"], bind["left_hand"], atol=1e-6)
    assert np.linalg.norm(bent.landmarks["right_hand"] - bind["right_hand"]) > .01
    assert np.max(np.abs(rest.vertices - bent.vertices)) > .01
    def length(points):
        return np.linalg.norm(points["right_hand"] - points["right_elbow"])
    assert length(bent.landmarks) == pytest.approx(length(bind), abs=1e-6)
    residual = neutral.copy()
    residual[model.regions["body"][0]] = 1
    shaped = model.pose(residual, surface=True)
    np.testing.assert_allclose(shaped.landmarks["right_elbow"], bind["right_elbow"], atol=1e-6)
    assert np.max(np.abs(shaped.vertices - rest.vertices)) > .001


def test_registered_landmark_fit(model):
    actual = model.bind(model.sample(1, 42).coefficients[0])
    subset = {key: actual[key] for key in ("hips", "right_arm", "right_elbow", "right_hand")}
    _, errors = model.fit_landmarks(subset)
    assert max(errors.values()) < .003


def test_weighted_holdout():
    values = [[0., 0.], [2., 4.]]
    stats = weighted_stats(values, [1, 3])
    np.testing.assert_allclose(stats["covariance"], [[.75, 1.5], [1.5, 3]])
    assert stats["effective_size"] == pytest.approx(1.6)
    np.testing.assert_allclose(stats["correlation"], np.ones((2, 2)))
    delta = calibration(values, [1, 3], values, [1, 1])
    np.testing.assert_allclose(delta["mean"], [.5, 1.])
    with pytest.raises(ValueError):
        weighted_stats(values, [1, -1])


def test_annulus():
    points = {"right_arm": np.zeros((1, 3)), "right_elbow": np.array([[2, 0, 0]]),
              "right_hand": np.array([[3, 0, 0]])}
    np.testing.assert_allclose(paired_probe(points, [[0,0,0], [2,0,0], [4,0,0]]), [[-1,1,-1]])


def test_missing_capacity_and_boundary():
    profile = {"grip": Capacity(15, 1, "N", "fixture", "static")}
    assert capacity_status(profile, "lift", 5, "N", "static") == "unknown"
    assert capacity_status(profile, "grip", 5, "N", "moving") == "unknown"
    assert [capacity_status(profile, "grip", d, "N", "static") for d in (10, 15, 20)] == [
        "pass", "unknown", "fail"]


def test_chair():
    powered = Chair("powered", .6, .9, .25, .25, .5)
    manual = Chair("manual", .6, .9, .25, .25, .5)
    assert powered.footprint(np.pi / 2)[0] == pytest.approx(1.15)
    settings = dict(brakes=False, seated=True, transfer_allowed=False, handrim_contact=False,
                    tolerance_m=1e-6)
    assert powered.motion_status(1, 0, 0, [4, 4], **settings) == "pass"
    assert manual.motion_status(1, 0, 0, [4, 4], **settings) == "fail"
    assert powered.motion_status(1, .1, 0, [4, 4], **settings) == "fail"
    assert powered.motion_status(1, 0, 0, [4, 4], **(settings | {"brakes": True})) == "fail"
    assert powered.motion_status(1, 0, 0, [4, 4], **(settings | {"seated": False})) == "fail"
