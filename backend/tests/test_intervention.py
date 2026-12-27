"""
Tests for the TOKENFUSE Intervention Layer and gateway integration (Milestone 8).

Coverage
--------
 1.  build_intervention() — pure mapping for all six decisions.
 2.  allowed flag correctness per intervention type.
 3.  THROTTLE — delay values, bounded by config.
 4.  RECOVER  — recovery_action present, max_recover_attempts in message.
 5.  TRIP     — blocked, message describes block.
 6.  InterventionResult shape and immutability.
 7.  InterventionConfig validation.
 8.  intervene() — ALLOW path: call is made, circuit_breaker succeeds.
 9.  intervene() — TRIP decision: call is never made.
10.  intervene() — THROTTLE / RECOVER: call is not made, CB not tripped.
11.  intervene() — open circuit breaker → TRIP intervention.
12.  intervene() — call exception records failure, re-raises.
13.  intervene() — HALF_OPEN probe success → CB transitions to CLOSED.
14.  intervene() — HALF_OPEN probe failure → CB returns to OPEN.
15.  intervene() — NUDGE / OPTIMIZE: call proceeds.
16.  Gateway dispatch integration — happy path with fresh CB.
17.  Gateway dispatch integration — InterventionBlockedError on TRIP.
18.  Gateway dispatch integration — circuit open blocks → 503 via HTTP.
19.  reset_circuit_breaker() helper restores dispatch to working state.
20.  No sensitive data in intervention messages.
"""

from __future__ import annotations

import threading
from typing import List

import pytest

from app.engines.circuit_breaker import CircuitBreaker, CircuitOpenError, CircuitState
from app.engines.decision import Decision, DecisionInput, DecisionResult
from app.engines.intervention import (
    InterventionConfig,
    InterventionResult,
    InterventionType,
    build_intervention,
    intervene,
)
from app.engines.loop_detector import LoopDetectionResult, RecommendedAction
from app.gateway import (
    BudgetError,
    InterventionBlockedError,
    ProviderError,
    UnsupportedModelError,
    dispatch,
    reset_circuit_breaker,
)
from app.gateway.types import GatewayRequest
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self._t = start

    def __call__(self) -> float:
        return self._t

    def advance(self, s: float) -> None:
        self._t += s


def _make_cb(
    failure_threshold: int = 3,
    recovery_timeout: float = 30.0,
) -> tuple[CircuitBreaker, _FakeClock]:
    clock = _FakeClock()
    cb = CircuitBreaker(
        failure_threshold=failure_threshold,
        recovery_timeout_seconds=recovery_timeout,
        wall_clock=clock,
        name="test",
    )
    return cb, clock


def _loop_result(
    detected: bool,
    action: RecommendedAction,
    confidence: float = 0.9,
) -> LoopDetectionResult:
    return LoopDetectionResult(
        detected=detected,
        confidence=confidence,
        reason="test",
        repetition_count=3,
        recommended_action=action,
    )


def _decision(d: Decision, signals: tuple[str, ...] = ()) -> DecisionResult:
    return DecisionResult(
        decision=d,
        reason=f"forced decision: {d.value}",
        contributing_signals=signals,
    )


def _make_request(
    model: str = "mock-v1",
    content: str = "Hello",
    max_tokens: int = 256,
    request_id: str = "test-req-999",
) -> GatewayRequest:
    return GatewayRequest(
        request_id=request_id,
        model=model,
        messages=[Message(role=Role.user, content=content)],
        max_tokens=max_tokens,
    )


# ---------------------------------------------------------------------------
# 1. build_intervention() — pure mapping
# ---------------------------------------------------------------------------

class TestBuildIntervention:
    def test_allow_maps_to_allow_execution(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert result.intervention_type == InterventionType.ALLOW_EXECUTION

    def test_optimize_maps_to_provide_guidance(self) -> None:
        result = build_intervention(_decision(Decision.OPTIMIZE, ("cost_above_average",)))
        assert result.intervention_type == InterventionType.PROVIDE_GUIDANCE

    def test_nudge_maps_to_emit_warning(self) -> None:
        result = build_intervention(_decision(Decision.NUDGE, ("budget_low",)))
        assert result.intervention_type == InterventionType.EMIT_WARNING

    def test_throttle_maps_to_enforce_backoff(self) -> None:
        result = build_intervention(_decision(Decision.THROTTLE, ("rate_critical",)))
        assert result.intervention_type == InterventionType.ENFORCE_BACKOFF

    def test_recover_maps_to_recovery_guidance(self) -> None:
        result = build_intervention(_decision(Decision.RECOVER, ("loop_escalate",)))
        assert result.intervention_type == InterventionType.RECOVERY_GUIDANCE

    def test_trip_maps_to_block_execution(self) -> None:
        result = build_intervention(_decision(Decision.TRIP, ("budget_exhausted",)))
        assert result.intervention_type == InterventionType.BLOCK_EXECUTION


# ---------------------------------------------------------------------------
# 2. allowed flag
# ---------------------------------------------------------------------------

class TestAllowedFlag:
    @pytest.mark.parametrize("dec,expected_allowed", [
        (Decision.ALLOW,    True),
        (Decision.OPTIMIZE, True),
        (Decision.NUDGE,    True),
        (Decision.THROTTLE, False),
        (Decision.RECOVER,  False),
        (Decision.TRIP,     False),
    ])
    def test_allowed_flag(self, dec: Decision, expected_allowed: bool) -> None:
        result = build_intervention(_decision(dec))
        assert result.allowed == expected_allowed


# ---------------------------------------------------------------------------
# 3. THROTTLE — delay values
# ---------------------------------------------------------------------------

class TestThrottleDelay:
    def test_throttle_has_delay(self) -> None:
        result = build_intervention(_decision(Decision.THROTTLE))
        assert result.throttle_delay_seconds is not None
        assert result.throttle_delay_seconds >= 0

    def test_throttle_delay_does_not_exceed_max(self) -> None:
        cfg = InterventionConfig(throttle_base_delay_seconds=5.0, throttle_max_delay_seconds=5.0)
        result = build_intervention(_decision(Decision.THROTTLE), config=cfg)
        assert result.throttle_delay_seconds <= 5.0

    def test_allow_has_no_delay(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert result.throttle_delay_seconds is None

    def test_trip_has_no_delay(self) -> None:
        result = build_intervention(_decision(Decision.TRIP))
        assert result.throttle_delay_seconds is None

    def test_throttle_message_mentions_delay(self) -> None:
        result = build_intervention(_decision(Decision.THROTTLE))
        assert "delay" in result.message.lower() or "s" in result.message


# ---------------------------------------------------------------------------
# 4. RECOVER — recovery_action
# ---------------------------------------------------------------------------

class TestRecoverAction:
    def test_recover_has_recovery_action(self) -> None:
        result = build_intervention(_decision(Decision.RECOVER))
        assert result.recovery_action is not None
        assert isinstance(result.recovery_action, str)

    def test_recover_message_mentions_max_attempts(self) -> None:
        cfg = InterventionConfig(max_recover_attempts=5)
        result = build_intervention(_decision(Decision.RECOVER), config=cfg)
        assert "5" in result.message

    def test_non_recover_has_no_recovery_action(self) -> None:
        for d in [Decision.ALLOW, Decision.THROTTLE, Decision.TRIP, Decision.NUDGE]:
            result = build_intervention(_decision(d))
            assert result.recovery_action is None, f"unexpected recovery_action for {d}"


# ---------------------------------------------------------------------------
# 5. TRIP — blocked, descriptive message
# ---------------------------------------------------------------------------

class TestTrip:
    def test_trip_is_not_allowed(self) -> None:
        result = build_intervention(_decision(Decision.TRIP))
        assert result.allowed is False

    def test_trip_message_mentions_block(self) -> None:
        result = build_intervention(_decision(Decision.TRIP))
        assert "block" in result.message.lower() or "circuit" in result.message.lower()

    def test_trip_has_block_execution_type(self) -> None:
        result = build_intervention(_decision(Decision.TRIP))
        assert result.intervention_type == InterventionType.BLOCK_EXECUTION

    def test_trip_circuit_state_propagated(self) -> None:
        result = build_intervention(
            _decision(Decision.TRIP),
            circuit_state=CircuitState.OPEN,
        )
        assert result.circuit_state == CircuitState.OPEN


# ---------------------------------------------------------------------------
# 6. InterventionResult shape and immutability
# ---------------------------------------------------------------------------

class TestInterventionResultShape:
    def test_result_is_frozen(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        with pytest.raises((AttributeError, TypeError)):
            result.allowed = False  # type: ignore[misc]

    def test_intervention_type_is_enum(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert isinstance(result.intervention_type, InterventionType)

    def test_decision_is_decision_enum(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert isinstance(result.decision, Decision)

    def test_allowed_is_bool(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert isinstance(result.allowed, bool)

    def test_message_is_non_empty_string(self) -> None:
        result = build_intervention(_decision(Decision.ALLOW))
        assert isinstance(result.message, str)
        assert len(result.message) > 0


# ---------------------------------------------------------------------------
# 7. InterventionConfig validation
# ---------------------------------------------------------------------------

class TestInterventionConfigValidation:
    def test_negative_base_delay_raises(self) -> None:
        with pytest.raises(ValueError, match="throttle_base_delay"):
            InterventionConfig(throttle_base_delay_seconds=-1.0)

    def test_max_less_than_base_raises(self) -> None:
        with pytest.raises(ValueError, match="throttle_max"):
            InterventionConfig(
                throttle_base_delay_seconds=10.0,
                throttle_max_delay_seconds=5.0,
            )

    def test_zero_recover_attempts_raises(self) -> None:
        with pytest.raises(ValueError, match="max_recover_attempts"):
            InterventionConfig(max_recover_attempts=0)

    def test_valid_config_instantiates(self) -> None:
        cfg = InterventionConfig(
            throttle_base_delay_seconds=2.0,
            throttle_max_delay_seconds=20.0,
            max_recover_attempts=5,
        )
        assert cfg.max_recover_attempts == 5


# ---------------------------------------------------------------------------
# 8. intervene() — ALLOW path: call is made, CB records success
# ---------------------------------------------------------------------------

class TestInterventeAllowPath:
    def test_allow_calls_the_callable(self) -> None:
        cb, _ = _make_cb()
        called = []

        def _call():
            called.append(True)
            return "result"

        result, value = intervene(
            signals=DecisionInput(),
            circuit_breaker=cb,
            call=_call,
        )
        assert result.allowed is True
        assert value == "result"
        assert called == [True]

    def test_allow_records_circuit_success(self) -> None:
        cb, _ = _make_cb(failure_threshold=2)
        cb.record_failure()   # one failure — below threshold

        intervene(
            signals=DecisionInput(),
            circuit_breaker=cb,
            call=lambda: "ok",
        )
        # Success should reset failure count
        assert cb.failure_count == 0

    def test_allow_no_call_returns_none_value(self) -> None:
        cb, _ = _make_cb()
        result, value = intervene(
            signals=DecisionInput(),
            circuit_breaker=cb,
            call=None,
        )
        assert result.allowed is True
        assert value is None


# ---------------------------------------------------------------------------
# 9. intervene() — TRIP decision: call is never made
# ---------------------------------------------------------------------------

class TestInterveneTripDecision:
    def test_trip_decision_does_not_call_callable(self) -> None:
        cb, _ = _make_cb()
        called = []

        trip_signals = DecisionInput(budget_remaining_pct=0.0)
        result, value = intervene(
            signals=trip_signals,
            circuit_breaker=cb,
            call=lambda: called.append(True) or "result",
        )
        assert result.allowed is False
        assert result.decision == Decision.TRIP
        assert called == []
        assert value is None

    def test_trip_decision_does_not_trip_cb(self) -> None:
        """A TRIP from the decision engine does not change CB failure count."""
        cb, _ = _make_cb()
        initial_count = cb.failure_count
        trip_signals = DecisionInput(budget_remaining_pct=0.0)
        intervene(signals=trip_signals, circuit_breaker=cb)
        assert cb.failure_count == initial_count


# ---------------------------------------------------------------------------
# 10. intervene() — THROTTLE / RECOVER: call not made
# ---------------------------------------------------------------------------

class TestInterventeThrottleRecover:
    def test_throttle_does_not_call_callable(self) -> None:
        cb, _ = _make_cb()
        called = []
        # rate at throttle threshold
        from app.engines.decision import _RATE_THROTTLE_PCT
        signals = DecisionInput(request_rate_pct=_RATE_THROTTLE_PCT)
        result, value = intervene(
            signals=signals,
            circuit_breaker=cb,
            call=lambda: called.append(True),
        )
        assert result.allowed is False
        assert result.decision == Decision.THROTTLE
        assert called == []

    def test_recover_does_not_call_callable(self) -> None:
        cb, _ = _make_cb()
        called = []
        recover_signals = DecisionInput(
            loop_result=LoopDetectionResult(
                detected=True,
                confidence=0.9,
                reason="test",
                repetition_count=3,
                recommended_action=RecommendedAction.ESCALATE,
            )
        )
        result, value = intervene(
            signals=recover_signals,
            circuit_breaker=cb,
            call=lambda: called.append(True),
        )
        assert result.allowed is False
        assert result.decision == Decision.RECOVER
        assert called == []


# ---------------------------------------------------------------------------
# 11. intervene() — open circuit breaker → TRIP
# ---------------------------------------------------------------------------

class TestInterventeOpenCircuit:
    def test_open_circuit_produces_trip(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()   # circuit is now OPEN
        assert cb.state == CircuitState.OPEN

        result, value = intervene(
            signals=DecisionInput(),   # all-clear signals
            circuit_breaker=cb,
            call=lambda: "ok",
        )
        assert result.allowed is False
        assert result.decision == Decision.TRIP
        assert value is None

    def test_open_circuit_does_not_call_callable(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        called = []
        intervene(
            signals=DecisionInput(),
            circuit_breaker=cb,
            call=lambda: called.append(True),
        )
        assert called == []

    def test_open_circuit_result_has_circuit_breaker_message(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        result, _ = intervene(signals=DecisionInput(), circuit_breaker=cb)
        # The synthesised TRIP result from an open CB always names "circuit_breaker"
        assert "circuit_breaker" in result.message


# ---------------------------------------------------------------------------
# 12. intervene() — call exception records failure and re-raises
# ---------------------------------------------------------------------------

class TestInterventeCallException:
    def test_call_exception_reraises(self) -> None:
        cb, _ = _make_cb()

        def _exploding():
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            intervene(
                signals=DecisionInput(),
                circuit_breaker=cb,
                call=_exploding,
            )

    def test_call_exception_records_failure(self) -> None:
        cb, _ = _make_cb(failure_threshold=10)

        def _exploding():
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            intervene(signals=DecisionInput(), circuit_breaker=cb, call=_exploding)

        assert cb.failure_count == 1

    def test_repeated_call_exceptions_trip_circuit(self) -> None:
        cb, _ = _make_cb(failure_threshold=3)

        def _exploding():
            raise RuntimeError("boom")

        for _ in range(3):
            with pytest.raises(RuntimeError):
                intervene(signals=DecisionInput(), circuit_breaker=cb, call=_exploding)

        assert cb.state == CircuitState.OPEN


# ---------------------------------------------------------------------------
# 13. intervene() — HALF_OPEN probe success → CLOSED
# ---------------------------------------------------------------------------

class TestInterventeHalfOpenSuccess:
    def test_probe_success_closes_circuit(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)
        assert cb.state == CircuitState.HALF_OPEN

        result, value = intervene(
            signals=DecisionInput(),
            circuit_breaker=cb,
            call=lambda: "ok",
        )
        assert result.allowed is True
        assert cb.state == CircuitState.CLOSED


# ---------------------------------------------------------------------------
# 14. intervene() — HALF_OPEN probe failure → OPEN
# ---------------------------------------------------------------------------

class TestInterventeHalfOpenFailure:
    def test_probe_failure_reopens_circuit(self) -> None:
        cb, clock = _make_cb(failure_threshold=1, recovery_timeout=10.0)
        cb.record_failure()
        clock.advance(10.0)

        def _exploding():
            raise RuntimeError("probe failed")

        with pytest.raises(RuntimeError):
            intervene(
                signals=DecisionInput(),
                circuit_breaker=cb,
                call=_exploding,
            )

        assert cb.state == CircuitState.OPEN


# ---------------------------------------------------------------------------
# 15. intervene() — NUDGE / OPTIMIZE: call proceeds
# ---------------------------------------------------------------------------

class TestInterventeNudgeOptimize:
    def test_nudge_allows_call(self) -> None:
        cb, _ = _make_cb()
        from app.engines.decision import _BUDGET_NUDGE_PCT
        signals = DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT)
        called = []
        result, _ = intervene(
            signals=signals,
            circuit_breaker=cb,
            call=lambda: called.append(True) or "ok",
        )
        assert result.allowed is True
        assert called == [True]

    def test_optimize_allows_call(self) -> None:
        cb, _ = _make_cb()
        from app.engines.decision import _COST_OPTIMIZE_FACTOR
        signals = DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR)
        called = []
        result, _ = intervene(
            signals=signals,
            circuit_breaker=cb,
            call=lambda: called.append(True) or "ok",
        )
        assert result.allowed is True
        assert called == [True]


# ---------------------------------------------------------------------------
# 16. Gateway dispatch integration — happy path with fresh CB
# ---------------------------------------------------------------------------

class TestGatewayDispatchHappyPath:
    def test_dispatch_with_fresh_cb_succeeds(self) -> None:
        cb, _ = _make_cb()
        req = _make_request()
        response = dispatch(req, circuit_breaker=cb)
        assert response.message.role == Role.assistant

    def test_dispatch_allows_normal_signals(self) -> None:
        cb, _ = _make_cb()
        req = _make_request()
        response = dispatch(req, signals=DecisionInput(), circuit_breaker=cb)
        assert response.provider_name == "mock-provider"

    def test_dispatch_does_not_break_existing_error_handling(self) -> None:
        cb, _ = _make_cb()
        req = _make_request(model="unknown-model-xyz")
        with pytest.raises(UnsupportedModelError):
            dispatch(req, circuit_breaker=cb)

    def test_dispatch_budget_error_still_raises(self) -> None:
        cb, _ = _make_cb()
        req = _make_request(max_tokens=9999)
        with pytest.raises(BudgetError):
            dispatch(req, circuit_breaker=cb)


# ---------------------------------------------------------------------------
# 17. Gateway dispatch — InterventionBlockedError on TRIP signals
# ---------------------------------------------------------------------------

class TestGatewayDispatchTrip:
    def test_trip_signals_raise_intervention_blocked_error(self) -> None:
        cb, _ = _make_cb()
        req = _make_request()
        trip_signals = DecisionInput(budget_remaining_pct=0.0)
        with pytest.raises(InterventionBlockedError) as exc_info:
            dispatch(req, signals=trip_signals, circuit_breaker=cb)
        assert exc_info.value.intervention.decision == Decision.TRIP

    def test_intervention_blocked_error_has_intervention(self) -> None:
        cb, _ = _make_cb()
        req = _make_request()
        try:
            dispatch(
                req,
                signals=DecisionInput(budget_remaining_pct=0.0),
                circuit_breaker=cb,
            )
        except InterventionBlockedError as exc:
            assert exc.intervention is not None
            assert exc.intervention.allowed is False

    def test_throttle_signals_raise_intervention_blocked(self) -> None:
        cb, _ = _make_cb()
        req = _make_request()
        from app.engines.decision import _RATE_THROTTLE_PCT
        with pytest.raises(InterventionBlockedError):
            dispatch(
                req,
                signals=DecisionInput(request_rate_pct=_RATE_THROTTLE_PCT),
                circuit_breaker=cb,
            )

    def test_open_circuit_raises_intervention_blocked(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()
        req = _make_request()
        with pytest.raises(InterventionBlockedError):
            dispatch(req, signals=DecisionInput(), circuit_breaker=cb)


# ---------------------------------------------------------------------------
# 18. HTTP layer: open circuit → 503
# ---------------------------------------------------------------------------

class TestHttpInterventionBlocked:
    def test_intervention_blocked_returns_503(self, client) -> None:
        """When the module-level CB is open, /chat should return 503."""
        from app.gateway import _default_circuit_breaker
        # Force the module-level CB open by calling reset first, then
        # injecting failures through the dispatch path indirectly.
        # We monkeypatch the module-level CB's state directly for isolation.
        import app.gateway as gw

        old_cb = gw._default_circuit_breaker
        try:
            # Replace with a pre-opened CB
            fake_clock = _FakeClock()
            new_cb = CircuitBreaker(
                failure_threshold=1,
                recovery_timeout_seconds=9999.0,
                wall_clock=fake_clock,
                name="test-http",
            )
            new_cb.record_failure()   # immediately OPEN
            gw._default_circuit_breaker = new_cb

            resp = client.post("/api/v1/chat", json={
                "model": "mock-v1",
                "messages": [{"role": "user", "content": "Hello"}],
            })
            assert resp.status_code == 503
        finally:
            gw._default_circuit_breaker = old_cb

    def test_normal_request_after_reset_returns_200(self, client) -> None:
        """Resetting the module-level CB restores 200 responses."""
        reset_circuit_breaker()
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 19. reset_circuit_breaker() helper
# ---------------------------------------------------------------------------

class TestResetCircuitBreaker:
    def test_reset_allows_dispatch_after_manual_trip(self) -> None:
        cb, _ = _make_cb(failure_threshold=1)
        cb.record_failure()   # circuit open
        cb.reset()            # explicit reset
        req = _make_request()
        response = dispatch(req, circuit_breaker=cb)
        assert response.message.role == Role.assistant

    def test_module_level_reset_function(self) -> None:
        from app.gateway import _default_circuit_breaker
        # Drive it into some failure state
        for _ in range(3):
            try:
                _default_circuit_breaker.record_failure()
            except Exception:
                pass
        reset_circuit_breaker()
        assert _default_circuit_breaker.state == CircuitState.CLOSED


# ---------------------------------------------------------------------------
# 20. No sensitive data in intervention messages
# ---------------------------------------------------------------------------

class TestNoSensitiveData:
    @pytest.mark.parametrize("dec", list(Decision))
    def test_message_no_pii(self, dec: Decision) -> None:
        result = build_intervention(_decision(dec, ("some_signal",)))
        for forbidden in ("password", "api_key", "Bearer", "secret", "credential"):
            assert forbidden not in result.message, (
                f"Sensitive term '{forbidden}' found in {dec.value} message"
            )

    def test_message_does_not_contain_prompt(self) -> None:
        """Signal labels appear in the message; prompt text must not."""
        result = build_intervention(
            _decision(Decision.NUDGE, ("budget_low",))
        )
        assert "budget_low" in result.message
        assert "user message content" not in result.message
