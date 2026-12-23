from concurrent.futures import ProcessPoolExecutor, TimeoutError
from multiprocessing import get_context
from threading import Event

from .execution import evaluate, revision, validate
from .store import encode


def pool():
    return ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn"))


def validate_upload(raw):
    if len(encode(raw)) > 1_000_000:
        raise ValueError("input exceeds 1 MB")
    model = validate(raw)
    if getattr(model, "mode", "synthetic_study") != "synthetic_study":
        raise ValueError("only synthetic studies are accepted by this service")
    if hasattr(model, "variants"):
        if sum(1 + len(model.fixed_boxes) + len(v.extra_boxes) for v in model.variants) > 10000:
            raise ValueError("geometry budget exceeded")


def work(store, executor, run=None):
    claim = store.claim(run)
    if not claim:
        return False
    run, token = claim
    try:
        value = store.lookup(run)
        cached = value is not None
        if not cached:
            raw = store.read(store.get(run)["source"])
            future = executor.submit(evaluate, raw)
            while True:
                try:
                    value = future.result(timeout=1)
                    break
                except TimeoutError:
                    if future.done():
                        value = future.result()
                        break
                    if not store.heartbeat(run, token):
                        future.cancel()
                        return False
        return store.finish(run, token, value, cached)
    except Exception as exc:
        store.finish(run, token, {"error": type(exc).__name__}, failed=True)
        raise


def serve(stores, executor, stop: Event):
    while not stop.is_set():
        for store in stores:
            try:
                work(store, executor)
            except Exception:
                import logging
                logging.exception("job failed")
        stop.wait(0.1)


def run_local(store, raw):
    validate(raw)
    run = store.submit(raw, revision())
    with pool() as executor:
        work(store, executor, run)
    job = store.get(run)
    return store.read(job["result"]), job
