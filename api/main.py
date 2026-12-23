"""Launch with uvicorn --factory api.main:create_app and HS_PROJECT_TOKENS JSON."""
import asyncio
import json
import os
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request

from runtime.execution import compare, optimize, revision
from runtime.store import Store
from runtime.worker import pool, serve, validate_upload


def create_app(root=None, tokens=None):
    tokens = tokens if tokens is not None else json.loads(os.environ.get("HS_PROJECT_TOKENS", "{}"))
    if not tokens or any(not k or not v for k, v in tokens.items()):
        raise ValueError("configure HS_PROJECT_TOKENS as a token-to-project mapping")
    stores = {p: Store(root or os.getenv("HS_HOME", ".hs"), p) for p in set(tokens.values())}
    version = revision()

    @asynccontextmanager
    async def lifespan(app):
        stop = Event()
        # validation has its own worker, so long or cancelled runs cannot queue uploads
        with pool() as executor, pool(1) as checker:
            app.state.executor, app.state.checker = executor, checker
            thread = Thread(target=serve, args=(stores.values(), executor, stop), daemon=True)
            thread.start()
            try:
                yield
            finally:
                stop.set()
                thread.join()

    app = FastAPI(version="1", lifespan=lifespan)

    def project(authorization: str = Header("")):
        scheme, _, token = authorization.partition(" ")
        if scheme != "Bearer" or token not in tokens:
            raise HTTPException(401, "invalid project credentials")
        return stores[tokens[token]]

    def job(store, run):
        try:
            return store.get(run)
        except KeyError:
            raise HTTPException(404, "run not found")

    def result(store, run):
        row = job(store, run)
        if row["state"] != "complete":
            raise HTTPException(409, row["state"])
        return store.read(row["result"])

    @app.post("/experiments", status_code=202)
    async def submit(request: Request, store=Depends(project),
                     idempotency_key: str = Header(min_length=1, max_length=128)):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 1_000_000:
                raise HTTPException(413, "input exceeds 1 MB")
            data.extend(chunk)
        try:
            raw = json.loads(data)
            await asyncio.get_running_loop().run_in_executor(app.state.checker, validate_upload, raw)
        except (ValueError, TypeError, RecursionError):
            raise HTTPException(422, "invalid or unsupported input")
        except BrokenProcessPool:
            raise HTTPException(503, "validation worker stopped; retry")
        try:
            return job(store, store.submit(raw, version, idempotency_key))
        except ValueError:
            raise HTTPException(409, "idempotency conflict")

    @app.get("/runs/{run}")
    def status(run: str, store=Depends(project)):
        return job(store, run)

    @app.get("/runs/{run}/input")
    def run_input(run: str, store=Depends(project)):
        return store.read(job(store, run)["source"])

    @app.get("/runs/{run}/metadata")
    def metadata(run: str, store=Depends(project)):
        return {k: v for k, v in result(store, run).items() if k not in ("input", "outcomes")}

    @app.post("/runs/{run}/cancel")
    def cancel(run: str, store=Depends(project)):
        job(store, run)
        return store.cancel(run)

    @app.get("/events")
    @app.get("/runs/{run}/events")
    def events(run: str, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
               store=Depends(project)):
        job(store, run)
        return store.events(run, after, limit)

    @app.get("/outcomes")
    @app.get("/runs/{run}/outcomes")
    def outcomes(run: str, status: str | None = None, design: str | None = None,
                 offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
                 store=Depends(project)):
        rows = result(store, run)["outcomes"]
        selected = [{**r, "witness_id": f"{run}.{i}" if r["status"] == "pass" else None}
                    for i, r in enumerate(rows) if (not status or r["status"] == status)
                    and (not design or r["design"] == design)]
        return {"total": len(selected), "items": selected[offset:offset + limit]}

    @app.get("/witnesses/{witness}")
    def witness(witness: str, store=Depends(project)):
        run, _, index = witness.partition(".")
        rows = result(store, run)["outcomes"]
        if not index.isascii() or not index.isdigit() or len(index) > 9 or int(index) >= len(rows):
            raise HTTPException(404, "witness not found")
        row = rows[int(index)]
        if row["status"] != "pass":
            raise HTTPException(404, "no witness")
        return row["evidence"]

    @app.post("/comparisons")
    def comparison(a: str, b: str, store=Depends(project)):
        try:
            return compare(result(store, a), result(store, b))
        except ValueError:
            raise HTTPException(422, "incompatible cohorts")

    @app.post("/optimizations")
    def optimization(run: str, store=Depends(project)):
        return optimize(result(store, run))["optimization"]

    @app.post("/patches/preview")
    def preview(run: str, store=Depends(project)):
        data = result(store, run)
        return {"review_only": True, "base": data["source"], "status": "unknown",
                "proposed_designs": data["input"].get("designs", []),
                "reason": "scene registry and reimport unavailable"}

    return app
