"""
GET /api/v1/budget — read-only token budget analytics.

Exposes the measurable state of the Predictive Token Budget Guardian
(Milestone 10): configured budgets, consumed / reserved / remaining
tokens, utilisation percentage, warning level and blocked request counts
at global, task and agent scope.

The endpoint reads the module-level guardian singleton attached to the
gateway (`app.gateway._default_budget_guardian`) — the exact instance
that enforces reservations inside dispatch() — so reported figures are
always the same accounting the enforcement path uses.

Security
--------
* Read-only; no endpoints mutate budget state.
* Only accounting integers and threshold labels are returned — never
  prompt content, credentials or raw exception text.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.engines.budget_guardian import BudgetSnapshot, TokenBudgetGuardian
from app.gateway import _default_budget_guardian
from app.logging_config import get_logger
from app.models import BudgetOverviewResponse, BudgetScopeStatus

router = APIRouter()
logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _snapshot_to_status(s: BudgetSnapshot) -> BudgetScopeStatus:
    return BudgetScopeStatus(
        scope=s.scope,
        scope_kind=s.scope_kind,
        configured_budget_tokens=s.configured_budget,
        consumed_tokens=s.consumed_tokens,
        reserved_tokens=s.reserved_tokens,
        remaining_tokens=s.remaining_tokens,
        utilization_pct=s.utilization_pct,
        warning_level=s.warning_level.value,
        blocked_request_count=s.blocked_request_count,
        recommendation=s.recommendation or None,
    )


def _guardian() -> TokenBudgetGuardian:
    return _default_budget_guardian


# ---------------------------------------------------------------------------
# GET /api/v1/budget
# ---------------------------------------------------------------------------

@router.get(
    "/budget",
    response_model=BudgetOverviewResponse,
    summary="Token budget guardian state across global, task and agent scopes.",
    tags=["Budget"],
)
def budget_overview() -> BudgetOverviewResponse:
    """
    Return the current token-budget accounting snapshot.

    Figures reflect live reservation and consumption state; utilization
    percentages are computed over configured hard limits.
    """
    overview = _guardian().overview()
    return BudgetOverviewResponse(
        global_budget=_snapshot_to_status(overview.global_budget),
        tasks=[_snapshot_to_status(s) for s in overview.tasks.values()],
        agents=[_snapshot_to_status(s) for s in overview.agents.values()],
        request_token_limit=overview.request_token_limit,
    )
