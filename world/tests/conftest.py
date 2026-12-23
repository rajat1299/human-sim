from pathlib import Path

import pytest

from contracts import Experiment, Fixture

DOCS = Path(__file__).resolve().parents[2] / "docs" / "human-sim"


@pytest.fixture(scope="session")
def experiment():
    return Experiment.model_validate_json((DOCS / "experiment.json").read_bytes())


@pytest.fixture(scope="session")
def diagnostic():
    return Fixture.model_validate_json((DOCS / "kitchen.json").read_bytes())
