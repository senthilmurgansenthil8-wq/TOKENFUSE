"""
GET /api/v1/usage*  — Read-only analytics endpoints.

All three endpoints are read-only.  They query the LedgerDB that was
attached to the shared UsageStore during application startup.  If the
ledger is unavailable (e.g. startup failed) every endpoint returns an
empty result rather than 500.

Endpoints
---------
GET /api/v1/usage
    Paginated list of usage records with optional filtering.

GET /api/v1/usage/summary
    Aggregate totals: request counts, token counts, simulated cost.

GET /api/v1/usage/providers
    Per-provider/model breakdown of request and token counts.

Security
--------
* No prompt content is ever read from or returned by these endpoints.
* error_detail is passed through as-is from the ledger; persistence.py
  ensures only safe, non-secret error categories are written there.
* Pagination limits are enforced server-side so callers cannot request
  unbounded result sets.
"""

from __future__ import annotations

from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.gateway import tracker as _tracker
from app.gateway.persistence import LedgerDB, LedgerError
from app.gateway.tracker import RequestStatus, UsageRecord
from app.engines.cost import PRICING_REGISTRY, calculate
from app.logging_config import get_logger
from app.models import (
    CostSummary,
    ProviderModelStats,
    UsageByProviderResponse,
    UsageListResponse,
    UsageRecordOut,
    UsageSummaryResponse,
)

router = APIRouter()
logger = get_logger(__name__)

_MAX_PAGE_SIZE = 200
_DEFAULT_PAGE_SIZE = 50


# ---------------------------------------------------------------------------
# Dependency — supply the live LedgerDB (or None if unavailable)
# ---------------------------------------------------------------------------

def _get_ledger() -> Optional[LedgerDB]:
    """Return the LedgerDB attached to the shared store, or None."""
    return _tracker.store._ledger


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _record_to_out(r: UsageRecord) -> UsageRecordOut:
    return UsageRecordOut(
        request_id=r.request_id,
        model=r.model,
        provider=r.provider,
        started_at=r.started_at.isoformat(),
        duration_ms=r.duration_ms,
        prompt_tokens=r.prompt_tokens,
        completion_tokens=r.completion_tokens,
        total_tokens=r.total_tokens,
        tokens_are_estimated=r.tokens_are_estimated,
        status=r.status.value if isinstance(r.status, RequestStatus) else r.status,
        error_detail=r.error_detail,
    )


def _load_records(ledger: Optional[LedgerDB]) -> List[UsageRecord]:
    """Safely load all records; return [] if ledger is unavailable."""
    if ledger is None:
        return []
    try:
        return ledger.load_all()
    except LedgerError:
        logger.error("analytics_load_failed")
        return []


def _apply_filters(
    records: List[UsageRecord],
    provider: Optional[str],
    model: Optional[str],
    status: Optional[str],
) -> List[UsageRecord]:
    if provider:
        records = [r for r in records if r.provider == provider]
    if model:
        records = [r for r in records if r.model == model]
    if status:
        records = [
            r for r in records
            if (r.status.value if isinstance(r.status, RequestStatus) else r.status) == status
        ]
    return records


def _compute_cost_summary(records: List[UsageRecord]) -> CostSummary:
    """
    Compute aggregate simulated cost from a list of records.

    Uses the same PRICING_REGISTRY as the cost engine.  Results are
    marked is_simulated=True when any record used the mock provider.
    """
    total_input  = Decimal("0")
    total_output = Decimal("0")
    any_simulated = False

    for rec in records:
        if rec.status != RequestStatus.SUCCESS:
            continue
        result = calculate(
            prompt_tokens=rec.prompt_tokens,
            completion_tokens=rec.completion_tokens,
            model=rec.model,
            provider=rec.provider,
            tokens_are_estimated=rec.tokens_are_estimated,
        )
        total_input  += result.input_cost
        total_output += result.output_cost
        if rec.tokens_are_estimated:
            any_simulated = True

    return CostSummary(
        input_cost_usd=str(total_input),
        output_cost_usd=str(total_output),
        total_cost_usd=str(total_input + total_output),
        is_simulated=any_simulated,
    )


# ---------------------------------------------------------------------------
# GET /api/v1/usage
# ---------------------------------------------------------------------------

@router.get(
    "/usage",
    response_model=UsageListResponse,
    summary="List paginated usage records.",
    tags=["Analytics"],
)
def list_usage(
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(
        default=_DEFAULT_PAGE_SIZE,
        ge=1,
        le=_MAX_PAGE_SIZE,
        description=f"Records per page (max {_MAX_PAGE_SIZE}).",
    ),
    provider: Optional[str] = Query(default=None, description="Filter by provider name."),
    model: Optional[str] = Query(default=None, description="Filter by model name."),
    status: Optional[str] = Query(default=None, description="Filter by request status."),
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
) -> UsageListResponse:
    """
    Return a paginated list of usage records.

    Optional query parameters: ``provider``, ``model``, ``status``.
    ``status`` must be one of: ``success``, ``provider_error``,
    ``unsupported_model``, ``budget_exceeded``.
    """
    # Validate status value if supplied
    valid_statuses = {s.value for s in RequestStatus}
    if status and status not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{status}'. Valid values: {sorted(valid_statuses)}",
        )

    all_records = _load_records(ledger)
    filtered = _apply_filters(all_records, provider, model, status)
    total = len(filtered)

    # Paginate
    start = (page - 1) * page_size
    page_records = filtered[start : start + page_size]

    return UsageListResponse(
        total=total,
        page=page,
        page_size=page_size,
        records=[_record_to_out(r) for r in page_records],
    )


# ---------------------------------------------------------------------------
# GET /api/v1/usage/summary
# ---------------------------------------------------------------------------

@router.get(
    "/usage/summary",
    response_model=UsageSummaryResponse,
    summary="Aggregate usage totals and simulated cost.",
    tags=["Analytics"],
)
def usage_summary(
    provider: Optional[str] = Query(default=None),
    model: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
) -> UsageSummaryResponse:
    """
    Return aggregate totals across all stored records.

    Costs are always labelled ``is_simulated`` when the mock provider
    was used; they do not represent real charges.
    """
    valid_statuses = {s.value for s in RequestStatus}
    if status and status not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{status}'. Valid values: {sorted(valid_statuses)}",
        )

    all_records = _load_records(ledger)
    filtered = _apply_filters(all_records, provider, model, status)

    successful = [r for r in filtered if r.status == RequestStatus.SUCCESS]
    failed     = [r for r in filtered if r.status != RequestStatus.SUCCESS]

    return UsageSummaryResponse(
        total_requests=len(filtered),
        successful_requests=len(successful),
        failed_requests=len(failed),
        total_prompt_tokens=sum(r.prompt_tokens for r in filtered),
        total_completion_tokens=sum(r.completion_tokens for r in filtered),
        total_tokens=sum(r.total_tokens for r in filtered),
        cost_summary=_compute_cost_summary(filtered),
    )


# ---------------------------------------------------------------------------
# GET /api/v1/usage/providers
# ---------------------------------------------------------------------------

@router.get(
    "/usage/providers",
    response_model=UsageByProviderResponse,
    summary="Usage grouped by provider and model.",
    tags=["Analytics"],
)
def usage_by_provider(
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
) -> UsageByProviderResponse:
    """
    Return per-provider/model aggregates across all stored records.
    """
    all_records = _load_records(ledger)

    # Group by (provider, model)
    groups: dict[tuple[str, str], list[UsageRecord]] = {}
    for rec in all_records:
        key = (rec.provider, rec.model)
        groups.setdefault(key, []).append(rec)

    stats: list[ProviderModelStats] = []
    for (prov, mod), recs in sorted(groups.items()):
        successful = [r for r in recs if r.status == RequestStatus.SUCCESS]
        failed     = [r for r in recs if r.status != RequestStatus.SUCCESS]
        any_estimated = any(r.tokens_are_estimated for r in recs)
        stats.append(ProviderModelStats(
            provider=prov,
            model=mod,
            request_count=len(recs),
            successful_requests=len(successful),
            failed_requests=len(failed),
            total_prompt_tokens=sum(r.prompt_tokens for r in recs),
            total_completion_tokens=sum(r.completion_tokens for r in recs),
            total_tokens=sum(r.total_tokens for r in recs),
            tokens_are_estimated=any_estimated,
        ))

    return UsageByProviderResponse(
        total_providers=len(stats),
        providers=stats,
    )
