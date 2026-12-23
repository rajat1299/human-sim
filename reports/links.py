"""Records from other parts of the system, carried whole. Nothing here interprets them."""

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


def _computed(what):
    return (f"COMPUTED HERE · {what} on this machine, with the code installed now. "
            "It is not part of the run shown, and no person or site was measured.")


def scene_checks(compiled) -> dict:
    """world.validate's constraints and the scene's own unresolved facts."""
    import world

    return _plain({
        "name": compiled.name,
        "digest": compiled.digest,
        "validate": [c.model_dump(mode="json") for c in world.validate(compiled)],
        "unresolved": [u.model_dump(mode="json") for u in compiled.unresolved],
        "missing_elements": compiled.missing_elements,
    })


def _linked(ident, title, label, make):
    """One entry. A record that cannot be made stays on the page with the reason."""
    try:
        return {"id": ident, "title": title, "label": label, "record": make()}
    except Exception as error:  # world/ and importers raise their own types
        return {"id": ident, "title": title, "label": label,
                "unavailable": f"{type(error).__name__}: {error}"}


def scene(ref: str) -> dict:
    import world

    return _linked(f"scene-{ref}", f"Scene checks: {ref}", _computed("world.validate ran"),
                   lambda: scene_checks(world.compile_scene(ref)))


def scenario(path: Path) -> list[dict]:
    """The scenario's own report, then the checks of the scene it was built on."""
    from studies.scenarios.load import load

    label = _computed("studies.scenarios.load ran")
    try:
        loaded = load(path)
    except Exception as error:
        return [_linked(f"scenario-{path}", f"Scenario: {path.name}", label, lambda: _raise(error))]
    name = loaded.spec.id
    found = [_linked(f"scenario-{path}", f"Scenario: {name}", label, lambda: _plain(loaded.report()))]
    if loaded.scene is not None:
        found.append(_linked(f"scenario-scene-{path}", f"Scene checks for scenario: {name}",
                             _computed("world.validate ran"), lambda: scene_checks(loaded.scene)))
    return found


def _raise(error):
    raise error


def patch(path: Path) -> dict:
    """A saved world PatchReport, as that file's claim."""
    return {"id": f"patch-{path}", "title": f"Patch result: {Path(path).name}",
            "label": "FROM A SEPARATE FILE · The studio did not make this patch, cannot check it and "
                     "cannot tell whether it belongs to the run shown.",
            "record": read_record(path, "status", "constraints")}
