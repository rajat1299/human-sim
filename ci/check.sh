#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
uv run --locked python -m pytest
uv run --locked python docs/human-sim/oracle.py | diff -u docs/human-sim/expected.json -
