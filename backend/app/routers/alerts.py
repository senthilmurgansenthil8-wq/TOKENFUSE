"""
GET /api/v1/alerts* — Persistent System Alerts API with deduplication.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.engines.runtime_monitor import runtime_monitor

router = APIRouter()


class AlertUpdateIn(BaseModel):
    model_config = {"extra": "forbid"}

    read: Optional[bool] = None
    acknowledged: Optional[bool] = None


class SystemAlertOut(BaseModel):
    model_config = {"extra": "forbid"}

    alert_id: str
    dedup_key: str
    category: str
    severity: str
    title: str
    description: str
    source: str
    read: bool
    acknowledged: bool
    occurrence_count: int
    created_at: str
    updated_at: str


class AlertsListResponse(BaseModel):
    model_config = {"extra": "forbid"}

    totals: Dict[str, int]
    alerts: List[SystemAlertOut]


@router.get(
    "/alerts",
    response_model=AlertsListResponse,
    summary="List persisted system alerts with severity/category/unread filtering.",
    tags=["Alerts"],
)
def list_alerts(
    severity: Optional[Literal["critical", "high", "medium", "low"]] = Query(default=None),
    category: Optional[Literal["token", "budget", "loop", "protection"]] = Query(default=None),
    unread_only: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
) -> AlertsListResponse:
    all_alerts = runtime_monitor.list_alerts(limit=limit)
    filtered = all_alerts
    if severity:
        filtered = [a for a in filtered if a["severity"] == severity]
    if category:
        filtered = [a for a in filtered if a["category"] == category]
    if unread_only:
        filtered = [a for a in filtered if not a["read"]]

    return AlertsListResponse(
        totals={
            "total": len(all_alerts),
            "unread": sum(1 for a in all_alerts if not a["read"]),
            "critical": sum(1 for a in all_alerts if a["severity"] == "critical"),
            "high": sum(1 for a in all_alerts if a["severity"] == "high"),
            "medium": sum(1 for a in all_alerts if a["severity"] == "medium"),
            "low": sum(1 for a in all_alerts if a["severity"] == "low"),
        },
        alerts=[SystemAlertOut(**a) for a in filtered],
    )


@router.post(
    "/alerts/mark-all-read",
    summary="Mark all unread system alerts as read.",
    tags=["Alerts"],
)
def mark_all_read() -> Dict[str, Any]:
    count = runtime_monitor.mark_all_alerts_read()
    return {"status": "ok", "updated_count": count}


@router.post(
    "/alerts/{alert_id}",
    summary="Update read / acknowledged flags for a system alert.",
    tags=["Alerts"],
)
def update_alert(alert_id: str, body: AlertUpdateIn) -> Dict[str, Any]:
    ok = runtime_monitor.update_alert(
        alert_id, read=body.read, acknowledged=body.acknowledged
    )
    if not ok:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found.")
    return {"status": "updated", "alert_id": alert_id}
