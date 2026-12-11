"""SQLite-backed CaseRepository with optimistic concurrency."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from finguard.domain.models import Case, CaseStatus
from finguard.errors import ConflictError, NotFoundError

BUSY_TIMEOUT_SECONDS = 30.0
SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_cases_alert ON cases(alert_id);
"""


class SqliteCaseRepository:
    """Stores each case as validated JSON.

    A file-backed store opens a connection for each operation and closes it straight away, so it
    never holds the file open between calls (which would block deleting it on Windows) and holds
    no lock another process would wait on. An in-memory store keeps one connection, because every
    connection to :memory: is a separate database.

    The revision column is the concurrency token: it is authoritative, and every case that is
    read carries it. Updates are compare-and-set on it, so two processes sharing one database
    cannot overwrite each other's decisions.
    """

    name = "local-sqlite"

    def __init__(self, path: Path | str = ":memory:") -> None:
        self._lock = threading.Lock()
        self._path = str(path)
        self._shared: sqlite3.Connection | None = None
        if path == ":memory:":
            self._shared = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connection() as conn:
            conn.executescript(SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(cases)")}
            if "revision" not in columns:
                conn.execute("ALTER TABLE cases ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
            conn.commit()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        if self._shared is not None:
            yield self._shared
            return
        conn = sqlite3.connect(self._path, timeout=BUSY_TIMEOUT_SECONDS)
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _load(body: str, revision: int) -> Case:
        case = Case.model_validate_json(body)
        case.revision = revision
        return case

    def save(self, case: Case) -> None:
        revision = case.revision + 1
        stored = case.model_copy(update={"revision": revision})
        with self._lock, self._connection() as conn:
            if case.revision == 0:
                try:
                    conn.execute(
                        "INSERT INTO cases (case_id, alert_id, status, created_at, body, revision) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            case.case_id,
                            case.alert_id,
                            case.status.value,
                            case.created_at.isoformat(),
                            stored.model_dump_json(),
                            revision,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ConflictError(f"Case {case.case_id} already exists") from exc
            else:
                updated = conn.execute(
                    "UPDATE cases SET alert_id = ?, status = ?, created_at = ?, body = ?, "
                    "revision = ? WHERE case_id = ? AND revision = ?",
                    (
                        case.alert_id,
                        case.status.value,
                        case.created_at.isoformat(),
                        stored.model_dump_json(),
                        revision,
                        case.case_id,
                        case.revision,
                    ),
                )
                if updated.rowcount != 1:
                    conn.rollback()
                    raise ConflictError(
                        f"Case {case.case_id} was changed by another writer; reload and retry"
                    )
            conn.commit()
        case.revision = revision

    def get(self, case_id: str) -> Case:
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT body, revision FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Unknown case: {case_id}")
        return self._load(*row)

    def get_by_alert(self, alert_id: str) -> Case | None:
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT body, revision FROM cases WHERE alert_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (alert_id,),
            ).fetchone()
        return self._load(*row) if row else None

    def list(self, *, status: CaseStatus | None = None) -> list[Case]:
        query = "SELECT body, revision FROM cases"
        params: tuple[str, ...] = ()
        if status is not None:
            query += " WHERE status = ?"
            params = (status.value,)
        with self._lock, self._connection() as conn:
            rows = conn.execute(query + " ORDER BY created_at, case_id", params).fetchall()
        return [self._load(*row) for row in rows]
