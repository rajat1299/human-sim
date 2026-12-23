"""Mesh input (OBJ, STL, glTF/GLB) and GLB output.

Imported coordinates are converted to the canonical frame exactly once, here:
p_canonical = R_up @ (scale * p_source) - origin_shift.
Scene.inverse maps canonical points back to source metres; divide by Scene.scale.
"""
import base64
import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from contracts import Node, Scene

from .frames import Z_UP_TO_Y_UP, apply, from_transform, invert, pose, to_transform
from .records import CompiledScene, Provenance, Shape, Unresolved, parameter_fields, sha256

MAX_BYTES = 256 * 1024 * 1024
UNITS = {"m": 1.0, "mm": 0.001}


def read_bytes(path):
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"{path.name} exceeds {MAX_BYTES} bytes")
    return path.read_bytes()


@dataclass
class Part:
    """One source element in canonical world coordinates."""
    id: str
    world: np.ndarray  # rigid node frame
    meshes: list  # [(vertices in node frame, triangles)]
    parent: str | None = None
    roles: tuple = ()
    source: str = "mesh"
    confidence: float = 1.0
    evidence: str = ""
    error: float = 0.0
    params: dict = field(default_factory=dict)
    specs: dict = field(default_factory=dict)
    sites: dict = field(default_factory=dict)
    deps: tuple = ()
    meta: dict = field(default_factory=dict)


def components(vertices, triangles):
    """Weld coincident vertices and split into connected pieces, dropping degenerate triangles."""
    v = np.asarray(vertices, float).reshape(-1, 3)
    t = np.asarray(triangles, int).reshape(-1, 3)
    if len(t) and (t.min() < 0 or t.max() >= len(v)):
        raise ValueError("triangle index out of range")
    if not np.isfinite(v).all():
        raise ValueError("nonfinite vertex")
    _, first, inverse = np.unique(np.round(v, 6), axis=0, return_index=True, return_inverse=True)
    v, t = v[first], inverse.reshape(-1)[t]
    t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
    parent = np.arange(len(v))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in t:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    groups = {}
    for tri in t:
        groups.setdefault(find(tri[0]), []).append(tri)
    out = []
    for tris in groups.values():
        tris = np.array(tris)
        used, local = np.unique(tris, return_inverse=True)
        out.append((v[used], local.reshape(-1, 3)))
    return _keep_cavities(out)


def _keep_cavities(pieces):
    """A shell inside another and wound the opposite way is the wall of a cavity.

    Keep the two as one surface, so containment is judged by ray parity. Apart, the
    outer shell alone would be filled in as a solid.
    """
    if len(pieces) < 2:
        return pieces
    signed, boxes = [], []
    for v, t in pieces:
        tri = v[t] - v.mean(0)
        signed.append(np.einsum("ij,ij->", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])))
        boxes.append((v.min(0), v.max(0)))
    group = list(range(len(pieces)))
    for inner, (low, high) in enumerate(boxes):
        hosts = [j for j, (a, b) in enumerate(boxes)
                 if signed[j] * signed[inner] < 0 and (a < low).all() and (high < b).all()]
        if hosts:
            host = min(hosts, key=lambda j: np.prod(boxes[j][1] - boxes[j][0]))
            old, new = group[inner], group[host]
            group = [new if g == old else g for g in group]
    out = []
    for key in dict.fromkeys(group):
        chosen = [piece for piece, g in zip(pieces, group) if g == key]
        offsets = np.cumsum([0] + [len(v) for v, _ in chosen[:-1]])
        out.append((np.vstack([v for v, _ in chosen]),
                    np.vstack([t + o for (_, t), o in zip(chosen, offsets)])))
    return out


def assemble(name, parts, source_sha, *, units="m", up="y", scale=None, origin_shift=(0, 0, 0),
             joints=(), joint_kinds=None, unresolved=(), expected=(), missing=(),
             georeference=None):
    """Canonical Parts -> CompiledScene. Geometry must already be converted."""
    by_id = {p.id: p for p in parts}
    if len(by_id) != len(parts):
        raise ValueError("duplicate element id")
    nodes, assets, sites, specs, evidence, meta = [], {}, {}, {}, {}, {}
    for p in parts:
        local = invert(by_id[p.parent].world) @ p.world if p.parent else p.world
        names = []
        for vertices, triangles in p.meshes:
            names.append(f"{p.id}/mesh{len(names)}")
            assets[names[-1]] = Shape(
                kind="mesh", error=p.error,
                vertices=tuple(tuple(map(float, v)) for v in vertices),
                triangles=tuple(tuple(map(int, t)) for t in triangles))
        key = f"{p.source}:{p.id}"
        evidence[key] = Provenance(source=p.source, confidence=p.confidence, evidence=p.evidence)
        nodes.append(Node(id=p.id, parent=p.parent, local=to_transform(local), render=tuple(names),
                          collision=tuple(names), material=None, roles=tuple(p.roles),
                          provenance=key, uncertainty_m=p.error, parameters=p.params,
                          dependencies=tuple(p.deps), sites=p.sites, **parameter_fields(p.specs)))
        specs.update({f"{p.id}.{k}": v for k, v in p.specs.items()})
        if p.sites:
            sites[p.id] = p.sites
        if p.meta:
            meta[p.id] = p.meta
    rotation = Z_UP_TO_Y_UP[:3, :3] if up == "z" else np.eye(3)
    scene = Scene(schema="human-sim.scene.v1", units="si", source_frame=f"{up}_up_{units}",
                  scale=UNITS[units] if scale is None else scale, origin_shift=tuple(map(float, origin_shift)),
                  inverse=to_transform(pose(rotation.T @ origin_shift, rotation.T)),
                  nodes=tuple(nodes), assets=assets,
                  joints=tuple(j.model_copy(update={"kind": joint_kinds[j.id]}) for j in joints))
    return CompiledScene(
        name=name, scene=scene, assets=assets, joint_kinds=joint_kinds or {}, sites=sites,
        parameter_specs=specs, evidence=evidence, unresolved=tuple(unresolved),
        expected_elements=tuple(expected), missing_elements=tuple(missing),
        source_sha256=source_sha, georeference=georeference or {}, meta=meta)


def _converter(units, up):
    if units not in UNITS or up not in ("y", "z"):
        raise ValueError("mesh input needs explicit units ('m' or 'mm') and up axis ('y' or 'z')")
    rotation = Z_UP_TO_Y_UP[:3, :3] if up == "z" else np.eye(3)
    return lambda v: apply(pose(rotation=rotation), np.asarray(v, float) * UNITS[units])


def _mesh_part(node_id, vertices, triangles):
    return Part(node_id, np.eye(4), components(vertices, triangles),
                evidence="geometry only; semantics, mass and material are unknown")


def _mesh_scene(path, raw, parts, units, up):
    missing = [p.id for p in parts if not p.meshes]
    unresolved = [Unresolved(node=p.id, fact="semantics", reason="mesh input carries none")
                  for p in parts]
    return assemble(path.stem, parts, sha256(raw), units=units, up=up, unresolved=unresolved,
                    expected=[p.id for p in parts], missing=missing)


def _convex_polygon(points):
    edges = np.roll(points, -1, 0) - points
    turns = np.cross(edges, np.roll(edges, -1, 0))
    normal = turns.sum(0)  # a fan over a concave face would fill its notch
    return bool((turns @ normal >= -1e-9 * np.linalg.norm(normal)).all())


def load_obj(path, units=None, up=None):
    path = Path(path)
    raw = read_bytes(path)
    convert = _converter(units, up)
    vertices, groups, current = [], {}, path.stem
    for line in raw.decode("utf-8", "replace").splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "v":
            vertices.append([float(x) for x in fields[1:4]])
        elif fields[0] in ("o", "g"):
            current = " ".join(fields[1:]) or path.stem
        elif fields[0] == "f":
            index = [int(x.split("/")[0]) for x in fields[1:]]
            index = [i - 1 if i > 0 else len(vertices) + i for i in index]
            if len(index) > 3 and not _convex_polygon(np.array(vertices, float)[index]):
                raise ValueError("concave polygon face; triangulate the mesh before import")
            groups.setdefault(current, []).extend(
                (index[0], index[i], index[i + 1]) for i in range(1, len(index) - 1))
    if not groups:
        raise ValueError("OBJ has no faces")
    v = convert(vertices)
    return _mesh_scene(path, raw, [_mesh_part(k, v, t) for k, t in groups.items()], units, up)


def load_stl(path, units=None, up=None):
    path = Path(path)
    raw = read_bytes(path)
    convert = _converter(units, up)
    count = struct.unpack_from("<I", raw, 80)[0] if len(raw) >= 84 else -1
    if len(raw) == 84 + 50 * count:
        record = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        v = np.frombuffer(raw, record, count, 84)["v"].reshape(-1, 3)
    else:
        v = np.array(re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", raw), float)
    if not len(v) or len(v) % 3:
        raise ValueError("not a triangle STL")
    part = _mesh_part(path.stem, convert(v), np.arange(len(v)).reshape(-1, 3))
    return _mesh_scene(path, raw, [part], units, up)


def _gltf_document(path, raw):
    if raw[:4] != b"glTF":
        return json.loads(raw), None
    document, binary, offset = None, None, 12
    while offset + 8 <= len(raw):
        length, kind = struct.unpack_from("<I4s", raw, offset)
        chunk = raw[offset + 8:offset + 8 + length]
        if kind == b"JSON":
            document = json.loads(chunk)
        elif kind == b"BIN\0":
            binary = chunk
        offset += 8 + length
    return document, binary


def _accessor(doc, buffers, index):
    a = doc["accessors"][index]
    if "sparse" in a or "bufferView" not in a:
        raise ValueError("sparse accessors are not supported")
    view = doc["bufferViews"][a["bufferView"]]
    dtype = {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
    width = {"SCALAR": 1, "VEC3": 3}[a["type"]]
    size = np.dtype(dtype).itemsize * width
    stride = view.get("byteStride") or size
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    data = buffers[view["buffer"]]
    if start < 0 or start + stride * (a["count"] - 1) + size > len(data):
        raise ValueError("accessor reads past its buffer")
    rows = np.frombuffer(data, np.uint8)
    picked = (start + stride * np.arange(a["count"]))[:, None] + np.arange(size)
    return np.frombuffer(rows[picked].tobytes(), dtype).reshape(a["count"], width)


def _gltf_local(node):
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T  # glTF is column-major
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    norm = (x * x + y * y + z * z + w * w) ** 0.5
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    return pose(node.get("translation", (0, 0, 0)), r * np.array(node.get("scale", (1, 1, 1))))


def load_gltf(path):
    """glTF 2.0 is already metres and y-up. Node scale is baked into vertices."""
    path = Path(path)
    raw = read_bytes(path)
    doc, binary = _gltf_document(path, raw)
    if doc.get("asset", {}).get("version") != "2.0":
        raise ValueError("only glTF 2.0 is supported")
    if doc.get("extensionsRequired"):
        raise ValueError(f"required extensions: {doc['extensionsRequired']}")
    buffers, digests = [], [raw]
    for buffer in doc.get("buffers", []):
        uri = buffer.get("uri")
        if uri is None:
            buffers.append(binary)
        elif uri.startswith("data:"):
            buffers.append(base64.b64decode(uri.split(",", 1)[1]))
        else:
            target = (path.parent / uri).resolve()
            if not target.is_relative_to(path.parent.resolve()):
                raise ValueError("buffer path leaves the asset directory")
            buffers.append(read_bytes(target))
            digests.append(buffers[-1])

    nodes = doc.get("nodes", [])
    parents = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            if child in parents:
                raise ValueError("glTF node has two parents")
            parents[child] = i
    names = [n.get("extras", {}).get("id") or n.get("name") or f"node{i}"
             for i, n in enumerate(nodes)]
    if len(set(names)) != len(names):
        raise ValueError("duplicate node name")

    def world(i, seen=()):
        if i in seen:
            raise ValueError("glTF node cycle")
        local = _gltf_local(nodes[i])
        return world(parents[i], (*seen, i)) @ local if i in parents else local

    # only the active scene is built; other scenes and orphan nodes are alternatives
    if doc.get("scenes"):
        stack, active = list(doc["scenes"][doc.get("scene", 0)].get("nodes", [])), set()
        while stack:
            i = stack.pop()
            if i not in active:
                active.add(i)
                stack += nodes[i].get("children", [])
    else:
        active = set(range(len(nodes)))

    parts, missing = [], []
    for i, node in enumerate(nodes):
        if i not in active:
            continue
        full = world(i)
        u, _, vt = np.linalg.svd(full[:3, :3])
        if np.linalg.det(u @ vt) < 0:
            u[:, -1] *= -1
        rigid = pose(full[:3, 3], u @ vt)
        residual = invert(rigid) @ full  # scale, shear, mirroring
        flipped = np.linalg.det(residual[:3, :3]) < 0
        meshes = []
        for primitive in doc["meshes"][node["mesh"]]["primitives"] if "mesh" in node else ():
            if primitive.get("mode", 4) != 4 or "POSITION" not in primitive.get("attributes", {}):
                missing.append(names[i])
                continue
            v = _accessor(doc, buffers, primitive["attributes"]["POSITION"]).astype(float)
            t = (_accessor(doc, buffers, primitive["indices"]).reshape(-1).astype(int)
                 if "indices" in primitive else np.arange(len(v))).reshape(-1, 3)
            v = apply(residual, v)
            meshes += components(v, t[:, ::-1] if flipped else t)
        parts.append(Part(
            names[i], rigid, meshes, parent=names[parents[i]] if i in parents else None,
            roles=tuple(node.get("extras", {}).get("roles", ())), source="gltf",
            evidence=f"glTF node {i} of {path.name}"))
    unresolved = [Unresolved(node=p.id, fact="semantics", reason="glTF node declares no role")
                  for p in parts if p.meshes and not p.roles]
    return assemble(path.stem, parts, sha256(b"".join(digests)), unresolved=unresolved,
                    expected=[names[i] for i, n in enumerate(nodes) if "mesh" in n and i in active],
                    missing=sorted(set(missing)))


def to_glb(cs):
    """Visual layer as GLB with the same node ids, hierarchy and roles (rest pose)."""
    from .scene import tessellate
    doc = {"asset": {"version": "2.0", "generator": "human-sim world"}, "scene": 0,
           "scenes": [{"nodes": []}], "nodes": [], "meshes": [], "accessors": [],
           "bufferViews": []}
    binary = bytearray()

    def accessor(array, component, kind, target, **extra):
        data = array.tobytes()
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary),
                                   "byteLength": len(data), "target": target})
        binary.extend(data + b"\0" * (-len(data) % 4))
        doc["accessors"].append({"bufferView": len(doc["bufferViews"]) - 1,
                                 "componentType": component, "count": len(array),
                                 "type": kind, **extra})
        return len(doc["accessors"]) - 1

    index = {n.id: i for i, n in enumerate(cs.scene.nodes)}
    for n in cs.scene.nodes:
        entry = {"name": n.id, "matrix": [float(x) for x in from_transform(n.local).T.flat],
                 "extras": {"roles": list(n.roles)}}
        primitives = []
        for name in n.render:
            v, t = tessellate(cs.assets[name])
            v = v.astype("<f4")
            primitives.append({"attributes": {"POSITION": accessor(
                v, 5126, "VEC3", 34962, min=v.min(0).tolist(), max=v.max(0).tolist())},
                "indices": accessor(t.astype("<u4").reshape(-1), 5125, "SCALAR", 34963)})
        if primitives:
            doc["meshes"].append({"name": n.id, "primitives": primitives})
            entry["mesh"] = len(doc["meshes"]) - 1
        doc["nodes"].append(entry)
        if n.parent:
            continue
        doc["scenes"][0]["nodes"].append(index[n.id])
    for n in cs.scene.nodes:
        if n.parent:
            doc["nodes"][index[n.parent]].setdefault("children", []).append(index[n.id])
    doc["buffers"] = [{"byteLength": len(binary)}]
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    chunks = struct.pack("<I4s", len(text), b"JSON") + text
    chunks += struct.pack("<I4s", len(binary), b"BIN\0") + bytes(binary)
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks
