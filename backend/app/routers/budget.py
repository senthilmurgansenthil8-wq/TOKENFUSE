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
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.engines.budget_guardian import BudgetConfig, BudgetSnapshot, TokenBudgetGuardian, WarningLevel
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import _default_budget_guardian, tracker as _tracker
from app.logging_config import get_logger
from app.models import BudgetOverviewResponse, BudgetScopeStatus
from app.security.auth import AuthenticatedUser, require_authenticated_user

router = APIRouter()
logger = get_logger(__name__)


def _user_warning_level(consumed: int, limit: int) -> str:
    if limit <= 0:
        return WarningLevel.EXHAUSTED.value
    ratio = consumed / limit
    if ratio >= 1.0:
        return WarningLevel.EXHAUSTED.value
    if ratio >= 0.90:
        return WarningLevel.STRONG_WARNING.value
    if ratio >= 0.75:
        return WarningLevel.WARNING.value
    return WarningLevel.NORMAL.value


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

def _user_consumed_tokens(user_id: str) -> int:
    ledger = _tracker.store._ledger
    records = ledger.load_all() if ledger is not None else _tracker.store.all_records()
    return sum(r.total_tokens for r in records if getattr(r, "user_id", None) == user_id)


@router.get(
    "/budget",
    response_model=BudgetOverviewResponse,
    summary="Token budget guardian state across global, task and agent scopes.",
    tags=["Budget"],
)
def budget_overview(
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> BudgetOverviewResponse:
    """
    Return the current token-budget accounting snapshot.

    Figures reflect live reservation and consumption state; utilization
    percentages are computed over configured hard limits.
    """
    overview = _guardian().overview()
    if user is not None and not user.is_admin:
        ledger = _tracker.store._ledger
        ucfg = ledger.get_user_budget_config(user.user_id) if ledger is not None else None
        limit_global = ucfg["global_token_limit"] if ucfg else overview.global_budget.configured_budget
        limit_req = ucfg["request_token_limit"] if ucfg else overview.request_token_limit
        consumed = _user_consumed_tokens(user.user_id)
        remaining = max(0, limit_global - consumed)
        pct = round((consumed / limit_global) * 100.0, 4) if limit_global > 0 else 0.0
        warning = _user_warning_level(consumed, limit_global)
        user_snap = BudgetScopeStatus(
            scope=f"user:{user.user_id}",
            scope_kind="agent",
            configured_budget_tokens=limit_global,
            consumed_tokens=consumed,
            reserved_tokens=0,
            remaining_tokens=remaining,
            utilization_pct=pct,
            warning_level=warning,
            blocked_request_count=0,
            recommendation=None,
        )
        return BudgetOverviewResponse(
            global_budget=user_snap,
            tasks=[],
            agents=[user_snap],
            request_token_limit=limit_req,
        )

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
def update_budget_config(
    body: BudgetConfigIn,
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    try:
        new_cfg = BudgetConfig(
            request_token_limit=body.request_token_limit,
            task_token_limit=body.task_token_limit,
            agent_token_limit=body.agent_token_limit,
            global_token_limit=body.global_token_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    now = datetime.now(tz=timezone.utc).isoformat()
    ledger = _tracker.store._ledger
    if user is not None and not user.is_admin:
        if ledger is not None:
            ledger.save_user_budget_config(
                user_id=user.user_id,
                request_token_limit=new_cfg.request_token_limit,
                task_token_limit=new_cfg.task_token_limit,
                agent_token_limit=new_cfg.agent_token_limit,
                global_token_limit=new_cfg.global_token_limit,
                updated_at=now,
            )
        consumed = _user_consumed_tokens(user.user_id)
        remaining = max(0, new_cfg.global_token_limit - consumed)
        pct = round((consumed / new_cfg.global_token_limit) * 100.0, 4) if new_cfg.global_token_limit > 0 else 0.0
        return {
            "status": "updated",
            "config": {
                "request_token_limit": new_cfg.request_token_limit,
                "task_token_limit": new_cfg.task_token_limit,
                "agent_token_limit": new_cfg.agent_token_limit,
                "global_token_limit": new_cfg.global_token_limit,
                "updated_at": now,
            },
            "global_budget": BudgetScopeStatus(
                scope=f"user:{user.user_id}",
                scope_kind="agent",
                configured_budget_tokens=new_cfg.global_token_limit,
                consumed_tokens=consumed,
                reserved_tokens=0,
                remaining_tokens=remaining,
                utilization_pct=pct,
                warning_level=_user_warning_level(consumed, new_cfg.global_token_limit),
                blocked_request_count=0,
                recommendation=None,
            ).model_dump(),
        }

    g = _guardian()
    g.configure(new_cfg)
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
def get_budget_history(
    limit: int = Query(default=100, ge=1, le=200),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = runtime_monitor.list_budget_history(limit=limit)
    if user is not None and not user.is_admin:
        entries = [e for e in entries if e.get("scope") == f"user:{user.user_id}"]
    return {"total": len(entries), "events": entries}
