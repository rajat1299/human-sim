"""Failing examples for schema requests to Codex, which owns contracts/.

Strict xfail: once a request is met this turns red, so the matching code gets written.
"""
import json

import pytest

from contracts import Trajectory

TRAJECTORY = {
    "schema": "human-sim.trajectory.v1", "trial_key": "request-example",
    "samples": [{"t": 0.0, "roots": {"actor": {"translation": [0.0, 0.0, 0.0],
                                               "rotation": [0.0, 0.0, 0.0, 1.0]}}}],
}


def test_example_without_the_request_is_valid():
    Trajectory.model_validate_json(json.dumps(TRAJECTORY))


@pytest.mark.xfail(strict=True, reason="schema request: Sample has no world-space landmarks")
def test_sample_carries_landmarks():
    """Locked evaluation compares predicted and measured wrist positions over time.

    A v1 Sample has roots and joint values only, so the wrist cannot be read without
    rerunning the producer's kinematics.
    """
    request = json.loads(json.dumps(TRAJECTORY))
    request["samples"][0]["landmarks"] = {"actor/right_wrist": [0.0, 1.0, 0.0]}
    Trajectory.model_validate_json(json.dumps(request))
