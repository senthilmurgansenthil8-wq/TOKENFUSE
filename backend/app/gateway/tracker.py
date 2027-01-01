"""
Token usage tracker for the TOKENFUSE Runtime Gateway.

Design goals
------------
* Capture a complete, structured record for every request that passes
  through the gateway — successes and failures alike.
* Keep the structure flat and serialisable so it can be written to a
  database, emitted as a log event, or exported to a metrics system
  without transformation in a later milestone.
* Never store prompt text, API keys, user data or any PII.
* Label Mock provider token counts explicitly as estimates so dashboards
  can distinguish them from exact counts returned by real LLMs.

Milestone 2 scope
-----------------
* UsageRecord dataclass — the canonical per-request record.
* UsageStore           — a thread-safe in-process store (list + lock).
* record()             — creates and persists a UsageRecord.
* Convenience accessors: all_records(), count(), last().

Milestone 4 addition
--------------------
* UsageStore accepts an optional LedgerDB instance.  When supplied,
  record() writes to both the in-memory list and the SQLite ledger.
  The in-memory interface (all_records / count / last / clear) is
  unchanged — no callers need updating.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    # Import only for type hints — avoids a circular import at runtime
    # because persistence.py imports from tracker.py.
    from app.gateway.persistence import LedgerDB


# ---------------------------------------------------------------------------
# RequestStatus
# ---------------------------------------------------------------------------

class RequestStatus(str, Enum):
    """Terminal state of a gateway request."""
    SUCCESS = "success"
    PROVIDER_ERROR = "provider_error"
    UNSUPPORTED_MODEL = "unsupported_model"
    BUDGET_EXCEEDED = "budget_exceeded"


# ---------------------------------------------------------------------------
# UsageRecord
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UsageRecord:
    """
    Immutable record of a single request passing through the gateway.

    All fields are plain Python scalars or enums so the record can be
    serialised to JSON / SQL without further transformation.

    Token count notes
    -----------------
    * ``tokens_are_estimated`` is True when the mock provider is used.
      Mock counts are word-based approximations (1 token ≈ 1 word), not
      output from a real tokeniser.
    * When a real LLM provider is added, it must set
      ``tokens_are_estimated=False`` and return exact counts.
    """

    # Identity
    request_id: str
    model: str
    provider: str

    # Timing  (UTC, ISO-8601 compatible)
    started_at: datetime
    duration_ms: float          # wall-clock time from dispatch entry to exit

    # Token counts
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    tokens_are_estimated: bool  # True → mock word-count, False → exact

    # Outcome
    status: RequestStatus
    error_detail: Optional[str] = field(default=None)   # None on SUCCESS
    language: str = field(default="unknown")
    user_id: Optional[str] = field(default=None)

    def as_dict(self) -> dict:
        """Return a plain dict suitable for logging or future DB insertion."""
        return {
            "request_id":          self.request_id,
            "model":               self.model,
            "provider":            self.provider,
            "started_at":          self.started_at.isoformat(),
            "duration_ms":         round(self.duration_ms, 3),
            "prompt_tokens":       self.prompt_tokens,
            "completion_tokens":   self.completion_tokens,
            "total_tokens":        self.total_tokens,
            "tokens_are_estimated": self.tokens_are_estimated,
            "status":              self.status.value,
            "language":            self.language,
            "user_id":             self.user_id,
            "error_detail":        self.error_detail,
        }


# ---------------------------------------------------------------------------
# UsageStore
# ---------------------------------------------------------------------------

_MOCK_PROVIDER_NAME = "mock-provider"


class UsageStore:
    """
    Thread-safe store for UsageRecord instances.

    Parameters
    ----------
    ledger:
        Optional LedgerDB instance.  When provided, every call to
        record() writes to both the in-memory list and the SQLite
        ledger.  LedgerError is caught and logged so a database
        failure never breaks the gateway request path.
    """

    def __init__(self, ledger: "Optional[LedgerDB]" = None) -> None:
        self._records: List[UsageRecord] = []
        self._lock = threading.Lock()
        self._ledger: "Optional[LedgerDB]" = ledger

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def record(self, entry: UsageRecord) -> None:
        """Append *entry* to the in-memory store and, if a ledger is
        attached, persist it to SQLite as well (thread-safe)."""
        with self._lock:
            self._records.append(entry)
            if self._ledger is not None:
                try:
                    self._ledger.save(entry)
                except Exception:
                    # A DB write failure must never crash the gateway.
                    # persistence.py logs the error before re-raising as
                    # LedgerError, but we swallow it here so the in-memory
                    # record is always committed even if SQLite is unavailable.
                    from app.logging_config import get_logger as _get_logger
                    _get_logger(__name__).error(
                        "ledger_write_failed request_id=%s", entry.request_id
                    )

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def all_records(self) -> List[UsageRecord]:
        """Return a snapshot copy of all records (safe to iterate)."""
        with self._lock:
            return list(self._records)

    def count(self) -> int:
        """Return the total number of records stored."""
        with self._lock:
            return len(self._records)

    def last(self) -> Optional[UsageRecord]:
        """Return the most recently added record, or None if empty."""
        with self._lock:
            return self._records[-1] if self._records else None

    def clear(self) -> None:
        """Remove all records (useful in tests)."""
        with self._lock:
            self._records.clear()


# ---------------------------------------------------------------------------
# Module-level singleton store
# ---------------------------------------------------------------------------

# A single shared store for the lifetime of the process.
# Tests that need isolation should call store.clear() in a fixture,
# or instantiate their own UsageStore.
store = UsageStore()


# ---------------------------------------------------------------------------
# Public helper — build and persist a record
# ---------------------------------------------------------------------------

def record_success(
    *,
    request_id: str,
    model: str,
    provider: str,
    started_at: datetime,
    duration_ms: float,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    language: str = "unknown",
    user_id: Optional[str] = None,
    tokens_are_estimated: Optional[bool] = None,
) -> UsageRecord:
    """
    Create and store a SUCCESS record.

    ``tokens_are_estimated`` defaults to True when the mock provider
    handled the request and False otherwise, unless explicitly supplied.
    """
    is_est = (provider == _MOCK_PROVIDER_NAME) if tokens_are_estimated is None else bool(tokens_are_estimated)
    entry = UsageRecord(
        request_id=request_id,
        model=model,
        provider=provider,
        started_at=started_at,
        duration_ms=duration_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        tokens_are_estimated=is_est,
        status=RequestStatus.SUCCESS,
        error_detail=None,
        language=language or "unknown",
        user_id=user_id,
    )
    store.record(entry)
    return entry


def record_failure(
    *,
    request_id: str,
    model: str,
    provider: str,
    started_at: datetime,
    duration_ms: float,
    status: RequestStatus,
    error_detail: str,
    language: str = "unknown",
    user_id: Optional[str] = None,
) -> UsageRecord:
    """
    Create and store a FAILURE record (zero token counts).

    Token counts are 0 because the provider never returned them.
    """
    entry = UsageRecord(
        request_id=request_id,
        model=model,
        provider=provider,
        started_at=started_at,
        duration_ms=duration_ms,
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        tokens_are_estimated=False,
        status=status,
        error_detail=error_detail,
        language=language or "unknown",
        user_id=user_id,
    )
    store.record(entry)
    return entry
