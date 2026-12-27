"""
Thread-safe Circuit Breaker for the TOKENFUSE Runtime Gateway.

Purpose
-------
Protect downstream providers from cascading failures by tracking
consecutive failures and open-circuiting calls for a configurable
recovery period.

Design constraints
------------------
* Thread-safe: all state mutations are guarded by a single re-entrant lock.
* No I/O: no database writes, no network calls, no filesystem access.
* Deterministic probing: HALF_OPEN allows at most one concurrent probe;
  additional calls while a probe is in-flight receive CircuitOpenError.
* Configurable thresholds: failure_threshold and recovery_timeout_seconds
  are constructor parameters with safe defaults.
* Explicit reset: reset() returns the breaker to CLOSED state.
* Clock injection: a callable wall_clock may be provided for
  deterministic unit testing (defaults to time.monotonic).

States
------
CLOSED     Normal operation.  Failures are counted.  When consecutive
           failures reach failure_threshold the breaker trips to OPEN.

OPEN       All calls are blocked immediately (CircuitOpenError).  The
           breaker remains OPEN for recovery_timeout_seconds, then
           transitions to HALF_OPEN.

HALF_OPEN  One probe is allowed through.  All other concurrent calls
           receive CircuitOpenError.  If the probe succeeds the breaker
           returns to CLOSED (failure count reset).  If the probe fails
           the breaker returns to OPEN (timeout restarted).

Transition table
----------------
  CLOSED  → OPEN       consecutive failures >= failure_threshold
  OPEN    → HALF_OPEN  recovery_timeout has elapsed (on next call attempt)
  HALF_OPEN → CLOSED   record_success() called
  HALF_OPEN → OPEN     record_failure() called
  Any     → CLOSED     reset() called explicitly

Milestone 8 scope
-----------------
* CircuitState           — enum for the three states.
* CircuitOpenError       — raised when a call is blocked.
* CircuitBreaker         — the stateful, thread-safe implementation.

What is deliberately NOT here
------------------------------
* No gateway integration (see intervention.py).
* No automatic retry logic.
* No async support.
* No persistent state.
"""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Callable, Optional


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

class CircuitState(str, Enum):
    """The three states of the circuit breaker."""
    CLOSED    = "closed"
    OPEN      = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(Exception):
    """
    Raised when a call is attempted while the circuit is OPEN or while
    a HALF_OPEN probe is already in-flight.

    Attributes
    ----------
    state:
        The CircuitState at the time the error was raised.
    retry_after_seconds:
        Approximate seconds until the breaker may transition to HALF_OPEN.
        None when the state is HALF_OPEN (probe already in progress).
    """

    def __init__(
        self,
        message: str,
        state: CircuitState,
        retry_after_seconds: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.state = state
        self.retry_after_seconds = retry_after_seconds


# ---------------------------------------------------------------------------
# Constants / defaults
# ---------------------------------------------------------------------------

_DEFAULT_FAILURE_THRESHOLD  = 5
_DEFAULT_RECOVERY_TIMEOUT   = 30.0   # seconds


# ---------------------------------------------------------------------------
# CircuitBreaker
# ---------------------------------------------------------------------------

class CircuitBreaker:
    """
    Thread-safe circuit breaker with CLOSED, OPEN and HALF_OPEN states.

    Usage
    -----
    ::

        cb = CircuitBreaker(failure_threshold=3, recovery_timeout_seconds=10.0)

        # Before every provider call:
        cb.before_call()   # raises CircuitOpenError if circuit is open

        try:
            result = provider.generate(...)
            cb.record_success()
        except Exception:
            cb.record_failure()
            raise

    Parameters
    ----------
    failure_threshold:
        Number of consecutive failures before the circuit opens.
        Must be >= 1.
    recovery_timeout_seconds:
        How long the circuit stays OPEN before entering HALF_OPEN.
        Must be > 0.
    wall_clock:
        Callable[[], float] returning monotonic seconds.  Used for
        deterministic testing.  Defaults to time.monotonic.
    name:
        Optional label used in log messages and CircuitOpenError text.
    """

    def __init__(
        self,
        failure_threshold: int = _DEFAULT_FAILURE_THRESHOLD,
        recovery_timeout_seconds: float = _DEFAULT_RECOVERY_TIMEOUT,
        wall_clock: Callable[[], float] = time.monotonic,
        name: str = "default",
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout_seconds <= 0:
            raise ValueError("recovery_timeout_seconds must be > 0")

        self._failure_threshold    = failure_threshold
        self._recovery_timeout     = recovery_timeout_seconds
        self._wall_clock           = wall_clock
        self._name                 = name

        # Mutable state — always access under _lock
        self._lock               = threading.RLock()
        self._state              = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at: Optional[float] = None   # monotonic time when OPEN
        self._probe_in_flight    = False           # True during HALF_OPEN probe

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> CircuitState:
        """Current circuit state (may transition OPEN→HALF_OPEN lazily)."""
        with self._lock:
            self._check_recovery()
            return self._state

    @property
    def failure_count(self) -> int:
        """Current consecutive failure count."""
        with self._lock:
            return self._consecutive_failures

    @property
    def name(self) -> str:
        return self._name

    def before_call(self) -> None:
        """
        Call immediately before dispatching to the provider.

        Raises
        ------
        CircuitOpenError
            * State is OPEN (and recovery timeout has not elapsed).
            * State is HALF_OPEN and a probe is already in-flight.

        Side-effects
        ------------
        * May transition OPEN → HALF_OPEN if the timeout has elapsed.
        * Sets _probe_in_flight = True when transitioning to HALF_OPEN.
        """
        with self._lock:
            self._check_recovery()

            if self._state == CircuitState.CLOSED:
                return  # allow the call

            if self._state == CircuitState.OPEN:
                remaining = self._remaining_timeout()
                raise CircuitOpenError(
                    f"Circuit '{self._name}' is OPEN. "
                    f"Retry in approximately {remaining:.1f}s.",
                    state=CircuitState.OPEN,
                    retry_after_seconds=remaining,
                )

            # HALF_OPEN: allow exactly one probe
            if self._probe_in_flight:
                raise CircuitOpenError(
                    f"Circuit '{self._name}' is HALF_OPEN with a probe in-flight. "
                    "Only one concurrent probe is permitted.",
                    state=CircuitState.HALF_OPEN,
                    retry_after_seconds=None,
                )
            self._probe_in_flight = True

    def record_success(self) -> None:
        """
        Record a successful call.

        * CLOSED:    reset consecutive failure count to 0.
        * HALF_OPEN: transition to CLOSED, clear probe flag.
        * OPEN:      no-op (success arrived from a stale call; ignore it).
        """
        with self._lock:
            if self._state == CircuitState.OPEN:
                return
            self._consecutive_failures = 0
            self._opened_at            = None
            self._probe_in_flight      = False
            self._state                = CircuitState.CLOSED

    def record_failure(self) -> None:
        """
        Record a failed call.

        * CLOSED:    increment failure count; trip to OPEN if threshold reached.
        * HALF_OPEN: transition back to OPEN (restart timeout).
        * OPEN:      no-op (failure from a stale call; ignore it).
        """
        with self._lock:
            if self._state == CircuitState.OPEN:
                return

            if self._state == CircuitState.HALF_OPEN:
                # Probe failed — go back to OPEN
                self._probe_in_flight = False
                self._trip_open()
                return

            # CLOSED
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._trip_open()

    def reset(self) -> None:
        """
        Explicitly reset the breaker to CLOSED state.

        Clears failure count, probe flag and open timestamp.
        Safe to call from any state; idempotent.
        """
        with self._lock:
            self._state                = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at            = None
            self._probe_in_flight      = False

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _trip_open(self) -> None:
        """Transition to OPEN state.  Must be called under _lock."""
        self._state    = CircuitState.OPEN
        self._opened_at = self._wall_clock()

    def _check_recovery(self) -> None:
        """
        If OPEN and timeout has elapsed, transition to HALF_OPEN.
        Must be called under _lock.
        """
        if (
            self._state == CircuitState.OPEN
            and self._opened_at is not None
            and (self._wall_clock() - self._opened_at) >= self._recovery_timeout
        ):
            self._state          = CircuitState.HALF_OPEN
            self._probe_in_flight = False

    def _remaining_timeout(self) -> float:
        """Seconds until OPEN → HALF_OPEN transition.  Must be called under _lock."""
        if self._opened_at is None:
            return 0.0
        elapsed = self._wall_clock() - self._opened_at
        return max(0.0, self._recovery_timeout - elapsed)
