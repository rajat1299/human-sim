"""An invented run that exercises what the analytic fixture cannot: several bodies,
a trajectory, forces, a collision, an unknown, an error, a missing trial and mixed
validity. TEST DATA ONLY. No number here comes from any model or measurement.

    python -m tests.browser.invented out.json
    python -m tests.browser.invented out.html --simulated   # an offline page of simulated wording
    python -m tests.browser.invented out.html --retrieve    # one that gets the plain front page
    python -m tests.browser.invented out.html --recommended # the same, with a recommendation
    python -m tests.browser.invented out.html --gnm         # the same, with real GNM body ids
"""

import json
import sys
from pathlib import Path

from contracts.records import NOT_ASSESSED, SIMULATED_LABEL
from reports.bundle import Bundle
from reports.export import report_html
from reports.runs import DOCS
from reports.simulated import BONES, _recommendations

ROOT = Path(__file__).resolve().parents[2]

LABEL = "INVENTED TEST DATA. Made up to exercise the interface; it describes no one."
SOURCE = "invented test data v0"


def _scene(shelf_y):
    return [
        {"id": "shelf", "role": "shelf", "kind": "box",
         "min": [-0.5, shelf_y, 0.0], "max": [0.5, shelf_y + 0.02, 0.35]},
        {"id": "door", "role": "door", "kind": "box",
         "min": [-0.5, shelf_y, 0.35], "max": [-0.02, shelf_y + 0.6, 0.37],
         "unresolved": [{"field": "hinge_side", "reason": "not in source",
                         "options": ["left", "right"]}]},
        {"id": "sight_mark", "role": "sight_mark", "kind": "sphere",
         "center": [0.0, shelf_y + 0.25, 0.2], "radius": 0.025},
        {"id": "handle", "role": "handle", "kind": "capsule",
         "start": [-0.1, shelf_y + 0.1, 0.39], "end": [-0.1, shelf_y + 0.25, 0.39], "radius": 0.01},
    ]


def _check(key, predicate, category, status, **extra):
    return {"id": f"{key}.{predicate}", "predicate": predicate, "category": category,
            "status": status, "evidence": f"invented#{key}", "source": SOURCE, **extra}


def _attempt(ident, strategy, status, reason=None):
    frames = []
    for i in range(5):
        z = 0.7 - 0.1 * i
        frames.append({
            "t": i * 0.5,
            "joints": {"shoulder": [0.0, 1.45, 0.7], "elbow": [0.0, 1.55, (0.7 + z) / 2],
                       "wrist": [0.0, 1.6 + 0.05 * i, z]},
            # The door slides 0.1 m per step along x, to exercise moving geometry.
            "transforms": {"door": [1, 0, 0, -0.1 * i, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]},
            "forces": [{"at": [-0.1, 1.7, 0.39], "newtons": [0.0, 0.0, 12.0], "label": "hand on handle"}]
            if i >= 2 else [],
        })
    surface = {"id": "surface", "role": "surface", "kind": "mesh",
               "vertices": [[0, 1.0, 0.7], [0.2, 1.5, 0.7], [-0.2, 1.5, 0.7]], "faces": [[0, 1, 2]]}
    return {"id": ident, "strategy": strategy, "status": status, "reason": reason,
            "bones": [["shoulder", "elbow"], ["elbow", "wrist"]], "radius": 0.035,
            "frames": frames, "surface": surface}


def invented_bundle() -> Bundle:
    experiment = json.loads((DOCS / "experiment.json").read_text())
    bodies = [{"id": f"b{i}", "label": f"Invented body {i}", "eye": [-0.1, 1.6, 0.7],
               "shoulder": [0.0, 1.45, 0.7], "groups": {"stature": "short" if i < 3 else "tall"},
               "measurements_m": {"upper_arm": 0.3, "forearm": 0.25}} for i in range(1, 5)]
    # (reach in base, reach in lower, sight in base, sight in lower, validity)
    table = {
        "b1": ("fail", "pass", "pass", "pass", "validated"),
        "b2": ("pass", "pass", "pass", "fail", "validated"),
        "b3": ("unknown", "pass", "error", "pass", "provisional"),
        "b4": ("fail", None, "pass", None, "provisional"),  # no stored candidate trial
    }
    trials = []
    for body, row in table.items():
        for design, reach, sight in (("base", row[0], row[2]), ("lower", row[1], row[3])):
            if reach is None:
                continue
            key = f"{design}-{body}"
            checks = [
                _check(key, "reach", "reach", reach, measured=0.6, threshold=0.55,
                       margin=0.05 if reach == "pass" else -0.05, unit="m", ids=["sight_mark"],
                       reason="budget_exhausted" if reach == "unknown" else None),
                _check(key, "sight", "visibility", sight, ids=["sight_mark"],
                       lines=[{"start": [-0.1, 1.6, 0.7], "end": [0.0, 1.88, 0.2], "label": "line of sight"}]),
            ]
            status = ("error" if "error" in (reach, sight) else "fail" if "fail" in (reach, sight)
                      else "unknown" if "unknown" in (reach, sight) else "pass")
            attempts = [_attempt("step", "step closer", "pass" if status == "pass" else "fail",
                                 None if status == "pass" else "door in the way"),
                        _attempt("lean", "lean", "unknown", "budget_exhausted")]
            if body == "b1" and design == "base":
                attempts[0]["checks"] = [_check(key, "door_clearance", "clearance", "fail",
                                                measured=-0.012, threshold=0.0, margin=-0.012,
                                                unit="m", interval=[1.0, 1.5], ids=["door"])]
            trials.append({
                "key": key, "design": design, "body": body, "policy": "standing", "pair": body,
                "status": status,
                "validity": row[4], "checks": checks, "attempts": attempts,
                "witness": "step" if status == "pass" else None,
                "unresolved": ["search budget exhausted"] if status == "unknown" else [],
            })
    return Bundle.model_validate_json(json.dumps({
        "schema": "human-sim.studio-bundle.v0",
        "run": {"id": "invented-test", "title": "Invented test run", "source": "fixture",
                "fixture_label": LABEL, "complete": False, "experiment_ran": True, "code_revision": "test",
                "inputs_sha256": {}, "notes": ["=HYPERLINK is text here, </script><b>so is this</b>"]},
        "experiment": experiment,
        "designs": [
            {"id": "base", "label": "Base", "edits_m": [], "scene": _scene(1.63)},
            {"id": "lower", "label": "Lower", "edits_m": [["shelf.top_y", -0.15]], "scene": _scene(1.48)},
        ],
        "bodies": bodies,
        "policies": [p["id"] for p in experiment["policies"]],
        "trials": trials,
        "linked": [{"title": "Scene checks: registry://no/such", "producer": "world.validate",
                    "origin": "computed", "unavailable": "KeyError: INVENTED, written for tests"}],
        "comparisons": [{"baseline": "base", "candidate": "lower", "recommendation": "Lower is certified safe.",
                         "record": {"verdict": "regression", "publishable": True,
                                    "change": {"lower": -0.0000001, "lost": 0.0003333333333333333},
                                    "interval_note": "not demographic confidence and not solver uncertainty"}}],
    }))


def simulated_bundle() -> Bundle:
    """The invented run, worded as the reports layer words a simulated recommendation."""
    result = {
        "optimize": {
            "simulated": {"label": SIMULATED_LABEL, "recommended": "shelf.top_y=-0.15",
                          "reasons": [], "assumptions": [], "not_assessed": list(NOT_ASSESSED)},
            "candidates": [{"id": "shelf.top_y=-0.15", "edits": [["shelf.top_y", -0.15]],
                            "comparison": {"change": {"lower": 0.25, "upper": 0.5}}}],
        },
        "shown": {"base": {"design": "base"}, "shelf.top_y=-0.15": {"design": "lower"}},
    }
    data = invented_bundle().model_dump(mode="json", by_alias=True)
    data["comparisons"], data["search"] = _recommendations(result), result["optimize"]
    data["run"]["fixture_label"] = f"{SIMULATED_LABEL}. {LABEL}"
    return Bundle.model_validate_json(json.dumps(data))


def _box(ident, role, *corners):
    low, high = corners
    return {"id": ident, "role": role, "kind": "box", "min": low, "max": high}


def _boxes(ident, role, *boxes):
    """Several boxes in one mesh, eight corners each, as the kitchen stores its cabinets."""
    vertices = [[x, y, z] for low, high in boxes
                for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    return {"id": ident, "role": role, "kind": "mesh", "vertices": vertices, "faces": [[0, 1, 2]]}


def _kitchen(shelf_y, cup_z):
    return [
        _box("floor", "floor", [-2, -0.05, -0.1], [2, 0, 3]),
        _box("wall", "wall", [-2, 0, -0.1], [2, 2.5, 0]),
        _box("aisle", "clearance", [-2, 0, 1.8], [2, 2.5, 1.9]),
        _boxes("wall_cabinet", "cabinet", ([-0.3, 1.4, 0], [-0.28, 2.2, 0.35]),
               ([0.28, 1.4, 0], [0.3, 2.2, 0.35]), ([-0.28, 1.4, 0], [0.28, 2.2, 0.02])),
        _box("shelf", "shelf", [-0.28, shelf_y - 0.02, 0.02], [0.28, shelf_y, 0.32]),
        _box("cup", "cup", [-0.035, shelf_y, cup_z - 0.035], [0.035, shelf_y + 0.1, cup_z + 0.035]),
        _box("door", "door", [-0.3, 1.4, 0.35], [0.3, 2.2, 0.37]),
    ]


def _walk():
    """Three poses: at the entry, at the cabinet, and reaching up with the door open."""
    frames = []
    for i, (x, hand_y, hand_z) in enumerate(((-1.2, 0.8, 1.0), (0.0, 0.8, 1.0), (0.0, 1.65, 0.4))):
        joints = {"pelvis": [x, 0.93, 1.0], "head": [x, 1.6, 1.0]}
        for side, sign in (("r", 1), ("l", -1)):
            lifted = side == "r" and i == 2
            joints |= {f"{side}_foot": [x + 0.1 * sign, 0.09, 1.0],
                       f"{side}_shoulder": [x + 0.18 * sign, 1.42, 1.0],
                       f"{side}_elbow": [x + 0.22 * sign, 1.5 if lifted else 1.15, 0.8 if lifted else 1.0],
                       f"{side}_wrist": [x + 0.2 * sign, hand_y if lifted else 0.9, hand_z + 0.08 if lifted else 1.0],
                       f"{side}_hand": [x + 0.18 * sign, hand_y if lifted else 0.8, hand_z if lifted else 1.0]}
        turned = [0, 0, -1, 0.05, 0, 1, 0, 0, 1, 0, 0, 0.65, 0, 0, 0, 1]  # swung a quarter turn
        still = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        frames.append({"t": i * 6.0, "joints": joints,
                       "transforms": {"door": turned if i == 2 else still}})
    return frames


def retrieve_bundle(recommended=False, gnm=False) -> Bundle:
    """A simulated take-a-cup study, small enough to read: every state the front page shows."""
    experiment = json.loads((ROOT / "studies/scenarios/kitchen_retrieve.json").read_text())
    designs = {"base": [], "lower": [["shelf.top_y", -0.1]], "forward": [["cup.rest_z", 0.1]]}
    ids = {"base": "base", "lower": "shelf.top_y=-0.1", "forward": "cup.rest_z=+0.1"}
    # pass: managed. reach: proven out of reach. A step name: how far an unknown got.
    # error: the run failed. None: nothing stored.
    table = {"base": ("reach", "open", "pass", "error"),
             "lower": ("approach", "take", "pass", None),
             "forward": ("open", "pass", "pass", "pass")}
    # With `gnm`, ids the page can rebuild body surfaces from; the results stay invented.
    who = {n: f"gnm-v4-7-{n - 1}" if gnm else f"b{n}" for n in range(1, 5)}
    trials = []
    for design, row in table.items():
        for n, outcome in enumerate(row, 1):
            if outcome is None:
                continue
            key = f"{design}-b{n}"
            status = {"pass": "pass", "reach": "fail", "error": "error"}.get(outcome, "unknown")
            steps = ("approach", "open", "take")
            if outcome == "reach":
                checks = [_check(key, "outer_reach", "reach", "fail")]
            elif status == "error":
                checks = []
            else:
                done = len(steps) if status == "pass" else steps.index(outcome)
                checks = [_check(key, f"step:{step}", "task", "pass" if i < done else "unknown")
                          for i, step in enumerate(steps)]
            attempt = {"id": "witness", "strategy": "step/right", "status": "pass",
                       "bones": BONES, "radius": 0.03, "frames": _walk()}
            trials.append({"key": key, "design": design, "body": who[n], "policy": "standing",
                           "pair": f"{who[n]}/standing", "status": status, "validity": "provisional",
                           "checks": checks, "attempts": [attempt] if status == "pass" else [],
                           "witness": "witness" if status == "pass" else None})
    result = {
        "optimize": {
            "simulated": {"label": SIMULATED_LABEL,
                          "recommended": ids["lower"] if recommended else None, "reasons": [],
                          "assumptions": ["assumption:cup.friction=0.6", "assumption:cup.mass_kg=0.3"],
                          "not_assessed": [*NOT_ASSESSED, "constraint:within_budget",
                                           "constraint:something_new"]},
            "candidates": [{"id": ids[name], "edits": edits,
                            "comparison": {"change": {"lower": 0.0, "upper": len(edits) / 4}, "of": name}}
                           for name, edits in designs.items()],
        },
        "shown": {ids[name]: {"design": name} for name in designs},
    }
    return Bundle.model_validate_json(json.dumps({
        "schema": "human-sim.studio-bundle.v0",
        "run": {"id": "invented-retrieve", "title": "Invented retrieve study", "source": "fixture",
                "fixture_label": f"{SIMULATED_LABEL}. {LABEL}", "complete": True,
                "experiment_ran": True, "code_revision": "test", "inputs_sha256": {}, "notes": []},
        "experiment": experiment,
        "designs": [{"id": name, "label": name, "edits_m": edits,
                     "scene": _kitchen(1.55 if name == "lower" else 1.65,
                                       0.3 if name == "forward" else 0.2)}
                    for name, edits in designs.items()],
        "bodies": [{"id": who[n], "label": f"Invented body {n}",
                    "measurements_m": {"stature": stature}}
                   for n, stature in enumerate((1.5, 1.6, 1.7, 1.8), 1)],
        "policies": ["standing"], "trials": trials,
        "comparisons": _recommendations(result), "search": result["optimize"]}))


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    pages = {"--simulated": simulated_bundle, "--retrieve": retrieve_bundle,
             "--recommended": lambda: retrieve_bundle(recommended=True),
             "--gnm": lambda: retrieve_bundle(gnm=True)}
    out.write_text(report_html(pages[sys.argv[2]]()) if sys.argv[2:]
                   else invented_bundle().model_dump_json(by_alias=True))
