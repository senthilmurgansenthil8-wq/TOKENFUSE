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

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.gateway import tracker as _tracker
from app.gateway.persistence import LedgerDB, LedgerError
from app.gateway.tracker import RequestStatus, UsageRecord
from app.engines.cost import PRICING_REGISTRY, CostStatus, calculate
from app.engines.language import SUPPORTED_LANGUAGES, display_name_for
from app.engines.runtime_monitor import runtime_monitor
from app.logging_config import get_logger
from app.security.auth import AuthenticatedUser, require_admin, require_authenticated_user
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
        language=getattr(r, "language", None) or "unknown",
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
    language: Optional[str] = None,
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
    if language:
        target = language.strip().lower()
        records = [
            r for r in records
            if (getattr(r, "language", None) or "unknown").lower() == target
        ]
    return records


def _compute_cost_summary(records: List[UsageRecord]) -> CostSummary:
    """
    Compute aggregate cost from a list of records using the effective
    pricing registry (default rates plus persisted overrides).

    Results are marked is_simulated=True when any successful record used
    estimated/mock tokens or $0 simulated pricing.
    """
    total_input = Decimal("0")
    total_output = Decimal("0")
    any_simulated = False
    registry = runtime_monitor.get_effective_pricing_registry()

    for rec in records:
        if rec.status != RequestStatus.SUCCESS:
            continue
        result = calculate(
            prompt_tokens=rec.prompt_tokens,
            completion_tokens=rec.completion_tokens,
            model=rec.model,
            provider=rec.provider,
            tokens_are_estimated=rec.tokens_are_estimated,
            registry=registry,
        )
        total_input += result.input_cost
        total_output += result.output_cost
        if rec.tokens_are_estimated or result.status == CostStatus.SIMULATED:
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

def _scope_records_for_user(
    records: List[UsageRecord],
    user: Optional[AuthenticatedUser],
) -> List[UsageRecord]:
    """Isolate usage records to the authenticated user (admins see all)."""
    if user is None or user.is_admin:
        return records
    return [r for r in records if getattr(r, "user_id", None) == user.user_id]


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
    language: Optional[str] = Query(default=None, description="Filter by programming language id."),
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> UsageListResponse:
    """
    Return a paginated list of usage records.

    Optional query parameters: ``provider``, ``model``, ``status``, ``language``.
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

    all_records = _scope_records_for_user(_load_records(ledger), user)
    filtered = _apply_filters(all_records, provider, model, status, language)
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
    language: Optional[str] = Query(default=None),
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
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

    all_records = _scope_records_for_user(_load_records(ledger), user)
    filtered = _apply_filters(all_records, provider, model, status, language)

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
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> UsageByProviderResponse:
    """
    Return per-provider/model aggregates across all stored records.
    """
    all_records = _scope_records_for_user(_load_records(ledger), user)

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


# ---------------------------------------------------------------------------
# Extended Token & Cost Analytics + Configurable Pricing
# ---------------------------------------------------------------------------

class PricingConfigIn(BaseModel):
    model_config = {"extra": "forbid"}

    model: str = Field(..., min_length=1, max_length=64)
    provider: str = Field(..., min_length=1, max_length=64)
    input_per_million_usd: str = Field(..., min_length=1, max_length=32)
    output_per_million_usd: str = Field(..., min_length=1, max_length=32)
    label: str = Field(default="Configured estimate", max_length=120)


@router.get(
    "/analytics/tokens",
    summary="Detailed token analytics: daily, monthly, provider, model breakdowns.",
    tags=["Analytics"],
)
def token_analytics(
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    all_records = _scope_records_for_user(_load_records(ledger), user)
    daily: Dict[str, Dict[str, int]] = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "requests": 0})
    monthly: Dict[str, Dict[str, int]] = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "requests": 0})
    by_provider: Dict[str, Dict[str, Any]] = {}
    by_model: Dict[str, Dict[str, Any]] = {}

    total_in = 0
    total_out = 0
    total_tok = 0

    for r in all_records:
        iso = r.started_at.isoformat()
        day = iso[:10]
        month = iso[:7]
        total_in += r.prompt_tokens
        total_out += r.completion_tokens
        total_tok += r.total_tokens

        daily[day]["input_tokens"] += r.prompt_tokens
        daily[day]["output_tokens"] += r.completion_tokens
        daily[day]["total_tokens"] += r.total_tokens
        daily[day]["requests"] += 1

        monthly[month]["input_tokens"] += r.prompt_tokens
        monthly[month]["output_tokens"] += r.completion_tokens
        monthly[month]["total_tokens"] += r.total_tokens
        monthly[month]["requests"] += 1

        p = by_provider.setdefault(r.provider, {"provider": r.provider, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "requests": 0})
        p["input_tokens"] += r.prompt_tokens
        p["output_tokens"] += r.completion_tokens
        p["total_tokens"] += r.total_tokens
        p["requests"] += 1

        m_key = (r.provider, r.model)
        m = by_model.setdefault(m_key, {"provider": r.provider, "model": r.model, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "requests": 0})
        m["input_tokens"] += r.prompt_tokens
        m["output_tokens"] += r.completion_tokens
        m["total_tokens"] += r.total_tokens
        m["requests"] += 1

    return {
        "totals": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "total_tokens": total_tok,
            "total_requests": len(all_records),
            "avg_tokens_per_request": round(total_tok / len(all_records)) if all_records else 0,
        },
        "daily": [{"date": d, **vals} for d, vals in sorted(daily.items())],
        "monthly": [{"month": mo, **vals} for mo, vals in sorted(monthly.items())],
        "by_provider": sorted(by_provider.values(), key=lambda x: x["total_tokens"], reverse=True),
        "by_model": sorted(by_model.values(), key=lambda x: x["total_tokens"], reverse=True),
    }


@router.get(
    "/analytics/costs",
    summary="Calculated estimated cost analytics using configurable provider pricing.",
    tags=["Analytics"],
)
def cost_analytics(
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    all_records = _scope_records_for_user(_load_records(ledger), user)
    registry = runtime_monitor.get_effective_pricing_registry()

    total_input_cost = Decimal("0")
    total_output_cost = Decimal("0")
    daily: Dict[str, Dict[str, Any]] = {}
    monthly: Dict[str, Dict[str, Any]] = {}
    by_provider: Dict[str, Dict[str, Any]] = {}
    by_model: Dict[str, Dict[str, Any]] = {}
    statuses_seen: set[str] = set()

    for r in all_records:
        if r.status != RequestStatus.SUCCESS:
            continue
        res = calculate(
            prompt_tokens=r.prompt_tokens,
            completion_tokens=r.completion_tokens,
            model=r.model,
            provider=r.provider,
            tokens_are_estimated=r.tokens_are_estimated,
            registry=registry,
        )
        statuses_seen.add(str(res.status))
        total_input_cost += res.input_cost
        total_output_cost += res.output_cost

        iso = r.started_at.isoformat()
        day = iso[:10]
        month = iso[:7]

        d_b = daily.setdefault(day, {"date": day, "input_cost": Decimal("0"), "output_cost": Decimal("0"), "total_cost": Decimal("0"), "tokens": 0})
        d_b["input_cost"] += res.input_cost
        d_b["output_cost"] += res.output_cost
        d_b["total_cost"] += res.total_cost
        d_b["tokens"] += r.total_tokens

        m_b = monthly.setdefault(month, {"month": month, "input_cost": Decimal("0"), "output_cost": Decimal("0"), "total_cost": Decimal("0"), "tokens": 0})
        m_b["input_cost"] += res.input_cost
        m_b["output_cost"] += res.output_cost
        m_b["total_cost"] += res.total_cost
        m_b["tokens"] += r.total_tokens

        p_b = by_provider.setdefault(r.provider, {"provider": r.provider, "input_cost": Decimal("0"), "output_cost": Decimal("0"), "total_cost": Decimal("0"), "tokens": 0, "requests": 0})
        p_b["input_cost"] += res.input_cost
        p_b["output_cost"] += res.output_cost
        p_b["total_cost"] += res.total_cost
        p_b["tokens"] += r.total_tokens
        p_b["requests"] += 1

        mod_key = (r.provider, r.model)
        mod_b = by_model.setdefault(mod_key, {"model": r.model, "provider": r.provider, "input_cost": Decimal("0"), "output_cost": Decimal("0"), "total_cost": Decimal("0"), "tokens": 0, "requests": 0, "cost_status": str(res.status)})
        mod_b["input_cost"] += res.input_cost
        mod_b["output_cost"] += res.output_cost
        mod_b["total_cost"] += res.total_cost
        mod_b["tokens"] += r.total_tokens
        mod_b["requests"] += 1

    if CostStatus.OK in statuses_seen:
        cost_basis = "estimated"
    elif CostStatus.SIMULATED in statuses_seen:
        cost_basis = "simulated"
    elif CostStatus.UNKNOWN in statuses_seen:
        cost_basis = "unpriced"
    else:
        cost_basis = "simulated"

    def _ser(bucket: Dict[str, Any]) -> Dict[str, Any]:
        return {
            **bucket,
            "input_cost_usd": str(bucket.pop("input_cost")),
            "output_cost_usd": str(bucket.pop("output_cost")),
            "total_cost_usd": str(bucket.pop("total_cost")),
        }

    total_cost = total_input_cost + total_output_cost
    return {
        "currency": "USD",
        "cost_basis": cost_basis,
        "is_estimated": (cost_basis == "estimated"),
        "totals": {
            "input_cost_usd": str(total_input_cost),
            "output_cost_usd": str(total_output_cost),
            "total_cost_usd": str(total_cost),
        },
        "pricing": runtime_monitor.get_pricing_table(),
        "daily": [_ser(dict(v)) for _, v in sorted(daily.items())],
        "monthly": [_ser(dict(v)) for _, v in sorted(monthly.items())],
        "by_provider": [_ser(dict(v)) for v in by_provider.values()],
        "by_model": [_ser(dict(v)) for v in by_model.values()],
        "note": (
            (
                "Calculated from configured paid-tier list-rate estimates per 1M tokens. "
                "Estimates are not actual provider invoices; eligible Google AI Studio "
                "free-tier usage may have zero API charges, and $0 is not assumed without "
                "verified billing data."
                if "gemini" in by_provider
                else (
                    "Calculated from configured per-1M-token pricing rates. "
                    "Estimates are not actual provider invoices."
                )
            )
            if cost_basis == "estimated"
            else "Mock provider pricing is $0.00 (simulated). Configure rates via POST /api/v1/analytics/pricing for estimated costs."
        ),
    }


@router.get(
    "/analytics/pricing",
    summary="List configurable provider/model pricing entries (USD per 1M tokens).",
    tags=["Analytics"],
)
def get_pricing(
    _user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    return {"currency": "USD", "pricing": runtime_monitor.get_pricing_table()}


@router.post(
    "/analytics/pricing",
    summary="Configure estimated pricing for a provider/model (persisted in SQLite).",
    tags=["Analytics"],
)
def set_pricing(
    body: PricingConfigIn,
    _admin: Optional[AuthenticatedUser] = Depends(require_admin),
) -> Dict[str, Any]:
    try:
        inp = Decimal(body.input_per_million_usd)
        out = Decimal(body.output_per_million_usd)
    except InvalidOperation as exc:
        raise HTTPException(status_code=400, detail="Pricing values must be valid decimal numbers.") from exc

    if not inp.is_finite() or not out.is_finite():
        raise HTTPException(status_code=400, detail="Pricing values must be finite decimal numbers.")
    if inp < Decimal("0") or out < Decimal("0"):
        raise HTTPException(status_code=400, detail="Pricing rates must be >= 0.")

    entry = runtime_monitor.upsert_pricing(
        model=body.model,
        provider=body.provider,
        input_per_million=inp,
        output_per_million=out,
        label=body.label,
    )
    return {"status": "updated", "entry": entry}


# ---------------------------------------------------------------------------
# GET /api/v1/analytics/languages
# ---------------------------------------------------------------------------

@router.get(
    "/analytics/languages",
    summary="Token and request usage grouped by programming language.",
    tags=["Analytics"],
)
def language_analytics(
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    all_records = _scope_records_for_user(_load_records(ledger), user)
    buckets: Dict[str, Dict[str, Any]] = {}
    grand_tokens = 0

    for r in all_records:
        lang = getattr(r, "language", None) or "unknown"
        grand_tokens += r.total_tokens
        b = buckets.setdefault(
            lang,
            {
                "language": lang,
                "display_name": display_name_for(lang),
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
            },
        )
        b["requests"] += 1
        b["input_tokens"] += r.prompt_tokens
        b["output_tokens"] += r.completion_tokens
        b["total_tokens"] += r.total_tokens

    items = []
    for b in sorted(buckets.values(), key=lambda x: (x["total_tokens"], x["requests"]), reverse=True):
        share = round((b["total_tokens"] / grand_tokens) * 100, 1) if grand_tokens > 0 else 0.0
        items.append({**b, "share_pct": share})

    return {
        "total_tokens": grand_tokens,
        "total_requests": len(all_records),
        "supported_language_count": len(SUPPORTED_LANGUAGES),
        "languages": items,
    }
