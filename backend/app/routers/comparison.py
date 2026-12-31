"""
GET /api/v1/comparison — Real Before-vs-After optimization comparison data.

Returns genuine recorded optimization runs only. When no optimization runs
have been recorded yet, returns has_real_data=False honestly (never invents
savings or benchmark figures).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.engines.runtime_monitor import runtime_monitor
from app.gateway import tracker as _tracker
from app.security.auth import AuthenticatedUser, require_authenticated_user

router = APIRouter()


class OptimizationRunOut(BaseModel):
    model_config = {"extra": "forbid"}

    run_id: str
    request_id: str
    model: str
    provider: str
    original_tokens: int
    optimized_tokens: int
    tokens_saved: int
    original_latency_ms: float
    optimized_latency_ms: float
    estimated_cost_saved_usd: str
    status: str
    rationale: List[str]
    created_at: str


class ComparisonResponse(BaseModel):
    model_config = {"extra": "forbid"}

    has_real_data: bool
    note: str
    summary: Dict[str, Any]
    runs: List[OptimizationRunOut]


@router.get(
    "/comparison",
    response_model=ComparisonResponse,
    summary="Get real recorded Before-vs-After optimization comparison metrics.",
    tags=["Comparison"],
)
def get_comparison(
    limit: int = Query(default=100, ge=1, le=200),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> ComparisonResponse:
    runs = runtime_monitor.list_optimization_runs(limit=limit)
    if user is not None and not user.is_admin:
        ledger = _tracker.store._ledger
        records = ledger.load_all() if ledger is not None else _tracker.store.all_records()
        user_req_ids = {r.request_id for r in records if getattr(r, "user_id", None) == user.user_id}
        runs = [r for r in runs if r.get("request_id") in user_req_ids]
    if not runs:
        return ComparisonResponse(
            has_real_data=False,
            note=(
                "No real context-optimization runs have been recorded yet. "
                "Optimization runs are saved automatically when the gateway triggers "
                "Decision.OPTIMIZE and modifies a request."
            ),
            summary={
                "total_runs": 0,
                "original_tokens": 0,
                "optimized_tokens": 0,
                "tokens_saved": 0,
                "token_savings_pct": 0.0,
                "original_avg_latency_ms": 0.0,
                "optimized_avg_latency_ms": 0.0,
                "estimated_cost_saved_usd": "0",
            },
            runs=[],
        )

    orig_tok = sum(r["original_tokens"] for r in runs)
    opt_tok = sum(r["optimized_tokens"] for r in runs)
    saved_tok = sum(r["tokens_saved"] for r in runs)
    pct = round((saved_tok / orig_tok) * 100, 2) if orig_tok > 0 else 0.0
    orig_lat = round(sum(r["original_latency_ms"] for r in runs) / len(runs), 2)
    opt_lat = round(sum(r["optimized_latency_ms"] for r in runs) / len(runs), 2)
    cost_saved = sum(Decimal(r["estimated_cost_saved_usd"]) for r in runs)

    return ComparisonResponse(
        has_real_data=True,
        note=f"Aggregated from {len(runs)} recorded gateway optimization run(s).",
        summary={
            "total_runs": len(runs),
            "original_tokens": orig_tok,
            "optimized_tokens": opt_tok,
            "tokens_saved": saved_tok,
            "token_savings_pct": pct,
            "original_avg_latency_ms": orig_lat,
            "optimized_avg_latency_ms": opt_lat,
            "estimated_cost_saved_usd": str(cost_saved),
        },
        runs=[OptimizationRunOut(**r) for r in runs],
    )
