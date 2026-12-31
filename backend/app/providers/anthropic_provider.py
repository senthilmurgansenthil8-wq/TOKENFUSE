"""
Anthropic Claude Messages API provider adapter for the TOKENFUSE Runtime Gateway.

Uses the official Anthropic Messages API (`POST /v1/messages`), reads
ANTHROPIC_API_KEY from backend settings/environment, and normalizes responses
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

ANTHROPIC_API_VERSION = "2023-06-01"

ANTHROPIC_MODELS: tuple[str, ...] = (
    "claude-haiku-5-5",
    "claude-sonnet-5-6",
    "claude-opus-5-6",
)


def _resolve_anthropic_api_key(explicit_key: Optional[str] = None) -> str:
    """Resolve the Anthropic API key from explicit override, env, or settings."""
    if explicit_key is not None:
        return explicit_key.strip()
    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key
    return settings.anthropic_api_key.get_secret_value().strip()


def _extract_response_text(payload: Dict[str, Any]) -> str:
    """Extract assistant text from an Anthropic Messages API JSON payload."""
    blocks = payload.get("content")
    if not isinstance(blocks, list):
        raise ProviderUpstreamError("Anthropic response did not contain content blocks.")

    chunks: List[str] = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            chunks.append(block["text"])

    text = "\n".join(c for c in chunks if c).strip()
    if not text:
        raise ProviderUpstreamError("Anthropic response did not contain assistant text.")
    return text


def _extract_usage(payload: Dict[str, Any]) -> TokenUsage:
    """Extract exact token usage from an Anthropic Messages API payload."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        raise ProviderUpstreamError("Anthropic response did not include token usage metadata.")
    input_tokens = int(usage.get("input_tokens", 0) or 0)
    output_tokens = int(usage.get("output_tokens", 0) or 0)
    return TokenUsage(
        prompt_tokens=max(0, input_tokens),
        completion_tokens=max(0, output_tokens),
        total_tokens=max(0, input_tokens + output_tokens),
    )


class AnthropicProviderAdapter:
    """Provider adapter targeting the Anthropic Claude Messages API."""

    PROVIDER_NAME = "anthropic"
    IS_MOCK = False

    def __init__(
        self,
        model: str = "claude-haiku-5-5",
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        client_factory: Optional[Callable[[float], httpx.Client]] = None,
    ) -> None:
        self.MODEL_NAME = model
        self._explicit_api_key = api_key
        self._base_url = (base_url or settings.anthropic_base_url).rstrip("/")
        self._timeout_seconds = timeout_seconds or settings.ai_request_timeout_seconds
        self._client_factory = client_factory

    def _get_api_key(self) -> str:
        return _resolve_anthropic_api_key(self._explicit_api_key)

    def is_available(self) -> bool:
        return bool(self._get_api_key())

    def availability_reason(self) -> str:
        if self.is_available():
            return "Anthropic Messages API ready (credentials configured)."
        return "Anthropic credentials are not configured."

    def generate(
        self,
        messages: List[Message],
        max_tokens: int = 256,
    ) -> tuple[Message, TokenUsage]:
        api_key = self._get_api_key()
        if not api_key:
            raise ProviderAuthError(
                "Anthropic API key is not configured. Set ANTHROPIC_API_KEY in backend environment."
            )

        system_parts: List[str] = []
        api_messages: List[Dict[str, str]] = []
        for msg in messages:
            if msg.role == Role.system:
                system_parts.append(msg.content)
            else:
                api_messages.append({"role": msg.role.value, "content": msg.content})

        body: Dict[str, Any] = {
            "model": self.MODEL_NAME,
            "messages": api_messages,
            "max_tokens": max_tokens,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)

        headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
            "Content-Type": "application/json",
        }

        url = f"{self._base_url}/messages"
        try:
            client_cm = (
                self._client_factory(self._timeout_seconds)
                if self._client_factory is not None
                else httpx.Client(timeout=self._timeout_seconds)
            )
            with client_cm as client:
                resp = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning("anthropic_timeout model=%s", self.MODEL_NAME)
            raise ProviderTimeoutError("Anthropic request timed out.") from exc
        except httpx.HTTPError as exc:
            logger.warning("anthropic_network_error model=%s error=%s", self.MODEL_NAME, type(exc).__name__)
            raise ProviderUpstreamError("Failed to connect to Anthropic API.") from exc

        if resp.status_code in (401, 403):
            logger.warning("anthropic_auth_error model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderAuthError("Anthropic authentication failed (invalid or unauthorized ANTHROPIC_API_KEY).")
        if resp.status_code in (429, 529):
            logger.warning("anthropic_rate_limit model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderRateLimitError("Anthropic rate limit or capacity exceeded. Please retry later.")
        if resp.status_code >= 400:
            logger.warning("anthropic_upstream_error model=%s status=%d", self.MODEL_NAME, resp.status_code)
            raise ProviderUpstreamError(f"Anthropic API returned HTTP {resp.status_code}.")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderUpstreamError("Anthropic API returned invalid JSON.") from exc

        reply_text = _extract_response_text(payload)
        usage = _extract_usage(payload)
        return Message(role=Role.assistant, content=reply_text), usage
