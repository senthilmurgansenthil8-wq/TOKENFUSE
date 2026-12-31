"""
GET /api/v1/protection* — Runtime Protection status, policy config, and event log.

Policies configured here are genuinely enforced in gateway dispatch():
  - request_rate_limit
  - request_token_limit
  - budget_limit (via TokenBudgetGuardian)
  - abnormal_usage_spike detection
  - circuit_breaker
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.engines.circuit_breaker import CircuitState
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import _default_budget_guardian, _default_circuit_breaker, reset_circuit_breaker
from app.security.auth import AuthenticatedUser, require_admin, require_authenticated_user

router = APIRouter()


class ProtectionConfigIn(BaseModel):
    model_config = {"extra": "forbid"}

    enabled: bool
    max_requests_per_minute: int = Field(..., ge=1, le=10000)
    max_tokens_per_request: int = Field(..., ge=1, le=4096)
    abnormal_spike_multiplier: float = Field(..., ge=1.5, le=100.0)


class PolicyItemOut(BaseModel):
    model_config = {"extra": "forbid"}

    id: str
    name: str
    enabled: bool
    threshold: str
    action: str
    description: str


class ProtectionEventOut(BaseModel):
    model_config = {"extra": "forbid"}

    event_id: str
    request_id: str
    policy: str
    action: str
    severity: str
    model: str
    provider: str
    agent_id: str
    task_id: str
    reason: str
    created_at: str


class ProtectionOverviewResponse(BaseModel):
    model_config = {"extra": "forbid"}

    status: str  # active | inactive | warning
    verified: bool
    circuit_breaker_state: str
    circuit_breaker_failures: int
    current_requests_per_minute: int
    config: Dict[str, Any]
    policies: List[PolicyItemOut]
    totals: Dict[str, int]
    events: List[ProtectionEventOut]


@router.get(
    "/protection",
    response_model=ProtectionOverviewResponse,
    summary="Runtime protection status, active policies, and enforcement events.",
    tags=["Protection"],
)
def get_protection(
    limit: int = Query(default=100, ge=1, le=200),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> ProtectionOverviewResponse:
    cfg = runtime_monitor.protection_config
    cb_state = _default_circuit_breaker.state
    bg_snap = _default_budget_guardian.snapshot()
    events = runtime_monitor.list_protection_events(limit=limit)
    if user is not None and not user.is_admin:
        events = [e for e in events if e.get("agent_id") == f"user:{user.user_id}"]
    rpm = runtime_monitor.current_requests_per_minute()

    if not cfg.enabled:
        overall = "inactive"
    elif cb_state != CircuitState.CLOSED or bg_snap.warning_level.value in ("warning", "strong_warning", "exhausted"):
        overall = "warning"
    else:
        overall = "active"

    policies = [
        PolicyItemOut(
            id="request_rate_limit",
            name="Request Rate Limiter",
            enabled=cfg.enabled,
            threshold=f"{cfg.max_requests_per_minute} req/min",
            action="blocked",
            description="Blocks requests exceeding the configured per-minute sliding window ceiling.",
        ),
        PolicyItemOut(
            id="request_token_limit",
            name="Per-Request Token Cap",
            enabled=cfg.enabled,
            threshold=f"{cfg.max_tokens_per_request:,} tokens/req",
            action="blocked",
            description="Rejects requests whose predicted prompt + max_tokens footprint exceeds the cap.",
        ),
        PolicyItemOut(
            id="budget_guardian",
            name="Token Budget Guardian",
            enabled=True,
            threshold=f"{bg_snap.configured_budget:,} tokens global",
            action="blocked",
            description="Fail-closed reservation enforcement at request, task, agent, and global scopes.",
        ),
        PolicyItemOut(
            id="abnormal_usage_spike",
            name="Abnormal Usage Spike Guard",
            enabled=cfg.enabled,
            threshold=f"{cfg.abnormal_spike_multiplier:.1f}x rolling avg",
            action="warned",
            description="Detects abnormal token bursts relative to recent completed requests and emits alerts.",
        ),
        PolicyItemOut(
            id="circuit_breaker",
            name="Provider Circuit Breaker",
            enabled=True,
            threshold=f"{_default_circuit_breaker._failure_threshold} consecutive failures",
            action="blocked",
            description="Opens the circuit to halt cascading provider failures during outages.",
        ),
    ]

    blocked_count = sum(1 for e in events if e["action"] == "blocked")
    warned_count = sum(1 for e in events if e["action"] == "warned")

    return ProtectionOverviewResponse(
        status=overall,
        verified=True,
        circuit_breaker_state=cb_state.value,
        circuit_breaker_failures=_default_circuit_breaker.failure_count,
        current_requests_per_minute=rpm,
        config=cfg.as_dict(),
        policies=policies,
        totals={
            "total_events": len(events),
            "blocked_events": blocked_count,
            "warned_events": warned_count,
            "active_policies": sum(1 for p in policies if p.enabled),
            "total_policies": len(policies),
        },
        events=[ProtectionEventOut(**e) for e in events],
    )


@router.post(
    "/protection/config",
    summary="Update and persist runtime protection policies (immediately enforced).",
    tags=["Protection"],
)
def update_protection_config(
    body: ProtectionConfigIn,
    _admin: Optional[AuthenticatedUser] = Depends(require_admin),
) -> Dict[str, Any]:
    cfg = runtime_monitor.update_protection_config(
        enabled=body.enabled,
        max_requests_per_minute=body.max_requests_per_minute,
        max_tokens_per_request=body.max_tokens_per_request,
        abnormal_spike_multiplier=body.abnormal_spike_multiplier,
    )
    return {"status": "updated", "config": cfg.as_dict()}


@router.post(
    "/protection/reset-breaker",
    summary="Manually reset the runtime provider circuit breaker to CLOSED.",
    tags=["Protection"],
)
def reset_breaker(
    _admin: Optional[AuthenticatedUser] = Depends(require_admin),
) -> Dict[str, Any]:
    reset_circuit_breaker()
    return {"status": "reset", "circuit_breaker_state": _default_circuit_breaker.state.value}
