"""The bodies of a study as the page draws them: each GNM body's own surface, standing.

The page keeps one simplified topology (studio/assets/people.json) and needs, per body, only
where those vertices and the joints are. This is display geometry, outside the bundle: it
carries no result, and a page without it draws a plain stand-in figure.
"""
import base64
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

TOPOLOGY = Path(__file__).resolve().parents[1] / "studio" / "assets" / "people.json"
STEP = 1e-4  # metres per unit of the int16 positions
BODY_ID = re.compile(r"gnm-v4-(\d+)-(\d+)")
MAX_INDEX = 10_000  # rebuilding a body samples every one before it


def _pack(points):
    units = np.round(np.asarray(points) / STEP)
    if not np.abs(units).max() < 2 ** 15:
        raise ValueError("a body does not fit the int16 range")
    return base64.b64encode(units.astype("<i2").tobytes()).decode()


def rebuild(model, ids):
    """The identity coefficients behind body ids `gnm-v4-SEED-INDEX`, as `from_gnm` draws them."""
    wanted = [tuple(map(int, BODY_ID.fullmatch(i).groups())) for i in ids]
    cohorts = {seed: model.sample(max(n for s, n in wanted if s == seed) + 1, seed).coefficients
               for seed in {s for s, _ in wanted}}
    out = [model.sample(index + 1, seed).coefficients[index] for seed, index in wanted]
    # Sampling them all at once must give the same bodies, to the last bits of float32 arithmetic.
    for (seed, index), alone in zip(wanted, out):
        if not np.allclose(cohorts[seed][index], alone, rtol=0, atol=1e-4):
            raise ValueError("GNM sampling depends on the cohort size")
    return out


def people(bundle):
    """What the page needs to draw this bundle's bodies, or None where they cannot be rebuilt.

    Only a simulated study is drawn this way. The ids come from the file, so whatever goes wrong
    with them costs the drawing and not the report.
    """
    try:
        label = ((bundle.search or {}).get("simulated") or {}).get("label")
        if not (label and (bundle.run.fixture_label or "").startswith(label)):
            return None
        ids = [body.id for body in bundle.bodies]
        path = os.environ.get("HS_GNM_WEIGHTS")
        matches = [BODY_ID.fullmatch(i) for i in ids]
        if not (ids and all(matches) and path and Path(path).is_file()):
            return None
        if any(int(match[2]) > MAX_INDEX for match in matches):
            raise ValueError(f"a body index is above {MAX_INDEX}")
        return _surfaces(path, ids)
    except Exception as error:  # including the GNM source not being importable
        print(f"drawing stand-in figures, the bodies cannot be rebuilt: {error!r}"[:300], file=sys.stderr)
        return None


def _surfaces(path, ids):
    from engine.humans.gnm import BodyModel

    model = BodyModel.load(path)
    vertices = np.frombuffer(base64.b64decode(json.loads(TOPOLOGY.read_text())["ids"]), "<u4")
    bodies = []
    for ident, coefficients in zip(ids, rebuild(model, ids), strict=True):
        posed = model.pose(coefficients, surface=True)
        joints = np.stack([posed.landmarks[name] for name in model.rig.joint_names])
        bodies.append({"id": ident, "positions": _pack(posed.vertices[vertices]),
                       "joints": _pack(joints)})
    return {"step_m": STEP, "bodies": bodies}
