import argparse
import json
import os
from pathlib import Path

from runtime.execution import compare, optimize, replay, save, scenario, validate, verify
from runtime.store import Store
from runtime.worker import run_local


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hs")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "run", "verify", "replay", "optimize", "compare",
                 "studio", "export", "benchmark", "scenario"):
        cmd = commands.add_parser(name)
        if name == "benchmark":
            cmd.add_argument("--suite", choices=["complete"], default="complete")
            cmd.add_argument("--fixture", default="docs/human-sim/kitchen.json")
        else:
            cmd.add_argument("source")
        if name in ("run", "optimize", "scenario"):
            cmd.add_argument("--output", required=True)
        if name == "compare":
            cmd.add_argument("candidate")
            cmd.add_argument("--paired", action="store_true")
        if name == "verify":
            cmd.add_argument("--independent", action="store_true")
        if name == "export":
            cmd.add_argument("--review-only", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        value = execute(args)
    except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(value, indent=2, allow_nan=False))


def execute(args):
    if args.cmd == "benchmark":
        from runtime.benchmark import benchmark
        return benchmark(args.fixture)
    source = args.source
    if args.cmd in ("validate", "run"):
        raw = json.loads(Path(source).read_bytes())
        model = validate(raw)
        if args.cmd == "validate":
            return {"valid": True, "schema": model.schema_id,
                    "unresolved": list(getattr(model, "requires_registry", []))}
        result, job = run_local(Store(os.environ.get("HS_HOME", ".hs")), raw)
        return {"digest": save(args.output, result), "cached": bool(job["cached"]),
                "scope": result["scope"], "outcomes": len(result["outcomes"]),
                "unresolved": result.get("unresolved", [])}
    if args.cmd == "scenario":
        result = scenario(source)
        return {"digest": save(args.output, result), "status": result["outcomes"][0]["status"]}
    if args.cmd == "verify":
        return verify(source)
    data = replay(source)
    if args.cmd == "replay":
        return data
    if args.cmd == "compare":
        return compare(data, replay(args.candidate))
    if args.cmd == "optimize":
        result = optimize(data)
        return {"digest": save(args.output, result), **result["optimization"]}
    if args.cmd == "export":
        return {"review_only": True, "base": data["source"], "status": "unknown",
                "proposed_designs": data["input"].get("designs", []),
                "reason": "scene registry and reimport unavailable"}
    raise ValueError("Studio is unavailable in this build. Use hs replay for recorded evidence.")


if __name__ == "__main__":
    main()
