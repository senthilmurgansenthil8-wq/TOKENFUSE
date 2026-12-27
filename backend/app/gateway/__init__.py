"""
TOKENFUSE Runtime Gateway — public interface.

The single public function is dispatch().  The HTTP router
(app/routers/chat.py) calls it instead of calling provider modules
directly.

Milestone 1 responsibilities (unchanged)
-----------------------------------------
1. Validate the token budget (budget.enforce).
2. Resolve the correct provider module (router.get_provider).
3. Call the provider.
4. Catch provider-level errors and re-raise as ProviderError so the
   HTTP layer can handle them consistently.

Milestone 2 addition
--------------------
5. Record a UsageRecord for every request — success or failure —
   via the tracker module.  budget.record_usage() (the M1 log stub)
   is replaced by tracker calls so all usage data flows through one place.

Milestone 8 addition
--------------------
6. Run the intervention layer (decision engine + circuit breaker) around
   every provider call.  Blocked calls raise InterventionBlockedError so
   the HTTP layer can return the correct status code.
   The circuit breaker is a module-level singleton that persists across
   requests within the same process.

What is deliberately out of scope (future milestones)
------------------------------------------------------
* Provider fallback / retry
* Cost calculation
* Persistent ledger writes
* Loop detection
* Context optimisation
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.engines.circuit_breaker import CircuitBreaker
from app.engines.context_optimizer import (
    OptimizationConfig,
    OptimizationResult,
    OptimizationStatus,
    optimize,
)
from app.engines.decision import Decision, DecisionInput, decide
from app.engines.intervention import (
    InterventionConfig,
    InterventionResult,
    InterventionType,
    intervene,
)
from app.gateway import budget, router, tracker
from app.gateway.tracker import RequestStatus
from app.gateway.types import GatewayRequest, GatewayResponse
from app.logging_config import get_logger

logger = get_logger(__name__)

# Re-export so callers can catch without importing sub-modules.
UnsupportedModelError = router.UnsupportedModelError
BudgetError = budget.BudgetError


class ProviderError(Exception):
    """Wraps an unexpected exception raised by a provider module."""


class InterventionBlockedError(Exception):
    """
    Raised when the intervention layer blocks a request.

    Attributes
    ----------
    intervention:
        The InterventionResult that caused the block.
    """

    def __init__(self, message: str, intervention: InterventionResult) -> None:
        super().__init__(message)
        self.intervention = intervention


# ---------------------------------------------------------------------------
# Module-level singletons
# ---------------------------------------------------------------------------

# A single circuit breaker guards the provider layer for the lifetime of
# the process.  Tests that need a fresh breaker should use the
# reset_circuit_breaker() helper or pass their own breaker via
# dispatch(..., circuit_breaker=...).
_default_circuit_breaker = CircuitBreaker(
    failure_threshold=5,
    recovery_timeout_seconds=30.0,
    name="gateway",
)

_default_intervention_config = InterventionConfig()
_default_optimization_config = OptimizationConfig()


def reset_circuit_breaker() -> None:
    """
    Reset the module-level circuit breaker to CLOSED state.

    Intended for use in tests and controlled operational recovery.
    Not required in normal operation.
    """
    _default_circuit_breaker.reset()


def dispatch(
    request: GatewayRequest,
    *,
    signals: DecisionInput | None = None,
    circuit_breaker: CircuitBreaker | None = None,
    intervention_config: InterventionConfig | None = None,
    optimization_config: OptimizationConfig | None = None,
) -> GatewayResponse:
    """
    Route a validated chat request through the gateway and return the
    provider's response.

    Parameters
    ----------
    request:
        A GatewayRequest assembled by the HTTP router from the validated
        ChatRequest and the pre-generated request_id.
    signals:
        Optional DecisionInput for the intervention engine.  When None,
        an all-clear DecisionInput is used (no intervention pressure).
        Pass explicit signals in tests or higher-level orchestrators that
        have computed runtime pressure.
    circuit_breaker:
        Optional CircuitBreaker override.  Defaults to the module-level
        singleton.  Pass a custom instance in tests for isolation.
    intervention_config:
        Optional InterventionConfig override.  Defaults to the module-level
        singleton.

    optimization_config:
        Optional OptimizationConfig override.  When an OPTIMIZE decision
        fires, the message list is passed through the context optimizer
        with this config before being forwarded to the provider.
        Defaults to the module-level singleton.

    Returns
    -------
    GatewayResponse
        Contains the assistant message, token usage, and provider metadata.

    Raises
    ------
    UnsupportedModelError
        If the model is not in the provider registry.
    BudgetError
        If max_tokens exceeds the gateway ceiling.
    ProviderError
        If the provider module raises an unexpected exception.
    InterventionBlockedError
        If the intervention layer (decision engine or circuit breaker)
        determines the request must not proceed.
    """
    started_at = datetime.now(tz=timezone.utc)

    cb      = circuit_breaker     if circuit_breaker     is not None else _default_circuit_breaker
    cfg     = intervention_config if intervention_config is not None else _default_intervention_config
    opt_cfg = optimization_config if optimization_config is not None else _default_optimization_config
    sigs    = signals             if signals             is not None else DecisionInput()

    # 1. Budget check — record failure and re-raise if violated.
    try:
        budget.enforce(request)
    except BudgetError as exc:
        _t = _elapsed_ms(started_at)
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider="unknown",
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.BUDGET_EXCEEDED,
            error_detail=str(exc),
        )
        raise

    # 2. Resolve provider — record failure and re-raise if unknown.
    try:
        provider = router.get_provider(request.model)
    except UnsupportedModelError as exc:
        _t = _elapsed_ms(started_at)
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider="unknown",
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail=str(exc),
        )
        raise

    provider_name = getattr(provider, "PROVIDER_NAME", "unknown")

    # 2b. Context optimization — applied when the decision engine signals
    #     OPTIMIZE.  We evaluate decisions early here so the optimizer can
    #     run before the actual provider call.  The intervention layer
    #     (step 3) still runs and may decide to block; that is correct.
    messages_to_send = list(request.messages)
    optimization_result: OptimizationResult | None = None

    # Pre-evaluate the decision so we know whether to optimize now.
    # (intervene() will re-evaluate internally — that is intentional and
    #  harmless since decide() is pure and cheap.)
    _pre_decision = decide(sigs)
    if _pre_decision.decision == Decision.OPTIMIZE:
        optimization_result = optimize(messages_to_send, config=opt_cfg)
        if optimization_result.status == OptimizationStatus.OPTIMIZED:
            messages_to_send = optimization_result.messages
            logger.info(
                "request_id=%s context_optimized original_tokens=%d "
                "optimized_tokens=%d tokens_saved=%d",
                request.request_id,
                optimization_result.original_token_count,
                optimization_result.optimized_token_count,
                optimization_result.tokens_saved,
            )

    # 3. Intervention layer — decision engine + circuit breaker.
    #    Build a local callable so the intervene() function owns the call.
    def _provider_call():
        return provider.generate(
            messages=messages_to_send,
            max_tokens=request.max_tokens,
        )

    try:
        intervention_result, call_return = intervene(
            signals=sigs,
            circuit_breaker=cb,
            config=cfg,
            call=_provider_call,
        )
    except Exception as exc:
        # The provider callable raised — wrap and record as before.
        _t = _elapsed_ms(started_at)
        logger.exception(
            "request_id=%s provider_error provider=%s model=%s",
            request.request_id,
            provider_name,
            request.model,
        )
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider=provider_name,
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.PROVIDER_ERROR,
            error_detail=f"Provider raised {type(exc).__name__}",
        )
        raise ProviderError(
            f"Provider '{provider_name}' raised an unexpected error."
        ) from exc

    # 3a. Intervention blocked the request — record failure and raise.
    if not intervention_result.allowed:
        _t = _elapsed_ms(started_at)
        logger.warning(
            "request_id=%s intervention=%s decision=%s signals=%s",
            request.request_id,
            intervention_result.intervention_type.value,
            intervention_result.decision.value,
            intervention_result.message,
        )
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider=provider_name,
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.PROVIDER_ERROR,
            error_detail=(
                f"Intervention blocked: {intervention_result.intervention_type.value}"
            ),
        )
        raise InterventionBlockedError(
            intervention_result.message,
            intervention=intervention_result,
        )

    # 3b. Allowed — call_return holds the (message, usage) tuple.
    assert call_return is not None, "intervene() returned allowed=True but no call_return"
    message, usage = call_return

    # 4. Build response.
    response = GatewayResponse(
        message=message,
        usage=usage,
        provider_name=provider_name,
        model_name=provider.MODEL_NAME,
    )

    # 5. Record successful usage (replaces budget.record_usage stub).
    _t = _elapsed_ms(started_at)
    tracker.record_success(
        request_id=request.request_id,
        model=response.model_name,
        provider=response.provider_name,
        started_at=started_at,
        duration_ms=_t,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
    )

    return response


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------

def _elapsed_ms(started_at: datetime) -> float:
    """Return wall-clock milliseconds since *started_at*."""
    return (datetime.now(tz=timezone.utc) - started_at).total_seconds() * 1000
