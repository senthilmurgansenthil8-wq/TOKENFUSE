"""
POST /api/v1/chat – the TOKENFUSE chat endpoint.

Responsibilities
----------------
1. Accept and validate a ChatRequest via Pydantic.
2. Assign a unique request_id (UUID4).
3. Route the request to the configured provider (mock-v1 for now).
4. Return a ChatResponse that includes estimated token usage.
5. Log structural metadata only (never log message content).
"""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, HTTPException

from app.logging_config import get_logger
from app.models import ChatRequest, ChatResponse, Role
from app.providers import mock as mock_provider

router = APIRouter()
logger = get_logger(__name__)

_SUPPORTED_MODELS = {"mock-v1"}


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Send a chat request to the TOKENFUSE gateway.",
    response_description="The assistant reply together with estimated token usage.",
)
async def chat(request: ChatRequest) -> ChatResponse:
    """
    Route a chat-completion request through the TOKENFUSE gateway.

    - **model**: which logical model to use (currently only `mock-v1`).
    - **messages**: ordered conversation history; the last message must be from the user.
    - **max_tokens**: optional cap on response length (1–4096).
    """
    request_id = str(uuid.uuid4())
    t_start = time.perf_counter()

    logger.info(
        "request_id=%s model=%s messages_count=%d max_tokens=%d",
        request_id,
        request.model,
        len(request.messages),
        request.max_tokens or 256,
    )

    # Provider selection – extensible: add elif branches for real providers.
    if request.model not in _SUPPORTED_MODELS:
        logger.warning(
            "request_id=%s unsupported_model=%s",
            request_id,
            request.model,
        )
        raise HTTPException(
            status_code=400,
            detail=(
                f"Model '{request.model}' is not supported. "
                f"Supported models: {sorted(_SUPPORTED_MODELS)}"
            ),
        )

    assistant_message, usage = mock_provider.generate(
        messages=request.messages,
        max_tokens=request.max_tokens or 256,
    )

    elapsed_ms = (time.perf_counter() - t_start) * 1000

    logger.info(
        "request_id=%s prompt_tokens=%d completion_tokens=%d "
        "total_tokens=%d elapsed_ms=%.1f",
        request_id,
        usage.prompt_tokens,
        usage.completion_tokens,
        usage.total_tokens,
        elapsed_ms,
    )

    return ChatResponse(
        request_id=request_id,
        model=mock_provider.MODEL_NAME,
        message=assistant_message,
        estimated_usage=usage,
        provider=mock_provider.PROVIDER_NAME,
    )
