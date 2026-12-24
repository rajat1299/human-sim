"""An invented run that exercises what the analytic fixture cannot: several bodies,
a trajectory, forces, a collision, an unknown, an error, a missing trial and mixed
validity. TEST DATA ONLY. No number here comes from any model or measurement.

    python -m tests.browser.invented out.json
    python -m tests.browser.invented out.html --simulated   # an offline page of simulated wording
"""

import json
import sys
from pathlib import Path

from contracts.records import NOT_ASSESSED, SIMULATED_LABEL
from reports.bundle import Bundle
from reports.export import report_html
from reports.runs import DOCS
from reports.simulated import _recommendations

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


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report_html(simulated_bundle()) if sys.argv[2:] == ["--simulated"]
                   else invented_bundle().model_dump_json(by_alias=True))
