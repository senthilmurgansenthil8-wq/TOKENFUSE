"""
GET /health – liveness probe endpoint.

Returns a simple JSON payload so load balancers, container orchestrators,
and developers can verify the application is running.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.config import settings
from app.models import HealthResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness check.",
    response_description="Service status, version, and environment.",
)
async def health() -> HealthResponse:
    """Return service status. No authentication required."""
    return HealthResponse(
        status="ok",
        version=settings.app_version,
        environment=settings.environment,
    )
