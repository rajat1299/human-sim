"""Copy-only design patches: write supported edits to a copy, reimport it and compare.

The source is never modified. A patch is accepted only when the reimported copy
matches the intended scene and no checked constraint fails.
"""
from pathlib import Path

import numpy as np

from contracts import Patch

from . import kitchen as builders
from .compile import compile_scene, load_params, params_document
from .frames import from_transform, to_transform
from .records import Constraint, PatchReport
from .scene import bounds, meshes, subtree, validate, world_transforms

MOVABLE = {"top_y": 1, "rest_x": 0, "rest_z": 2}  # IFC edits that are pure translations
TOLERANCE = 1e-5


class StaleBase(ValueError):
    pass


def _changed_nodes(a, b):
    """Node ids whose geometry, targets or parameters differ."""
    am, bm = meshes(a), meshes(b)
    out = set()
    for node_id in {n.id for n in a.scene.nodes} | {n.id for n in b.scene.nodes}:
        x, y = am.get(node_id), bm.get(node_id)
        same = (x is None) == (y is None) and (
            x is None or x[0].shape == y[0].shape and np.allclose(x[0], y[0], atol=TOLERANCE))
        try:
            same = same and a.node(node_id).parameters == b.node(node_id).parameters
        except KeyError:
            same = False
        if not same:
            out.add(node_id)
    return out


def _compare(expected, actual):
    """Mismatches between the intended scene and the reimported copy."""
    issues = []
    want = {n.id: n for n in expected.scene.nodes}
    got = {n.id: n for n in actual.scene.nodes}
    if want.keys() != got.keys():
        return (f"node ids differ: {sorted(want.keys() ^ got.keys())}",)
    wm, gm = meshes(expected), meshes(actual)
    wt, gt = world_transforms(expected), world_transforms(actual)
    for node_id, node in want.items():
        other = got[node_id]
        for field in ("parent", "roles", "dependencies", "parameters"):
            if getattr(node, field) != getattr(other, field):
                issues.append(f"{node_id}: {field} differs")
        if not np.allclose(wt[node_id], gt[node_id], atol=TOLERANCE):
            issues.append(f"{node_id}: placement differs")
        x, y = wm.get(node_id), gm.get(node_id)
        if (x is None) != (y is None) or x is not None and (
                x[0].shape != y[0].shape or not np.allclose(x[0], y[0], atol=TOLERANCE)):
            issues.append(f"{node_id}: geometry differs")
    if {j.id: j for j in expected.scene.joints} != {j.id: j for j in actual.scene.joints}:
        issues.append("joints differ")
    if expected.sites.keys() != actual.sites.keys():
        issues.append("targets differ")
    if expected.missing_elements != actual.missing_elements:
        issues.append("converted element set differs")
    return tuple(issues)


def _constraints(base, candidate, kitchen):
    checks = validate(candidate)
    problems = [c for c in checks if c.name != "missing_facts" and c.status != "pass"]
    status = ("fail" if any(c.status == "fail" for c in problems)
              else "unknown" if problems else "pass")
    out = [Constraint(name="valid_assembly", status=status,
                      detail="; ".join(f"{c.name}: {c.detail}" for c in problems) or "ok")]
    if kitchen:
        out += builders.kitchen_constraints(candidate)
    fixed = {n.id for n in base.scene.nodes if "structural" in n.roles}
    moved = fixed & _changed_nodes(base, candidate)
    out.append(Constraint(name="fixed_structure", status="fail" if moved else "pass",
                          detail=f"structural nodes changed: {sorted(moved)}" if moved else "ok"))
    out.append(Constraint(name="within_budget", status="unknown", detail="no cost model supplied"))
    return tuple(out)


def _new_value(name, spec, current, change):
    """Apply a design edit: numbers are deltas from base, choices are absolute."""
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


def export_patch(source, edits, base_digest, out_dir, *, overrides=None, rerun=None):
    """Write `edits` ({"node.parameter": delta or choice}) to a copy of `source`.

    source: a kitchen parameter JSON or an IFC file. overrides: how the source was
    compiled. rerun: optional scene -> comparable result, run on intent and on copy.
    """
    source, out_dir = Path(source), Path(out_dir)
    overrides = dict(overrides or {})
    base = compile_scene(source, overrides)
    if base.digest != base_digest:
        raise StaleBase("the source changed since this patch was designed")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{source.stem}.candidate{source.suffix}"
    if target.resolve() == source.resolve() or target.exists():
        raise FileExistsError(f"refusing to overwrite {target}")

    new, old, unapplied = {}, {}, []
    for name, change in edits.items():
        spec = base.parameter_specs.get(name)
        if spec is None:
            unapplied.append(f"{name}: change by {change!r} by hand; the source does not declare it")
            continue
        old[name] = base.parameter(name)
        new[name] = _new_value(name, spec, old[name], change)

    if source.suffix.lower() == ".json":
        params = builders.with_overrides(load_params(source), new)
        target.write_text(params_document(params))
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
            if params or not np.allclose(delta, inherited):
                moves[node_id] = (delta - inherited, params)
        move_elements(source, target,
                      {base.meta[k]["global_id"]: v for k, v in moves.items()})
        intended = _translated(base, moves)
    else:
        raise ValueError("patches need a kitchen parameter file or an IFC source")

    reimported = compile_scene(target, overrides)
    comparison = _compare(intended, reimported)
    outcome = "not_run"
    if rerun is not None:
        outcome = "matched" if rerun(intended) == rerun(reimported) else "mismatched"
    impacted = sorted(_changed_nodes(base, reimported))
    has_kitchen = {"wall_cabinet", "shelf", "cup"} <= {n.id for n in base.scene.nodes}
    constraints = _constraints(base, reimported, has_kitchen and "width" in
                               base.node("wall_cabinet").parameters)
    accepted = not (comparison or unapplied or outcome == "mismatched"
                    or any(c.status == "fail" for c in constraints))
    patch = Patch(schema="human-sim.patch.v1", base_digest=base_digest, edits=new,
                  impacted_ids=tuple(impacted), constraints=tuple(c.name for c in constraints),
                  paired_outcomes=(), evidence=(f"candidate:{intended.digest}",),
                  reverse_edits=old, reimport_digest=reimported.digest)
    return PatchReport(
        patch=patch, constraints=constraints, unapplied=tuple(unapplied),
        old_bounds=bounds(base, impacted), new_bounds=bounds(reimported, impacted),
        comparison=comparison, rerun=outcome, candidate_digest=intended.digest,
        status="accepted" if accepted else "rejected")
