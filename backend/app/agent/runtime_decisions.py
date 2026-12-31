"""
Mapping from actual backend decisions to agent-level effects.

This module deliberately does NOT re-implement any backend protection
engine.  It calls the backend's own pure functions
(``decide()`` / ``build_intervention()``) and translates their real
return values — plus the real ``InterventionBlockedError.intervention``
carried by gateway exceptions — into a small ``RuntimeEffect`` the agent
can act on.

Verified backend contracts used here (nothing invented):

* ``Decision``: ALLOW, OPTIMIZE, NUDGE, THROTTLE, RECOVER, TRIP.
* ``InterventionResult`` fields: ``intervention_type``, ``decision``,
  ``allowed``, ``message``, ``throttle_delay_seconds``,
  ``recovery_action``, ``circuit_state``.  ``allowed`` is True only for
  ALLOW / OPTIMIZE (PROVIDE_GUIDANCE) / NUDGE (EMIT_WARNING); THROTTLE,
  RECOVER and TRIP are blocked by the gateway.
* ``GatewayResponse`` carries NO decision/intervention fields.  On a
  successful call the agent therefore infers the effect from the signals
  it supplied (via ``decide()``); on a blocked call the authoritative
  effect comes from the exception's ``InterventionResult``.

NUDGE and THROTTLE stay distinct: NUDGE is allowed (proceed with a
warning recorded), THROTTLE is blocked with a bounded delay.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

from app.engines.decision import Decision, DecisionInput, DecisionResult, decide
from app.engines.intervention import (
    InterventionResult,
    InterventionType,
    build_intervention,
)
from app.engines.loop_detector import LoopDetectionResult


class AgentAction(str, Enum):
    """What the agent should do in response to a RuntimeEffect."""

    PROCEED = "proceed"
    PROCEED_WITH_WARNING = "proceed_with_warning"  # NUDGE: allowed, warned
    WAIT_AND_RETRY = "wait_and_retry"              # THROTTLE: bounded retry
    RECOVER = "recover"                            # RECOVER: blocked, stop
    STOP = "stop"                                  # TRIP: blocked, stop
    FAIL = "fail"                                  # non-intervention error


# Decisions the gateway lets proceed to the provider.
_ALLOWED_DECISIONS = frozenset(
    {Decision.ALLOW, Decision.OPTIMIZE, Decision.NUDGE}
)

#: Effect came from a real gateway InterventionResult (blocked call).
DECISION_SOURCE_GATEWAY_BLOCKED = "gateway_blocked"
#: Effect was derived locally by re-running backend decide() on the
#: supplied signals (successful call — GatewayResponse carries no
#: decision field, so this must never be presented as authoritative).
DECISION_SOURCE_DERIVED = "derived_from_signals"


@dataclass(frozen=True)
class RuntimeEffect:
    """
    Agent-level translation of one backend decision/intervention/error.

    ``decision`` is None only for non-intervention errors (provider,
    budget-ceiling, unsupported-model or unexpected exceptions).  Such
    errors are NEVER converted to ALLOW: ``allowed`` stays False and
    ``error_type`` records the exception class name.

    ``decision_source`` (Phase 4, Fix 4) distinguishes authoritative
    gateway interventions (``gateway_blocked``) from locally derived
    evaluations of supplied signals (``derived_from_signals``); it is
    None for non-intervention errors.
    """

    decision: Optional[Decision]
    allowed: bool
    message: str
    throttle_delay_seconds: Optional[float] = None
    recovery_action: Optional[str] = None
    intervention_type: Optional[InterventionType] = None
    contributing_signals: Tuple[str, ...] = ()
    error_type: Optional[str] = None
    decision_source: Optional[str] = None

    @property
    def is_blocked(self) -> bool:
        return not self.allowed

    @property
    def is_throttle(self) -> bool:
        return self.decision == Decision.THROTTLE

    @property
    def is_nudge(self) -> bool:
        return self.decision == Decision.NUDGE

    @property
    def must_stop(self) -> bool:
        """TRIP and RECOVER are hard stops for the current run."""
        return self.decision in (Decision.TRIP, Decision.RECOVER)

    @property
    def action(self) -> AgentAction:
        if self.decision == Decision.NUDGE:
            return AgentAction.PROCEED_WITH_WARNING
        if self.decision == Decision.THROTTLE:
            return AgentAction.WAIT_AND_RETRY
        if self.decision == Decision.RECOVER:
            return AgentAction.RECOVER
        if self.decision == Decision.TRIP:
            return AgentAction.STOP
        if self.decision in (Decision.ALLOW, Decision.OPTIMIZE):
            return AgentAction.PROCEED
        return AgentAction.FAIL


# ---------------------------------------------------------------------------
# Backend decision -> effect
# ---------------------------------------------------------------------------

def effect_from_intervention(
    intervention: InterventionResult,
    decision_source: str = DECISION_SOURCE_GATEWAY_BLOCKED,
) -> RuntimeEffect:
    """Translate a real InterventionResult (backend-owned fields only)."""
    return RuntimeEffect(
        decision=intervention.decision,
        allowed=intervention.allowed,
        message=intervention.message,
        throttle_delay_seconds=intervention.throttle_delay_seconds,
        recovery_action=intervention.recovery_action,
        intervention_type=intervention.intervention_type,
        decision_source=decision_source,
    )


def effect_from_decision_result(result: DecisionResult) -> RuntimeEffect:
    """
    Translate a DecisionResult via the backend's own build_intervention()
    mapping, so delay/recovery/allowed semantics are never duplicated.
    """
    effect = effect_from_intervention(build_intervention(result))
    # RuntimeEffect is frozen; rebuild carrying the decision-level
    # signals.  This path is a local derivation from supplied signals,
    # never a confirmed gateway decision (Fix 4).
    return RuntimeEffect(
        decision=effect.decision,
        allowed=effect.allowed,
        message=effect.message,
        throttle_delay_seconds=effect.throttle_delay_seconds,
        recovery_action=effect.recovery_action,
        intervention_type=effect.intervention_type,
        contributing_signals=tuple(result.contributing_signals),
        decision_source=DECISION_SOURCE_DERIVED,
    )


def effect_from_signals(signals: DecisionInput) -> RuntimeEffect:
    """Run the backend decision engine on *signals* and map the result."""
    return effect_from_decision_result(decide(signals))


def effect_from_loop_result(loop_result: LoopDetectionResult) -> RuntimeEffect:
    """
    Map a loop-detection result through the backend decision engine
    (loop ABORT -> TRIP, ESCALATE -> RECOVER, BACKOFF -> THROTTLE,
    WARN -> NUDGE).  The mapping itself lives in decision.py.
    """
    return effect_from_signals(DecisionInput(loop_result=loop_result))


# ---------------------------------------------------------------------------
# Exceptions -> effect
# ---------------------------------------------------------------------------

def effect_from_exception(exc: BaseException) -> RuntimeEffect:
    """
    Map a gateway exception to an effect without swallowing its meaning.

    * ``InterventionBlockedError`` -> effect of its real
      ``.intervention`` (decision, allowed=False, throttle delay /
      recovery action preserved).
    * Anything else -> decision=None, allowed=False, FAIL action.
      Errors are never silently converted into ALLOW.
    """
    intervention = getattr(exc, "intervention", None)
    if intervention is not None and isinstance(intervention, InterventionResult):
        return effect_from_intervention(intervention)
    return RuntimeEffect(
        decision=None,
        allowed=False,
        message=f"{type(exc).__name__}: {exc}",
        error_type=type(exc).__name__,
    )


# Short aliases (same functions, discoverable names).
map_decision_result = effect_from_decision_result
map_intervention = effect_from_intervention
map_signals = effect_from_signals
map_loop_result = effect_from_loop_result
map_exception = effect_from_exception


__all__ = [
    "AgentAction",
    "DECISION_SOURCE_DERIVED",
    "DECISION_SOURCE_GATEWAY_BLOCKED",
    "RuntimeEffect",
    "effect_from_decision_result",
    "effect_from_exception",
    "effect_from_intervention",
    "effect_from_loop_result",
    "effect_from_signals",
    "map_decision_result",
    "map_exception",
    "map_intervention",
    "map_loop_result",
    "map_signals",
    "_ALLOWED_DECISIONS",
]
