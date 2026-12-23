"""Editable variables, locked elements and intervention cost.

The scene compiler (world/) is expected to supply the variables, their dependency
ids and the constraint check. Numeric values are deltas from base in metres on the
manufacturing increment; string values replace `original`. `original` is the current
absolute value; without it no contract patch can be written for that variable.
"""

from math import isclose

from pydantic import NonNegativeFloat, model_validator

from contracts.inputs import Name, Names, Record, unique

Edits = tuple[tuple[Name, float | Name], ...]


def increments(low, high, step):
    """Allowed deltas in [low, high] on a manufacturing increment, always including 0."""
    if not (step > 0 and low <= 0 <= high):
        raise ValueError("need step > 0 and low <= 0 <= high")
    values = (round(k * step, 9) for k in range(-int(-low / step + 1e-9), int(high / step + 1e-9) + 1))
    return tuple(values)


class Variable(Record):
    name: Name
    element: Name  # source element id, for issue locations
    values: tuple[float | Name, ...] = ()
    original: float | Name | None = None  # current absolute value in the scene
    impacted: Names = ()  # dependent element ids from the scene graph
    locked: bool = False  # structural or otherwise untouchable

    @model_validator(mode="after")
    def consistent(self):
        unique(self.values)
        if len({isinstance(v, str) for v in self.values}) > 1:
            raise ValueError("a variable is numeric or categorical, not both")
        if self.categorical and not isinstance(self.original, str):
            raise ValueError("categorical variable needs its original value")
        if self.values and not self.categorical and isinstance(self.original, str):
            raise ValueError("numeric variable needs a numeric original value")
        if self.locked and self.values:
            raise ValueError("locked variable cannot take values")
        return self

    @property
    def categorical(self):
        return bool(self.values) and isinstance(self.values[0], str)

    @property
    def noop(self):
        return self.original if self.categorical else 0.0

    @property
    def choices(self):
        return (self.noop, *(v for v in self.values if v != self.noop))


class CostModel(Record):
    currency: Name
    rates: tuple[tuple[Name, NonNegativeFloat, NonNegativeFloat], ...]  # name, fixed, per metre
    budget: NonNegativeFloat | None = None

    @model_validator(mode="after")
    def priced_once(self):
        unique(name for name, *_ in self.rates)  # a second row must not replace the first
        return self

    def cost(self, edits):
        """None when any edit has no rate. A missing price is never zero."""
        rates = {name: (fixed, per) for name, fixed, per in self.rates}
        if any(name not in rates for name, _ in edits):
            return None
        return sum(rates[n][0] + rates[n][1] * (0 if isinstance(v, str) else abs(v)) for n, v in edits)


class DesignSpace(Record):
    variables: tuple[Variable, ...]
    base_revision: Name | None = None  # scene revision the original values were read from

    @model_validator(mode="after")
    def names(self):
        unique(v.name for v in self.variables)
        return self

    @property
    def by_name(self):
        return {v.name: v for v in self.variables}

    @property
    def searchable(self):
        return [v for v in self.variables if not v.locked and len(v.choices) > 1]

    def permits(self, edits):
        """True only if every edit is an allowed value of an unlocked variable."""
        def allowed(name, value):
            variable = self.by_name.get(name)
            if variable is None:
                return False
            if isinstance(value, str):
                return value in variable.choices
            return any(not isinstance(c, str) and isclose(c, value, abs_tol=1e-9) for c in variable.choices)

        return all(allowed(name, value) for name, value in edits)

    def edits(self, assignment):
        """Canonical edit tuple: sorted, no-ops removed."""
        out = []
        for name, value in sorted(assignment.items()):
            variable = self.by_name.get(name)
            if variable and variable.locked:
                raise ValueError(f"{name} is locked")
            if not isinstance(value, str):
                value = round(value, 9)  # one edit, one spelling
            if value != (variable.noop if variable else 0.0):
                out.append((name, value))
        return tuple(out)


def design_id(edits):
    return ";".join(f"{n}={v if isinstance(v, str) else format(v, '+.12g')}" for n, v in edits) or "base"
