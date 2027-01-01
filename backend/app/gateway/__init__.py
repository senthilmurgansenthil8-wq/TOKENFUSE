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

Milestone 10 addition
--------------------
7. Predict and reserve token budgets before provider execution via the
   TokenBudgetGuardian.  Requests predicted to exceed a hard limit are
   rejected as BudgetError (fail-closed) and counted as blocked.
   Reservations are committed against actual usage on success and
   released without consumption when the provider fails or the request
   is blocked by the intervention layer.  The guardian's remaining
   budget fraction feeds the decision engine's existing budget signal
   so the 75 % / 90 % / 100 % thresholds produce NUDGE / THROTTLE / TRIP.

What is deliberately out of scope (future milestones)
------------------------------------------------------
* Provider fallback / retry
* Cost calculation
* Persistent ledger writes
* Loop detection
* Context optimisation
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from app.engines.circuit_breaker import CircuitBreaker
from app.engines.budget_guardian import (
    BudgetConfig,
    BudgetExceededError,
    TokenBudgetGuardian,
)
from app.engines.context_optimizer import (
    OptimizationConfig,
    OptimizationResult,
    OptimizationStatus,
    estimate_messages_tokens,
    optimize,
)
from app.engines.decision import Decision, DecisionInput, decide
from app.engines.intervention import (
    InterventionConfig,
    InterventionResult,
    InterventionType,
    intervene,
)
from app.engines.language import detect_language
from app.engines.loop_detector import Outcome as _LoopOutcome
from app.engines.runtime_monitor import RuntimeProtectionError, runtime_monitor
from app.gateway import budget, router, tracker
from app.gateway.tracker import RequestStatus
from app.gateway.types import GatewayRequest, GatewayResponse
from app.logging_config import get_logger

from app.providers.base import ProviderAdapterError

logger = get_logger(__name__)

# Re-export so callers can catch without importing sub-modules.
UnsupportedModelError = router.UnsupportedModelError
BudgetError = budget.BudgetError


class ProviderError(Exception):
    """Wraps an unexpected exception raised by a provider module."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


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
_default_budget_guardian = TokenBudgetGuardian(BudgetConfig())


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
    budget_guardian: TokenBudgetGuardian | None = None,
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
    budget_guardian:
        Optional TokenBudgetGuardian override.  Defaults to the
        module-level singleton.  Pass a fresh instance in tests for
        isolation; the singleton is shared process-wide otherwise.

    Returns
    -------
    GatewayResponse
        Contains the assistant message, token usage, and provider metadata.

    Raises
    ------
    UnsupportedModelError
        If the model is not in the provider registry.
    BudgetError
        If max_tokens exceeds the gateway ceiling OR the predicted token
        footprint exceeds a hard budget limit (fail-closed).
    ProviderError
        If the provider module raises an unexpected exception.
    InterventionBlockedError
        If the intervention layer (decision engine or circuit breaker)
        determines the request must not proceed.
    """
    started_at = datetime.now(tz=timezone.utc)
    t_perf_start = time.perf_counter()
    detected_lang = detect_language(
        request.messages,
        hint=getattr(request, "language", None),
    ).language

    cb      = circuit_breaker     if circuit_breaker     is not None else _default_circuit_breaker
    cfg     = intervention_config if intervention_config is not None else _default_intervention_config
    opt_cfg = optimization_config if optimization_config is not None else _default_optimization_config
    bg      = budget_guardian     if budget_guardian     is not None else _default_budget_guardian
    sigs    = signals             if signals             is not None else DecisionInput()

    # 1. Budget check — record failure and re-raise if violated.
    try:
        budget.enforce(request)
    except BudgetError as exc:
        _t = _elapsed_ms(t_perf_start)
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider="unknown",
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.BUDGET_EXCEEDED,
            error_detail=str(exc),
            language=detected_lang,
            user_id=request.user_id,
        )
        raise

    # 2. Resolve provider — record failure and re-raise if unknown.
    try:
        provider = router.get_provider(request.model)
    except UnsupportedModelError as exc:
        _t = _elapsed_ms(t_perf_start)
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider="unknown",
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail=str(exc),
            language=detected_lang,
            user_id=request.user_id,
        )
        raise

    provider_name = getattr(provider, "PROVIDER_NAME", "unknown")

    # 2b. Predictive token budget guardian — estimate the request's token
    #     footprint (measured prompt tokens + requested completion tokens)
    #     and reserve it atomically against the request/task/agent/global
    #     hard limits BEFORE provider execution.  Fail-closed: a request
    #     predicted to exceed any limit is rejected as BudgetError.
    #     Reservations are scoped to the request's agent_id / task_id
    #     (Milestone 11 Phase 3); missing or blank identities fall back
    #     to the shared "default" scope so older callers are unaffected.
    task_scope  = _scope_id(request.task_id)
    agent_scope = _scope_id(request.agent_id)
    msg_fingerprint = _messages_fingerprint(request.messages)
    prompt_estimate = estimate_messages_tokens(request.messages)
    prediction = bg.predict(
        prompt_tokens=prompt_estimate,
        completion_tokens=request.max_tokens,
        task_id=task_scope,
        agent_id=agent_scope,
    )
    # Enforce active Runtime Protection policies (only when using the shared singleton
    # guardian/breaker so isolated unit tests remain unaffected unless explicitly testing).
    if budget_guardian is None and circuit_breaker is None:
        try:
            runtime_monitor.check_pre_execution(
                request_id=request.request_id,
                model=request.model,
                provider=provider_name,
                predicted_tokens=prediction.predicted_tokens,
                agent_id=agent_scope,
                task_id=task_scope,
            )
        except RuntimeProtectionError as exc:
            _t = _elapsed_ms(t_perf_start)
            tracker.record_failure(
                request_id=request.request_id,
                model=request.model,
                provider=provider_name,
                started_at=started_at,
                duration_ms=_t,
                status=RequestStatus.BUDGET_EXCEEDED if exc.policy == "request_token_limit" else RequestStatus.PROVIDER_ERROR,
                error_detail=f"Protection blocked: {exc.policy}",
                language=detected_lang,
                user_id=request.user_id,
            )
            blocked_intervention = InterventionResult(
                intervention_type=(
                    InterventionType.ENFORCE_BACKOFF
                    if exc.policy == "request_rate_limit"
                    else InterventionType.BLOCK_EXECUTION
                ),
                decision=(
                    Decision.THROTTLE
                    if exc.policy == "request_rate_limit"
                    else Decision.TRIP
                ),
                allowed=False,
                message=str(exc),
                circuit_state=cb.state,
            )
            raise InterventionBlockedError(str(exc), intervention=blocked_intervention) from exc

    try:
        bg.reserve(
            request_id=request.request_id,
            tokens=prediction.predicted_tokens,
            task_id=task_scope,
            agent_id=agent_scope,
        )
    except BudgetExceededError as exc:
        _t = _elapsed_ms(t_perf_start)
        logger.warning(
            "request_id=%s budget_blocked predicted_tokens=%d scope=%s",
            request.request_id,
            prediction.predicted_tokens,
            exc.scope,
        )
        if budget_guardian is None and circuit_breaker is None:
            snap = bg.snapshot()
            runtime_monitor.record_budget_history(
                event_type="budget_blocked",
                scope=exc.scope,
                consumed_tokens=snap.consumed_tokens,
                limit_tokens=exc.limit,
                utilization_pct=snap.utilization_pct,
                detail=f"Request {request.request_id} blocked in '{exc.scope}' scope.",
            )
            runtime_monitor.record_protection_event(
                request_id=request.request_id,
                policy=f"budget_limit:{exc.scope}",
                action="blocked",
                severity="high",
                model=request.model,
                provider=provider_name,
                agent_id=agent_scope,
                task_id=task_scope,
                reason=str(exc),
            )
            runtime_monitor.emit_alert(
                dedup_key=f"budget:blocked:{exc.scope}",
                category="budget",
                severity="high",
                title=f"Token Budget Blocked ({exc.scope})",
                description=str(exc),
                source="budget_guardian",
            )
        tracker.record_failure(
            request_id=request.request_id,
            model=request.model,
            provider=provider_name,
            started_at=started_at,
            duration_ms=_t,
            status=RequestStatus.BUDGET_EXCEEDED,
            error_detail=f"Token budget exceeded in scope '{exc.scope}'.",
            language=detected_lang,
            user_id=request.user_id,
        )
        raise BudgetError(
            f"Predicted token consumption {prediction.predicted_tokens} "
            f"exceeds the {exc.scope} token budget limit of {exc.limit}."
        ) from exc

    # 2c. Merge the guardian's remaining-budget fraction into the decision
    #     signals so the existing decision-engine thresholds produce the
    #     graduated response at 75 % / 90 % / 100 % utilisation
    #     (NUDGE / THROTTLE / TRIP).  Caller-supplied signal values are
    #     never widened — only tightened (min).
    guardian_remaining = bg.global_remaining_fraction()
    if sigs.budget_remaining_pct is None:
        effective_budget = guardian_remaining
    else:
        effective_budget = min(sigs.budget_remaining_pct, guardian_remaining)
    effective_sigs = DecisionInput(
        loop_result=sigs.loop_result,
        budget_remaining_pct=effective_budget,
        cost_spike_factor=sigs.cost_spike_factor,
        request_rate_pct=sigs.request_rate_pct,
    )

    # 2d. Context optimization — applied when the decision engine signals
    #     OPTIMIZE.  We evaluate decisions early here so the optimizer can
    #     run before the actual provider call.  The intervention layer
    #     (step 3) still runs and may decide to block; that is correct.
    messages_to_send = list(request.messages)
    optimization_result: OptimizationResult | None = None

    # Pre-evaluate the decision so we know whether to optimize now.
    # (intervene() will re-evaluate internally — that is intentional and
    #  harmless since decide() is pure and cheap.)
    _pre_decision = decide(effective_sigs)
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
            signals=effective_sigs,
            circuit_breaker=cb,
            config=cfg,
            call=_provider_call,
        )
    except Exception as exc:
        # The provider callable raised — release the budget reservation
        # without consuming tokens (failed requests are not double counted)
        # and wrap + record the failure as before.
        bg.abort(request_id=request.request_id)
        _t = _elapsed_ms(t_perf_start)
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
            language=detected_lang,
            user_id=request.user_id,
        )
        if budget_guardian is None and circuit_breaker is None:
            runtime_monitor.observe_request_for_loop(
                request_id=request.request_id,
                model=request.model,
                provider=provider_name,
                agent_id=agent_scope,
                task_id=task_scope,
                messages_count=len(request.messages),
                message_fingerprint=msg_fingerprint,
                outcome=_LoopOutcome.FAILURE,
            )
        if isinstance(exc, ProviderAdapterError):
            raise ProviderError(str(exc), status_code=exc.status_code) from exc
        raise ProviderError(
            f"Provider '{provider_name}' raised an unexpected error."
        ) from exc

    # 3a. Intervention blocked the request — release the reservation
    #     without consuming tokens, record failure and raise.
    if not intervention_result.allowed:
        bg.abort(request_id=request.request_id)
        _t = _elapsed_ms(t_perf_start)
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
            language=detected_lang,
            user_id=request.user_id,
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
        language=detected_lang,
    )

    # 4b. Budget reconciliation — replace the predicted hold with the ACTUAL
    #     measured usage exactly once per request_id.
    bg.commit_usage(
        request_id=request.request_id,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
    )

    # 5. Record successful usage (replaces budget.record_usage stub).
    _t = _elapsed_ms(t_perf_start)
    _provider_mod = router.get_provider(request.model)
    _tokens_est: Optional[bool] = None
    if getattr(_provider_mod, "IS_MOCK", False) or response.provider_name == "mock-provider":
        _tokens_est = True
    elif hasattr(_provider_mod, "last_usage_was_estimated"):
        _tokens_est = bool(getattr(_provider_mod, "last_usage_was_estimated"))
    tracker.record_success(
        request_id=request.request_id,
        model=response.model_name,
        provider=response.provider_name,
        started_at=started_at,
        duration_ms=_t,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        language=detected_lang,
        user_id=request.user_id,
        tokens_are_estimated=_tokens_est,
    )

    # 6. Feed live RuntimeMonitor (only for default gateway calls so isolated
    #    unit tests with custom guardian/breaker remain completely deterministic).
    if budget_guardian is None and circuit_breaker is None:
        snap = bg.snapshot()
        runtime_monitor.observe_completed_usage(
            request_id=request.request_id,
            model=response.model_name,
            provider=response.provider_name,
            total_tokens=usage.total_tokens,
            agent_id=agent_scope,
            task_id=task_scope,
            budget_utilization_pct=snap.utilization_pct,
            budget_limit=snap.configured_budget,
            budget_consumed=snap.consumed_tokens,
        )
        runtime_monitor.observe_request_for_loop(
            request_id=request.request_id,
            model=response.model_name,
            provider=response.provider_name,
            agent_id=agent_scope,
            task_id=task_scope,
            messages_count=len(request.messages),
            message_fingerprint=msg_fingerprint,
            outcome=_LoopOutcome.SUCCESS,
        )
        if optimization_result is not None and optimization_result.status == OptimizationStatus.OPTIMIZED:
            from app.engines.cost import calculate as _calculate_cost

            cost_saved = _calculate_cost(
                prompt_tokens=optimization_result.tokens_saved,
                completion_tokens=0,
                model=response.model_name,
                provider=response.provider_name,
                tokens_are_estimated=bool(_tokens_est),
                registry=runtime_monitor.get_effective_pricing_registry(),
            ).total_cost
            runtime_monitor.record_optimization_run(
                request_id=request.request_id,
                model=response.model_name,
                provider=response.provider_name,
                original_tokens=optimization_result.original_token_count,
                optimized_tokens=optimization_result.optimized_token_count,
                tokens_saved=optimization_result.tokens_saved,
                original_latency_ms=_t,
                optimized_latency_ms=_t,
                estimated_cost_saved_usd=str(cost_saved if cost_saved > Decimal("0") else Decimal("0")),
                status=optimization_result.status.value,
                rationale=list(optimization_result.rationale),
            )

    return response


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------

def _elapsed_ms(perf_start: float) -> float:
    """Return monotonic elapsed milliseconds since *perf_start*."""
    return (time.perf_counter() - perf_start) * 1000


def _messages_fingerprint(messages: list) -> str:
    """One-way structural SHA-256 fingerprint (never stores prompt text)."""
    hasher = hashlib.sha256()
    for m in messages:
        role_val = getattr(m.role, "value", str(m.role))
        content = getattr(m, "content", "")
        normalized = " ".join(content.lower().split())
        hasher.update(role_val.encode("utf-8"))
        hasher.update(b":")
        hasher.update(normalized.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()[:16]


def _scope_id(value: Optional[str]) -> str:
    """
    Normalise a caller-supplied identity scope for budget accounting.

    Returns the stripped value, or "default" when the value is missing,
    empty or whitespace-only — the safe fallback that keeps requests
    without agent/task identity (all pre-M11 callers) fully compatible.
    """
    if value is None:
        return "default"
    stripped = value.strip()
    return stripped if stripped else "default"
