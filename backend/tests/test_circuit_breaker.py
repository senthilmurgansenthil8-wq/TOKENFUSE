"""
Tests for the TOKENFUSE Circuit Breaker (Milestone 8).

Coverage
--------
 1.  Initial state — CLOSED, zero failures.
 2.  CLOSED → OPEN  — trips at exactly failure_threshold failures.
 3.  OPEN  blocking — before_call() raises CircuitOpenError while OPEN.
 4.  OPEN → HALF_OPEN — transitions after recovery_timeout elapses.
 5.  HALF_OPEN probe — exactly one concurrent probe allowed.
 6.  HALF_OPEN → CLOSED — probe success returns to CLOSED.
 7.  HALF_OPEN → OPEN  — probe failure restarts the OPEN timer.
 8.  reset()  — returns any state to CLOSED.
 9.  record_success() in CLOSED — resets failure count.
10.  record_failure() in OPEN   — no-op (stale call).
11.  record_success() in OPEN   — no-op.
12.  CircuitOpenError attributes — state, retry_after_seconds.
13.  Concurrent access — thread-safety under simultaneous calls.
14.  Configurable thresholds — custom failure_threshold and timeout.
15.  Constructor validation — bad threshold / timeout raise ValueError.
16.  Properties — state, failure_count, name.
"""

from __future__ import annotations

import threading
import time
from typing import List

import pytest

from app.engines.circuit_breaker import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakeClock:
    """Controllable monotonic clock for deterministic tests."""

    def __init__(self, start: float = 0.0) -> None:
        self._t = start

    def __call__(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


def _make_cb(
    failure_threshold: int = 3,
    recovery_timeout: float = 30.0,
    name: str = "test",
) -> tuple[CircuitBreaker, _FakeClock]:
    clock = _FakeClock()
    cb = CircuitBreaker(
        failure_threshold=failure_threshold,
        recovery_timeout_seconds=recovery_timeout,
        wall_clock=clock,
        name=name,
    )
    return cb, clock


# ---------------------------------------------------------------------------
# 1. Initial state
# ---------------------------------------------------------------------------

class TestInitialState:
    def test_initial_state_is_closed(self) -> None:
        cb, _ = _make_cb()
        assert cb.state == CircuitState.CLOSED

    def test_initial_failure_count_zero(self) -> None:
        cb, _ = _make_cb()
        assert cb.failure_count == 0

    def test_before_call_does_not_raise_when_closed(self) -> None:
        cb, _ = _make_cb()
        cb.before_call()  # must not raise

    def test_name_stored(self) -> None:
        cb, _ = _make_cb(name="my-breaker")
        assert cb.name == "my-breaker"


# ---------------------------------------------------------------------------
# 2. CLOSED → OPEN
# ---------------------------------------------------------------------------

class TestClosedToOpen:
    def test_trips_at_exact_threshold(self) -> None:
        cb, _ = _make_cb(failure_threshold=3)
        for _ in range(3):
            cb.record_failure()
        assert cb.state == CircuitState.OPEN

    def test_does_not_trip_below_threshold(self) -> None:
        cb, _ = _make_cb(failure_threshold=3)
        for _ in range(2):
            cb.record_failure()
        assert cb.state == CircuitState.CLOSED

    def test_failure_count_increments(self) -> None:
        cb, _ = _make_cb(failure_threshold=10)
        for i in range(5):
            cb.record_failure()
            assert cb.failure_count == i + 1

    def test_trips_well_above_threshold(self) -> None:
        cb, _ = _make_cb(failure_threshold=2)
        for _ in range(10):
            cb.record_failure()
        assert cb.state == CircuitState.OPEN

    @pytest.mark.parametrize("thresh", [1, 2, 3, 5, 10])
    def test_exact_threshold_always_trips(self, thresh: int) -> None:
        cb, _ = _make_cb(failure_threshold=thresh)
        for _ in range(thresh):
            cb.record_failure()
        assert cb.state == CircuitState.OPEN


# ---------------------------------------------------------------------------
# 3. OPEN blocks calls
# ---------------------------------------------------------------------------

class TestOpenBlocking:
    def test_before_call_raises_circuit_open_error_when_open(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
        with pytest.raises(CircuitOpenError):
            cb.before_call()

    def test_circuit_open_error_state_is_open(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert exc.state == CircuitState.OPEN

    def test_circuit_open_error_retry_after_is_positive(self) -> None:
        cb, _ = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert exc.retry_after_seconds is not None
            assert exc.retry_after_seconds > 0

    def test_multiple_blocked_calls_all_raise(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        for _ in range(5):
            with pytest.raises(CircuitOpenError):
                cb.before_call()


# ---------------------------------------------------------------------------
# 4. OPEN → HALF_OPEN after timeout
# ---------------------------------------------------------------------------

class TestOpenToHalfOpen:
    def test_transitions_to_half_open_after_timeout(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
        clock.advance(10.0)
        # state property calls _check_recovery lazily
        assert cb.state == CircuitState.HALF_OPEN

    def test_does_not_transition_before_timeout(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(9.9)
        assert cb.state == CircuitState.OPEN

    def test_before_call_does_not_raise_in_half_open(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()  # must not raise (first call in HALF_OPEN)


# ---------------------------------------------------------------------------
# 5. HALF_OPEN probe exclusivity
# ---------------------------------------------------------------------------

class TestHalfOpenProbe:
    def test_second_before_call_in_half_open_raises(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()   # first call takes the probe slot
        with pytest.raises(CircuitOpenError) as exc_info:
            cb.before_call()  # second call must be blocked
        assert exc_info.value.state == CircuitState.HALF_OPEN
        assert exc_info.value.retry_after_seconds is None

    def test_half_open_error_has_none_retry_after(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=5.0)
        cb.record_failure()
        clock.advance(5.0)
        cb.before_call()   # first probe
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert exc.retry_after_seconds is None


# ---------------------------------------------------------------------------
# 6. HALF_OPEN → CLOSED on success
# ---------------------------------------------------------------------------

class TestHalfOpenToClosedOnSuccess:
    def test_probe_success_returns_to_closed(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()
        cb.record_success()
        assert cb.state == CircuitState.CLOSED

    def test_failure_count_reset_after_probe_success(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()
        cb.record_success()
        assert cb.failure_count == 0

    def test_further_calls_allowed_after_probe_success(self) -> None:
        cb, clock = _make_cb(failure_threshold=2, recovery_timeout=5.0)
        cb.record_failure()
        cb.record_failure()      # trips open
        clock.advance(5.0)
        cb.before_call()         # probe
        cb.record_success()      # close
        cb.before_call()         # normal call — must not raise
        cb.before_call()         # again


# ---------------------------------------------------------------------------
# 7. HALF_OPEN → OPEN on probe failure
# ---------------------------------------------------------------------------

class TestHalfOpenToOpenOnFailure:
    def test_probe_failure_returns_to_open(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()
        cb.record_failure()       # probe failed
        assert cb.state == CircuitState.OPEN

    def test_timeout_restarts_after_probe_failure(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()
        cb.record_failure()       # probe failed → OPEN again
        # Only 0 more seconds pass — still OPEN
        assert cb.state == CircuitState.OPEN
        # Advance timeout again
        clock.advance(10.0)
        assert cb.state == CircuitState.HALF_OPEN

    def test_before_call_raises_immediately_after_probe_failure(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        cb.before_call()
        cb.record_failure()
        with pytest.raises(CircuitOpenError):
            cb.before_call()


# ---------------------------------------------------------------------------
# 8. reset()
# ---------------------------------------------------------------------------

class TestReset:
    def test_reset_from_closed_is_idempotent(self) -> None:
        cb, _ = _make_cb()
        cb.reset()
        assert cb.state == CircuitState.CLOSED
        assert cb.failure_count == 0

    def test_reset_from_open_returns_to_closed(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
        cb.reset()
        assert cb.state == CircuitState.CLOSED

    def test_reset_from_half_open_returns_to_closed(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=5.0)
        cb.record_failure()
        clock.advance(5.0)
        assert cb.state == CircuitState.HALF_OPEN
        cb.reset()
        assert cb.state == CircuitState.CLOSED

    def test_reset_clears_failure_count(self) -> None:
        cb, _ = _make_cb(failure_threshold=10)
        for _ in range(7):
            cb.record_failure()
        cb.reset()
        assert cb.failure_count == 0

    def test_reset_allows_before_call(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        cb.reset()
        cb.before_call()  # must not raise

    def test_reset_clears_probe_in_flight(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=5.0)
        cb.record_failure()
        clock.advance(5.0)
        cb.before_call()   # sets probe_in_flight
        cb.reset()
        cb.before_call()   # second call must be allowed after reset


# ---------------------------------------------------------------------------
# 9. record_success() in CLOSED resets failure count
# ---------------------------------------------------------------------------

class TestRecordSuccessClosed:
    def test_success_resets_failure_count(self) -> None:
        cb, _ = _make_cb(failure_threshold=5)
        for _ in range(3):
            cb.record_failure()
        assert cb.failure_count == 3
        cb.record_success()
        assert cb.failure_count == 0

    def test_success_then_failures_restart_count(self) -> None:
        cb, _ = _make_cb(failure_threshold=3)
        cb.record_failure()
        cb.record_failure()
        cb.record_success()   # resets
        cb.record_failure()   # count = 1
        assert cb.failure_count == 1
        assert cb.state == CircuitState.CLOSED


# ---------------------------------------------------------------------------
# 10 & 11. record_failure() / record_success() in OPEN are no-ops
# ---------------------------------------------------------------------------

class TestNoOpWhenOpen:
    def test_record_failure_in_open_is_noop(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()   # trips to OPEN
        cb.record_failure()   # must not cause any error or change
        assert cb.state == CircuitState.OPEN

    def test_record_success_in_open_is_noop(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()   # trips to OPEN
        cb.record_success()   # must not close the circuit
        assert cb.state == CircuitState.OPEN


# ---------------------------------------------------------------------------
# 12. CircuitOpenError attributes
# ---------------------------------------------------------------------------

class TestCircuitOpenErrorAttributes:
    def test_error_message_contains_name(self) -> None:
        cb, _ = _make_cb(failure_threshold=1, name="test-cb")
        cb.record_failure()
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert "test-cb" in str(exc)

    def test_error_has_state_attribute(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert exc.state in (CircuitState.OPEN, CircuitState.HALF_OPEN)

    def test_half_open_error_state_is_half_open(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=5.0)
        cb.record_failure()
        clock.advance(5.0)
        cb.before_call()   # first probe claim
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            assert exc.state == CircuitState.HALF_OPEN


# ---------------------------------------------------------------------------
# 13. Concurrent access — thread safety
# ---------------------------------------------------------------------------

class TestConcurrentAccess:
    def test_concurrent_failures_trip_exactly_once(self) -> None:
        """Multiple threads recording failures must not corrupt state."""
        cb, _ = _make_cb(failure_threshold=5)
        errors: List[Exception] = []

        def _fail_once() -> None:
            try:
                cb.record_failure()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_fail_once) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert cb.state == CircuitState.OPEN

    def test_only_one_half_open_probe_permitted_concurrently(self) -> None:
        """Under concurrent load, exactly one thread gets the probe slot."""
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=5.0)
        cb.record_failure()
        clock.advance(5.0)

        allowed: List[bool] = []
        lock = threading.Lock()

        def _attempt() -> None:
            try:
                cb.before_call()
                with lock:
                    allowed.append(True)
            except CircuitOpenError:
                with lock:
                    allowed.append(False)

        threads = [threading.Thread(target=_attempt) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Exactly one thread should have been allowed through
        assert allowed.count(True) == 1

    def test_concurrent_calls_do_not_corrupt_state(self) -> None:
        """Interleaved record_success / record_failure calls are safe."""
        cb, _ = _make_cb(failure_threshold=100)
        errors: List[Exception] = []

        def _work() -> None:
            try:
                for _ in range(10):
                    cb.record_success()
                    cb.record_failure()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_work) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors


# ---------------------------------------------------------------------------
# 14. Configurable thresholds
# ---------------------------------------------------------------------------

class TestConfigurableThresholds:
    @pytest.mark.parametrize("thresh", [1, 2, 5, 10, 20])
    def test_configurable_failure_threshold(self, thresh: int) -> None:
        cb, _ = _make_cb(failure_threshold=thresh)
        for _ in range(thresh - 1):
            cb.record_failure()
        assert cb.state == CircuitState.CLOSED
        cb.record_failure()
        assert cb.state == CircuitState.OPEN

    @pytest.mark.parametrize("timeout", [1.0, 5.0, 60.0])
    def test_configurable_recovery_timeout(self, timeout: float) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=timeout)
        cb.record_failure()
        clock.advance(timeout - 0.001)
        assert cb.state == CircuitState.OPEN
        clock.advance(0.001)
        assert cb.state == CircuitState.HALF_OPEN


# ---------------------------------------------------------------------------
# 15. Constructor validation
# ---------------------------------------------------------------------------

class TestConstructorValidation:
    def test_failure_threshold_zero_raises(self) -> None:
        with pytest.raises(ValueError, match="failure_threshold"):
            CircuitBreaker(failure_threshold=0)

    def test_negative_failure_threshold_raises(self) -> None:
        with pytest.raises(ValueError, match="failure_threshold"):
            CircuitBreaker(failure_threshold=-1)

    def test_recovery_timeout_zero_raises(self) -> None:
        with pytest.raises(ValueError, match="recovery_timeout"):
            CircuitBreaker(recovery_timeout_seconds=0.0)

    def test_negative_recovery_timeout_raises(self) -> None:
        with pytest.raises(ValueError, match="recovery_timeout"):
            CircuitBreaker(recovery_timeout_seconds=-5.0)

    def test_failure_threshold_one_valid(self) -> None:
        cb = CircuitBreaker(failure_threshold=1)
        assert cb.state == CircuitState.CLOSED

    def test_small_recovery_timeout_valid(self) -> None:
        cb = CircuitBreaker(recovery_timeout_seconds=0.001)
        assert cb.state == CircuitState.CLOSED


# ---------------------------------------------------------------------------
# 16. Properties
# ---------------------------------------------------------------------------

class TestProperties:
    def test_state_returns_circuit_state_enum(self) -> None:
        cb, _ = _make_cb()
        assert isinstance(cb.state, CircuitState)

    def test_failure_count_type(self) -> None:
        cb, _ = _make_cb()
        assert isinstance(cb.failure_count, int)

    def test_name_type(self) -> None:
        cb, _ = _make_cb(name="x")
        assert isinstance(cb.name, str)

    def test_state_reflects_open_transition(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        assert cb.state == CircuitState.CLOSED
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
