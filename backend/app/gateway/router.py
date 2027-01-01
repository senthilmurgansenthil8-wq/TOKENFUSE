"""
Provider routing table for the TOKENFUSE Runtime Gateway.

The router maps a logical model name to its provider module and validates
that the requested model is supported before any provider code runs.

Adding a real provider in a future milestone means:
1. Implement the provider module with PROVIDER_NAME, MODEL_NAME, generate().
2. Add an entry to _PROVIDER_MAP.
3. Add the model name to _SUPPORTED_MODELS (derived automatically below).
No other file needs to change.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any, Dict, FrozenSet

from app.providers import mock as _mock
from app.providers.anthropic_provider import ANTHROPIC_MODELS, AnthropicProviderAdapter
from app.providers.gemini_provider import (
    GEMINI_LOGICAL_DEFAULT,
    GEMINI_MODELS,
    GeminiProviderAdapter,
)
from app.providers.ollama_provider import OLLAMA_LOGICAL_MODEL, OllamaProviderAdapter
from app.providers.openai_provider import OPENAI_MODELS, OpenAIProviderAdapter
from app.logging_config import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Provider registry
# Map: logical model name → provider module or adapter instance.
# A provider must expose:
#   PROVIDER_NAME: str
#   MODEL_NAME:    str
#   generate(messages, max_tokens) -> tuple[Message, TokenUsage]
# ---------------------------------------------------------------------------

_PROVIDER_MAP: Dict[str, Any] = {
    "mock-v1": _mock,
    OLLAMA_LOGICAL_MODEL: OllamaProviderAdapter(),
    GEMINI_LOGICAL_DEFAULT: GeminiProviderAdapter(),
    **{m: OpenAIProviderAdapter(model=m) for m in OPENAI_MODELS},
    **{m: AnthropicProviderAdapter(model=m) for m in ANTHROPIC_MODELS},
    **{m: GeminiProviderAdapter(model=m) for m in GEMINI_MODELS},
}

# Derived automatically — single source of truth.
SUPPORTED_MODELS: FrozenSet[str] = frozenset(_PROVIDER_MAP.keys())


class UnsupportedModelError(Exception):
    """Raised when the requested model is not in the provider registry."""


def get_provider(model: str) -> Any:
    """
    Return the provider module for *model*.

    Raises
    ------
    UnsupportedModelError
        If the model is not registered.
    """
    provider = _PROVIDER_MAP.get(model)
    if provider is None:
        logger.warning("unsupported_model=%s supported=%s", model, sorted(SUPPORTED_MODELS))
        raise UnsupportedModelError(
            f"Model '{model}' is not supported. "
            f"Supported models: {sorted(SUPPORTED_MODELS)}"
        )
    return provider
