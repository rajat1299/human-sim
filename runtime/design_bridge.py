"""Optional study analysis for the CLI. A recorded run supplies declared designs only."""

from importlib.util import find_spec

from .execution import compare, validate, verify_run


def available(module):
    return all(find_spec(".".join(module.split(".")[:i])) is not None
               for i in range(1, len(module.split(".")) + 1))


def compare_runs(before, after):
    if not available("studies.analysis"):
        verify_run(before)
        verify_run(after)
        return compare(before, after)

    from studies.analysis import compare as paired_compare, ledgers_from_run

    left = ledgers_from_run(before)
    right = left if before is after else ledgers_from_run(after)
    report = compare(before, after)
    baseline = left[report["baseline"]]
    for name, ledger in right.items():
        analysis = paired_compare(baseline, ledger)
        # Keep the runtime's exact replay bounds distinct from solver uncertainty.
        report["comparisons"][name]["analysis"] = analysis
    return report


def declared_designs(run, *, export=False):
    """Rebuild the analysis from verified rows, never from a saved recommendation."""
    if (run["scope"] != "full_task" or run.get("cohort") != "search"
            or not run["input"]["population"]["pair_across_designs"]
            or not all(available(m) for m in ("design", "studies.analysis", "world", "studies.scenarios.load"))):
        verify_run(run)
        return {}

    from design import DesignSpace, Variable, export_patch, increments, optimize
    from studies.analysis import ledgers_from_run
    from studies.scenarios.load import resolve

    ledgers = ledgers_from_run(run)
    spec = validate(run["input"])
    scene = resolve(spec).scene
    if scene is None:
        return {}
    names = set(spec.search.variables) | {name for d in spec.designs for name, _ in d.edits_m}
    variables = []
    for name in sorted(names & scene.parameter_specs.keys()):
        parameter = scene.parameter_specs[name]
        original = scene.parameter(name)
        choices = parameter.choices
        if parameter.bounds and parameter.increment:
            low, high = parameter.bounds
            choices = increments(low - original, high - original, parameter.increment)
        element = name.rsplit(".", 1)[0]
        impacted = tuple(n.id for n in scene.scene.nodes if element in n.dependencies)
        variables.append(Variable(name=name, element=element, original=original,
                                  values=choices, impacted=impacted))
    space = DesignSpace(variables=tuple(variables), base_revision=scene.digest)
    by_edit = {space.edits(dict(d.edits_m)): ledgers[d.id] for d in spec.designs}
    if () not in by_edit or by_edit[()].revision != space.base_revision:
        return {}

    def recorded(design, edits, study):
        return by_edit[edits].model_copy(update={"design": design})

    result = optimize(spec, space, by_edit[()].study, recorded, max_candidates=0)
    if not export:
        return {"analysis": {k: result[k] for k in ("decision", "recommended", "reasons", "cohort", "front")}}
    previews = []
    for candidate in result["candidates"]:
        if not candidate["edits"]:
            continue
        preview = export_patch(result, candidate["id"], space)
        if preview["patch"] is not None:
            preview["patch"] = preview["patch"].model_dump(mode="json")
        previews.append(preview)
    return {"previews": previews}
