"""Published body and material values (sourced.json), validated. Holding a value here
does not resolve a need: registry.json says how much of each one is covered."""

import math
from pathlib import Path
from typing import Literal

from pydantic import Field, NonNegativeFloat, PositiveInt, model_validator

from contracts.inputs import Name, Record

SOURCED = Path(__file__).parent / "sourced.json"
GALLON_M3 = 3.785411784e-3  # US liquid gallon
UNITS = {  # unit as published -> (factor, SI unit)
    "kgf": (9.80665, "N"),
    "N": (1, "N"),
    "N m": (1, "N m"),
    "N m/kg": (1, "N m/kg"),
    "deg": (math.pi / 180, "rad"),
    "kg": (1, "kg"),
    "g": (1e-3, "kg"),
    "cm": (1e-2, "m"),
    "mm": (1e-3, "m"),
    "kg cm2": (1e-4, "kg m2"),
    "% of segment length from proximal end": (1e-2, "1"),
    "m/s": (1, "m/s"),
    "1": (1, "1"),
    "US gal/min": (GALLON_M3 / 60, "m3/s"),
}
LENGTH, MASS = ("cm", "mm"), ("g", "kg")
QUANTITIES = {  # quantity prefix -> units it may be published in
    "grip_strength": ("kgf", "N"),
    "force_": ("kgf", "N"),
    "torque_": ("N m", "N m/kg"),
    "cabinet_door_opening_force": ("kgf", "N"),
    "friction_": ("1",),
    "rom_": ("deg",),
    "segment_com_": ("% of segment length from proximal end",),
    "segment_inertia_": ("kg cm2",),
    "segment_length_": LENGTH,
    "segment_mass_": MASS,
    "mug_mass": MASS,
    "powered_chair_occupied_mass": MASS,
    "powered_chair_occupied_length": LENGTH,
    "powered_chair_occupied_width": LENGTH,
    "powered_chair_turn_width_": LENGTH,
    "powered_chair_unoccupied_length": LENGTH,
    "powered_chair_unoccupied_width": LENGTH,
    "kitchen_faucet_flow": ("US gal/min",),
    "walking_speed": ("m/s",),
}


def si(value, unit):
    factor, si_unit = UNITS[unit]
    return value * factor, si_unit


class Source(Record):
    title: Name
    citation: Name
    url: Name
    license: Name
    read: Name


class Percentiles(Record):
    p5: float
    p50: float
    p95: float


class Value(Record):
    need: Literal["capabilities", "contact_materials", "device", "scene"]
    quantity: Name
    kind: Literal["measurement", "pooled", "derived", "bound"]
    bound: Literal["upper", "lower"] | None = None
    sex: Name | None = None
    age: Name | None = None
    pair: tuple[Name, Name] | None = None
    value: float
    unit: str
    n: PositiveInt | None = None
    sd: NonNegativeFloat | None = None
    ci95: tuple[float, float] | None = None
    percentiles: Percentiles | None = None
    range: tuple[float, float] | None = None
    conditions: Name
    source: Name
    locator: Name

    @model_validator(mode="after")
    def consistent(self):
        if self.unit not in UNITS:
            raise ValueError(f"no SI conversion for unit {self.unit!r}")
        units = next((u for q, u in QUANTITIES.items() if self.quantity.startswith(q)), None)
        if units is None:
            raise ValueError(f"unknown quantity {self.quantity!r}")
        if self.unit not in units:
            raise ValueError(f"unit {self.unit!r} does not fit {self.quantity!r}")
        if self.quantity.startswith("friction_") != (self.pair is not None):
            raise ValueError("friction quantities and the pair field go together")
        if self.value < 0 and not self.quantity.startswith("rom_"):
            raise ValueError(f"negative value for {self.quantity!r}")
        if (self.kind == "bound") != (self.bound is not None):
            raise ValueError("kind 'bound' and the bound field go together")
        for name in ("ci95", "range"):
            found = getattr(self, name)
            if found and not found[0] <= self.value <= found[1]:
                raise ValueError(f"{name} must be ordered and contain the value")
        if p := self.percentiles:
            if not p.p5 < p.p50 < p.p95:
                raise ValueError("percentiles must increase from p5 to p95")
            if p.p50 != self.value:
                raise ValueError("p50 must equal the value")
        return self


class Sourced(Record):
    schema_id: Literal["human-sim.sourced.v1"] = Field(alias="schema")
    sources: dict[Name, Source]
    records: tuple[Value, ...]

    @model_validator(mode="after")
    def referenced(self):
        used = {r.source for r in self.records}
        if unknown := sorted(used - self.sources.keys()):
            raise ValueError(f"unknown source {unknown}")
        if unused := sorted(self.sources.keys() - used):
            raise ValueError(f"unused source {unused}")
        seen = set()
        for r in self.records:
            key = (r.quantity, r.sex, r.age, r.pair, r.conditions, r.source, r.locator)
            if key in seen:
                raise ValueError(f"duplicate record {key}")
            seen.add(key)
        return self


def load_sourced(path=SOURCED) -> Sourced:
    return Sourced.model_validate_json(Path(path).read_text())
