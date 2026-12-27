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

What is deliberately out of scope (future milestones)
------------------------------------------------------
* Circuit breakers
* Provider fallback / retry
* Cost calculation
* Persistent ledger writes
* Loop detection
* Context optimisation
"""

from __future__ import annotations

from datetime import datetime, timezone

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


def dispatch(request: GatewayRequest) -> GatewayResponse:
    """
    Route a validated chat request through the gateway and return the
    provider's response.

    Parameters
    ----------
    request:
        A GatewayRequest assembled by the HTTP router from the validated
        ChatRequest and the pre-generated request_id.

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
    """
    started_at = datetime.now(tz=timezone.utc)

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

    # 3. Call provider — record failure and re-raise on unexpected error.
    try:
        message, usage = provider.generate(
            messages=request.messages,
            max_tokens=request.max_tokens,
        )
    except Exception as exc:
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
