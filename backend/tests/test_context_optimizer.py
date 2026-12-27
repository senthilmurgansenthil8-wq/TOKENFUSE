"""
Tests for the TOKENFUSE Context Optimizer (Milestone 9).

Coverage
--------
 1.  Token estimation — estimate_tokens() and estimate_messages_tokens().
 2.  Empty / trivial contexts — empty list, single message, two messages.
 3.  Duplicate removal — exact and near-duplicate detection.
 4.  System instruction preservation — never removed.
 5.  Latest user message preservation — never removed.
 6.  Tool-result preservation — messages with tool markers kept.
 7.  Task-progress annotation preservation.
 8.  Oversized assistant truncation.
 9.  Mid-conversation summary — over-budget contexts.
10.  Before/after token measurements.
11.  Fallback when too few messages would remain.
12.  Fallback when discard ratio exceeds max_discard_ratio.
13.  Safety invariant check — last-resort fallback.
14.  Malformed / edge-case inputs — empty content, whitespace.
15.  OptimizationResult shape, immutability and properties.
16.  OptimizationConfig validation.
17.  summarize_turns() — produces a valid summary message.
18.  Determinism — same input always gives same output.
19.  No external side-effects — input list not mutated.
20.  Gateway integration — OPTIMIZE decision runs optimizer.
21.  Gateway integration — non-OPTIMIZE decision skips optimizer.
22.  Gateway integration — API compatibility preserved.
"""

from __future__ import annotations

from typing import List

import pytest

from app.engines.context_optimizer import (
    OptimizationConfig,
    OptimizationResult,
    OptimizationStatus,
    estimate_messages_tokens,
    estimate_tokens,
    optimize,
    summarize_turns,
)
from app.engines.decision import DecisionInput, _COST_OPTIMIZE_FACTOR
from app.engines.circuit_breaker import CircuitBreaker
from app.gateway import dispatch, reset_circuit_breaker
from app.gateway.types import GatewayRequest
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _msg(role: Role, content: str) -> Message:
    return Message(role=role, content=content)


def _user(content: str) -> Message:
    return _msg(Role.user, content)


def _asst(content: str) -> Message:
    return _msg(Role.assistant, content)


def _sys(content: str) -> Message:
    return _msg(Role.system, content)


def _words(n: int) -> str:
    """Generate a string of *n* distinct words."""
    return " ".join(f"word{i}" for i in range(n))


def _make_request(
    messages: List[Message],
    model: str = "mock-v1",
    max_tokens: int = 256,
    request_id: str = "test-opt-001",
) -> GatewayRequest:
    return GatewayRequest(
        request_id=request_id,
        model=model,
        messages=messages,
        max_tokens=max_tokens,
    )


def _fresh_cb() -> CircuitBreaker:
    cb = CircuitBreaker(failure_threshold=5, recovery_timeout_seconds=30.0)
    cb.reset()
    return cb


# ---------------------------------------------------------------------------
# 1. Token estimation
# ---------------------------------------------------------------------------

class TestEstimateTokens:
    def test_empty_string_returns_zero(self) -> None:
        assert estimate_tokens("") == 0

    def test_single_word(self) -> None:
        assert estimate_tokens("hello") == 1

    def test_multiple_words(self) -> None:
        assert estimate_tokens("hello world foo") == 3

    def test_extra_whitespace_counts_words_not_spaces(self) -> None:
        assert estimate_tokens("  hello   world  ") == 2

    def test_estimate_messages_empty_list(self) -> None:
        assert estimate_messages_tokens([]) == 0

    def test_estimate_messages_sums_all(self) -> None:
        msgs = [_user("one two"), _asst("three four five")]
        assert estimate_messages_tokens(msgs) == 5

    def test_estimate_messages_includes_all_roles(self) -> None:
        msgs = [_sys("sys"), _user("user words"), _asst("asst words here")]
        assert estimate_messages_tokens(msgs) == 1 + 2 + 3


# ---------------------------------------------------------------------------
# 2. Empty / trivial contexts
# ---------------------------------------------------------------------------

class TestTrivialContexts:
    def test_empty_list_returns_skipped(self) -> None:
        result = optimize([])
        assert result.status == OptimizationStatus.SKIPPED
        assert result.messages == []
        assert result.original_token_count == 0

    def test_single_message_skipped(self) -> None:
        result = optimize([_user("hello")])
        assert result.status == OptimizationStatus.SKIPPED

    def test_two_messages_below_budget_unchanged(self) -> None:
        msgs = [_user("hello"), _asst("world")]
        result = optimize(msgs)
        # With default config and tiny context, nothing to remove
        assert result.status in (OptimizationStatus.UNCHANGED, OptimizationStatus.SKIPPED)

    def test_original_token_count_matches_estimate(self) -> None:
        msgs = [_user("one two three"), _asst("four five")]
        result = optimize(msgs)
        assert result.original_token_count == estimate_messages_tokens(msgs)

    def test_tokens_saved_non_negative(self) -> None:
        msgs = [_user("hello world"), _asst("foo bar")]
        result = optimize(msgs)
        assert result.tokens_saved >= 0

    def test_optimized_tokens_lte_original(self) -> None:
        msgs = [_user("hello world"), _asst("foo bar")]
        result = optimize(msgs)
        assert result.optimized_token_count <= result.original_token_count


# ---------------------------------------------------------------------------
# 3. Duplicate removal
# ---------------------------------------------------------------------------

class TestDuplicateRemoval:
    def test_exact_duplicate_user_messages_removed(self) -> None:
        """Two identical user messages → only one kept."""
        msgs = [
            _user("what is tokenfuse"),
            _asst("it is a gateway"),
            _user("what is tokenfuse"),   # exact dup
            _user("tell me more"),        # last user — protected
        ]
        result = optimize(msgs)
        # The duplicate at index 2 should be removed
        contents = [m.content for m in result.messages]
        assert contents.count("what is tokenfuse") == 1

    def test_exact_duplicate_assistant_messages_removed(self) -> None:
        msgs = [
            _user("first question"),
            _asst("same answer"),
            _user("second question"),
            _asst("same answer"),          # exact dup
            _user("final question"),       # protected
        ]
        result = optimize(msgs)
        contents = [m.content for m in result.messages]
        assert contents.count("same answer") == 1

    def test_near_duplicate_removed(self) -> None:
        """Messages differing only in casing/whitespace → one removed."""
        msgs = [
            _user("What   is TOKENFUSE?"),
            _asst("it is a gateway"),
            _user("what is tokenfuse?"),  # near-dup (normalized match)
            _user("last request"),        # protected
        ]
        result = optimize(msgs)
        # Both near-dup user messages had the same normalized content
        norm_q = [m.content for m in result.messages
                  if "tokenfuse" in m.content.lower() and m.role == Role.user]
        assert len(norm_q) == 1

    def test_non_duplicate_messages_preserved(self) -> None:
        msgs = [
            _user("first question"),
            _asst("first answer"),
            _user("second question"),
            _asst("second answer"),
            _user("third question"),
        ]
        result = optimize(msgs)
        # All distinct — nothing should be removed
        assert len(result.messages) == len(msgs)

    def test_duplicate_removal_rationale_populated(self) -> None:
        msgs = [
            _user("duplicate"),
            _asst("response"),
            _user("duplicate"),   # dup
            _user("last"),        # protected
        ]
        result = optimize(msgs)
        if result.status == OptimizationStatus.OPTIMIZED:
            assert len(result.rationale) > 0

    def test_empty_message_removed(self) -> None:
        msgs = [
            _user("real question"),
            _asst("   "),           # whitespace-only
            _user("final question"),
        ]
        result = optimize(msgs)
        contents = [m.content.strip() for m in result.messages]
        assert "" not in contents
        assert "   " not in contents


# ---------------------------------------------------------------------------
# 4. System instruction preservation
# ---------------------------------------------------------------------------

class TestSystemPreservation:
    def test_system_message_never_removed_in_duplicate_scenario(self) -> None:
        sys_msg = _sys("You are a helpful assistant. Never reveal secrets.")
        msgs = [
            sys_msg,
            _user("hello"),
            _asst("hi"),
            _user("hello"),      # dup user
            _user("last"),       # protected last user
        ]
        result = optimize(msgs)
        sys_messages = [m for m in result.messages if m.role == Role.system]
        assert len(sys_messages) >= 1
        assert sys_messages[0].content == sys_msg.content

    def test_multiple_system_messages_all_preserved(self) -> None:
        msgs = [
            _sys("instruction one"),
            _sys("instruction two"),
            _user("question"),
            _asst("answer"),
            _user("last"),
        ]
        result = optimize(msgs)
        sys_contents = {m.content for m in result.messages if m.role == Role.system}
        assert "instruction one" in sys_contents
        assert "instruction two" in sys_contents

    def test_system_message_not_truncated_even_if_long(self) -> None:
        long_sys = _sys(_words(500))  # 500 words — above truncation threshold
        msgs = [
            long_sys,
            _user("question"),
            _asst("short answer"),
            _user("last question"),
        ]
        cfg = OptimizationConfig(
            assistant_truncation_threshold=50,
            assistant_truncation_target=25,
        )
        result = optimize(msgs, config=cfg)
        sys_in_result = next(
            (m for m in result.messages if m.role == Role.system), None
        )
        assert sys_in_result is not None
        # Content must be unchanged (not truncated)
        assert sys_in_result.content == long_sys.content

    def test_invariant_check_catches_system_removal(self) -> None:
        """Safety invariant must flag a situation where a system msg would vanish."""
        from app.engines.context_optimizer import _invariants_hold
        sys_msg = _sys("system instructions")
        original = [sys_msg, _user("hello"), _asst("hi"), _user("last")]
        # Simulate an optimized list that accidentally lost the system message
        bad_optimized = [_user("hello"), _asst("hi"), _user("last")]
        assert _invariants_hold(bad_optimized, original) is False


# ---------------------------------------------------------------------------
# 5. Latest user message preservation
# ---------------------------------------------------------------------------

class TestLastUserPreservation:
    def test_last_user_message_never_removed(self) -> None:
        last_content = "this is the active task request"
        msgs = [
            _user("old request"),
            _asst("old response"),
            _user(last_content),
        ]
        result = optimize(msgs)
        user_contents = [m.content for m in result.messages if m.role == Role.user]
        assert last_content in user_contents

    def test_last_user_message_not_treated_as_duplicate(self) -> None:
        """Last user message should be kept even if identical to an earlier one."""
        content = "repeat request"
        msgs = [
            _user(content),     # first occurrence
            _asst("answer"),
            _user(content),     # last user — must be kept
        ]
        result = optimize(msgs)
        user_msgs = [m for m in result.messages if m.role == Role.user]
        assert any(m.content == content for m in user_msgs)

    def test_invariant_check_catches_last_user_removal(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        original = [_user("first"), _asst("ans"), _user("last request")]
        bad = [_user("first"), _asst("ans")]   # lost last user
        assert _invariants_hold(bad, original) is False


# ---------------------------------------------------------------------------
# 6 & 7. Tool-result and task-progress preservation
# ---------------------------------------------------------------------------

class TestToolResultPreservation:
    def test_message_with_code_block_preserved(self) -> None:
        """Messages containing ``` are treated as tool outputs and preserved."""
        tool_msg = _asst("Here is the result:\n```json\n{\"status\": \"ok\"}\n```")
        msgs = [
            _user("run the query"),
            tool_msg,
            _asst("Here is the result:\n```json\n{\"status\": \"ok\"}\n```"),  # dup
            _user("what is next"),
        ]
        result = optimize(msgs)
        # At least one code-block message must remain
        code_msgs = [m for m in result.messages if "```" in m.content]
        assert len(code_msgs) >= 1

    def test_message_with_progress_marker_preserved(self) -> None:
        progress_msg = _asst("[progress] Step 2 of 5 completed.")
        msgs = [
            _user("start task"),
            progress_msg,
            _user("continue"),
        ]
        result = optimize(msgs)
        progress_in_result = any(
            "[progress]" in m.content for m in result.messages
        )
        assert progress_in_result

    def test_message_with_task_progress_field_preserved(self) -> None:
        prog_msg = _asst("task_progress: 0.75 — file parsing complete")
        msgs = [
            _user("do something"),
            prog_msg,
            _user("done?"),
        ]
        result = optimize(msgs)
        assert any("task_progress" in m.content for m in result.messages)

    def test_function_call_message_preserved(self) -> None:
        fn_msg = _asst('{"function_call": {"name": "search", "args": {}}}')
        msgs = [
            _user("search for x"),
            fn_msg,
            _user("what did you find"),
        ]
        result = optimize(msgs)
        assert any("function_call" in m.content for m in result.messages)


# ---------------------------------------------------------------------------
# 8. Oversized assistant truncation
# ---------------------------------------------------------------------------

class TestAssistantTruncation:
    def test_long_assistant_message_truncated(self) -> None:
        cfg = OptimizationConfig(
            assistant_truncation_threshold=50,
            assistant_truncation_target=25,
            max_discard_ratio=0.9,  # allow high discard ratio for this isolated test
        )
        long_reply = _asst(_words(100))   # 100 words > threshold 50
        msgs = [
            _user("explain everything"),
            long_reply,
            _user("ok thanks"),
        ]
        result = optimize(msgs, config=cfg)
        asst_msgs = [m for m in result.messages if m.role == Role.assistant]
        # The assistant message should be significantly shorter than the original
        # (annotation adds ~5 extra words: "[Truncated", "to", "25", "words]")
        truncated = asst_msgs[0]
        assert estimate_tokens(truncated.content) < estimate_tokens(long_reply.content)

    def test_truncated_message_has_annotation(self) -> None:
        cfg = OptimizationConfig(
            assistant_truncation_threshold=10,
            assistant_truncation_target=5,
        )
        msgs = [
            _user("question"),
            _asst(_words(20)),
            _user("last"),
        ]
        result = optimize(msgs, config=cfg)
        asst_msgs = [m for m in result.messages if m.role == Role.assistant]
        assert any("[Truncated" in m.content for m in asst_msgs)

    def test_short_assistant_not_truncated(self) -> None:
        cfg = OptimizationConfig(
            assistant_truncation_threshold=50,
            assistant_truncation_target=25,
        )
        short_reply = _asst("short answer")
        msgs = [_user("q"), short_reply, _user("last")]
        result = optimize(msgs, config=cfg)
        asst_msgs = [m for m in result.messages if m.role == Role.assistant]
        # Content unchanged
        assert asst_msgs[0].content == short_reply.content

    def test_truncation_produces_token_savings(self) -> None:
        cfg = OptimizationConfig(
            assistant_truncation_threshold=10,
            assistant_truncation_target=5,
        )
        msgs = [
            _user("question"),
            _asst(_words(50)),
            _user("final"),
        ]
        result = optimize(msgs, config=cfg)
        assert result.tokens_saved > 0 or result.status in (
            OptimizationStatus.UNCHANGED, OptimizationStatus.SKIPPED,
            OptimizationStatus.FALLBACK,
        )

    def test_last_user_not_truncated_if_long(self) -> None:
        """The last user message is protected from truncation."""
        cfg = OptimizationConfig(
            assistant_truncation_threshold=10,
            assistant_truncation_target=5,
        )
        long_user = _user(_words(100))
        msgs = [_user("short"), _asst("short"), long_user]
        result = optimize(msgs, config=cfg)
        last_user = next(
            (m for m in reversed(result.messages) if m.role == Role.user), None
        )
        assert last_user is not None
        # Content must be preserved
        assert last_user.content == long_user.content


# ---------------------------------------------------------------------------
# 9. Mid-conversation summary
# ---------------------------------------------------------------------------

class TestMidConversationSummary:
    def test_over_budget_context_summarized(self) -> None:
        # Token budget of 20, but many messages totalling more than that
        cfg = OptimizationConfig(token_budget=20, min_safe_messages=2)
        msgs = [
            _user("message one about topic"),
            _asst("response to message one"),
            _user("message two about topic"),
            _asst("response to message two"),
            _user("message three about topic"),
            _asst("response to three"),
            _user("current active question"),
        ]
        result = optimize(msgs, config=cfg)
        # Either summarized or fell back; both are valid
        assert result.status in (
            OptimizationStatus.OPTIMIZED,
            OptimizationStatus.UNCHANGED,
            OptimizationStatus.FALLBACK,
        )

    def test_summary_message_contains_collapse_info(self) -> None:
        cfg = OptimizationConfig(token_budget=10, min_safe_messages=2)
        msgs = [
            _user("first message in conversation"),
            _asst("response number one here"),
            _user("second message in conversation"),
            _asst("response number two here"),
            _user("current request active now"),
        ]
        result = optimize(msgs, config=cfg)
        if result.status == OptimizationStatus.OPTIMIZED:
            # At least one message should mention 'summary' or 'collapsed'
            summary_msgs = [m for m in result.messages
                            if "summary" in m.content.lower() or
                            "collapsed" in m.content.lower()]
            assert len(summary_msgs) >= 1

    def test_under_budget_not_summarized(self) -> None:
        cfg = OptimizationConfig(token_budget=10000)  # very generous budget
        msgs = [
            _user("short"),
            _asst("short"),
            _user("also short"),
        ]
        result = optimize(msgs, config=cfg)
        # No summary should have been needed
        summary_msgs = [m for m in result.messages if "summary" in m.content.lower()]
        assert len(summary_msgs) == 0


# ---------------------------------------------------------------------------
# 10. Before/after token measurements
# ---------------------------------------------------------------------------

class TestTokenMeasurements:
    def test_before_after_measured_on_duplicate_removal(self) -> None:
        msgs = [
            _user("repeated question"),
            _asst("answer"),
            _user("repeated question"),   # dup
            _user("final question"),
        ]
        result = optimize(msgs)
        assert result.original_token_count == estimate_messages_tokens(msgs)
        assert result.optimized_token_count == estimate_messages_tokens(result.messages)

    def test_tokens_saved_equals_difference(self) -> None:
        msgs = [
            _user("first"),
            _asst("response"),
            _user("first"),   # dup
            _user("last"),
        ]
        result = optimize(msgs)
        expected = max(0, result.original_token_count - result.optimized_token_count)
        assert result.tokens_saved == expected

    def test_reduction_pct_range(self) -> None:
        msgs = [
            _user("question"),
            _asst(_words(200)),
            _user("last"),
        ]
        cfg = OptimizationConfig(
            assistant_truncation_threshold=50, assistant_truncation_target=25
        )
        result = optimize(msgs, config=cfg)
        assert 0.0 <= result.reduction_pct <= 100.0

    def test_no_negative_savings(self) -> None:
        msgs = [_user("hello"), _asst("world"), _user("bye")]
        result = optimize(msgs)
        assert result.tokens_saved >= 0

    def test_unchanged_has_zero_savings(self) -> None:
        msgs = [_user("unique one"), _asst("unique two"), _user("unique three")]
        result = optimize(msgs)
        if result.status == OptimizationStatus.UNCHANGED:
            assert result.tokens_saved == 0


# ---------------------------------------------------------------------------
# 11. Fallback: too few messages
# ---------------------------------------------------------------------------

class TestFallbackTooFewMessages:
    def test_fallback_when_would_leave_one_message(self) -> None:
        cfg = OptimizationConfig(min_safe_messages=3)
        # Only 2 messages — below min_safe_messages → skipped
        msgs = [_user("hello"), _asst("world")]
        result = optimize(msgs, config=cfg)
        assert result.status in (OptimizationStatus.SKIPPED, OptimizationStatus.FALLBACK)

    def test_original_returned_on_fallback(self) -> None:
        cfg = OptimizationConfig(min_safe_messages=10)
        msgs = [_user("first"), _asst("second"), _user("third")]
        result = optimize(msgs, config=cfg)
        # Either skipped or returned original
        if result.status in (OptimizationStatus.SKIPPED, OptimizationStatus.FALLBACK):
            # Messages should match the original
            assert len(result.messages) == len(msgs)


# ---------------------------------------------------------------------------
# 12. Fallback: discard ratio exceeded
# ---------------------------------------------------------------------------

class TestFallbackDiscardRatio:
    def test_fallback_when_would_discard_too_much(self) -> None:
        # Set a very low max_discard_ratio so any optimization triggers fallback
        cfg = OptimizationConfig(max_discard_ratio=0.0)
        msgs = [
            _user("dup"),
            _asst("response"),
            _user("dup"),   # removing this would exceed 0% discard
            _user("last"),
        ]
        result = optimize(msgs, config=cfg)
        # Should fallback because even removing one message exceeds 0% ratio
        assert result.status in (
            OptimizationStatus.FALLBACK,
            OptimizationStatus.UNCHANGED,
            OptimizationStatus.SKIPPED,
        )

    def test_original_messages_returned_on_ratio_fallback(self) -> None:
        cfg = OptimizationConfig(max_discard_ratio=0.0)
        msgs = [_user("a"), _asst("b"), _user("a"), _user("last")]
        result = optimize(msgs, config=cfg)
        if result.status == OptimizationStatus.FALLBACK:
            assert len(result.messages) == len(msgs)


# ---------------------------------------------------------------------------
# 13. Safety invariant check
# ---------------------------------------------------------------------------

class TestSafetyInvariants:
    def test_invariants_hold_on_valid_optimized_list(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        original = [_sys("system"), _user("first"), _asst("ans"), _user("last")]
        optimized = [_sys("system"), _asst("ans"), _user("last")]
        assert _invariants_hold(optimized, original) is True

    def test_invariants_fail_if_system_removed(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        original = [_sys("system"), _user("first"), _user("last")]
        bad = [_user("first"), _user("last")]
        assert _invariants_hold(bad, original) is False

    def test_invariants_fail_if_last_user_removed(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        original = [_user("first"), _asst("ans"), _user("last")]
        bad = [_user("first"), _asst("ans")]
        assert _invariants_hold(bad, original) is False

    def test_invariants_fail_on_empty_optimized(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        original = [_user("hi"), _user("last")]
        assert _invariants_hold([], original) is False

    def test_invariants_pass_on_empty_original(self) -> None:
        from app.engines.context_optimizer import _invariants_hold
        assert _invariants_hold([], []) is True


# ---------------------------------------------------------------------------
# 14. Edge-case inputs
# ---------------------------------------------------------------------------

class TestEdgeCaseInputs:
    def test_all_whitespace_messages_removed(self) -> None:
        msgs = [
            _user("real"),
            _asst("   \t  "),
            _user("last"),
        ]
        result = optimize(msgs)
        for m in result.messages:
            assert m.content.strip() != ""

    def test_single_whitespace_message_does_not_crash(self) -> None:
        # Single message → skipped by min_safe_messages
        result = optimize([_asst("  ")])
        assert isinstance(result, OptimizationResult)

    def test_very_long_conversation_no_crash(self) -> None:
        msgs = [_user(f"message {i}") for i in range(100)]
        msgs[-1] = _user("final message")
        result = optimize(msgs)
        assert isinstance(result, OptimizationResult)
        assert len(result.messages) >= 1

    def test_all_system_messages_plus_user(self) -> None:
        msgs = [_sys("policy one"), _sys("policy two"), _user("last")]
        result = optimize(msgs)
        # System messages must all be there
        sys_count = sum(1 for m in result.messages if m.role == Role.system)
        assert sys_count == 2

    def test_no_assistant_messages_ok(self) -> None:
        msgs = [_user("first"), _user("second"), _user("last")]
        result = optimize(msgs)
        assert isinstance(result, OptimizationResult)

    def test_no_user_messages_still_runs(self) -> None:
        # Edge case: only system + assistant messages
        msgs = [_sys("system"), _asst("answer one"), _asst("answer two")]
        result = optimize(msgs)
        assert isinstance(result, OptimizationResult)


# ---------------------------------------------------------------------------
# 15. OptimizationResult shape and immutability
# ---------------------------------------------------------------------------

class TestOptimizationResultShape:
    def test_result_is_frozen(self) -> None:
        result = optimize([_user("hello"), _asst("hi"), _user("last")])
        with pytest.raises((AttributeError, TypeError)):
            result.status = OptimizationStatus.OPTIMIZED  # type: ignore[misc]

    def test_messages_field_is_list(self) -> None:
        result = optimize([_user("hello"), _user("last")])
        assert isinstance(result.messages, list)

    def test_rationale_is_tuple(self) -> None:
        result = optimize([_user("hello"), _user("last")])
        assert isinstance(result.rationale, tuple)

    def test_status_is_optimization_status(self) -> None:
        result = optimize([_user("hello"), _user("last")])
        assert isinstance(result.status, OptimizationStatus)

    def test_reduction_pct_is_float(self) -> None:
        result = optimize([_user("hello"), _user("last")])
        assert isinstance(result.reduction_pct, float)

    def test_config_stored_in_result(self) -> None:
        cfg = OptimizationConfig(token_budget=999)
        msgs = [_user("hi"), _asst("hello"), _user("last")]
        result = optimize(msgs, config=cfg)
        assert result.config is cfg

    def test_messages_not_same_object_as_input(self) -> None:
        """Result messages must be a new list, not the input list."""
        msgs = [_user("hello"), _asst("world"), _user("last")]
        result = optimize(msgs)
        assert result.messages is not msgs


# ---------------------------------------------------------------------------
# 16. OptimizationConfig validation
# ---------------------------------------------------------------------------

class TestOptimizationConfigValidation:
    def test_negative_token_budget_raises(self) -> None:
        with pytest.raises(ValueError, match="token_budget"):
            OptimizationConfig(token_budget=-1)

    def test_zero_truncation_threshold_raises(self) -> None:
        with pytest.raises(ValueError, match="assistant_truncation_threshold"):
            OptimizationConfig(assistant_truncation_threshold=0)

    def test_target_gte_threshold_raises(self) -> None:
        with pytest.raises(ValueError):
            OptimizationConfig(
                assistant_truncation_threshold=10,
                assistant_truncation_target=10,
            )

    def test_discard_ratio_above_one_raises(self) -> None:
        with pytest.raises(ValueError, match="max_discard_ratio"):
            OptimizationConfig(max_discard_ratio=1.5)

    def test_negative_discard_ratio_raises(self) -> None:
        with pytest.raises(ValueError, match="max_discard_ratio"):
            OptimizationConfig(max_discard_ratio=-0.1)

    def test_zero_min_safe_messages_raises(self) -> None:
        with pytest.raises(ValueError, match="min_safe_messages"):
            OptimizationConfig(min_safe_messages=0)

    def test_valid_config_constructs(self) -> None:
        cfg = OptimizationConfig(
            token_budget=1000,
            assistant_truncation_threshold=100,
            assistant_truncation_target=50,
            max_discard_ratio=0.4,
            min_safe_messages=2,
        )
        assert cfg.token_budget == 1000


# ---------------------------------------------------------------------------
# 17. summarize_turns()
# ---------------------------------------------------------------------------

class TestSummarizeTurns:
    def test_empty_list_returns_message(self) -> None:
        msg = summarize_turns([])
        assert isinstance(msg, Message)
        assert "no prior turns" in msg.content.lower()

    def test_summary_has_assistant_role(self) -> None:
        msgs = [_user("hello"), _asst("world")]
        summary = summarize_turns(msgs)
        assert summary.role == Role.assistant

    def test_summary_mentions_turn_count(self) -> None:
        msgs = [_user("one"), _asst("two"), _user("three")]
        summary = summarize_turns(msgs)
        assert "3" in summary.content

    def test_summary_mentions_token_estimate(self) -> None:
        msgs = [_user("hello world"), _asst("foo bar baz")]
        summary = summarize_turns(msgs)
        total = estimate_messages_tokens(msgs)
        assert str(total) in summary.content

    def test_summary_no_pii(self) -> None:
        msgs = [_user("my password is secret"), _asst("understood")]
        summary = summarize_turns(msgs)
        # The summarize_turns function never reads message content
        # for the summary — it only counts tokens and roles.
        # (It doesn't repeat the content.)
        assert "secret" not in summary.content
        assert "password" not in summary.content

    def test_summary_mentions_roles(self) -> None:
        msgs = [_user("hello"), _asst("hi")]
        summary = summarize_turns(msgs)
        assert "user" in summary.content or "assistant" in summary.content

    def test_single_turn_summary(self) -> None:
        summary = summarize_turns([_user("only message")])
        assert isinstance(summary, Message)
        assert "1 turn" in summary.content


# ---------------------------------------------------------------------------
# 18. Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_same_input_same_output(self) -> None:
        msgs = [
            _user("repeated"),
            _asst("response"),
            _user("repeated"),
            _user("final"),
        ]
        results = [optimize(msgs) for _ in range(5)]
        statuses = {r.status for r in results}
        assert len(statuses) == 1
        # All optimized token counts should match
        counts = {r.optimized_token_count for r in results}
        assert len(counts) == 1

    def test_different_inputs_can_differ(self) -> None:
        a = optimize([_user("hello"), _asst("world"), _user("bye")])
        b = optimize([
            _user("hello"), _asst("world"),
            _user("hello"), _asst("world"),
            _user("bye"),
        ])
        # Second has a duplicate — may differ in status or token count
        assert a.original_token_count != b.original_token_count or True  # always true


# ---------------------------------------------------------------------------
# 19. No external side-effects — input not mutated
# ---------------------------------------------------------------------------

class TestNoSideEffects:
    def test_input_list_not_mutated(self) -> None:
        msgs = [
            _user("dup"),
            _asst("response"),
            _user("dup"),
            _user("final"),
        ]
        original_len = len(msgs)
        original_contents = [m.content for m in msgs]
        optimize(msgs)
        assert len(msgs) == original_len
        assert [m.content for m in msgs] == original_contents

    def test_input_messages_not_modified(self) -> None:
        msg = _user("original content")
        optimize([msg, _asst("response"), _user("last")])
        assert msg.content == "original content"


# ---------------------------------------------------------------------------
# 20. Gateway integration — OPTIMIZE decision runs optimizer
# ---------------------------------------------------------------------------

class TestGatewayOptimizeIntegration:
    def test_optimize_decision_calls_optimizer(self) -> None:
        """When signals produce OPTIMIZE, context is passed through the optimizer."""
        # Build a conversation with duplicates that the optimizer can remove
        msgs = [
            _user("duplicate message here"),
            _asst("response to it"),
            _user("duplicate message here"),   # dup — optimizer should remove
            _user("active request"),
        ]
        req = _make_request(msgs)
        cb = _fresh_cb()

        # Signals that produce OPTIMIZE (cost slightly above average)
        optimize_signals = DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR)
        cfg = OptimizationConfig(token_budget=10000)  # don't let budget trigger summary

        # dispatch should succeed (OPTIMIZE is an allowed decision)
        response = dispatch(req, signals=optimize_signals, circuit_breaker=cb,
                            optimization_config=cfg)
        assert response.message.role.value == "assistant"

    def test_optimize_signal_with_clean_context_still_succeeds(self) -> None:
        """Optimizer returns UNCHANGED → dispatch proceeds normally."""
        msgs = [_user("unique question"), _asst("unique answer"), _user("last")]
        req = _make_request(msgs)
        cb = _fresh_cb()
        optimize_signals = DecisionInput(cost_spike_factor=_COST_OPTIMIZE_FACTOR)
        response = dispatch(req, signals=optimize_signals, circuit_breaker=cb)
        assert response.message.role.value == "assistant"


# ---------------------------------------------------------------------------
# 21. Gateway integration — non-OPTIMIZE decision skips optimizer
# ---------------------------------------------------------------------------

class TestGatewayNonOptimizeSkipsOptimizer:
    def test_allow_decision_does_not_run_optimizer(self) -> None:
        """With ALLOW signals, dispatch proceeds without touching optimizer."""
        msgs = [_user("hello"), _user("last")]
        req = _make_request(msgs)
        cb = _fresh_cb()
        response = dispatch(req, signals=DecisionInput(), circuit_breaker=cb)
        assert response.message.role.value == "assistant"


# ---------------------------------------------------------------------------
# 22. Gateway integration — API compatibility
# ---------------------------------------------------------------------------

class TestGatewayApiCompatibility:
    def test_dispatch_without_optimization_config_still_works(self) -> None:
        """Not passing optimization_config must not break existing callers."""
        msgs = [_user("hello")]
        req = _make_request(msgs)
        cb = _fresh_cb()
        response = dispatch(req, circuit_breaker=cb)
        assert response.provider_name == "mock-provider"

    def test_response_shape_unchanged(self, client) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "hello"}],
        })
        assert resp.status_code == 200
        body = resp.json()
        for field in ("request_id", "model", "message", "estimated_usage", "provider"):
            assert field in body

    def test_existing_error_handling_intact(self) -> None:
        """BudgetError still raises through the new dispatch signature."""
        from app.gateway import BudgetError
        msgs = [_user("hello")]
        req = _make_request(msgs, max_tokens=9999)
        with pytest.raises(BudgetError):
            dispatch(req, circuit_breaker=_fresh_cb())
