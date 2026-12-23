"""Failing examples for schema requests to Codex, which owns contracts/.

Strict xfail: once a record appears this turns red, so the matching acceptance and
measurement code gets written instead of forgotten.
"""
import pytest

import contracts


@pytest.mark.xfail(strict=True, reason="schema request: record not in contracts/ yet")
@pytest.mark.parametrize("record", ["Scene", "Trial", "Trajectory", "Check", "Outcome", "Patch"])
def test_contract_publishes(record):
    getattr(contracts, record)
