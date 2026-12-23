"""FIXTURES ONLY. Made-up outcomes for testing analysis code, not simulation results."""

from studies.analysis import Ledger, Result, Study, Trial, TrialKey


def study(n, seed=230126, prefix="p", groups=None, draws=1, policies=("standing",), weights=None,
          scenario="kitchen-retrieve-fill-serve"):
    return Study(scenario=scenario, solver="fixture", seed=seed, trials=tuple(
        Trial(key=TrialKey(participant=f"{prefix}{i}", task="t", policy=policies[i % len(policies)], draw=d),
              weight=weights[i] if weights else 1.0, cluster=f"{prefix}{i}",
              groups=(("arm", groups[i]),) if groups else ())
        for i in range(n) for d in range(draws)))


def ledger(s, statuses, design="base", revision=None, variant="", **metrics):
    """statuses follow s.trials; None drops the job. Evidence differs per design."""
    results = tuple(
        Result(key=t.key, status=status,
               evidence=(f"{design}:{t.key.participant}:{t.key.task}:{t.key.policy}:{t.key.draw}{variant}"
                        if status != "error" else None),
               **{name: values[i] for name, values in metrics.items()})
        for i, (t, status) in enumerate(zip(s.trials, statuses)) if status is not None)
    moved = "-geometry" if variant == "geometry" else ""  # that perturbation changes the scene
    return Ledger(study=s, design=design, revision=revision or f"rev-{design}{moved}", nuisance=variant or None,
                  results=results)
