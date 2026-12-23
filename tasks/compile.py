"""Compile an authored task graph to predicates over symbolic world state, and reject
graphs that cannot reach their goals before any motion is planned.

This checks logic only (facts, hands, order). Reach, collision and timing are the
planner's and verifier's job."""

import re
from fnmatch import fnmatchcase

from contracts import Experiment
from contracts.inputs import graph, unique

from .ops import INVARIANTS, OPS
from .spec import CompiledStep, CompiledTask, Scene, Step, TaskSpec

ID = re.compile(r"[A-Za-z0-9_]+")
STATES = {"open", "closed", "on", "off", "empty", "contains_requested_volume"}
RELATIONS = ("stable_on_", "on_", "at_", "holding_")
OPPOSITES = (("open", "closed"), ("on", "off"), ("empty", "contains_requested_volume"))
# ponytail: exhaustive search, fine for tens of steps; prune by partial order if graphs grow
MAX_STATES = 200_000


class TaskError(ValueError):
    pass


def from_experiment(experiment: Experiment) -> TaskSpec:
    """One actor, the authored actions. Policies share this graph."""
    return TaskSpec(
        schema="human-sim.task.v1", id=experiment.id, initial=experiment.initial,
        goals=experiment.goals, invariants=experiment.invariants,
        steps=tuple(Step(**a.model_dump()) for a in experiment.actions))


def compile_task(spec: TaskSpec | Experiment, scene: Scene) -> CompiledTask:
    if isinstance(spec, Experiment):
        spec = from_experiment(spec)
    actors = {a.id: a for a in spec.actors}
    _check_ids(spec, scene, actors)
    _check_graph(spec)
    for name in spec.invariants:
        if name not in INVARIANTS:
            raise TaskError(f"unknown invariant {name}")
    steps = tuple(_compile_step(s, scene, actors) for s in spec.steps)
    for fact in (*spec.initial, *spec.goals, *(f for s in steps for f in s.preconditions)):
        _check_fact(fact, scene, actors)
    _check_initial(spec.initial)
    return CompiledTask(
        schema="human-sim.compiled-task.v1", task_id=spec.id, scene_source=scene.source,
        actors=spec.actors, initial=spec.initial, goals=spec.goals, invariants=spec.invariants,
        steps=steps, witness_order=_search(spec, steps, actors), deadline_s=spec.deadline_s)


def _check_ids(spec, scene, actors):
    try:
        unique(a.id for a in spec.actors)
        unique(s.id for s in spec.steps)
    except ValueError as error:
        raise TaskError(str(error)) from None
    for name in (*scene.objects, *actors):
        if not ID.fullmatch(name):
            raise TaskError(f"id {name!r} must be letters, digits or underscores")
    if shared := set(scene.objects) & set(actors):
        raise TaskError(f"actor and object share ids {sorted(shared)}")


def _check_graph(spec):
    ids = {s.id for s in spec.steps}
    recoveries = {s.id for s in spec.steps if s.recovers}
    choices = {}
    for step in spec.steps:
        if step.choice:
            choices.setdefault(step.choice, []).append(step.id)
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

    station = scene.objects[step.via].station if step.via in scene.objects else None
    templates = (*op.pre, *op.absent, *op.add, *op.delete)
    if station is None and any("{station}" in t for t in templates):
        fail(f"{step.via} has no station in the scene")
    values = dict(actor=step.actor, target=step.target, via=step.via, to=step.to,
                  handle=step.via or step.target, station=station)

    def fill(items):
        return tuple(item.format(**values) for item in items)

    gates = scene.objects[step.target].requires if op.gated else ()
    contacts = tuple(fill(pair) for pair in op.contacts)
    return CompiledStep(
        **step.model_dump(), preconditions=fill(op.pre) + gates, absent=fill(op.absent),
        add=fill(op.add), delete=fill(op.delete), contacts=contacts, observe=fill(op.observe),
        controls=op.controls, termination=fill(op.add) + op.verified,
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


def _check_initial(facts):
    facts = set(facts)
    places, holders = {}, {}
    for fact in facts:
        subject, _, predicate = fact.partition(".")
        for a, b in OPPOSITES:
            if predicate == a and f"{subject}.{b}" in facts:
                raise TaskError(f"initial state has both {fact} and {subject}.{b}")
        if predicate.startswith("holding_"):
            holders.setdefault(predicate.removeprefix("holding_"), []).append(subject)
        elif predicate.startswith(("at_", "on_", "stable_on_")):
            places.setdefault(subject, []).append(fact)
    for found in (*places.values(), *holders.values()):
        if len(found) > 1:
            raise TaskError(f"initial state places one thing twice: {sorted(found)}")


def _matches(facts, pattern):
    return any(fnmatchcase(fact, pattern) for fact in facts)


def _unmet(step, facts, actors):
    missing = [f for f in step.preconditions if f not in facts]
    missing += [f"not {p}" for p in step.absent if _matches(facts, p)]
    for actor, hands in ((step.actor, step.free_hands), (step.to, int(step.op == "handoff"))):
        if hands:
            held = sum(f.startswith(f"{actor}.holding_") for f in facts)
            if actors[actor].hands - held < hands:
                missing.append(f"{actor} has a free hand")
    return missing


def _apply(step, facts):
    kept = {f for f in facts if not any(fnmatchcase(f, p) for p in step.delete)}
    return frozenset(kept | set(step.add))


def _search(spec, steps, actors):
    """Every step must sit on some order that reaches the goals; return one such order."""
    main = [s for s in steps if not s.recovers]
    recoveries = [s for s in steps if s.recovers]
    groups = {}  # choice name or lone step id -> member ids
    for s in main:
        groups.setdefault(s.choice or s.id, set()).add(s.id)
    member = {s.id: s.choice or s.id for s in main}
    goals = set(spec.goals)
    memo, recoverable = {}, set()
    stuck = [-1, "no step can start"]

    def done_group(name, done):
        return bool(groups.get(name, {name}) & done)

    def visit(done, facts):
        """Return (useful step ids, one order) from here, or None if goals are unreachable."""
        key = (done, facts)
        if key in memo:
            return memo[key]
        if len(memo) >= MAX_STATES:
            raise TaskError("task graph too large to check exhaustively")
        result = None
        if all(done_group(g, done) for g in groups):
            if goals <= facts:
                result = (frozenset(), ())
            elif len(done) > stuck[0]:
                stuck[:] = len(done), f"all steps run but goals unmet: {sorted(goals - facts)}"
        else:
            useful, order, blocked, moved = set(), None, {}, False
            for step in main:
                if done_group(member[step.id], done) or not all(done_group(d, done) for d in step.after):
                    continue
                if unmet := _unmet(step, facts, actors):
                    blocked[step.id] = unmet
                    continue
                moved = True
                for fix in recoveries:
                    if fix.recovers == step.id and not _unmet(fix, facts, actors) \
                            and not _unmet(step, _apply(fix, facts), actors):
                        recoverable.add(fix.id)
                rest = visit(done | {step.id}, _apply(step, facts))
                if rest is None:
                    continue
                useful |= {step.id} | rest[0]
                order = order or (step.id, *rest[1])
            if order:
                result = (frozenset(useful), order)
            elif not moved and len(done) > stuck[0]:
                stuck[:] = len(done), f"blocked after {sorted(done)}: {blocked}"
        memo[key] = result
        return result

    found = visit(frozenset(), frozenset(spec.initial))
    if found is None:
        raise TaskError(f"goals are unreachable; {stuck[1]}")
    if never := [s.id for s in main if s.id not in found[0]]:
        raise TaskError(f"steps that can never succeed: {never}")
    if useless := [s.id for s in recoveries if s.id not in recoverable]:
        raise TaskError(f"recovery steps that cannot run and allow a retry: {useless}")
    return found[1]
