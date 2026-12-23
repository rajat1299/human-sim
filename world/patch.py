"""Copy-only design patches: write supported edits to a copy, reimport it and compare.

The source is never modified.
"""
from pathlib import Path

import numpy as np

from contracts import Patch

from . import kitchen as builders
from .compile import compile_scene, load_params, params_document
from .frames import from_transform, to_transform
from .records import Constraint, PatchReport
from .scene import (
    bounds,
    contact_points,
    contacts,
    meshes,
    stands,
    subtree,
    validate,
    world_transforms,
)

MOVABLE = {"top_y": 1, "rest_x": 0, "rest_z": 2}  # IFC edits that are pure translations
TOLERANCE = 1e-5


class StaleBase(ValueError):
    pass


def _same(a, b):
    """Equal records, with an absolute tolerance on floats only."""
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= TOLERANCE
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return (isinstance(b, (list, tuple)) and len(a) == len(b)
                and all(map(_same, a, b)))
    return a == b


def _node_records(cs):
    """Node id -> everything the scene says about it, with geometry in world coordinates."""
    transforms = world_transforms(cs)
    specs = {}
    for name, spec in cs.parameter_specs.items():
        node_id, _, key = name.rpartition(".")
        specs.setdefault(node_id, {})[key] = spec.model_dump(mode="json")
    out = {}
    for node in cs.scene.nodes:
        record = node.model_dump(mode="json", exclude={"local", "provenance"})
        record.update(
            world=transforms[node.id].tolist(),
            evidence=cs.evidence[node.provenance].model_dump(mode="json"),
            assets={n: cs.assets[n].model_dump(mode="json")
                    for n in {*node.render, *node.collision}},
            sites=cs.sites.get(node.id, {}), meta=cs.meta.get(node.id, {}),
            specs=specs.get(node.id, {}),
            unresolved=sorted((u.fact, u.reason, u.choices) for u in cs.unresolved
                              if u.node == node.id))
        out[node.id] = record
    return out


def _changed_nodes(a, b):
    """Node ids whose geometry, targets, parameters or semantics differ."""
    x, y = _node_records(a), _node_records(b)
    return {k for k in x.keys() | y.keys() if not _same(x.get(k), y.get(k))}


def _compare(expected, actual):
    """Mismatches between the intended scene and the reimported copy."""
    want, got = _node_records(expected), _node_records(actual)
    if want.keys() != got.keys():
        return (f"node ids differ: {sorted(want.keys() ^ got.keys())}",)
    issues = [f"{node_id}: {field} differs" for node_id, record in want.items()
              for field, value in record.items() if not _same(value, got[node_id][field])]
    for name in ("joints",):
        left = sorted((j.model_dump(mode="json") for j in expected.scene.joints), key=str)
        right = sorted((j.model_dump(mode="json") for j in actual.scene.joints), key=str)
        if not _same(left, right) or expected.joint_kinds != actual.joint_kinds:
            issues.append(f"{name} differ")
    if expected.missing_elements != actual.missing_elements:
        issues.append("converted element set differs")
    return tuple(issues)


def _holding(cs):
    """(what holds what, nodes whose steadiness cannot be proven, nodes proven not steady,
    neighbours by node).

    The first holds ("touches", a, b) for any contact, ("on", a, b) when a's flat
    underside lies on b, and ("is", a, "steady") when a is proven to rest steadily.
    """
    surfaces = meshes(cs)
    out, near = set(), {}
    for a, b in contacts(cs):
        out.add(("touches", a, b))
        near.setdefault(a, set()).add(b)
        near.setdefault(b, set()).add(a)
        out |= {("on", u, v) for u, v in ((a, b), (b, a))
                if contact_points(surfaces[u], [surfaces[v]])}
    unsure, tipping = set(), set()
    for node_id, others in near.items():
        steady = stands(surfaces[node_id], [surfaces[n] for n in sorted(others)])
        if steady:
            out.add(("is", node_id, "steady"))
        elif steady is None:
            unsure.add(node_id)
        else:
            tipping.add(node_id)
    return out, unsure, tipping, near


# facts that change geometry or motion; masses and friction do not affect these checks
BLOCKING_FACTS = ("geometry", "hinge_")


def _constraints(base, candidate, kitchen):
    checks = validate(candidate)
    problems = [c for c in checks if c.name != "missing_facts" and c.status != "pass"]
    status = ("fail" if any(c.status == "fail" for c in problems)
              else "unknown" if problems else "pass")
    out = [Constraint(name="valid_assembly", status=status,
                      detail="; ".join(f"{c.name}: {c.detail}" for c in problems) or "ok")]
    if kitchen:
        out += builders.kitchen_constraints(candidate)
    (before, _, tipped, near), (after, unsure, tipping, _) = _holding(base), _holding(candidate)
    lost = sorted(f"{a} {how} {b}" for how, a, b in before - after)
    changed = _changed_nodes(base, candidate)
    problems = [f"no longer true: {'; '.join(lost)}"] if lost else []
    # only things that rest, or that say nothing about what holds them, need this proof
    loose = {n.id for n in candidate.scene.nodes if "structural" not in n.roles
             and ("rests" in n.roles or not n.dependencies)}
    # "cannot tell" may have become "falls", whatever the object declares it rests on
    fallen = (tipping - tipped) - {n.id for n in candidate.scene.nodes if "structural" in n.roles}
    problems += [f"cannot prove {n} is still steady" for n in sorted((unsure & loose) | fallen)
                 if changed & {n, *near.get(n, ())}]
    out.append(Constraint(name="support_contacts", status="unknown" if problems else "pass",
                          detail="; ".join(problems) or "ok"))
    facts = sorted(f"{u.node}.{u.fact}" for u in candidate.unresolved)
    blocking = any(u.fact.rpartition(".")[2].startswith(BLOCKING_FACTS)
                   for u in candidate.unresolved)
    out.append(Constraint(name="missing_facts", status="unknown" if facts else "pass",
                          detail=("blocks acceptance: " if blocking else "") +
                          ("; ".join(facts) or "ok")))
    fixed = {n.id for n in base.scene.nodes if "structural" in n.roles}
    moved = fixed & _changed_nodes(base, candidate)
    out.append(Constraint(name="fixed_structure", status="fail" if moved else "pass",
                          detail=f"structural nodes changed: {sorted(moved)}" if moved else "ok"))
    out.append(Constraint(name="within_budget", status="unknown", detail="no cost model supplied"))
    return tuple(out)


def _plain(value):
    """numpy arrays and scalars as ordinary Python, so results compare to one bool."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value.tolist() if hasattr(value, "tolist") else value


def _new_value(name, spec, current, change):
    """Apply a design edit: numbers are deltas from the current value, choices are absolute."""
    if isinstance(current, str):
        if change not in spec.choices:
            raise ValueError(f"{name} must be one of {spec.choices}")
        return change
    value = round(current + float(change), 9)
    if spec.bounds and not spec.bounds[0] - 1e-9 <= value <= spec.bounds[1] + 1e-9:
        raise ValueError(f"{name} = {value} is outside {spec.bounds}")
    if spec.increment and abs(change / spec.increment - round(change / spec.increment)) > 1e-6:
        raise ValueError(f"{name} change is not a multiple of {spec.increment}")
    return value


def _translated(base, moves):
    """The scene an IFC edit should produce: listed nodes shifted by world vectors."""
    worlds = world_transforms(base)
    nodes = []
    for node in base.scene.nodes:
        local = from_transform(node.local)
        delta, params = moves.get(node.id, (None, None))
        if delta is not None:
            rotation = worlds[node.parent][:3, :3] if node.parent else np.eye(3)
            local[:3, 3] += rotation.T @ delta
            node = node.model_copy(update={"local": to_transform(local),
                                           "parameters": {**node.parameters, **params}})
        nodes.append(node)
    return base.model_copy(update={"scene": base.scene.model_copy(update={"nodes": tuple(nodes)})})


def _contents(base, node_id):
    """A support moves with everything parented to it or resting on it."""
    moved = subtree(base, node_id)
    while True:
        resting = {n.id for n in base.scene.nodes
                   if "rests" in n.roles and set(n.dependencies) & moved} - moved
        if not resting:
            return moved
        for extra in resting:
            moved |= subtree(base, extra)


def export_patch(source, edits, base_digest, out_dir, *, edit_semantics, overrides=None, rerun=None):
    """Write `edits` ({"node.parameter": number or choice}) to a copy of `source`.

    edit_semantics says what a number means: "delta_from_base" (design edits) or "absolute"
    (a Patch's values and reverse values). It has no default: read as the other one, a number
    can give a different scene that still passes every check.

    source: a kitchen parameter JSON or an IFC file. overrides: how the source was
    compiled; parameter overrides are written into a parametric copy. rerun: scene ->
    comparable result, run on the intended scene and on the reimported copy. A match
    shows the copy behaves as intended, not that the result is a good one.

    Status "accepted" needs a matching rerun and every constraint passing. Exempt: cost
    (no cost model) and missing facts that change no geometry, both listed in the report. "unverified" means nothing failed but
    something could not be checked. A "rejected" copy is renamed *.rejected.*.
    Patch values and reverse values are absolute. Reapply either with edit_semantics="absolute".
    """
    source, out_dir = Path(source), Path(out_dir)
    overrides = dict(overrides or {})
    if not edits:
        raise ValueError("no edits")
    base = compile_scene(source, overrides)
    if base.digest != base_digest:
        raise StaleBase("the source changed since this patch was designed")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{source.stem}.candidate{source.suffix}"
    rejected = out_dir / f"{source.stem}.rejected{source.suffix}"
    for path in (target, rejected):
        if path.resolve() == source.resolve() or path.exists() or path.is_symlink():
            raise FileExistsError(f"refusing to overwrite {path}")

    if edit_semantics not in ("delta_from_base", "absolute"):
        raise ValueError("unknown edit semantics")
    new, old, unapplied = {}, {}, []
    for name, change in edits.items():
        spec = base.parameter_specs.get(name)
        if spec is None:
            unapplied.append(f"{name}: change by {change!r} by hand; the source does not declare it")
            continue
        old[name] = base.parameter(name)
        if edit_semantics == "absolute" and not isinstance(old[name], str):
            change = float(change) - old[name]
        new[name] = _new_value(name, spec, old[name], change)

    if source.suffix.lower() == ".json":
        baked = {k: v for k, v in overrides.items() if k in builders.FIELD_OF}
        overrides = {k: v for k, v in overrides.items() if k not in baked}
        params = builders.with_overrides(
            builders.with_overrides(load_params(source), baked), new)
        with target.open("x") as out:
            out.write(params_document(params))
        intended = compile_scene(params, overrides)
    elif source.suffix.lower() == ".ifc":
        from .ifc import move_elements
        moves, roots = {}, {}
        jointed = {j.child for j in base.scene.joints}
        for name in list(new):
            node_id, _, key = name.rpartition(".")
            if key not in MOVABLE or node_id in jointed:
                unapplied.append(f"{name}: set to {new[name]!r} by hand; "
                                 "not a supported IFC translation")
                del new[name], old[name]
                continue
            delta = np.zeros(3)
            delta[MOVABLE[key]] = new[name] - old[name]
            for moved in _contents(base, node_id):
                previous = roots.get(moved, (np.zeros(3), {}))
                roots[moved] = (previous[0] + delta, previous[1])
            roots[node_id][1][key] = new[name]
        # children placed relative to a moving parent follow it; move only the others
        for node_id, (delta, params) in roots.items():
            parent = base.node(node_id).parent
            inherited = roots.get(parent, (np.zeros(3), {}))[0]
            if params or not np.allclose(delta, inherited, rtol=0, atol=TOLERANCE):
                moves[node_id] = (delta - inherited, params)
        move_elements(source, target,
                      {base.meta[k]["global_id"]: v for k, v in moves.items()})
        intended = _translated(base, moves)
    else:
        raise ValueError("patches need a kitchen parameter file or an IFC source")

    reimported = compile_scene(target, overrides)
    comparison = list(_compare(intended, reimported))
    comparison += [f"{name}: copy has {reimported.parameter(name)!r}, not {value!r}"
                   for name, value in new.items()
                   if not _same(reimported.parameter(name), value)]
    outcome = "not_run"
    if rerun is not None:
        try:
            first, second = _plain(rerun(intended)), _plain(rerun(reimported))
            if first != second:
                outcome = "mismatched"
            elif not (first is None or first is False
                      or isinstance(first, (list, tuple, dict, str)) and not first):
                outcome = "matched"  # an empty answer shows nothing
        except Exception:
            target.unlink()  # a copy with no verdict must not linger
            raise
    impacted = sorted(_changed_nodes(base, reimported))
    has_kitchen = ({"wall_cabinet", "shelf", "cup"} <= {n.id for n in base.scene.nodes}
                   and "width" in base.node("wall_cabinet").parameters)
    constraints = _constraints(base, reimported, has_kitchen)
    unchecked = [c for c in constraints
                 if c.status == "unknown" and c.name != "within_budget"
                 and (c.name != "missing_facts" or c.detail.startswith("blocks"))]
    if comparison or unapplied or outcome == "mismatched" or any(
            c.status == "fail" for c in constraints):
        status = "rejected"
        target.replace(rejected)
    else:
        status = "accepted" if outcome == "matched" and not unchecked else "unverified"
    patch = Patch(schema="human-sim.patch.v1", base_digest=base_digest, edits=new,
                  impacted_ids=tuple(impacted), constraints=tuple(c.name for c in constraints),
                  paired_outcomes=(), evidence=(f"candidate:{intended.digest}",),
                  reverse_edits=old, reimport_digest=reimported.digest, candidate_digest=intended.digest,
                  unapplied=tuple(unapplied), constraint_statuses={c.name: c.status for c in constraints})
    return PatchReport(
        patch=patch, constraints=constraints, unapplied=tuple(unapplied),
        old_bounds=bounds(base, impacted), new_bounds=bounds(reimported, impacted),
        comparison=tuple(comparison), rerun=outcome, candidate_digest=intended.digest,
        status=status)
