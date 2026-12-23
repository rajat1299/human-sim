"""Save a synthetic GNM cohort and evaluate a fixed-shoulder distance bound."""
import argparse
import json
from pathlib import Path

import numpy as np

from engine.humans import BodyModel, Cohort
from engine.population import paired_probe


def run(weights, output, count=1000, seed=230126):
    model = BodyModel.load(weights)
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=False)
    path = directory / "cohort.npz"
    model.sample(count, seed).save(path)
    cohort = Cohort.read(path)
    targets = [[0.16, 1.75, -0.44], [0.16, 1.60, -0.44], [0.16, 1.75, -0.34]]
    margins = paired_probe(model.bind(cohort.coefficients), targets)
    np.save(directory / "margins_m.npy", margins, allow_pickle=False)
    inside = margins >= 0
    report = {
        "scope": "synthetic fixed-shoulder two-link distance bounds only",
        "seed": cohort.seed, "count": count, "revision": cohort.revision, "digest": cohort.digest,
        "targets_m": targets, "inside_bounds": inside.sum(axis=0).tolist(),
        "paired_gains": ((~inside[:, :1]) & inside).sum(axis=0).tolist(),
        "paired_losses": (inside[:, :1] & ~inside).sum(axis=0).tolist(),
    }
    (directory / "probe.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights")
    parser.add_argument("output")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=230126)
    print(json.dumps(run(**vars(parser.parse_args()))))
