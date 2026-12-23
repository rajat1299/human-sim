import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from studies.scenarios.load import load
from studies.scenarios.sourced import SOURCED, load_sourced, si

ROOT = Path(__file__).parents[3]
HANDOFF = ROOT / "studies/scenarios/shared_aisle_handoff.json"


def test_the_shipped_file_loads():
    data = load_sourced()
    assert data.records and {r.source for r in data.records} == set(data.sources)


def rejected(tmp_path, change, match):
    data = json.loads(SOURCED.read_text())
    change(data)
    path = tmp_path / "sourced.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValidationError, match=match):
        load_sourced(path)


def first(data, field):
    return next(r for r in data["records"] if field in r)


def edit(field, **changes):
    """Change the first shipped record that has `field`."""
    return lambda d: first(d, field).update(changes)


def around(field, low, high):
    """Set an interval as offsets from the value of the first record that has `field`."""
    def change(data):
        record = first(data, field)
        record[field] = [record["value"] + low, record["value"] + high]

    return change


def percentiles(p5, p50, p95):
    """The same for the percentiles, p50 included."""
    def change(data):
        record = first(data, "percentiles")
        v = record["value"]
        record["percentiles"] = {"p5": v + p5, "p50": v + p50, "p95": v + p95}

    return change


def blank_source(field):
    return lambda d: d["sources"]["tomkinson2024"].update({field: " "})


@pytest.mark.parametrize("change, match", [
    (edit("value", source="nobody"), "unknown source"),
    (lambda d: d["sources"].update(spare=d["sources"]["tomkinson2024"]), "unused source"),
    (blank_source("license"), "license"),
    (blank_source("citation"), "citation"),
    (blank_source("url"), "url"),
    (edit("value", conditions=""), "conditions"),
    (edit("value", locator=""), "locator"),
    (edit("sd", value=math.nan), "finite"),
    (edit("sd", value=math.inf), "finite"),
    (edit("sd", sd=-1.0), "sd"),
    (around("ci95", 1, -1), "ci95 must"),
    (around("ci95", 1, 2), "ci95 must"),
    (around("range", 1, -1), "range must"),
    (around("range", -2, -1), "range must"),
    (percentiles(0, 0, 1), "must increase"),
    (percentiles(-1, 0, 0), "must increase"),
    (percentiles(-1, 0.5, 1), "p50 must equal"),
    (edit("value", kind="guess"), "kind"),
    (edit("bound", bound="sideways"), "upper"),
    (edit("bound", kind="measurement"), "go together"),
    (edit("sd", kind="bound"), "go together"),
    (edit("value", need="cost_model"), "need"),
    (edit("value", unit="furlong"), "no SI conversion"),
    (edit("value", unit="cm"), "does not fit"),
    (edit("value", quantity="luck"), "unknown quantity"),
    (edit("pair", pair=None), "pair field"),
    (edit("value", pair=["skin", "steel"]), "pair field"),
    (edit("sd", value=-48.0), "negative value"),
    (edit("value", note="extra"), "Extra inputs"),
    (lambda d: d["records"].append(dict(d["records"][0])), "duplicate record"),
])
def test_a_bad_file_is_rejected(tmp_path, change, match):
    rejected(tmp_path, change, match)


@pytest.mark.parametrize("value, unit, want, si_unit", [
    (1, "kgf", 9.80665, "N"),
    (180, "deg", math.pi, "rad"),
    (2.2, "US gal/min", 1.388e-4, "m3/s"),
])
def test_si(value, unit, want, si_unit):
    got, found = si(value, unit)
    assert got == pytest.approx(want, rel=1e-3) and found == si_unit


@pytest.mark.parametrize("need, invariant", [
    ("capabilities", "within_capacity"), ("contact_materials", "no_drops")])
def test_partial_data_never_resolves_or_unblocks(tmp_path, need, invariant):
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    # invented parcel facts, so that only the registry rows can hold this scenario back
    registry["entries"]["registry://aisle/narrow-with-bay"]["overrides"].update(
        {"parcel.mass_kg": 1.0, "parcel.friction": 0.5})
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    scenario = load(HANDOFF, path)
    assert scenario.requirements[need]["status"] == "partial"
    for key, requirement in scenario.requirements.items():
        if key != need:
            requirement["status"] = "resolved"
    assert scenario.status == "unresolved" and scenario.blocked == {invariant: [need]}
    scenario.requirements[need]["status"] = "resolved"  # nothing else was in the way
    assert scenario.status == "resolved" and not scenario.blocked


def test_a_partial_device_is_less_available_than_a_fixture(tmp_path):
    registry = json.loads((ROOT / "studies/scenarios/registry.json").read_text())
    registry["entries"]["registry://devices/partly"] = {"status": "partial"}
    spec = json.loads((ROOT / "docs/human-sim/experiment.json").read_text())
    spec["policies"][0]["device"] = "registry://devices/partly"
    paths = tmp_path / "experiment.json", tmp_path / "registry.json"
    for path, data in zip(paths, (spec, registry)):
        path.write_text(json.dumps(data))
    assert load(*paths).requirements["device"]["ref"] == "registry://devices/partly"
