"""
PostgreSQL persistent ledger for TOKENFUSE (Render / production).

Implements the exact same interface as SQLite `LedgerDB` so all gateway,
analytics, budget, loop-detection, protection, alert, comparison, and agent
modules work identically on PostgreSQL without changing caller logic.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from app.gateway.persistence import DuplicateUserError, LedgerError
from app.gateway.tracker import RequestStatus, UsageRecord
from app.logging_config import get_logger

logger = get_logger(__name__)

_PG_DDL = """
CREATE TABLE IF NOT EXISTS users (
    user_id              TEXT    PRIMARY KEY,
    username             TEXT    UNIQUE NOT NULL,
    email                TEXT,
    password_hash        TEXT    NOT NULL,
    role                 TEXT    NOT NULL DEFAULT 'user',
    google_sub           TEXT,
    email_verified       INTEGER NOT NULL DEFAULT 0,
    created_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_ledger (
    request_id           TEXT    PRIMARY KEY,
    model                TEXT    NOT NULL,
    provider             TEXT    NOT NULL,
    started_at           TEXT    NOT NULL,
    duration_ms          DOUBLE PRECISION NOT NULL,
    prompt_tokens        INTEGER NOT NULL,
    completion_tokens    INTEGER NOT NULL,
    total_tokens         INTEGER NOT NULL,
    tokens_are_estimated INTEGER NOT NULL,
    status               TEXT    NOT NULL,
    error_detail         TEXT,
    language             TEXT    NOT NULL DEFAULT 'unknown',
    user_id              TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS user_budgets (
    user_id              TEXT    PRIMARY KEY,
    request_token_limit  INTEGER NOT NULL,
    task_token_limit     INTEGER NOT NULL,
    agent_token_limit    INTEGER NOT NULL,
    global_token_limit   INTEGER NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_config (
    id                   INTEGER PRIMARY KEY CHECK (id = 1),
    request_token_limit  INTEGER NOT NULL,
    task_token_limit     INTEGER NOT NULL,
    agent_token_limit    INTEGER NOT NULL,
    global_token_limit   INTEGER NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_history (
    event_id             TEXT    PRIMARY KEY,
    event_type           TEXT    NOT NULL,
    scope                TEXT    NOT NULL,
    consumed_tokens      INTEGER NOT NULL,
    limit_tokens         INTEGER NOT NULL,
    utilization_pct      DOUBLE PRECISION NOT NULL,
    detail               TEXT    NOT NULL,
    created_at           TEXT    NOT NULL,
    user_id              TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS pricing_config (
    model                TEXT    PRIMARY KEY,
    provider             TEXT    NOT NULL,
    input_per_million    TEXT    NOT NULL,
    output_per_million   TEXT    NOT NULL,
    currency             TEXT    NOT NULL,
    is_simulated         INTEGER NOT NULL,
    label                TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS loop_config (
    id                   INTEGER PRIMARY KEY CHECK (id = 1),
    threshold            INTEGER NOT NULL,
    window_seconds       INTEGER NOT NULL,
    failure_threshold    INTEGER NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS loop_events (
    event_id             TEXT    PRIMARY KEY,
    signature_hash       TEXT    NOT NULL,
    action_id            TEXT    NOT NULL,
    outcome              TEXT    NOT NULL,
    model                TEXT    NOT NULL,
    provider             TEXT    NOT NULL,
    agent_id             TEXT    NOT NULL,
    task_id              TEXT    NOT NULL,
    repetition_count     INTEGER NOT NULL,
    confidence           DOUBLE PRECISION NOT NULL,
    severity             TEXT    NOT NULL,
    status               TEXT    NOT NULL,
    reason               TEXT    NOT NULL,
    recommended_action   TEXT    NOT NULL,
    evidence_json        TEXT    NOT NULL,
    detected_at          TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL,
    user_id              TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS protection_config (
    id                        INTEGER PRIMARY KEY CHECK (id = 1),
    enabled                   INTEGER NOT NULL,
    max_requests_per_minute   INTEGER NOT NULL,
    max_tokens_per_request    INTEGER NOT NULL,
    abnormal_spike_multiplier DOUBLE PRECISION NOT NULL,
    updated_at                TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS protection_events (
    event_id             TEXT    PRIMARY KEY,
    request_id           TEXT    NOT NULL,
    policy               TEXT    NOT NULL,
    action               TEXT    NOT NULL,
    severity             TEXT    NOT NULL,
    model                TEXT    NOT NULL,
    provider             TEXT    NOT NULL,
    agent_id             TEXT    NOT NULL,
    task_id              TEXT    NOT NULL,
    reason               TEXT    NOT NULL,
    created_at           TEXT    NOT NULL,
    user_id              TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS system_alerts (
    alert_id             TEXT    PRIMARY KEY,
    dedup_key            TEXT    NOT NULL UNIQUE,
    category             TEXT    NOT NULL,
    severity             TEXT    NOT NULL,
    title                TEXT    NOT NULL,
    description          TEXT    NOT NULL,
    source               TEXT    NOT NULL,
    is_read              INTEGER NOT NULL,
    acknowledged         INTEGER NOT NULL,
    occurrence_count     INTEGER NOT NULL,
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL,
    user_id              TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS optimization_runs (
    run_id                    TEXT    PRIMARY KEY,
    request_id                TEXT    NOT NULL,
    model                     TEXT    NOT NULL,
    provider                  TEXT    NOT NULL,
    original_tokens           INTEGER NOT NULL,
    optimized_tokens          INTEGER NOT NULL,
    tokens_saved              INTEGER NOT NULL,
    original_latency_ms       DOUBLE PRECISION NOT NULL,
    optimized_latency_ms      DOUBLE PRECISION NOT NULL,
    estimated_cost_saved_usd  TEXT    NOT NULL,
    status                    TEXT    NOT NULL,
    rationale_json            TEXT    NOT NULL,
    created_at                TEXT    NOT NULL,
    user_id                   TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS agent_runs (
    run_id               TEXT    PRIMARY KEY,
    agent_id             TEXT    NOT NULL,
    task_id              TEXT    NOT NULL,
    user_id              TEXT    DEFAULT NULL,
    model                TEXT    NOT NULL,
    status               TEXT    NOT NULL,
    progress             DOUBLE PRECISION NOT NULL,
    task_summary         TEXT    NOT NULL,
    result_json          TEXT    NOT NULL,
    created_at           TEXT    NOT NULL
);
"""


def _normalize_pg_url(url: str) -> str:
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    lowered = cleaned.lower()
    if cleaned and "sslmode=" not in lowered:
        is_local = any(
            host in lowered
            for host in ("@localhost", "@127.0.0.1", "://localhost", "://127.0.0.1")
        )
        if not is_local:
            sep = "&" if "?" in cleaned else "?"
            cleaned = f"{cleaned}{sep}sslmode=require"
    return cleaned


def _row_to_record(row: tuple) -> UsageRecord:
    (
        request_id,
        model,
        provider,
        started_at_str,
        duration_ms,
        prompt_tokens,
        completion_tokens,
        total_tokens,
        tokens_are_estimated_int,
        status_str,
        error_detail,
        language,
        user_id,
    ) = row
    started_at = datetime.fromisoformat(started_at_str)
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return UsageRecord(
        request_id=request_id,
        model=model,
        provider=provider,
        started_at=started_at,
        duration_ms=float(duration_ms),
        prompt_tokens=int(prompt_tokens),
        completion_tokens=int(completion_tokens),
        total_tokens=int(total_tokens),
        tokens_are_estimated=bool(tokens_are_estimated_int),
        status=RequestStatus(status_str),
        error_detail=error_detail,
        language=language or "unknown",
        user_id=user_id,
    )


class PostgresLedgerDB:
    """Thread-safe PostgreSQL-backed ledger implementing the LedgerDB contract."""

    def __init__(
        self,
        database_url: str,
        *,
        connect_fn: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._dsn = _normalize_pg_url(database_url)
        self._lock = threading.Lock()
        self._connect_fn = connect_fn
        self._conn = self._open_connection()
        self._init_schema()

    def _open_connection(self) -> Any:
        try:
            if self._connect_fn is not None:
                return self._connect_fn(self._dsn)
            import psycopg

            return psycopg.connect(self._dsn, autocommit=False, connect_timeout=10)
        except Exception as exc:
            logger.error("postgres_connect_failed error=%s", type(exc).__name__)
            raise LedgerError("Failed to connect to PostgreSQL database.") from exc

    def _ensure_connection(self) -> Any:
        if self._conn is None or getattr(self._conn, "closed", False):
            self._conn = self._open_connection()
        return self._conn

    def _discard_connection(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _init_schema(self) -> None:
        with self._lock:
            try:
                conn = self._ensure_connection()
                with conn.cursor() as cur:
                    for stmt in (s.strip() for s in _PG_DDL.split(";") if s.strip()):
                        cur.execute(stmt)
                    for tbl in (
                        "usage_ledger",
                        "budget_history",
                        "loop_events",
                        "protection_events",
                        "system_alerts",
                        "optimization_runs",
                    ):
                        cur.execute(
                            f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS user_id TEXT DEFAULT NULL"
                        )
                    cur.execute(
                        "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub TEXT DEFAULT NULL"
                    )
                    cur.execute(
                        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified INTEGER NOT NULL DEFAULT 0"
                    )
                    cur.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub "
                        "ON users (google_sub) WHERE google_sub IS NOT NULL"
                    )
                conn.commit()
                logger.info("postgres_ledger_initialized")
            except Exception as exc:
                if self._conn is not None:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass
                logger.error("postgres_schema_init_failed error=%s", type(exc).__name__)
                raise LedgerError("Failed to initialize PostgreSQL schema.") from exc

    def ping(self) -> bool:
        with self._lock:
            try:
                conn = self._ensure_connection()
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
                return True
            except Exception:
                return False

    def _run_write(self, sql: str, params: tuple = (), *, duplicate_exc: bool = False) -> int:
        with self._lock:
            for attempt in range(2):
                try:
                    conn = self._ensure_connection()
                    with conn.cursor() as cur:
                        cur.execute(sql, params)
                        rowcount = cur.rowcount or 0
                    conn.commit()
                    return rowcount
                except Exception as exc:
                    if self._conn is not None:
                        try:
                            self._conn.rollback()
                        except Exception:
                            pass
                    is_integrity = "Integrity" in type(exc).__name__ or "UniqueViolation" in type(exc).__name__
                    if duplicate_exc and is_integrity:
                        raise DuplicateUserError("Username already exists.") from exc
                    if attempt == 0 and not is_integrity:
                        self._discard_connection()
                        continue
                    raise LedgerError("PostgreSQL write failed.") from exc
            raise LedgerError("PostgreSQL write failed.")

    def _run_query(self, sql: str, params: tuple = (), *, fetchone: bool = False) -> Any:
        with self._lock:
            for attempt in range(2):
                try:
                    conn = self._ensure_connection()
                    with conn.cursor() as cur:
                        cur.execute(sql, params)
                        return cur.fetchone() if fetchone else cur.fetchall()
                except Exception as exc:
                    if self._conn is not None:
                        try:
                            self._conn.rollback()
                        except Exception:
                            pass
                    if attempt == 0:
                        self._discard_connection()
                        continue
                    raise LedgerError("PostgreSQL query failed.") from exc
            raise LedgerError("PostgreSQL query failed.")

    def save(self, record: UsageRecord) -> None:
        self._run_write(
            """
            INSERT INTO usage_ledger (
                request_id, model, provider, started_at, duration_ms,
                prompt_tokens, completion_tokens, total_tokens,
                tokens_are_estimated, status, error_detail, language, user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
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
            ),
        )

    def load_all(self) -> List[UsageRecord]:
        rows = self._run_query(
            """
            SELECT request_id, model, provider, started_at, duration_ms,
                   prompt_tokens, completion_tokens, total_tokens,
                   tokens_are_estimated, status, error_detail, language, user_id
            FROM usage_ledger ORDER BY started_at
            """
        )
        return [_row_to_record(r) for r in rows]

    def load_one(self, request_id: str) -> Optional[UsageRecord]:
        row = self._run_query(
            """
            SELECT request_id, model, provider, started_at, duration_ms,
                   prompt_tokens, completion_tokens, total_tokens,
                   tokens_are_estimated, status, error_detail, language, user_id
            FROM usage_ledger WHERE request_id = %s
            """,
            (request_id,),
            fetchone=True,
        )
        return _row_to_record(row) if row else None

    def count(self) -> int:
        row = self._run_query("SELECT COUNT(*) FROM usage_ledger", fetchone=True)
        return int(row[0]) if row else 0

    def get_budget_config(self) -> Optional[Dict[str, Any]]:
        row = self._run_query(
            "SELECT request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at "
            "FROM budget_config WHERE id = 1",
            fetchone=True,
        )
        if not row:
            return None
        return {
            "request_token_limit": row[0],
            "task_token_limit": row[1],
            "agent_token_limit": row[2],
            "global_token_limit": row[3],
            "updated_at": row[4],
        }

    def save_budget_config(
        self,
        *,
        request_token_limit: int,
        task_token_limit: int,
        agent_token_limit: int,
        global_token_limit: int,
        updated_at: str,
    ) -> None:
        self._run_write(
            """
            INSERT INTO budget_config (id, request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at)
            VALUES (1, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                request_token_limit = EXCLUDED.request_token_limit,
                task_token_limit = EXCLUDED.task_token_limit,
                agent_token_limit = EXCLUDED.agent_token_limit,
                global_token_limit = EXCLUDED.global_token_limit,
                updated_at = EXCLUDED.updated_at
            """,
            (request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at),
        )

    def get_user_budget_config(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = self._run_query(
            "SELECT request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at "
            "FROM user_budgets WHERE user_id = %s",
            (user_id,),
            fetchone=True,
        )
        if not row:
            return None
        return {
            "request_token_limit": row[0],
            "task_token_limit": row[1],
            "agent_token_limit": row[2],
            "global_token_limit": row[3],
            "updated_at": row[4],
        }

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
        self._run_write(
            """
            INSERT INTO user_budgets (user_id, request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE SET
                request_token_limit = EXCLUDED.request_token_limit,
                task_token_limit = EXCLUDED.task_token_limit,
                agent_token_limit = EXCLUDED.agent_token_limit,
                global_token_limit = EXCLUDED.global_token_limit,
                updated_at = EXCLUDED.updated_at
            """,
            (user_id, request_token_limit, task_token_limit, agent_token_limit, global_token_limit, updated_at),
        )

    def save_budget_history(self, entry: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO budget_history (event_id, event_type, scope, consumed_tokens, limit_tokens, utilization_pct, detail, created_at, user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id) DO NOTHING
            """,
            (
                entry["event_id"],
                entry["event_type"],
                entry["scope"],
                entry["consumed_tokens"],
                entry["limit_tokens"],
                entry["utilization_pct"],
                entry["detail"],
                entry["created_at"],
                entry.get("user_id"),
            ),
        )

    def list_budget_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._run_query(
            "SELECT event_id, event_type, scope, consumed_tokens, limit_tokens, utilization_pct, detail, created_at "
            "FROM budget_history ORDER BY created_at DESC LIMIT %s",
            (limit,),
        )
        return [
            {
                "event_id": r[0],
                "event_type": r[1],
                "scope": r[2],
                "consumed_tokens": r[3],
                "limit_tokens": r[4],
                "utilization_pct": r[5],
                "detail": r[6],
                "created_at": r[7],
            }
            for r in rows
        ]

    def save_pricing_entry(self, entry: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO pricing_config (model, provider, input_per_million, output_per_million, currency, is_simulated, label, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (model) DO UPDATE SET
                provider = EXCLUDED.provider,
                input_per_million = EXCLUDED.input_per_million,
                output_per_million = EXCLUDED.output_per_million,
                currency = EXCLUDED.currency,
                is_simulated = EXCLUDED.is_simulated,
                label = EXCLUDED.label,
                updated_at = EXCLUDED.updated_at
            """,
            (
                entry["model"],
                entry["provider"],
                entry["input_per_million"],
                entry["output_per_million"],
                entry.get("currency", "USD"),
                1 if entry.get("is_simulated") else 0,
                entry.get("label", "Configured rate"),
                entry["updated_at"],
            ),
        )

    def list_pricing_entries(self) -> List[Dict[str, Any]]:
        rows = self._run_query(
            "SELECT model, provider, input_per_million, output_per_million, currency, is_simulated, label, updated_at "
            "FROM pricing_config ORDER BY model"
        )
        return [
            {
                "model": r[0],
                "provider": r[1],
                "input_per_million": r[2],
                "output_per_million": r[3],
                "currency": r[4],
                "is_simulated": bool(r[5]),
                "label": r[6],
                "updated_at": r[7],
            }
            for r in rows
        ]

    def get_loop_config(self) -> Optional[Dict[str, Any]]:
        row = self._run_query(
            "SELECT threshold, window_seconds, failure_threshold, updated_at FROM loop_config WHERE id = 1",
            fetchone=True,
        )
        if not row:
            return None
        return {"threshold": row[0], "window_seconds": row[1], "failure_threshold": row[2], "updated_at": row[3]}

    def save_loop_config(self, *, threshold: int, window_seconds: int, failure_threshold: int, updated_at: str) -> None:
        self._run_write(
            """
            INSERT INTO loop_config (id, threshold, window_seconds, failure_threshold, updated_at)
            VALUES (1, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                threshold = EXCLUDED.threshold,
                window_seconds = EXCLUDED.window_seconds,
                failure_threshold = EXCLUDED.failure_threshold,
                updated_at = EXCLUDED.updated_at
            """,
            (threshold, window_seconds, failure_threshold, updated_at),
        )

    def save_loop_event(self, event: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO loop_events (
                event_id, signature_hash, action_id, outcome, model, provider,
                agent_id, task_id, repetition_count, confidence, severity,
                status, reason, recommended_action, evidence_json, detected_at, updated_at, user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id) DO NOTHING
            """,
            (
                event["event_id"],
                event["signature_hash"],
                event["action_id"],
                event["outcome"],
                event["model"],
                event["provider"],
                event["agent_id"],
                event["task_id"],
                event["repetition_count"],
                event["confidence"],
                event["severity"],
                event["status"],
                event["reason"],
                event["recommended_action"],
                json.dumps(event.get("evidence", [])),
                event["detected_at"],
                event["updated_at"],
                event.get("user_id"),
            ),
        )

    def list_loop_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._run_query(
            """
            SELECT event_id, signature_hash, action_id, outcome, model, provider,
                   agent_id, task_id, repetition_count, confidence, severity,
                   status, reason, recommended_action, evidence_json, detected_at, updated_at
            FROM loop_events ORDER BY detected_at DESC LIMIT %s
            """,
            (limit,),
        )
        return [
            {
                "event_id": r[0],
                "signature_hash": r[1],
                "action_id": r[2],
                "outcome": r[3],
                "model": r[4],
                "provider": r[5],
                "agent_id": r[6],
                "task_id": r[7],
                "repetition_count": r[8],
                "confidence": r[9],
                "severity": r[10],
                "status": r[11],
                "reason": r[12],
                "recommended_action": r[13],
                "evidence": json.loads(r[14]) if r[14] else {},
                "detected_at": r[15],
                "updated_at": r[16],
            }
            for r in rows
        ]

    def get_loop_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        r = self._run_query(
            """
            SELECT event_id, signature_hash, action_id, outcome, model, provider,
                   agent_id, task_id, repetition_count, confidence, severity,
                   status, reason, recommended_action, evidence_json, detected_at, updated_at
            FROM loop_events WHERE event_id = %s
            """,
            (event_id,),
            fetchone=True,
        )
        if not r:
            return None
        return {
            "event_id": r[0],
            "signature_hash": r[1],
            "action_id": r[2],
            "outcome": r[3],
            "model": r[4],
            "provider": r[5],
            "agent_id": r[6],
            "task_id": r[7],
            "repetition_count": r[8],
            "confidence": r[9],
            "severity": r[10],
            "status": r[11],
            "reason": r[12],
            "recommended_action": r[13],
            "evidence": json.loads(r[14]) if r[14] else {},
            "detected_at": r[15],
            "updated_at": r[16],
        }

    def update_loop_status(self, event_id: str, status: str, updated_at: str) -> bool:
        return self._run_write(
            "UPDATE loop_events SET status = %s, updated_at = %s WHERE event_id = %s",
            (status, updated_at, event_id),
        ) > 0

    def get_protection_config(self) -> Optional[Dict[str, Any]]:
        row = self._run_query(
            "SELECT enabled, max_requests_per_minute, max_tokens_per_request, abnormal_spike_multiplier, updated_at "
            "FROM protection_config WHERE id = 1",
            fetchone=True,
        )
        if not row:
            return None
        return {
            "enabled": bool(row[0]),
            "max_requests_per_minute": row[1],
            "max_tokens_per_request": row[2],
            "abnormal_spike_multiplier": row[3],
            "updated_at": row[4],
        }

    def save_protection_config(
        self,
        *,
        enabled: bool,
        max_requests_per_minute: int,
        max_tokens_per_request: int,
        abnormal_spike_multiplier: float,
        updated_at: str,
    ) -> None:
        self._run_write(
            """
            INSERT INTO protection_config (id, enabled, max_requests_per_minute, max_tokens_per_request, abnormal_spike_multiplier, updated_at)
            VALUES (1, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                enabled = EXCLUDED.enabled,
                max_requests_per_minute = EXCLUDED.max_requests_per_minute,
                max_tokens_per_request = EXCLUDED.max_tokens_per_request,
                abnormal_spike_multiplier = EXCLUDED.abnormal_spike_multiplier,
                updated_at = EXCLUDED.updated_at
            """,
            (1 if enabled else 0, max_requests_per_minute, max_tokens_per_request, abnormal_spike_multiplier, updated_at),
        )

    def save_protection_event(self, event: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO protection_events (event_id, request_id, policy, action, severity, model, provider, agent_id, task_id, reason, created_at, user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id) DO NOTHING
            """,
            (
                event["event_id"],
                event["request_id"],
                event["policy"],
                event["action"],
                event["severity"],
                event["model"],
                event["provider"],
                event["agent_id"],
                event["task_id"],
                event["reason"],
                event["created_at"],
                event.get("user_id"),
            ),
        )

    def list_protection_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._run_query(
            "SELECT event_id, request_id, policy, action, severity, model, provider, agent_id, task_id, reason, created_at "
            "FROM protection_events ORDER BY created_at DESC LIMIT %s",
            (limit,),
        )
        return [
            {
                "event_id": r[0],
                "request_id": r[1],
                "policy": r[2],
                "action": r[3],
                "severity": r[4],
                "model": r[5],
                "provider": r[6],
                "agent_id": r[7],
                "task_id": r[8],
                "reason": r[9],
                "created_at": r[10],
            }
            for r in rows
        ]

    def upsert_alert(self, alert: Dict[str, Any]) -> Dict[str, Any]:
        self._run_write(
            """
            INSERT INTO system_alerts (
                alert_id, dedup_key, category, severity, title, description,
                source, is_read, acknowledged, occurrence_count, created_at, updated_at, user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (dedup_key) DO UPDATE SET
                severity = EXCLUDED.severity,
                description = EXCLUDED.description,
                is_read = 0,
                occurrence_count = system_alerts.occurrence_count + 1,
                updated_at = EXCLUDED.updated_at
            """,
            (
                alert["alert_id"],
                alert["dedup_key"],
                alert["category"],
                alert["severity"],
                alert["title"],
                alert["description"],
                alert["source"],
                1 if alert.get("read") else 0,
                1 if alert.get("acknowledged") else 0,
                alert.get("occurrence_count", 1),
                alert["created_at"],
                alert["updated_at"],
                alert.get("user_id"),
            ),
        )
        row = self._run_query(
            "SELECT alert_id, dedup_key, category, severity, title, description, source, is_read, acknowledged, occurrence_count, created_at, updated_at "
            "FROM system_alerts WHERE dedup_key = %s",
            (alert["dedup_key"],),
            fetchone=True,
        )
        return {
            "alert_id": row[0],
            "dedup_key": row[1],
            "category": row[2],
            "severity": row[3],
            "title": row[4],
            "description": row[5],
            "source": row[6],
            "read": bool(row[7]),
            "acknowledged": bool(row[8]),
            "occurrence_count": row[9],
            "created_at": row[10],
            "updated_at": row[11],
        }

    def list_alerts(self, limit: int = 200) -> List[Dict[str, Any]]:
        rows = self._run_query(
            "SELECT alert_id, dedup_key, category, severity, title, description, source, is_read, acknowledged, occurrence_count, created_at, updated_at "
            "FROM system_alerts ORDER BY updated_at DESC LIMIT %s",
            (limit,),
        )
        return [
            {
                "alert_id": r[0],
                "dedup_key": r[1],
                "category": r[2],
                "severity": r[3],
                "title": r[4],
                "description": r[5],
                "source": r[6],
                "read": bool(r[7]),
                "acknowledged": bool(r[8]),
                "occurrence_count": r[9],
                "created_at": r[10],
                "updated_at": r[11],
            }
            for r in rows
        ]

    def update_alert(self, *, alert_id: str, read: Optional[bool], acknowledged: Optional[bool], updated_at: str) -> bool:
        sets = ["updated_at = %s"]
        params: List[Any] = [updated_at]
        if read is not None:
            sets.append("is_read = %s")
            params.append(1 if read else 0)
        if acknowledged is not None:
            sets.append("acknowledged = %s")
            params.append(1 if acknowledged else 0)
        params.append(alert_id)
        return self._run_write(f"UPDATE system_alerts SET {', '.join(sets)} WHERE alert_id = %s", tuple(params)) > 0

    def mark_all_alerts_read(self, updated_at: str) -> int:
        return self._run_write("UPDATE system_alerts SET is_read = 1, updated_at = %s WHERE is_read = 0", (updated_at,))

    def save_optimization_run(self, run: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO optimization_runs (
                run_id, request_id, model, provider, original_tokens, optimized_tokens,
                tokens_saved, original_latency_ms, optimized_latency_ms,
                estimated_cost_saved_usd, status, rationale_json, created_at, user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id) DO NOTHING
            """,
            (
                run["run_id"],
                run["request_id"],
                run["model"],
                run["provider"],
                run["original_tokens"],
                run["optimized_tokens"],
                run["tokens_saved"],
                run["original_latency_ms"],
                run["optimized_latency_ms"],
                run["estimated_cost_saved_usd"],
                run["status"],
                json.dumps(run.get("rationale", [])),
                run["created_at"],
                run.get("user_id"),
            ),
        )

    def list_optimization_runs(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._run_query(
            """
            SELECT run_id, request_id, model, provider, original_tokens, optimized_tokens,
                   tokens_saved, original_latency_ms, optimized_latency_ms,
                   estimated_cost_saved_usd, status, rationale_json, created_at
            FROM optimization_runs ORDER BY created_at DESC LIMIT %s
            """,
            (limit,),
        )
        return [
            {
                "run_id": r[0],
                "request_id": r[1],
                "model": r[2],
                "provider": r[3],
                "original_tokens": r[4],
                "optimized_tokens": r[5],
                "tokens_saved": r[6],
                "original_latency_ms": r[7],
                "optimized_latency_ms": r[8],
                "estimated_cost_saved_usd": r[9],
                "status": r[10],
                "rationale": json.loads(r[11] or "[]"),
                "created_at": r[12],
            }
            for r in rows
        ]

    def save_agent_run(self, run: Dict[str, Any]) -> None:
        self._run_write(
            """
            INSERT INTO agent_runs (run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id) DO NOTHING
            """,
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

    def list_agent_runs(self, *, user_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        if user_id is not None:
            rows = self._run_query(
                "SELECT run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at "
                "FROM agent_runs WHERE user_id = %s ORDER BY created_at DESC LIMIT %s",
                (user_id, limit),
            )
        else:
            rows = self._run_query(
                "SELECT run_id, agent_id, task_id, user_id, model, status, progress, task_summary, result_json, created_at "
                "FROM agent_runs ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
        return [
            {
                "run_id": r[0],
                "agent_id": r[1],
                "task_id": r[2],
                "user_id": r[3],
                "model": r[4],
                "status": r[5],
                "progress": r[6],
                "task_summary": r[7],
                "result": json.loads(r[8] or "{}"),
                "created_at": r[9],
            }
            for r in rows
        ]

    @staticmethod
    def _row_to_user(r: Any) -> Dict[str, Any]:
        return {
            "user_id": r[0],
            "username": r[1],
            "email": r[2],
            "password_hash": r[3],
            "role": r[4],
            "google_sub": r[5],
            "email_verified": bool(r[6]),
            "created_at": r[7],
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
        self._run_write(
            """
            INSERT INTO users (
                user_id, username, email, password_hash, role,
                google_sub, email_verified, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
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
            duplicate_exc=True,
        )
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
        rows = self._run_query(
            """
            SELECT user_id, username, email, password_hash, role,
                   google_sub, email_verified, created_at
            FROM users WHERE username = %s
            """,
            (norm_username,),
        )
        return self._row_to_user(rows[0]) if rows else None

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        rows = self._run_query(
            """
            SELECT user_id, username, email, password_hash, role,
                   google_sub, email_verified, created_at
            FROM users WHERE user_id = %s
            """,
            (user_id,),
        )
        return self._row_to_user(rows[0]) if rows else None

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        norm_email = email.strip().lower()
        if not norm_email:
            return None
        rows = self._run_query(
            """
            SELECT user_id, username, email, password_hash, role,
                   google_sub, email_verified, created_at
            FROM users WHERE LOWER(email) = %s
            """,
            (norm_email,),
        )
        return self._row_to_user(rows[0]) if rows else None

    def get_user_by_google_sub(self, google_sub: str) -> Optional[Dict[str, Any]]:
        norm_sub = google_sub.strip()
        if not norm_sub:
            return None
        rows = self._run_query(
            """
            SELECT user_id, username, email, password_hash, role,
                   google_sub, email_verified, created_at
            FROM users WHERE google_sub = %s
            """,
            (norm_sub,),
        )
        return self._row_to_user(rows[0]) if rows else None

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
        self._run_write(
            """
            UPDATE users
            SET google_sub = %s, email = %s, email_verified = %s
            WHERE user_id = %s
            """,
            (norm_sub, norm_email, verified_int, user_id),
            duplicate_exc=True,
        )
        user = self.get_user_by_id(user_id)
        if user is None:
            raise LedgerError("User account not found after Google linking.")
        return user

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def __enter__(self) -> "PostgresLedgerDB":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
