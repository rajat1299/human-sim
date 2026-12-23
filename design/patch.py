"""Turn an evaluated candidate into a reviewable, reversible edit set.

Nothing is applied here. world/ applies a patch to a scene copy, refuses a stale
base_digest and fills in the reimport digest.
"""


def export_patch(result, candidate_id, space):
    """result is the return value of optimize()."""
    candidate = next((c for c in result["candidates"] if c["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError(f"unknown candidate {candidate_id}")
    if not candidate["edits"]:
        raise ValueError("the baseline has nothing to patch")
    edits, reverse, locations, impacted, unresolved, instructions = [], [], [], set(), [], []
    for name, value in candidate["edits"]:
        variable = space.by_name.get(name)
        edits.append((name, value))
        reverse.append((name, variable.original if isinstance(value, str) else -value))
        element = variable.element if variable else None
        locations.append({"variable": name, "element": element})
        change = f"set to {value}" if isinstance(value, str) else f"change by {value:+g} m"
        instructions.append(f"{element or 'unidentified element'}: {change} ({name})")
        if variable and variable.impacted:
            impacted.update((variable.element, *variable.impacted))
        else:
            unresolved.append(name)
    comparison = candidate["comparison"]
    return {
        "base_digest": comparison["baseline_revision"],
        "design": candidate_id,
        "edits": edits,
        "reverse_edits": reverse,
        "locations": locations,
        "instructions": instructions,  # for edits world/ cannot write to a copy
        "impacted_ids": sorted(impacted),
        "unresolved_impacts": unresolved,
        "constraints": candidate["constraints"],
        "paired_outcomes": comparison,
        "confirmations": candidate["confirmations"],
        "evidence": candidate["evidence"],
        "recommended": result["recommended"] == candidate_id,
        "status": "unapplied",
        "reimport_digest": None,
    }
