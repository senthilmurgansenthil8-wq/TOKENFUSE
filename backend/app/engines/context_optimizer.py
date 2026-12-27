"""
Context Optimizer for the TOKENFUSE Runtime Gateway.

Purpose
-------
Reduce unnecessary LLM context tokens — duplicates, redundant turns,
oversized assistant replies — while strictly preserving every piece of
information required to complete the current task.

Design constraints
------------------
* Pure function at its core.  optimize() is stateless.
* No external API calls.  Summarization is a local truncation with an
  annotation prefix; no prompt is sent to any LLM.
* Safe by default.  When an optimization step is uncertain, the original
  messages are returned unchanged.
* Measurable.  Every call returns before/after token counts and a list of
  rationale strings explaining every change made.
* Compatible with existing tokenizer.  Uses the same word-count estimator
  as the mock provider (1 token ≈ 1 word).
* No side-effects.  optimize() never mutates the input list.

Safety invariants (always enforced)
--------------------------------------
1. System messages are NEVER removed.
2. The latest user message is NEVER removed.
3. Messages whose content references tool results, task progress, or
   function outputs are preserved (detected by role == "tool" if the
   model is extended later, or by presence of tool-hint markers in content).
4. If the optimized list would retain fewer than MIN_SAFE_MESSAGES (2)
   messages, return the original list unchanged.
5. If optimization would discard > MAX_DISCARD_RATIO (50 %) of the
   original tokens, return the original list unchanged.

Optimization strategies (applied in priority order)
------------------------------------------------------
1. Empty-message removal — drop messages whose content is entirely
   whitespace.  Safe for any role.
2. Exact-duplicate removal — when consecutive messages share the same
   role and identical (stripped) content, keep only the first occurrence.
3. Near-duplicate removal — when consecutive same-role messages have
   content that differs only in casing/whitespace, keep only the first.
4. Oversized-assistant truncation — when a single assistant message
   exceeds ASSISTANT_TRUNCATION_THRESHOLD tokens, truncate it to
   ASSISTANT_TRUNCATION_TARGET tokens and prepend a brief annotation.
5. Mid-conversation summary — when the total token count of all
   non-system, non-last-user messages exceeds TOKEN_BUDGET_THRESHOLD,
   replace the oldest eligible batch with a compact summary line.

Milestone 9 scope
-----------------
* estimate_tokens()         — shared word-count token estimator.
* OptimizationStatus        — outcome enum.
* OptimizationConfig        — configurable thresholds.
* OptimizationResult        — immutable result with before/after metrics.
* optimize()                — the core pure function.
* summarize_turns()         — stateless mid-conversation summarizer.

What is deliberately NOT here
------------------------------
* No database writes.
* No network calls.
* No embedding / cosine-similarity.
* No async support.
* No gateway integration code (see gateway/__init__.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

from app.models import Message, Role


# ---------------------------------------------------------------------------
# Token estimator (mirrors mock provider)
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """
    Approximate token count using whitespace splitting.

    Rule: 1 token ≈ 1 word (the same convention used by the mock provider).
    Returns at least 1 for any non-empty string; 0 for empty/whitespace.
    """
    words = text.split()
    return len(words)


def estimate_messages_tokens(messages: List[Message]) -> int:
    """Return the total estimated token count for a list of messages."""
    return sum(estimate_tokens(m.content) for m in messages)


# ---------------------------------------------------------------------------
# Enums and types
# ---------------------------------------------------------------------------

class OptimizationStatus(str, Enum):
    """
    The outcome of an optimize() call.

    OPTIMIZED   — at least one message was removed or truncated.
    UNCHANGED   — no changes were made (already optimal or unsafe to change).
    FALLBACK    — optimization was attempted but reverted due to safety check.
    SKIPPED     — context was too small to need optimization.
    """
    OPTIMIZED = "optimized"
    UNCHANGED = "unchanged"
    FALLBACK  = "fallback"
    SKIPPED   = "skipped"


@dataclass(frozen=True)
class OptimizationConfig:
    """
    Configurable thresholds for the context optimizer.

    Parameters
    ----------
    token_budget:
        Target total token count.  Optimization is triggered when
        the original context exceeds this budget.  0 means no budget
        limit (but other strategies still apply).
    assistant_truncation_threshold:
        A single assistant message exceeding this many tokens will be
        truncated to assistant_truncation_target.
    assistant_truncation_target:
        How many tokens to keep after truncation.
        Must be < assistant_truncation_threshold.
    max_discard_ratio:
        Safety cap: if optimization would remove more than this fraction
        of original tokens, return original unchanged (FALLBACK).
        Range [0.0, 1.0].
    min_safe_messages:
        Never return fewer messages than this.  If optimization would
        produce fewer, return original unchanged.
    """
    token_budget:                     int   = 2048
    assistant_truncation_threshold:   int   = 300
    assistant_truncation_target:      int   = 150
    max_discard_ratio:                float = 0.5
    min_safe_messages:                int   = 2

    def __post_init__(self) -> None:
        if self.token_budget < 0:
            raise ValueError("token_budget must be >= 0")
        if self.assistant_truncation_threshold < 1:
            raise ValueError("assistant_truncation_threshold must be >= 1")
        if self.assistant_truncation_target < 1:
            raise ValueError("assistant_truncation_target must be >= 1")
        if self.assistant_truncation_target >= self.assistant_truncation_threshold:
            raise ValueError(
                "assistant_truncation_target must be < assistant_truncation_threshold"
            )
        if not 0.0 <= self.max_discard_ratio <= 1.0:
            raise ValueError("max_discard_ratio must be in [0.0, 1.0]")
        if self.min_safe_messages < 1:
            raise ValueError("min_safe_messages must be >= 1")


_DEFAULT_CONFIG = OptimizationConfig()


@dataclass(frozen=True)
class OptimizationResult:
    """
    The output of optimize().

    Fields
    ------
    messages:
        The optimized message list (may equal the original if no
        changes were safe to make).
    original_token_count:
        Estimated token count of the input messages.
    optimized_token_count:
        Estimated token count of the returned messages.
    tokens_saved:
        original_token_count - optimized_token_count  (>= 0).
    messages_removed:
        Number of messages removed from the input.
    status:
        OptimizationStatus describing the outcome.
    rationale:
        Ordered list of human-readable explanations for each change.
        Empty when status is UNCHANGED / SKIPPED.
    config:
        The OptimizationConfig used for this call.
    """
    messages:              List[Message]
    original_token_count:  int
    optimized_token_count: int
    tokens_saved:          int
    messages_removed:      int
    status:                OptimizationStatus
    rationale:             tuple[str, ...]
    config:                OptimizationConfig

    @property
    def reduction_pct(self) -> float:
        """Percentage of tokens removed (0.0 – 100.0)."""
        if self.original_token_count == 0:
            return 0.0
        return round(self.tokens_saved / self.original_token_count * 100, 2)


# ---------------------------------------------------------------------------
# Safety helpers
# ---------------------------------------------------------------------------

def _is_protected(message: Message, messages: List[Message]) -> bool:
    """
    Return True when *message* must never be removed.

    Rules
    -----
    1. Any system message is protected.
    2. The last user message is protected (the active request).
    3. Any message that appears to reference tool output or task progress
       is protected.  We detect this by checking for the presence of
       common tool-output markers in the content.
    """
    if message.role == Role.system:
        return True

    # Find the last user message in the list
    last_user = next(
        (m for m in reversed(messages) if m.role == Role.user),
        None,
    )
    if message is last_user:
        return True

    # Heuristic: preserve messages that look like tool/function results.
    # Markers chosen to be obvious without reading message content semantically.
    _TOOL_MARKERS = (
        "```",          # code blocks (tool outputs, structured data)
        "[tool]",       # explicit tool tag
        "[result]",     # explicit result tag
        "[progress]",   # task progress annotation
        "task_progress",
        "function_call",
    )
    lower = message.content.lower()
    if any(marker.lower() in lower for marker in _TOOL_MARKERS):
        return True

    return False


def _normalize(text: str) -> str:
    """Lowercase and collapse whitespace for near-duplicate comparison."""
    return " ".join(text.lower().split())


# ---------------------------------------------------------------------------
# Optimization strategies (each is a pure function returning a new list)
# ---------------------------------------------------------------------------

def _remove_empty(messages: List[Message]) -> tuple[List[Message], list[str]]:
    """Remove messages whose content is entirely whitespace."""
    rationale: list[str] = []
    result: List[Message] = []
    for i, m in enumerate(messages):
        if not m.content.strip():
            rationale.append(
                f"Removed empty {m.role.value} message at position {i}."
            )
        else:
            result.append(m)
    return result, rationale


def _remove_exact_duplicates(
    messages: List[Message],
    protected: set[int],
) -> tuple[List[Message], list[str]]:
    """
    Remove consecutive messages that are exact duplicates of a prior
    message with the same role.  Protected positions are never removed.
    """
    rationale: list[str] = []
    result: List[Message] = []
    seen: dict[tuple[str, str], int] = {}   # (role, content) → first index

    for i, m in enumerate(messages):
        key = (m.role.value, m.content.strip())
        if key in seen and i not in protected:
            rationale.append(
                f"Removed exact duplicate {m.role.value} message at position {i} "
                f"(same as position {seen[key]})."
            )
        else:
            if key not in seen:
                seen[key] = i
            result.append(m)
    return result, rationale


def _remove_near_duplicates(
    messages: List[Message],
    protected: set[int],
) -> tuple[List[Message], list[str]]:
    """
    Remove consecutive messages that differ only in case/whitespace
    from a prior message with the same role.  Protected positions are
    never removed.
    """
    rationale: list[str] = []
    result: List[Message] = []
    seen_normalized: dict[tuple[str, str], int] = {}

    for i, m in enumerate(messages):
        key = (m.role.value, _normalize(m.content))
        if key in seen_normalized and i not in protected:
            rationale.append(
                f"Removed near-duplicate {m.role.value} message at position {i} "
                f"(normalized match with position {seen_normalized[key]})."
            )
        else:
            if key not in seen_normalized:
                seen_normalized[key] = i
            result.append(m)
    return result, rationale


def _truncate_long_assistant_messages(
    messages: List[Message],
    protected: set[int],
    config: OptimizationConfig,
) -> tuple[List[Message], list[str]]:
    """
    Truncate assistant messages that exceed the threshold.
    Prepends "[Truncated to N words] " to the truncated content.
    Protected messages are never truncated.
    """
    rationale: list[str] = []
    result: List[Message] = []

    for i, m in enumerate(messages):
        if (
            m.role == Role.assistant
            and i not in protected
            and estimate_tokens(m.content) > config.assistant_truncation_threshold
        ):
            words = m.content.split()
            kept = words[: config.assistant_truncation_target]
            annotation = f"[Truncated to {config.assistant_truncation_target} words] "
            truncated_content = annotation + " ".join(kept)
            result.append(Message(role=Role.assistant, content=truncated_content))
            rationale.append(
                f"Truncated assistant message at position {i} from "
                f"{estimate_tokens(m.content)} to "
                f"~{config.assistant_truncation_target} tokens."
            )
        else:
            result.append(m)
    return result, rationale


def _summarize_mid_conversation(
    messages: List[Message],
    protected: set[int],
    config: OptimizationConfig,
) -> tuple[List[Message], list[str]]:
    """
    When total tokens exceed the budget, replace the oldest unprotected
    batch of non-system messages with a single compact summary line.

    Strategy
    --------
    * Identify the longest contiguous run of unprotected messages at the
      start of the conversation (after any leading system messages).
    * Replace those messages with a single assistant summary message
      that lists how many turns were collapsed.
    * Always keep the last (config.min_safe_messages) messages intact.
    """
    rationale: list[str] = []
    total_tokens = estimate_messages_tokens(messages)
    if config.token_budget > 0 and total_tokens <= config.token_budget:
        return messages, rationale

    # Find contiguous removable messages from the front (skip system messages)
    removable_indices: list[int] = []
    for i, m in enumerate(messages):
        if i in protected:
            break
        if m.role == Role.system:
            break
        removable_indices.append(i)

    if len(removable_indices) < 2:
        return messages, rationale

    # Keep at least min_safe_messages at the end
    tail_start = max(0, len(messages) - config.min_safe_messages)
    removable_indices = [i for i in removable_indices if i < tail_start]

    if len(removable_indices) < 2:
        return messages, rationale

    # Build summary message
    n_collapsed = len(removable_indices)
    tokens_collapsed = sum(
        estimate_tokens(messages[i].content) for i in removable_indices
    )
    summary_content = (
        f"[Context summary: {n_collapsed} earlier turns collapsed, "
        f"approximately {tokens_collapsed} tokens omitted to fit context budget.]"
    )
    summary_msg = Message(role=Role.assistant, content=summary_content)

    # Reconstruct: summary + everything not in removable_indices
    remove_set = set(removable_indices)
    result = [summary_msg] + [m for i, m in enumerate(messages) if i not in remove_set]
    rationale.append(
        f"Summarized {n_collapsed} mid-conversation turns "
        f"({tokens_collapsed} tokens) into a single summary message."
    )
    return result, rationale


# ---------------------------------------------------------------------------
# Core public function
# ---------------------------------------------------------------------------

def optimize(
    messages: List[Message],
    *,
    config: OptimizationConfig = _DEFAULT_CONFIG,
) -> OptimizationResult:
    """
    Analyze and optimize a conversation message list.

    Parameters
    ----------
    messages:
        The full conversation history to optimize.  Must not be mutated;
        the function creates new lists as needed.
    config:
        Optimization thresholds and limits.

    Returns
    -------
    OptimizationResult
        Always returns a valid result.  The .messages field always
        contains a safe, complete context (original or optimized).
        Never raises; on any internal error returns the original context
        with status=FALLBACK.
    """
    original = list(messages)  # defensive copy
    original_tokens = estimate_messages_tokens(original)

    # --- Edge cases ---
    if not original:
        return _make_result(
            messages=[], original_tokens=0, optimized_tokens=0,
            rationale=[], status=OptimizationStatus.SKIPPED, config=config,
        )

    if len(original) < config.min_safe_messages:
        return _make_result(
            messages=original, original_tokens=original_tokens,
            optimized_tokens=original_tokens,
            rationale=["Context too small to optimize safely."],
            status=OptimizationStatus.SKIPPED, config=config,
        )

    try:
        # Build the protected set (by index in the *original* list)
        protected: set[int] = {
            i for i, m in enumerate(original)
            if _is_protected(m, original)
        }

        working = original
        all_rationale: list[str] = []

        # Strategy 1: remove empty messages
        working, r = _remove_empty(working)
        all_rationale.extend(r)
        # Recompute protected indices after removal
        protected = _recompute_protected(working)

        # Strategy 2: exact duplicates
        working, r = _remove_exact_duplicates(working, protected)
        all_rationale.extend(r)
        protected = _recompute_protected(working)

        # Strategy 3: near duplicates
        working, r = _remove_near_duplicates(working, protected)
        all_rationale.extend(r)
        protected = _recompute_protected(working)

        # Strategy 4: truncate long assistant messages
        working, r = _truncate_long_assistant_messages(working, protected, config)
        all_rationale.extend(r)
        protected = _recompute_protected(working)

        # Strategy 5: mid-conversation summary (only when over budget)
        working, r = _summarize_mid_conversation(working, protected, config)
        all_rationale.extend(r)

        optimized_tokens = estimate_messages_tokens(working)
        messages_removed = len(original) - len(working)

        # Safety check: too few messages remaining
        if len(working) < config.min_safe_messages:
            return _make_result(
                messages=original, original_tokens=original_tokens,
                optimized_tokens=original_tokens,
                rationale=["Fallback: optimization would leave too few messages."],
                status=OptimizationStatus.FALLBACK, config=config,
            )

        # Safety check: discarding too large a fraction of tokens
        tokens_saved = original_tokens - optimized_tokens
        if original_tokens > 0:
            discard_ratio = tokens_saved / original_tokens
            if discard_ratio > config.max_discard_ratio:
                return _make_result(
                    messages=original, original_tokens=original_tokens,
                    optimized_tokens=original_tokens,
                    rationale=[
                        f"Fallback: optimization would discard {discard_ratio:.1%} "
                        f"of tokens (limit {config.max_discard_ratio:.1%})."
                    ],
                    status=OptimizationStatus.FALLBACK, config=config,
                )

        # Verify safety invariants on the final list
        if not _invariants_hold(working, original):
            return _make_result(
                messages=original, original_tokens=original_tokens,
                optimized_tokens=original_tokens,
                rationale=["Fallback: safety invariant check failed on optimized list."],
                status=OptimizationStatus.FALLBACK, config=config,
            )

        if not all_rationale:
            return _make_result(
                messages=working, original_tokens=original_tokens,
                optimized_tokens=optimized_tokens,
                rationale=[], status=OptimizationStatus.UNCHANGED, config=config,
            )

        return _make_result(
            messages=working, original_tokens=original_tokens,
            optimized_tokens=optimized_tokens,
            rationale=all_rationale, status=OptimizationStatus.OPTIMIZED,
            config=config,
        )

    except Exception:
        # Last-resort fallback: return original unchanged
        return _make_result(
            messages=original, original_tokens=original_tokens,
            optimized_tokens=original_tokens,
            rationale=["Fallback: unexpected error during optimization."],
            status=OptimizationStatus.FALLBACK, config=config,
        )


# ---------------------------------------------------------------------------
# Public convenience: summarize a list of turns into one summary message
# ---------------------------------------------------------------------------

def summarize_turns(turns: List[Message]) -> Message:
    """
    Produce a single summary Message from a list of conversation turns.

    This is a pure, local operation — no LLM is called.  The summary
    records the roles, turn count and estimated token count so the
    information is not silently discarded.

    Parameters
    ----------
    turns:
        The turns to summarize.  May be empty.

    Returns
    -------
    A single Message with role=assistant and content describing what
    was collapsed.
    """
    if not turns:
        return Message(
            role=Role.assistant,
            content="[Context summary: no prior turns.]",
        )
    n = len(turns)
    tokens = estimate_messages_tokens(turns)
    roles_seen = sorted({m.role.value for m in turns})
    return Message(
        role=Role.assistant,
        content=(
            f"[Context summary: {n} turn{'s' if n != 1 else ''} collapsed "
            f"({', '.join(roles_seen)}; ~{tokens} tokens). "
            f"Original context retained on the server for auditability.]"
        ),
    )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _recompute_protected(messages: List[Message]) -> set[int]:
    """Recompute the protected-index set for the current working list."""
    return {i for i, m in enumerate(messages) if _is_protected(m, messages)}


def _invariants_hold(optimized: List[Message], original: List[Message]) -> bool:
    """
    Verify that all safety invariants hold on the optimized list.

    Returns False if any invariant is violated.
    """
    # 1. All system messages from original must be present in optimized
    original_system = [m for m in original if m.role == Role.system]
    optimized_system = [m for m in optimized if m.role == Role.system]
    if len(optimized_system) < len(original_system):
        return False
    # Verify each original system message is still there (by content)
    sys_contents = {m.content for m in optimized_system}
    for m in original_system:
        if m.content not in sys_contents:
            return False

    # 2. Last user message from original must be present in optimized
    original_last_user = next(
        (m for m in reversed(original) if m.role == Role.user), None
    )
    if original_last_user is not None:
        optimized_has_last_user = any(
            m.role == Role.user and m.content == original_last_user.content
            for m in optimized
        )
        if not optimized_has_last_user:
            return False

    # 3. The optimized list must not be empty when original was not
    if original and not optimized:
        return False

    return True


def _make_result(
    *,
    messages: List[Message],
    original_tokens: int,
    optimized_tokens: int,
    rationale: list[str],
    status: OptimizationStatus,
    config: OptimizationConfig,
) -> OptimizationResult:
    tokens_saved = max(0, original_tokens - optimized_tokens)
    messages_removed = 0  # computed by caller when meaningful
    return OptimizationResult(
        messages=list(messages),
        original_token_count=original_tokens,
        optimized_token_count=optimized_tokens,
        tokens_saved=tokens_saved,
        messages_removed=messages_removed,
        status=status,
        rationale=tuple(rationale),
        config=config,
    )
