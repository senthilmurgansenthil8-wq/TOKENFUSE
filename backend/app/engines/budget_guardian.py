"""
Predictive Token Budget Guardian for the TOKENFUSE Runtime Gateway.

Purpose
-------
Monitor, predict and enforce token budgets at request, task, agent and
global levels so that runaway token consumption can never proceed
unbounded.

Design constraints
------------------
* Fail-closed: when a reservation would exceed ANY applicable hard
  limit, the reservation is refused (BudgetExceededError).  Hard limits
  are never bypassed.
* Thread-safe: all state mutations happen under a single re-entrant
  lock; reserve() performs its limit checks and its state update
  atomically so concurrent reservations cannot overspend.
* Deterministic: predictions are simple integer arithmetic over
  prompt tokens + requested completion tokens.  No clocks, no sleeps,
  no random behaviour, no network calls.
* No silent resets: consumed budgets are never zeroed implicitly.
  reset() exists only as an explicit operator/test action.
* No double counting: reservations and consumptions are keyed by
  request_id.  Repeated reserve() for the same request is idempotent
  and repeated commit_usage() for the same request is ignored.
* Provider failures release the reservation and consume nothing unless
  partial actual usage is explicitly supplied to abort().

Budget levels and limits
------------------------
Four scopes with independent hard limits:

* request — a single request's predicted token footprint
             (prompt tokens + requested completion tokens).
* task    — cumulative tokens across a task's requests.
* agent   — cumulative tokens across an agent's requests.
* global  — cumulative tokens across the whole process.

Reservation lifecycle
---------------------
  predict()      → PredictionResult (pure, no state change)
  reserve()      → hold tokens against all scopes (idempotent per request)
  commit_usage() → release the hold and consume ACTUAL usage once
  abort()        → release the hold without consuming (or consume a
                   supplied partial actual amount, once)

Warning thresholds (utilisation of the applicable limit)
--------------------------------------------------------
  < 75 %  → NORMAL        (normal monitoring; monitoring starts at 50 %)
  >= 75 % → WARNING
  >= 90 % → STRONG_WARNING (carries an optimization recommendation)
  >= 100 %→ EXHAUSTED     (blocking territory)

These align with the Runtime Decision Engine budget thresholds, which
map remaining-budget fractions (0.25 / 0.10 / 0.0) to NUDGE / THROTTLE /
TRIP — the guardian exposes remaining-budget fractions so the existing
decision and intervention layers enforce the graduated response.

Milestone 10 scope
------------------
* WarningLevel / BudgetExceededError / BudgetConfig / BudgetLimits
* PredictionResult / Reservation / BudgetSnapshot / BudgetOverview
* TokenBudgetGuardian — the stateful, thread-safe engine.

What is deliberately NOT here
------------------------------
* No persistence (in-memory accounting only for this milestone).
* No external services.
* No automatic retries.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional


# ---------------------------------------------------------------------------
# Public enums / exceptions
# ---------------------------------------------------------------------------

class WarningLevel(str, Enum):
    """Graduated utilisation warning levels."""
    NORMAL          = "normal"
    WARNING         = "warning"
    STRONG_WARNING  = "strong_warning"
    EXHAUSTED       = "exhausted"


class BudgetExceededError(Exception):
    """
    Raised when a reservation would exceed a hard budget limit.

    Attributes
    ----------
    scope:
        The scope whose limit was breached ("request", "task", "agent",
        or "global").
    limit:
        The configured hard limit for that scope.
    needed:
        The token count that would have been required.
    """

    def __init__(self, message: str, scope: str, limit: int, needed: int) -> None:
        super().__init__(message)
        self.scope = scope
        self.limit = limit
        self.needed = needed


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BudgetConfig:
    """
    Hard token limits for every scope.

    Safe defaults exist so a guardian constructed without a config is
    immediately usable and fail-closed against runaway consumption.

    Validation raises ValueError for missing/invalid values (negatives,
    zero limits, or limits that exceed the global ceiling).
    """
    request_token_limit: int = 4_096       # single request footprint
    task_token_limit:    int = 100_000     # cumulative per task
    agent_token_limit:   int = 250_000     # cumulative per agent
    global_token_limit:  int = 1_000_000   # cumulative process-wide

    def __post_init__(self) -> None:
        for name in (
            "request_token_limit",
            "task_token_limit",
            "agent_token_limit",
            "global_token_limit",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"{name} must be an integer")
            if value < 1:
                raise ValueError(f"{name} must be >= 1")
        if self.request_token_limit > self.global_token_limit:
            raise ValueError("request_token_limit must be <= global_token_limit")
        if self.task_token_limit > self.global_token_limit:
            raise ValueError("task_token_limit must be <= global_token_limit")
        if self.agent_token_limit > self.global_token_limit:
            raise ValueError("agent_token_limit must be <= global_token_limit")


_DEFAULT_CONFIG = BudgetConfig()


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PredictionResult:
    """
    The outcome of a pre-execution token prediction (pure — no state
    changes, no reservations created).
    """
    predicted_tokens:             int
    remaining_tokens:             int      # global remaining (consumed+reserved)
    projected_remaining_tokens:   int      # global remaining after the prediction
    would_exceed_request_limit:   bool
    would_exceed_task_limit:      bool
    would_exceed_agent_limit:     bool
    would_exceed_global_limit:    bool
    utilization_after_pct:        float    # global utilisation projected
    warning_level:                WarningLevel
    blocked:                      bool     # True when any limit would be exceeded


@dataclass(frozen=True)
class Reservation:
    """A token hold created by reserve()."""
    request_id: str
    tokens:     int
    task_id:    str
    agent_id:   str
    created:    bool   # False when an identical reservation already existed


@dataclass(frozen=True)
class BudgetSnapshot:
    """Measurable budget state for one scope (analytics-ready)."""
    scope:                  str    # "global", task id, or agent id
    scope_kind:             str    # "global" | "task" | "agent"
    configured_budget:      int
    consumed_tokens:         int
    reserved_tokens:         int
    remaining_tokens:        int
    utilization_pct:         float
    warning_level:           WarningLevel
    blocked_request_count:   int
    recommendation:          str    # empty except at STRONG_WARNING and above


@dataclass(frozen=True)
class BudgetOverview:
    """Global snapshot plus per-task and per-agent snapshots."""
    global_budget:      BudgetSnapshot
    tasks:              Dict[str, BudgetSnapshot]
    agents:             Dict[str, BudgetSnapshot]
    request_token_limit: int


# ---------------------------------------------------------------------------
# Threshold constants
# ---------------------------------------------------------------------------

# Utilisation thresholds (fractions of the applicable limit).
_MONITOR_THRESHOLD  = 0.50   # monitoring actively begins
_WARNING_THRESHOLD  = 0.75   # warning
_STRONG_THRESHOLD   = 0.90   # strong warning + optimization recommendation
_EXHAUSTED_AT       = 1.00   # hard blocking territory

_OPTIMIZATION_RECOMMENDATION = (
    "Token utilisation is at or above 90%. "
    "Enable context optimization and reduce requested completion tokens."
)


# ---------------------------------------------------------------------------
# TokenBudgetGuardian
# ---------------------------------------------------------------------------

class TokenBudgetGuardian:
    """
    Thread-safe predictive token budget guardian.

    Scopes are identified by caller-supplied keys (task_id / agent_id).
    Callers that do not track tasks or agents use the shared "default"
    scope, which keeps boundaries isolated wherever the architecture
    supports them today.

    Usage
    -----
    ::

        guardian = TokenBudgetGuardian(BudgetConfig(...))
        prediction = guardian.predict(prompt_tokens=120, completion_tokens=256,
                                      task_id="task-1", agent_id="agent-1")
        if prediction.blocked:
            ... refuse ...
        guardian.reserve(request_id=req_id, tokens=prediction.predicted_tokens,
                         task_id="task-1", agent_id="agent-1")
        try:
            ... execute provider call ...
            guardian.commit_usage(request_id=req_id,
                                  prompt_tokens=120, completion_tokens=200,
                                  task_id="task-1", agent_id="agent-1")
        except Exception:
            guardian.abort(request_id=req_id)
            raise
    """

    def __init__(self, config: Optional[BudgetConfig] = None) -> None:
        self._config = config if config is not None else _DEFAULT_CONFIG
        if not isinstance(self._config, BudgetConfig):
            raise ValueError("config must be a BudgetConfig instance")

        self._lock = threading.RLock()

        # Cumulative consumption per scope key.
        self._task_consumed:  Dict[str, int] = {}
        self._agent_consumed: Dict[str, int] = {}
        self._global_consumed: int = 0

        # Active reservation holds per scope key.
        self._task_reserved:  Dict[str, int] = {}
        self._agent_reserved: Dict[str, int] = {}
        self._global_reserved: int = 0

        # Blocked-request attribution per scope.
        self._task_blocked:  Dict[str, int] = {}
        self._agent_blocked: Dict[str, int] = {}
        self._global_blocked: int = 0

        # request_id → Reservation (live holds).
        self._reservations: Dict[str, Reservation] = {}

        # request_ids whose ACTUAL usage has been committed (double-count guard).
        self._committed_request_ids: set = set()

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @property
    def config(self) -> BudgetConfig:
        """The active hard-limit configuration."""
        return self._config

    def configure(self, config: Optional[BudgetConfig] = None) -> None:
        """
        Replace the limit configuration.

        Does NOT reset consumption, reservations or blocked counters —
        budgets are never silently reset.  New limits take effect for
        subsequent predictions and reservations only.
        """
        with self._lock:
            self._config = config if config is not None else _DEFAULT_CONFIG
            if not isinstance(self._config, BudgetConfig):
                raise ValueError("config must be a BudgetConfig instance")

    # ------------------------------------------------------------------
    # Prediction (pure)
    # ------------------------------------------------------------------

    def predict(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        task_id: str = "default",
        agent_id: str = "default",
    ) -> PredictionResult:
        """
        Estimate the token footprint of a request before execution.

        The estimate is ``prompt_tokens + completion_tokens`` — the
        prompt the gateway already measured plus the completion budget
        the caller requested.  No state is modified.
        """
        pt = max(0, int(prompt_tokens))
        ct = max(0, int(completion_tokens))
        tokens = pt + ct

        with self._lock:
            cfg = self._config

            request_ok = tokens <= cfg.request_token_limit

            task_used = (
                self._task_consumed.get(task_id, 0)
                + self._task_reserved.get(task_id, 0)
            )
            task_ok = task_used + tokens <= cfg.task_token_limit

            agent_used = (
                self._agent_consumed.get(agent_id, 0)
                + self._agent_reserved.get(agent_id, 0)
            )
            agent_ok = agent_used + tokens <= cfg.agent_token_limit

            global_used = self._global_consumed + self._global_reserved
            global_ok = global_used + tokens <= cfg.global_token_limit

            global_remaining = cfg.global_token_limit - global_used
            projected_remaining = cfg.global_token_limit - (global_used + tokens)
            utilization_after = (
                (global_used + tokens) / cfg.global_token_limit
                if cfg.global_token_limit > 0 else 1.0
            )

        blocked = not (request_ok and task_ok and agent_ok and global_ok)
        return PredictionResult(
            predicted_tokens=tokens,
            remaining_tokens=global_remaining,
            projected_remaining_tokens=projected_remaining,
            would_exceed_request_limit=not request_ok,
            would_exceed_task_limit=not task_ok,
            would_exceed_agent_limit=not agent_ok,
            would_exceed_global_limit=not global_ok,
            utilization_after_pct=round(utilization_after * 100, 4),
            warning_level=_level_for_utilization(utilization_after),
            blocked=blocked,
        )

    # ------------------------------------------------------------------
    # Reservation lifecycle
    # ------------------------------------------------------------------

    def reserve(
        self,
        *,
        request_id: str,
        tokens: int,
        task_id: str = "default",
        agent_id: str = "default",
    ) -> Reservation:
        """
        Atomically hold *tokens* against every applicable scope.

        Idempotent per request_id: reserving an already-reserved request
        returns the existing hold and changes nothing, so client retries
        never double-count.

        Raises
        ------
        BudgetExceededError
            When the hold would breach the request, task, agent or
            global limit (fail-closed; no partial holds are created).
        ValueError
            For negative token counts.
        """
        if tokens < 0:
            raise ValueError("tokens must be >= 0")
        if not request_id:
            raise ValueError("request_id must be non-empty")

        with self._lock:
            existing = self._reservations.get(request_id)
            if existing is not None:
                return Reservation(
                    request_id=existing.request_id,
                    tokens=existing.tokens,
                    task_id=existing.task_id,
                    agent_id=existing.agent_id,
                    created=False,
                )

            cfg = self._config

            if tokens > cfg.request_token_limit:
                self._record_blocked(request_id, task_id, agent_id)
                raise BudgetExceededError(
                    f"Request token footprint {tokens} exceeds the per-request "
                    f"limit of {cfg.request_token_limit}.",
                    scope="request", limit=cfg.request_token_limit, needed=tokens,
                )

            task_used = (
                self._task_consumed.get(task_id, 0)
                + self._task_reserved.get(task_id, 0)
            )
            if task_used + tokens > cfg.task_token_limit:
                self._record_blocked(request_id, task_id, agent_id)
                raise BudgetExceededError(
                    f"Task '{task_id}' token budget exceeded: holding {tokens} "
                    f"would reach {task_used + tokens} of "
                    f"{cfg.task_token_limit}.",
                    scope="task", limit=cfg.task_token_limit,
                    needed=task_used + tokens,
                )

            agent_used = (
                self._agent_consumed.get(agent_id, 0)
                + self._agent_reserved.get(agent_id, 0)
            )
            if agent_used + tokens > cfg.agent_token_limit:
                self._record_blocked(request_id, task_id, agent_id)
                raise BudgetExceededError(
                    f"Agent '{agent_id}' token budget exceeded: holding {tokens} "
                    f"would reach {agent_used + tokens} of "
                    f"{cfg.agent_token_limit}.",
                    scope="agent", limit=cfg.agent_token_limit,
                    needed=agent_used + tokens,
                )

            global_used = self._global_consumed + self._global_reserved
            if global_used + tokens > cfg.global_token_limit:
                self._record_blocked(request_id, task_id, agent_id)
                raise BudgetExceededError(
                    f"Global token budget exceeded: holding {tokens} would "
                    f"reach {global_used + tokens} of "
                    f"{cfg.global_token_limit}.",
                    scope="global", limit=cfg.global_token_limit,
                    needed=global_used + tokens,
                )

            # All checks passed — create the hold atomically.
            reservation = Reservation(
                request_id=request_id, tokens=tokens,
                task_id=task_id, agent_id=agent_id, created=True,
            )
            self._reservations[request_id] = reservation
            self._task_reserved[task_id]  = self._task_reserved.get(task_id, 0) + tokens
            self._agent_reserved[agent_id] = self._agent_reserved.get(agent_id, 0) + tokens
            self._global_reserved += tokens
            return reservation

    def release(self, request_id: str) -> bool:
        """
        Remove a reservation hold.  Returns True when a hold existed.

        Safe to call for unknown request_ids (no-op, returns False).
        """
        with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is None:
                return False
            self._subtract_reserved(reservation)
            return True

    def commit_usage(
        self,
        *,
        request_id: str,
        prompt_tokens: int,
        completion_tokens: int,
        task_id: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> bool:
        """
        Reconcile ACTUAL usage for a request.

        Releases the reservation hold and consumes
        ``prompt_tokens + completion_tokens`` exactly once per
        request_id (repeated commits are ignored — no double counting).
        Scope attribution comes from the reservation when one exists,
        otherwise from the supplied (or default) task/agent ids.
        """
        pt = max(0, int(prompt_tokens))
        ct = max(0, int(completion_tokens))
        actual = pt + ct

        with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is not None:
                self._subtract_reserved(reservation)
                task_id = reservation.task_id
                agent_id = reservation.agent_id
            else:
                task_id = task_id if task_id is not None else "default"
                agent_id = agent_id if agent_id is not None else "default"

            if request_id in self._committed_request_ids:
                return False   # already accounted — never double count

            self._committed_request_ids.add(request_id)
            self._task_consumed[task_id] = (
                self._task_consumed.get(task_id, 0) + actual
            )
            self._agent_consumed[agent_id] = (
                self._agent_consumed.get(agent_id, 0) + actual
            )
            self._global_consumed += actual
            return True

    def abort(self, *, request_id: str, actual_tokens: int = 0) -> bool:
        """
        Handle a failed execution for *request_id*.

        Releases the reservation hold.  Failed requests consume nothing
        unless the caller explicitly supplies partial actual usage (for
        example tokens a provider burned before failing).  Partial
        consumption is also guarded against double counting.

        Returns True when a hold existed.
        """
        actual = max(0, int(actual_tokens))
        with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is not None:
                self._subtract_reserved(reservation)
                task_id, agent_id = reservation.task_id, reservation.agent_id
                if actual > 0 and request_id not in self._committed_request_ids:
                    self._committed_request_ids.add(request_id)
                    self._task_consumed[task_id] = (
                        self._task_consumed.get(task_id, 0) + actual
                    )
                    self._agent_consumed[agent_id] = (
                        self._agent_consumed.get(agent_id, 0) + actual
                    )
                    self._global_consumed += actual
                return True
            return False

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------

    def snapshot(self, scope: str = "global") -> BudgetSnapshot:
        """Global-level measurable budget state."""
        with self._lock:
            limit = self._config.global_token_limit
            consumed = self._global_consumed
            reserved = self._global_reserved
            blocked = self._global_blocked
        return _build_snapshot(
            scope=scope, scope_kind="global", limit=limit,
            consumed=consumed, reserved=reserved, blocked=blocked,
        )

    def task_snapshot(self, task_id: str) -> BudgetSnapshot:
        """Task-level measurable budget state."""
        with self._lock:
            limit = self._config.task_token_limit
            consumed = self._task_consumed.get(task_id, 0)
            reserved = self._task_reserved.get(task_id, 0)
            blocked = self._task_blocked.get(task_id, 0)
        return _build_snapshot(
            scope=task_id, scope_kind="task", limit=limit,
            consumed=consumed, reserved=reserved, blocked=blocked,
        )

    def agent_snapshot(self, agent_id: str) -> BudgetSnapshot:
        """Agent-level measurable budget state."""
        with self._lock:
            limit = self._config.agent_token_limit
            consumed = self._agent_consumed.get(agent_id, 0)
            reserved = self._agent_reserved.get(agent_id, 0)
            blocked = self._agent_blocked.get(agent_id, 0)
        return _build_snapshot(
            scope=agent_id, scope_kind="agent", limit=limit,
            consumed=consumed, reserved=reserved, blocked=blocked,
        )

    def overview(self) -> BudgetOverview:
        """Global snapshot plus every tracked task and agent snapshot."""
        with self._lock:
            task_ids = sorted(set(self._task_consumed) | set(self._task_reserved)
                              | set(self._task_blocked))
            agent_ids = sorted(set(self._agent_consumed) | set(self._agent_reserved)
                               | set(self._agent_blocked))
            request_limit = self._config.request_token_limit
        return BudgetOverview(
            global_budget=self.snapshot("global"),
            tasks={t: self.task_snapshot(t) for t in task_ids},
            agents={a: self.agent_snapshot(a) for a in agent_ids},
            request_token_limit=request_limit,
        )

    def global_remaining_fraction(self) -> float:
        """
        Remaining global budget as a fraction clamped to [0.0, 1.0].

        Intended as the ``budget_remaining_pct`` signal for the Runtime
        Decision Engine, whose existing thresholds then produce the
        graduated NUDGE / THROTTLE / TRIP responses at 75 % / 90 % /
        100 % utilisation.
        """
        with self._lock:
            limit = self._config.global_token_limit
            used = self._global_consumed + self._global_reserved
        if limit <= 0:
            return 0.0
        return max(0.0, min(1.0, (limit - used) / limit))

    # ------------------------------------------------------------------
    # Explicit reset (operator / test use only — never called implicitly)
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """
        Explicitly clear ALL accounting state (consumed, reserved,
        blocked, committed ids).

        This is deliberately not wired into any request path: consumed
        budgets are never silently reset.
        """
        with self._lock:
            self._task_consumed.clear()
            self._agent_consumed.clear()
            self._global_consumed = 0
            self._task_reserved.clear()
            self._agent_reserved.clear()
            self._global_reserved = 0
            self._task_blocked.clear()
            self._agent_blocked.clear()
            self._global_blocked = 0
            self._reservations.clear()
            self._committed_request_ids.clear()

    # ------------------------------------------------------------------
    # Private helpers (all called under self._lock)
    # ------------------------------------------------------------------

    def _record_blocked(self, request_id: str, task_id: str, agent_id: str) -> None:
        self._task_blocked[task_id] = self._task_blocked.get(task_id, 0) + 1
        self._agent_blocked[agent_id] = self._agent_blocked.get(agent_id, 0) + 1
        self._global_blocked += 1

    def _subtract_reserved(self, reservation: Reservation) -> None:
        task_id = reservation.task_id
        agent_id = reservation.agent_id
        tokens = reservation.tokens
        self._task_reserved[task_id] = max(
            0, self._task_reserved.get(task_id, 0) - tokens
        )
        self._agent_reserved[agent_id] = max(
            0, self._agent_reserved.get(agent_id, 0) - tokens
        )
        self._global_reserved = max(0, self._global_reserved - tokens)


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _level_for_utilization(utilization: float) -> WarningLevel:
    """Map a utilisation fraction to its WarningLevel."""
    if utilization >= _EXHAUSTED_AT:
        return WarningLevel.EXHAUSTED
    if utilization >= _STRONG_THRESHOLD:
        return WarningLevel.STRONG_WARNING
    if utilization >= _WARNING_THRESHOLD:
        return WarningLevel.WARNING
    return WarningLevel.NORMAL


def _build_snapshot(
    *,
    scope: str,
    scope_kind: str,
    limit: int,
    consumed: int,
    reserved: int,
    blocked: int,
) -> BudgetSnapshot:
    """Assemble a BudgetSnapshot with derived remaining/utilisation."""
    remaining = max(0, limit - consumed - reserved)
    utilization = (consumed + reserved) / limit if limit > 0 else 1.0
    level = _level_for_utilization(utilization)
    recommendation = (
        _OPTIMIZATION_RECOMMENDATION
        if level in (WarningLevel.STRONG_WARNING, WarningLevel.EXHAUSTED)
        else ""
    )
    return BudgetSnapshot(
        scope=scope,
        scope_kind=scope_kind,
        configured_budget=limit,
        consumed_tokens=consumed,
        reserved_tokens=reserved,
        remaining_tokens=remaining,
        utilization_pct=round(utilization * 100, 4),
        warning_level=level,
        blocked_request_count=blocked,
        recommendation=recommendation,
    )
