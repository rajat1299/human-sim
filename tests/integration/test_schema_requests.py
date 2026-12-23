import json

import pytest
from pydantic import ValidationError

from contracts import Trajectory

TRAJECTORY = {
    "schema": "human-sim.trajectory.v1", "trial_key": "request-example",
    "samples": [{"t": 0.0, "roots": {"actor": {"translation": [0.0, 0.0, 0.0],
                                               "rotation": [0.0, 0.0, 0.0, 1.0]}}}],
}


def test_example_without_the_request_is_valid():
    Trajectory.model_validate_json(json.dumps(TRAJECTORY))


def test_sample_carries_landmarks():
    request = json.loads(json.dumps(TRAJECTORY))
    request["samples"][0]["landmarks"] = {"actor/right_wrist": [0.0, 1.0, 0.0]}
    record = Trajectory.model_validate_json(json.dumps(request))
    assert record.samples[0].landmarks["actor/right_wrist"] == (0.0, 1.0, 0.0)


@pytest.mark.parametrize("key", ["unknown/right_wrist", "right_wrist", "actor/"])
def test_landmarks_require_a_known_actor_and_site(key):
    request = json.loads(json.dumps(TRAJECTORY))
    request["samples"][0]["landmarks"] = {key: [0.0, 1.0, 0.0]}
    with pytest.raises(ValidationError):
        Trajectory.model_validate_json(json.dumps(request))
