"""A project-local queue. Every publication requires a live, matching lease."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def publish(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError("immutable artifact conflict")
        finally:
            os.unlink(tmp.name)


class Store:
    def __init__(self, root, project="local", clock=time.time):
        self.root = Path(root) / digest(project)
        self.root.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        with self.transaction() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, request TEXT UNIQUE, source TEXT, cache_key TEXT,
                state TEXT, attempt INTEGER DEFAULT 0, lease TEXT, expires REAL,
                result TEXT, cached INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS events(
                offset INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,
                state TEXT, attempt INTEGER, timestamp REAL);
            CREATE INDEX IF NOT EXISTS by_run ON events(run_id,offset);
            CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, result TEXT);
            """)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.root / "queue.sqlite", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def put(self, value):
        key = digest(value)
        publish(self.root / key, encode(value))
        return key

    def read(self, key):
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("invalid evidence reference")
        data = (self.root / key).read_bytes()
        if hashlib.sha256(data).hexdigest() != key:
            raise ValueError("corrupt evidence")
        return json.loads(data)

    def event(self, db, run):
        db.execute("""INSERT INTO events(run_id,state,attempt,timestamp)
                      SELECT id,state,attempt,? FROM jobs WHERE id=?""", (self.clock(), run))

    def submit(self, value, revision, request=None):
        source = self.put(value)
        key = digest([source, revision])
        run = uuid4().hex
        with self.transaction() as db:
            existing = db.execute("SELECT * FROM jobs WHERE request=?", (request,)).fetchone()
            if existing:
                if existing["source"] != source:
                    raise ValueError("idempotency key reused for different inputs")
                return existing["id"]
            db.execute("INSERT INTO jobs(id,request,source,cache_key,state) VALUES(?,?,?,?,'queued')",
                       (run, request, source, key))
            self.event(db, run)
        return run

    def get(self, run):
        with self.transaction() as db:
            row = db.execute("""SELECT id,source,state,attempt,result,cached FROM jobs
                                WHERE id=?""", (run,)).fetchone()
            if not row:
                raise KeyError(run)
            return dict(row)

    def events(self, run, after=0, limit=100):
        self.get(run)
        with self.transaction() as db:
            return [{"schema": "human-sim.event.v1", "run_id": run, "offset": row["offset"],
                     "kind": row["state"], "payload": {"attempt": row["attempt"],
                     "timestamp": row["timestamp"]}} for row in db.execute(
                "SELECT * FROM events WHERE run_id=? AND offset>? ORDER BY offset LIMIT ?",
                (run, after, limit))]

    def claim(self, run=None, ttl=60):
        token = uuid4().hex
        with self.transaction() as db:
            now = self.clock()
            job = db.execute("""SELECT * FROM jobs WHERE (? IS NULL OR id=?) AND
                             (state='queued' OR (state='running' AND expires<=?))
                             ORDER BY rowid LIMIT 1""", (run, run, now)).fetchone()
            if not job:
                return None
            run = job["id"]
            db.execute("""UPDATE jobs SET state='running',attempt=attempt+1,lease=?,expires=?
                          WHERE id=?""", (token, now + ttl, run))
            self.event(db, run)
            return run, token

    def heartbeat(self, run, token, ttl=60):
        with self.transaction() as db:
            now = self.clock()
            return bool(db.execute("""UPDATE jobs SET expires=? WHERE id=? AND lease=?
                                   AND state='running' AND expires>?""",
                                   (now + ttl, run, token, now)).rowcount)

    def cancel(self, run):
        with self.transaction() as db:
            if db.execute("""UPDATE jobs SET state='cancelled',lease=NULL,expires=NULL
                             WHERE id=? AND state IN ('running','queued')""", (run,)).rowcount:
                self.event(db, run)
        return self.get(run)

    def lookup(self, run):
        with self.transaction() as db:
            hit = db.execute("""SELECT cache.result FROM cache JOIN jobs
                                ON jobs.cache_key=cache.key WHERE jobs.id=?""", (run,)).fetchone()
        return self.read(hit[0]) if hit else None

    def finish(self, run, token, value, cached=False, failed=False):
        result = self.put(value)
        with self.transaction() as db:
            if not db.execute("""UPDATE jobs SET state=?,result=?,cached=?,lease=NULL,expires=NULL
                              WHERE id=? AND lease=? AND expires>? AND state='running'""",
                              ("error" if failed else "complete", result, cached,
                               run, token, self.clock())).rowcount:
                return False
            if not failed:
                db.execute("""INSERT OR IGNORE INTO cache SELECT cache_key,result FROM jobs
                              WHERE id=?""", (run,))
            self.event(db, run)
            return True
