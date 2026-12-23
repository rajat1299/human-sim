import json
import struct

import numpy as np
import pytest

from world import compile_scene, meshes, validate
from world.mesh import load_gltf, load_obj, load_stl, to_glb
from world.scene import tessellate
from world.records import Shape


def box_mesh(size=(1000, 500, 200)):
    v, t = tessellate(Shape(kind="box", size=(1.0, 1.0, 1.0)))
    return v * size, t


def write_obj(path, v, t, name="slab"):
    lines = [f"o {name}"] + [f"v {a} {b} {c}" for a, b, c in v]
    lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in t]
    path.write_text("\n".join(lines))


def extent(scene, node):
    v = meshes(scene)[node][0]
    return v.max(0) - v.min(0)


def test_obj_units_and_up_axis_convert_once(tmp_path):
    write_obj(tmp_path / "a.obj", *box_mesh())
    scene = load_obj(tmp_path / "a.obj", units="mm", up="z")
    assert extent(scene, "slab") == pytest.approx((1.0, 0.2, 0.5))
    assert scene.scene.scale == 0.001 and scene.scene.source_frame == "z_up_mm"
    assert any(u.fact == "semantics" for u in scene.unresolved)
    again = compile_scene(tmp_path / "a.obj", {"units": "mm", "up": "z"})
    assert again.digest == scene.digest
    with pytest.raises(ValueError):
        load_obj(tmp_path / "a.obj")


@pytest.mark.parametrize("binary", [True, False])
def test_stl(tmp_path, binary):
    v, t = box_mesh((1, 0.5, 0.2))
    path = tmp_path / "a.stl"
    if binary:
        body = b"".join(struct.pack("<12fH", 0, 0, 0, *v[tri].reshape(-1), 0) for tri in t)
        path.write_bytes(bytes(80) + struct.pack("<I", len(t)) + body)
    else:
        text = "solid a\n" + "".join(
            "facet normal 0 0 0\nouter loop\n" + "".join(
                f"vertex {p[0]} {p[1]} {p[2]}\n" for p in v[tri]) + "endloop\nendfacet\n"
            for tri in t)
        path.write_text(text)
    scene = load_stl(path, units="m", up="y")
    assert extent(scene, "a") == pytest.approx((1, 0.5, 0.2))
    assert len(scene.assets) == 1


def test_bad_mesh_input_is_rejected(tmp_path):
    (tmp_path / "a.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 nan 0\nf 1 2 3\n")
    with pytest.raises(ValueError):
        load_obj(tmp_path / "a.obj", units="m", up="y")
    (tmp_path / "b.obj").write_text("v 0 0 0\nf 1 2 3\n")
    with pytest.raises(ValueError):
        load_obj(tmp_path / "b.obj", units="m", up="y")


def test_glb_round_trip_keeps_ids_hierarchy_and_geometry(tmp_path):
    kitchen = compile_scene("registry://kitchen/adjustable")
    (tmp_path / "k.glb").write_bytes(to_glb(kitchen))
    back = load_gltf(tmp_path / "k.glb")
    assert {n.id: n.parent for n in back.scene.nodes} == {n.id: n.parent for n in kitchen.scene.nodes}
    a, b = meshes(kitchen), meshes(back)
    for node in a:
        assert a[node][0].min(0) == pytest.approx(b[node][0].min(0), abs=1e-5)
        assert a[node][0].max(0) == pytest.approx(b[node][0].max(0), abs=1e-5)
    checks = {c.name: c.status for c in validate(back, sweeps=False)}
    assert checks["intersecting_solids"] == "pass"


def test_gltf_scale_and_mirroring_are_baked(tmp_path):
    v, t = box_mesh((1, 1, 1))
    data = v.astype("<f4").tobytes() + t.astype("<u2").tobytes()
    import base64
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"uri": "data:application/octet-stream;base64," +
                     base64.b64encode(data).decode(), "byteLength": len(data)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 96},
                        {"buffer": 0, "byteOffset": 96, "byteLength": len(data) - 96}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "nodes": [{"name": "frame", "translation": [1, 0, 0], "scale": [2, 1, 1],
                   "children": [1]},
                  {"name": "part", "mesh": 0, "scale": [-1, 3, 1], "translation": [1, 0, 0]}],
    }
    (tmp_path / "a.gltf").write_text(json.dumps(doc))
    scene = load_gltf(tmp_path / "a.gltf")
    v_world = meshes(scene)["part"][0]
    assert v_world.min(0) == pytest.approx((2, -1.5, -0.5))
    assert v_world.max(0) == pytest.approx((4, 1.5, 0.5))
    assert scene.node("part").parent == "frame"
    from world import geometry as g
    shape = scene.assets["part/mesh0"]
    assert g.is_convex(np.array(shape.vertices), shape.triangles)  # winding stayed outward

    doc["buffers"][0]["uri"] = "../outside.bin"
    (tmp_path / "a.gltf").write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="leaves"):
        load_gltf(tmp_path / "a.gltf")


def test_concave_polygon_face_is_refused(tmp_path):
    (tmp_path / "l.obj").write_text(
        "v 0 0 0\nv 2 0 0\nv 2 1 0\nv 1 1 0\nv 1 2 0\nv 0 2 0\nf 1 2 3 4 5 6\n")
    with pytest.raises(ValueError, match="concave"):
        load_obj(tmp_path / "l.obj", units="m", up="y")


def test_gltf_builds_only_the_active_scene(tmp_path):
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"name": "shown"}, {"name": "hidden_variant"}]}
    (tmp_path / "a.gltf").write_text(json.dumps(doc))
    assert [n.id for n in load_gltf(tmp_path / "a.gltf").scene.nodes] == ["shown"]
