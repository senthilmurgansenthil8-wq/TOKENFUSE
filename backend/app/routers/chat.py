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

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.gateway import (
    BudgetError,
    InterventionBlockedError,
    ProviderError,
    UnsupportedModelError,
    dispatch,
    router as gw_router,
)
from app.gateway.types import GatewayRequest
from app.logging_config import get_logger
from app.models import ChatRequest, ChatResponse
from app.security.auth import AuthenticatedUser, require_authenticated_user

router = APIRouter()
logger = get_logger(__name__)


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Send a chat request to the TOKENFUSE gateway.",
    response_description="The assistant reply together with estimated token usage.",
)
async def chat(
    request: ChatRequest,
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> ChatResponse:
    """
    Route a chat-completion request through the TOKENFUSE gateway.

    - **model**: which logical model to use (`mock-v1`, `ollama-local`, OpenAI, Anthropic, or Google Gemini models registered in `app.gateway.router`).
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

    # Build a gateway request and dispatch through the routing layer.
    gw_request = GatewayRequest(
        request_id=request_id,
        model=request.model,
        messages=request.messages,
        max_tokens=request.max_tokens or 256,
        agent_id=f"user:{user.user_id}" if user is not None else "default",
        language=request.language,
        user_id=user.user_id if user is not None else None,
    )

    try:
        gw_response = dispatch(gw_request)
    except UnsupportedModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BudgetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except InterventionBlockedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(
            status_code=getattr(exc, "status_code", 502),
            detail=str(exc),
        ) from exc

    elapsed_ms = (time.perf_counter() - t_start) * 1000

    logger.info(
        "request_id=%s prompt_tokens=%d completion_tokens=%d "
        "total_tokens=%d elapsed_ms=%.1f",
        request_id,
        gw_response.usage.prompt_tokens,
        gw_response.usage.completion_tokens,
        gw_response.usage.total_tokens,
        elapsed_ms,
    )

    try:
        provider_mod = gw_router.get_provider(request.model)
        tokens_est = (
            True
            if (gw_response.provider_name == "mock-provider" or getattr(provider_mod, "IS_MOCK", False))
            else bool(getattr(provider_mod, "last_usage_was_estimated", False))
        )
    except UnsupportedModelError:
        tokens_est = gw_response.provider_name == "mock-provider"

    return ChatResponse(
        request_id=request_id,
        model=gw_response.model_name,
        message=gw_response.message,
        estimated_usage=gw_response.usage,
        usage=gw_response.usage,
        tokens_are_estimated=tokens_est,
        provider=gw_response.provider_name,
        language=gw_response.language,
    )
