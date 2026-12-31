"""
OpenAI Responses API provider adapter for the TOKENFUSE Runtime Gateway.

Uses the official OpenAI Responses API (`POST /v1/responses`), reads
OPENAI_API_KEY from backend settings/environment, and normalizes responses
and token usage into TOKENFUSE's common structures.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

import httpx

from app.config import settings
from app.logging_config import get_logger
from app.models import Message, Role, TokenUsage
from app.providers.base import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
)

logger = get_logger(__name__)

OPENAI_MODELS: tuple[str, ...] = (
    "gpt-4o-mini",
    "gpt-4o",
    "gpt-4.1-mini",
    "gpt-4.1",
)


def _resolve_openai_api_key(explicit_key: Optional[str] = None) -> str:
    """Resolve the OpenAI API key from explicit override, env, or settings."""
    if explicit_key is not None:
        return explicit_key.strip()
    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return env_key
    return settings.openai_api_key.get_secret_value().strip()


def _extract_response_text(payload: Dict[str, Any]) -> str:
    """Extract assistant text from an OpenAI Responses API JSON payload."""
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    chunks: List[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") in ("output_text", "text") and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
        elif isinstance(item.get("text"), str):
            chunks.append(item["text"])

    text = "\n".join(c for c in chunks if c).strip()
    if not text:
        raise ProviderUpstreamError("OpenAI response did not contain assistant text.")
    return text


def _extract_usage(payload: Dict[str, Any]) -> TokenUsage:
    """Extract exact token usage from an OpenAI Responses API payload."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        raise ProviderUpstreamError("OpenAI response did not include token usage metadata.")
    input_tokens = int(usage.get("input_tokens", 0) or 0)
    output_tokens = int(usage.get("output_tokens", 0) or 0)
    total_tokens = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
    return TokenUsage(
        prompt_tokens=max(0, input_tokens),
        completion_tokens=max(0, output_tokens),
        total_tokens=max(0, total_tokens),
    )


class OpenAIProviderAdapter:
    """Provider adapter targeting the OpenAI Responses API."""

    PROVIDER_NAME = "openai"
    IS_MOCK = False

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        client_factory: Optional[Callable[[float], httpx.Client]] = None,
    ) -> None:
        self.MODEL_NAME = model
        self._explicit_api_key = api_key
        self._base_url = (base_url or settings.openai_base_url).rstrip("/")
        self._timeout_seconds = timeout_seconds or settings.ai_request_timeout_seconds
        self._client_factory = client_factory

    def _get_api_key(self) -> str:
        return _resolve_openai_api_key(self._explicit_api_key)

    def is_available(self) -> bool:
        return bool(self._get_api_key())

    def availability_reason(self) -> str:
        if self.is_available():
            return "OpenAI Responses API ready (credentials configured)."
        return "OpenAI credentials are not configured."

    def generate(
        self,
        messages: List[Message],
        max_tokens: int = 256,
    ) -> tuple[Message, TokenUsage]:
        api_key = self._get_api_key()
        if not api_key:
            raise ProviderAuthError(
                "OpenAI API key is not configured. Set OPENAI_API_KEY in backend environment."
            )

        system_parts: List[str] = []
        input_items: List[Dict[str, str]] = []
        for msg in messages:
            if msg.role == Role.system:
                system_parts.append(msg.content)
            else:
                input_items.append({"role": msg.role.value, "content": msg.content})

        body: Dict[str, Any] = {
            "model": self.MODEL_NAME,
            "input": input_items,
            "max_output_tokens": max_tokens,
        }
        if system_parts:
            body["instructions"] = "\n\n".join(system_parts)

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        url = f"{self._base_url}/responses"
        try:
            client_cm = (
                self._client_factory(self._timeout_seconds)
                if self._client_factory is not None
                else httpx.Client(timeout=self._timeout_seconds)
            )
            with client_cm as client:
                resp = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning("openai_timeout model=%s", self.MODEL_NAME)
            raise ProviderTimeoutError("OpenAI request timed out.") from exc
        except httpx.HTTPError as exc:
            logger.warning("openai_network_error model=%s error=%s", self.MODEL_NAME, type(exc).__name__)
            raise ProviderUpstreamError("Failed to connect to OpenAI API.") from exc

        if resp.status_code in (401, 403):
            logger.warning("openai_auth_error model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderAuthError("OpenAI authentication failed (invalid or unauthorized OPENAI_API_KEY).")
        if resp.status_code == 429:
            logger.warning("openai_rate_limit model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderRateLimitError("OpenAI rate limit exceeded. Please retry later.")
        if resp.status_code >= 400:
            logger.warning("openai_upstream_error model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderUpstreamError(f"OpenAI API returned HTTP {resp.status_code}.")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderUpstreamError("OpenAI API returned invalid JSON.") from exc

        reply_text = _extract_response_text(payload)
        usage = _extract_usage(payload)
        return Message(role=Role.assistant, content=reply_text), usage
