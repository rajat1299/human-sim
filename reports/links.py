"""Records from other parts of the system, carried whole. Nothing here interprets them."""

import hashlib
import json
import math
from pathlib import Path


def _finite(text):
    value = float(text)
    mantissa = text.lower().split("e")[0]
    if not math.isfinite(value) or (value == 0 and mantissa.strip("-0.")):  # null or zero on the page
        raise ValueError(f"{text} is not a number the page can show")
    return value


def _exact(text):
    if abs(int(text)) >= 2 ** 53:  # the page would round it
        raise ValueError(f"{text} is too large to show exactly")
    return int(text)


def _once(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):  # the last would silently win
        raise ValueError("a name appears twice in one object")
    return found


def read_record(path: Path, *required: str) -> dict:
    """A JSON object that the page can show exactly as written."""
    record = json.loads(Path(path).read_bytes(), parse_float=_finite, parse_constant=_finite,
                        parse_int=_exact, object_pairs_hook=_once)
    if not (isinstance(record, dict) and set(required) <= record.keys()):
        raise ValueError(f"it has no {' and '.join(required)}")
    return record


def _plain(value):
    return json.loads(json.dumps(value, allow_nan=False))


def scene_checks(compiled) -> dict:
    """world's own checks and unresolved facts, including the kitchen's constraints."""
    import world

    if {"wall_cabinet", "shelf", "cup"} <= {n.id for n in compiled.scene.nodes}:
        try:
            kitchen = [c.model_dump(mode="json") for c in world.kitchen_constraints(compiled)]
        except KeyError as error:  # a foreign scene may lack the parametric kitchen's dimensions
            kitchen = f"not checked: the scene has no {error}"
    else:
        kitchen = "not checked: not a kitchen scene"
    return _plain({
        "name": compiled.name,
        "digest": compiled.digest,
        "validate": [c.model_dump(mode="json") for c in world.validate(compiled)],
        "kitchen_constraints": kitchen,
        "unresolved": [u.model_dump(mode="json") for u in compiled.unresolved],
        "missing_elements": compiled.missing_elements,
    })


def _linked(title, producer, make):
    """One entry. A record that cannot be made stays on the page with the reason."""
    entry = {"title": title, "producer": producer, "origin": "computed"}
    try:
        return {**entry, "record": make()}
    except Exception as error:  # world/ and importers raise their own types
        return {**entry, "unavailable": f"{type(error).__name__}: {error}"}


def _named(path):
    """A file's name and digest: enough to tell two apart without publishing local paths."""
    path = Path(path)
    try:
        return f"{path.name}, sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:12]}"
    except OSError:
        return f"{path.name}, unreadable"


def scene(ref: str) -> dict:
    import world

    title = ref if ref.startswith("registry://") else _named(ref)
    return _linked(f"Scene checks: {title}", "world.validate",
                   lambda: scene_checks(world.compile_scene(ref)))


def scenario(path: Path) -> list[dict]:
    """The scenario's own report, then the checks of the scene it was built on."""
    from studies.scenarios.load import load

    try:
        loaded = load(path)
    except Exception as error:
        return [_linked(f"Scenario: {_named(path)}", "studies.scenarios.load", lambda: _raise(error))]
    name = f"{loaded.spec.id} ({_named(path)})"
    found = [_linked(f"Scenario: {name}", "studies.scenarios.load", lambda: _plain(loaded.report()))]
    if loaded.scene is not None:
        found.append(_linked(f"Base scene checks, edited designs not checked here: {name}",
                             "world.validate", lambda: scene_checks(loaded.scene)))
    return found


def _raise(error):
    raise error


def patch(path: Path) -> dict:
    """A saved world PatchReport, as that file's claim."""
    return {"title": f"Patch result: {_named(path)}", "producer": "world.PatchReport", "origin": "file",
            "record": read_record(path, "status", "constraints")}
