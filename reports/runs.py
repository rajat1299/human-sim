"""Turns Codex's run records (human-sim.run.v1) into the studio's view of them.

Statuses, measurements and trajectories are copied from the run. The only things built
here are display geometry from the run's own input: boxes, targets and, for synthetic
motion, poses between stored samples (that model moves in straight lines between them).
"""

import json
from math import cos, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from api.client import Client
from engine.motion.examples import scenarios
from engine.verify.fixture import scene as fixture_scene
from runtime.execution import (FIXTURE_SCOPE, compare, evaluate, optimize, replay, revision, save,
                              scenario, verify)
from runtime.store import digest, encode

from .bundle import Bundle

DOCS = Path(__file__).resolve().parents[1] / "docs" / "human-sim"
STEP_S = 0.1
MAX_SERVICE_TRIALS = 24_000  # the api re-reads the whole result for every page of rows


def diagnostic() -> Bundle:
    """The supplied constructed kitchen, computed now by the engine."""
    raw = json.loads((DOCS / "kitchen.json").read_bytes())
    bundle = _checked(evaluate(raw)).model_dump(mode="json", by_alias=True)
    bundle["experiment"] = json.loads((DOCS / "experiment.json").read_bytes())
    bundle["run"]["notes"].append(
        "experiment.json is attached for editing and has not been run. "
        "These results were computed from kitchen.json.")
    return Bundle.model_validate_json(json.dumps(bundle))


def load(path) -> Bundle:
    """A run directory written by `hs run` or `hs scenario`."""
    return _checked(replay(path))


def reproduces(result: dict) -> bool:
    """Whether the engine, run again on the run's own input, gives exactly this result.

    The runtime's verifier leaves parts of a run unchecked (rejected elbow branches,
    reasons, which motion attempts exist), so passing it is not enough to say verified.
    """
    result = json.loads(encode(result))
    if result["scope"] == "synthetic_motion":
        name = result["input"].get("id")
        if name not in scenarios() or digest(scenarios()[name]) != result["source"]:
            return False  # not a case this engine can produce again
        fresh = scenario(name)
    else:
        fresh = evaluate(result["input"])
    if "optimization" in result:
        fresh = optimize(fresh)
    return digest(fresh) == digest(result)


def _checked(result: dict) -> Bundle:
    """Refuse what the engine's verifier rejects, then say verified only if reproduced."""
    with TemporaryDirectory() as directory:  # verify the same bytes that are shown
        save(directory, result)
        verify(directory)
    return from_result(result, verified=reproduces(result))


def from_service(client: Client, raw: dict, timeout_s: float = 120) -> Bundle:
    """Submit a fixture or experiment, then rebuild and verify exactly what was stored."""
    from time import monotonic, sleep

    if raw.get("schema") != "human-sim.fixture.v1":
        size = raw["population"]["identities"] * len(raw["policies"]) * len(raw["designs"])
        if size > MAX_SERVICE_TRIALS:
            raise RuntimeError(f"{size} assignments is more than the studio can show "
                               f"({MAX_SERVICE_TRIALS}); run it with `hs run` instead")
    job = client.submit(raw, uuid4().hex)
    deadline = monotonic() + timeout_s
    while job["state"] in ("queued", "running"):
        if monotonic() > deadline:
            raise RuntimeError(f"run {job['id']} is still {job['state']}; it was not cancelled")
        sleep(0.2)
        job = client.run(job["id"])
    if job["state"] != "complete":
        raise RuntimeError(f"run {job['id']} ended as {job['state']}")
    if job["source"] != digest(raw):
        raise RuntimeError(f"run {job['id']} was computed from a different input")
    # The api adds witness_id to each stored row. Without it, and with the fields the
    # runtime sets for this kind of input, the digest must be the stored one.
    rows = []
    for row in client.outcomes(job["id"], limit=500):
        if monotonic() > deadline:
            raise RuntimeError(f"run {job['id']}: reading its rows took too long; not shown")
        rows.append({k: v for k, v in row.items() if k != "witness_id"})
    result = {"schema": "human-sim.run.v1", "input": raw, "source": digest(raw),
              "outcomes": rows, "validation": "unvalidated", "scope": FIXTURE_SCOPE}
    if raw.get("schema") != "human-sim.fixture.v1":
        result.update(scope="full_task", unresolved=raw.get("requires_registry", []),
                      reason="registry_unavailable", feasible_mass_bounds=[0, 1])
    if digest(result) != job["result"]:
        raise RuntimeError(f"run {job['id']}: what the api returned is not what it stored; not shown")
    bundle = _checked(result).model_dump(mode="json", by_alias=True)
    bundle["run"]["id"] = job["id"]
    bundle["run"]["notes"].append(
        "Run by the service. The engine code version of the service is not reported.")
    return Bundle.model_validate_json(json.dumps(bundle))


def from_result(result: dict, verified: bool = False) -> Bundle:
    result = json.loads(encode(result))  # the same plain types whether fresh or replayed
    build = {FIXTURE_SCOPE: _fixture, "synthetic_motion": _motion, "full_task": _ledger}
    if result["scope"] not in build:
        raise ValueError(f"the studio cannot show runs of scope {result['scope']!r}")
    data = build[result["scope"]](result)
    data["schema"] = "human-sim.studio-bundle.v0"
    run = data["run"]
    run.setdefault("source", "fixture" if "fixture_label" in run else "engine")
    run["id"] = f"run-{digest(result)[:12]}"
    run["verified"] = verified
    if not verified and "fixture_label" in run:
        run["fixture_label"] = run["fixture_label"].replace(" The engine computed these results.", "")
    run["code_revision"] = revision()["code"][:12]
    run["inputs_sha256"] = {"input (canonical JSON)": result["source"],
                            "run result (canonical JSON)": digest(result)}
    run.setdefault("notes", []).append(
        "Code revision is the engine code that built this page; the run does not record its own.")
    return Bundle.model_validate_json(json.dumps(data))


def _outcome_status(row):
    return row["outcome"]["status"]


def _comparisons(result):
    """Paired change bounds and the optimizer's answer, both from the runtime."""
    designs = list(dict.fromkeys(r["design"] for r in result["outcomes"]))
    base = designs[0]
    try:
        report = compare(result, result)["comparisons"]
    except ValueError as error:  # unpaired cohorts: the studio says so and pairs nothing
        return [{"baseline": base, "candidate": d, "recommendation": f"Not comparable: {error}."}
                for d in designs[1:]]
    reason = optimize(result)["optimization"]["reason"]
    paired, note = _paired_analysis(result)
    return [{
        "baseline": base, "candidate": design,
        "verdict": paired[design]["verdict"] if design in paired else None,
        "note": note,
        "recommendation": f"No recommendation: the optimizer abstains ({reason}).",
        "stats": [{
            "label": f"Conservative change in verified feasible fraction, {end} bound "
                     "(all policies and bodies)",
            "value": value,
            "unit": f"as a fraction from -1 to 1, over {report[design]['n']} paired trials",
            "source": "runtime.execution.compare",
        } for end, value in zip(("lower", "upper"), report[design]["delta_bounds"])]
        + (_analysis_stats(paired[design]) if design in paired else []),
    } for design in designs[1:]]


def _paired_analysis(result):
    """({design: comparison with the first design}, why not) from studies.analysis."""
    try:
        from studies.analysis import compare, ledgers_from_run
    except ImportError:  # the design branch is not merged
        return {}, None
    try:
        base, *others = ledgers_from_run(result).values()
        return {other.design: compare(base, other) for other in others}, None
    except ValueError as error:  # the runtime's bounds are still shown
        return {}, f"Paired analysis not available: {error}"


def _worst_group(groups):
    """(readable name, its change) for the group with the lowest bound, preferring plain names."""
    if not all(-1 <= group["lower"] <= 1 for group in groups.values()):  # false for NaN too
        raise ValueError("a group change is outside -1 to 1")
    name, change = min(groups.items(), key=lambda item: (item[1]["lower"], len(item[0])))
    dimension, _, value = name.partition("=")
    if value.startswith("["):  # policy and task cells are stored as JSON lists
        value = " / ".join(json.loads(value))
    return f"{dimension}: {value}", change


def _analysis_stats(found):
    change = found["change"]
    mass = f"share of {change['trials']} paired trials, from 0 to 1"
    group, worst = _worst_group(found["groups"])
    rows = [("Verified pass became proved fail", change["lost"], mass),
            ("Verified pass became unknown or error", change["possibly_lost"], mass),
            ("Proved fail became verified pass", change["gained"], mass),
            (f"Worst group ({group}), conservative change, lower bound", worst["lower"], "from -1 to 1")]
    for end, interval in (found["sampling_interval"] or {}).items():
        rows += [(f"Sampling interval of the {end} bound, {side} end", value,
                  "cluster bootstrap, 95%; not demographic confidence and not solver uncertainty")
                 for side, value in zip(("low", "high"), interval)]
    return [{"label": label, "value": value, "unit": unit, "source": "studies.analysis.compare"}
            for label, value, unit in rows]


def search_record(found: dict) -> dict:
    """The parts of a design.optimize result that the studio shows."""
    confirmed = found["confirmed"]
    if not isinstance(confirmed, list):
        raise ValueError("confirmed must be a list")

    def held_out(run, found_run):
        change = found_run["change"]
        group, worst = _worst_group(found_run["groups"])
        return {"run": run, "change_lower": change["lower"], "lost": change["lost"],
                "possibly_lost": change["possibly_lost"], "verdict": found_run["verdict"],
                "publishable": found_run["publishable"], "worst_group": group,
                "worst_group_lower": worst["lower"]}

    def candidate(c):
        change = c["comparison"]["change"]
        return {
            **{k: c[k] for k in ("id", "edits", "constraints", "within_space", "on_front")},
            "change_lower": change["lower"], "change_upper": change["upper"],
            "lost": change["lost"], "possibly_lost": change["possibly_lost"],
            "verdict": c["comparison"]["verdict"],
            "confirmed": c["id"] in confirmed,
            "held_out": [held_out(run, value) for run, value in c["confirmations"].items()],
        }

    return {
        **{k: found[k] for k in ("decision", "recommended", "reasons", "scope", "exhaustive",
                                 "screen_valid")},
        "candidates": [candidate(c) for c in found["candidates"]],
        "rejected": [{k: r[k] for k in ("id", "edits", "constraints")} for r in found["rejected"]],
        "screened_out": list(found["screened_out"]),
        "unsearched": found["unsearched_variables"],
    }


# --- Fixed-stance diagnostic -------------------------------------------------

def _label(variant, scale):
    """Words for a variant, taken from its own numbers."""
    parts = []
    for amount, subject, up, down in (
            (variant["dy"], "Shelf", "higher", "lower"),
            (variant["target_dz"], "Target", "closer", "farther")):
        if amount:
            parts.append(f"{subject} {abs(amount) * scale * 1000:g} mm {up if amount > 0 else down}")
    parts += [f"with {box['id']}" for box in variant.get("extra_boxes", [])]
    return ", ".join(parts) or "Base"


def _fixture(result):
    raw = result["input"]
    body_id, policy = raw["body"]["id"], raw["policy"]
    scale = 0.001 if raw["units"] == "mm" else 1.0
    variants = {v["id"]: v for v in raw["variants"]}
    source = "engine.motion.diagnostic (human-sim.run.v1 evidence)"
    designs, trials = [], []
    for row in result["outcomes"]:
        name, evidence, outcome = row["design"], row["evidence"], row["outcome"]
        variant = variants[name]
        geometry = fixture_scene(raw, variant)
        extra = [b["id"] for b in variant.get("extra_boxes", [])]
        edits = []
        if variant["dy"]:
            edits.append(["shelf.top_y", variant["dy"] * scale])
        if variant["target_dz"]:
            edits.append(["cup.rest_z", variant["target_dz"] * scale])
        nodes = [{"id": ident, "role": "screen" if ident in extra else ident, "kind": "box",
                  "min": low, "max": high} for ident, low, high in geometry["boxes"]]
        nodes += [
            {"id": "wrist_target", "role": "wrist_target", "kind": "sphere", "marker": True,
             "center": geometry["wrist"], "radius": 0.018},
            # Slightly larger than the wrist dot: the two coincide in the supplied input.
            {"id": "sight_mark", "role": "sight_mark", "kind": "sphere", "marker": True,
             "center": geometry["mark"], "radius": 0.026},
        ]
        designs.append({"id": name, "label": _label(variant, scale), "edits_m": edits,
                        "scene": nodes})

        ref = outcome["checks"][0]["evidence"]
        shoulder, eye = geometry["shoulder"], geometry["eye"]
        reach, reason = evidence["reach"], evidence.get("reason")
        numbers = {"measured": evidence["distance_m"], "unit": "m"}
        # The straight-arm numbers decide a result only for these two cases.
        if reach == "pass" or reason == "outside_outer_bound":
            numbers.update(threshold=evidence["arm_length_m"],
                           margin=evidence["outer_margin_mm"] / 1000)
        blocker = evidence["first_blocker"]
        checks = [{
            "id": f"{name}.reach", "category": "reach", "predicate": "reach", "status": reach,
            "reason": reason, "evidence": ref, "source": source, "ids": ["wrist_target"],
            **numbers,
            "lines": [{"start": shoulder, "end": evidence["target_m"], "label": "shoulder to target"}],
            "boundary": {"center": shoulder, "radius": evidence["arm_length_m"],
                         "normal": [1, 0, 0], "label": "straight-arm reach"},
        }, {
            "id": f"{name}.sight", "category": "visibility", "predicate": "sight",
            "status": evidence["sight"], "reason": f"blocked by {blocker}" if blocker else None,
            "evidence": ref, "source": source,
            "ids": ["sight_mark", *([blocker] if blocker else [])],
            "lines": [{"start": eye, "end": evidence["mark_m"], "label": "line of sight"}],
            "markers": [{"at": evidence["hit_m"], "label": f"hits {blocker}"}] if blocker else [],
        }]

        # Every elbow position the engine tried, rejected ones included.
        attempts, witness = [], None
        branches = evidence.get("branches", [])
        heights = [p["elbow_m"][1] for p in branches if "elbow_m" in p]
        for number, pose in enumerate(branches, 1):
            ident = f"branch-{number}"
            posed = "elbow_m" in pose
            strategy = f"fixed stance, elbow branch {number}"
            if posed and len(heights) == 2 and heights[0] != heights[1]:
                strategy = f"fixed stance, {'higher' if pose['elbow_m'][1] == max(heights) else 'lower'} elbow"
            attempt_checks, measures = [], []
            if posed:
                link, obstacle = pose["nearest_pair"]
                clear = pose["clearance_margin_m"] >= 0
                attempt_checks.append({
                    "id": f"{name}.{ident}.clearance", "category": "clearance",
                    "predicate": "proxy_clearance", "status": "pass" if clear else "fail",
                    "reason": f"nearest: {link} to {obstacle}", "measured": pose["clearance_m"],
                    "threshold": policy["min_clearance"] * scale,
                    "margin": pose["clearance_margin_m"], "unit": "m", "ids": [obstacle],
                    "evidence": ref, "source": source,
                })
                measures = [{"label": label, "value": pose[key], "unit": "deg", "source": source}
                            for label, key in (("elbow flexion", "flexion_deg"),
                                               ("upper-arm elevation", "elevation_deg"))]
            frame = {"t": 0, "joints": {"shoulder": shoulder, "elbow": pose["elbow_m"],
                                        "wrist": pose["wrist_m"]} if posed else {}}
            attempts.append({
                "id": ident, "strategy": strategy, "status": pose["status"],
                "reason": pose.get("reason"),
                "bones": [["shoulder", "elbow"], ["elbow", "wrist"]] if posed else [],
                "radius": geometry["radius"], "checks": attempt_checks, "measures": measures,
                "frames": [frame],
            })
            if _outcome_status(row) == "pass" and pose == evidence.get("witness"):
                witness = ident
        trials.append({
            "key": outcome["trial_key"], "design": name, "body": body_id, "policy": row["policy"],
            "pair": row["pair"], "status": _outcome_status(row), "validity": "provisional",
            "unresolved": outcome["reasons"], "checks": checks, "attempts": attempts,
            "witness": witness,
        })
    body = fixture_scene(raw, raw["variants"][0])
    return {
        "run": {
            "title": "Kitchen shelf: one constructed body",
            "fixture_label": "Constructed example: one authored body and planar arm. The engine "
                             "computed these results. No person was measured.",
            "complete": True,
            "notes": ["Fixed shoulder, no stepping, leaning, grasp or path.",
                      "Only the listed boxes are obstacles. Clearance is not skin clearance."],
        },
        "designs": designs,
        "bodies": [{"id": body_id, "label": "Constructed body", "eye": body["eye"],
                    "shoulder": body["shoulder"],
                    "measurements_m": {"upper_arm": body["a"], "forearm": body["b"]}}],
        "trials": trials,
        "comparisons": _comparisons(result),
    }


# --- Synthetic motion scenarios ----------------------------------------------

def _translation(offset):
    x, y, z = offset
    return [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z, 0, 0, 0, 1]


def _swing(door, t):
    """Rotation about the door's pivot, from its initial pose to its pose at t."""
    angle = door["omega_rad_s"] * t
    c, s = cos(angle), sin(angle)
    px, _, pz = door["pivot_m"]
    return [c, 0, -s, px - c * px + s * pz, 0, 1, 0, 0, s, 0, c, pz - s * px - c * pz, 0, 0, 0, 1]


def _door_node(door):
    (px, py, pz), a = door["pivot_m"], door["initial_rad"]
    half = door["thickness_m"] / 2
    vertices = [[px + u * cos(a) - v * sin(a), py + y, pz + u * sin(a) + v * cos(a)]
                for u in (0, door["width_m"]) for y in (0, door["height_m"]) for v in (-half, half)]
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    faces = [face for q in quads for face in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
    return {"id": door["id"], "role": "door", "kind": "mesh", "vertices": vertices, "faces": faces}


def _root(samples, actor, t):
    for a, b in zip(samples, samples[1:]):
        if a["t"] <= t <= b["t"]:
            f = (t - a["t"]) / (b["t"] - a["t"])
            p, q = a["roots"][actor]["translation"], b["roots"][actor]["translation"]
            return [x + (y - x) * f for x, y in zip(p, q)]
    return samples[-1]["roots"][actor]["translation"]


def _frames(trial, trajectory, events):
    samples = trajectory["samples"]
    end = samples[-1]["t"]
    times = {s["t"] for s in samples} | {t for t in events if 0 <= t <= end}
    times |= {round(i * STEP_S, 6) for i in range(int(end / STEP_S) + 1)}
    frames = []
    for t in sorted(times):
        moved = {}
        for actor in trial["actors"]:
            offset = [a - b for a, b in zip(_root(samples, actor["id"], t), actor["start"])]
            for ident in (actor["id"], *(f"{actor['id']}/{p['id']}" for p in actor.get("parts", []))):
                moved[ident] = _translation(offset)
        for box in trial.get("boxes", []):
            if "velocity_m_s" in box:
                moved[box["id"]] = _translation([v * t for v in box["velocity_m_s"]])
        for door in trial.get("doors", []):
            moved[door["id"]] = _swing(door, t)
        frames.append({"t": t, "joints": {}, "transforms": moved})
    return frames


def source_of(report):
    # The planner rejects a route that misses the deadline without calling the verifier.
    scope = report.get("scope")
    return f"engine.verify, {scope}" if scope else "engine.motion planner"


def _motion(result):
    trial, (row,) = result["input"], result["outcomes"]
    evidence, outcome = row["evidence"], row["outcome"]
    nodes = []
    for actor in trial["actors"]:
        nodes.append({"id": actor["id"], "role": "actor", "kind": "sphere",
                      "center": actor["start"], "radius": actor["radius_m"]})
        for part in actor.get("parts", []):
            nodes.append({"id": f"{actor['id']}/{part['id']}", "role": "actor", "kind": "sphere",
                          "center": [a + b for a, b in zip(actor["start"], part["offset_m"])],
                          "radius": part["radius_m"]})
        reach = actor.get("goal_radius_m", 0)
        nodes.append({"id": f"goal:{actor['id']}", "role": "goal", "kind": "sphere",
                      "center": actor["goal"], "radius": reach or 0.04, "marker": not reach})
    nodes += [{"id": b["id"], "role": "obstacle", "kind": "box", "min": b["min"], "max": b["max"]}
              for b in trial.get("boxes", [])]
    nodes += [_door_node(d) for d in trial.get("doors", [])]
    known = {n["id"] for n in nodes}

    attempts, witness = [], None
    for index, attempt in enumerate(evidence["attempts"]):
        report, ident = attempt["check"], f"attempt-{index + 1}"
        found = [*report.get("violations", []), *report.get("unresolved", [])]
        checks = []
        for number, item in enumerate(found):
            unresolved = item in report.get("unresolved", [])
            pair = item.get("pair", [item[k] for k in ("actor",) if k in item])
            why = " and ".join(pair) or None
            entry = {
                "id": f"{ident}.{number + 1}",
                "category": "clearance" if "clearance_m" in item else "task",
                "predicate": item["reason"], "status": "unknown" if unresolved else "fail",
                "ids": [p for p in pair if p in known],
                "evidence": outcome["attempts"][index], "source": source_of(report),
            }
            if "clearance_m" in item:
                entry.update(measured=item["clearance_m"], unit="m")
                if unresolved:  # inside the uncertainty band, so there is no signed margin
                    band = trial.get("uncertainty_m", 0) * 1000
                    why = f"{why}; separation is not resolved (uncertainty {band:g} mm)"
                else:
                    entry.update(threshold=0, margin=item["clearance_m"])
            if "t" in item:
                entry["interval"] = [item["t"], item["t"]]
            checks.append({**entry, "reason": why})
        status = report["status"]
        closest = report.get("closest")
        if status == "pass" and closest:
            checks.append({
                "id": f"{ident}.closest", "category": "clearance", "predicate": "closest_approach",
                "status": "pass", "reason": " and ".join(closest["pair"]),
                "measured": closest["clearance_m"], "threshold": 0, "margin": closest["clearance_m"],
                "unit": "m", "interval": [closest["t"], closest["t"]],
                "ids": [p for p in closest["pair"] if p in known],
                "evidence": outcome["attempts"][index], "source": source_of(report),
            })
        attempts.append({
            "id": ident, "strategy": ", ".join(attempt["strategy"]), "status": status,
            "reason": "; ".join(dict.fromkeys(i["reason"] for i in found)) or None,
            "bones": [], "radius": trial["actors"][0]["radius_m"], "checks": checks,
            "frames": _frames(trial, attempt["trajectory"], [i["t"] for i in found if "t" in i]),
        })
        if status == "pass" and attempt["trajectory"] == evidence["trajectory"]:
            witness = ident

    stored = outcome["checks"]
    checks = [{
        "id": f"{row['design']}.{c['predicate']}", "category": "task", "predicate": c["predicate"],
        "status": c["status"], "reason": row["reason"], "evidence": c["evidence"] or "none",
        "source": "human-sim.check.v1",
    } for c in stored]
    certificate = evidence.get("certificate")
    if certificate and certificate["margin_m"] is not None:
        checks.append({
            "id": f"{row['design']}.exclusion", "category": "reach", "predicate": certificate["reason"],
            "status": "fail", "margin": certificate["margin_m"], "unit": "m",
            "ids": [certificate["actor"]], "evidence": outcome["certificate"],
            "source": "runtime.execution.fixed_exclusion",
        })
    return {
        "run": {
            "title": f"Synthetic motion: {trial['id']}",
            "fixture_label": "Constructed motion case: people are translating spheres. No gait, "
                             "balance, forces, skin surface or measured person.",
            "complete": True,
            "notes": [f"Poses between stored samples are interpolated every {STEP_S} s; "
                      "this model moves in straight lines between samples."],
        },
        "designs": [{"id": row["design"], "label": row["design"], "edits_m": [], "scene": nodes}],
        "bodies": [{"id": "actors", "label": "Constructed actors"}],
        "trials": [{
            "key": outcome["trial_key"], "design": row["design"], "body": "actors",
            "policy": "translating-spheres", "pair": row["pair"], "status": _outcome_status(row),
            "validity": "provisional",
            "unresolved": outcome["reasons"], "checks": checks, "attempts": attempts,
            "witness": witness,
        }],
    }


# --- Full-task ledger --------------------------------------------------------

def _ledger(result):
    experiment, rows = result["input"], result["outcomes"]
    identities = sorted({r["identity"] for r in rows})
    trials = [{
        "key": r["outcome"]["trial_key"], "design": r["design"], "body": f"identity-{r['identity']}",
        "policy": r["policy"], "pair": r["pair"], "status": _outcome_status(r),
        "validity": "provisional",
        "unresolved": r["outcome"]["reasons"], "checks": [],
    } for r in rows]
    missing = ", ".join(result.get("unresolved", [])) or "not stated"
    return {
        "run": {
            "title": f"Full task: {experiment['id']}",
            "complete": False,
            "experiment_ran": True,
            "notice": f"No solver ran for these assignments ({result.get('reason', 'unresolved')}). "
                      "Every result is unknown, which is not a failure.",
            "notes": [f"Missing registry entries: {missing}.",
                      "Identities are numbered slots; no body geometry is stored for them."],
        },
        "experiment": experiment,
        "designs": [{"id": d["id"], "label": d["id"], "edits_m": d["edits_m"], "scene": []}
                    for d in experiment["designs"]],
        "bodies": [{"id": f"identity-{i}", "label": f"Identity {i}"} for i in identities],
        "trials": trials,
        "comparisons": _comparisons(result),
    }
