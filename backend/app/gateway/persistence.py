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

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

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


class DuplicateUserError(LedgerError):
    """Raised when attempting to create a user whose username already exists."""


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_DDL = """
CREATE TABLE IF NOT EXISTS users (
    user_id             TEXT    PRIMARY KEY,
    username            TEXT    UNIQUE NOT NULL,
    email               TEXT,
    password_hash       TEXT    NOT NULL,
    role                TEXT    NOT NULL DEFAULT 'user',
    google_sub          TEXT,
    email_verified      INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT    NOT NULL
);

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
    error_detail        TEXT,               -- NULL on success
    language            TEXT    NOT NULL DEFAULT 'unknown',
    user_id             TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS user_budgets (
    user_id             TEXT    PRIMARY KEY,
    request_token_limit INTEGER NOT NULL,
    task_token_limit    INTEGER NOT NULL,
    agent_token_limit   INTEGER NOT NULL,
    global_token_limit  INTEGER NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_config (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    request_token_limit INTEGER NOT NULL,
    task_token_limit    INTEGER NOT NULL,
    agent_token_limit   INTEGER NOT NULL,
    global_token_limit  INTEGER NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_history (
    event_id            TEXT    PRIMARY KEY,
    event_type          TEXT    NOT NULL,   -- config_updated | budget_blocked | threshold_warning
    scope               TEXT    NOT NULL,
    consumed_tokens     INTEGER NOT NULL,
    limit_tokens        INTEGER NOT NULL,
    utilization_pct     REAL    NOT NULL,
    detail              TEXT    NOT NULL,
    created_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS pricing_config (
    model               TEXT    PRIMARY KEY,
    provider            TEXT    NOT NULL,
    input_per_million   TEXT    NOT NULL,   -- Decimal string
    output_per_million  TEXT    NOT NULL,   -- Decimal string
    currency            TEXT    NOT NULL,
    is_simulated        INTEGER NOT NULL,   -- 0 or 1
    label               TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS loop_config (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    threshold           INTEGER NOT NULL,
    window_seconds      INTEGER NOT NULL,
    failure_threshold   INTEGER NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS loop_events (
    event_id            TEXT    PRIMARY KEY,
    signature_hash      TEXT    NOT NULL,
    action_id           TEXT    NOT NULL,
    outcome             TEXT    NOT NULL,
    model               TEXT    NOT NULL,
    provider            TEXT    NOT NULL,
    agent_id            TEXT    NOT NULL,
    task_id             TEXT    NOT NULL,
    repetition_count    INTEGER NOT NULL,
    confidence          REAL    NOT NULL,
    severity            TEXT    NOT NULL,   -- confirmed | suspected
    status              TEXT    NOT NULL,   -- active | investigating | resolved
    reason              TEXT    NOT NULL,
    recommended_action  TEXT    NOT NULL,
    evidence_json       TEXT    NOT NULL,
    detected_at         TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS protection_config (
    id                        INTEGER PRIMARY KEY CHECK (id = 1),
    enabled                   INTEGER NOT NULL,
    max_requests_per_minute   INTEGER NOT NULL,
    max_tokens_per_request    INTEGER NOT NULL,
    abnormal_spike_multiplier REAL    NOT NULL,
    updated_at                TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS protection_events (
    event_id            TEXT    PRIMARY KEY,
    request_id          TEXT    NOT NULL,
    policy              TEXT    NOT NULL,
    action              TEXT    NOT NULL,   -- blocked | throttled | warned | recovered
    severity            TEXT    NOT NULL,   -- critical | high | medium | low
    model               TEXT    NOT NULL,
    provider            TEXT    NOT NULL,
    agent_id            TEXT    NOT NULL,
    task_id             TEXT    NOT NULL,
    reason              TEXT    NOT NULL,
    created_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS system_alerts (
    alert_id            TEXT    PRIMARY KEY,
    dedup_key           TEXT    NOT NULL UNIQUE,
    category            TEXT    NOT NULL,   -- token | budget | loop | protection
    severity            TEXT    NOT NULL,   -- critical | high | medium | low
    title               TEXT    NOT NULL,
    description         TEXT    NOT NULL,
    source              TEXT    NOT NULL,
    is_read             INTEGER NOT NULL,
    acknowledged        INTEGER NOT NULL,
    occurrence_count    INTEGER NOT NULL,
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS optimization_runs (
    run_id                    TEXT    PRIMARY KEY,
    request_id                TEXT    NOT NULL,
    model                     TEXT    NOT NULL,
    provider                  TEXT    NOT NULL,
    original_tokens           INTEGER NOT NULL,
    optimized_tokens          INTEGER NOT NULL,
    tokens_saved              INTEGER NOT NULL,
    original_latency_ms       REAL    NOT NULL,
    optimized_latency_ms      REAL    NOT NULL,
    estimated_cost_saved_usd  TEXT    NOT NULL,
    status                    TEXT    NOT NULL,
    rationale_json            TEXT    NOT NULL,
    created_at                TEXT    NOT NULL,
    user_id                   TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS agent_runs (
    run_id                    TEXT    PRIMARY KEY,
    agent_id                  TEXT    NOT NULL,
    task_id                   TEXT    NOT NULL,
    user_id                   TEXT    DEFAULT NULL,
    model                     TEXT    NOT NULL,
    status                    TEXT    NOT NULL,
    progress                  REAL    NOT NULL,
    task_summary              TEXT    NOT NULL,
    result_json               TEXT    NOT NULL,
    created_at                TEXT    NOT NULL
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
    "language",
    "user_id",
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
        getattr(record, "language", None) or "unknown",
        getattr(record, "user_id", None),
    )


def _row_to_record(row: tuple) -> UsageRecord:
    """Reconstruct a UsageRecord from a database row tuple."""
    (
        request_id, model, provider, started_at_str, duration_ms,
        prompt_tokens, completion_tokens, total_tokens,
        tokens_are_estimated_int, status_str, error_detail, language, user_id,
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
        language=language or "unknown",
        user_id=user_id,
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
            # Safe additive migration for pre-existing databases lacking `language`.
            cols = {
                row[1]
                for row in self._conn.execute("PRAGMA table_info(usage_ledger)").fetchall()
            }
            if "language" not in cols:
                self._conn.execute(
                    "ALTER TABLE usage_ledger ADD COLUMN language TEXT NOT NULL DEFAULT 'unknown'"
                )
                logger.info("ledger migration added usage_ledger.language column")
            # Safe additive Phase 5 migration: associate records with user_id without touching historical rows.
            for tbl in (
                "usage_ledger",
                "budget_history",
                "loop_events",
                "protection_events",
                "system_alerts",
                "optimization_runs",
            ):
                tcols = {row[1] for row in self._conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "user_id" not in tcols:
                    self._conn.execute(f"ALTER TABLE {tbl} ADD COLUMN user_id TEXT DEFAULT NULL")
                    logger.info("ledger migration added %s.user_id column", tbl)
            ucols = {
                row[1]
                for row in self._conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "google_sub" not in ucols:
                self._conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT DEFAULT NULL")
                logger.info("ledger migration added users.google_sub column")
            if "email_verified" not in ucols:
                self._conn.execute(
                    "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"
                )
                logger.info("ledger migration added users.email_verified column")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub "
                "ON users (google_sub) WHERE google_sub IS NOT NULL"
            )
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
    # Extended runtime tables (budget, pricing, loops, protection,
    # alerts, optimization_runs) — safe additive persistence.
    # ------------------------------------------------------------------

    def get_budget_config(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT request_token_limit, task_token_limit, agent_token_limit, "
                    "global_token_limit, updated_at FROM budget_config WHERE id = 1"
                ).fetchone()
                if not row:
                    return None
                return {
                    "request_token_limit": row[0],
                    "task_token_limit": row[1],
                    "agent_token_limit": row[2],
                    "global_token_limit": row[3],
                    "updated_at": row[4],
                }
            except sqlite3.Error as exc:
                raise LedgerError("Failed to read budget configuration.") from exc

    def get_user_budget_config(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT request_token_limit, task_token_limit, agent_token_limit, "
                    "global_token_limit, updated_at FROM user_budgets WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                if not row:
                    return None
                return {
                    "request_token_limit": row[0],
                    "task_token_limit": row[1],
                    "agent_token_limit": row[2],
                    "global_token_limit": row[3],
                    "updated_at": row[4],
                }
            except sqlite3.Error as exc:
                raise LedgerError("Failed to read user budget configuration.") from exc

    def save_user_budget_config(
        self,
        *,
        user_id: str,
        request_token_limit: int,
        task_token_limit: int,
        agent_token_limit: int,
        global_token_limit: int,
        updated_at: str,
    ) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO user_budgets "
                    "(user_id, request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id) DO UPDATE SET "
                    "request_token_limit=excluded.request_token_limit, "
                    "task_token_limit=excluded.task_token_limit, "
                    "agent_token_limit=excluded.agent_token_limit, "
                    "global_token_limit=excluded.global_token_limit, "
                    "updated_at=excluded.updated_at",
                    (
                        user_id,
                        request_token_limit,
                        task_token_limit,
                        agent_token_limit,
                        global_token_limit,
                        updated_at,
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save user budget configuration.") from exc

    def save_budget_config(
        self,
        *,
        request_token_limit: int,
        task_token_limit: int,
        agent_token_limit: int,
        global_token_limit: int,
        updated_at: str,
    ) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO budget_config "
                    "(id, request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at) "
                    "VALUES (1, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET "
                    "request_token_limit=excluded.request_token_limit, "
                    "task_token_limit=excluded.task_token_limit, "
                    "agent_token_limit=excluded.agent_token_limit, "
                    "global_token_limit=excluded.global_token_limit, "
                    "updated_at=excluded.updated_at",
                    (request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save budget configuration.") from exc

    def save_budget_history(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO budget_history "
                    "(event_id, event_type, scope, consumed_tokens, limit_tokens, utilization_pct, detail, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        entry["event_id"], entry["event_type"], entry["scope"],
                        entry["consumed_tokens"], entry["limit_tokens"],
                        entry["utilization_pct"], entry["detail"], entry["created_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save budget history entry.") from exc

    def list_budget_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT event_id, event_type, scope, consumed_tokens, limit_tokens, "
                    "utilization_pct, detail, created_at FROM budget_history "
                    "ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [
                    {
                        "event_id": r[0], "event_type": r[1], "scope": r[2],
                        "consumed_tokens": r[3], "limit_tokens": r[4],
                        "utilization_pct": r[5], "detail": r[6], "created_at": r[7],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list budget history.") from exc

    def save_pricing_entry(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO pricing_config "
                    "(model, provider, input_per_million, output_per_million, currency, is_simulated, label, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(model) DO UPDATE SET "
                    "provider=excluded.provider, "
                    "input_per_million=excluded.input_per_million, "
                    "output_per_million=excluded.output_per_million, "
                    "currency=excluded.currency, "
                    "is_simulated=excluded.is_simulated, "
                    "label=excluded.label, "
                    "updated_at=excluded.updated_at",
                    (
                        entry["model"], entry["provider"], entry["input_per_million"],
                        entry["output_per_million"], entry["currency"],
                        1 if entry["is_simulated"] else 0, entry["label"], entry["updated_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save pricing entry.") from exc

    def list_pricing_entries(self) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT model, provider, input_per_million, output_per_million, "
                    "currency, is_simulated, label, updated_at FROM pricing_config ORDER BY model"
                ).fetchall()
                return [
                    {
                        "model": r[0], "provider": r[1],
                        "input_per_million": r[2], "output_per_million": r[3],
                        "currency": r[4], "is_simulated": bool(r[5]),
                        "label": r[6], "updated_at": r[7],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list pricing entries.") from exc

    def get_loop_config(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT threshold, window_seconds, failure_threshold, updated_at "
                    "FROM loop_config WHERE id = 1"
                ).fetchone()
                if not row:
                    return None
                return {
                    "threshold": row[0],
                    "window_seconds": row[1],
                    "failure_threshold": row[2],
                    "updated_at": row[3],
                }
            except sqlite3.Error as exc:
                raise LedgerError("Failed to read loop configuration.") from exc

    def save_loop_config(
        self, *, threshold: int, window_seconds: int, failure_threshold: int, updated_at: str
    ) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO loop_config (id, threshold, window_seconds, failure_threshold, updated_at) "
                    "VALUES (1, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET "
                    "threshold=excluded.threshold, window_seconds=excluded.window_seconds, "
                    "failure_threshold=excluded.failure_threshold, updated_at=excluded.updated_at",
                    (threshold, window_seconds, failure_threshold, updated_at),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save loop configuration.") from exc

    def save_loop_event(self, event: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO loop_events "
                    "(event_id, signature_hash, action_id, outcome, model, provider, agent_id, task_id, "
                    "repetition_count, confidence, severity, status, reason, recommended_action, "
                    "evidence_json, detected_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        event["event_id"], event["signature_hash"], event["action_id"],
                        event["outcome"], event["model"], event["provider"],
                        event["agent_id"], event["task_id"], event["repetition_count"],
                        event["confidence"], event["severity"], event["status"],
                        event["reason"], event["recommended_action"],
                        json.dumps(event["evidence"]), event["detected_at"], event["updated_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save loop event.") from exc

    def list_loop_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT event_id, signature_hash, action_id, outcome, model, provider, agent_id, task_id, "
                    "repetition_count, confidence, severity, status, reason, recommended_action, "
                    "evidence_json, detected_at, updated_at FROM loop_events "
                    "ORDER BY detected_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [
                    {
                        "event_id": r[0], "signature_hash": r[1], "action_id": r[2],
                        "outcome": r[3], "model": r[4], "provider": r[5],
                        "agent_id": r[6], "task_id": r[7], "repetition_count": r[8],
                        "confidence": r[9], "severity": r[10], "status": r[11],
                        "reason": r[12], "recommended_action": r[13],
                        "evidence": json.loads(r[14]) if r[14] else {},
                        "detected_at": r[15], "updated_at": r[16],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list loop events.") from exc

    def get_loop_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                r = self._conn.execute(
                    "SELECT event_id, signature_hash, action_id, outcome, model, provider, agent_id, task_id, "
                    "repetition_count, confidence, severity, status, reason, recommended_action, "
                    "evidence_json, detected_at, updated_at FROM loop_events WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if r is None:
                    return None
                return {
                    "event_id": r[0], "signature_hash": r[1], "action_id": r[2],
                    "outcome": r[3], "model": r[4], "provider": r[5],
                    "agent_id": r[6], "task_id": r[7], "repetition_count": r[8],
                    "confidence": r[9], "severity": r[10], "status": r[11],
                    "reason": r[12], "recommended_action": r[13],
                    "evidence": json.loads(r[14]) if r[14] else {},
                    "detected_at": r[15], "updated_at": r[16],
                }
            except sqlite3.Error as exc:
                raise LedgerError("Failed to fetch loop event.") from exc

    def update_loop_status(self, event_id: str, status: str, updated_at: str) -> bool:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                cur = self._conn.execute(
                    "UPDATE loop_events SET status = ?, updated_at = ? WHERE event_id = ?",
                    (status, updated_at, event_id),
                )
                self._conn.execute("COMMIT")
                return cur.rowcount > 0
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to update loop event status.") from exc

    def get_protection_config(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT enabled, max_requests_per_minute, max_tokens_per_request, "
                    "abnormal_spike_multiplier, updated_at FROM protection_config WHERE id = 1"
                ).fetchone()
                if not row:
                    return None
                return {
                    "enabled": bool(row[0]),
                    "max_requests_per_minute": row[1],
                    "max_tokens_per_request": row[2],
                    "abnormal_spike_multiplier": row[3],
                    "updated_at": row[4],
                }
            except sqlite3.Error as exc:
                raise LedgerError("Failed to read protection configuration.") from exc

    def save_protection_config(
        self,
        *,
        enabled: bool,
        max_requests_per_minute: int,
        max_tokens_per_request: int,
        abnormal_spike_multiplier: float,
        updated_at: str,
    ) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO protection_config "
                    "(id, enabled, max_requests_per_minute, max_tokens_per_request, abnormal_spike_multiplier, updated_at) "
                    "VALUES (1, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET "
                    "enabled=excluded.enabled, "
                    "max_requests_per_minute=excluded.max_requests_per_minute, "
                    "max_tokens_per_request=excluded.max_tokens_per_request, "
                    "abnormal_spike_multiplier=excluded.abnormal_spike_multiplier, "
                    "updated_at=excluded.updated_at",
                    (
                        1 if enabled else 0, max_requests_per_minute,
                        max_tokens_per_request, abnormal_spike_multiplier, updated_at,
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save protection configuration.") from exc

    def save_protection_event(self, event: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO protection_events "
                    "(event_id, request_id, policy, action, severity, model, provider, agent_id, task_id, reason, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        event["event_id"], event["request_id"], event["policy"],
                        event["action"], event["severity"], event["model"],
                        event["provider"], event["agent_id"], event["task_id"],
                        event["reason"], event["created_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save protection event.") from exc

    def list_protection_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT event_id, request_id, policy, action, severity, model, provider, "
                    "agent_id, task_id, reason, created_at FROM protection_events "
                    "ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [
                    {
                        "event_id": r[0], "request_id": r[1], "policy": r[2],
                        "action": r[3], "severity": r[4], "model": r[5],
                        "provider": r[6], "agent_id": r[7], "task_id": r[8],
                        "reason": r[9], "created_at": r[10],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list protection events.") from exc

    def upsert_alert(self, alert: Dict[str, Any]) -> Dict[str, Any]:
        """Insert a new alert or increment occurrence_count on duplicate dedup_key."""
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                existing = self._conn.execute(
                    "SELECT alert_id, occurrence_count FROM system_alerts WHERE dedup_key = ?",
                    (alert["dedup_key"],),
                ).fetchone()
                if existing:
                    alert_id, count = existing[0], existing[1] + 1
                    self._conn.execute(
                        "UPDATE system_alerts SET description=?, severity=?, occurrence_count=?, "
                        "updated_at=?, is_read=0 WHERE alert_id=?",
                        (alert["description"], alert["severity"], count, alert["updated_at"], alert_id),
                    )
                    self._conn.execute("COMMIT")
                    return {**alert, "alert_id": alert_id, "occurrence_count": count, "deduplicated": True}

                self._conn.execute(
                    "INSERT INTO system_alerts "
                    "(alert_id, dedup_key, category, severity, title, description, source, "
                    "is_read, acknowledged, occurrence_count, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        alert["alert_id"], alert["dedup_key"], alert["category"],
                        alert["severity"], alert["title"], alert["description"],
                        alert["source"], 0, 0, 1, alert["created_at"], alert["updated_at"],
                    ),
                )
                self._conn.execute("COMMIT")
                return {**alert, "occurrence_count": 1, "deduplicated": False}
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to upsert system alert.") from exc

    def list_alerts(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT alert_id, dedup_key, category, severity, title, description, source, "
                    "is_read, acknowledged, occurrence_count, created_at, updated_at "
                    "FROM system_alerts ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [
                    {
                        "alert_id": r[0], "dedup_key": r[1], "category": r[2],
                        "severity": r[3], "title": r[4], "description": r[5],
                        "source": r[6], "read": bool(r[7]), "acknowledged": bool(r[8]),
                        "occurrence_count": r[9], "created_at": r[10], "updated_at": r[11],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list system alerts.") from exc

    def update_alert(
        self, alert_id: str, *, read: Optional[bool], acknowledged: Optional[bool], updated_at: str
    ) -> bool:
        with self._lock:
            try:
                fields: List[str] = ["updated_at = ?"]
                params: List[Any] = [updated_at]
                if read is not None:
                    fields.append("is_read = ?")
                    params.append(1 if read else 0)
                if acknowledged is not None:
                    fields.append("acknowledged = ?")
                    params.append(1 if acknowledged else 0)
                params.append(alert_id)
                self._conn.execute("BEGIN")
                cur = self._conn.execute(
                    f"UPDATE system_alerts SET {', '.join(fields)} WHERE alert_id = ?",
                    tuple(params),
                )
                self._conn.execute("COMMIT")
                return cur.rowcount > 0
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to update system alert.") from exc

    def mark_all_alerts_read(self, updated_at: str) -> int:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                cur = self._conn.execute(
                    "UPDATE system_alerts SET is_read = 1, updated_at = ? WHERE is_read = 0",
                    (updated_at,),
                )
                self._conn.execute("COMMIT")
                return cur.rowcount
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to mark alerts read.") from exc

    def save_optimization_run(self, run: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO optimization_runs "
                    "(run_id, request_id, model, provider, original_tokens, optimized_tokens, "
                    "tokens_saved, original_latency_ms, optimized_latency_ms, "
                    "estimated_cost_saved_usd, status, rationale_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run["run_id"], run["request_id"], run["model"], run["provider"],
                        run["original_tokens"], run["optimized_tokens"], run["tokens_saved"],
                        run["original_latency_ms"], run["optimized_latency_ms"],
                        run["estimated_cost_saved_usd"], run["status"],
                        json.dumps(run["rationale"]), run["created_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save optimization run.") from exc

    def list_optimization_runs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT run_id, request_id, model, provider, original_tokens, optimized_tokens, "
                    "tokens_saved, original_latency_ms, optimized_latency_ms, "
                    "estimated_cost_saved_usd, status, rationale_json, created_at "
                    "FROM optimization_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [
                    {
                        "run_id": r[0], "request_id": r[1], "model": r[2], "provider": r[3],
                        "original_tokens": r[4], "optimized_tokens": r[5], "tokens_saved": r[6],
                        "original_latency_ms": r[7], "optimized_latency_ms": r[8],
                        "estimated_cost_saved_usd": r[9], "status": r[10],
                        "rationale": json.loads(r[11]) if r[11] else [], "created_at": r[12],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list optimization runs.") from exc

    def save_agent_run(self, run: Dict[str, Any]) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO agent_runs "
                    "(run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(run_id) DO NOTHING",
                    (
                        run["run_id"],
                        run["agent_id"],
                        run["task_id"],
                        run.get("user_id"),
                        run["model"],
                        run["status"],
                        run["progress"],
                        run["task_summary"],
                        json.dumps(run.get("result", {})),
                        run["created_at"],
                    ),
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise LedgerError("Failed to save agent run.") from exc

    def list_agent_runs(self, *, user_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            try:
                if user_id is not None:
                    rows = self._conn.execute(
                        "SELECT run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at "
                        "FROM agent_runs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                        (user_id, limit),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at "
                        "FROM agent_runs ORDER BY created_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [
                    {
                        "run_id": r[0], "agent_id": r[1], "task_id": r[2], "user_id": r[3],
                        "model": r[4], "status": r[5], "progress": r[6],
                        "task_summary": r[7], "result": json.loads(r[8]) if r[8] else {}, "created_at": r[9],
                    }
                    for r in rows
                ]
            except sqlite3.Error as exc:
                raise LedgerError("Failed to list agent runs.") from exc

    def ping(self) -> bool:
        with self._lock:
            try:
                self._conn.execute("SELECT 1").fetchone()
                return True
            except sqlite3.Error:
                return False

    # ------------------------------------------------------------------
    # Application-managed users (AUTH_MODE=local)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_user(row: Any) -> Dict[str, Any]:
        return {
            "user_id": row[0],
            "username": row[1],
            "email": row[2],
            "password_hash": row[3],
            "role": row[4],
            "google_sub": row[5],
            "email_verified": bool(row[6]),
            "created_at": row[7],
        }

    def create_user(
        self,
        *,
        user_id: str,
        username: str,
        email: Optional[str],
        password_hash: str,
        role: str = "user",
        google_sub: Optional[str] = None,
        email_verified: bool = False,
    ) -> Dict[str, Any]:
        norm_username = username.strip().lower()
        norm_email = email.strip().lower() if email and email.strip() else None
        norm_sub = google_sub.strip() if google_sub and google_sub.strip() else None
        verified_int = 1 if email_verified else 0
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO users (
                        user_id, username, email, password_hash, role,
                        google_sub, email_verified, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        norm_username,
                        norm_email,
                        password_hash,
                        role,
                        norm_sub,
                        verified_int,
                        created_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateUserError("Username or linked Google account already exists.") from exc
            except sqlite3.Error as exc:
                raise LedgerError("Failed to create user.") from exc
        return {
            "user_id": user_id,
            "username": norm_username,
            "email": norm_email,
            "role": role,
            "google_sub": norm_sub,
            "email_verified": bool(verified_int),
            "created_at": created_at,
        }

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        norm_username = username.strip().lower()
        with self._lock:
            try:
                row = self._conn.execute(
                    """
                    SELECT user_id, username, email, password_hash, role,
                           google_sub, email_verified, created_at
                    FROM users WHERE username = ?
                    """,
                    (norm_username,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise LedgerError("Failed to query user.") from exc
        return self._row_to_user(row) if row is not None else None

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                row = self._conn.execute(
                    """
                    SELECT user_id, username, email, password_hash, role,
                           google_sub, email_verified, created_at
                    FROM users WHERE user_id = ?
                    """,
                    (user_id,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise LedgerError("Failed to query user.") from exc
        return self._row_to_user(row) if row is not None else None

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        norm_email = email.strip().lower()
        if not norm_email:
            return None
        with self._lock:
            try:
                row = self._conn.execute(
                    """
                    SELECT user_id, username, email, password_hash, role,
                           google_sub, email_verified, created_at
                    FROM users WHERE LOWER(email) = ?
                    """,
                    (norm_email,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise LedgerError("Failed to query user by email.") from exc
        return self._row_to_user(row) if row is not None else None

    def get_user_by_google_sub(self, google_sub: str) -> Optional[Dict[str, Any]]:
        norm_sub = google_sub.strip()
        if not norm_sub:
            return None
        with self._lock:
            try:
                row = self._conn.execute(
                    """
                    SELECT user_id, username, email, password_hash, role,
                           google_sub, email_verified, created_at
                    FROM users WHERE google_sub = ?
                    """,
                    (norm_sub,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise LedgerError("Failed to query user by Google subject.") from exc
        return self._row_to_user(row) if row is not None else None

    def link_google_account(
        self,
        *,
        user_id: str,
        google_sub: str,
        email: str,
        email_verified: bool = True,
    ) -> Dict[str, Any]:
        norm_sub = google_sub.strip()
        norm_email = email.strip().lower()
        verified_int = 1 if email_verified else 0
        with self._lock:
            try:
                cur = self._conn.execute(
                    """
                    UPDATE users
                    SET google_sub = ?, email = ?, email_verified = ?
                    WHERE user_id = ?
                    """,
                    (norm_sub, norm_email, verified_int, user_id),
                )
                if cur.rowcount == 0:
                    raise LedgerError("User account not found for Google linking.")
                row = self._conn.execute(
                    """
                    SELECT user_id, username, email, password_hash, role,
                           google_sub, email_verified, created_at
                    FROM users WHERE user_id = ?
                    """,
                    (user_id,),
                ).fetchone()
            except sqlite3.IntegrityError as exc:
                raise DuplicateUserError("Google account is already linked to another user.") from exc
            except sqlite3.Error as exc:
                raise LedgerError("Failed to link Google account.") from exc
        if row is None:
            raise LedgerError("User account not found after Google linking.")
        return self._row_to_user(row)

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


def create_ledger(db_path: str = ":memory:", database_url: str = "") -> Any:
    """
    Create the configured ledger backend:
    - PostgreSQL (`PostgresLedgerDB`) when `database_url` is configured.
    - SQLite (`LedgerDB`) otherwise (local dev and tests).
    """
    cleaned_url = (database_url or "").strip()
    if cleaned_url:
        from app.gateway.postgres_persistence import PostgresLedgerDB

        return PostgresLedgerDB(cleaned_url)
    return LedgerDB(db_path)
