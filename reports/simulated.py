"""The studio's view of a saved simulated study (`hs recommend`).

Its records are verified again before they are shown as verified. Statuses and numbers are
copied from them; the only things built here are display geometry and frames of the passing
motions. Every label the page shows says the study is simulated.
"""
import json
import os
from pathlib import Path

import numpy as np

import world
from contracts import Experiment
from contracts.records import NOT_ASSESSED, SIMULATED_LABEL, SIMULATED_SCOPE, Outcome
from engine.humans import reduced
from engine.verify.articulated import _chain, _matrix, _read
from runtime import simulated
from runtime.store import digest
from runtime.trial import _published
from world.scene import subtree, world_transforms

from .bundle import Bundle

JOBS = os.cpu_count() or 1
FRAMES_PER_MOTION, FRAMES_IN_ALL = 20, 2000  # to keep a full study's page under about 10 MB
BONES = (("pelvis", "head"), ("pelvis", "r_foot"), ("pelvis", "l_foot"),
         *((a, b) for side in "rl" for a, b in (
             ("head", f"{side}_shoulder"), (f"{side}_shoulder", f"{side}_elbow"),
             (f"{side}_elbow", f"{side}_wrist"), (f"{side}_wrist", f"{side}_hand"))))
CATEGORIES = {"collision": "clearance", "self_collision": "clearance", "outer_reach": "reach",
              "joint_limits": "posture", "speed": "posture", "initial_state": "input",
              "grasp_geometry": "manipulation", "grasp_force": "manipulation",
              "object_motion": "manipulation", "door_motion": "manipulation"}
UNASSESSED = ", ".join(name.replace("_", " ") for name in NOT_ASSESSED)


def _missing_weights(result):
    """True when these bodies cannot be rebuilt here, so no record can be verified."""
    if not any(body["id"].startswith("gnm-") for body in result["bodies"]):
        return False
    path = os.environ.get("HS_GNM_WEIGHTS")
    return not (path and Path(path).is_file())


def load(path) -> Bundle:
    """A record that does not verify, or a result that does not reproduce, is refused."""
    path = Path(path)
    result = simulated.saved(path)
    spec = Experiment.model_validate_json(json.dumps(result["input"]))
    verified = not _missing_weights(result)
    if verified:
        simulated.check(spec, path, processes=JOBS)
    return _bundle(path, spec, result, verified)


def _nodes(scene):
    roles = {n.id: n.roles for n in scene.scene.nodes}
    return [{"id": node, "role": roles[node][0] if roles[node] else node, "kind": "mesh",
             "vertices": np.round(vertices, 4).tolist(), "faces": faces.tolist()}
            for node, (vertices, faces) in world.meshes(scene).items()]


def _frames(scene, body, trajectory, count):
    """At most `count` of the motion's own samples, evenly spaced, ends included."""
    samples = trajectory["samples"]
    picked = np.unique(np.linspace(0, len(samples) - 1, count).round().astype(int))
    joints = {j.id: j for j in scene.scene.joints}
    swung = {node: name for name, j in joints.items() for node in subtree(scene, j.child)}
    rest = world_transforms(scene)
    drawn = set(world.meshes(scene))
    frames = []
    for index in picked:
        sample, moved = samples[index], {}
        if body is None:
            angles = {name: sample["joints"][name][0] for name in joints}
            points = {}
        else:
            pose, angles = _read(sample, [*reduced.JOINT_NAMES, *reduced.GRIPS], joints)
            chain = _chain(body, pose)

            def at(frame, offset=(0.0, 0.0, 0.0)):
                r, p = chain[frame]
                return np.round(p + r @ np.array(offset, float), 4).tolist()

            head = next(c for c in body.capsules if c[0] == "head")
            points = {"pelvis": at("lean"), "head": at("lean", head[2])}
            for side, sign in (("r", 1), ("l", -1)):
                leg = next(c for c in body.capsules if c[0] == f"{side}_leg")
                points |= {f"{side}_foot": at("root", leg[2]),
                           f"{side}_shoulder": at(f"{side}_flex"),
                           f"{side}_elbow": at(f"{side}_elbow"),
                           f"{side}_wrist": at(f"{side}_wflex"),
                           f"{side}_hand": at(f"{side}_wdev", (0.0, -body.grip, 0.0))}
        now = world_transforms(scene, angles)
        for node in swung.keys() & drawn:
            moved[node] = now[node] @ np.linalg.inv(rest[node])
        for node, transform in (sample.get("objects") or {}).items():
            if node in drawn:
                moved[node] = _matrix(transform) @ np.linalg.inv(rest[node])
        frames.append({"t": sample["t"], "joints": points,
                       "transforms": {n: np.round(m, 5).reshape(16).tolist()
                                      for n, m in sorted(moved.items())}})
    return frames


def _checks(checks, prefix, known):
    return [{"id": f"{prefix}.{c['predicate']}",
             "category": CATEGORIES.get(c["predicate"], "task"), "predicate": c["predicate"],
             "status": c["status"], "reason": c["reason"], "measured": c["measured"],
             "threshold": c["threshold"], "margin": c["margin"],
             "unit": None if c["units"] == "boolean" else c["units"], "interval": c["interval"],
             "ids": [i for i in c["involved_ids"] if i in known], "evidence": c["evidence"],
             "source": f"engine.verify, {SIMULATED_SCOPE}, {SIMULATED_LABEL}"} for c in checks]


def _unresolved(reasons):
    """A record's reasons, with its assumptions named once in the run notes instead of on every
    trial and every row of the table."""
    kept = [r for r in reasons if not r.startswith(("assumption:", "published:"))]
    return kept + ["assumptions_are_listed_in_the_run_notes"]


def _recommendations(result):
    """One comparison per searched design, each sentence starting with the label."""
    optimized = result["optimize"]
    verdict = optimized["simulated"]
    names = {ident: row["design"] for ident, row in result["shown"].items()}
    best = verdict["recommended"]
    unassessed = ", ".join(name.replace("_", " ") for name in verdict["not_assessed"])
    out = []
    for candidate in optimized["candidates"]:
        if not candidate["edits"]:
            continue
        name = names[candidate["id"]]
        if best == candidate["id"]:
            said = f"the simulation recommends {name}"
        elif best:
            said = f"the simulation recommends {names[best]}, not this design"
        else:
            said = "no recommendation"
        if verdict["reasons"]:
            said += (". Noted: " if best else ": ") + "; ".join(verdict["reasons"])
        out.append({
            "baseline": names["base"], "candidate": name,
            "recommendation": f"{SIMULATED_LABEL}: {said}. Not assessed: {unassessed}. "
                              "The assumptions are listed in the run notes.",
            "record": candidate["comparison"],
            "stats": [{"label": f"{SIMULATED_LABEL}: conservative change in the share of simulated "
                                f"bodies that pass, {end} bound", "value":
                       candidate["comparison"]["change"][end],
                       "unit": "as a fraction from -1 to 1", "source": "studies.analysis.compare"}
                      for end in ("lower", "upper")]})
    return out


def _bundle(path, spec, result, verified):
    spec_json = spec.model_dump_json(by_alias=True)
    facts = tuple(sorted(result["facts"].items()))
    base = simulated._compiled(spec_json, facts, (), ())[0]
    scenes, designs = {}, []

    def built(name, deltas):
        edits = tuple(sorted((n, v if isinstance(v, str) else round(base.parameter(n) + v, 9))
                             for n, v in deltas))
        scenes[name] = simulated._compiled(spec_json, facts, edits, ())[0]
        return {"id": name, "label": name, "edits_m": deltas, "scene": _nodes(scenes[name])}

    for design in spec.designs:
        designs.append(built(design.id, design.edits_m))
    # the search also evaluates grid points the experiment did not name
    for candidate in result["optimize"]["candidates"]:
        name = result["shown"][candidate["id"]]["design"]
        if name not in scenes:
            designs.append(built(name, candidate["edits"]))
    # the studio takes the first design as the baseline, whatever order the experiment declares
    designs.sort(key=lambda d: bool(d["edits_m"]))
    known = {d["id"]: {n["id"] for n in d["scene"]} for d in designs}

    keys = sorted({key for c in result["optimize"]["candidates"]
                   for pair in c["paired_outcomes"] for key in pair})
    records = [Outcome.model_validate_json((path / "outcomes" / f"{key}.json").read_bytes())
               for key in keys]
    records = [r.model_dump(mode="json", by_alias=True) for r in records]
    passes = sum(r["status"] == "pass" for r in records)
    frames = max(1, min(FRAMES_PER_MOTION, FRAMES_IN_ALL // max(passes, 1)))
    searched = [b for b in result["bodies"] if b["cohort"] == "search"]
    trials = []
    for record in records:
        trial, key = record["trial"], record["trial_key"]
        design, passed = trial["design"], record["status"] == "pass"
        entry = {"key": key, "design": design, "body": trial["humans"][0],
                 "policy": trial["policy"], "pair": f"{trial['humans'][0]}/{trial['policy']}",
                 "status": record["status"], "validity": "provisional",
                 # a pass carries nothing unresolved here: the notes and the attempt say what
                 # was not assessed
                 "unresolved": [] if passed else _unresolved(record["reasons"]),
                 "checks": _checks(record["checks"], key[:16], known[design])}
        if passed:
            witness = next(a for a in record["attempts"] if simulated._passes(a))
            body = None
            if verified:
                body = simulated._sized(_spec_of(trial["humans"][0])).with_limits(
                    _published(result["profile"])[0] if result["profile"] else {})
            motion = _frames(scenes[design], body, witness["trajectory"], frames)
            entry |= {"witness": "witness", "attempts": [{
                "id": "witness", "strategy": witness["strategy"], "status": "pass",
                "reason": f"{SIMULATED_LABEL}; not assessed: {UNASSESSED}",
                "bones": BONES if body else [], "radius": 0.03, "frames": motion,
                "checks": _checks(simulated._shown(witness), f"{key[:16]}.witness",
                                  known[design])}]}
        trials.append(entry)

    verdict = result["optimize"]["simulated"]
    notes = [f"{SIMULATED_LABEL}.",
             f"Not assessed: {', '.join(n.replace('_', ' ') for n in verdict['not_assessed'])}.",
             *verdict["assumptions"],
             "A pass is a motion that passed every check but visibility. An unknown is not a "
             "failure.",
             "Counts in the design search record, such as verified_task_mass, are simulated "
             "passes, not verified ones, and are not tested on real people.",
             "Checking the saved records again cannot show: "
             f"{'; '.join(simulated.NOT_REVERIFIED)}.",
             f"Motions are shown for passing trials only, at most {frames} of their samples each. "
             "Every motion is in the study's outcomes directory.",
             "The held-out confirmation trials are not listed; the search record summarises them."]
    if not verified:
        notes.append("Not verified: the GNM weights that build these bodies are not here, so no "
                     "record was checked again and no posture is drawn.")
    code = records[0]["trial"]["solver_config"]["producer"] if records else digest(result)
    return Bundle.model_validate_json(json.dumps({
        "schema": "human-sim.studio-bundle.v0",
        "run": {"id": f"run-{digest(result)[:12]}", "title": f"Simulated study: {spec.id}",
                "source": "fixture",
                "fixture_label": f"{SIMULATED_LABEL}. Synthetic bodies. Not assessed: {UNASSESSED}.",
                "verified": verified, "experiment_ran": True, "complete": True,
                "code_revision": code[:12],
                "inputs_sha256": {"input (canonical JSON)": digest(result["input"]),
                                  "result.json (canonical JSON)": digest(result)},
                "notes": notes},
        "experiment": result["input"], "designs": designs,
        "policies": [p.id for p in spec.policies],
        "bodies": [{"id": b["id"], "label": f"Simulated body {n}, {b['group'].replace('_', ' ')}",
                    "groups": {"stature": b["group"]},
                    "measurements_m": {"stature": b["stature_m"],
                                       "shoulder_height": b["shoulder_height_m"],
                                       "arm_reach": b["arm_reach_m"]}}
                   for n, b in enumerate(searched, 1)],
        "trials": trials, "comparisons": _recommendations(result),
        "search": result["optimize"]}))


def _spec_of(body_id):
    """The body argument that made this id."""
    return None if body_id == reduced.SYNTHETIC.id \
        else "gnm:" + ":".join(body_id.removeprefix("gnm-v4-").split("-"))
