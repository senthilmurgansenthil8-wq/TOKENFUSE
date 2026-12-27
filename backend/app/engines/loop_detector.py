"""
Semantic Loop Detector for the TOKENFUSE Runtime Gateway.

Purpose
-------
Detect when an agent or automated caller is stuck in an unproductive
repetition cycle — repeating the same action/tool call without making
progress — and surface that signal so the caller can intervene.

Design constraints
------------------
* Detection is STRUCTURAL, not semantic.  Loops are identified by
  repeated identical (action, outcome) pairs and repeated failures,
  never by embedding similarity or NLP on prompt content.
* Detection-only: this engine returns a signal.  It never blocks,
  modifies or delays a request.
* No prompt text, credentials or sensitive content is ever stored.
  Only action identifiers, outcome codes and timestamps are tracked.
* Configurable threshold and window so callers can tune sensitivity.

Milestone 6 scope
-----------------
* ActionEvent        — a single observed (action_id, outcome) event.
* LoopDetectionResult — the structured signal returned by detect().
* LoopDetector       — stateful detector; call record() then detect().
* detect_from_history() — stateless convenience wrapper.

What is deliberately NOT here
------------------------------
* No gateway integration (detection-only, no request blocking).
* No database writes.
* No embedding / cosine-similarity checks.
* No circuit-breaker logic.
* No AWS / external service calls.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Deque, List, Optional


# ---------------------------------------------------------------------------
# Public enums
# ---------------------------------------------------------------------------

class Outcome(str, Enum):
    """
    The observable outcome of a single action execution.

    SUCCESS  — the action completed without error.
    FAILURE  — the action raised an error or returned a non-success code.
    PARTIAL  — the action completed but produced no meaningful progress
               (e.g. empty result, no-op).
    """
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"


class RecommendedAction(str, Enum):
    """What the caller should consider doing when a loop is detected."""
    CONTINUE    = "continue"      # no loop detected
    WARN        = "warn"          # pattern seen but below hard threshold
    BACKOFF     = "backoff"       # repeated failures — slow down
    ESCALATE    = "escalate"      # repeated pattern — escalate to human
    ABORT       = "abort"         # high-confidence stuck loop — stop


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ActionEvent:
    """
    A single recorded action with its outcome.

    Fields
    ------
    action_id:
        A caller-defined string identifying the action type.
        Must NOT contain prompt text, user content or credentials.
        Examples: ``"search_web"``, ``"call_api:POST:/users"``,
        ``"read_file"``, ``"generate_code"``.
    outcome:
        The observable result of the action.
    timestamp:
        UTC timestamp of when the action was executed.  Defaults to now.
    task_progress:
        Optional monotonically increasing progress indicator (0.0–1.0).
        When provided, the detector uses it to distinguish legitimate
        repetition (progress advancing) from unproductive loops.
    """
    action_id: str
    outcome: Outcome
    timestamp: datetime = field(
        default_factory=lambda: datetime.now(tz=timezone.utc)
    )
    task_progress: Optional[float] = field(default=None)


@dataclass(frozen=True)
class LoopDetectionResult:
    """
    The result of a loop detection check.

    Fields
    ------
    detected:
        True when the detector is confident enough to flag a loop.
    confidence:
        A float in [0.0, 1.0].  Values ≥ 0.5 trigger ``detected=True``.
    reason:
        A human-readable explanation of what pattern was found.
        Never contains prompt content or credentials.
    repetition_count:
        How many times the triggering pattern was observed in the window.
    recommended_action:
        The suggested response from RecommendedAction.
    """
    detected: bool
    confidence: float
    reason: str
    repetition_count: int
    recommended_action: RecommendedAction


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_DEFAULT_THRESHOLD    = 3      # repetitions before flagging
_DEFAULT_WINDOW_SECS  = 300    # 5-minute sliding window
_DEFAULT_FAIL_THRESH  = 3      # consecutive failures before flagging
_CONFIDENCE_DETECTED  = 0.90
_CONFIDENCE_AT_THRESH = 0.50   # confidence at exactly threshold repetitions
_CONFIDENCE_WARN      = 0.35   # confidence just below threshold (warn only)
_CONFIDENCE_NONE      = 0.0
_PROGRESS_MIN_DELTA   = 0.01   # minimum progress delta to count as advancing


# ---------------------------------------------------------------------------
# LoopDetector
# ---------------------------------------------------------------------------

class LoopDetector:
    """
    Stateful loop detector for a single agent session.

    Usage
    -----
    ::

        detector = LoopDetector(threshold=3, window_seconds=300)
        detector.record(ActionEvent("search_web", Outcome.FAILURE))
        result = detector.detect()
        if result.detected:
            # surface the signal to the caller

    Parameters
    ----------
    threshold:
        Number of times the same (action_id, outcome) pair must appear
        within the window before a loop is flagged.  Must be >= 2.
    window_seconds:
        Length of the sliding time window in seconds.
    failure_threshold:
        Number of consecutive failures (any action) before flagging.
    """

    def __init__(
        self,
        threshold: int = _DEFAULT_THRESHOLD,
        window_seconds: int = _DEFAULT_WINDOW_SECS,
        failure_threshold: int = _DEFAULT_FAIL_THRESH,
    ) -> None:
        if threshold < 2:
            raise ValueError("threshold must be >= 2")
        if window_seconds < 1:
            raise ValueError("window_seconds must be >= 1")
        if failure_threshold < 2:
            raise ValueError("failure_threshold must be >= 2")

        self._threshold        = threshold
        self._window           = timedelta(seconds=window_seconds)
        self._fail_threshold   = failure_threshold
        self._history: Deque[ActionEvent] = deque()

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def record(self, event: ActionEvent) -> None:
        """Add *event* to the history (append-only, never modifies content)."""
        self._history.append(event)

    def clear(self) -> None:
        """Remove all recorded history."""
        self._history.clear()

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    @property
    def history(self) -> List[ActionEvent]:
        """Snapshot of the full (unwindowed) history."""
        return list(self._history)

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def detect(self) -> LoopDetectionResult:
        """
        Analyse the recent history and return a LoopDetectionResult.

        Detection rules (applied in priority order)
        -------------------------------------------
        1. Consecutive-failure loop:
           ``failure_threshold`` or more consecutive FAILURE outcomes
           for ANY action → BACKOFF / ESCALATE.

        2. Same-(action, outcome) repetition loop:
           The same (action_id, outcome) pair appears ``threshold`` or
           more times in the sliding window, WITH no meaningful progress
           between occurrences → WARN / ESCALATE / ABORT.

        3. No loop: returns detected=False, CONTINUE.

        Progress exemption
        ------------------
        If every occurrence of a repeated (action_id, outcome) pair is
        accompanied by task_progress values that advance by at least
        _PROGRESS_MIN_DELTA between consecutive occurrences, the
        repetition is treated as legitimate work, not a loop.
        """
        window_events = self._window_events()

        # Rule 1: consecutive failures
        consec_fail = self._consecutive_failures(window_events)
        if consec_fail >= self._fail_threshold:
            confidence  = min(1.0, 0.6 + 0.1 * (consec_fail - self._fail_threshold))
            recommended = (
                RecommendedAction.ABORT
                if confidence >= 0.9
                else RecommendedAction.BACKOFF
            )
            return LoopDetectionResult(
                detected=True,
                confidence=round(confidence, 4),
                reason=(
                    f"{consec_fail} consecutive failures detected "
                    f"within the observation window."
                ),
                repetition_count=consec_fail,
                recommended_action=recommended,
            )

        # Rule 2: repeated (action, outcome) pairs
        pair_counts = self._pair_counts(window_events)
        worst_pair, worst_count = self._worst_pair(pair_counts)

        if worst_count >= self._threshold:
            # Check whether progress is advancing for this pair
            if self._progress_advancing(window_events, worst_pair):
                return _no_loop()

            # Confidence: 0.50 at exactly threshold, scaling up to 0.90
            # as repetitions increase beyond threshold.
            over = worst_count - self._threshold          # 0 at threshold
            confidence = min(
                1.0,
                _CONFIDENCE_AT_THRESH
                + (_CONFIDENCE_DETECTED - _CONFIDENCE_AT_THRESH)
                * over
                / max(1, self._threshold),
            )
            # confidence >= 0.50 always here (over >= 0)
            recommended = (
                RecommendedAction.ABORT
                if confidence >= 0.95
                else RecommendedAction.ESCALATE
            )
            action_id, outcome = worst_pair
            return LoopDetectionResult(
                detected=True,
                confidence=round(confidence, 4),
                reason=(
                    f"Action '{action_id}' with outcome '{outcome}' "
                    f"repeated {worst_count} times without progress."
                ),
                repetition_count=worst_count,
                recommended_action=recommended,
            )

        # Below threshold — WARN only if count > 1
        if worst_count > 1:
            action_id, outcome = worst_pair
            return LoopDetectionResult(
                detected=False,
                confidence=round(_CONFIDENCE_WARN, 4),
                reason=(
                    f"Action '{action_id}' with outcome '{outcome}' "
                    f"seen {worst_count} times — below threshold."
                ),
                repetition_count=worst_count,
                recommended_action=RecommendedAction.WARN,
            )

        return _no_loop()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _window_events(self) -> List[ActionEvent]:
        """Return events within the sliding time window."""
        cutoff = datetime.now(tz=timezone.utc) - self._window
        return [e for e in self._history if e.timestamp >= cutoff]

    def _consecutive_failures(self, events: List[ActionEvent]) -> int:
        """Count trailing consecutive FAILURE events."""
        count = 0
        for event in reversed(events):
            if event.outcome == Outcome.FAILURE:
                count += 1
            else:
                break
        return count

    def _pair_counts(
        self, events: List[ActionEvent]
    ) -> Counter[tuple[str, str]]:
        return Counter((e.action_id, e.outcome.value) for e in events)

    def _worst_pair(
        self, counts: Counter[tuple[str, str]]
    ) -> tuple[tuple[str, str], int]:
        """Return the (action_id, outcome) pair with the highest count."""
        if not counts:
            return ("", ""), 0
        pair = counts.most_common(1)[0]
        return pair[0], pair[1]

    def _progress_advancing(
        self,
        events: List[ActionEvent],
        pair: tuple[str, str],
    ) -> bool:
        """
        Return True if task_progress is consistently advancing across
        all occurrences of *pair* in *events*.

        Returns False if any occurrence lacks a progress value, or if
        progress does not advance by at least _PROGRESS_MIN_DELTA between
        consecutive occurrences.
        """
        action_id, outcome_str = pair
        relevant = [
            e for e in events
            if e.action_id == action_id and e.outcome.value == outcome_str
        ]
        if len(relevant) < 2:
            return False
        if any(e.task_progress is None for e in relevant):
            return False

        progresses = [e.task_progress for e in relevant]  # type: ignore[misc]
        for i in range(1, len(progresses)):
            if progresses[i] - progresses[i - 1] < _PROGRESS_MIN_DELTA:
                return False
        return True


# ---------------------------------------------------------------------------
# Stateless convenience wrapper
# ---------------------------------------------------------------------------

def detect_from_history(
    events: List[ActionEvent],
    threshold: int = _DEFAULT_THRESHOLD,
    window_seconds: int = _DEFAULT_WINDOW_SECS,
    failure_threshold: int = _DEFAULT_FAIL_THRESH,
) -> LoopDetectionResult:
    """
    Run loop detection on a pre-built list of events.

    Convenience wrapper for callers that maintain their own history
    and do not want to manage a LoopDetector instance.
    """
    detector = LoopDetector(
        threshold=threshold,
        window_seconds=window_seconds,
        failure_threshold=failure_threshold,
    )
    for event in events:
        detector.record(event)
    return detector.detect()


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _no_loop() -> LoopDetectionResult:
    return LoopDetectionResult(
        detected=False,
        confidence=_CONFIDENCE_NONE,
        reason="No loop pattern detected.",
        repetition_count=0,
        recommended_action=RecommendedAction.CONTINUE,
    )
