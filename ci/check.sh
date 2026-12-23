#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -f studio/package-lock.json ]; then
    (cd studio && npm ci && npm run check && npm run build)
fi
if [ -d world/tests ]; then
    uv run --locked --extra ifc python -m pytest
else
    uv run --locked python -m pytest
fi
uv run --locked python docs/human-sim/oracle.py | diff -u docs/human-sim/expected.json -
if [ -f tests/browser/package-lock.json ]; then
    (cd tests/browser && npm ci && npx playwright install chromium && npm test)
fi
