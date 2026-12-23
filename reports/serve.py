"""Local web server for the studio.

It serves one validated run and checks experiment drafts with the same rules the api
applies. It runs no simulation itself. With a service configured it submits a draft to
the api, waits, and shows what was stored; the project token never reaches the browser.
"""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from pydantic import ValidationError

from api.client import Client
from contracts import Experiment

from .bundle import Bundle
from .export import checks_csv, report_html
from .runs import from_service

LIMIT = 1_000_000  # bytes accepted for an experiment draft


def validate_experiment(text: bytes) -> list[str]:
    try:
        Experiment.model_validate_json(text)
    except ValidationError as error:
        return [f"{'.'.join(map(str, e['loc'])) or 'experiment'}: {e['msg']}"
                for e in error.errors()]
    except ValueError as error:  # graphlib.CycleError from the action graph
        return [str(error)]
    return []


def _keep(pages: dict, bundle: Bundle, shown: dict) -> None:
    # Each run keeps its own address, so one tab's run never replaces another's.
    pages[f"/runs/{bundle.run.id}"] = pages[f"/report/{bundle.run.id}.html"] = shown["/"]


def _pages(bundle: Bundle) -> dict:
    return {
        "/": ("text/html; charset=utf-8", report_html(bundle).encode()),
        "/bundle.json": ("application/json", bundle.model_dump_json(by_alias=True).encode()),
        "/checks.csv": ("text/csv; charset=utf-8", checks_csv(bundle).encode()),
    }


def server(bundle: Bundle, port: int = 8765, service: tuple[str, str] | None = None) -> ThreadingHTTPServer:
    pages = _pages(bundle)
    _keep(pages, bundle, pages)

    class Handler(BaseHTTPRequestHandler):
        def send(self, code, kind, body):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            # Refuse requests addressed to another name (DNS rebinding).
            host = self.headers.get("Host", "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):
            if not self.local():
                return self.send(403, "text/plain", b"local requests only")
            if self.path == "/capabilities":
                return self.send(200, "application/json", json.dumps({"run": bool(service)}).encode())
            page = pages.get(self.path.split("?")[0])
            return self.send(200, *page) if page else self.send(404, "text/plain", b"not found")

        def do_POST(self):
            if not self.local():
                return self.send(403, "text/plain", b"local requests only")
            if self.path not in ("/validate", "/run"):
                return self.send(404, "text/plain", b"not found")
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, "text/plain", b"send application/json")
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self.send(411, "text/plain", b"length required")
            if not 0 <= size <= LIMIT:
                return self.send(413, "text/plain", b"draft too large")
            draft = self.rfile.read(size)
            errors, run = validate_experiment(draft), None
            if self.path == "/run" and not errors:
                errors, run = self.run(draft)
            body = json.dumps({"valid": not errors, "errors": errors, "run": run}).encode()
            return self.send(200, "application/json", body)

        def run(self, draft):
            if not service:
                return ["no service is configured"], None
            url, token = service
            try:
                with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"},
                                  timeout=30) as http:
                    made = from_service(Client(http), json.loads(draft))
                # Records loaded at start stay on every page, unresolved ones included.
                made = made.model_copy(update={"search": bundle.search, "linked": tuple(
                    e.model_copy(update={"carried": True}) for e in bundle.linked)})
                _keep(pages, made, _pages(made))
            except (httpx.HTTPError, RuntimeError, ValueError) as error:
                return [f"service: {error}"], None
            except Exception as error:  # answer the browser instead of dropping the connection
                logging.exception("run failed")
                return [f"service: unexpected {type(error).__name__}; see the server log"], None
            return [], made.run.id

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
