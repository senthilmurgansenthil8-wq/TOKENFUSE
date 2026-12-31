"""
GET /api/v1/loops* — Agent Loop Detection API.

Reuses the Milestone 6 LoopDetector engine and persists detected events
and configurable thresholds in SQLite. Never stores prompt text or secrets.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.engines.loop_detector import Outcome
from app.engines.runtime_monitor import runtime_monitor
from app.security.auth import AuthenticatedUser, assert_resource_owner, require_admin, require_authenticated_user

router = APIRouter()


class LoopConfigIn(BaseModel):
    model_config = {"extra": "forbid"}

    threshold: int = Field(..., ge=2, le=50)
    window_seconds: int = Field(..., ge=1, le=86400)
    failure_threshold: int = Field(..., ge=2, le=50)


class LoopStatusIn(BaseModel):
    model_config = {"extra": "forbid"}

    status: Literal["active", "investigating", "resolved"]


class LoopAnalyzeIn(BaseModel):
    model_config = {"extra": "forbid"}

    agent_id: str = Field(default="default", min_length=1, max_length=64)
    task_id: str = Field(default="default", min_length=1, max_length=64)
    action_id: str = Field(..., min_length=1, max_length=128)
    outcome: Literal["success", "failure", "partial"] = "success"
    model: str = Field(default="mock-v1", min_length=1, max_length=64)
    provider: str = Field(default="mock-provider", min_length=1, max_length=64)


class LoopEventOut(BaseModel):
    model_config = {"extra": "forbid"}

    event_id: str
    signature_hash: str
    action_id: str
    outcome: str
    model: str
    provider: str
    agent_id: str
    task_id: str
    repetition_count: int
    confidence: float
    severity: str
    status: str
    reason: str
    recommended_action: str
    evidence: Dict[str, Any]
    detected_at: str
    updated_at: str


class LoopFrequencyBucket(BaseModel):
    model_config = {"extra": "forbid"}

    label: str
    confirmed: int
    suspected: int


class LoopsOverviewResponse(BaseModel):
    model_config = {"extra": "forbid"}

    status: str
    config: Dict[str, Any]
    totals: Dict[str, int]
    frequency_series: List[LoopFrequencyBucket]
    events: List[LoopEventOut]


@router.get(
    "/loops",
    response_model=LoopsOverviewResponse,
    summary="List detected agent loops, repeated-request patterns, and config.",
    tags=["Loop Detection"],
)
def get_loops(
    severity: Optional[Literal["confirmed", "suspected"]] = Query(default=None),
    status: Optional[Literal["active", "investigating", "resolved"]] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> LoopsOverviewResponse:
    all_events = runtime_monitor.list_loop_events(limit=limit)
    if user is not None and not user.is_admin:
        all_events = [e for e in all_events if e.get("agent_id") == f"user:{user.user_id}"]
    filtered = all_events
    if severity:
        filtered = [e for e in filtered if e["severity"] == severity]
    if status:
        filtered = [e for e in filtered if e["status"] == status]

    confirmed = sum(1 for e in all_events if e["severity"] == "confirmed")
    suspected = sum(1 for e in all_events if e["severity"] == "suspected")
    active = sum(1 for e in all_events if e["status"] == "active")
    resolved = sum(1 for e in all_events if e["status"] == "resolved")

    day_confirmed: Counter[str] = Counter()
    day_suspected: Counter[str] = Counter()
    for e in all_events:
        day = e["detected_at"][:10]
        if e["severity"] == "confirmed":
            day_confirmed[day] += 1
        else:
            day_suspected[day] += 1

    days = sorted(set(day_confirmed.keys()) | set(day_suspected.keys()))
    series = [
        LoopFrequencyBucket(label=d, confirmed=day_confirmed[d], suspected=day_suspected[d])
        for d in days
    ]

    return LoopsOverviewResponse(
        status="active",
        config=runtime_monitor.loop_config.as_dict(),
        totals={
            "total_detected": len(all_events),
            "active_alerts": active,
            "confirmed_loops": confirmed,
            "suspected_patterns": suspected,
            "resolved_count": resolved,
        },
        frequency_series=series,
        events=[LoopEventOut(**e) for e in filtered],
    )


@router.post(
    "/loops/config",
    summary="Update configurable loop detection thresholds (persisted).",
    tags=["Loop Detection"],
)
def update_loop_config(
    body: LoopConfigIn,
    _admin: Optional[AuthenticatedUser] = Depends(require_admin),
) -> Dict[str, Any]:
    cfg = runtime_monitor.update_loop_config(
        threshold=body.threshold,
        window_seconds=body.window_seconds,
        failure_threshold=body.failure_threshold,
    )
    return {"status": "updated", "config": cfg.as_dict()}


@router.post(
    "/loops/{event_id}/status",
    summary="Update loop event triage status (active/investigating/resolved).",
    tags=["Loop Detection"],
)
def update_loop_event_status(
    event_id: str,
    body: LoopStatusIn,
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    if user is not None and not user.is_admin:
        events = runtime_monitor.list_loop_events(limit=500)
        match = next((e for e in events if e.get("event_id") == event_id), None)
        if match is not None:
            owner = match.get("agent_id", "")
            resource_uid = owner[5:] if owner.startswith("user:") else None
            assert_resource_owner(user=user, resource_user_id=resource_uid)
    updated = runtime_monitor.update_loop_status(event_id, body.status)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Loop event '{event_id}' not found.")
    return {"status": "updated", "event_id": event_id, "loop_status": body.status}


@router.post(
    "/loops/analyze",
    summary="Submit a structural agent action event for real-time loop detection.",
    tags=["Loop Detection"],
)
def analyze_action(
    body: LoopAnalyzeIn,
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    scoped_agent = f"user:{user.user_id}" if (user is not None and not user.is_admin) else body.agent_id
    event = runtime_monitor.observe_request_for_loop(
        request_id="analyze",
        model=body.model,
        provider=body.provider,
        agent_id=scoped_agent,
        task_id=body.task_id,
        messages_count=1,
        message_fingerprint=body.action_id,
        outcome=Outcome(body.outcome),
        action_id=body.action_id,
    )
    return {"flagged": event is not None, "event": event}
