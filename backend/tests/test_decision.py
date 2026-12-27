"""
Tests for the TOKENFUSE Runtime Decision Engine (Milestone 7).

Coverage
--------
 1.  ALLOW — no signals, all None, all zero-pressure inputs.
 2.  TRIP  — budget exhausted (0.0), loop ABORT.
 3.  THROTTLE — budget critical (≤10 %), cost spike severe (≥5×),
                rate critical (≥90 %), loop BACKOFF.
 4.  RECOVER — loop ESCALATE.
 5.  NUDGE  — budget low (≤25 %), cost spike moderate (≥2×),
              rate elevated (≥75 %), loop WARN.
 6.  OPTIMIZE — cost slightly above average (≥1.5× but <2×).
 7.  Priority enforcement — highest-priority wins when multiple signals fire.
 8.  Missing / None signals — graceful fallback, no exception.
 9.  Invalid / boundary inputs — values clamped, no exception.
10.  DecisionResult shape and types.
11.  Contributing signals populated correctly.
12.  Reason string content — no PII, describes the decision.
13.  Determinism — same input always gives same output.
14.  TRIP beats everything when budget is zero regardless of other signals.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

from app.engines.decision import (
    Decision,
    DecisionInput,
    DecisionResult,
    decide,
    _BUDGET_NUDGE_PCT,
    _BUDGET_THROTTLE_PCT,
    _BUDGET_TRIP_PCT,
    _COST_NUDGE_FACTOR,
    _COST_OPTIMIZE_FACTOR,
    _COST_THROTTLE_FACTOR,
    _RATE_NUDGE_PCT,
    _RATE_THROTTLE_PCT,
)
from app.engines.loop_detector import (
    LoopDetectionResult,
    RecommendedAction,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _loop(
    detected: bool,
    recommended_action: RecommendedAction,
    confidence: float = 0.9,
    reason: str = "test",
    repetition_count: int = 3,
) -> LoopDetectionResult:
    return LoopDetectionResult(
        detected=detected,
        confidence=confidence,
        reason=reason,
        repetition_count=repetition_count,
        recommended_action=recommended_action,
    )


def _no_loop() -> LoopDetectionResult:
    return _loop(
        detected=False,
        recommended_action=RecommendedAction.CONTINUE,
        confidence=0.0,
        repetition_count=0,
    )


def _abort_loop() -> LoopDetectionResult:
    return _loop(detected=True, recommended_action=RecommendedAction.ABORT)


def _escalate_loop() -> LoopDetectionResult:
    return _loop(detected=True, recommended_action=RecommendedAction.ESCALATE)


def _backoff_loop() -> LoopDetectionResult:
    return _loop(detected=True, recommended_action=RecommendedAction.BACKOFF)


def _warn_loop() -> LoopDetectionResult:
    """detected=True with WARN recommended action → NUDGE."""
    return _loop(detected=True, recommended_action=RecommendedAction.WARN)


def _pre_warn_loop() -> LoopDetectionResult:
    """detected=False but WARN action — sub-threshold caution."""
    return _loop(detected=False, recommended_action=RecommendedAction.WARN,
                 confidence=0.35)


def _all_clear() -> DecisionInput:
    """All signals at safe/neutral values."""
    return DecisionInput(
        loop_result=_no_loop(),
        budget_remaining_pct=1.0,
        cost_spike_factor=1.0,
        request_rate_pct=0.0,
    )


# ---------------------------------------------------------------------------
# 1. ALLOW — normal / absent signals
# ---------------------------------------------------------------------------

class TestAllow:
    def test_all_none_signals_allow(self) -> None:
        result = decide(DecisionInput())
        assert result.decision == Decision.ALLOW

    def test_all_clear_signals_allow(self) -> None:
        result = decide(_all_clear())
        assert result.decision == Decision.ALLOW

    def test_no_loop_full_budget_allow(self) -> None:
        result = decide(DecisionInput(
            loop_result=_no_loop(),
            budget_remaining_pct=1.0,
        ))
        assert result.decision == Decision.ALLOW

    def test_low_rate_no_spike_allow(self) -> None:
        result = decide(DecisionInput(
            request_rate_pct=0.5,
            cost_spike_factor=1.0,
        ))
        assert result.decision == Decision.ALLOW

    def test_allow_contributing_signals_empty(self) -> None:
        result = decide(DecisionInput())
        assert result.contributing_signals == ()

    def test_budget_just_above_nudge_threshold_allow(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT + 0.01))
        assert result.decision == Decision.ALLOW

    def test_rate_just_below_nudge_threshold_allow(self) -> None:
        result = decide(DecisionInput(request_rate_pct=_RATE_NUDGE_PCT - 0.01))
        assert result.decision == Decision.ALLOW

    def test_spike_just_below_optimize_threshold_allow(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR - 0.01))
        assert result.decision == Decision.ALLOW


# ---------------------------------------------------------------------------
# 2. TRIP
# ---------------------------------------------------------------------------

class TestTrip:
    def test_budget_exactly_zero_trips(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        assert result.decision == Decision.TRIP

    def test_budget_negative_clamped_to_zero_trips(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=-0.5))
        assert result.decision == Decision.TRIP

    def test_loop_abort_trips(self) -> None:
        result = decide(DecisionInput(loop_result=_abort_loop()))
        assert result.decision == Decision.TRIP

    def test_trip_beats_throttle_when_budget_zero_and_rate_critical(self) -> None:
        result = decide(DecisionInput(
            budget_remaining_pct=0.0,
            request_rate_pct=1.0,
        ))
        assert result.decision == Decision.TRIP

    def test_trip_beats_recover_when_budget_zero_and_loop_escalate(self) -> None:
        result = decide(DecisionInput(
            budget_remaining_pct=0.0,
            loop_result=_escalate_loop(),
        ))
        assert result.decision == Decision.TRIP

    def test_trip_beats_all_other_decisions(self) -> None:
        """With budget=0 and every other signal also firing, still TRIP."""
        result = decide(DecisionInput(
            loop_result=_abort_loop(),
            budget_remaining_pct=0.0,
            cost_spike_factor=10.0,
            request_rate_pct=1.0,
        ))
        assert result.decision == Decision.TRIP

    def test_trip_signal_in_contributing(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        assert any("budget_exhausted" in s or "loop_abort" in s
                   for s in result.contributing_signals)


# ---------------------------------------------------------------------------
# 3. THROTTLE
# ---------------------------------------------------------------------------

class TestThrottle:
    def test_budget_at_throttle_threshold_throttles(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_THROTTLE_PCT))
        assert result.decision == Decision.THROTTLE

    def test_budget_just_inside_throttle_range_throttles(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_THROTTLE_PCT - 0.01))
        assert result.decision == Decision.THROTTLE

    def test_budget_just_above_throttle_no_throttle(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_THROTTLE_PCT + 0.01))
        # Should be NUDGE (still below NUDGE threshold), not THROTTLE
        assert result.decision != Decision.THROTTLE

    def test_cost_spike_at_throttle_factor_throttles(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_THROTTLE_FACTOR))
        assert result.decision == Decision.THROTTLE

    def test_cost_spike_above_throttle_factor_throttles(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_THROTTLE_FACTOR + 1.0))
        assert result.decision == Decision.THROTTLE

    def test_rate_at_throttle_pct_throttles(self) -> None:
        result = decide(DecisionInput(request_rate_pct=_RATE_THROTTLE_PCT))
        assert result.decision == Decision.THROTTLE

    def test_rate_above_throttle_pct_throttles(self) -> None:
        result = decide(DecisionInput(request_rate_pct=1.0))
        assert result.decision == Decision.THROTTLE

    def test_loop_backoff_throttles(self) -> None:
        result = decide(DecisionInput(loop_result=_backoff_loop()))
        assert result.decision == Decision.THROTTLE

    def test_throttle_beats_recover(self) -> None:
        result = decide(DecisionInput(
            loop_result=_escalate_loop(),
            request_rate_pct=1.0,
        ))
        assert result.decision == Decision.THROTTLE

    def test_throttle_beats_nudge(self) -> None:
        result = decide(DecisionInput(
            budget_remaining_pct=_BUDGET_THROTTLE_PCT,  # throttle
            cost_spike_factor=_COST_NUDGE_FACTOR,       # nudge
        ))
        assert result.decision == Decision.THROTTLE

    def test_throttle_signal_in_contributing(self) -> None:
        result = decide(DecisionInput(request_rate_pct=1.0))
        assert len(result.contributing_signals) > 0


# ---------------------------------------------------------------------------
# 4. RECOVER
# ---------------------------------------------------------------------------

class TestRecover:
    def test_loop_escalate_recovers(self) -> None:
        result = decide(DecisionInput(loop_result=_escalate_loop()))
        assert result.decision == Decision.RECOVER

    def test_recover_beats_nudge(self) -> None:
        result = decide(DecisionInput(
            loop_result=_escalate_loop(),           # recover
            budget_remaining_pct=_BUDGET_NUDGE_PCT, # nudge
        ))
        assert result.decision == Decision.RECOVER

    def test_recover_beats_optimize(self) -> None:
        result = decide(DecisionInput(
            loop_result=_escalate_loop(),
            cost_spike_factor=_COST_OPTIMIZE_FACTOR,
        ))
        assert result.decision == Decision.RECOVER

    def test_recover_loses_to_throttle(self) -> None:
        result = decide(DecisionInput(
            loop_result=_escalate_loop(),           # recover
            request_rate_pct=1.0,                   # throttle
        ))
        assert result.decision == Decision.THROTTLE

    def test_recover_loses_to_trip(self) -> None:
        result = decide(DecisionInput(
            loop_result=_abort_loop(),              # trip
            budget_remaining_pct=_BUDGET_THROTTLE_PCT,  # throttle
        ))
        # TRIP wins
        assert result.decision == Decision.TRIP

    def test_recover_contributing_signal_present(self) -> None:
        result = decide(DecisionInput(loop_result=_escalate_loop()))
        assert "loop_escalate" in result.contributing_signals


# ---------------------------------------------------------------------------
# 5. NUDGE
# ---------------------------------------------------------------------------

class TestNudge:
    def test_budget_at_nudge_threshold_nudges(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT))
        assert result.decision == Decision.NUDGE

    def test_budget_between_throttle_and_nudge_nudges(self) -> None:
        mid = (_BUDGET_THROTTLE_PCT + _BUDGET_NUDGE_PCT) / 2
        result = decide(DecisionInput(budget_remaining_pct=mid))
        assert result.decision == Decision.NUDGE

    def test_cost_spike_at_nudge_factor_nudges(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_NUDGE_FACTOR))
        assert result.decision == Decision.NUDGE

    def test_cost_spike_between_nudge_and_throttle_nudges(self) -> None:
        mid = (_COST_NUDGE_FACTOR + _COST_THROTTLE_FACTOR) / 2
        result = decide(DecisionInput(cost_spike_factor=mid))
        assert result.decision == Decision.NUDGE

    def test_rate_at_nudge_pct_nudges(self) -> None:
        result = decide(DecisionInput(request_rate_pct=_RATE_NUDGE_PCT))
        assert result.decision == Decision.NUDGE

    def test_rate_between_nudge_and_throttle_nudges(self) -> None:
        mid = (_RATE_NUDGE_PCT + _RATE_THROTTLE_PCT) / 2
        result = decide(DecisionInput(request_rate_pct=mid))
        assert result.decision == Decision.NUDGE

    def test_loop_warn_detected_nudges(self) -> None:
        result = decide(DecisionInput(loop_result=_warn_loop()))
        assert result.decision == Decision.NUDGE

    def test_loop_pre_warn_undetected_nudges(self) -> None:
        result = decide(DecisionInput(loop_result=_pre_warn_loop()))
        assert result.decision == Decision.NUDGE

    def test_nudge_beats_optimize(self) -> None:
        result = decide(DecisionInput(
            budget_remaining_pct=_BUDGET_NUDGE_PCT,  # nudge
            cost_spike_factor=_COST_OPTIMIZE_FACTOR, # optimize
        ))
        assert result.decision == Decision.NUDGE

    def test_nudge_loses_to_recover(self) -> None:
        result = decide(DecisionInput(
            loop_result=_escalate_loop(),             # recover
            budget_remaining_pct=_BUDGET_NUDGE_PCT,  # nudge
        ))
        assert result.decision == Decision.RECOVER


# ---------------------------------------------------------------------------
# 6. OPTIMIZE
# ---------------------------------------------------------------------------

class TestOptimize:
    def test_cost_at_optimize_factor_optimizes(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR))
        assert result.decision == Decision.OPTIMIZE

    def test_cost_just_below_nudge_still_optimizes(self) -> None:
        below_nudge = _COST_NUDGE_FACTOR - 0.01
        result = decide(DecisionInput(cost_spike_factor=below_nudge))
        assert result.decision == Decision.OPTIMIZE

    def test_cost_at_nudge_threshold_not_optimize(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_NUDGE_FACTOR))
        assert result.decision != Decision.OPTIMIZE

    def test_optimize_loses_to_nudge(self) -> None:
        result = decide(DecisionInput(
            cost_spike_factor=_COST_OPTIMIZE_FACTOR,  # optimize
            request_rate_pct=_RATE_NUDGE_PCT,          # nudge
        ))
        assert result.decision == Decision.NUDGE

    def test_optimize_loses_to_throttle(self) -> None:
        result = decide(DecisionInput(
            cost_spike_factor=_COST_OPTIMIZE_FACTOR,
            request_rate_pct=_RATE_THROTTLE_PCT,
        ))
        assert result.decision == Decision.THROTTLE

    def test_optimize_loses_to_trip(self) -> None:
        result = decide(DecisionInput(
            cost_spike_factor=_COST_OPTIMIZE_FACTOR,
            budget_remaining_pct=0.0,
        ))
        assert result.decision == Decision.TRIP

    def test_optimize_contributing_signal_present(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR))
        assert "cost_above_average" in result.contributing_signals


# ---------------------------------------------------------------------------
# 7. Priority enforcement — comprehensive cross-checks
# ---------------------------------------------------------------------------

class TestPriorityEnforcement:
    @pytest.mark.parametrize("higher, lower", [
        # TRIP > everything
        (
            DecisionInput(budget_remaining_pct=0.0),                    # TRIP
            DecisionInput(request_rate_pct=1.0),                        # THROTTLE
        ),
        (
            DecisionInput(loop_result=_abort_loop()),                   # TRIP
            DecisionInput(loop_result=_escalate_loop()),                # RECOVER
        ),
        # THROTTLE > RECOVER
        (
            DecisionInput(request_rate_pct=1.0),                        # THROTTLE
            DecisionInput(loop_result=_escalate_loop()),                # RECOVER
        ),
        # THROTTLE > NUDGE
        (
            DecisionInput(budget_remaining_pct=_BUDGET_THROTTLE_PCT),   # THROTTLE
            DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT),      # NUDGE
        ),
        # RECOVER > NUDGE
        (
            DecisionInput(loop_result=_escalate_loop()),                # RECOVER
            DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT),      # NUDGE
        ),
        # NUDGE > OPTIMIZE
        (
            DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT),      # NUDGE
            DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR),     # OPTIMIZE
        ),
        # OPTIMIZE > ALLOW
        (
            DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR),     # OPTIMIZE
            DecisionInput(),                                             # ALLOW
        ),
    ])
    def test_higher_priority_wins_over_lower(
        self, higher: DecisionInput, lower: DecisionInput
    ) -> None:
        # Combine the two signal sets (higher-priority should win)
        combined = DecisionInput(
            loop_result=higher.loop_result or lower.loop_result,
            budget_remaining_pct=(
                higher.budget_remaining_pct
                if higher.budget_remaining_pct is not None
                else lower.budget_remaining_pct
            ),
            cost_spike_factor=(
                higher.cost_spike_factor
                if higher.cost_spike_factor is not None
                else lower.cost_spike_factor
            ),
            request_rate_pct=(
                higher.request_rate_pct
                if higher.request_rate_pct is not None
                else lower.request_rate_pct
            ),
        )
        expected = decide(higher).decision
        result   = decide(combined)
        assert result.decision == expected, (
            f"Expected {expected} to beat lower-priority signal; "
            f"got {result.decision}"
        )

    def test_all_six_decisions_reachable(self) -> None:
        """Every Decision value must be reachable through decide()."""
        cases = [
            DecisionInput(),                                             # ALLOW
            DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR),     # OPTIMIZE
            DecisionInput(budget_remaining_pct=_BUDGET_NUDGE_PCT),      # NUDGE
            DecisionInput(loop_result=_escalate_loop()),                # RECOVER
            DecisionInput(request_rate_pct=_RATE_THROTTLE_PCT),         # THROTTLE
            DecisionInput(budget_remaining_pct=0.0),                    # TRIP
        ]
        seen = {decide(c).decision for c in cases}
        assert seen == set(Decision)


# ---------------------------------------------------------------------------
# 8. Missing / None signals
# ---------------------------------------------------------------------------

class TestMissingSignals:
    def test_none_loop_result_no_exception(self) -> None:
        result = decide(DecisionInput(loop_result=None))
        assert isinstance(result, DecisionResult)

    def test_none_budget_no_exception(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=None))
        assert isinstance(result, DecisionResult)

    def test_none_spike_no_exception(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=None))
        assert isinstance(result, DecisionResult)

    def test_none_rate_no_exception(self) -> None:
        result = decide(DecisionInput(request_rate_pct=None))
        assert isinstance(result, DecisionResult)

    def test_all_none_no_exception(self) -> None:
        result = decide(DecisionInput())
        assert isinstance(result, DecisionResult)

    def test_none_budget_treated_as_full(self) -> None:
        """None budget → defaults to 1.0 → no budget pressure → ALLOW."""
        result = decide(DecisionInput(budget_remaining_pct=None))
        assert result.decision == Decision.ALLOW

    def test_none_spike_treated_as_no_spike(self) -> None:
        """None spike → defaults to 1.0 → no cost pressure → ALLOW."""
        result = decide(DecisionInput(cost_spike_factor=None))
        assert result.decision == Decision.ALLOW

    def test_none_rate_treated_as_zero(self) -> None:
        """None rate → defaults to 0.0 → no rate pressure → ALLOW."""
        result = decide(DecisionInput(request_rate_pct=None))
        assert result.decision == Decision.ALLOW


# ---------------------------------------------------------------------------
# 9. Invalid / boundary inputs
# ---------------------------------------------------------------------------

class TestBoundaryInputs:
    def test_budget_above_one_clamped_to_full(self) -> None:
        """budget > 1.0 is clamped to 1.0 — no pressure."""
        result = decide(DecisionInput(budget_remaining_pct=2.0))
        assert result.decision == Decision.ALLOW

    def test_budget_exactly_one_allows(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=1.0))
        assert result.decision == Decision.ALLOW

    def test_rate_above_one_clamped_to_one(self) -> None:
        """rate > 1.0 is clamped to 1.0 — still triggers THROTTLE."""
        result = decide(DecisionInput(request_rate_pct=5.0))
        assert result.decision == Decision.THROTTLE

    def test_spike_negative_clamped_to_zero(self) -> None:
        """Negative spike treated as 0 — no pressure, ALLOW."""
        result = decide(DecisionInput(cost_spike_factor=-1.0))
        assert result.decision == Decision.ALLOW

    def test_spike_zero_allows(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=0.0))
        assert result.decision == Decision.ALLOW

    def test_spike_exactly_at_optimize_threshold(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR))
        assert result.decision == Decision.OPTIMIZE

    def test_spike_just_below_optimize_threshold_allows(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR - 0.001))
        assert result.decision == Decision.ALLOW

    def test_budget_exactly_at_throttle_threshold(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=_BUDGET_THROTTLE_PCT))
        assert result.decision == Decision.THROTTLE

    def test_budget_just_above_throttle_nudges(self) -> None:
        above = _BUDGET_THROTTLE_PCT + 0.001
        result = decide(DecisionInput(budget_remaining_pct=above))
        assert result.decision == Decision.NUDGE

    def test_rate_exactly_at_throttle_threshold(self) -> None:
        result = decide(DecisionInput(request_rate_pct=_RATE_THROTTLE_PCT))
        assert result.decision == Decision.THROTTLE

    def test_loop_detected_false_with_continue_action_no_signal(self) -> None:
        """detected=False + CONTINUE recommended → no loop signal added."""
        result = decide(DecisionInput(loop_result=_no_loop()))
        assert result.decision == Decision.ALLOW

    def test_very_large_spike_throttles(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=1_000.0))
        assert result.decision == Decision.THROTTLE


# ---------------------------------------------------------------------------
# 10. DecisionResult shape and types
# ---------------------------------------------------------------------------

class TestResultShape:
    def test_decision_is_decision_enum(self) -> None:
        result = decide(DecisionInput())
        assert isinstance(result.decision, Decision)

    def test_reason_is_non_empty_string(self) -> None:
        result = decide(DecisionInput())
        assert isinstance(result.reason, str)
        assert len(result.reason) > 0

    def test_contributing_signals_is_tuple(self) -> None:
        result = decide(DecisionInput())
        assert isinstance(result.contributing_signals, tuple)

    def test_result_is_frozen(self) -> None:
        result = decide(DecisionInput())
        with pytest.raises((AttributeError, TypeError)):
            result.decision = Decision.TRIP  # type: ignore[misc]

    def test_all_decision_values_are_strings(self) -> None:
        for d in Decision:
            assert isinstance(d.value, str)

    def test_decision_input_is_frozen(self) -> None:
        di = DecisionInput()
        with pytest.raises((AttributeError, TypeError)):
            di.budget_remaining_pct = 0.5  # type: ignore[misc]

    def test_contributing_signals_are_strings(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        for s in result.contributing_signals:
            assert isinstance(s, str)


# ---------------------------------------------------------------------------
# 11. Contributing signals content
# ---------------------------------------------------------------------------

class TestContributingSignals:
    def test_allow_has_no_contributing_signals(self) -> None:
        result = decide(DecisionInput())
        assert result.contributing_signals == ()

    def test_budget_exhausted_in_signals(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        assert "budget_exhausted" in result.contributing_signals

    def test_rate_critical_in_signals(self) -> None:
        result = decide(DecisionInput(request_rate_pct=1.0))
        assert "rate_critical" in result.contributing_signals

    def test_multiple_signals_all_present(self) -> None:
        """When two signals fire (budget low + rate elevated) both appear."""
        result = decide(DecisionInput(
            budget_remaining_pct=_BUDGET_NUDGE_PCT,
            request_rate_pct=_RATE_NUDGE_PCT,
        ))
        assert "budget_low" in result.contributing_signals
        assert "rate_elevated" in result.contributing_signals

    def test_no_duplicate_signals(self) -> None:
        """contributing_signals must not repeat the same label."""
        result = decide(DecisionInput(
            budget_remaining_pct=0.0,
            request_rate_pct=1.0,
        ))
        assert len(result.contributing_signals) == len(set(result.contributing_signals))

    def test_loop_abort_signal_present_on_trip(self) -> None:
        result = decide(DecisionInput(loop_result=_abort_loop()))
        assert "loop_abort" in result.contributing_signals

    def test_loop_escalate_signal_present_on_recover(self) -> None:
        result = decide(DecisionInput(loop_result=_escalate_loop()))
        assert "loop_escalate" in result.contributing_signals

    def test_cost_above_average_in_signals_on_optimize(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR))
        assert "cost_above_average" in result.contributing_signals

    def test_cost_spike_severe_in_signals_on_throttle(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=_COST_THROTTLE_FACTOR))
        assert "cost_spike_severe" in result.contributing_signals


# ---------------------------------------------------------------------------
# 12. Reason string — no PII, describes decision
# ---------------------------------------------------------------------------

class TestReasonString:
    def test_reason_mentions_decision_name(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        assert result.decision.value in result.reason

    def test_reason_mentions_signal_label(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        # At least one contributing signal label appears in the reason
        assert any(s in result.reason for s in result.contributing_signals)

    def test_reason_no_pii(self) -> None:
        result = decide(DecisionInput(budget_remaining_pct=0.0))
        for forbidden in ("password", "api_key", "Bearer", "secret", "token",
                          "credential", "prompt", "content"):
            assert forbidden not in result.reason

    def test_allow_reason_is_informative(self) -> None:
        result = decide(DecisionInput())
        assert len(result.reason) > 10


# ---------------------------------------------------------------------------
# 13. Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_same_input_same_output_multiple_calls(self) -> None:
        signals = DecisionInput(
            loop_result=_escalate_loop(),
            budget_remaining_pct=0.15,
            cost_spike_factor=3.0,
            request_rate_pct=0.8,
        )
        results = [decide(signals) for _ in range(10)]
        decisions = {r.decision for r in results}
        assert len(decisions) == 1

    def test_different_inputs_can_give_different_outputs(self) -> None:
        a = decide(DecisionInput(budget_remaining_pct=0.0))   # TRIP
        b = decide(DecisionInput(budget_remaining_pct=1.0))   # ALLOW
        assert a.decision != b.decision

    def test_input_not_mutated_by_decide(self) -> None:
        signals = DecisionInput(budget_remaining_pct=0.5)
        _ = decide(signals)
        # Frozen dataclass; just verify no exception and value unchanged
        assert signals.budget_remaining_pct == 0.5


# ---------------------------------------------------------------------------
# 14. TRIP beats everything
# ---------------------------------------------------------------------------

class TestTripDominance:
    @pytest.mark.parametrize("extra_signal", [
        {"request_rate_pct": 1.0},
        {"cost_spike_factor": 100.0},
        {"loop_result": _escalate_loop()},
        {"loop_result": _backoff_loop()},
        {"loop_result": _warn_loop()},
    ])
    def test_budget_zero_always_trips_regardless_of_other_signals(
        self, extra_signal: dict
    ) -> None:
        signals = DecisionInput(budget_remaining_pct=0.0, **extra_signal)
        result = decide(signals)
        assert result.decision == Decision.TRIP

    def test_loop_abort_always_trips_regardless_of_other_signals(self) -> None:
        signals = DecisionInput(
            loop_result=_abort_loop(),
            budget_remaining_pct=0.5,
            cost_spike_factor=4.9,
            request_rate_pct=0.89,
        )
        result = decide(signals)
        assert result.decision == Decision.TRIP
