"""python -m reports {serve,html,csv,json,schema} [run directory or bundle.json]

Without a source, the engine computes the supplied constructed kitchen, labeled as such.
`serve --service URL` can submit edited experiments to a running api, with HS_TOKEN set.
"""

import argparse
import json
import math
import os
import sys
from pathlib import Path

from .bundle import Bundle
from .export import checks_csv, report_html
from .runs import diagnostic, load
from .schema import studio_schema
from .serve import server


def _finite(text):
    value = float(text)
    mantissa = text.lower().split("e")[0]
    if not math.isfinite(value) or (value == 0 and mantissa.strip("-0.")):  # null or zero on the page
        raise ValueError(f"{text} is not a number the page can show")
    return value


def _exact(text):
    if abs(int(text)) >= 2 ** 53:  # the page would round it
        raise ValueError(f"{text} is too large to show exactly")
    return int(text)


def _once(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):  # the last would silently win
        raise ValueError("a name appears twice in one object")
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m reports", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("serve", "html", "csv", "json", "schema"))
    parser.add_argument("source", nargs="?", type=Path, help="`hs run` output directory or bundle file")
    parser.add_argument("--service", help="base URL of the running api")
    parser.add_argument("-o", "--output", type=Path, help="write here instead of stdout")
    parser.add_argument("--design", type=Path, help="JSON of a design.optimize result to show beside the run")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.design and args.command not in ("serve", "html", "json"):
        parser.error(f"--design has no effect on {args.command}; use serve, html or json")

    if args.command == "schema":
        text = json.dumps(studio_schema(), indent=2) + "\n"
    else:
        try:
            if args.source is None:
                bundle = diagnostic()
            elif args.source.is_dir():
                bundle = load(args.source)
            else:  # a file carries its own claims, and nothing here can re-check them
                bundle = Bundle.model_validate_json(args.source.read_bytes())
                bundle = bundle.model_copy(update={"run": bundle.run.model_copy(update={"verified": False})})
        except (OSError, RecursionError, KeyError, TypeError, AttributeError, ValueError) as error:
            parser.error(f"cannot show {args.source or 'the diagnostic'}: {error!r}"[:600])
        if args.design:  # validated like any file; shown as that file's claim
            if bundle.search:
                print("--design replaces the search record already in the bundle", file=sys.stderr)
            try:
                record = json.loads(args.design.read_bytes(), parse_float=_finite,
                                    parse_constant=_finite, parse_int=_exact, object_pairs_hook=_once)
                if not (isinstance(record, dict) and {"decision", "candidates"} <= record.keys()):
                    raise ValueError("it has no decision and candidates")
                bundle = Bundle.model_validate_json(json.dumps(
                    {**bundle.model_dump(mode="json", by_alias=True), "search": record}))
            except (OSError, RecursionError, KeyError, TypeError, AttributeError, ValueError) as error:
                parser.error(f"--design is not a usable design.optimize result: {error!r}"[:600])
        if args.command == "serve":
            token = os.environ.get("HS_TOKEN")
            if args.service and not token:
                parser.error("--service needs HS_TOKEN")
            httpd = server(bundle, args.port, (args.service, token) if args.service else None)
            print(f"studio at http://127.0.0.1:{httpd.server_port}/", file=sys.stderr, flush=True)
            httpd.serve_forever()
        text = {"html": report_html, "csv": checks_csv,
                "json": lambda b: b.model_dump_json(by_alias=True, indent=2) + "\n"}[args.command](bundle)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
