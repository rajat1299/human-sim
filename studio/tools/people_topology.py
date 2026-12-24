"""Writes studio/assets/people.json: one shared, simplified topology for drawing GNM bodies.

Run once, from the repository root, when the GNM weights change:

    PYTHONPATH=.:<gnm source> HS_GNM_WEIGHTS=<gnm_body.npz> python studio/tools/people_topology.py

It keeps vertex ids of the GNM mesh (exterior skin and eye exteriors), their triangles after
meshoptimizer simplification (tools/simplify.mjs), four skinning weights each and a few
drawing flags. It holds no body: reports/people.py reads each body's own vertices at these ids.
"""
import base64
import json
import os
import subprocess
from pathlib import Path

import numpy as np

from engine.humans.gnm import BodyModel

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "assets" / "people.json"
# vertices kept per region: enough for a readable face and separate fingers
TARGETS = {"head": 2100, "r_hand": 1000, "l_hand": 1000, "eyes": 260, "trunk": 2000, "legs": 1100}
FLAGS = {"eye": 1, "lips": 2}


def b64(array, dtype):
    return base64.b64encode(np.ascontiguousarray(array, dtype=dtype).tobytes()).decode()


def main():
    model = BodyModel.load(os.environ["HS_GNM_WEIGHTS"])
    rig = model.rig
    names = list(rig.joint_names)
    bind = model.pose(np.zeros(rig.identity_dim), surface=True)
    weights = np.asarray(rig.skinning_weights, dtype=np.float32)
    if weights.shape[0] != len(bind.vertices):
        weights = weights.T
    skin = np.asarray(rig.vertex_group_indices("skin_exterior"))
    eyes = np.asarray(rig.vertex_group_indices("eye_exteriors"))
    dominant = np.array(names)[weights.argmax(1)]

    region = np.full(len(weights), "", dtype=object)
    for i in skin:
        bone = dominant[i]
        side = "r" if bone.startswith("right") else "l"
        region[i] = ("head" if bone in ("head", "neck", "left_eye", "right_eye")
                     else f"{side}_hand" if "_hand" in bone
                     else "legs" if any(p in bone for p in ("leg", "knee", "foot", "toe"))
                     else "trunk")
    region[eyes] = "eyes"

    faces = np.asarray(rig.triangles)
    faces = faces[(region[faces] != "").all(1)]
    # a triangle belongs to the region most of its corners are in; ties go to the first corner
    owner = np.where(region[faces[:, 1]] == region[faces[:, 2]], region[faces[:, 1]], region[faces[:, 0]])
    parts = [{"target": TARGETS[name], "indices": faces[owner == name].ravel().tolist()}
             for name in TARGETS]
    done = subprocess.run(["node", str(HERE / "simplify.mjs")], input=json.dumps(
        {"positions": np.round(bind.vertices, 6).ravel().tolist(), "parts": parts}),
        capture_output=True, text=True, check=True, cwd=HERE.parent)
    triangles = np.array(json.loads(done.stdout)).reshape(-1, 3)
    ids, triangles = np.unique(triangles, return_inverse=True)
    triangles = triangles.reshape(-1, 3)
    # GNM's x and z are flipped to reach the actor frame, which keeps the winding.

    four = np.argsort(-weights[ids], axis=1)[:, :4]
    share = np.take_along_axis(weights[ids], four, 1)
    share /= share.sum(1, keepdims=True)
    share = np.floor(share * 255).astype(int)
    share[:, 0] += 255 - share.sum(1)

    flags = np.zeros(len(weights), dtype=np.uint8)
    flags[eyes] |= FLAGS["eye"]
    for group in ("upper_lip", "lower_lip"):
        flags[np.asarray(rig.vertex_group_indices(group))] |= FLAGS["lips"]

    OUT.write_text(json.dumps({
        "source": "Topology derived from the Google GNM v4 body mesh (Apache-2.0).",
        "vertex_count": len(ids),
        "ids": b64(ids, "<u4"),
        "triangles": b64(triangles, "<u2"),
        "bones": b64(four, "u1"),
        "weights": b64(share, "u1"),
        "flags": b64(flags[ids], "u1"),
        "joint_names": names,
        "parents": [int(p) for p in rig.joint_parent_indices],
    }, separators=(",", ":")) + "\n")
    print(f"{len(ids)} vertices, {len(triangles)} triangles, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
