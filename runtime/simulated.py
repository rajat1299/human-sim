"""A verdict on simulated bodies for a retrieve-only study, and the study that compares designs
with it.

The verdict is not the verified pass: it has its own scope, `run_trial` keeps answering
`unknown`, and it is `simulated, not tested on real people`.

- `pass`: a motion passed every check the verifier makes except visibility.
- `fail`: only when a certificate shows that no accepted motion could hold the object.
- `unknown`: everything else. A motion that was not found proves nothing.

Visibility, balance and gait, dynamics and cost are never assessed. Every record is saved, and a
saved record is never trusted: its motions are verified again and it must come out the same.
"""
import json
import sys
import time
from collections import Counter
from functools import lru_cache
from multiprocessing import get_context
from pathlib import Path

import world
from contracts import Attempt, Check, Experiment, Trajectory, outcome_reference
from contracts.provenance import Trial, canonical_digest, make_trial
from contracts.records import NOT_ASSESSED, SIMULATED_LABEL, SIMULATED_SCOPE, Outcome
from design import Compiled, DesignSpace, Variable, design_id, optimize
from engine.verify.exclusion import exclusion
from studies.scenarios.load import REGISTRY, Registry, _check_measurements, resolve
from tasks import compile_task
from world.patch import _constraints

from .execution import revision
from .store import publish
from .trial import NOT_REVERIFIED as NOT_REPLAYED
from .trial import (FACT, MEASURED, _body, _entry, _record, _score, _strategy_shown, _Trial)

SCOPE = SIMULATED_SCOPE
LABEL = SIMULATED_LABEL
FIDELITY = "simulated_reduced_body"
SCHEMA = "human-sim.simulated-study.v1"
# said by every outcome that decides, and by every unknown one too
ALWAYS = (LABEL, *(f"not_assessed:{name}" for name in NOT_ASSESSED))
# what checking saved records again cannot establish
NOT_REVERIFIED = (*NOT_REPLAYED, "that a found motion was not replaced by a worse one")
# prespecified stature groups, metres
SHORT_M, TALL_M = 1.60, 1.75
# the perturbations a held-out confirmation applies
NUISANCES = {"stance": {"stance.offset_m": 0.04}, "friction": {"friction.scale": 0.7},
             "load": {"load.scale": 1.3}, "geometry": {"cup.rest_x_m": 0.01}}
_SCALED = {"friction": "friction", "load": "mass_kg"}  # perturbation -> the assumed fact


def _draw(trial):
    """The perturbation a record states. A value this evaluator does not apply is refused."""
    expected = set(NUISANCES.get(trial.nuisance, ()))
    if set(trial.uncertainty_draw) != expected \
            or trial.nuisance not in (None, "nominal", *NUISANCES):
        raise ValueError(f"cannot apply {trial.uncertainty_draw} as {trial.nuisance}")
    return trial.uncertainty_draw


@lru_cache(maxsize=64)
def _compiled(spec_json, facts, edits, geometry):
    """(scene, task) for absolute `edits`, assumed `facts` and a geometry error, as items."""
    spec = Experiment.model_validate_json(spec_json)
    entry = Registry.model_validate_json(REGISTRY.read_text()).entries[spec.scene]
    values = {**entry.overrides, **dict(edits), **dict(facts)}
    for name, error in geometry:
        name = name.removesuffix("_m")
        now = values.get(name)
        if now is None:
            now = world.compile_scene(entry.world, {**entry.overrides, **dict(facts)}).parameter(name)
        values[name] = round(now + error, 9)
    scene = world.compile_scene(entry.world, values)
    _check_measurements(spec.id, scene)
    return scene, compile_task(spec, scene.scene, scene_digest=scene.digest)


@lru_cache(maxsize=256)
def _sized(body):
    return _body(body)


def _specs(spec, cohort):
    """A cohort's bodies: consecutive indices of one seed, none chosen or left out."""
    seed = spec.seed if cohort == "search" else spec.population.holdout_seed
    count = spec.population.identities if cohort == "search" \
        else spec.population.holdout_identities or 0
    return [f"gnm:{seed}:{index}" for index in range(count)]


def _shown(attempt):
    """The checks the simulated verdict rests on: all but visibility."""
    return [c for c in attempt["checks"] if c["predicate"] != "visibility"]


def _passes(attempt):
    checks = _shown(attempt)
    return any(c["predicate"] == "goals" for c in checks) \
        and all(c["status"] == "pass" for c in checks)


class _Run(_Trial):
    """One stated trial, rebuilt from its record and refused if the inputs make another."""

    scope = SCOPE

    def __init__(self, spec_json, trial, body):
        spec = Experiment.model_validate_json(spec_json)
        config = trial.solver_config
        facts = {k[len(FACT):]: v for k, v in config.items() if k.startswith(FACT)}
        draw = _draw(trial)
        edits = tuple(sorted(trial.edits.items()))
        geometry = tuple(draw.items()) if trial.nuisance == "geometry" else ()
        self.trial, self.facts = trial, facts
        self.scene, self.task = _compiled(spec_json, tuple(sorted(facts.items())), edits, geometry)
        record = self._equip(_sized(body), config.get("profile"), None)
        base = _compiled(spec_json, tuple(sorted(facts.items())), (), ())[0]
        rebuilt = {
            "input": canonical_digest(spec.model_dump(mode="json", by_alias=True)),
            "base scene": base.digest, "scene": self.scene.digest, "task": self.task.digest(),
            "body": {record.id: self.body.digest(record)}, "code": canonical_digest(revision()),
            "scope": (SCOPE, FIDELITY)}
        stated = {
            "input": trial.input_digest, "base scene": trial.base_scene_revision,
            "scene": trial.asset_hashes.scene, "task": trial.asset_hashes.task,
            "body": trial.asset_hashes.humans, "code": config.get("producer"),
            "scope": (trial.validation_scope, trial.fidelity)}
        if wrong := [name for name in rebuilt if rebuilt[name] != stated[name]]:
            raise ValueError(f"the trial record's {wrong} differ from what its inputs make")
        x, z = _entry(self.scene, self.task)
        self.start = (x + draw.get("stance.offset_m", 0.0), z)
        if fact := _SCALED.get(trial.nuisance):
            held = f"{self.held_object()}.{fact}"
            if held not in facts:
                raise ValueError(f"{trial.nuisance} changes nothing: {held} was not supplied")
            scale, = draw.values()
            facts = {name: value * scale if name.rpartition(".")[2] == fact else value
                     for name, value in facts.items()}
            self.scene, self.task = _compiled(spec_json, tuple(sorted(facts.items())), edits, ())
        self.declared += [f"assumption:perturbed_{name}={value}" for name, value in draw.items()]
        policy = next(p for p in spec.policies if p.id == trial.policy)
        self._strategies(policy, tuple(str(config["stances"]).split(",")))

    def held_object(self):
        return next((goal.removeprefix("actor.holding_") for goal in self.task.goals
                     if goal.startswith("actor.holding_")), None)

    def bound(self):
        node = self.held_object()
        # the certificate is about the modelled body and policy only; a chair could raise it
        if node is None or self.unsupported:
            return None
        return exclusion(self.scene, node, self.body)

    def _state(self, status, checks, attempts, reasons):
        reasons = list(dict.fromkeys(reasons))
        cited = outcome_reference(
            self.trial.trial_key, status,
            [Check.model_validate_json(json.dumps(c)) for c in checks],
            [Attempt.model_validate_json(json.dumps(a)) for a in attempts], reasons=reasons)
        return _record({
            "schema": "human-sim.outcome.v1", "trial_key": self.trial.trial_key,
            "trial": self.trial.model_dump(mode="json", by_alias=True), "status": status,
            "attempts": attempts, "witness": cited if status == "pass" else None,
            "certificate": cited if status == "fail" else None, "reasons": reasons,
            "checks": [{**c, "evidence": cited} for c in checks], "elapsed_s": None,
            "resources": {}, "validation": None})

    def excluded(self, bound):
        check = dict(
            schema="human-sim.check.v1", scope=SCOPE, predicate="outer_reach", status="fail",
            reason="no_accepted_posture_brings_a_shoulder_within_reach",
            involved_ids=[self.held_object()], interval=[0.0, 0.0],
            measured=float(bound["measured"]), threshold=float(bound["threshold"]), units="m",
            margin=float(bound["threshold"] - bound["measured"]),
            evidence=self.trial.trial_key)
        return self._state("fail", [check], [], [*self.declared, *ALWAYS])

    def decide(self, attempts):
        passed = next((a for a in attempts if _passes(a)), None)
        if passed:
            return self._state("pass", _shown(passed), attempts, [*self.declared, *ALWAYS])
        best = max(attempts, key=_score, default=None)
        checks = _shown(best) if best else []
        reasons = [*self.declared, *ALWAYS, "no_motion_passed_every_check",
                   *(f"{c['predicate']}:{c['reason']}" for c in checks if c["status"] != "pass")]
        if attempts:
            reasons.append("search_is_not_exhaustive")
        return self._state("unknown", checks, attempts, reasons + self.unsupported)

    def replayed(self, given):
        """A saved record's motions, verified again without the planner."""
        saved = given.get("attempts") or []
        if len(saved) != len(self.strategies):
            raise ValueError(f"the trial makes {len(self.strategies)} attempts, "
                             f"the record holds {len(saved)}")
        attempts = []
        for (stance, hand), old in zip(self.strategies, saved):
            if old.get("trajectory") is None:
                raise ValueError(f"attempt {old.get('strategy')} records no motion")
            attempts.append(self.attempt(stance, hand, old["trajectory"]))
            if attempts[-1]["status"] == "error":
                raise ValueError(f"attempt {stance}/{hand} is not a readable motion")
            # the verifier accepts a start anywhere near the entry, so the stated one is bound here
            x, _, z = old["trajectory"]["samples"][0]["roots"][self.task.actors[0].id]["translation"]
            if max(abs(x - self.start[0]), abs(z - self.start[1])) > 1e-6:
                raise ValueError(f"attempt {stance}/{hand} does not start where the trial does")
            if not _strategy_shown(stance, hand, old["trajectory"], self.scene):
                raise ValueError(f"the motion is not a {stance}/{hand} attempt")
        return attempts


def _plan(run, stance, hand):
    from engine.motion import articulated as planner

    seed = run.trial.seeds["planner"]
    plan = planner.attempt(run.scene, run.task, run.start, hand, stance == "fixed", seed, run.body)
    return Trajectory.model_validate_json(json.dumps(planner.trajectory(
        run.scene, plan["states"], run.trial.trial_key, run.body))).model_dump(
            mode="json", by_alias=True)


def _same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _judge(job):
    """One trial's outcome, saved if it is new and compared if it was saved before."""
    spec_json, trial_json, body, path, planning = job
    trial, path = Trial.model_validate_json(trial_json), Path(path)
    run = _Run(spec_json, trial, body)
    given = json.loads(path.read_bytes()) if path.exists() else None
    if given is None and not planning:
        raise ValueError(f"no saved record for trial {trial.trial_key}")
    bound = run.bound()
    if bound and bound["excluded"]:
        data = run.excluded(bound)
    elif given is None:
        data = run.decide([run.attempt(stance, hand, _plan(run, stance, hand))
                           for stance, hand in run.strategies])
    else:
        data = run.decide(run.replayed(given))
    if given is None:
        publish(path, json.dumps(data, allow_nan=False).encode())
    elif not _same(data, given):
        raise ValueError(f"the saved record {path.name} does not reproduce")
    return data


class Study:
    """An experiment on simulated bodies: its design space, scenes, cohorts and evaluator."""

    def __init__(self, source, output, *, profile=None, facts=None, processes=1, planning=True):
        self.spec = source if isinstance(source, Experiment) \
            else Experiment.model_validate_json(Path(source).read_text())
        for name, value in (facts or {}).items():
            if name.rpartition(".")[2] not in MEASURED or type(value) not in (int, float):
                raise ValueError(f"only {MEASURED} may be supplied, not {name}={value!r}")
        resolve(self.spec)  # a study whose designs cannot be built is refused here
        self.profile, self.facts = profile, {k: float(v) for k, v in (facts or {}).items()}
        self.output, self.processes, self.planning = Path(output), processes, planning
        self.spec_json = self.spec.model_dump_json(by_alias=True)
        self.base = self._scene(())[0]
        self.space = self._space()
        self.unassessed = set()  # undeclared constraints nothing decided
        self._bodies = {}  # body id -> the spec that builds it
        self._pool = None

    def _scene(self, edits, geometry=()):
        return _compiled(self.spec_json, tuple(sorted(self.facts.items())), edits,
                         tuple(sorted(dict(geometry).items())))

    def _space(self):
        """The values the declared designs use, for each searched variable."""
        variables = []
        for name in self.spec.search.variables:
            used = {v for d in self.spec.designs for n, v in d.edits_m if n == name}
            element = name.rpartition(".")[0]
            variables.append(Variable(
                name=name, element=element, original=self.base.parameter(name),
                values=tuple(sorted(used | {0.0})),
                impacted=tuple(n.id for n in self.base.scene.nodes if element in n.dependencies)))
        return DesignSpace(variables=tuple(variables), base_revision=self.base.digest)

    def _absolute(self, edits):
        return tuple(sorted(
            (name, value if isinstance(value, str)
             else round(self.base.parameter(name) + value, 9)) for name, value in edits))

    def compile_scene(self, edits, geometry):
        absolute = self._absolute(edits)
        scene, task = self._scene(absolute, geometry)
        return Compiled(scene_revision=scene.digest, edits=dict(absolute),
                        tasks={self.spec.id: task.digest()})

    def check(self, edits):
        """The declared constraints as world/ judges them, and any other that fails."""
        candidate = self._scene(self._absolute(edits))[0]
        kitchen = {"wall_cabinet", "shelf", "cup"} <= {n.id for n in self.base.scene.nodes}
        out = {}
        for item in _constraints(self.base, candidate, kitchen):
            if item.name in self.spec.search.constraints or item.status == "fail":
                out[item.name] = item.status
            elif item.status == "unknown":
                self.unassessed.add(item.name)
        return out

    def cohort(self, name, bodies=None):
        """The base design's trial records for one cohort."""
        population = self.spec.population
        seed = self.spec.seed if name == "search" else population.holdout_seed
        trials, task = [], self._scene(())[1]
        for spec in _specs(self.spec, name) if bodies is None else bodies:
            maker = _Run.__new__(_Run)
            maker.facts = self.facts
            record = maker._equip(_sized(spec), self.profile, None)
            self._bodies[record.id] = spec
            stature = self._stature(maker.body)
            group = "under_1.60m" if stature < SHORT_M else \
                "over_1.75m" if stature > TALL_M else "1.60_to_1.75m"
            settings = {"planner": "articulated-v1", "stances": "step",
                        **{FACT + k: v for k, v in self.facts.items()}}
            if self.profile is not None:
                settings["profile"] = self.profile
            settings["producer"] = canonical_digest(revision())
            for policy in self.spec.policies:
                trials.append(make_trial(
                    input_digest=canonical_digest(
                        self.spec.model_dump(mode="json", by_alias=True)),
                    scene=self.spec.scene, scene_revision=self.base.digest,
                    base_scene_revision=self.base.digest, design="base", edits={},
                    task=self.spec.id, humans=[record.id], policy=policy.id, cohort=name, draw=0,
                    weight=1.0, cluster=record.id,
                    groups=[f"policy={policy.id}", f"stature={group}"], nuisance=None,
                    uncertainty_draw={}, seeds={"cohort": seed, "planner": 0},
                    fidelity=FIDELITY, validation_scope=SCOPE, solver_config=settings,
                    asset_hashes={"scene": self.base.digest, "task": task.digest(),
                                  "humans": {record.id: maker.body.digest(record)}}))
        return trials

    @staticmethod
    def _stature(body):
        return round(body.height + 0.06, 4)  # `height` is the walking disc's, 6 cm short

    def proven_at_base(self, cohorts):
        """Per cohort, the base trials a certificate already fails. Nothing is planned.

        Only those can be counted as gained, so a cohort with none rules out a recommendation.
        """
        out = {}
        for name, trials in cohorts.items():
            bounds = [_Run(self.spec_json, t, self._bodies[t.humans[0]]).bound() for t in trials]
            fail = sum(bool(b and b["excluded"]) for b in bounds)
            out[name] = {"bodies_proven_to_fail_at_base": fail, "of": len(trials),
                         "fraction": fail / len(trials) if trials else 0.0}
        return out

    def described(self, trial):
        body = _sized(self._bodies[trial.humans[0]])
        joints = {name: offset for name, _, offset, _, _ in body.joints}
        return {"id": trial.humans[0], "cohort": trial.cohort,
                "stature_m": self._stature(body),
                "shoulder_height_m": round(joints["lean"][1] + joints["r_flex"][1], 4),
                "arm_reach_m": round(body.arm_reach, 4),
                "group": dict(g.split("=", 1) for g in trial.groups)["stature"]}

    def evaluate(self, trials):
        began = time.monotonic()
        jobs = [(self.spec_json, t.model_dump_json(by_alias=True), self._bodies[t.humans[0]],
                 str(self.output / "outcomes" / f"{t.trial_key}.json"), self.planning)
                for t in trials]
        if self.processes == 1:
            done = [_judge(job) for job in jobs]
        else:
            self._pool = self._pool or get_context("spawn").Pool(self.processes)
            done = self._pool.map(_judge, jobs, chunksize=1)
        if trials:
            found = Counter(d["status"] for d in done)
            first = trials[0]
            print(f"{first.design} ({first.cohort}{f', {first.nuisance}' if first.nuisance else ''}): "
                  + ", ".join(f"{found[s]} {s}" for s in ("pass", "fail", "unknown"))
                  + f", {time.monotonic() - began:.0f} s", file=sys.stderr, flush=True)
        return [Outcome.model_validate_json(json.dumps(d)) for d in done]

    def run(self, bodies=None):
        """The study's result as JSON data. `bodies` is {"search": [...], "holdout": [...]}."""
        cohorts = {name: self.cohort(name, (bodies or {}).get(name))
                   for name in ("search", "holdout")}
        groups = {name: {(t.policy, g) for t in trials for g in t.groups}
                  for name, trials in cohorts.items()}
        uncovered = sorted(groups["search"] - groups["holdout"]) if cohorts["holdout"] else []
        proven = self.proven_at_base(cohorts)
        words = {"search": "search", "holdout": "held-out"}
        impossible = [f"no {words[name]} body is proven to fail on the base design, so no design "
                      "can show a proven gain" for name, found in proven.items()
                      if found["of"] and not found["bodies_proven_to_fail_at_base"]]
        print("proven to fail on the base design, before any planning: " + ", ".join(
            f"{found['bodies_proven_to_fail_at_base']} of {found['of']} {words[name]} trials"
            for name, found in proven.items()), *impossible, sep="\n", file=sys.stderr, flush=True)
        try:
            result = optimize(
                self.spec, self.space, cohorts["search"], self.evaluate, self.compile_scene,
                check=self.check, holdout=[] if uncovered else cohorts["holdout"],
                confirm=self.evaluate, nuisances=NUISANCES)
        finally:
            if self._pool:
                self._pool.terminate()
                self._pool = None
        not_assessed = [*NOT_ASSESSED, *(f"constraint:{n}" for n in sorted(self.unassessed))]
        result["simulated"]["not_assessed"] = not_assessed
        if uncovered:
            impossible.append(f"no confirmation was run: the held-out cohort lacks {uncovered}")
        result["reasons"] += impossible
        result["simulated"]["reasons"] += impossible
        names = {design_id(self.space.edits(dict(d.edits_m))): d.id
                 for d in reversed(self.spec.designs)}
        data = {
            "schema": SCHEMA, "scope": SCOPE, "label": LABEL,
            "input": self.spec.model_dump(mode="json", by_alias=True),
            "profile": self.profile, "facts": self.facts, "optimize": result,
            "not_assessed": not_assessed,
            "shown_note": "counts of simulated bodies; not a recommendation",
            "shown": {c["id"]: _counts(names.get(c["id"], c["id"]), c) for c in result["candidates"]},
            "largest_conservative_gain": {
                **proven, "fraction": min(found["fraction"] for found in proven.values()),
                "note": "a design can be counted as gaining no more than the share proven to "
                        "fail at base, since an unknown at base may already have been a pass"},
            "bodies": [self.described(t) for trials in cohorts.values() for t in trials
                       if t.policy == self.spec.policies[0].id]}
        return json.loads(json.dumps(data, allow_nan=False))


def _counts(design, candidate):
    """How many bodies pass, fail or are unknown on a design, and what changed from base."""
    table = candidate["comparison"]["transitions"]
    after = lambda status: sum(row[status]["count"] for row in table.values())
    return {"design": design, "pass": after("pass"), "fail": after("fail"),
            "unknown": after("unknown"), "error": after("error"),
            "pass_not_at_base": sum(row["pass"]["count"]
                                    for before, row in table.items() if before != "pass"),
            "pass_at_base_not_here": sum(cell["count"]
                                         for status, cell in table["pass"].items()
                                         if status != "pass")}


def recommend(source, output, *, profile=None, facts=None, bodies=None, processes=1):
    """Run the study, reusing saved records that reproduce, and write OUTPUT/result.json."""
    study = Study(source, output, profile=profile, facts=facts, processes=processes)
    result = study.run(bodies)
    study.output.mkdir(parents=True, exist_ok=True)
    (study.output / "result.json").write_text(json.dumps(result, indent=1, allow_nan=False))
    return result


def saved(directory):
    """result.json as written, only if it says it is a simulated study."""
    result = json.loads((Path(directory) / "result.json").read_bytes())
    if not isinstance(result, dict) or result.get("schema") != SCHEMA:
        raise ValueError("not a simulated study result")
    return result


def check(source, directory, *, bodies=None, processes=1):
    """Re-verify every record without the planner and rebuild result.json; raise unless equal."""
    given = saved(directory)
    study = Study(source, directory, profile=given.get("profile"), facts=given.get("facts"),
                  processes=processes, planning=False)
    result = study.run(bodies)
    if not _same(result, given):
        wrong = sorted(k for k in result.keys() | given.keys()
                       if not _same(result.get(k), given.get(k)))
        raise ValueError(f"result.json does not reproduce: {wrong}")
    return result
