"""
Hardening tests for the TOKENFUSE backend.

Covers:
1. logging_config.py  – CredentialRedactingFilter scrubs secrets.
2. app/main.py        – lifespan context manager runs without warnings.
3. routers/chat.py    – unsupported model → HTTP 400 (no silent fallback).
4. providers/mock.py  – max_tokens is enforced via whitespace truncation.
"""

from __future__ import annotations

import logging
import re
import warnings

import pytest
from fastapi.testclient import TestClient

from app.logging_config import CredentialRedactingFilter, _redact
from app.main import app
from app.models import Message, Role
from app.providers import mock as mock_provider


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_messages(*texts: str) -> list[Message]:
    """Build a minimal message list ending with a user turn."""
    msgs = []
    for i, text in enumerate(texts):
        role = Role.user if i % 2 == 0 else Role.assistant
        msgs.append(Message(role=role, content=text))
    # Ensure last message is user
    if msgs and msgs[-1].role != Role.user:
        msgs.append(Message(role=Role.user, content="continue"))
    return msgs


# ---------------------------------------------------------------------------
# 1. CredentialRedactingFilter
# ---------------------------------------------------------------------------

class TestCredentialRedaction:
    """Unit tests for _redact() and CredentialRedactingFilter."""

    @pytest.mark.parametrize("secret", [
        "Authorization: Bearer sk-abc123XYZ",
        "Bearer eyJhbGciOiJSUzI1NiJ9.payload.sig",
        "password=hunter2",
        "password: super_secret!",
        "api_key=AKIAIOSFODNN7EXAMPLE",
        "apikey=my-prod-key",
        "secret=s3cr3tV4lue",
        "secret_key=s3cr3tV4lue",
        "token=tok_live_abc123",
    ])
    def test_redact_removes_secret(self, secret: str) -> None:
        result = _redact(secret)
        assert "[REDACTED]" in result, f"Expected redaction in: {result!r}"

    @pytest.mark.parametrize("safe", [
        "model=mock-v1",
        "request_id=abc-123",
        "total_tokens=42",
        "elapsed_ms=12.3",
    ])
    def test_redact_preserves_safe_values(self, safe: str) -> None:
        result = _redact(safe)
        assert result == safe, f"Safe string was mutated: {result!r}"

    def test_filter_redacts_msg(self) -> None:
        filt = CredentialRedactingFilter()
        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="Authorization: Bearer tok_secret", args=(), exc_info=None,
        )
        filt.filter(record)
        assert "[REDACTED]" in record.msg
        assert "tok_secret" not in record.msg

    def test_filter_redacts_args(self) -> None:
        filt = CredentialRedactingFilter()
        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="key=%s",
            args=("password=hunter2",),
            exc_info=None,
        )
        filt.filter(record)
        assert all("hunter2" not in str(a) for a in record.args)

    def test_filter_redacts_exception_traceback(self) -> None:
        filt = CredentialRedactingFilter()
        try:
            raise ValueError("Connection failed: password=s3cret token=abc")
        except ValueError:
            import sys
            exc_info = sys.exc_info()

        record = logging.LogRecord(
            name="test", level=logging.ERROR, pathname="", lineno=0,
            msg="something went wrong", args=(), exc_info=exc_info,
        )
        filt.filter(record)
        # exc_info is cleared after formatting
        assert record.exc_info is None
        # exc_text holds the redacted traceback
        assert record.exc_text is not None
        assert "s3cret" not in record.exc_text
        assert "abc" not in record.exc_text or "[REDACTED]" in record.exc_text

    def test_no_double_redaction(self) -> None:
        """Running _redact twice must not corrupt the placeholder."""
        text = "Bearer sk-secret123"
        once = _redact(text)
        twice = _redact(once)
        assert once == twice


# ---------------------------------------------------------------------------
# 2. Lifespan – no DeprecationWarning for on_event
# ---------------------------------------------------------------------------

class TestLifespan:
    def test_no_on_event_deprecation_warning(self) -> None:
        """
        The app must not emit a DeprecationWarning about @app.on_event.
        We catch all warnings during a TestClient context manager open/close.
        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with TestClient(app):
                pass

        on_event_warnings = [
            w for w in caught
            if issubclass(w.category, DeprecationWarning)
            and "on_event" in str(w.message).lower()
        ]
        assert on_event_warnings == [], (
            f"Unexpected on_event DeprecationWarning(s): {on_event_warnings}"
        )

    def test_app_starts_and_health_ok(self, client: TestClient) -> None:
        """Sanity check: the app boots and /health responds."""
        resp = client.get("/health")
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 3. Unsupported model → HTTP 400
# ---------------------------------------------------------------------------

class TestUnsupportedModel:
    def test_unknown_model_returns_400(self, client: TestClient) -> None:
        payload = {
            "model": "gpt-99-turbo",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        resp = client.post("/api/v1/chat", json=payload)
        assert resp.status_code == 400

    def test_unknown_model_error_mentions_model(self, client: TestClient) -> None:
        payload = {
            "model": "not-a-real-model",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        resp = client.post("/api/v1/chat", json=payload)
        body = resp.json()
        assert "not-a-real-model" in body.get("detail", "")

    def test_unknown_model_no_fallback_response(self, client: TestClient) -> None:
        """The response must NOT contain a ChatResponse body on 400."""
        payload = {
            "model": "fantasy-model-x",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        resp = client.post("/api/v1/chat", json=payload)
        assert resp.status_code == 400
        body = resp.json()
        # A ChatResponse would have 'message' and 'estimated_usage'
        assert "message" not in body
        assert "estimated_usage" not in body

    def test_supported_model_still_works(self, client: TestClient) -> None:
        payload = {
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        resp = client.post("/api/v1/chat", json=payload)
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 4. max_tokens enforcement in mock provider
# ---------------------------------------------------------------------------

class TestMaxTokensEnforcement:
    def test_reply_does_not_exceed_max_tokens(self) -> None:
        """completion_tokens must be ≤ max_tokens for any canned reply."""
        messages = _make_messages("Tell me about TOKENFUSE")
        # Use a tight budget that is definitely smaller than the full reply
        max_tokens = 5
        _, usage = mock_provider.generate(messages, max_tokens=max_tokens)
        assert usage.completion_tokens <= max_tokens, (
            f"completion_tokens={usage.completion_tokens} exceeds max_tokens={max_tokens}"
        )

    def test_reply_word_count_does_not_exceed_max_tokens(self) -> None:
        """Word count of the returned content must be ≤ max_tokens."""
        messages = _make_messages("What is token optimisation?")
        max_tokens = 8
        assistant_msg, _ = mock_provider.generate(messages, max_tokens=max_tokens)
        word_count = len(assistant_msg.content.split())
        assert word_count <= max_tokens, (
            f"Reply has {word_count} words, expected ≤ {max_tokens}"
        )

    def test_large_max_tokens_returns_full_reply(self) -> None:
        """With a generous budget the full canned reply must be returned."""
        messages = _make_messages("Explain the gateway architecture")
        # All canned replies are well under 256 words
        assistant_msg, usage = mock_provider.generate(messages, max_tokens=256)
        word_count = len(assistant_msg.content.split())
        assert word_count > 1, "Expected a non-trivial reply with large max_tokens"
        assert usage.completion_tokens == word_count

    def test_max_tokens_one_returns_single_word(self) -> None:
        """Edge case: max_tokens=1 must return exactly one word."""
        messages = _make_messages("hi")
        assistant_msg, usage = mock_provider.generate(messages, max_tokens=1)
        assert len(assistant_msg.content.split()) == 1
        assert usage.completion_tokens == 1

    @pytest.mark.parametrize("budget", [3, 10, 20, 50])
    def test_various_budgets_respected(self, budget: int) -> None:
        messages = _make_messages("token budget test message")
        _, usage = mock_provider.generate(messages, max_tokens=budget)
        assert usage.completion_tokens <= budget
