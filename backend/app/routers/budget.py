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

from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.engines.budget_guardian import BudgetConfig, BudgetSnapshot, TokenBudgetGuardian
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import _default_budget_guardian, tracker as _tracker
from app.logging_config import get_logger
from app.models import BudgetOverviewResponse, BudgetScopeStatus

router = APIRouter()
logger = get_logger(__name__)


class BudgetConfigIn(BaseModel):
    model_config = {"extra": "forbid"}

    request_token_limit: int = Field(..., ge=1, le=100_000_000)
    task_token_limit: int = Field(..., ge=1, le=100_000_000)
    agent_token_limit: int = Field(..., ge=1, le=100_000_000)
    global_token_limit: int = Field(..., ge=1, le=1_000_000_000)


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


# ---------------------------------------------------------------------------
# POST /api/v1/budget/config & GET /api/v1/budget/history
# ---------------------------------------------------------------------------

@router.post(
    "/budget/config",
    summary="Update and persist token budget limits (never resets consumption).",
    tags=["Budget"],
)
def update_budget_config(body: BudgetConfigIn) -> Dict[str, Any]:
    try:
        new_cfg = BudgetConfig(
            request_token_limit=body.request_token_limit,
            task_token_limit=body.task_token_limit,
            agent_token_limit=body.agent_token_limit,
            global_token_limit=body.global_token_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    g = _guardian()
    g.configure(new_cfg)
    now = datetime.now(tz=timezone.utc).isoformat()
    ledger = _tracker.store._ledger
    if ledger is not None:
        ledger.save_budget_config(
            request_token_limit=new_cfg.request_token_limit,
            task_token_limit=new_cfg.task_token_limit,
            agent_token_limit=new_cfg.agent_token_limit,
            global_token_limit=new_cfg.global_token_limit,
            updated_at=now,
        )

    snap = g.snapshot()
    runtime_monitor.record_budget_history(
        event_type="config_updated",
        scope="global",
        consumed_tokens=snap.consumed_tokens,
        limit_tokens=new_cfg.global_token_limit,
        utilization_pct=snap.utilization_pct,
        detail=(
            f"Updated limits: global={new_cfg.global_token_limit:,}, "
            f"agent={new_cfg.agent_token_limit:,}, task={new_cfg.task_token_limit:,}, "
            f"request={new_cfg.request_token_limit:,}."
        ),
    )
    return {
        "status": "updated",
        "config": {
            "request_token_limit": new_cfg.request_token_limit,
            "task_token_limit": new_cfg.task_token_limit,
            "agent_token_limit": new_cfg.agent_token_limit,
            "global_token_limit": new_cfg.global_token_limit,
            "updated_at": now,
        },
        "global_budget": _snapshot_to_status(snap).model_dump(),
    }


@router.get(
    "/budget/history",
    summary="List persisted budget configuration changes and threshold/block events.",
    tags=["Budget"],
)
def get_budget_history(limit: int = Query(default=100, ge=1, le=200)) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = runtime_monitor.list_budget_history(limit=limit)
    return {"total": len(entries), "events": entries}
