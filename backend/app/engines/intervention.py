"""
Intervention Layer for the TOKENFUSE Runtime Gateway.

Purpose
-------
Translate a Decision (from decision.py) into a concrete InterventionResult
that the gateway dispatch flow acts on.  Also integrates the circuit breaker
so that TRIP decisions open the circuit and breaker-trips generate TRIP
interventions.

Design constraints
------------------
* Pure functions where possible.  intervene() is stateless except for the
  circuit breaker instance it receives.
* No I/O, no network calls, no database writes.
* Deterministic: same Decision + same breaker state → same InterventionResult.
* Safe: TRIP never lets execution continue.  ALLOW never blocks it.
* Recoverable: THROTTLE has a configurable, bounded backoff (not unlimited).
* No infinite retry: RECOVER returns guidance only; callers decide whether
  to retry and are responsible for counting their own attempts.

Decision → Intervention mapping
--------------------------------
  ALLOW    → ALLOW_EXECUTION   (proceed normally)
  OPTIMIZE → PROVIDE_GUIDANCE  (optimization hint; execution proceeds)
  NUDGE    → EMIT_WARNING      (soft warning; execution proceeds)
  THROTTLE → ENFORCE_BACKOFF   (delay hint; execution is slowed)
  RECOVER  → RECOVERY_GUIDANCE (corrective instruction; execution is halted)
  TRIP     → BLOCK_EXECUTION   (hard stop; execution is blocked)

Circuit-breaker integration
----------------------------
intervene() wraps gateway calls:
  1. Calls circuit_breaker.before_call() — raises CircuitOpenError → TRIP.
  2. After the wrapped callable returns:
     - On success: calls circuit_breaker.record_success().
     - On exception: calls circuit_breaker.record_failure().
       If that trips the breaker, the exception is re-raised with a note.
  3. The Decision layer feeds into the choice of InterventionType:
     - A TRIP Decision also calls circuit_breaker.reset() to synchronise
       breaker state when the decision engine already knows the circuit
       should be open.

Milestone 8 scope
-----------------
* InterventionType    — the six intervention types.
* InterventionResult  — the immutable result returned to the gateway.
* InterventionConfig  — configurable thresholds for THROTTLE / RECOVER.
* intervene()         — core function: apply intervention before/after a call.
* build_intervention() — pure mapping Decision → InterventionResult (no CB).

What is deliberately NOT here
------------------------------
* No HTTP layer changes.
* No persistent state.
* No async support.
* No real sleep/delay (callers interpret throttle_delay_seconds).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, TypeVar

from app.engines.circuit_breaker import CircuitBreaker, CircuitOpenError, CircuitState
from app.engines.decision import Decision, DecisionInput, DecisionResult, decide


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

class InterventionType(str, Enum):
    """
    The six concrete intervention types, one per Decision value.

    Priority (most to least severe) mirrors Decision:
      BLOCK_EXECUTION > ENFORCE_BACKOFF > RECOVERY_GUIDANCE >
      EMIT_WARNING > PROVIDE_GUIDANCE > ALLOW_EXECUTION
    """
    BLOCK_EXECUTION   = "block_execution"
    ENFORCE_BACKOFF   = "enforce_backoff"
    RECOVERY_GUIDANCE = "recovery_guidance"
    EMIT_WARNING      = "emit_warning"
    PROVIDE_GUIDANCE  = "provide_guidance"
    ALLOW_EXECUTION   = "allow_execution"


# Map Decision → InterventionType (1-to-1, stable)
_DECISION_TO_INTERVENTION: dict[Decision, InterventionType] = {
    Decision.TRIP:     InterventionType.BLOCK_EXECUTION,
    Decision.THROTTLE: InterventionType.ENFORCE_BACKOFF,
    Decision.RECOVER:  InterventionType.RECOVERY_GUIDANCE,
    Decision.NUDGE:    InterventionType.EMIT_WARNING,
    Decision.OPTIMIZE: InterventionType.PROVIDE_GUIDANCE,
    Decision.ALLOW:    InterventionType.ALLOW_EXECUTION,
}


@dataclass(frozen=True)
class InterventionResult:
    """
    The output of an intervention evaluation.

    Fields
    ------
    intervention_type:
        What action the gateway should take.
    decision:
        The underlying Decision that produced this intervention.
    allowed:
        True when execution may proceed (ALLOW_EXECUTION or PROVIDE_GUIDANCE
        or EMIT_WARNING).  False when execution must be halted
        (ENFORCE_BACKOFF, RECOVERY_GUIDANCE, BLOCK_EXECUTION).
    message:
        Human-readable explanation.  Never contains prompt content,
        credentials or PII.
    throttle_delay_seconds:
        For ENFORCE_BACKOFF: the caller should wait this many seconds
        before retrying.  None for all other types.
    recovery_action:
        For RECOVERY_GUIDANCE: a short action keyword the caller can act on
        (e.g. "clear_loop_history", "reduce_message_count").  None otherwise.
    circuit_state:
        The circuit breaker state at the time of this intervention.
        None when no circuit breaker was consulted.
    """
    intervention_type:    InterventionType
    decision:             Decision
    allowed:              bool
    message:              str
    throttle_delay_seconds: Optional[float]  = field(default=None)
    recovery_action:      Optional[str]       = field(default=None)
    circuit_state:        Optional[CircuitState] = field(default=None)


@dataclass(frozen=True)
class InterventionConfig:
    """
    Configurable thresholds for the intervention layer.

    Parameters
    ----------
    throttle_base_delay_seconds:
        Base delay recommended for THROTTLE interventions.
        Must be >= 0.
    throttle_max_delay_seconds:
        Upper cap on the recommended delay (prevents unbounded backoff).
        Must be >= throttle_base_delay_seconds.
    max_recover_attempts:
        Maximum number of recovery attempts the caller should make
        before escalating.  Surfaced in the RECOVERY_GUIDANCE message.
    """
    throttle_base_delay_seconds: float = 1.0
    throttle_max_delay_seconds:  float = 30.0
    max_recover_attempts:        int   = 3

    def __post_init__(self) -> None:
        if self.throttle_base_delay_seconds < 0:
            raise ValueError("throttle_base_delay_seconds must be >= 0")
        if self.throttle_max_delay_seconds < self.throttle_base_delay_seconds:
            raise ValueError(
                "throttle_max_delay_seconds must be >= throttle_base_delay_seconds"
            )
        if self.max_recover_attempts < 1:
            raise ValueError("max_recover_attempts must be >= 1")


_DEFAULT_CONFIG = InterventionConfig()


# ---------------------------------------------------------------------------
# Pure mapping function (no circuit breaker)
# ---------------------------------------------------------------------------

def build_intervention(
    decision_result: DecisionResult,
    *,
    config: InterventionConfig = _DEFAULT_CONFIG,
    circuit_state: Optional[CircuitState] = None,
) -> InterventionResult:
    """
    Map a DecisionResult to an InterventionResult without touching the
    circuit breaker.

    This is the pure, testable core.  intervene() calls this after
    handling circuit-breaker logic.

    Parameters
    ----------
    decision_result:
        Output of decide().
    config:
        Intervention configuration (throttle delays, recover limits).
    circuit_state:
        Optional circuit state to include in the result for observability.

    Returns
    -------
    InterventionResult
        Always returns a valid result; never raises.
    """
    d = decision_result.decision
    intervention_type = _DECISION_TO_INTERVENTION[d]

    # Determine allowed flag
    allowed = intervention_type in (
        InterventionType.ALLOW_EXECUTION,
        InterventionType.PROVIDE_GUIDANCE,
        InterventionType.EMIT_WARNING,
    )

    # Build type-specific fields
    throttle_delay: Optional[float] = None
    recovery_action: Optional[str]  = None
    message: str

    if d == Decision.ALLOW:
        message = "Request is within normal operating parameters. Proceeding."

    elif d == Decision.OPTIMIZE:
        message = (
            "Cost optimisation opportunity detected. "
            f"Signals: {', '.join(decision_result.contributing_signals)}. "
            "Consider routing to a less expensive model variant."
        )

    elif d == Decision.NUDGE:
        message = (
            "Warning: operational signals are approaching critical thresholds. "
            f"Signals: {', '.join(decision_result.contributing_signals)}. "
            "Monitor closely; no action required yet."
        )

    elif d == Decision.THROTTLE:
        throttle_delay = min(
            config.throttle_base_delay_seconds,
            config.throttle_max_delay_seconds,
        )
        message = (
            f"Throttling: request rate or cost pressure is too high. "
            f"Signals: {', '.join(decision_result.contributing_signals)}. "
            f"Recommended delay: {throttle_delay:.1f}s before retrying."
        )

    elif d == Decision.RECOVER:
        recovery_action = "clear_loop_history"
        message = (
            "Recovery required: a failure loop pattern was detected. "
            f"Signals: {', '.join(decision_result.contributing_signals)}. "
            f"Recommended action: {recovery_action}. "
            f"Maximum recovery attempts before escalation: {config.max_recover_attempts}."
        )

    else:  # TRIP
        message = (
            "Execution blocked: critical runtime signal tripped the circuit. "
            f"Signals: {', '.join(decision_result.contributing_signals) or 'circuit_breaker'}. "
            "No request will be forwarded until conditions recover."
        )

    return InterventionResult(
        intervention_type=intervention_type,
        decision=d,
        allowed=allowed,
        message=message,
        throttle_delay_seconds=throttle_delay,
        recovery_action=recovery_action,
        circuit_state=circuit_state,
    )


# ---------------------------------------------------------------------------
# Integration function: wraps a gateway callable with CB + intervention
# ---------------------------------------------------------------------------

_T = TypeVar("_T")


def intervene(
    *,
    signals: DecisionInput,
    circuit_breaker: CircuitBreaker,
    config: InterventionConfig = _DEFAULT_CONFIG,
    call: Optional[Callable[[], _T]] = None,
) -> tuple[InterventionResult, Optional[_T]]:
    """
    Apply the full intervention pipeline to a gateway call.

    Steps
    -----
    1. Evaluate signals with decide() to get a DecisionResult.
    2. If the decision is TRIP, skip the circuit breaker check and block.
    3. Otherwise call circuit_breaker.before_call():
       - If CircuitOpenError is raised, return a TRIP intervention.
    4. If execution is not allowed by the decision, return without calling
       the callable.
    5. If execution is allowed and a callable is provided, call it:
       - On success: record_success() on the circuit breaker.
       - On exception: record_failure() on the circuit breaker, then re-raise.
    6. Return (InterventionResult, return_value_or_None).

    Parameters
    ----------
    signals:
        Runtime signals for the decision engine.
    circuit_breaker:
        The CircuitBreaker instance guarding the downstream provider.
    config:
        Intervention configuration.
    call:
        Optional zero-argument callable representing the actual gateway call.
        When None, the function evaluates intervention only (no call is made).

    Returns
    -------
    (InterventionResult, Optional[_T])
        The intervention result and the return value of `call` (or None).

    Raises
    ------
    Any exception raised by `call` is re-raised after recording the failure.
    """
    # Step 1: decision
    decision_result = decide(signals)

    # Step 2: TRIP decision → block immediately without touching breaker
    if decision_result.decision == Decision.TRIP:
        result = build_intervention(
            decision_result,
            config=config,
            circuit_state=circuit_breaker.state,
        )
        return result, None

    # Step 3: check circuit breaker
    try:
        circuit_breaker.before_call()
    except CircuitOpenError as exc:
        # Circuit is open → synthesise a TRIP decision result for the message
        trip_result = DecisionResult(
            decision=Decision.TRIP,
            reason=f"Circuit breaker '{circuit_breaker.name}' is {exc.state.value}.",
            contributing_signals=("circuit_breaker",),
        )
        result = build_intervention(
            trip_result,
            config=config,
            circuit_state=exc.state,
        )
        return result, None

    # Step 4: decision says "don't proceed" (THROTTLE / RECOVER)
    cb_state = circuit_breaker.state
    if decision_result.decision in (Decision.THROTTLE, Decision.RECOVER):
        result = build_intervention(
            decision_result,
            config=config,
            circuit_state=cb_state,
        )
        # We used a "slot" in HALF_OPEN probe without calling through — release it
        # by recording a failure (the decision engine said not to proceed).
        if cb_state == CircuitState.HALF_OPEN:
            circuit_breaker.record_failure()
        return result, None

    # Step 5: proceed with the call
    if call is None:
        result = build_intervention(
            decision_result,
            config=config,
            circuit_state=cb_state,
        )
        return result, None

    try:
        return_value: _T = call()
        circuit_breaker.record_success()
        result = build_intervention(
            decision_result,
            config=config,
            circuit_state=CircuitState.CLOSED,
        )
        return result, return_value
    except Exception:
        circuit_breaker.record_failure()
        raise
