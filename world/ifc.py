"""IFC import and export with IfcOpenShell (optional dependency).

The geometry iterator returns local vertices and one world placement, both in
metres. The placement is applied once. IFC is z-up; node frames are y-up.
"""
import json
import re
import uuid
from pathlib import Path

import numpy as np

from contracts import Joint

from .frames import Z_UP_TO_Y_UP, pose
from .mesh import MAX_BYTES, Part, assemble, components
from .records import ParamSpec, Unresolved, sha256

PSET = "HumanSim"
C = Z_UP_TO_Y_UP[:3, :3]
LARGE_COORDINATE = 10_000.0
NOT_ELEMENTS = ("IfcFeatureElement", "IfcVirtualElement", "IfcSpace", "IfcBuilding",
                "IfcBuildingStorey", "IfcSpatialZone", "IfcAnnotation", "IfcGrid", "IfcPort")
# representation identifiers (lower case). Anything in neither list makes the element incomplete.
SOLID = ("body", "body-fallback", "facetation", "")
NOT_SOLID = ("axis", "footprint", "box", "annotation", "profile", "reference", "clearance",
             "lighting", "cog", "surveypoints")
SYNONYMS = {"teacup": "cup", "mug": "cup", "shelve": "shelf", "bookshelf": "shelf",
            "countertop": "counter", "worktop": "counter", "tabletop": "table",
            "washbasin": "basin"}
KEYWORDS = {"shelf": ("shelf", "support"), "cup": ("cup", "graspable", "container", "rests"),
            "table": ("table", "support"), "handle": ("handle", "graspable"),
            "counter": ("counter", "support"), "faucet": ("faucet", "control", "water_source", "operable"),
            "basin": ("basin", "receptacle"), "sink": ("basin", "receptacle"),
            "cabinet": ("cabinet", "storage"), "cupboard": ("cabinet", "storage"), "door": ("door", "panel", "openable")}


def _ifc():
    try:
        import ifcopenshell
        import ifcopenshell.geom
        import ifcopenshell.util.element
        import ifcopenshell.util.unit
    except ImportError as error:  # pragma: no cover
        raise ImportError("IFC support needs ifcopenshell (world/requirements-ifc.txt)") from error
    return ifcopenshell


def _placement(element):
    """World matrix in file units from the placement chain (IFC axes)."""
    import ifcopenshell.util.placement
    return ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)


def _canonical(matrix_ifc, scale):
    """IFC world placement (file units) -> canonical node frame."""
    return pose(C @ matrix_ifc[:3, 3] * scale, C @ matrix_ifc[:3, :3] @ C.T)


def _elements(f):
    """(physical elements, HumanSim frame annotations)."""
    ifc = _ifc()
    # every element, plus any other product that has a body (proxies, for instance)
    physical = [e for e in f.by_type("IfcProduct")
                if not any(e.is_a(kind) for kind in NOT_ELEMENTS)
                and (e.is_a("IfcElement") or e.Representation)]
    frames = [e for e in f.by_type("IfcAnnotation")
              if ifc.util.element.get_psets(e).get(PSET)]
    return physical, frames


def _roles(element):
    by_class = {"IfcWall": ("wall", "structural"), "IfcWallStandardCase": ("wall", "structural"),
                "IfcDoor": ("door", "panel", "openable"), "IfcElectricAppliance": ("appliance",)}
    if element.is_a() in by_class:
        return by_class[element.is_a()], 0.8, f"IFC class {element.is_a()}"
    if element.is_a("IfcSlab"):
        floor = getattr(element, "PredefinedType", None) in (None, "FLOOR", "BASESLAB")
        return (("floor", "structural") if floor else ("slab",)), 0.8, "IFC slab predefined type"
    name = f"{element.Name or ''} {getattr(element, 'ObjectType', None) or ''}".lower()
    words = set(re.findall(r"[a-z]+", name))  # whole words: a cupboard is not a cup
    words = {SYNONYMS.get(w, w) for w in words | {w.removesuffix("s") for w in words}}
    for word, roles in KEYWORDS.items():
        if word in words:
            return roles, 0.5, f"name contains '{word}'"
    return (), 0.0, "no affordance inferred"


def _bodies(element):
    """(representations that make up the element's solid, identifiers not known either way)."""
    bodies, unknown = [], []
    for representation in element.Representation.Representations if element.Representation else ():
        kind = (representation.RepresentationIdentifier or "").lower()
        if kind in SOLID:
            bodies.append(representation)
        elif kind not in NOT_SOLID:
            unknown.append(representation.RepresentationIdentifier)
    return bodies, unknown


def _sources(representation):
    """Representation ids the geometry iterator may report for this representation."""
    ids = {representation.id()}
    for item in representation.Items:
        if item.is_a("IfcMappedItem"):
            ids |= _sources(item.MappingSource.MappedRepresentation)
    return ids


def _assembled(element, geometry):
    """An aggregate without its own body is complete when its parts converted."""
    parts = [p for rel in getattr(element, "IsDecomposedBy", ()) for p in rel.RelatedObjects]
    return (not any(_bodies(element)) and bool(parts)
            and all(p in geometry or _assembled(p, geometry) for p in parts))


def _leaves(item):
    """The solids and shells an item is made of. Half-spaces only trim other solids."""
    if item.is_a("IfcMappedItem"):
        parts = item.MappingSource.MappedRepresentation.Items
    elif item.is_a("IfcBooleanResult"):
        parts = (item.FirstOperand, item.SecondOperand)
    elif item.is_a("IfcCsgSolid"):
        parts = (item.TreeRootExpression,)
    elif item.is_a("IfcShellBasedSurfaceModel"):
        parts = item.SbsmBoundary
    elif item.is_a("IfcFaceBasedSurfaceModel"):
        parts = item.FbsmFaces
    elif item.is_a("IfcHalfSpaceSolid"):
        return []
    else:
        return [item]
    return [leaf for part in parts for leaf in _leaves(part)]


def _converts(representation, settings, cache):
    """True when every solid in the representation converts on its own.

    The merged result cannot show this: a failed solid simply leaves no faces.
    """
    ifc = _ifc()
    for leaf in (x for item in representation.Items for x in _leaves(item)):
        if leaf.id() not in cache:
            try:
                cache[leaf.id()] = len(ifc.geom.create_shape(settings, leaf).faces) > 0
            except Exception:  # any converter failure means the solid is not there
                cache[leaf.id()] = False
        if not cache[leaf.id()]:
            return False
    return True


def _problems(element, yielded, settings, cache):
    """Why this element's geometry cannot be called complete.

    Everything the file lists for it (body solids, openings, projections) must be accounted for.
    """
    bodies, unknown = _bodies(element)
    out = [f"unrecognised representation '{name}'" for name in unknown]
    if not all(_converts(r, settings, cache) for r in bodies):
        out.append("only some of its solids converted")
    if yielded and not all(_sources(r) & yielded for r in bodies):
        out.append("a body representation produced no geometry")
    whole = element
    while whole is not None:  # openings and projections of an aggregate apply to its parts
        if getattr(whole, "HasProjections", ()):
            out.append("projections are not converted")
        for relation in getattr(whole, "HasOpenings", ()):
            holes = _bodies(relation.RelatedOpeningElement)[0]
            if not (holes and all(_converts(r, settings, cache) for r in holes)):
                out.append("an opening did not convert")
        whole = next((r.RelatingObject for r in getattr(whole, "Decomposes", ())), None)
    return out


def _hinge_side(element):
    ifc = _ifc()
    kind = ifc.util.element.get_type(element)
    operation = getattr(element, "OperationType", None) or getattr(kind, "OperationType", None)
    return {"SINGLE_SWING_LEFT": "left", "SINGLE_SWING_RIGHT": "right"}.get(operation)


def load_ifc(path, overrides=None):
    """overrides: {"bindings": {scene_id: GlobalId}, "<id>.hinge_side": "left", "<id>.mass_kg": 0.3}"""
    ifc = _ifc()
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"{path.name} exceeds {MAX_BYTES} bytes")
    raw = path.read_bytes()
    f = ifc.open(str(path))
    overrides = dict(overrides or {})
    scale = ifc.util.unit.calculate_unit_scale(f)  # file length unit in metres
    physical, frames = _elements(f)
    records = {e: json.loads(ifc.util.element.get_psets(e).get(PSET, {}).get("record", "{}"))
               for e in physical + frames}

    bindings = overrides.pop("bindings", {})
    by_guid = {guid: name for name, guid in bindings.items()}
    if len(by_guid) != len(bindings) or not by_guid.keys() <= {e.GlobalId for e in records}:
        raise ValueError("bindings must name distinct existing GlobalIds")
    ids = {e: by_guid.get(e.GlobalId) or records[e].get("node_id") or e.GlobalId for e in records}

    geometry, representation, converted, yielded = {}, {}, {}, {}
    settings = ifc.geom.settings()
    wanted = {e: {i for r in _bodies(e)[0] for i in _sources(r)} for e in physical}
    shaped = [e for e in physical if wanted[e]]
    if shaped:
        iterator = ifc.geom.iterator(settings, f, 1, include=shaped)
        if iterator.initialize():
            while True:
                shape = iterator.get()
                element = f.by_guid(shape.guid)
                matrix = np.array(shape.transformation.matrix).reshape(4, 4).T  # column-major, m
                vertices = np.array(shape.geometry.verts).reshape(-1, 3)
                source_id = int(str(shape.geometry.id).split("-")[0])
                if len(vertices) and source_id in wanted[element]:
                    yielded.setdefault(element, set()).add(source_id)
                    faces = np.array(shape.geometry.faces).reshape(-1, 3)
                    items = np.array(shape.geometry.item_ids)
                    # one solid per representation item, so touching parts stay separate
                    groups = [faces[items == i] for i in dict.fromkeys(items.tolist())]
                    if element in geometry:  # one result per representation: keep them all
                        _, earlier, previous = geometry[element]
                        groups = previous + [group + len(earlier) for group in groups]
                        vertices = np.vstack([earlier, vertices])
                    geometry[element] = (matrix, vertices, groups)
                    representation[element] = str(shape.geometry.id)
                if not iterator.next():
                    break

    worlds = {}
    for e in records:
        if e in geometry:
            matrix = geometry[e][0]
            worlds[e] = pose(C @ matrix[:3, 3], C @ matrix[:3, :3] @ C.T)
        else:
            worlds[e] = _canonical(_placement(e), scale)

    shift = np.zeros(3)
    if worlds and max(np.abs(w[:3, 3]).max() for w in worlds.values()) > LARGE_COORDINATE:
        shift = np.floor(np.min([w[:3, 3] for w in worlds.values()], axis=0))
        for w in worlds.values():
            w[:3, 3] -= shift

    owner = {e.ObjectPlacement.id(): e for e in records if e.ObjectPlacement}

    def parent_of(e):
        placement = e.ObjectPlacement.PlacementRelTo if e.ObjectPlacement else None
        while placement is not None:
            if placement.id() in owner and owner[placement.id()] is not e:
                return owner[placement.id()]
            placement = placement.PlacementRelTo
        return None

    parts, joints, kinds, unresolved, missing = [], [], {}, [], []
    for e, record in records.items():
        node_id = ids[e]
        parent = parent_of(e)
        meshes = []
        if e in geometry:
            _, vertices, faces = geometry[e]
            meshes = [part for group in faces for part in components(vertices @ C.T, group)]
        problems = _problems(e, yielded.get(e, set()), settings, converted) if e in physical else []
        if e in physical and e not in geometry and not _assembled(e, geometry):
            problems.insert(0, "no convertible solid")
        if problems:
            missing.append(e.GlobalId)
            unresolved.append(Unresolved(node=node_id, fact="geometry", reason=problems[0]))
        if "roles" in record:
            roles, confidence, why, source = record["roles"], 1.0, f"{PSET} property set", "ifc"
        else:
            roles, confidence, why = _roles(e)
            source = "inferred"
        element_type = ifc.util.element.get_type(e)
        psets = {k: v for k, v in ifc.util.element.get_psets(e).items() if k != PSET}
        meta = {"global_id": e.GlobalId, "class": e.is_a(),
                "representation_id": representation.get(e, ""),
                "type": element_type.Name or element_type.GlobalId if element_type else "",
                "property_sets": json.dumps(psets, sort_keys=True, default=str)}
        params = dict(record.get("params", {}))
        if "graspable" in roles:
            for fact in ("mass_kg", "friction"):
                value = overrides.pop(f"{node_id}.{fact}", None)
                if value is not None:
                    params[fact] = float(value)
                elif fact not in params:
                    unresolved.append(Unresolved(node=node_id, fact=fact,
                                                 reason="IFC supplies no measurement"))
        deps = [d for d in record.get("deps", []) if d in ids.values()]
        parts.append(Part(
            node_id, worlds[e], meshes, parent=ids[parent] if parent else None,
            roles=tuple(roles), source=source, confidence=confidence, evidence=why,
            error=record.get("error", 0.0), params=params,
            specs={k: ParamSpec.model_validate_json(json.dumps(v))
                   for k, v in record.get("specs", {}).items()},
            sites={k: tuple(v) for k, v in record.get("sites", {}).items()},
            deps=tuple(deps), meta=meta))

        side = overrides.pop(f"{node_id}.hinge_side", None)
        if side is not None and side not in ("left", "right"):
            raise ValueError("hinge_side must be 'left' or 'right'")
        if "joint" in record:
            data = record["joint"]
            kinds[data["joint"]["id"]] = data["kind"]
            joints.append(Joint.model_validate_json(json.dumps(data["joint"])))
            for fact in ("damping", "friction", "latch"):
                if data["joint"][fact] is None:
                    unresolved.append(Unresolved(node=node_id, fact=f"{data['joint']['id']}.{fact}",
                                                 reason="no measurement supplied"))
        elif "door" in roles and e.is_a("IfcDoor") and len(meshes) > 1:
            unresolved.append(Unresolved(
                node=node_id, fact="hinge_leaf",
                reason="several solids; the leaf cannot be told from the frame"))
        elif "door" in roles and e.is_a("IfcDoor"):
            inferred = _hinge_side(e)
            chosen = side or inferred
            if not (chosen and parent and meshes):
                reason = ("hinge side unknown" if not chosen else
                          "door has no parent placement or no geometry to hinge from")
                unresolved.append(Unresolved(node=node_id, fact="hinge_side", reason=reason,
                                             choices=() if chosen else ("left", "right")))
                continue
            joints.append(_door_joint(node_id, ids[parent], meshes, chosen,
                                      np.linalg.inv(worlds[parent]) @ worlds[e]))
            kinds[joints[-1].id] = "revolute"
            unresolved.append(Unresolved(
                node=node_id, fact="hinge_limits",
                reason=f"limits assumed 0..90 deg; side from {'override' if side else 'OperationType'}"))
    if overrides:
        raise KeyError(f"unused overrides: {sorted(overrides)}")
    parts = _infer_support(parts)
    _declare_movable(parts)

    georeference = {}
    for conversion in f.by_type("IfcMapConversion") if f.schema != "IFC2X3" else ():
        georeference = {k: str(v) for k, v in conversion.get_info(recursive=False).items()
                        if k not in ("id", "type", "SourceCRS", "TargetCRS")}
    return assemble(
        path.stem, parts, sha256(raw), up="z", units="mm" if np.isclose(scale, 0.001)
        else "m" if np.isclose(scale, 1) else "other", scale=float(scale), origin_shift=shift,
        joints=joints, joint_kinds=kinds, unresolved=unresolved,
        expected=[e.GlobalId for e in physical], missing=missing, georeference=georeference)


def _infer_support(parts):
    """A resting object with no stated support gets the surface directly under it."""
    boxes = {}
    for p in parts:
        if p.meshes:
            v = np.vstack([m[0] for m in p.meshes]) @ p.world[:3, :3].T + p.world[:3, 3]
            boxes[p.id] = v.min(0), v.max(0)
    for p in parts:
        if "rests" not in p.roles or p.deps or p.id not in boxes:
            continue
        low, high = boxes[p.id]
        middle = ((low + high) / 2)[[0, 2]]
        under = [other.id for other in parts
                 if other.id != p.id and "support" in other.roles and other.id in boxes
                 and abs(boxes[other.id][1][1] - low[1]) <= 0.002
                 and (boxes[other.id][0][[0, 2]] <= middle).all()
                 and (middle <= boxes[other.id][1][[0, 2]]).all()]
        p.deps = tuple(under[:1])
    return parts


def _declare_movable(parts):
    """Foreign shelves and resting objects can be translated, so make that editable."""
    for p in parts:
        if not p.meshes or p.specs:
            continue
        v = np.vstack([m[0] for m in p.meshes]) @ p.world[:3, :3].T + p.world[:3, 3]
        low, high = v.min(0), v.max(0)
        values = {}
        if "shelf" in p.roles:
            values["top_y"] = high[1]
        if "rests" in p.roles:
            values.update(rest_x=(low[0] + high[0]) / 2, rest_z=(low[2] + high[2]) / 2)
        for key, value in values.items():
            p.params[key] = round(float(value), 6)
            p.specs[key] = ParamSpec(unit="m", increment=0.005)


def _door_joint(node_id, parent_id, meshes, side, local):
    """IFC doors: x along the width, +y the swing side, so canonical local -z."""
    v = np.vstack([m[0] for m in meshes])
    x = v[:, 0].min() if side == "left" else v[:, 0].max()
    hinge = np.array([x, v[:, 1].min(), v[:, 2].min()])  # on the face it swings toward
    pivot = local[:3, :3] @ hinge + local[:3, 3]
    axis = local[:3, :3] @ (0, 1 if side == "left" else -1, 0)
    return Joint(schema="human-sim.joint.v1", id=f"{node_id}_hinge", parent=parent_id,
                 child=node_id, pivot=tuple(map(float, pivot)),
                 axis=tuple(map(float, axis / np.linalg.norm(axis))), limits=(0.0, float(np.pi / 2)),
                 initial=0.0, damping=None, friction=None, drive=None, latch=None, contact_sites={})


def export_ifc(cs, path, units="m"):
    """Write a CompiledScene as IFC4 with deterministic GlobalIds. Meshes are tessellated."""
    from .scene import tessellate, world_transforms
    ifc = _ifc()
    scale = {"m": 1.0, "mm": 0.001}[units]
    f = ifc.file(schema="IFC4")
    f.header.file_name.time_stamp = "2026-01-01T00:00:00"

    def guid(key):
        return ifc.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, f"human-sim/{cs.name}/{key}").hex)

    def point(values):
        return f.create_entity("IfcCartesianPoint", tuple(float(v) for v in values))

    def direction(values):
        return f.create_entity("IfcDirection", tuple(float(v) for v in values))

    def axis_placement(matrix):
        return f.create_entity("IfcAxis2Placement3D", Location=point(matrix[:3, 3]),
                               Axis=direction(matrix[:3, 2]), RefDirection=direction(matrix[:3, 0]))

    unit = f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE",
                           **({"Prefix": "MILLI"} if units == "mm" else {}))
    context = f.create_entity(
        "IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3,
        Precision=1e-6, WorldCoordinateSystem=axis_placement(np.eye(4)))
    project = f.create_entity(
        "IfcProject", GlobalId=guid("project"), Name=cs.name,
        UnitsInContext=f.create_entity("IfcUnitAssignment", Units=[unit]),
        RepresentationContexts=[context])
    building = f.create_entity(
        "IfcBuilding", GlobalId=guid("building"), Name="building",
        ObjectPlacement=f.create_entity("IfcLocalPlacement",
                                        RelativePlacement=axis_placement(np.eye(4))))
    f.create_entity("IfcRelAggregates", GlobalId=guid("aggregate"), RelatingObject=project,
                    RelatedObjects=[building])

    worlds = world_transforms(cs)
    joints = {j.child: j for j in cs.scene.joints}
    placements, elements = {}, []

    def to_ifc(matrix):  # canonical node frame -> IFC z-up frame, file units
        return pose(C.T @ matrix[:3, 3] / scale, C.T @ matrix[:3, :3] @ C)

    def build(node):
        if node.id in placements:
            return
        world = to_ifc(worlds[node.id])
        relative_to = building.ObjectPlacement
        local = world
        if node.parent:
            build(cs.node(node.parent))
            relative_to = placements[node.parent]
            local = np.linalg.inv(to_ifc(worlds[node.parent])) @ world
        placements[node.id] = f.create_entity(
            "IfcLocalPlacement", PlacementRelTo=relative_to, RelativePlacement=axis_placement(local))
        shape, error = None, 0.0
        if node.collision:
            items = []
            for name in node.collision:
                asset = cs.assets[name]
                v, t = tessellate(asset)
                if asset.kind == "cylinder":
                    error = max(error, asset.radius * (1 - np.cos(np.pi / 32)))
                error = max(error, asset.error)
                items.append(f.create_entity(
                    "IfcTriangulatedFaceSet", Closed=True,
                    Coordinates=f.create_entity("IfcCartesianPointList3D",
                                                CoordList=(v @ C / scale).tolist()),
                    CoordIndex=(t + 1).tolist()))
            representation = f.create_entity(
                "IfcShapeRepresentation", ContextOfItems=context, RepresentationIdentifier="Body",
                RepresentationType="Tessellation", Items=items)
            shape = f.create_entity("IfcProductDefinitionShape", Representations=[representation])
        roles = node.roles
        kind = ("IfcAnnotation" if not node.collision else
                "IfcWall" if "wall" in roles else "IfcSlab" if "floor" in roles else
                "IfcDoor" if "door" in roles else
                "IfcSanitaryTerminal" if "basin" in roles else
                "IfcElectricAppliance" if "appliance" in roles else "IfcFurniture")
        element = f.create_entity(kind, GlobalId=guid(node.id), Name=node.id,
                                  ObjectPlacement=placements[node.id], Representation=shape)
        record = {
            "node_id": node.id, "roles": list(node.roles), "params": node.parameters,
            "deps": list(node.dependencies), "sites": cs.sites.get(node.id, {}), "error": error,
            "specs": {k.rpartition(".")[2]: v.model_dump(mode="json")
                      for k, v in cs.parameter_specs.items() if k.rpartition(".")[0] == node.id}}
        if node.id in joints:
            joint = joints[node.id]
            record["joint"] = {"kind": cs.joint_kinds[joint.id],
                               "joint": joint.model_dump(mode="json")}
        value = f.create_entity("IfcText", json.dumps(record, sort_keys=True))
        pset = f.create_entity(
            "IfcPropertySet", GlobalId=guid(f"{node.id}/pset"), Name=PSET,
            HasProperties=[f.create_entity("IfcPropertySingleValue", Name="record",
                                           NominalValue=value)])
        f.create_entity("IfcRelDefinesByProperties", GlobalId=guid(f"{node.id}/rel"),
                        RelatedObjects=[element], RelatingPropertyDefinition=pset)
        elements.append(element)

    for node in cs.scene.nodes:
        build(node)
    f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=guid("contains"),
                    RelatingStructure=building, RelatedElements=elements)
    f.write(str(path))


def move_elements(source, target, moves):
    """Copy an IFC file, translating elements. `moves`: {GlobalId: (world delta in canonical
    metres, {parameter: new value})}. Children placed relative to a moved element follow it."""
    ifc = _ifc()
    import ifcopenshell.util.placement
    f = ifc.open(str(source))
    scale = ifc.util.unit.calculate_unit_scale(f)
    for global_id, (delta, params) in moves.items():
        element = f.by_guid(global_id)
        placement = element.ObjectPlacement
        if placement is None or not placement.is_a("IfcLocalPlacement"):
            raise ValueError(f"{global_id} has no local placement to edit")
        parent = (ifcopenshell.util.placement.get_local_placement(placement.PlacementRelTo)
                  if placement.PlacementRelTo else np.eye(4))
        step = parent[:3, :3].T @ (C.T @ np.asarray(delta, float)) / scale
        axes = placement.RelativePlacement
        sole = len(placement.PlacesObject) == 1  # children of a shared placement stay put
        # entities may be shared between elements, so edit fresh copies
        location = f.create_entity("IfcCartesianPoint", tuple(
            float(a + b) for a, b in zip((*axes.Location.Coordinates, 0.0)[:3], step)))
        element.ObjectPlacement = f.create_entity(
            "IfcLocalPlacement", PlacementRelTo=placement.PlacementRelTo,
            RelativePlacement=f.create_entity(
                "IfcAxis2Placement3D", Location=location, Axis=axes.Axis,
                RefDirection=axes.RefDirection))
        for other in f.by_type("IfcLocalPlacement") if sole else ():
            if other.PlacementRelTo == placement:
                other.PlacementRelTo = element.ObjectPlacement
        if params:
            for relation in element.IsDefinedBy:
                definition = getattr(relation, "RelatingPropertyDefinition", None)
                if definition and definition.Name == PSET:
                    prop, = definition.HasProperties
                    record = json.loads(prop.NominalValue.wrappedValue)
                    record.setdefault("params", {}).update(params)
                    prop.NominalValue = f.create_entity(
                        "IfcText", json.dumps(record, sort_keys=True))
    f.write(str(target))
