import argparse
import json
import os
import sys
from pathlib import Path

from runtime.design_bridge import available, compare_runs, declared_designs
from runtime.execution import optimize, replay, save, scenario, validate, verify
from runtime.store import Store
from runtime.worker import run_local


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hs")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "run", "verify", "replay", "optimize", "compare",
                 "studio", "export", "benchmark", "scenario", "trial", "recommend"):
        cmd = commands.add_parser(name)
        if name == "benchmark":
            cmd.add_argument("--suite", choices=["complete"], default="complete")
            cmd.add_argument("--fixture", default="docs/human-sim/kitchen.json")
        else:
            cmd.add_argument("source")
        if name in ("run", "optimize", "scenario"):
            cmd.add_argument("--output", required=True)
        if name == "trial":
            either = cmd.add_mutually_exclusive_group(required=True)
            either.add_argument("--output", help="write the outcome record here")
            either.add_argument("--check", type=Path, help="re-verify an outcome without planning")
            cmd.add_argument("--design", default="base")
            cmd.add_argument("--policy", default="standing")
            cmd.add_argument("--stance", action="append", choices=["step", "fixed"])
            cmd.add_argument("--body", help="gnm:SEED:INDEX; needs HS_GNM_WEIGHTS")
            cmd.add_argument("--profile", help="female:AGE or male:AGE, for published values")
            cmd.add_argument("--assume", action="append", metavar="NAME=VALUE",
                             help="an assumed mass_kg or friction, e.g. cup.mass_kg=0.3")
            cmd.add_argument("--grip-force", type=float, help="an assumed grip force, newtons")
        if name == "recommend":
            either = cmd.add_mutually_exclusive_group(required=True)
            either.add_argument("--output", help="save every record and result.json here")
            either.add_argument("--check", type=Path, help="re-verify a saved study without planning")
            cmd.add_argument("--profile", help="female:AGE or male:AGE, for published values")
            cmd.add_argument("--assume", action="append", metavar="NAME=VALUE",
                             help="an assumed mass_kg or friction, e.g. cup.mass_kg=0.3")
            cmd.add_argument("--jobs", type=int, default=1, help="trials to run at once")
        if name == "compare":
            cmd.add_argument("candidate")
            cmd.add_argument("--paired", action="store_true")
        if name == "verify":
            cmd.add_argument("--independent", action="store_true")
        if name == "studio":
            cmd.add_argument("--port", type=int, default=8765, choices=range(65536), metavar="PORT")
        if name == "export":
            cmd.add_argument("--html", type=Path)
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
    if args.cmd == "trial":
        from runtime.trial import recheck, run_trial, write
        if args.check:
            if args.stance or args.body or args.profile or args.assume \
                    or args.grip_force is not None \
                    or (args.design, args.policy) != ("base", "standing"):
                raise ValueError("--check reads every setting from the outcome")
            return recheck(source, json.loads(args.check.read_bytes()))
        if Path(args.output).exists():  # found out before the minutes of planning, not after
            raise ValueError(f"{args.output} exists")
        facts = _assumed(args.assume)
        outcome = run_trial(source, design=args.design, policy=args.policy,
                            stances=tuple(args.stance or ["step"]), facts=facts or None,
                            grip_force_n=args.grip_force, body=args.body, profile=args.profile)
        write(outcome, args.output)
        return {"status": outcome["status"], "reasons": outcome["reasons"],
                "attempts": {a["strategy"]: a["status"] for a in outcome["attempts"]},
                "output": args.output}
    if args.cmd == "recommend":
        from runtime.simulated import NOT_REVERIFIED, check, recommend
        if args.jobs < 1:
            raise ValueError("--jobs is at least 1")
        if args.check:
            if args.profile or args.assume:
                raise ValueError("--check reads every setting from result.json")
            result = check(source, args.check, processes=args.jobs)
        else:
            result = recommend(source, args.output, profile=args.profile,
                               facts=_assumed(args.assume) or None, processes=args.jobs)
        verdict = result["optimize"]["simulated"]
        return {"label": result["label"], "recommended": verdict["recommended"],
                "reasons": verdict["reasons"], "assumptions": verdict["assumptions"],
                "not_assessed": verdict["not_assessed"], "shown": result["shown"],
                **({"not_reverified": list(NOT_REVERIFIED)} if args.check else {})}
    if args.cmd == "verify":
        return verify(source)
    if args.cmd == "studio" or (args.cmd == "export" and args.html):
        if not available("reports.runs"):
            raise ValueError("Studio is unavailable in this build. Use hs replay for recorded evidence.")
        from reports.runs import load
        bundle = load(source)
        if args.cmd == "studio":
            from reports.serve import server
            with server(bundle, port=args.port) as httpd:
                print(f"Studio at http://127.0.0.1:{httpd.server_port}/", file=sys.stderr, flush=True)
                try:
                    httpd.serve_forever()
                except KeyboardInterrupt:
                    pass
            return {"status": "stopped"}
        from reports.export import report_html
        html = report_html(bundle)
        args.html.parent.mkdir(parents=True, exist_ok=True)
        with args.html.open("x", encoding="utf-8") as output:
            output.write(html)
        return {"review_only": True, "html": str(args.html), "verified": bundle.run.verified}
    data = replay(source)
    if args.cmd == "replay":
        return data
    if args.cmd == "compare":
        return compare_runs(data, data if source == args.candidate else replay(args.candidate))
    if args.cmd == "optimize":
        analysis = declared_designs(data)
        result = optimize(data)
        return {"digest": save(args.output, result), **result["optimization"], **analysis}
    if args.cmd == "export":
        return {"review_only": True, "base": data["source"], "status": "unknown",
                "proposed_designs": data["input"].get("designs", []),
                "reason": "full-task validation and reimport unavailable",
                **declared_designs(data, export=True)}
    raise ValueError(f"unknown command {args.cmd}")


def _assumed(items):
    facts = {}
    for item in items or []:
        name, _, value = item.partition("=")
        facts[name] = float(value)
    return facts


if __name__ == "__main__":
    main()
