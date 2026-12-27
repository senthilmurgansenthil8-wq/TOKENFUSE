"""
TOKENFUSE FastAPI application entry point.

Startup sequence
----------------
1. Configure structured logging.
2. Create the FastAPI app with OpenAPI metadata.
3. Register routers:
   - GET  /health          (no version prefix – used by infra probes)
   - POST /api/v1/chat     (versioned API)
4. Add a catch-all exception handler that never leaks stack traces to clients.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import settings
from app.logging_config import configure_logging, get_logger
from app.routers import budget, chat, health, analytics

# ---------------------------------------------------------------------------
# Logging must be configured before any logger is used.
# ---------------------------------------------------------------------------
configure_logging()
logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Lifespan (replaces deprecated @app.on_event)
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:  # noqa: ARG001
    # --- startup ---
    logger.info(
        "app=%s version=%s environment=%s",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )

    # Attach the persistent ledger to the shared UsageStore so every
    # request tracked in memory is also written to SQLite.
    from app.gateway.persistence import LedgerDB, LedgerError
    from app.gateway import tracker as _tracker
    ledger: LedgerDB | None = None
    try:
        ledger = LedgerDB(settings.db_path)
        _tracker.store._ledger = ledger
        logger.info("ledger attached db_path=%s", settings.db_path)
    except LedgerError:
        logger.error(
            "ledger_init_failed: gateway will run without persistence"
        )

    yield

    # --- shutdown ---
    if ledger is not None:
        ledger.close()
        logger.info("ledger closed")


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "TOKENFUSE is an AI gateway that routes chat requests to cost-efficient "
        "language models and returns estimated token-usage metadata with every response."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Exception handler – never return raw stack traces to callers.
# ---------------------------------------------------------------------------


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal error occurred. Check server logs."},
    )


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(health.router, tags=["Health"])
app.include_router(chat.router, prefix="/api/v1", tags=["Chat"])
app.include_router(analytics.router, prefix="/api/v1", tags=["Analytics"])
app.include_router(budget.router, prefix="/api/v1", tags=["Budget"])
