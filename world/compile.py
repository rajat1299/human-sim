"""compile_scene(source, overrides): the single entry point for every scene source."""
import json
from pathlib import Path

from contracts import Fixture

from . import kitchen as builders
from .mesh import load_gltf, load_obj, load_stl, read_bytes
from .records import CompiledScene

PARAMS_SCHEMA = "human-sim.kitchen-params.draft-1"
ARGUMENTS = {  # "node.parameter" -> builder argument
    "workstation": {"desk.height": "desk_height", "monitor.distance": "monitor_distance"},
    "aisle": {"aisle.width": "width", "aisle.bay_depth": "bay_depth"},
    "loading": {"rack.top_y": "rack_top_y", "part.rest_z": "part_rest_z",
                "bench.top_y": "bench_top_y", "bench.depth": "bench_depth",
                "guard.hinge_side": "hinge_side"},
}
BUILDERS = {"workstation": "workstation", "aisle": "shared_aisle", "loading": "loading_station"}
FACTS = {"aisle": ("parcel.",), "loading": ("part.",), "workstation": ()}
REGISTRY = {
    "registry://kitchen/adjustable": "kitchen",
    "registry://workstation/desk": "workstation",
    "registry://aisle/shared": "aisle",
    "registry://workstation/loading": "loading",
}


def load_params(path):
    data = json.loads(read_bytes(path))
    if data.get("schema") != PARAMS_SCHEMA:
        raise ValueError("not a kitchen parameter file")
    return builders.KitchenParams.model_validate_json(json.dumps(data["params"]))


def params_document(params):
    return json.dumps({"schema": PARAMS_SCHEMA, "params": params.model_dump()}, indent=2) + "\n"


def _kitchen(params, overrides):
    edits = {k: v for k, v in overrides.items() if k in builders.FIELD_OF}
    facts = {k: v for k, v in overrides.items() if k not in builders.FIELD_OF}
    return builders.kitchen(builders.with_overrides(params, edits), facts)


def compile_scene(source, overrides=None) -> CompiledScene:
    """source: a registry reference, KitchenParams, contracts.Fixture or a file path.

    overrides: "node.parameter" values for parametric kitchens, {"variant": id} for the
    diagnostic fixture, {"units", "up"} for OBJ/STL, ids and facts for IFC (see load_ifc).
    """
    overrides = dict(overrides or {})
    if isinstance(source, builders.KitchenParams):
        return _kitchen(source, overrides)
    if isinstance(source, Fixture):
        variant = overrides.pop("variant", source.variants[0].id)
        if overrides:
            raise KeyError(f"unused overrides: {sorted(overrides)}")
        return builders.fixture_scene(source, variant)
    if isinstance(source, str) and source.startswith("registry://"):
        kind = REGISTRY.get(source)
        if kind is None:
            raise KeyError(f"no registered scene: {source}")
        if kind == "kitchen":
            return _kitchen(builders.KitchenParams(), overrides)
        facts = {name: overrides.pop(name) for name in list(overrides)
                 if name not in ARGUMENTS[kind] and name.startswith(FACTS[kind])}
        arguments = {ARGUMENTS[kind][name]: value for name, value in overrides.items()}
        if FACTS[kind]:
            arguments["facts"] = facts
        return getattr(builders, BUILDERS[kind])(**arguments)

    path = Path(source)
    suffix = path.suffix.lower()
    if suffix == ".json":
        if json.loads(read_bytes(path)).get("schema") == PARAMS_SCHEMA:
            return _kitchen(load_params(path), overrides)
        return compile_scene(Fixture.model_validate_json(read_bytes(path)), overrides)
    if suffix == ".ifc":
        from .ifc import load_ifc
        return load_ifc(path, overrides)
    if suffix in (".obj", ".stl"):
        load = load_obj if suffix == ".obj" else load_stl
        return load(path, **overrides)
    if suffix in (".gltf", ".glb"):
        if overrides:
            raise KeyError("glTF takes no overrides")
        return load_gltf(path)
    raise ValueError(f"unsupported scene source: {path.name}")
