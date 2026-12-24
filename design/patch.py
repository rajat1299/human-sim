"""Turn an evaluated candidate into a shared contracts.Patch plus its review detail.

Nothing is applied here. world/ applies a patch to a scene copy, refuses a stale
base_digest and fills in the reimport digest. Patch.edits holds absolute new values
and reverse_edits the originals.
"""

from hashlib import sha256

from contracts.records import Patch


def export_patch(result, candidate_id, space):
    """result is the return value of optimize(). Returns {"patch": Patch | None, "review": dict}."""
    candidate = next((c for c in result["candidates"] if c["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError(f"unknown candidate {candidate_id}")
    if not candidate["edits"]:
        raise ValueError("the baseline has nothing to patch")
    new, old, locations, impacted, unresolved, instructions, unknown = {}, {}, [], set(), [], [], []
    for name, value in candidate["edits"]:
        variable = space.by_name.get(name)
        element = variable.element if variable else None
        locations.append({"variable": name, "element": element})
        change = f"set to {value}" if isinstance(value, str) else f"change by {value:+g} m"
        instructions.append(f"{element or 'unidentified element'}: {change} ({name})")
        if variable is None or variable.original is None:
            unknown.append(name)
        else:
            old[name] = variable.original
            new[name] = value if isinstance(value, str) else round(variable.original + value, 9)
        if variable:
            impacted.update((variable.element, *variable.impacted))
        if not (variable and variable.impacted):
            unresolved.append(name)

    comparison = candidate["comparison"]
    withheld = []
    if unknown:  # never write a delta where an absolute value is expected
        withheld.append(f"original value unknown for {unknown}")
    if sha256(space.model_dump_json().encode()).hexdigest() != result["space"]:
        withheld.append("the design space differs from the one that was searched")
    if not candidate["within_space"]:
        withheld.append("edit is outside the declared bounds, increments or variables")
    if space.base_revision != comparison["baseline_revision"]:
        withheld.append("original values were not read from the scene revision that was evaluated")
    patch = None
    if not withheld:
        patch = Patch(
            schema="human-sim.patch.v1",
            base_digest=comparison["baseline_revision"],
            edits=new,
            impacted_ids=tuple(sorted(impacted)),
            constraints=tuple(sorted(candidate["constraints"])),
            constraint_statuses=candidate["constraints"],
            paired_outcomes=candidate["paired_outcomes"],
            evidence=tuple(candidate["evidence"]),
            reverse_edits=old,
            reimport_digest=None,
        )
    simulated = result.get("simulated")
    out = {
        "patch": patch,
        "review": {
            "design": candidate_id,
            "status": "unapplied",
            "recommended": result["recommended"] == candidate_id,
            "deltas": candidate["edits"],
            "instructions": instructions,  # for edits world/ cannot write to a copy
            "locations": locations,
            "unresolved_impacts": unresolved,
            "patch_withheld": "; ".join(withheld) or None,
            "within_space": candidate["within_space"],
            "constraints": candidate["constraints"],
            "comparison": comparison,
            "confirmations": candidate["confirmations"],
        },
    }
    if simulated:  # never `recommended`; the simulated answer goes with its label
        out["review"]["simulated"] = {
            "label": simulated["label"], "recommended": simulated["recommended"] == candidate_id,
            "assumptions": simulated["assumptions"], "not_assessed": simulated["not_assessed"],
            "reasons": simulated["reasons"]}
    return out
