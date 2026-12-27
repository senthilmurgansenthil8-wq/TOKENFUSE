"""
Persistent usage ledger for the TOKENFUSE Runtime Gateway.

Design goals
------------
* Persist every UsageRecord that passes through the gateway to a SQLite
  database using Python's built-in sqlite3 — no new dependencies.
* Prevent duplicate request IDs (PRIMARY KEY constraint on the DB side).
* Never store prompt text, API keys, credentials or any sensitive content.
* Surface database errors as LedgerError so callers never see raw sqlite3
  exceptions, which could embed path information or connection strings.
* Accept a configurable DB path so no absolute machine-specific path is
  ever hard-coded.
* Remain fully compatible with the existing in-memory UsageStore interface.

Milestone 4 scope
-----------------
* LedgerDB          — thread-safe SQLite wrapper (WAL mode, one schema).
* LedgerError       — single exception type for all DB-level failures.
* _record_to_row()  — maps UsageRecord → INSERT values (no prompt content).
* _row_to_record()  — maps a DB row back to a UsageRecord.

What is deliberately NOT here
------------------------------
* No ORM or migration framework.
* No PostgreSQL / cloud DB.
* No API endpoints.
* No prompt, message or credential columns.
* No cost calculation.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from app.gateway.tracker import RequestStatus, UsageRecord
from app.logging_config import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Public exception
# ---------------------------------------------------------------------------

class LedgerError(Exception):
    """
    Raised for any database-level failure.

    The message is safe to log but intentionally generic — it never
    echoes connection strings, file paths or raw sqlite3 error text that
    could expose environment details.
    """


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_DDL = """
CREATE TABLE IF NOT EXISTS usage_ledger (
    request_id          TEXT    PRIMARY KEY,
    model               TEXT    NOT NULL,
    provider            TEXT    NOT NULL,
    started_at          TEXT    NOT NULL,   -- ISO-8601, UTC
    duration_ms         REAL    NOT NULL,
    prompt_tokens       INTEGER NOT NULL,
    completion_tokens   INTEGER NOT NULL,
    total_tokens        INTEGER NOT NULL,
    tokens_are_estimated INTEGER NOT NULL,  -- 0 or 1
    status              TEXT    NOT NULL,
    error_detail        TEXT                -- NULL on success
);
"""

# ---------------------------------------------------------------------------
# Column order for INSERT / SELECT
# ---------------------------------------------------------------------------

_COLUMNS = (
    "request_id",
    "model",
    "provider",
    "started_at",
    "duration_ms",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "tokens_are_estimated",
    "status",
    "error_detail",
)

_INSERT_SQL = (
    "INSERT INTO usage_ledger "
    "(" + ", ".join(_COLUMNS) + ") "
    "VALUES (" + ", ".join("?" * len(_COLUMNS)) + ")"
)

_SELECT_ALL_SQL = (
    "SELECT " + ", ".join(_COLUMNS) + " FROM usage_ledger ORDER BY started_at"
)

_SELECT_ONE_SQL = (
    "SELECT " + ", ".join(_COLUMNS) + " FROM usage_ledger WHERE request_id = ?"
)

_COUNT_SQL = "SELECT COUNT(*) FROM usage_ledger"


# ---------------------------------------------------------------------------
# Row <-> UsageRecord conversion
# ---------------------------------------------------------------------------

def _record_to_row(record: UsageRecord) -> tuple:
    """
    Convert a UsageRecord to a tuple for SQLite insertion.

    Only structural/metadata fields are stored.  No prompt content,
    no API keys, no credentials.
    """
    return (
        record.request_id,
        record.model,
        record.provider,
        record.started_at.isoformat(),
        record.duration_ms,
        record.prompt_tokens,
        record.completion_tokens,
        record.total_tokens,
        1 if record.tokens_are_estimated else 0,
        record.status.value if isinstance(record.status, RequestStatus) else record.status,
        record.error_detail,
    )


def _row_to_record(row: tuple) -> UsageRecord:
    """Reconstruct a UsageRecord from a database row tuple."""
    (
        request_id, model, provider, started_at_str, duration_ms,
        prompt_tokens, completion_tokens, total_tokens,
        tokens_are_estimated_int, status_str, error_detail,
    ) = row

    # Parse timestamp — stored as ISO-8601 UTC string.
    started_at = datetime.fromisoformat(started_at_str)
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)

    return UsageRecord(
        request_id=request_id,
        model=model,
        provider=provider,
        started_at=started_at,
        duration_ms=duration_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        tokens_are_estimated=bool(tokens_are_estimated_int),
        status=RequestStatus(status_str),
        error_detail=error_detail,
    )


# ---------------------------------------------------------------------------
# LedgerDB
# ---------------------------------------------------------------------------

class LedgerDB:
    """
    Thread-safe SQLite-backed ledger for UsageRecord persistence.

    Parameters
    ----------
    db_path:
        Path to the SQLite file.  Pass ``":memory:"`` for an in-process
        database (useful in tests).  The parent directory is created
        automatically for file-based paths.

    Usage
    -----
    ::

        ledger = LedgerDB("data/usage.db")
        ledger.save(record)
        all_records = ledger.load_all()
        one = ledger.load_one("some-request-id")
    """

    def __init__(self, db_path: str = ":memory:") -> None:
        self._db_path = db_path
        self._lock = threading.Lock()

        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        # check_same_thread=False is safe here because we guard every
        # operation with self._lock.
        try:
            self._conn = sqlite3.connect(
                db_path,
                check_same_thread=False,
                isolation_level=None,   # autocommit; we manage transactions
            )
            # WAL mode: readers do not block writers and vice versa.
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_DDL)
            logger.info("ledger db_path=%s initialized", db_path)
        except sqlite3.Error as exc:
            # Do not expose the exception message directly — it may
            # contain the full file path.
            raise LedgerError("Failed to initialise the usage ledger.") from exc

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def save(self, record: UsageRecord) -> None:
        """
        Persist *record* to the database.

        Raises
        ------
        LedgerError
            If the request_id already exists (duplicate) or on any other
            database error.
        """
        row = _record_to_row(record)
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(_INSERT_SQL, row)
                self._conn.execute("COMMIT")
            except sqlite3.IntegrityError:
                self._conn.execute("ROLLBACK")
                raise LedgerError(
                    f"Duplicate request_id: '{record.request_id}' already exists."
                )
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                logger.error("ledger_save_error request_id=%s", record.request_id)
                raise LedgerError("Failed to save usage record.") from exc

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load_all(self) -> List[UsageRecord]:
        """Return all records ordered by started_at ascending."""
        with self._lock:
            try:
                rows = self._conn.execute(_SELECT_ALL_SQL).fetchall()
                return [_row_to_record(r) for r in rows]
            except sqlite3.Error as exc:
                logger.error("ledger_load_all_error")
                raise LedgerError("Failed to load usage records.") from exc

    def load_one(self, request_id: str) -> Optional[UsageRecord]:
        """
        Return the record for *request_id*, or ``None`` if not found.

        Raises
        ------
        LedgerError
            On any database error other than missing record.
        """
        with self._lock:
            try:
                row = self._conn.execute(_SELECT_ONE_SQL, (request_id,)).fetchone()
                return _row_to_record(row) if row else None
            except sqlite3.Error as exc:
                logger.error("ledger_load_one_error")
                raise LedgerError("Failed to load usage record.") from exc

    def count(self) -> int:
        """Return the total number of records in the ledger."""
        with self._lock:
            try:
                return self._conn.execute(_COUNT_SQL).fetchone()[0]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to count usage records.") from exc

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying database connection."""
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass   # ignore errors on close

    def __enter__(self) -> "LedgerDB":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
