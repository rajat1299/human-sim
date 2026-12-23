from concurrent.futures import Executor, ProcessPoolExecutor, TimeoutError
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from threading import Event, Lock

from .execution import evaluate, revision, validate
from .store import encode


class Pool(Executor):
    """A process pool that is replaced after a worker dies, instead of staying broken."""

    def __init__(self, workers=2):
        self._new = lambda: ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"))
        self._executor, self._lock, self._closed = self._new(), Lock(), False

    def submit(self, fn, /, *args, **kwargs):
        with self._lock:
            try:
                return self._executor.submit(fn, *args, **kwargs)
            except BrokenProcessPool:
                if self._closed:
                    raise
                self._executor.shutdown(wait=False)
                self._executor = self._new()
                return self._executor.submit(fn, *args, **kwargs)

    def shutdown(self, wait=True, *, cancel_futures=False):
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait, cancel_futures=cancel_futures)


def pool(workers=2):
    return Pool(workers)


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
