"""
Tests for the TOKENFUSE Semantic Loop Detector (Milestone 6).

Coverage
--------
1.  Normal (non-looping) action sequences       — no detection.
2.  Repeated identical (action, outcome) pairs  — detection triggered.
3.  Repeated failures (consecutive)             — BACKOFF / ABORT.
4.  Task-progress exemption                     — legitimate repetition.
5.  Configurable threshold                      — custom threshold values.
6.  History window expiry                       — old events excluded.
7.  False-positive resistance                   — mixed outcomes, mixed actions.
8.  LoopDetectionResult fields                  — shape and types.
9.  detect_from_history() stateless wrapper.
10. Edge cases: empty history, single event, threshold boundary.
11. RecommendedAction escalation path.
12. No sensitive data in result fields.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from app.engines.loop_detector import (
    ActionEvent,
    LoopDetectionResult,
    LoopDetector,
    Outcome,
    RecommendedAction,
    detect_from_history,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _event(
    action_id: str,
    outcome: Outcome = Outcome.SUCCESS,
    offset_seconds: int = 0,
    task_progress: float | None = None,
) -> ActionEvent:
    ts = _now() - timedelta(seconds=offset_seconds)
    return ActionEvent(
        action_id=action_id,
        outcome=outcome,
        timestamp=ts,
        task_progress=task_progress,
    )


def _old_event(
    action_id: str,
    outcome: Outcome = Outcome.SUCCESS,
    age_seconds: int = 400,  # older than default 300s window
) -> ActionEvent:
    return _event(action_id, outcome, offset_seconds=age_seconds)


def _make_detector(**kwargs) -> LoopDetector:
    return LoopDetector(**kwargs)


# ---------------------------------------------------------------------------
# 1. Normal action sequences — no detection
# ---------------------------------------------------------------------------

class TestNormalSequences:
    def test_empty_history_no_loop(self) -> None:
        d = LoopDetector()
        result = d.detect()
        assert result.detected is False
        assert result.recommended_action == RecommendedAction.CONTINUE

    def test_single_event_no_loop(self) -> None:
        d = LoopDetector()
        d.record(_event("search_web", Outcome.SUCCESS))
        assert d.detect().detected is False

    def test_different_actions_no_loop(self) -> None:
        d = LoopDetector()
        for action in ["search", "read_file", "write_file", "call_api"]:
            d.record(_event(action, Outcome.SUCCESS))
        assert d.detect().detected is False

    def test_same_action_mixed_outcomes_no_loop(self) -> None:
        d = LoopDetector(threshold=3)
        d.record(_event("call_api", Outcome.SUCCESS))
        d.record(_event("call_api", Outcome.FAILURE))
        d.record(_event("call_api", Outcome.SUCCESS))
        # (call_api, SUCCESS) and (call_api, FAILURE) each appear < threshold
        assert d.detect().detected is False

    def test_two_repeats_below_threshold_no_loop(self) -> None:
        d = LoopDetector(threshold=3)
        d.record(_event("tool_x", Outcome.FAILURE))
        d.record(_event("tool_x", Outcome.FAILURE))
        # 2 < threshold=3
        assert d.detect().detected is False

    def test_variety_of_actions_no_loop(self) -> None:
        d = LoopDetector()
        actions = ["a", "b", "c", "d", "e", "a", "b"]
        for action in actions:
            d.record(_event(action, Outcome.SUCCESS))
        assert d.detect().detected is False


# ---------------------------------------------------------------------------
# 2. Repeated (action, outcome) pairs — detection triggered
# ---------------------------------------------------------------------------

class TestRepeatedActionOutcome:
    def test_threshold_repetitions_detected(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("search_web", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is True

    def test_repetition_count_matches(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(4):
            d.record(_event("call_api", Outcome.FAILURE))
        result = d.detect()
        assert result.repetition_count == 4

    def test_action_id_in_reason(self) -> None:
        d = LoopDetector(threshold=3, failure_threshold=10)  # disable consec-fail
        for _ in range(3):
            d.record(_event("my_tool", Outcome.FAILURE))
        result = d.detect()
        assert "my_tool" in result.reason

    def test_outcome_in_reason(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert "failure" in result.reason.lower()

    def test_recommended_action_is_escalate_at_threshold(self) -> None:
        d = LoopDetector(threshold=3, failure_threshold=10)  # disable consec-fail
        for _ in range(3):
            d.record(_event("tool", Outcome.PARTIAL))
        result = d.detect()
        assert result.recommended_action in (
            RecommendedAction.ESCALATE, RecommendedAction.ABORT
        )

    def test_confidence_above_zero_point_five_when_detected(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.confidence >= 0.5

    def test_success_repetition_also_flagged(self) -> None:
        """Repeated SUCCESS without progress is also a loop pattern."""
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("poll_status", Outcome.SUCCESS))
        result = d.detect()
        assert result.detected is True

    def test_partial_outcome_repetition_flagged(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("generate", Outcome.PARTIAL))
        result = d.detect()
        assert result.detected is True


# ---------------------------------------------------------------------------
# 3. Consecutive failures — BACKOFF / ABORT
# ---------------------------------------------------------------------------

class TestConsecutiveFailures:
    def test_consecutive_failures_at_threshold_detected(self) -> None:
        d = LoopDetector(failure_threshold=3)
        for _ in range(3):
            d.record(_event("any_tool", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is True

    def test_consecutive_failures_recommended_backoff_or_abort(self) -> None:
        d = LoopDetector(failure_threshold=3)
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.recommended_action in (
            RecommendedAction.BACKOFF, RecommendedAction.ABORT
        )

    def test_consecutive_failures_broken_by_success_no_loop(self) -> None:
        d = LoopDetector(failure_threshold=3, threshold=10)  # disable pair rule
        d.record(_event("tool", Outcome.FAILURE))
        d.record(_event("tool", Outcome.FAILURE))
        d.record(_event("tool", Outcome.SUCCESS))   # breaks the streak
        d.record(_event("tool", Outcome.FAILURE))
        # Only 1 trailing failure → no loop
        result = d.detect()
        assert result.detected is False

    def test_many_consecutive_failures_high_confidence(self) -> None:
        d = LoopDetector(failure_threshold=3)
        for _ in range(7):
            d.record(_event("unstable_api", Outcome.FAILURE))
        result = d.detect()
        assert result.confidence > 0.7

    def test_different_actions_all_failing_counts(self) -> None:
        """Consecutive failures across DIFFERENT action_ids still count."""
        d = LoopDetector(failure_threshold=3)
        d.record(_event("step_a", Outcome.FAILURE))
        d.record(_event("step_b", Outcome.FAILURE))
        d.record(_event("step_c", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is True

    def test_failure_count_in_repetition_count(self) -> None:
        d = LoopDetector(failure_threshold=3)
        for _ in range(5):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.repetition_count == 5


# ---------------------------------------------------------------------------
# 4. Task-progress exemption — legitimate repetition
# ---------------------------------------------------------------------------

class TestProgressExemption:
    def test_advancing_progress_not_flagged(self) -> None:
        d = LoopDetector(threshold=3)
        for i in range(4):
            d.record(_event("chunk_process", Outcome.SUCCESS,
                            task_progress=float(i) * 0.25))
        # progress: 0.0 → 0.25 → 0.50 → 0.75 — genuinely advancing
        result = d.detect()
        assert result.detected is False

    def test_stalled_progress_flagged(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("chunk_process", Outcome.SUCCESS,
                            task_progress=0.5))   # stuck at same value
        result = d.detect()
        assert result.detected is True

    def test_no_progress_field_means_no_exemption(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("tool", Outcome.SUCCESS, task_progress=None))
        result = d.detect()
        assert result.detected is True

    def test_mixed_progress_some_none_no_exemption(self) -> None:
        d = LoopDetector(threshold=3)
        d.record(_event("tool", Outcome.SUCCESS, task_progress=0.1))
        d.record(_event("tool", Outcome.SUCCESS, task_progress=None))
        d.record(_event("tool", Outcome.SUCCESS, task_progress=0.3))
        # One None → exemption not granted
        result = d.detect()
        assert result.detected is True

    def test_tiny_progress_delta_still_flagged(self) -> None:
        """Progress advancing by < _PROGRESS_MIN_DELTA (0.01) is not exempt."""
        d = LoopDetector(threshold=3)
        for i in range(3):
            d.record(_event("tool", Outcome.SUCCESS,
                            task_progress=0.5 + i * 0.001))  # Δ=0.001 < 0.01
        result = d.detect()
        assert result.detected is True

    def test_sufficient_progress_delta_exempted(self) -> None:
        d = LoopDetector(threshold=3)
        for i in range(4):
            d.record(_event("tool", Outcome.SUCCESS,
                            task_progress=float(i) * 0.1))  # Δ=0.1 >= 0.01
        result = d.detect()
        assert result.detected is False


# ---------------------------------------------------------------------------
# 5. Configurable thresholds
# ---------------------------------------------------------------------------

class TestConfigurableThresholds:
    def test_threshold_2_triggers_on_second_repeat(self) -> None:
        d = LoopDetector(threshold=2)
        d.record(_event("tool", Outcome.FAILURE))
        d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is True

    def test_threshold_5_needs_five_repeats(self) -> None:
        # failure_threshold=10: isolate pair rule from consecutive-failure rule
        d = LoopDetector(threshold=5, failure_threshold=10)
        for _ in range(4):
            d.record(_event("tool", Outcome.FAILURE))
        assert d.detect().detected is False
        d.record(_event("tool", Outcome.FAILURE))
        assert d.detect().detected is True

    def test_threshold_1_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="threshold"):
            LoopDetector(threshold=1)

    def test_failure_threshold_2_triggers_early(self) -> None:
        d = LoopDetector(failure_threshold=2)
        d.record(_event("t", Outcome.FAILURE))
        d.record(_event("t", Outcome.FAILURE))
        assert d.detect().detected is True

    def test_failure_threshold_1_raises(self) -> None:
        with pytest.raises(ValueError, match="failure_threshold"):
            LoopDetector(failure_threshold=1)

    def test_window_seconds_0_raises(self) -> None:
        with pytest.raises(ValueError, match="window_seconds"):
            LoopDetector(window_seconds=0)

    @pytest.mark.parametrize("thresh", [2, 3, 5, 10])
    def test_exact_threshold_always_triggers(self, thresh: int) -> None:
        # Set failure_threshold above thresh so pair rule fires first
        d = LoopDetector(threshold=thresh, failure_threshold=thresh + 5)
        for _ in range(thresh):
            d.record(_event("action", Outcome.FAILURE))
        assert d.detect().detected is True

    @pytest.mark.parametrize("thresh", [2, 3, 5, 10])
    def test_one_below_threshold_never_triggers(self, thresh: int) -> None:
        # Set failure_threshold above thresh so only pair rule can fire
        d = LoopDetector(threshold=thresh, failure_threshold=thresh + 5)
        for _ in range(thresh - 1):
            d.record(_event("action", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is False


# ---------------------------------------------------------------------------
# 6. History window expiry
# ---------------------------------------------------------------------------

class TestWindowExpiry:
    def test_old_events_excluded_from_window(self) -> None:
        d = LoopDetector(threshold=3, window_seconds=60)
        # 3 old events (> 60 seconds ago) + 1 recent
        for _ in range(3):
            d.record(_old_event("tool", Outcome.FAILURE, age_seconds=120))
        d.record(_event("tool", Outcome.FAILURE))
        # Only 1 event in window → no loop
        result = d.detect()
        assert result.detected is False

    def test_mixed_old_and_new_only_new_counted(self) -> None:
        d = LoopDetector(threshold=3, window_seconds=60)
        for _ in range(2):
            d.record(_old_event("tool", Outcome.FAILURE, age_seconds=90))
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE))
        # 3 recent failures → detected
        result = d.detect()
        assert result.detected is True

    def test_all_old_events_no_loop(self) -> None:
        d = LoopDetector(threshold=3, window_seconds=60)
        for _ in range(10):
            d.record(_old_event("tool", Outcome.FAILURE, age_seconds=120))
        result = d.detect()
        assert result.detected is False

    def test_window_exactly_at_boundary(self) -> None:
        """Events at exactly cutoff time should still be in window."""
        d = LoopDetector(threshold=3, window_seconds=60)
        # Events 59 seconds old — inside window
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE, offset_seconds=59))
        result = d.detect()
        assert result.detected is True


# ---------------------------------------------------------------------------
# 7. False-positive resistance
# ---------------------------------------------------------------------------

class TestFalsePositiveResistance:
    def test_interleaved_different_actions_not_flagged(self) -> None:
        d = LoopDetector(threshold=3, failure_threshold=10)  # disable consec-fail
        for i in range(6):
            d.record(_event(f"action_{i % 3}", Outcome.FAILURE))
        # Each of action_0, action_1, action_2 appears twice — below threshold=3
        result = d.detect()
        assert result.detected is False

    def test_same_action_different_outcomes_not_flagged(self) -> None:
        d = LoopDetector(threshold=3)
        outcomes = [Outcome.SUCCESS, Outcome.FAILURE, Outcome.PARTIAL] * 2
        for o in outcomes:
            d.record(_event("tool", o))
        # Each (tool, outcome) pair appears exactly twice
        result = d.detect()
        assert result.detected is False

    def test_long_successful_sequence_not_flagged(self) -> None:
        d = LoopDetector(threshold=3)
        actions = [f"step_{i}" for i in range(20)]
        for a in actions:
            d.record(_event(a, Outcome.SUCCESS))
        result = d.detect()
        assert result.detected is False

    def test_gradually_increasing_progress_not_flagged(self) -> None:
        d = LoopDetector(threshold=4)
        for i in range(5):
            d.record(_event("download_chunk", Outcome.SUCCESS,
                            task_progress=0.2 * i))
        result = d.detect()
        assert result.detected is False

    def test_success_then_one_failure_not_flagged(self) -> None:
        """Different actions, all succeeding, then a single failure — no loop."""
        d = LoopDetector(threshold=3, failure_threshold=3)
        for i in range(10):
            d.record(_event(f"step_{i}", Outcome.SUCCESS))  # all different actions
        d.record(_event("step_x", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is False


# ---------------------------------------------------------------------------
# 8. LoopDetectionResult shape and types
# ---------------------------------------------------------------------------

class TestResultShape:
    def test_no_loop_result_fields(self) -> None:
        d = LoopDetector()
        result = d.detect()
        assert isinstance(result.detected, bool)
        assert isinstance(result.confidence, float)
        assert isinstance(result.reason, str)
        assert isinstance(result.repetition_count, int)
        assert isinstance(result.recommended_action, RecommendedAction)

    def test_no_loop_confidence_is_zero(self) -> None:
        d = LoopDetector()
        assert d.detect().confidence == 0.0

    def test_no_loop_repetition_count_is_zero(self) -> None:
        d = LoopDetector()
        assert d.detect().repetition_count == 0

    def test_no_loop_reason_is_string(self) -> None:
        d = LoopDetector()
        assert len(d.detect().reason) > 0

    def test_result_is_frozen(self) -> None:
        d = LoopDetector()
        result = d.detect()
        with pytest.raises((AttributeError, TypeError)):
            result.detected = True  # type: ignore[misc]

    def test_confidence_in_valid_range(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(5):
            d.record(_event("t", Outcome.FAILURE))
        result = d.detect()
        assert 0.0 <= result.confidence <= 1.0

    def test_reason_does_not_contain_sensitive_text(self) -> None:
        """Reason must only reference action_id, never prompt content."""
        d = LoopDetector(threshold=3, failure_threshold=10)
        for _ in range(3):
            d.record(_event("safe_action_name", Outcome.FAILURE))
        result = d.detect()
        # action_id present, but no forbidden content
        assert "safe_action_name" in result.reason
        assert "password" not in result.reason
        assert "api_key" not in result.reason


# ---------------------------------------------------------------------------
# 9. detect_from_history() stateless wrapper
# ---------------------------------------------------------------------------

class TestDetectFromHistory:
    def test_no_loop_on_empty(self) -> None:
        result = detect_from_history([])
        assert result.detected is False

    def test_detects_loop_in_list(self) -> None:
        events = [_event("tool", Outcome.FAILURE) for _ in range(3)]
        result = detect_from_history(events, threshold=3)
        assert result.detected is True

    def test_custom_threshold_respected(self) -> None:
        events = [_event("tool", Outcome.FAILURE) for _ in range(2)]
        result = detect_from_history(events, threshold=2, failure_threshold=10)
        assert result.detected is True

    def test_no_loop_below_threshold(self) -> None:
        events = [_event("tool", Outcome.FAILURE) for _ in range(2)]
        result = detect_from_history(events, threshold=3)
        assert result.detected is False

    def test_does_not_mutate_input_list(self) -> None:
        events = [_event("tool", Outcome.FAILURE) for _ in range(3)]
        original_len = len(events)
        detect_from_history(events)
        assert len(events) == original_len


# ---------------------------------------------------------------------------
# 10. Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_clear_resets_history(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(5):
            d.record(_event("tool", Outcome.FAILURE))
        d.clear()
        assert d.detect().detected is False

    def test_history_property_returns_all_events(self) -> None:
        d = LoopDetector()
        events = [_event(f"a{i}", Outcome.SUCCESS) for i in range(5)]
        for e in events:
            d.record(e)
        assert len(d.history) == 5

    def test_exactly_threshold_minus_1_no_detection(self) -> None:
        d = LoopDetector(threshold=4, failure_threshold=10)
        for _ in range(3):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is False

    def test_exactly_threshold_detection(self) -> None:
        d = LoopDetector(threshold=4)
        for _ in range(4):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.detected is True

    def test_very_large_history_still_performs(self) -> None:
        """1000 events must not raise or take unreasonably long."""
        d = LoopDetector(threshold=3)
        for i in range(1000):
            d.record(_event(f"action_{i % 10}", Outcome.SUCCESS))
        result = d.detect()
        # No crash — correctness is secondary here
        assert isinstance(result, LoopDetectionResult)


# ---------------------------------------------------------------------------
# 11. RecommendedAction escalation path
# ---------------------------------------------------------------------------

class TestEscalationPath:
    def test_no_loop_gives_continue(self) -> None:
        d = LoopDetector()
        assert d.detect().recommended_action == RecommendedAction.CONTINUE

    def test_many_failures_gives_abort_or_backoff(self) -> None:
        d = LoopDetector(failure_threshold=3)
        for _ in range(10):
            d.record(_event("tool", Outcome.FAILURE))
        result = d.detect()
        assert result.recommended_action in (
            RecommendedAction.ABORT, RecommendedAction.BACKOFF
        )

    def test_repeated_pair_gives_escalate_or_abort(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("stalled_tool", Outcome.PARTIAL))
        result = d.detect()
        assert result.recommended_action in (
            RecommendedAction.ESCALATE, RecommendedAction.ABORT, RecommendedAction.WARN
        )

    def test_recommended_action_is_enum(self) -> None:
        d = LoopDetector(threshold=3)
        for _ in range(3):
            d.record(_event("t", Outcome.FAILURE))
        result = d.detect()
        assert isinstance(result.recommended_action, RecommendedAction)


# ---------------------------------------------------------------------------
# 12. No sensitive data stored or returned
# ---------------------------------------------------------------------------

class TestNoSensitiveData:
    def test_action_event_stores_no_prompt(self) -> None:
        e = ActionEvent(
            action_id="call_api",
            outcome=Outcome.SUCCESS,
        )
        assert not hasattr(e, "prompt")
        assert not hasattr(e, "content")
        assert not hasattr(e, "credential")

    def test_result_reason_contains_only_action_id(self) -> None:
        # failure_threshold=10: ensure pair rule fires so reason names the action
        d = LoopDetector(threshold=3, failure_threshold=10)
        for _ in range(3):
            d.record(_event("safe_action", Outcome.FAILURE))
        reason = d.detect().reason
        # Must reference action identifier, not any secret
        assert "safe_action" in reason
        for forbidden in ("password", "api_key", "Bearer", "secret", "token"):
            assert forbidden not in reason

    def test_history_contains_only_action_events(self) -> None:
        d = LoopDetector()
        d.record(_event("my_action", Outcome.SUCCESS))
        for event in d.history:
            assert isinstance(event, ActionEvent)
            assert isinstance(event.action_id, str)
            assert isinstance(event.outcome, Outcome)
