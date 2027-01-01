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
from typing import AsyncGenerator, List

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.logging_config import configure_logging, get_logger
from app.routers import agent, alerts, analytics, auth, budget, chat, comparison, health, languages, loops, models, protection
from app.security.auth import validate_auth_startup_config
from app.security.middleware import PublicApiProtectionMiddleware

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
    validate_auth_startup_config()

    # Attach the persistent ledger to the shared UsageStore and RuntimeMonitor
    # so usage, configs, loops, protection events, alerts, and optimization
    # runs persist across restarts.
    from app.engines.runtime_monitor import runtime_monitor
    from app.gateway.persistence import LedgerError, create_ledger
    from app.gateway import _default_budget_guardian, tracker as _tracker
    is_prod = (settings.environment or "development").strip().lower() == "production"
    pg_url = settings.database_url.get_secret_value().strip()
    if is_prod and not pg_url:
        logger.error("production_database_url_missing")
        raise RuntimeError(
            "Production environment requires DATABASE_URL to be configured for PostgreSQL persistence."
        )

    ledger = None
    try:
        ledger = create_ledger(settings.db_path, pg_url)
        _tracker.store._ledger = ledger
        runtime_monitor.attach_ledger(ledger, budget_guardian=_default_budget_guardian)
        logger.info("ledger attached backend=%s", "postgresql" if pg_url else "sqlite")
    except LedgerError as exc:
        if is_prod:
            logger.error("production_ledger_init_failed")
            raise RuntimeError(
                "Production environment failed to initialize PostgreSQL persistence."
            ) from exc
        logger.error(
            "ledger_init_failed: gateway will run without persistence"
        )

    yield

    # --- shutdown ---
    runtime_monitor.detach_ledger()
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
        "TOKENFUSE is a multi-language AI runtime gateway and FinOps platform. "
        "It detects, meters, and groups token usage across 13 programming languages "
        "(Python, JavaScript, TypeScript, Java, C, C++, C#, Go, Rust, PHP, Ruby, "
        "Kotlin, Swift) while enforcing budgets, loop detection, and runtime protection."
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
# CORS configuration
# ---------------------------------------------------------------------------

def _parse_cors_origins(raw: str | None) -> List[str]:
    """
    Parse the CORS_ORIGINS setting into an explicit allow-list.

    Security rules
    --------------
    * Entries are split on commas and stripped.
    * Empty entries are dropped.
    * The wildcard "*" is NEVER honoured — it is dropped with a warning so
      a misconfigured environment can never widen access to every origin.
    * Duplicates are removed while preserving order.
    * An empty/blank value yields an empty list (deny-all cross-origin),
      never a wildcard fallback.
    """
    if not raw:
        return []
    origins: List[str] = []
    for entry in raw.split(","):
        origin = entry.strip()
        if not origin:
            continue
        if origin == "*":
            logger.warning("cors_wildcard_origin_ignored")
            continue
        if origin not in origins:
            origins.append(origin)
    return origins


_CORS_ALLOW_METHODS = ["GET", "POST", "OPTIONS"]
_CORS_ALLOW_HEADERS = ["Content-Type", "Authorization"]

# Explicit allow-list only — no allow_origins=["*"], no regex origins,
# and credentials stay disabled because no endpoint uses cookies or
# Authorization-based identity today.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_parse_cors_origins(settings.cors_origins),
    allow_methods=_CORS_ALLOW_METHODS,
    allow_headers=_CORS_ALLOW_HEADERS,
    allow_credentials=False,
)
app.add_middleware(PublicApiProtectionMiddleware)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(health.router, tags=["Health"])
app.include_router(auth.router, prefix="/api/v1", tags=["Auth"])
app.include_router(chat.router, prefix="/api/v1", tags=["Chat"])
app.include_router(models.router, prefix="/api/v1", tags=["Models"])
app.include_router(languages.router, prefix="/api/v1", tags=["Languages"])
app.include_router(analytics.router, prefix="/api/v1", tags=["Analytics"])
app.include_router(budget.router, prefix="/api/v1", tags=["Budget"])
app.include_router(loops.router, prefix="/api/v1", tags=["Loop Detection"])
app.include_router(protection.router, prefix="/api/v1", tags=["Protection"])
app.include_router(alerts.router, prefix="/api/v1", tags=["Alerts"])
app.include_router(comparison.router, prefix="/api/v1", tags=["Comparison"])
app.include_router(agent.router, prefix="/api/v1", tags=["Agent"])
