import hashlib
import json

import pytest
from pydantic import ValidationError

from contracts import Trial
from contracts.provenance import make_trial


def inputs():
    return dict(
        scene="kitchen", task="serve", humans=["a"], policy="stand",
        uncertainty_draw={"mu": 0.3}, seeds={"cohort": 123}, solver_config={"budget": 64},
        validation_scope="full_task", scene_revision="a" * 64, base_scene_revision="b" * 64,
        asset_hashes={"scene": "a" * 64, "task": "c" * 64, "humans": {"a": "d" * 64}},
        edits={"shelf.top_y": 1.5}, nuisance="friction", fidelity="detailed", design="lower",
        cohort="holdout", draw=0, weight=1., cluster="a", groups=["policy=stand"],
        input_digest="e" * 64,
    )


def test_key_is_sha256_of_all_normalized_fields_except_itself():
    trial = make_trial(**inputs())
    record = json.loads(trial.model_dump_json())
    key = record.pop("trial_key")
    payload = json.dumps(record, separators=(",", ":"), sort_keys=True).encode()
    assert key == hashlib.sha256(payload).hexdigest()
    assert make_trial(**dict(reversed(record.items()))).trial_key == key
    for field, value in [("edits", {"shelf.top_y": 1.6}), ("draw", 1),
                         ("nuisance", "load"), ("solver_config", {"budget": 65}),
                         ("uncertainty_draw", {"mu": 0.4}), ("cohort", "search")]:
        with pytest.raises(ValidationError):
            Trial.model_validate_json(json.dumps({**record, field: value, "trial_key": key}))


@pytest.mark.parametrize("field,value", [
    ("scene", "bad"), ("scene", "c" * 64), ("task", "A" * 64),
    ("humans", {}), ("humans", {"a": "a" * 64, "other": "b" * 64}), ("extra", None),
])
def test_asset_keys_and_digests_are_fixed(field, value):
    data = inputs()
    data["asset_hashes"][field] = value
    with pytest.raises(ValidationError):
        make_trial(**data)
