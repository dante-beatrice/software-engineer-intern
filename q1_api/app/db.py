"""SQLite storage: schema, connection handling, and write serialisation.

Each operation opens a short-lived connection. That keeps the code safe across
the three places it runs: sync endpoint handlers on FastAPI's thread pool,
async endpoints on the event loop, and the OCR worker on the same loop. WAL
mode lets reads continue while a write transaction is open; writes are
serialised by one process-wide lock plus `BEGIN IMMEDIATE`.

Tests must use a file path, not ":memory:" — connections are not shared.
"""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id                 TEXT PRIMARY KEY,
    created_at         TEXT NOT NULL,
    source_name        TEXT,
    process_started_at TEXT,
    accepted_count     INTEGER NOT NULL,
    rejected_count     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id             TEXT PRIMARY KEY,
    batch_id       TEXT NOT NULL REFERENCES batches(id),
    row_number     INTEGER NOT NULL,
    case_ref       TEXT NOT NULL,
    applicant_name TEXT NOT NULL,
    id_number      TEXT NOT NULL,
    dob            TEXT NOT NULL,
    issue_date     TEXT NOT NULL,
    image_ref      TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending',
    ocr_fields     TEXT,
    ocr_reason     TEXT,
    stage1_decided_at TEXT,
    stage2_decided_at TEXT,
    export_id      TEXT,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_batch_status ON cases(batch_id, status);
CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status);

CREATE TABLE IF NOT EXISTS rejected_rows (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id   TEXT NOT NULL REFERENCES batches(id),
    row_number INTEGER NOT NULL,
    case_ref   TEXT,
    reason     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exports (
    id              TEXT PRIMARY KEY,
    batch_id        TEXT NOT NULL REFERENCES batches(id),
    filename        TEXT NOT NULL,
    path            TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    case_count      INTEGER NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    receipt         TEXT,
    last_error      TEXT,
    created_at      TEXT NOT NULL,
    delivered_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_exports_batch ON exports(batch_id);
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        self._write_lock = threading.Lock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def init_schema(self) -> None:
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(SCHEMA)
                conn.commit()
            finally:
                conn.close()

    @contextmanager
    def write(self):
        """A serialised write transaction; rolls back on any exception."""
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def read(self):
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def check(self) -> None:
        """Raise if the database is not reachable (readiness probe)."""
        with self.read() as conn:
            conn.execute("SELECT 1").fetchone()
