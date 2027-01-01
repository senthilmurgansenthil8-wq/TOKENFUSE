"""
Ollama local AI provider adapter for TOKENFUSE (Zero-API-Cost).

Uses Ollama's OpenAI-compatible chat completions endpoint (`POST /v1/chat/completions`),
configured via `OLLAMA_BASE_URL` and `OLLAMA_MODEL`, tuned for 16 GB RAM laptops.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Callable, Dict, List, Optional

import httpx

from app.config import settings
from app.logging_config import get_logger
from app.models import Message, Role, TokenUsage
from app.providers.base import (
    ProviderTimeoutError,
    ProviderUpstreamError,
)

logger = get_logger(__name__)

OLLAMA_LOGICAL_MODEL = "ollama-local"

_concurrency_lock = threading.Lock()
_concurrency_sem: Optional[threading.BoundedSemaphore] = None
_concurrency_limit: int = 0


def _get_concurrency_semaphore() -> threading.BoundedSemaphore:
    global _concurrency_sem, _concurrency_limit
    limit = max(1, int(getattr(settings, "ollama_max_concurrent_requests", 1) or 1))
    with _concurrency_lock:
        if _concurrency_sem is None or _concurrency_limit != limit:
            _concurrency_sem = threading.BoundedSemaphore(limit)
            _concurrency_limit = limit
        return _concurrency_sem


def _normalize_ollama_v1_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/v1"):
        return cleaned
    return f"{cleaned}/v1"


def _resolve_ollama_base_url(explicit_url: Optional[str] = None) -> str:
    if explicit_url is not None:
        return _normalize_ollama_v1_url(explicit_url)
    env_url = os.environ.get("OLLAMA_BASE_URL", "").strip()
    if env_url:
        return _normalize_ollama_v1_url(env_url)
    return _normalize_ollama_v1_url(settings.ollama_base_url)


def _resolve_ollama_model(explicit_model: Optional[str] = None) -> str:
    if explicit_model is not None and explicit_model.strip():
        return explicit_model.strip()
    env_model = os.environ.get("OLLAMA_MODEL", "").strip()
    if env_model:
        return env_model
    return (settings.ollama_model or "llama3.2").strip() or "llama3.2"


def _extract_response_text(payload: Dict[str, Any]) -> str:
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            msg = first.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), str) and msg["content"].strip():
                return msg["content"].strip()
    message_obj = payload.get("message")
    if isinstance(message_obj, dict) and isinstance(message_obj.get("content"), str) and message_obj["content"].strip():
        return message_obj["content"].strip()
    raise ProviderUpstreamError("Ollama response did not contain assistant text.")


def _estimate_tokens(text: str) -> int:
    words = len(text.split())
    return max(1, int(round(words * 1.3))) if words else 0


def _extract_usage(
    payload: Dict[str, Any],
    *,
    messages: List[Message],
    reply_text: str,
) -> tuple[TokenUsage, bool]:
    """Return (TokenUsage, tokens_are_estimated)."""
    usage = payload.get("usage")
    if isinstance(usage, dict) and (
        "prompt_tokens" in usage or "completion_tokens" in usage or "total_tokens" in usage
    ):
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        total_tokens = int(usage.get("total_tokens", prompt_tokens + completion_tokens) or 0)
        return (
            TokenUsage(
                prompt_tokens=max(0, prompt_tokens),
                completion_tokens=max(0, completion_tokens),
                total_tokens=max(0, total_tokens),
            ),
            False,
        )

    if "prompt_eval_count" in payload or "eval_count" in payload:
        prompt_tokens = int(payload.get("prompt_eval_count", 0) or 0)
        completion_tokens = int(payload.get("eval_count", 0) or 0)
        return (
            TokenUsage(
                prompt_tokens=max(0, prompt_tokens),
                completion_tokens=max(0, completion_tokens),
                total_tokens=max(0, prompt_tokens + completion_tokens),
            ),
            False,
        )

    est_prompt = sum(_estimate_tokens(m.content) for m in messages)
    est_completion = _estimate_tokens(reply_text)
    return (
        TokenUsage(
            prompt_tokens=est_prompt,
            completion_tokens=est_completion,
            total_tokens=est_prompt + est_completion,
        ),
        True,
    )


def _classify_ollama_http_error(status_code: int, body_text: str, model_name: str) -> ProviderUpstreamError:
    lowered = (body_text or "").lower()
    if status_code == 404:
        return ProviderUpstreamError(
            f"Ollama model '{model_name}' was not found. Pull it locally with `ollama pull {model_name}`."
        )
    if any(k in lowered for k in ("context length", "context window", "too long", "exceeds")):
        return ProviderUpstreamError(
            f"Prompt exceeded Ollama context window (OLLAMA_NUM_CTX={settings.ollama_num_ctx}). Shorten the prompt."
        )
    if any(k in lowered for k in ("out of memory", "not enough memory", "insufficient memory", "cuda", "oom")):
        return ProviderUpstreamError(
            f"Insufficient memory to run '{model_name}' on this machine. Try a smaller model or close memory-heavy apps."
        )
    return ProviderUpstreamError(f"Ollama server returned HTTP {status_code}.")


class OllamaProviderAdapter:
    """Provider adapter targeting a local Ollama server via its OpenAI-compatible API."""

    PROVIDER_NAME = "ollama"
    IS_MOCK = False

    def __init__(
        self,
        model: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        client_factory: Optional[Callable[[float], httpx.Client]] = None,
    ) -> None:
        self._explicit_model = model
        self._explicit_base_url = base_url
        self._timeout_seconds = timeout_seconds or getattr(
            settings, "ollama_timeout_seconds", settings.ai_request_timeout_seconds
        )
        self._client_factory = client_factory
        self._tls = threading.local()

    @property
    def last_usage_was_estimated(self) -> bool:
        return bool(getattr(self._tls, "last_usage_was_estimated", False))

    @last_usage_was_estimated.setter
    def last_usage_was_estimated(self, value: bool) -> None:
        self._tls.last_usage_was_estimated = bool(value)

    @property
    def MODEL_NAME(self) -> str:
        return _resolve_ollama_model(self._explicit_model)

    def _get_base_url(self) -> str:
        return _resolve_ollama_base_url(self._explicit_base_url)

    def is_available(self) -> bool:
        return bool(self._get_base_url())

    def availability_reason(self) -> str:
        base_url = self._get_base_url()
        if base_url:
            return f"Ollama local model '{self.MODEL_NAME}' configured (0 external API cost)."
        return "Ollama is not configured. Set OLLAMA_BASE_URL for local inference."

    def generate(
        self,
        messages: List[Message],
        max_tokens: int = 256,
    ) -> tuple[Message, TokenUsage]:
        base_url = self._get_base_url()
        if not base_url:
            raise ProviderUpstreamError(
                "Ollama is not configured. Set OLLAMA_BASE_URL (e.g. http://127.0.0.1:11434/v1) to use local models."
            )

        target_model = self.MODEL_NAME
        body: Dict[str, Any] = {
            "model": target_model,
            "messages": [{"role": m.role.value, "content": m.content} for m in messages],
            "max_tokens": max_tokens,
            "stream": False,
            "keep_alive": getattr(settings, "ollama_keep_alive", "5m"),
            "options": {"num_ctx": max(512, int(getattr(settings, "ollama_num_ctx", 4096) or 4096))},
        }

        url = f"{base_url}/chat/completions"
        sem = _get_concurrency_semaphore()
        acquired = sem.acquire(timeout=self._timeout_seconds)
        if not acquired:
            raise ProviderTimeoutError(
                "Ollama local inference queue timed out waiting for an active request to finish."
            )

        try:
            try:
                client_cm = (
                    self._client_factory(self._timeout_seconds)
                    if self._client_factory is not None
                    else httpx.Client(timeout=self._timeout_seconds)
                )
                with client_cm as client:
                    resp = client.post(url, json=body, headers={"Content-Type": "application/json"})
            except httpx.TimeoutException as exc:
                logger.warning("ollama_timeout model=%s", target_model)
                raise ProviderTimeoutError(
                    "Ollama request timed out. Ensure the local Ollama server is running."
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning("ollama_network_error model=%s error=%s", target_model, type(exc).__name__)
                raise ProviderUpstreamError(
                    "Ollama server is unavailable. Start Ollama locally (ollama serve) and verify OLLAMA_BASE_URL."
                ) from exc
        finally:
            sem.release()

        if resp.status_code >= 400:
            logger.warning("ollama_upstream_error model=%s status=%d", target_model, resp.status_code)
            raise _classify_ollama_http_error(resp.status_code, resp.text, target_model)

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderUpstreamError("Ollama server returned invalid JSON.") from exc

        reply_text = _extract_response_text(payload)
        usage, estimated = _extract_usage(payload, messages=messages, reply_text=reply_text)
        self.last_usage_was_estimated = estimated
        return Message(role=Role.assistant, content=reply_text), usage
