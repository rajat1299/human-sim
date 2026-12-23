"""Parametric scenes. One parameter set produces collision, visuals, targets and limits."""
import json
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import model_validator

from contracts import Joint, Node, Scene
from contracts.inputs import Record

from .frames import axis_angle, flat, pose, to_transform
from .records import (CompiledScene, Constraint, ParamSpec, Provenance, Shape, Unresolved,
                      canonical_json, parameter_fields, sha256)
from .scene import bounds

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "scenes"
PANEL = 0.018  # carcass panel thickness, authored default
INCREMENT = 0.005  # manufacturing increment, authored default


class Builder:
    """Authors nodes in world coordinates and stores them in local frames."""

    def __init__(self, name, source="parametric_default", evidence="authored default"):
        self.name = name
        self.nodes, self.joints, self.unresolved = [], [], []
        self.assets, self.kinds, self.sites, self.specs, self.origins = {}, {}, {}, {}, {}
        self.evidence = {source: Provenance(source=source, confidence=1.0, evidence=evidence)}
        self.source = source

    def add(self, node_id, origin, parent=None, boxes=(), cylinders=(), roles=(), material=None,
            params=None, specs=None, deps=(), sites=None):
        origin = np.array(origin, float)
        self.origins[node_id] = origin
        names = []
        for name, low, high in boxes:
            low, high = np.array(low, float), np.array(high, float)
            names.append(f"{node_id}/{name}")
            self.assets[names[-1]] = Shape(
                kind="box", transform=flat(pose((low + high) / 2 - origin)),
                size=tuple(map(float, high - low)))
        for name, center, radius, height, along in cylinders:
            rotation = {"y": np.eye(3), "z": axis_angle((1, 0, 0), np.pi / 2),
                        "x": axis_angle((0, 0, 1), -np.pi / 2)}[along]
            names.append(f"{node_id}/{name}")
            self.assets[names[-1]] = Shape(
                kind="cylinder", transform=flat(pose(np.array(center) - origin, rotation)),
                radius=float(radius), height=float(height))
        local = origin - self.origins[parent] if parent else origin
        if sites:
            self.sites[node_id] = {k: tuple(map(float, np.array(v) - origin))
                                   for k, v in sites.items()}
        self.nodes.append(Node(
            id=node_id, parent=parent, local=to_transform(pose(local)), render=tuple(names),
            collision=tuple(names), material=material, roles=tuple(roles), provenance=self.source,
            uncertainty_m=0.0, parameters=params or {}, dependencies=tuple(deps),
            sites=self.sites.get(node_id, {}), **parameter_fields(specs or {})))
        for key, spec in (specs or {}).items():
            self.specs[f"{node_id}.{key}"] = spec

    def joint(self, joint_id, child, pivot, axis, limits, kind="revolute", contacts=None):
        parent = next(n.parent for n in self.nodes if n.id == child)
        relative = np.array(pivot, float) - self.origins[parent]
        self.joints.append(Joint(
            schema="human-sim.joint.v1", id=joint_id, parent=parent, child=child, kind=kind,
            pivot=tuple(map(float, relative)), axis=tuple(map(float, axis)),
            limits=tuple(map(float, limits)), initial=0.0, damping=None, friction=None,
            drive=None, latch=None, contact_sites=contacts or {}))
        self.kinds[joint_id] = kind
        for fact in ("damping", "friction", "latch"):
            self.missing(child, f"{joint_id}.{fact}", "no measurement supplied")

    def measured(self, node, facts):
        """Pop "node.mass_kg" and "node.friction" from `facts`; list the absent ones."""
        found = {k: facts.pop(f"{node}.{k}") for k in ("mass_kg", "friction")
                 if f"{node}.{k}" in facts}
        for fact in ("mass_kg", "friction"):
            if fact not in found:
                self.missing(node, fact, "no measurement supplied")
        return found

    def missing(self, node, fact, reason, choices=()):
        self.unresolved.append(Unresolved(node=node, fact=fact, reason=reason, choices=choices))

    def build(self, source_sha256, **extra):
        scene = Scene(schema="human-sim.scene.v1", units="si",
                      source_frame="x_right_y_up_z_toward_user", scale=1.0,
                      origin_shift=(0.0, 0.0, 0.0), inverse=to_transform(np.eye(4)),
                      nodes=tuple(self.nodes), joints=tuple(self.joints), assets=self.assets)
        return CompiledScene(name=self.name, scene=scene, assets=self.assets,
                             joint_kinds=self.kinds, sites=self.sites, parameter_specs=self.specs,
                             evidence=self.evidence, unresolved=tuple(self.unresolved),
                             source_sha256=source_sha256, **extra)


def _m(low, high):
    return ParamSpec(unit="m", bounds=(low, high), increment=INCREMENT)


KITCHEN_SPECS = {
    "counter_depth": _m(0.55, 0.75), "counter_height": _m(0.8, 1.0),
    "aisle_width": _m(0.9, 1.8),
    "wall_cabinet_bottom_y": _m(1.3, 1.6), "wall_cabinet_height": _m(0.6, 1.0),
    "wall_cabinet_depth": _m(0.3, 0.45), "wall_cabinet_width": _m(0.4, 0.9),
    "shelf_top_y": _m(1.45, 2.1), "shelf_depth": _m(0.2, 0.43),
    "cup_rest_x": _m(-0.25, 0.25), "cup_rest_z": _m(0.05, 0.4),
    "door_hinge_side": ParamSpec(unit="side", choices=("left", "right")),
    "handle_position": _m(0.08, 0.7),
    "basin_x": _m(-0.38, -0.22), "appliance_x": _m(0.0, 0.2),
}


class KitchenParams(Record):
    """Field `a_b_c` is the parameter `node.key` (first underscore after the node id)."""
    counter_depth: float = 0.6
    counter_height: float = 0.9
    aisle_width: float = 1.2
    wall_cabinet_bottom_y: float = 1.4
    wall_cabinet_height: float = 0.8
    wall_cabinet_depth: float = 0.35
    wall_cabinet_width: float = 0.6
    shelf_top_y: float = 1.65
    shelf_depth: float = 0.3
    cup_rest_x: float = 0.0
    cup_rest_z: float = 0.2
    door_hinge_side: Literal["left", "right"] = "left"
    handle_position: float = 0.1
    basin_x: float = -0.3
    appliance_x: float = 0.0

    @model_validator(mode="after")
    def manufacturable(self):
        for field, spec in KITCHEN_SPECS.items():
            if spec.bounds is None:
                continue
            value, (low, high) = getattr(self, field), spec.bounds
            if not low - 1e-9 <= value <= high + 1e-9:
                raise ValueError(f"{field} = {value} is outside [{low}, {high}]")
            steps = value / spec.increment
            if abs(steps - round(steps)) > 1e-6:
                raise ValueError(f"{field} = {value} is not a multiple of {spec.increment}")
        if self.handle_position > self.wall_cabinet_height - 0.08 + 1e-9:
            raise ValueError("handle_position puts the handle off the top of the door")
        return self


_NODE_PREFIXES = ("wall_cabinet", "counter", "aisle", "shelf", "cup", "door", "handle", "basin",
                  "appliance")


def parameter_name(field):
    """"shelf_top_y" -> "shelf.top_y"."""
    node = next(p for p in _NODE_PREFIXES if field.startswith(p + "_"))
    return f"{node}.{field[len(node) + 1:]}"


FIELD_OF = {parameter_name(f): f for f in KITCHEN_SPECS}


def with_overrides(params, overrides):
    """Absolute values keyed "node.parameter"."""
    data = params.model_dump()
    for name, value in overrides.items():
        if name not in FIELD_OF:
            raise KeyError(f"not an editable parameter: {name}")
        data[FIELD_OF[name]] = value if isinstance(value, str) else round(float(value), 9)
    return KitchenParams(**data)


def apply_design(params, edits_m):
    """experiment.json designs: metre deltas from the base parameters."""
    overrides = {}
    for name, delta in edits_m:
        current = getattr(params, FIELD_OF[name]) if name in FIELD_OF else None
        if not isinstance(current, float):
            raise KeyError(f"not a numeric parameter: {name}")
        overrides[name] = current + delta
    return with_overrides(params, overrides)


def kitchen(params=None, facts=None):
    """registry://kitchen/adjustable. Wall face at z=0, floor at y=0.

    `facts` supplies measured values such as {"cup.mass_kg": 0.3}; without them the
    fact stays unresolved.
    """
    p = params or KitchenParams()
    facts = dict(facts or {})
    b = Builder("kitchen", evidence="parametric kitchen; dimensions are design assumptions, "
                                    "not measurements or manufacturer data")
    specs = {parameter_name(f): spec for f, spec in KITCHEN_SPECS.items()}

    # "task.*" entries are fixed task facts, not editable parameters
    def node_params(node, **extra):
        values = {name.split(".", 1)[1]: getattr(p, f) for name, f in FIELD_OF.items()
                  if name.split(".", 1)[0] == node}
        return dict(params={**values, **extra},
                    specs={k: specs[f"{node}.{k}"] for k in values})

    d, h, a = p.counter_depth, p.counter_height, p.aisle_width
    top_t = 0.04
    under = h - top_t
    front = d - 0.02
    t = PANEL

    b.add("floor", (0, 0, 0), roles=("floor", "structural", "support"), material="floor",
          boxes=[("slab", (-2, -0.05, -0.1), (2, 0, 3.0))])
    b.add("wall", (0, 0, 0), roles=("wall", "structural"), material="wall", deps=("floor",),
          boxes=[("slab", (-2, 0, -0.1), (2, 2.5, 0))])
    # the far side of the aisle is a movable run or island face, not a structural wall
    b.add("aisle", (0, 0, d + a), roles=("clearance",), material="board",
          deps=("floor",), boxes=[("far_side", (-2, 0, d + a), (2, 2.5, d + a + 0.1))],
          **node_params("aisle"))

    b.add("base_cabinet", (-0.3, 0, 0), roles=("cabinet",), material="board", deps=("floor",),
          boxes=[("left", (-0.6, 0.1, 0), (-0.6 + t, under, front)),
                 ("right", (-t, 0.1, 0), (0, under, front)),
                 ("bottom", (-0.6 + t, 0.1, t), (-t, 0.1 + t, front)),
                 ("back", (-0.6 + t, 0.1, 0), (-t, under, t)),
                 ("kick", (-0.6, 0, front - 0.075 - t), (0, 0.1, front - 0.075))])

    ax = p.appliance_x
    b.add("appliance", (ax + 0.3, 0, 0), roles=("appliance",), material="steel", deps=("floor",),
          boxes=[("body", (ax + 0.003, 0.1, 0.02), (ax + 0.597, under - 0.002, front - 0.02)),
                 ("plinth", (ax + 0.003, 0, 0.02), (ax + 0.597, 0.1, front - 0.095))],
          **node_params("appliance"))
    b.add("appliance_door", (ax + 0.3, 0.1, front), parent="appliance", roles=("door", "panel", "openable"),
          material="steel",
          boxes=[("panel", (ax + 0.003, 0.1, front - 0.02), (ax + 0.597, under - 0.002, front))])
    b.joint("appliance_hinge", "appliance_door", (ax + 0.3, 0.1, front), (1, 0, 0),
            (0, np.pi / 2))

    sx, right = p.basin_x, ax + 0.6
    cut_low, cut_high = (sx - 0.2, 0.12), (sx + 0.2, 0.45)
    b.add("counter", (0, h, 0), roles=("counter", "support"), material="stone",
          deps=("base_cabinet",),
          boxes=[("left", (-0.6, under, 0), (cut_low[0], h, d)),
                 ("right", (cut_high[0], under, 0), (right, h, d)),
                 ("behind", (cut_low[0], under, 0), (cut_high[0], h, cut_low[1])),
                 ("ahead", (cut_low[0], under, cut_high[1]), (cut_high[0], h, d))],
          **node_params("counter"))
    low_y, w = h - 0.18, 0.008
    b.add("basin", (sx, h, 0.285), parent="counter", roles=("basin", "receptacle"),
          material="steel", deps=("counter",),
          boxes=[("bottom", (cut_low[0], low_y, cut_low[1]), (cut_high[0], low_y + w, cut_high[1])),
                 ("left", (cut_low[0], low_y + w, cut_low[1]), (cut_low[0] + w, h, cut_high[1])),
                 ("right", (cut_high[0] - w, low_y + w, cut_low[1]), (cut_high[0], h, cut_high[1])),
                 ("back", (cut_low[0] + w, low_y + w, cut_low[1]),
                  (cut_high[0] - w, h, cut_low[1] + w)),
                 ("front", (cut_low[0] + w, low_y + w, cut_high[1] - w),
                  (cut_high[0] - w, h, cut_high[1]))],
          sites={"fill_point": (sx, low_y + w, 0.25)}, **node_params("basin"))
    b.add("faucet", (sx, h, 0.07), parent="counter",
          roles=("faucet", "control", "water_source", "operable"),
          material="steel", deps=("counter",), params={"task.station": "basin"},
          cylinders=[("riser", (sx, h + 0.125, 0.07), 0.018, 0.25, "y"),
                     ("spout", (sx, h + 0.262, 0.16), 0.012, 0.2, "z")],
          sites={"outlet": (sx, h + 0.25, 0.25), "lever": (sx, h + 0.2, 0.09)})
    b.missing("faucet", "flow_m3_s", "no flow measurement supplied")

    cw, cd, cy = p.wall_cabinet_width, p.wall_cabinet_depth, p.wall_cabinet_bottom_y
    top_y = cy + p.wall_cabinet_height
    left, rt = -cw / 2, cw / 2
    b.add("wall_cabinet", (0, cy, 0), roles=("cabinet", "storage"), material="board",
          deps=("wall",),
          boxes=[("left", (left, cy, 0), (left + t, top_y, cd)),
                 ("right", (rt - t, cy, 0), (rt, top_y, cd)),
                 ("bottom", (left + t, cy, t), (rt - t, cy + t, cd)),
                 ("top", (left + t, top_y - t, t), (rt - t, top_y, cd)),
                 ("back", (left + t, cy, 0), (rt - t, top_y, t))],
          **node_params("wall_cabinet"))
    s = p.shelf_top_y
    b.add("shelf", (0, s, t), parent="wall_cabinet", roles=("shelf", "support"),
          material="board", deps=("wall_cabinet",),
          boxes=[("board", (left + t, s - t, t), (rt - t, s, t + p.shelf_depth))],
          **node_params("shelf", **{"task.requires": "door.open"}))
    cx, cz = p.cup_rest_x, p.cup_rest_z
    cup_facts = b.measured("cup", facts)
    b.add("cup", (cx, s, cz), parent="shelf", roles=("cup", "graspable", "container", "rests"),
          material="ceramic", deps=("shelf",),
          cylinders=[("body", (cx, s + 0.05, cz), 0.035, 0.1, "y")],
          sites={"grasp": (cx, s + 0.05, cz), "rim": (cx, s + 0.1, cz)},
          **node_params("cup", **cup_facts))

    dz = cd + PANEL
    b.add("door", (0, cy, cd), parent="wall_cabinet", roles=("door", "panel", "openable"),
          material="board", boxes=[("panel", (left, cy, cd), (rt, top_y, dz))],
          **node_params("door", **{"task.handle": "handle"}))
    hinge_left = p.door_hinge_side == "left"
    hx = rt - 0.04 if hinge_left else left + 0.04
    hy = cy + p.handle_position
    b.add("handle", (hx, hy, dz), parent="door", roles=("handle", "graspable"), material="steel",
          deps=("door",),
          cylinders=[("bar", (hx, hy, dz + 0.03), 0.008, 0.12, "y")],
          boxes=[("post_low", (hx - 0.005, hy - 0.05, dz), (hx + 0.005, hy - 0.04, dz + 0.023)),
                 ("post_high", (hx - 0.005, hy + 0.04, dz), (hx + 0.005, hy + 0.05, dz + 0.023))],
          sites={"grip": (hx, hy, dz + 0.03)}, **node_params("handle"))
    # positive angle always swings the free edge toward the room
    b.joint("door_hinge", "door", (left if hinge_left else rt, cy, cd),
            (0, -1 if hinge_left else 1, 0), (0, 1.9))

    tx, tz = 1.3, 1.0
    legs = [(f"leg{i}", (tx + sx_ - 0.025, 0, tz + sz_ - 0.025), (tx + sx_ + 0.025, 0.72, tz + sz_ + 0.025))
            for i, (sx_, sz_) in enumerate(((-.35, -.2), (-.35, .2), (.35, -.2), (.35, .2)))]
    b.add("table", (tx, 0, tz), roles=("table", "support"), material="wood", deps=("floor",),
          boxes=[("top", (tx - 0.4, 0.72, tz - 0.25), (tx + 0.4, 0.75, tz + 0.25)), *legs],
          sites={"place": (tx, 0.75, tz)})
    b.add("entry", (-1.5, 0, 1.0), roles=("frame",), sites={"pose": (-1.5, 0, 1.0)})

    if facts:
        raise KeyError(f"unknown facts: {sorted(facts)}")
    return b.build(sha256(canonical_json(p.model_dump())))


REQUIRED_STORAGE_M3 = 0.1  # authored default until a storage requirement is supplied


def usable_storage(cs):
    """Volume above the bottom panel: under the shelf at full depth, over it at shelf depth."""
    c = cs.node("wall_cabinet").parameters
    s = cs.node("shelf").parameters
    inner_w = c["width"] - 2 * PANEL
    inner_d = c["depth"] - PANEL
    below = max(s["top_y"] - PANEL - (c["bottom_y"] + PANEL), 0)
    above = max(c["bottom_y"] + c["height"] - PANEL - s["top_y"], 0)
    return inner_w * (inner_d * below + min(s["depth"], inner_d) * above)


def kitchen_constraints(cs, required_storage_m3=REQUIRED_STORAGE_M3):
    c = cs.node("wall_cabinet").parameters
    s = cs.node("shelf").parameters
    volume = usable_storage(cs)
    low, high = np.array(bounds(cs, ["cup"])["cup"])  # works for primitives and imports
    cup_width, cup_height = max(high[0] - low[0], high[2] - low[2]), high[1] - low[1]
    opening = c["width"] - 2 * PANEL
    headroom = c["bottom_y"] + c["height"] - PANEL - s["top_y"]
    out = [Constraint(name="preserve_storage",
                      status="pass" if volume >= required_storage_m3 else "fail",
                      detail=f"{volume:.4f} m3 usable, {required_storage_m3} m3 required (assumed)")]
    clear = opening >= cup_width + 0.1 - 1e-9 and headroom >= cup_height + 0.05 - 1e-9
    out.append(Constraint(
        name="clear_opening", status="pass" if clear else "fail",
        detail=f"opening {opening:.3f} m, {headroom:.3f} m above shelf; assumes 0.1 m hand width "
               "and 0.05 m lift room"))
    return tuple(out)


def fixture_scene(fixture, variant_id):
    """The diagnostic kitchen.json. Millimetres become metres here, once."""
    variant = next(v for v in fixture.variants if v.id == variant_id)
    b = Builder(f"fixture-{variant_id}", "analytic_fixture", "docs/human-sim/kitchen.json")
    dy, dz = variant.dy / 1000, variant.target_dz / 1000

    def scaled(point, lift=0.0, forward=0.0):
        return np.array(point) / 1000 + (0, lift, forward)

    for item in fixture.fixed_boxes:
        low, high = scaled(item.min), scaled(item.max)
        b.add(item.id, low, boxes=[("box", low, high)])
    low, high = scaled(fixture.shelf.min, dy), scaled(fixture.shelf.max, dy)
    b.add(fixture.shelf.id, low, boxes=[("box", low, high)],
          sites={"wrist": scaled(fixture.wrist, dy, dz), "mark": scaled(fixture.mark, dy, dz)})
    for item in variant.extra_boxes:
        low, high = scaled(item.min), scaled(item.max)
        b.add(item.id, low, boxes=[("box", low, high)])
    return b.build(sha256(canonical_json(fixture.model_dump(mode="json"))))


def _bounded(name, value, spec):
    low, high = spec.bounds
    steps = value / spec.increment
    if not (low - 1e-9 <= value <= high + 1e-9 and abs(steps - round(steps)) <= 1e-6):
        raise ValueError(f"{name} = {value} must be in {spec.bounds}, step {spec.increment}")


WORKSTATION_SPECS = {"desk_height": _m(0.6, 1.3), "monitor_distance": _m(0.3, 0.7)}
AISLE_SPECS = {"width": _m(0.7, 2.0), "bay_depth": _m(0.0, 1.2)}


def workstation(desk_height=0.74, monitor_distance=0.6):
    """registry://workstation/desk. The user sits toward +z of the desk."""
    for name, value in (("desk_height", desk_height), ("monitor_distance", monitor_distance)):
        _bounded(name, value, WORKSTATION_SPECS[name])
    b = Builder("workstation", evidence="parametric workstation; design assumptions")
    y = desk_height
    b.add("floor", (0, 0, 0), roles=("floor", "structural"),
          boxes=[("slab", (-1.5, -0.05, -0.1), (1.5, 0, 2))])
    b.add("wall", (0, 0, 0), roles=("wall", "structural"), deps=("floor",),
          boxes=[("slab", (-1.5, 0, -0.1), (1.5, 2.5, 0))])
    legs = [(f"leg{i}", (x - 0.025, 0, z - 0.025), (x + 0.025, y - 0.025, z + 0.025))
            for i, (x, z) in enumerate(((-.7, .08), (-.7, .72), (.7, .08), (.7, .72)))]
    b.add("desk", (0, y, 0.4), roles=("table", "support"), deps=("floor",),
          params={"height": y}, specs={"height": WORKSTATION_SPECS["desk_height"]},
          boxes=[("top", (-0.75, y - 0.025, 0.05), (0.75, y, 0.75)), *legs],
          sites={"front_edge": (0, y, 0.75)})
    z = 0.75 - monitor_distance
    b.add("monitor", (0, y, z), parent="desk", roles=("display",), deps=("desk",),
          params={"distance": monitor_distance}, specs={"distance": WORKSTATION_SPECS["monitor_distance"]},
          boxes=[("base", (-0.1, y, z - 0.04), (0.1, y + 0.012, z + 0.04)),
                 ("neck", (-0.02, y + 0.012, z - 0.02), (0.02, y + 0.15, z)),
                 ("panel", (-0.3, y + 0.15, z - 0.02), (0.3, y + 0.5, z + 0.01))],
          sites={"screen_center": (0, y + 0.325, z + 0.01)})
    b.add("keyboard", (0, y, 0.63), parent="desk",
          roles=("keyboard", "control", "operable", "rests"),
          deps=("desk",), boxes=[("body", (-0.22, y, 0.56), (0.22, y + 0.03, 0.70))],
          sites={"home_row": (0, y + 0.03, 0.63)})
    b.add("entry", (-1.2, 0, 1.5), roles=("frame",), sites={"pose": (-1.2, 0, 1.5)})
    return b.build(sha256(canonical_json([desk_height, monitor_distance])))


def shared_aisle(width=1.2, bay_depth=0.0, bay_length=1.2, facts=None):
    """registry://aisle/shared. Runs along x; `bay_depth` > 0 adds a passing bay on the +z side.

    A parcel waits on a shelf at the west end, behind end_west, above a table.
    """
    _bounded("width", width, AISLE_SPECS["width"])
    _bounded("bay_depth", bay_depth, AISLE_SPECS["bay_depth"])
    b = Builder("shared_aisle", evidence="parametric aisle; design assumptions")
    far, half = width, bay_length / 2
    deepest = far + bay_depth
    b.add("floor", (0, 0, 0), roles=("floor", "structural"),
          boxes=[("slab", (-3, -0.05, -0.1), (3, 0, deepest + 0.1))])
    b.add("wall", (0, 0, 0), roles=("wall", "structural"), deps=("floor",),
          boxes=[("slab", (-3, 0, -0.1), (3, 2.5, 0))])
    if bay_depth:
        boxes = [("before", (-3, 0, far), (-half, 2.5, far + 0.1)),
                 ("after", (half, 0, far), (3, 2.5, far + 0.1)),
                 ("bay_back", (-half, 0, deepest), (half, 2.5, deepest + 0.1))]
        if bay_depth > 0.1:
            boxes += [("bay_left", (-half - 0.1, 0, far + 0.1), (-half, 2.5, deepest + 0.1)),
                      ("bay_right", (half, 0, far + 0.1), (half + 0.1, 2.5, deepest + 0.1))]
    else:
        boxes = [("straight", (-3, 0, far), (3, 2.5, far + 0.1))]
    b.add("aisle", (0, 0, far), roles=("wall", "structural", "clearance"), deps=("floor",),
          params={"width": width, "bay_depth": bay_depth},
          specs=AISLE_SPECS, boxes=boxes)
    for name, x in (("end_west", -2.5), ("end_east", 2.5)):
        b.add(name, (x, 0, width / 2), roles=("frame",), sites={"pose": (x, 0, width / 2)})
    meet = far + bay_depth / 2 if bay_depth else width / 2
    b.add("passing_bay", (0, 0, meet), roles=("frame",), sites={"pose": (0, 0, meet)})

    facts = dict(facts or {})
    legs = [(f"leg{i}", (x, 0, z), (x + 0.03, 0.72, z + 0.03))
            for i, (x, z) in enumerate(((-3, 0), (-2.78, 0), (-3, far - 0.03),
                                        (-2.78, far - 0.03)))]
    b.add("table_west", (-2.875, 0, far / 2), roles=("table", "support"), material="wood",
          deps=("floor",), boxes=[("top", (-3, 0.72, 0), (-2.75, 0.75, far)), *legs],
          sites={"place": (-2.875, 0.75, far / 2)})
    b.add("shelf_west", (-2.875, 1.3, 0), roles=("shelf", "support"), material="board",
          deps=("wall",), boxes=[("board", (-3, 1.28, 0), (-2.75, 1.3, 0.25))],
          sites={"place": (-2.875, 1.3, 0.125)})
    b.add("parcel", (-2.875, 1.3, 0.125), parent="shelf_west",
          roles=("parcel", "graspable", "rests"), material="card", deps=("shelf_west",),
          boxes=[("body", (-2.975, 1.3, 0.025), (-2.775, 1.42, 0.225))],
          params=b.measured("parcel", facts),
          # two hands at once: the giver holds the aisle face, the receiver takes the top
          sites={"grasp": (-2.775, 1.36, 0.125), "receive": (-2.875, 1.42, 0.125)})
    if facts:
        raise KeyError(f"unknown facts: {sorted(facts)}")
    given = [width, bay_depth, bay_length]
    return b.build(sha256(canonical_json(given + [dict(b.nodes[-1].parameters)])))


LOADING_SPECS = {
    "rack_top_y": _m(0.6, 1.4), "part_rest_z": _m(0.06, 0.29),
    "bench_top_y": _m(0.7, 1.1), "bench_depth": _m(0.4, 0.8),
    "hinge_side": ParamSpec(unit="side", choices=("left", "right")),
}


def loading_station(rack_top_y=1.0, part_rest_z=0.2, bench_top_y=0.9, bench_depth=0.6,
                    hinge_side="left", facts=None):
    """registry://workstation/loading. Load a part from a rack onto a guarded bench."""
    given = dict(rack_top_y=rack_top_y, part_rest_z=part_rest_z, bench_top_y=bench_top_y,
                 bench_depth=bench_depth)
    for name, value in given.items():
        _bounded(name, value, LOADING_SPECS[name])
    if hinge_side not in LOADING_SPECS["hinge_side"].choices:
        raise ValueError(f"hinge_side = {hinge_side!r} must be 'left' or 'right'")
    facts = dict(facts or {})
    b = Builder("loading_station", evidence="parametric loading station; design assumptions")
    ry, y, d = rack_top_y, bench_top_y, bench_depth
    b.add("floor", (0, 0, 0), roles=("floor", "structural", "support"),
          boxes=[("slab", (-1.5, -0.05, -0.1), (1.8, 0, 2))])
    b.add("wall", (0, 0, 0), roles=("wall", "structural"), deps=("floor",),
          boxes=[("slab", (-1.5, 0, -0.1), (1.8, 2.5, 0))])
    b.add("rack", (-0.8, ry, 0), roles=("rack", "support"), material="steel", deps=("floor",),
          params={"top_y": ry}, specs={"top_y": LOADING_SPECS["rack_top_y"]},
          boxes=[("board", (-1.0, ry - 0.02, 0), (-0.6, ry, 0.35)),
                 ("post_left", (-1.0, 0, 0), (-0.97, ry - 0.02, 0.35)),
                 ("post_right", (-0.63, 0, 0), (-0.6, ry - 0.02, 0.35))],
          sites={"place": (-0.8, ry, part_rest_z)})
    z = part_rest_z
    b.add("part", (-0.8, ry, z), parent="rack", roles=("part", "graspable", "rests"),
          material="steel", deps=("rack",),
          boxes=[("body", (-0.86, ry, z - 0.05), (-0.74, ry + 0.08, z + 0.05))],
          params={"rest_z": z, **b.measured("part", facts)},
          specs={"rest_z": LOADING_SPECS["part_rest_z"]},
          sites={"grasp": (-0.8, ry + 0.08, z)})
    under = y - 0.04
    legs = [(f"leg{i}", (x, 0, zz), (x + 0.04, under, zz + 0.04))
            for i, (x, zz) in enumerate(((0, 0), (1.16, 0), (0, d - 0.04), (1.16, d - 0.04)))]
    posts = [(f"post_{side}", (x, y, d - 0.03), (x + 0.03, y + 0.52, d))
             for side, x in (("left", 0.17), ("right", 1.0))]
    low, high, face = y + 0.02, y + 0.5, d + 0.012
    # sides and roof back onto the wall, so the closed guard is the only way in
    screens = [(f"screen_{side}", (x, y, 0), (x + 0.012, high, d))
               for side, x in (("left", 0.17), ("right", 1.018))]
    screens.append(("screen_top", (0.17, high, 0), (1.03, high + 0.012, d)))
    b.add("bench", (0.6, y, d / 2), roles=("bench", "support"), material="steel", deps=("floor",),
          params={"top_y": y, "depth": d, "task.requires": "guard.open"},
          specs={"top_y": LOADING_SPECS["bench_top_y"], "depth": LOADING_SPECS["bench_depth"]},
          boxes=[("top", (0, under, 0), (1.2, y, d)), *legs, *posts, *screens],
          sites={"place": (0.6, y, d / 2)})
    b.add("guard", (0.6, low, d), parent="bench", roles=("guard", "panel", "openable"),
          material="polycarbonate", boxes=[("panel", (0.17, low, d), (1.03, high, face))],
          params={"hinge_side": hinge_side, "task.handle": "guard_handle"},
          specs={"hinge_side": LOADING_SPECS["hinge_side"]})
    left = hinge_side == "left"
    hx, hy = (0.99 if left else 0.21), y + 0.12
    b.add("guard_handle", (hx, hy, face), parent="guard", roles=("handle", "graspable"),
          material="steel", deps=("guard",),
          cylinders=[("bar", (hx, hy, face + 0.03), 0.008, 0.12, "y")],
          boxes=[("post_low", (hx - 0.005, hy - 0.05, face), (hx + 0.005, hy - 0.04, face + 0.023)),
                 ("post_high", (hx - 0.005, hy + 0.04, face),
                  (hx + 0.005, hy + 0.05, face + 0.023))],
          sites={"grip": (hx, hy, face + 0.03)})
    b.joint("guard_hinge", "guard", (0.17 if left else 1.03, low, d),
            (0, -1 if left else 1, 0), (0, 1.9))
    bz = d - 0.07
    b.add("start_button", (1.13, y, bz), parent="bench", roles=("button", "control", "operable"),
          material="plastic", deps=("bench",), params={"task.requires": "guard.closed"},
          boxes=[("cap", (1.1, y, bz - 0.03), (1.16, y + 0.03, bz + 0.03))],
          sites={"press": (1.13, y + 0.03, bz)})
    b.add("entry", (-1.2, 0, 1.5), roles=("frame",), sites={"pose": (-1.2, 0, 1.5)})
    if facts:
        raise KeyError(f"unknown facts: {sorted(facts)}")
    supplied = [b.nodes[3].parameters]
    return b.build(sha256(canonical_json([given, hinge_side, supplied])))


def load_device(path=None):
    """A device envelope. Without a measured spec only the labeled fixture is available."""
    data = json.loads((path or ASSETS / "devices" / "powered-chair.fixture.json").read_text())
    if data["schema"] != "human-sim.device-envelope.draft-1" or data["units"] != "m":
        raise ValueError("unsupported device spec")
    return data


def place_device(cs, spec, x, z, yaw=0.0):
    """Add a device envelope to a scene. Its front faces -z at yaw 0."""
    node_id = f"device.{spec['id']}"
    if any(n.id == node_id for n in cs.scene.nodes):
        raise ValueError(f"{node_id} is already placed")
    b = Builder(cs.name, spec["provenance"], spec["note"])
    b.add(node_id, (0, 0, 0), roles=("device",),
          boxes=[(part["name"], part["min"], part["max"]) for part in spec["parts"]])
    node = b.nodes[0].model_copy(update={
        "local": to_transform(pose((x, 0, z), axis_angle((0, 1, 0), yaw)))})
    data = dict(cs)
    data["assets"] = {**cs.assets, **b.assets}
    data["scene"] = cs.scene.model_copy(update={"nodes": (*cs.scene.nodes, node), "assets": data["assets"]})
    data["evidence"] = {**cs.evidence, **b.evidence}
    missing = [Unresolved(node=node_id, fact=f, reason="fixture envelope, not a measured device")
               for f in ("measured_envelope", "mass_kg")]
    data["unresolved"] = (*cs.unresolved, *missing)
    data["schema"] = data.pop("schema_id")
    return CompiledScene(**data)
