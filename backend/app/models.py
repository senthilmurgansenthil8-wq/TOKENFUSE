"""
Pydantic request and response models for the TOKENFUSE API.

All models are strict (extra fields are forbidden) to prevent
accidental data leakage through unvalidated fields.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Shared / primitive types
# ---------------------------------------------------------------------------


class Role(str, Enum):
    system = "system"
    user = "user"
    assistant = "assistant"


class Message(BaseModel):
    """A single turn in a conversation."""

    model_config = {"extra": "forbid"}

    role: Role
    content: str = Field(..., min_length=1, max_length=32_768)


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    """
    POST /api/v1/chat request body.

    ``model``   – logical name of the AI model to route to.
    ``messages``– ordered list of conversation turns.
    ``max_tokens`` – upper bound on the response length (optional).
    """

    model_config = {"extra": "forbid"}

    model: str = Field(
        default="mock-v1",
        min_length=1,
        max_length=64,
        examples=["mock-v1"],
    )
    messages: List[Message] = Field(..., min_length=1)
    max_tokens: Optional[int] = Field(
        default=256,
        ge=1,
        le=4096,
        description="Maximum tokens to generate in the response.",
    )
    language: Optional[str] = Field(
        default=None,
        max_length=32,
        description=(
            "Optional programming language metadata (e.g. python, javascript, "
            "typescript, java, c, cpp, csharp, go, rust, php, ruby, kotlin, swift). "
            "When omitted, TOKENFUSE auto-detects from code fences or syntax heuristics."
        ),
        examples=["typescript"],
    )

    @field_validator("language")
    @classmethod
    def validate_language(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        from app.engines.language import normalize_language
        return normalize_language(v)

    @field_validator("messages")
    @classmethod
    def last_message_must_be_user(cls, v: List[Message]) -> List[Message]:
        if v[-1].role != Role.user:
            raise ValueError("The last message must have role 'user'.")
        return v


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class TokenUsage(BaseModel):
    """
    Estimated token counts for a single request/response cycle.

    These are *estimates* produced by the mock provider using a simple
    whitespace tokeniser (1 token ≈ 1 word).  Real providers return
    exact counts from the model's tokeniser.
    """

    model_config = {"extra": "forbid"}

    prompt_tokens: int = Field(..., ge=0, description="Estimated tokens in the prompt.")
    completion_tokens: int = Field(
        ..., ge=0, description="Estimated tokens in the completion."
    )
    total_tokens: int = Field(
        ..., ge=0, description="prompt_tokens + completion_tokens."
    )


class ChatResponse(BaseModel):
    """POST /api/v1/chat response body."""

    model_config = {"extra": "forbid"}

    request_id: str = Field(..., description="Unique identifier for this request.")
    model: str = Field(..., description="Model that generated the response.")
    message: Message = Field(..., description="The assistant's reply.")
    estimated_usage: TokenUsage = Field(
        ...,
        description=(
            "Legacy token usage field retained for API compatibility "
            "(estimated for mock-v1; exact for real providers)."
        ),
    )
    usage: Optional[TokenUsage] = Field(
        default=None,
        description="Authoritative token usage returned by the provider.",
    )
    tokens_are_estimated: bool = Field(
        default=True,
        description="True when token counts are mock estimates; False for exact provider counts.",
    )
    provider: str = Field(..., description="Name of the provider that served the request.")
    language: str = Field(
        default="unknown",
        description="Normalized programming language (explicit hint or auto-detected).",
    )


# ---------------------------------------------------------------------------
# Health models
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    """GET /health response body."""

    model_config = {"extra": "forbid"}

    status: str = Field(default="ok")
    version: str
    environment: str


# ---------------------------------------------------------------------------
# Analytics models  (Milestone 5 — read-only, no sensitive fields)
# ---------------------------------------------------------------------------


class UsageRecordOut(BaseModel):
    """
    A single usage record as returned by GET /api/v1/usage.

    Contains only structural/metadata fields.  No prompt text,
    no credentials, no raw error messages.
    """

    model_config = {"extra": "forbid"}

    request_id: str
    model: str
    provider: str
    started_at: str              # ISO-8601 UTC string
    duration_ms: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    tokens_are_estimated: bool
    status: str
    language: str = Field(
        default="unknown",
        description="Normalized programming language id (e.g. python, typescript, go, unknown).",
    )
    error_detail: Optional[str] = Field(
        default=None,
        description="Safe error category only; never raw exception text.",
    )


class UsageListResponse(BaseModel):
    """Paginated response for GET /api/v1/usage."""

    model_config = {"extra": "forbid"}

    total: int = Field(..., description="Total records matching the filter.")
    page: int
    page_size: int
    records: List[UsageRecordOut]


class CostSummary(BaseModel):
    """Simulated cost figures included in the summary response."""

    model_config = {"extra": "forbid"}

    input_cost_usd: str   # Decimal serialised as string
    output_cost_usd: str
    total_cost_usd: str
    is_simulated: bool = Field(
        ...,
        description=(
            "True when all costs are derived from the mock provider "
            "and do not represent real charges."
        ),
    )


class UsageSummaryResponse(BaseModel):
    """Response for GET /api/v1/usage/summary."""

    model_config = {"extra": "forbid"}

    total_requests: int
    successful_requests: int
    failed_requests: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    cost_summary: CostSummary


class ProviderModelStats(BaseModel):
    """Stats for one provider+model combination."""

    model_config = {"extra": "forbid"}

    provider: str
    model: str
    request_count: int
    successful_requests: int
    failed_requests: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    tokens_are_estimated: bool


class UsageByProviderResponse(BaseModel):
    """Response for GET /api/v1/usage/providers."""

    model_config = {"extra": "forbid"}

    total_providers: int
    providers: List[ProviderModelStats]


# ---------------------------------------------------------------------------
# Budget guardian models  (Milestone 10 — read-only analytics)
# ---------------------------------------------------------------------------

class BudgetScopeStatus(BaseModel):
    """
    Measurable token-budget state for a single scope.

    Returned by GET /api/v1/budget.  Contains only accounting figures —
    no prompt content, no credentials.
    """

    model_config = {"extra": "forbid"}

    scope: str = Field(..., description="'global', a task id, or an agent id.")
    scope_kind: str = Field(..., description="'global' | 'task' | 'agent'.")
    configured_budget_tokens: int = Field(..., ge=1)
    consumed_tokens: int = Field(..., ge=0)
    reserved_tokens: int = Field(..., ge=0)
    remaining_tokens: int = Field(..., ge=0)
    utilization_pct: float = Field(..., ge=0.0)
    warning_level: str = Field(
        ...,
        description=(
            "normal | warning | strong_warning | exhausted "
            "(monitoring begins at 50% utilisation)."
        ),
    )
    blocked_request_count: int = Field(..., ge=0)
    recommendation: Optional[str] = Field(
        default=None,
        description="Optimization guidance present at strong_warning and above.",
    )


class BudgetOverviewResponse(BaseModel):
    """Response for GET /api/v1/budget — guardian state across all scopes."""

    model_config = {"extra": "forbid"}

    global_budget: BudgetScopeStatus
    tasks: List[BudgetScopeStatus]
    agents: List[BudgetScopeStatus]
    request_token_limit: int = Field(..., ge=1)
