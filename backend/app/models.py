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
            "Estimated token usage. "
            "Labelled 'estimated' because the mock provider approximates counts."
        ),
    )
    provider: str = Field(..., description="Name of the provider that served the request.")


# ---------------------------------------------------------------------------
# Health models
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    """GET /health response body."""

    model_config = {"extra": "forbid"}

    status: str = Field(default="ok")
    version: str
    environment: str
