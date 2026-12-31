"""
GET /api/v1/models — Read-only model discovery endpoint.

Strictly introspects the existing provider registry in app.gateway.router
WITHOUT modifying any AI provider module or exposing API keys/credentials.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.engines.runtime_monitor import runtime_monitor
from app.gateway import router as gw_router

router = APIRouter()


class ModelPricingOut(BaseModel):
    model_config = {"extra": "forbid"}

    input_per_million_usd: str
    output_per_million_usd: str
    currency: str = "USD"
    is_simulated: bool
    label: str


class DiscoveredModelOut(BaseModel):
    model_config = {"extra": "forbid"}

    id: str
    model: str
    provider: str
    available: bool
    availability_reason: str
    is_mock: bool
    max_tokens_ceiling: int = Field(default=4096, ge=1)
    pricing: Optional[ModelPricingOut] = None


class ModelCatalogResponse(BaseModel):
    model_config = {"extra": "forbid"}

    total: int
    available_count: int
    models: List[DiscoveredModelOut]
    source: str = "provider_registry"


@router.get(
    "/models",
    response_model=ModelCatalogResponse,
    summary="Discover configured AI models and availability status.",
    tags=["Models"],
)
def list_models() -> ModelCatalogResponse:
    """
    Return configured models discovered from the gateway provider registry.

    Never exposes API keys, environment variables, or credentials.
    """
    pricing_by_model = {p["model"]: p for p in runtime_monitor.get_pricing_table()}
    models: List[DiscoveredModelOut] = []

    for logical_model in sorted(gw_router.SUPPORTED_MODELS):
        mod = gw_router._PROVIDER_MAP.get(logical_model)
        provider_name = getattr(mod, "PROVIDER_NAME", "unknown") if mod is not None else "unknown"
        model_name = getattr(mod, "MODEL_NAME", logical_model) if mod is not None else logical_model
        has_generate = mod is not None and callable(getattr(mod, "generate", None))
        is_mock = bool(getattr(mod, "IS_MOCK", provider_name == "mock-provider"))
        is_avail_fn = getattr(mod, "is_available", None)
        available = bool(has_generate and (is_avail_fn() if callable(is_avail_fn) else True))
        reason_fn = getattr(mod, "availability_reason", None)
        if callable(reason_fn):
            availability_reason = str(reason_fn())
        elif has_generate and is_mock:
            availability_reason = "Mock provider ready (local development/testing only)."
        elif has_generate:
            availability_reason = "Provider module ready."
        else:
            availability_reason = "Provider callable unavailable."

        p_entry = pricing_by_model.get(model_name) or pricing_by_model.get(logical_model)
        pricing_out = (
            ModelPricingOut(
                input_per_million_usd=p_entry["input_per_million"],
                output_per_million_usd=p_entry["output_per_million"],
                currency=p_entry["currency"],
                is_simulated=p_entry["is_simulated"],
                label=p_entry["label"],
            )
            if p_entry
            else None
        )

        models.append(
            DiscoveredModelOut(
                id=logical_model,
                model=model_name,
                provider=provider_name,
                available=available,
                availability_reason=availability_reason,
                is_mock=is_mock,
                max_tokens_ceiling=4096,
                pricing=pricing_out,
            )
        )

    return ModelCatalogResponse(
        total=len(models),
        available_count=sum(1 for m in models if m.available),
        models=models,
    )
