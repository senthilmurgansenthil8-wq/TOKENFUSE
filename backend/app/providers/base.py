"""
Common AI provider adapter interface and error hierarchy for TOKENFUSE.

All provider adapters (OpenAI, Anthropic Claude, mock) implement the
ProviderAdapter protocol so the gateway can route, meter, and handle
errors uniformly without leaking provider-specific details or secrets.
"""

from __future__ import annotations

from typing import List, Protocol, runtime_checkable

from app.models import Message, TokenUsage


class ProviderAdapterError(Exception):
    """Base error raised by AI provider adapters."""

    status_code: int = 502


class ProviderAuthError(ProviderAdapterError):
    """Raised when provider API credentials are missing or rejected."""

    status_code: int = 401


class ProviderRateLimitError(ProviderAdapterError):
    """Raised when the upstream provider returns a rate-limit response."""

    status_code: int = 429


class ProviderTimeoutError(ProviderAdapterError):
    """Raised when a provider request exceeds the configured timeout."""

    status_code: int = 504


class ProviderUpstreamError(ProviderAdapterError):
    """Raised when the upstream provider returns an unexpected error."""

    status_code: int = 502


@runtime_checkable
class ProviderAdapter(Protocol):
    """Common interface implemented by all TOKENFUSE AI provider adapters."""

    PROVIDER_NAME: str
    MODEL_NAME: str
    IS_MOCK: bool

    def is_available(self) -> bool:
        """Return True if the provider is configured and ready for requests."""
        ...

    def availability_reason(self) -> str:
        """Human-readable status explaining availability or missing config."""
        ...

    def generate(
        self,
        messages: List[Message],
        max_tokens: int = 256,
    ) -> tuple[Message, TokenUsage]:
        """Execute a chat completion and return (assistant_message, token_usage)."""
        ...
