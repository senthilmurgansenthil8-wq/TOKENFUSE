"""
Runtime Decision Engine for the TOKENFUSE Gateway.

Purpose
-------
Given a snapshot of runtime signals — cost pressure, loop detection,
budget headroom and request rate — produce a single deterministic
Decision that the gateway can act on immediately.

Design constraints
------------------
* Pure function.  decide() is stateless; callers own state.
* Deterministic.  The same signals always yield the same Decision.
* No I/O.  No database reads, no HTTP calls, no filesystem access.
* No side-effects.  decide() never modifies any argument.
* Reuses enums from loop_detector (RecommendedAction, Outcome) rather
  than duplicating them.
* Missing / None signals are handled gracefully; the function never
  raises on a None field — it falls back to safe defaults.

Milestone 7 scope
-----------------
* Decision              — the six possible outcomes with priority order.
* DecisionInput         — a frozen dataclass carrying all runtime signals.
* DecisionResult        — the immutable decision output with rationale.
* decide()              — the core pure function.

Decision priority (highest first)
----------------------------------
  TRIP > THROTTLE > RECOVER > NUDGE > OPTIMIZE > ALLOW

What is deliberately NOT here
------------------------------
* No gateway integration or request modification.
* No persistence.
* No async/await.
* No circuit-breaker state management (see future circuit_breaker engine).
* No embedding / NLP on prompt content.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from app.engines.loop_detector import LoopDetectionResult, RecommendedAction


# ---------------------------------------------------------------------------
# Decision enum
# ---------------------------------------------------------------------------

class Decision(str, Enum):
    """
    The six possible runtime decisions, ordered from most to least severe.

    Priority: TRIP > THROTTLE > RECOVER > NUDGE > OPTIMIZE > ALLOW

    TRIP      — Hard stop.  Do not proceed; circuit is open.
    THROTTLE  — Slow the caller down; reduce throughput.
    RECOVER   — A failure pattern was seen; take corrective action.
    NUDGE     — A soft warning; caller should consider adjusting.
    OPTIMIZE  — Conditions allow a cost/quality improvement.
    ALLOW     — Proceed normally.
    """
    TRIP     = "trip"
    THROTTLE = "throttle"
    RECOVER  = "recover"
    NUDGE    = "nudge"
    OPTIMIZE = "optimize"
    ALLOW    = "allow"


# Priority map: lower value = higher priority.
_PRIORITY: dict[Decision, int] = {
    Decision.TRIP:     0,
    Decision.THROTTLE: 1,
    Decision.RECOVER:  2,
    Decision.NUDGE:    3,
    Decision.OPTIMIZE: 4,
    Decision.ALLOW:    5,
}


# ---------------------------------------------------------------------------
# Input / output types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DecisionInput:
    """
    A snapshot of all runtime signals used by decide().

    All fields are optional (None is accepted).  The decision engine uses
    safe defaults for any missing signal so callers can omit fields they
    do not track yet.

    Fields
    ------
    loop_result:
        The latest LoopDetectionResult from the loop detector engine.
        None → treated as "no loop detected".

    budget_remaining_pct:
        Budget remaining as a fraction of total budget [0.0, 1.0].
        0.0 = fully exhausted; 1.0 = fully available.
        None → treated as fully available (1.0).
        Values outside [0.0, 1.0] are clamped.

    cost_spike_factor:
        Ratio of the last request's cost to the rolling average cost.
        1.0 = exactly average; 2.0 = twice the average.
        None → treated as 1.0 (no spike).
        Negative values treated as 0.0.

    request_rate_pct:
        Current request rate as a fraction of the allowed maximum [0.0, 1.0].
        1.0 = at the rate limit; 0.0 = idle.
        None → treated as 0.0 (no rate pressure).
        Values outside [0.0, 1.0] are clamped.
    """
    loop_result: Optional[LoopDetectionResult] = field(default=None)
    budget_remaining_pct: Optional[float] = field(default=None)
    cost_spike_factor: Optional[float] = field(default=None)
    request_rate_pct: Optional[float] = field(default=None)


@dataclass(frozen=True)
class DecisionResult:
    """
    The output of decide().

    Fields
    ------
    decision:
        The highest-priority Decision that applies given the signals.
    reason:
        A human-readable explanation of why this decision was reached.
        Contains only signal names and threshold values, never prompt
        content, credentials or PII.
    contributing_signals:
        A tuple of short labels for each signal that contributed to the
        decision (e.g. ``("loop_abort", "budget_critical")``).  Empty
        when decision is ALLOW.
    """
    decision: Decision
    reason: str
    contributing_signals: tuple[str, ...]


# ---------------------------------------------------------------------------
# Thresholds  (module-level constants for easy review and testing)
# ---------------------------------------------------------------------------

# Budget thresholds
_BUDGET_TRIP_PCT      = 0.0   # exactly zero remaining → TRIP
_BUDGET_THROTTLE_PCT  = 0.10  # ≤ 10 % remaining → THROTTLE
_BUDGET_NUDGE_PCT     = 0.25  # ≤ 25 % remaining → NUDGE

# Cost spike thresholds
_COST_THROTTLE_FACTOR = 5.0   # ≥ 5× average → THROTTLE
_COST_NUDGE_FACTOR    = 2.0   # ≥ 2× average → NUDGE
_COST_OPTIMIZE_FACTOR = 1.5   # ≥ 1.5× average → OPTIMIZE (cheaper route)

# Rate thresholds
_RATE_THROTTLE_PCT    = 0.90  # ≥ 90 % of limit → THROTTLE
_RATE_NUDGE_PCT       = 0.75  # ≥ 75 % of limit → NUDGE


# ---------------------------------------------------------------------------
# Core decision function
# ---------------------------------------------------------------------------

def decide(signals: DecisionInput) -> DecisionResult:
    """
    Evaluate runtime signals and return the highest-priority Decision.

    The function evaluates every applicable rule, collects all candidate
    decisions, and returns the one with the highest priority according to:

        TRIP > THROTTLE > RECOVER > NUDGE > OPTIMIZE > ALLOW

    Parameters
    ----------
    signals:
        A DecisionInput snapshot.  May contain None fields.

    Returns
    -------
    DecisionResult
        Always returns a valid result.  Never raises.
    """
    # Normalise / clamp all inputs up front so rule logic is clean.
    budget    = _clamp(signals.budget_remaining_pct,  default=1.0, lo=0.0, hi=1.0)
    spike     = _clamp(signals.cost_spike_factor,     default=1.0, lo=0.0, hi=None)
    rate      = _clamp(signals.request_rate_pct,      default=0.0, lo=0.0, hi=1.0)
    loop      = signals.loop_result  # may be None

    candidates: list[tuple[Decision, str]] = []  # (decision, signal_label)

    # ------------------------------------------------------------------
    # Rule 1: Loop detector — TRIP / THROTTLE / RECOVER / NUDGE
    # ------------------------------------------------------------------
    if loop is not None and loop.detected:
        action = loop.recommended_action
        if action == RecommendedAction.ABORT:
            candidates.append((Decision.TRIP, "loop_abort"))
        elif action == RecommendedAction.ESCALATE:
            candidates.append((Decision.RECOVER, "loop_escalate"))
        elif action == RecommendedAction.BACKOFF:
            candidates.append((Decision.THROTTLE, "loop_backoff"))
        # WARN maps to NUDGE
        elif action == RecommendedAction.WARN:
            candidates.append((Decision.NUDGE, "loop_warn"))
    elif loop is not None and not loop.detected:
        # Not detected, but confidence is in the WARN range (> 0 and detected=False)
        if loop.recommended_action == RecommendedAction.WARN:
            candidates.append((Decision.NUDGE, "loop_pre_warn"))

    # ------------------------------------------------------------------
    # Rule 2: Budget — TRIP / THROTTLE / NUDGE
    # ------------------------------------------------------------------
    if budget <= _BUDGET_TRIP_PCT:
        candidates.append((Decision.TRIP, "budget_exhausted"))
    elif budget <= _BUDGET_THROTTLE_PCT:
        candidates.append((Decision.THROTTLE, "budget_critical"))
    elif budget <= _BUDGET_NUDGE_PCT:
        candidates.append((Decision.NUDGE, "budget_low"))

    # ------------------------------------------------------------------
    # Rule 3: Cost spike — THROTTLE / NUDGE / OPTIMIZE
    # ------------------------------------------------------------------
    if spike >= _COST_THROTTLE_FACTOR:
        candidates.append((Decision.THROTTLE, "cost_spike_severe"))
    elif spike >= _COST_NUDGE_FACTOR:
        candidates.append((Decision.NUDGE, "cost_spike_moderate"))
    elif spike >= _COST_OPTIMIZE_FACTOR:
        candidates.append((Decision.OPTIMIZE, "cost_above_average"))

    # ------------------------------------------------------------------
    # Rule 4: Request rate — THROTTLE / NUDGE
    # ------------------------------------------------------------------
    if rate >= _RATE_THROTTLE_PCT:
        candidates.append((Decision.THROTTLE, "rate_critical"))
    elif rate >= _RATE_NUDGE_PCT:
        candidates.append((Decision.NUDGE, "rate_elevated"))

    # ------------------------------------------------------------------
    # Choose the highest-priority candidate
    # ------------------------------------------------------------------
    if not candidates:
        return DecisionResult(
            decision=Decision.ALLOW,
            reason="All signals within normal operating range.",
            contributing_signals=(),
        )

    # Sort by priority (ascending _PRIORITY value = higher priority)
    candidates.sort(key=lambda c: _PRIORITY[c[0]])
    best_decision = candidates[0][0]
    signals_hit   = tuple(dict.fromkeys(label for _, label in candidates))  # dedup, stable
    reason        = _build_reason(best_decision, candidates)

    return DecisionResult(
        decision=best_decision,
        reason=reason,
        contributing_signals=signals_hit,
    )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _clamp(
    value: Optional[float],
    *,
    default: float,
    lo: float,
    hi: Optional[float],
) -> float:
    """Return *value* clamped to [lo, hi]; return *default* if None."""
    if value is None:
        return default
    result = max(lo, value)
    if hi is not None:
        result = min(hi, result)
    return result


def _build_reason(
    best: Decision,
    candidates: list[tuple[Decision, str]],
) -> str:
    """Build a human-readable reason string from the winning candidates."""
    # List every contributing signal label (all, not just the winner)
    all_labels = [label for _, label in candidates]
    unique_labels = list(dict.fromkeys(all_labels))
    signals_str = ", ".join(unique_labels)
    return (
        f"Decision '{best.value}' selected. "
        f"Contributing signals: {signals_str}."
    )
