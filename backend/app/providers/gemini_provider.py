"""
Google Gemini API provider adapter for TOKENFUSE.

Calls Google's official Gemini Developer API `generateContent` REST endpoint
(`POST {base_url}/models/{model}:generateContent`) via `httpx`, authenticating
strictly with the `x-goog-api-key` header (never in the URL query string so
keys cannot leak into logs, proxies, or error messages).

Supports text generation, exact `usageMetadata` token accounting (including
`thoughtsTokenCount` billed at the output rate), structured error mapping,
timeout handling, and `client_factory` injection for mock-based unit tests.
"""

from __future__ import annotations

import os
import re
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

# Official active Gemini Developer API text models verified against
# https://aistudio.google.com/docs/models and /docs/choosing-a-model
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_LOGICAL_DEFAULT = "gemini-default"
GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
)

_MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def _resolve_gemini_api_key(explicit_key: Optional[str] = None) -> str:
    """Resolve the Gemini API key from explicit override, env, or settings."""
    if explicit_key is not None:
        return explicit_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    return settings.gemini_api_key.get_secret_value().strip()


def _resolve_gemini_model(explicit_model: Optional[str] = None) -> str:
    """Resolve and validate the target Gemini model identifier."""
    candidate = (
        explicit_model.strip()
        if explicit_model is not None and explicit_model.strip()
        else (
            os.environ.get("GEMINI_MODEL", "").strip()
            or (settings.gemini_model or DEFAULT_GEMINI_MODEL).strip()
            or DEFAULT_GEMINI_MODEL
        )
    )
    if candidate.startswith("models/"):
        candidate = candidate[len("models/") :]
    if not _MODEL_ID_RE.match(candidate):
        raise ProviderUpstreamError("Configured GEMINI_MODEL contains invalid characters.")
    return candidate


def _extract_response_text(payload: Dict[str, Any]) -> str:
    """Extract assistant text from a Gemini generateContent JSON payload."""
    prompt_feedback = payload.get("promptFeedback")
    if isinstance(prompt_feedback, dict) and prompt_feedback.get("blockReason"):
        reason = str(prompt_feedback["blockReason"])
        raise ProviderUpstreamError(f"Gemini blocked the prompt (reason: {reason}).")

    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ProviderUpstreamError("Gemini response did not contain any candidates.")

    first = candidates[0]
    if not isinstance(first, dict):
        raise ProviderUpstreamError("Gemini response candidate was malformed.")

    content = first.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list):
        finish_reason = first.get("finishReason")
        if finish_reason:
            raise ProviderUpstreamError(
                f"Gemini returned no text content (finishReason: {finish_reason})."
            )
        raise ProviderUpstreamError("Gemini response did not contain content parts.")

    chunks: List[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        # Skip internal thought summaries so only assistant-facing text is returned.
        if part.get("thought") is True:
            continue
        text = part.get("text")
        if isinstance(text, str) and text:
            chunks.append(text)

    combined = "\n".join(chunks).strip()
    if not combined:
        finish_reason = first.get("finishReason")
        if finish_reason:
            raise ProviderUpstreamError(
                f"Gemini returned empty assistant text (finishReason: {finish_reason})."
            )
        raise ProviderUpstreamError("Gemini response did not contain assistant text.")
    return combined


def _extract_usage(payload: Dict[str, Any]) -> TokenUsage:
    """
    Extract exact token usage from Gemini `usageMetadata`.

    Per Google's Gemini API billing rules, thinking tokens
    (`thoughtsTokenCount`) are billed as output tokens alongside
    `candidatesTokenCount`. Raises ProviderUpstreamError when metadata is
    absent rather than fabricating token counts.
    """
    usage = payload.get("usageMetadata")
    if not isinstance(usage, dict):
        raise ProviderUpstreamError("Gemini response did not include token usage metadata.")

    prompt_tokens = max(0, int(usage.get("promptTokenCount", 0) or 0))
    candidate_tokens = max(0, int(usage.get("candidatesTokenCount", 0) or 0))
    thought_tokens = max(0, int(usage.get("thoughtsTokenCount", 0) or 0))
    completion_tokens = candidate_tokens + thought_tokens
    reported_total = max(0, int(usage.get("totalTokenCount", 0) or 0))
    total_tokens = max(reported_total, prompt_tokens + completion_tokens)
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
    )


def _is_invalid_api_key_error(resp: httpx.Response) -> bool:
    """Detect Gemini HTTP 400 responses caused by an invalid API key without echoing body."""
    try:
        data = resp.json()
    except ValueError:
        return False
    err = data.get("error") if isinstance(data, dict) else None
    if not isinstance(err, dict):
        return False
    details = err.get("details")
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict) and item.get("reason") == "API_KEY_INVALID":
                return True
    msg = str(err.get("message") or "").lower()
    return "api key not valid" in msg or "api_key_invalid" in msg


class GeminiProviderAdapter:
    """Provider adapter targeting Google's official Gemini Developer REST API."""

    PROVIDER_NAME = "gemini"
    IS_MOCK = False

    def __init__(
        self,
        model: Optional[str] = None,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        client_factory: Optional[Callable[[float], httpx.Client]] = None,
    ) -> None:
        self._explicit_model = model
        self._explicit_api_key = api_key
        self._base_url = (base_url or settings.gemini_base_url).rstrip("/")
        self._timeout_seconds = timeout_seconds or settings.ai_request_timeout_seconds
        self._client_factory = client_factory

    @property
    def MODEL_NAME(self) -> str:
        return _resolve_gemini_model(self._explicit_model)

    def _get_api_key(self) -> str:
        return _resolve_gemini_api_key(self._explicit_api_key)

    def is_available(self) -> bool:
        return bool(self._get_api_key())

    def availability_reason(self) -> str:
        if self.is_available():
            return f"Google Gemini API ready (model '{self.MODEL_NAME}', credentials configured)."
        return "Google Gemini credentials are not configured."

    def generate(
        self,
        messages: List[Message],
        max_tokens: int = 256,
    ) -> tuple[Message, TokenUsage]:
        api_key = self._get_api_key()
        if not api_key:
            raise ProviderAuthError(
                "Gemini API key is not configured. Set GEMINI_API_KEY in backend environment."
            )

        target_model = self.MODEL_NAME
        system_parts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            if msg.role == Role.system:
                system_parts.append(msg.content)
            else:
                gemini_role = "model" if msg.role == Role.assistant else "user"
                contents.append(
                    {
                        "role": gemini_role,
                        "parts": [{"text": msg.content}],
                    }
                )

        body: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        if system_parts:
            body["systemInstruction"] = {
                "parts": [{"text": "\n\n".join(system_parts)}],
            }

        # Pass API key strictly via header — never in query string.
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        url = f"{self._base_url}/models/{target_model}:generateContent"

        try:
            client_cm = (
                self._client_factory(self._timeout_seconds)
                if self._client_factory is not None
                else httpx.Client(timeout=self._timeout_seconds)
            )
            with client_cm as client:
                resp = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning("gemini_timeout model=%s", target_model)
            raise ProviderTimeoutError("Google Gemini request timed out.") from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "gemini_network_error model=%s error=%s",
                target_model,
                type(exc).__name__,
            )
            raise ProviderUpstreamError("Failed to connect to Google Gemini API.") from exc

        if resp.status_code in (401, 403) or (
            resp.status_code == 400 and _is_invalid_api_key_error(resp)
        ):
            logger.warning("gemini_auth_error model=%s status=%d", target_model, resp.status_code)
            raise ProviderAuthError(
                "Google Gemini authentication failed (invalid or unauthorized GEMINI_API_KEY)."
            )
        if resp.status_code == 429:
            logger.warning("gemini_rate_limit model=%s status=%d", target_model, resp.status_code)
            raise ProviderRateLimitError("Google Gemini rate limit exceeded. Please retry later.")
        if resp.status_code == 404:
            logger.warning("gemini_model_not_found model=%s status=%d", target_model, resp.status_code)
            raise ProviderUpstreamError(
                f"Google Gemini model '{target_model}' was not found or is unsupported."
            )
        if resp.status_code >= 400:
            logger.warning("gemini_upstream_error model=%s status=%d", target_model, resp.status_code)
            raise ProviderUpstreamError(f"Google Gemini API returned HTTP {resp.status_code}.")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderUpstreamError("Google Gemini API returned invalid JSON.") from exc

        if not isinstance(payload, dict):
            raise ProviderUpstreamError("Google Gemini API returned malformed JSON payload.")

        reply_text = _extract_response_text(payload)
        usage = _extract_usage(payload)
        return Message(role=Role.assistant, content=reply_text), usage
