"""Compile an authored task graph to predicates over symbolic world state, and reject
graphs that cannot reach their goals before any motion is planned.

This checks logic only (facts, hands, order). Reach, collision and timing are the
planner's and verifier's job."""

import hashlib
import json
import re
from fnmatch import fnmatchcase
from graphlib import TopologicalSorter

from contracts import Experiment, Scene
from contracts.inputs import graph, unique

from .ops import INVARIANTS, OPS
from .spec import CompiledStep, CompiledTask, SceneInventory, Step, TaskSpec

# letters, digits, _ - $ (IFC GlobalIds use $). No dot: it splits subject from predicate.
ID = re.compile(r"[A-Za-z0-9_$-]+")
STATES = {"open", "closed", "on", "off", "empty", "contains_requested_volume"}
RELATIONS = ("stable_on_", "on_", "at_", "holding_")
OPPOSITES = (("open", "closed"), ("on", "off"), ("empty", "contains_requested_volume"))
OPTIONAL_FIELDS = ("via", "to", "volume_m3")
# ponytail: exhaustive over orders, so about 16 mutually independent steps is the practical
# limit (long chains are cheap). Prune commuting steps if real tasks get wider.
MAX_STEPS, MAX_STATES = 200, 200_000


class TaskError(ValueError):
    pass


def from_experiment(experiment: Experiment) -> TaskSpec:
    """One actor, the authored actions. Policies share this graph."""
    return TaskSpec(
        schema="human-sim.task-spec.v1", id=experiment.id, initial=experiment.initial,
        goals=experiment.goals, invariants=experiment.invariants,
        steps=tuple(Step(**a.model_dump()) for a in experiment.actions))


def compile_task(spec: TaskSpec | Experiment, scene: SceneInventory | Scene) -> CompiledTask:
    """`scene` may also be a contracts.Scene, read through tasks.shared.inventory."""
    if isinstance(scene, Scene):
        from .shared import inventory
        scene = inventory(scene)
    if isinstance(spec, Experiment):
        spec = from_experiment(spec)
    actors = {a.id: a for a in spec.actors}
    _check_ids(spec, scene, actors)
    _check_graph(spec)
    for name in spec.invariants:
        if name not in INVARIANTS:
            raise TaskError(f"unknown invariant {name}")
    steps = tuple(_compile_step(s, scene, actors) for s in spec.steps)
    needed = [f for s in steps for f in s.preconditions]
    needed += [f for s in steps for pair in s.conditional_preconditions for f in pair]
    for fact in (*spec.initial, *spec.goals, *needed):
        _check_fact(fact, scene, actors)
    _check_initial(spec.initial, actors)
    order, dead_end = _search(spec, steps, actors)
    canonical = json.dumps(scene.model_dump(mode="json"), sort_keys=True)
    return CompiledTask(
        schema="human-sim.compiled-task.v1", task_id=spec.id, scene_source=scene.source,
        scene_digest=hashlib.sha256(canonical.encode()).hexdigest(),
        actors=spec.actors, initial=spec.initial, goals=spec.goals, invariants=spec.invariants,
        steps=steps, witness_order=order, dead_end_order=dead_end, deadline_s=spec.deadline_s)


def _check_ids(spec, scene, actors):
    try:
        unique(a.id for a in spec.actors)
        unique(s.id for s in spec.steps)
        for step in spec.steps:
            unique(step.after)
    except ValueError as error:
        raise TaskError(str(error)) from None
    for name in (*scene.objects, *actors):
        if not ID.fullmatch(name):
            raise TaskError(f"id {name!r} may only use letters, digits, _ - $")
    if shared := set(scene.objects) & set(actors):
        raise TaskError(f"actor and object share ids {sorted(shared)}")
    for name, thing in scene.objects.items():
        if thing.handle and thing.handle not in scene.objects:
            raise TaskError(f"{name}: unresolved handle {thing.handle}")


def _check_graph(spec):
    if len(spec.steps) > MAX_STEPS:
        raise TaskError(f"more than {MAX_STEPS} steps")
    ids = {s.id for s in spec.steps}
    recoveries = {s.id for s in spec.steps if s.recovers}
    choices = _choices(spec.steps)
    if shared := set(choices) & ids:
        raise TaskError(f"choice names collide with step ids {sorted(shared)}")
    for step in spec.steps:
        if step.recovers and (step.after or step.choice or step.recovers not in ids - recoveries):
            raise TaskError(f"{step.id}: recovery must name an ordinary step and have no after/choice")
        if set(step.after) & recoveries:
            raise TaskError(f"{step.id}: cannot depend on a recovery step")
        if step.deadline_s and spec.deadline_s and step.deadline_s > spec.deadline_s:
            raise TaskError(f"{step.id}: deadline exceeds the task deadline")
    try:
        graph({**{s.id: s.after for s in spec.steps}, **choices})
    except ValueError as error:  # includes graphlib.CycleError
        raise TaskError(f"bad dependency graph: {error}") from None


def _choices(steps):
    found = {}
    for step in steps:
        if step.choice:
            found.setdefault(step.choice, []).append(step.id)
    return found


def _compile_step(step, scene, actors):
    def fail(why):
        raise TaskError(f"{step.id}: {why}")

    if step.op not in OPS:
        fail(f"unknown op {step.op}")
    op = OPS[step.op]
    if step.actor not in actors:
        fail(f"unknown actor {step.actor}")
    for field in op.needs:
        if getattr(step, field) is None:
            fail(f"{step.op} needs {field}")
    for field in OPTIONAL_FIELDS:
        if getattr(step, field) is not None and field not in op.needs + op.optional:
            fail(f"{step.op} does not take {field}")
    for field in ("target", "via", "to"):
        ref = getattr(step, field)
        if ref is None:
            continue
        if step.op == "handoff" and field == "to":
            if ref not in actors or ref == step.actor:
                fail(f"handoff must go to another actor, not {ref}")
        elif ref not in scene.objects:
            fail(f"unresolved object {ref}")
    for ref in step.uses:
        if ref not in scene.objects:
            fail(f"unresolved resource {ref}")
    for field, role in op.roles:
        ref = getattr(step, field)
        if role not in scene.objects[ref].roles:
            fail(f"{ref} is not {role}")

    handle = scene.objects[step.target].handle
    if "via" in op.optional and step.via and handle and step.via != handle:
        fail(f"{step.via} is not the handle of {step.target}")
    station = scene.objects[step.via].station if step.via in scene.objects else None
    if station is None and any("{station}" in t for t in op.pre):
        fail(f"{step.via} has no station in the scene")
    values = dict(actor=step.actor, target=step.target, via=step.via, to=step.to,
                  handle=step.via or handle or step.target, station=station)

    def fill(items):
        return tuple(item.format(**values) for item in items)

    gates = tuple(f for field in op.reach for f in scene.objects[getattr(step, field)].requires)
    resting = tuple(
        (f"{step.target}.{relation}{name}", need)
        for name, thing in scene.objects.items() if op.takes and "support" in thing.roles
        for relation in ("on_", "stable_on_") for need in thing.requires)
    return CompiledStep(
        **step.model_dump(), preconditions=fill(op.pre) + gates,
        conditional_preconditions=resting, absent=fill(op.absent), add=fill(op.add),
        delete=fill(op.delete), contacts=tuple(fill(pair) for pair in op.contacts),
        observe=fill(op.observe), controls=op.controls, termination=fill(op.add) + op.verified,
        failure_evidence=op.failure, free_hands=op.hands)


def _check_fact(fact, scene, actors):
    subject, dot, predicate = fact.partition(".")
    known = set(scene.objects) | set(actors)
    if not dot or subject not in known:
        raise TaskError(f"fact {fact!r}: unresolved subject")
    if predicate in STATES:
        return
    for relation in RELATIONS:
        if predicate.startswith(relation):
            if predicate[len(relation):] not in known:
                raise TaskError(f"fact {fact!r}: unresolved object")
            return
    raise TaskError(f"fact {fact!r}: unknown predicate")


def _check_initial(facts, actors):
    facts = set(facts)
    places, holders, held_by = {}, {}, {}
    for fact in facts:
        subject, _, predicate = fact.partition(".")
        for a, b in OPPOSITES:
            if predicate == a and f"{subject}.{b}" in facts:
                raise TaskError(f"initial state has both {fact} and {subject}.{b}")
        if predicate.startswith("holding_"):
            if subject not in actors:
                raise TaskError(f"{fact}: only actors hold things")
            holders.setdefault(predicate.removeprefix("holding_"), []).append(fact)
            held_by.setdefault(subject, []).append(fact)
        elif predicate.startswith(("at_", "on_", "stable_on_")):
            places.setdefault(subject, []).append(fact)
    for found in (*places.values(), *holders.values()):
        if len(found) > 1:
            raise TaskError(f"initial state places one thing twice: {sorted(found)}")
    if both := set(places) & set(holders):
        raise TaskError(f"held objects take their location from the holder: {sorted(both)}")
    for actor, found in held_by.items():
        if len(found) > actors[actor].hands:
            raise TaskError(f"{actor} holds more things than it has hands")


def _matches(facts, pattern):
    return any(fnmatchcase(fact, pattern) for fact in facts)


def _unmet(step, facts, actors):
    missing = [f for f in step.preconditions if f not in facts]
    missing += [need for when, need in step.conditional_preconditions
                if when in facts and need not in facts]
    missing += [f"not {p}" for p in step.absent if _matches(facts, p)]
    for actor, hands in ((step.actor, step.free_hands), (step.to, int(step.op == "handoff"))):
        if hands:
            held = sum(f.startswith(f"{actor}.holding_") for f in facts)
            if actors[actor].hands - held < hands:
                missing.append(f"{actor} has a free hand")
    return missing


def _carry(facts):
    """A held object is wherever its holder is."""
    pairs = (f.partition(".holding_") for f in facts)
    held = {thing: holder for holder, _, thing in pairs if thing}
    kept = {f for f in facts if f.partition(".at_")[0] not in held or ".at_" not in f}
    for thing, holder in held.items():
        kept |= {f"{thing}.at_{f.partition('.at_')[2]}" for f in facts if f.startswith(f"{holder}.at_")}
    return frozenset(kept)


def _apply(step, facts):
    kept = {f for f in facts if not any(fnmatchcase(f, p) for p in step.delete)}
    return _carry(kept | set(step.add))


def _search(spec, steps, actors):
    """Every step must sit on some order that reaches the goals. Return one such order, and
    one that meets every precondition but cannot finish, if there is any."""
    main = [s for s in steps if not s.recovers]
    recoveries = [s for s in steps if s.recovers]
    by_id = {s.id: s for s in main}
    choices = _choices(main)
    groups = {**choices, **{s.id: [s.id] for s in main if not s.choice}}
    ordered = [i for i in TopologicalSorter(
        {**{s.id: s.after for s in main}, **choices}).static_order() if i in by_id]
    goals = set(spec.goals)
    memo, attempts = {}, []
    stuck = [-1, "no step can start"]
    dead_end = []

    def dead_steps(done):
        """Steps that can no longer run: another alternative was taken, here or upstream."""
        dead = set()
        for name in ordered:
            step = by_id[name]
            taken = step.choice and any(m != name and m in done for m in choices[step.choice])
            if taken or any(all(m in dead for m in choices.get(d, [d])) for d in step.after):
                dead.add(name)
        return dead

    def visit(done, facts, path):
        """Return (useful step ids, one order) from here, or None if goals are unreachable."""
        key = (done, facts)
        if key in memo:
            return memo[key]
        if len(memo) >= MAX_STATES:
            raise TaskError("task graph too wide to check exhaustively")
        result = None
        dead = dead_steps(done)
        if all(done.intersection(m) or dead.issuperset(m) for m in groups.values()):
            if goals <= facts:
                result = (frozenset(), ())
            elif len(done) > stuck[0]:
                stuck[:] = len(done), f"all steps run but goals unmet: {sorted(goals - facts)}"
        else:
            useful, order, blocked, moved = set(), None, {}, False
            for step in main:
                if step.id in done or step.id in dead or not all(
                        done.intersection(choices.get(d, [d])) for d in step.after):
                    continue
                if unmet := _unmet(step, facts, actors):
                    blocked[step.id] = unmet
                    continue
                moved = True
                if recoveries:
                    attempts.append((done, facts, step, path))
                rest = visit(done | {step.id}, _apply(step, facts), (*path, step.id))
                if rest is None:
                    if not dead_end:
                        dead_end.extend((*path, step.id))
                    continue
                useful |= {step.id} | rest[0]
                order = order or (step.id, *rest[1])
            if order:
                result = (frozenset(useful), order)
            elif not moved and len(done) > stuck[0]:
                stuck[:] = len(done), f"blocked after {sorted(done)}: {blocked}"
        memo[key] = result
        return result

    start = _carry(set(spec.initial))
    found = visit(frozenset(), start, ())
    if found is None:
        raise TaskError(f"goals are unreachable; {stuck[1]}")
    if never := [s.id for s in main if s.id not in found[0]]:
        raise TaskError(f"steps that can never succeed: {never}")
    hazard = tuple(dead_end)  # nominal orders only, before recovery states are explored

    # A recovery covers a failure that leaves the symbolic state unchanged (a miss, a blocked
    # approach). It must apply where the step was attempted and still let the task finish.
    # ponytail: failures that move things (a drop) need failure effects on ops; add then.
    for fix in recoveries:
        for done, facts, step, path in list(attempts):
            if step.id != fix.recovers or _unmet(fix, facts, actors):
                continue
            fixed = _apply(fix, facts)
            if not _unmet(step, fixed, actors) and visit(
                    done | {step.id}, _apply(step, fixed), (*path, step.id)) is not None:
                break
        else:
            raise TaskError(f"recovery steps that cannot run and allow a retry: {[fix.id]}")
    return found[1], hazard
