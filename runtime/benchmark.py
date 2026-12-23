"""Measure the local diagnostic path. Each cold run uses a fresh SQLite store."""
import json
import platform
import random
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

from .execution import evaluate, revision
from .store import Store, digest
from .worker import pool


def benchmark(fixture, sizes=(1, 32, 1000), repeats=5):
    template = json.loads(Path(fixture).read_bytes())
    version = revision()
    report = {"complete": False, "scope": "synthetic planar diagnostic only", "seed": 230126,
              "hardware": platform.platform(), "versions": version, "measurements": []}
    with pool() as executor, tempfile.TemporaryDirectory() as root:
        for n in sizes:
            rng = random.Random(report["seed"])
            inputs = [{**template, "body": {**template["body"], "id": f"synthetic-{i}",
                       "upper_arm": rng.uniform(280, 360), "forearm": rng.uniform(290, 370)}}
                      for i in range(n)]
            samples = {"cold": [], "warm": []}
            reference = None
            for repeat in range(repeats):
                store = Store(root, f"{n}-{repeat}")
                for phase, times in samples.items():
                    start = time.perf_counter()
                    run = store.submit(inputs, version)
                    claim = store.claim(run, ttl=600)
                    value = store.lookup(run)
                    hit = value is not None
                    if not hit:
                        value = list(executor.map(evaluate, inputs, chunksize=16))
                    if not store.finish(*claim, value, cached=hit):
                        raise RuntimeError("lease expired")
                    stored = store.read(store.get(run)["result"])
                    times.append(time.perf_counter() - start)
                    key = digest(stored)
                    if reference is None:
                        reference = key
                    if key != reference or hit != (phase == "warm") or len(stored) != n:
                        raise RuntimeError("cache or replay mismatch")
                    rows = [r for result in stored for r in result["outcomes"]]
                    if len(rows) != n * len(template["variants"]) or any(r["status"] == "error" for r in rows):
                        raise RuntimeError("incomplete benchmark")
            for phase, times in samples.items():
                median = statistics.median(times)
                report["measurements"].append({
                    "identities": n, "cache": phase, "runs_s": times, "median_s": median,
                    "range_s": [min(times), max(times)], "cache_hit_rate": int(phase == "warm"),
                    "identities_per_s": n / median, "result": reference,
                    "outcomes": len(rows), "errors": 0,
                    "unknown_rate": sum(r["status"] == "unknown" for r in rows) / len(rows)})
    scale = 1 if sys.platform == "darwin" else 1024
    report["parent_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
    report["child_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale
    return report
