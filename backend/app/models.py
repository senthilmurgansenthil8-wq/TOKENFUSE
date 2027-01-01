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
    database: str = Field(description="Database connectivity status only; contains no connection details.")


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


# ---------------------------------------------------------------------------
# Autonomous agent models  (Phase 6 — POST /api/v1/agent/runs)
# ---------------------------------------------------------------------------

class AgentRunRequest(BaseModel):
    """
    POST /api/v1/agent/runs request body.

    ``task`` is split into subtasks by the existing TaskPlanner
    (lines / ``;`` / `` then ``, optional registered ``"<tool>:"``
    prefixes).  ``agent_id``/``task_id`` scope backend loop detection
    and budget accounting; fresh IDs are generated when omitted.
    ``model``/``max_tokens`` apply to LLM steps (only ``mock-v1``
    exists); ``max_steps``/``max_retries`` bound execution.
    ``default_tool`` names a registered tool for steps without a
    prefix (None → LLM steps).

    There is deliberately **no** signals/loop field: loop detection
    results are computed server-side from live execution context and
    are never accepted from the caller as authoritative.
    """

    model_config = {"extra": "forbid"}

    task: str = Field(..., min_length=1, max_length=32_768,
                      description="Task text to plan and execute.")
    agent_id: Optional[str] = Field(
        default=None, min_length=1, max_length=64,
        description="Optional agent identity scope; server default if omitted.",
    )
    task_id: Optional[str] = Field(
        default=None, min_length=1, max_length=64,
        description="Optional task identity scope; generated if omitted.",
    )
    model: str = Field(
        default="mock-v1", min_length=1, max_length=64,
        examples=["mock-v1"],
        description="Logical model for LLM steps (only mock-v1 exists).",
    )
    max_tokens: int = Field(
        default=256, ge=1, le=4096,
        description="Maximum tokens per LLM step.",
    )
    max_steps: Optional[int] = Field(
        default=None, ge=1, le=100,
        description="Max subtasks to execute; agent default if omitted.",
    )
    max_retries: Optional[int] = Field(
        default=None, ge=0, le=10,
        description="Retries per subtask after the first attempt.",
    )
    default_tool: Optional[str] = Field(
        default=None, min_length=1, max_length=64,
        description="Registered tool for steps without a tool prefix.",
    )

    @field_validator("task")
    @classmethod
    def task_must_not_be_blank(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("task must not be blank.")
        return stripped

    @field_validator("agent_id", "task_id")
    @classmethod
    def ids_must_be_well_formed(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        stripped = v.strip()
        if not stripped:
            raise ValueError("id must not be blank.")
        if any(ch.isspace() for ch in stripped):
            raise ValueError("id must not contain whitespace.")
        return stripped

    @field_validator("default_tool")
    @classmethod
    def default_tool_must_be_well_formed(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        stripped = v.strip()
        if not stripped or any(ch.isspace() for ch in stripped):
            raise ValueError("default_tool must be a single tool name.")
        return stripped


class AgentStepOut(BaseModel):
    """One executed subtask's final record (execution history entry)."""

    model_config = {"extra": "forbid"}

    subtask_id: str
    description: str
    tool_name: Optional[str] = None
    attempts: int = Field(..., ge=0)
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    decision: Optional[str] = Field(
        default=None,
        description="Backend decision value (allow/nudge/throttle/...), if any.",
    )
    decision_source: Optional[str] = Field(
        default=None,
        description="'gateway_blocked' or 'derived_from_signals' when known.",
    )
    attempt_errors: List[str] = Field(default_factory=list)


class AgentSubTaskOut(BaseModel):
    """Final per-subtask state from the executed plan."""

    model_config = {"extra": "forbid"}

    id: str
    description: str
    tool_name: Optional[str] = None
    status: str = Field(..., description="pending|running|completed|failed")
    attempts: int = Field(..., ge=0)
    result: Optional[str] = None
    error: Optional[str] = None


class AgentPlanOut(BaseModel):
    """Serialised view of the executed TaskPlan (no internal objects)."""

    model_config = {"extra": "forbid"}

    task: str
    progress: float = Field(..., ge=0.0, le=1.0)
    subtasks: List[AgentSubTaskOut] = Field(default_factory=list)


class AgentRunResponse(BaseModel):
    """POST /api/v1/agent/runs response body — structured run result."""

    model_config = {"extra": "forbid"}

    agent_id: str
    task_id: str
    status: str = Field(
        ..., description="completed|failed|stopped"
    )
    progress: float = Field(..., ge=0.0, le=1.0)
    outputs: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    reason: str = ""
    history: List[AgentStepOut] = Field(default_factory=list)
    steps: List[AgentSubTaskOut] = Field(default_factory=list)
    plan: AgentPlanOut
