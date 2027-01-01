"""
GET /health – liveness probe endpoint.

Returns a simple JSON payload so load balancers, container orchestrators,
and developers can verify the application is running.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.config import settings
from app.gateway import tracker
from app.models import HealthResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness check.",
    response_description="Service status, version, and environment.",
)
async def health(response: Response) -> HealthResponse:
    """Return service and database readiness without exposing database details."""
    is_production = (settings.environment or "").strip().lower() == "production"
    ledger = tracker.store._ledger
    database_ready = ledger is not None and ledger.ping()
    if is_production and not database_ready:
        response.status_code = 503
    return HealthResponse(
        status="unavailable" if is_production and not database_ready else "ok",
        version=settings.app_version,
        environment=settings.environment,
        database=(
            "connected" if database_ready else "unavailable" if is_production else "not_required"
        ),
    )
