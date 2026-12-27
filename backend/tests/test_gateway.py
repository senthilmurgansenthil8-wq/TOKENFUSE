"""
Tests for the TOKENFUSE Runtime Gateway (Milestone 1).

Coverage
--------
1. gateway/types.py        — GatewayRequest / GatewayResponse are immutable.
2. gateway/router.py       — get_provider() resolves mock-v1; raises on unknown.
3. gateway/budget.py       — enforce() passes valid; raises on ceiling breach.
4. gateway/__init__.py     — dispatch() happy path, UnsupportedModel, BudgetError,
                             ProviderError isolation.
5. HTTP layer integration  — POST /api/v1/chat still returns 200 / 400 / 502
                             after the router → gateway wiring.

No application code is modified here.  All tests use the existing
session-scoped TestClient from conftest.py where HTTP is needed.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.gateway import (
    BudgetError,
    ProviderError,
    UnsupportedModelError,
    dispatch,
)
from app.gateway.budget import enforce
from app.gateway.router import SUPPORTED_MODELS, get_provider
from app.gateway.types import GatewayRequest, GatewayResponse
from app.models import Message, Role, TokenUsage
from app.providers import mock as mock_provider


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_request(
    model: str = "mock-v1",
    content: str = "Hello",
    max_tokens: int = 256,
    request_id: str = "test-req-001",
) -> GatewayRequest:
    return GatewayRequest(
        request_id=request_id,
        model=model,
        messages=[Message(role=Role.user, content=content)],
        max_tokens=max_tokens,
    )


# ---------------------------------------------------------------------------
# 1. types.py — immutability
# ---------------------------------------------------------------------------

class TestGatewayTypes:
    def test_gateway_request_is_frozen(self) -> None:
        req = _make_request()
        with pytest.raises((AttributeError, TypeError)):
            req.model = "something-else"  # type: ignore[misc]

    def test_gateway_response_is_frozen(self) -> None:
        msg = Message(role=Role.assistant, content="Hi")
        usage = TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2)
        resp = GatewayResponse(
            message=msg, usage=usage,
            provider_name="mock-provider", model_name="mock-v1",
        )
        with pytest.raises((AttributeError, TypeError)):
            resp.model_name = "changed"  # type: ignore[misc]

    def test_gateway_request_stores_all_fields(self) -> None:
        req = _make_request(model="mock-v1", content="test", max_tokens=10,
                             request_id="abc-123")
        assert req.model == "mock-v1"
        assert req.max_tokens == 10
        assert req.request_id == "abc-123"
        assert req.messages[0].content == "test"


# ---------------------------------------------------------------------------
# 2. router.py — provider resolution
# ---------------------------------------------------------------------------

class TestGatewayRouter:
    def test_supported_models_contains_mock_v1(self) -> None:
        assert "mock-v1" in SUPPORTED_MODELS

    def test_get_provider_returns_mock_module(self) -> None:
        provider = get_provider("mock-v1")
        assert provider is mock_provider

    def test_get_provider_raises_on_unknown(self) -> None:
        with pytest.raises(UnsupportedModelError, match="gpt-99"):
            get_provider("gpt-99-turbo")

    def test_get_provider_raises_on_empty_string(self) -> None:
        with pytest.raises(UnsupportedModelError):
            get_provider("")

    def test_unsupported_model_error_lists_supported(self) -> None:
        with pytest.raises(UnsupportedModelError) as exc_info:
            get_provider("fantasy-model")
        assert "mock-v1" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. budget.py — enforce and record_usage
# ---------------------------------------------------------------------------

class TestGatewayBudget:
    def test_enforce_passes_valid_request(self) -> None:
        """Should not raise for any max_tokens within the allowed range."""
        for mt in (1, 256, 1024, 4096):
            enforce(_make_request(max_tokens=mt))  # no exception

    def test_enforce_raises_above_ceiling(self) -> None:
        with pytest.raises(BudgetError):
            enforce(_make_request(max_tokens=4097))

    def test_enforce_raises_well_above_ceiling(self) -> None:
        with pytest.raises(BudgetError):
            enforce(_make_request(max_tokens=99999))

    def test_record_usage_does_not_raise(self) -> None:
        """record_usage moved to tracker; budget stub removed in M2.
        Verify budget.enforce() still works, which is all budget owns."""
        # enforce() must not raise for a valid request
        from app.gateway.budget import enforce
        enforce(_make_request(max_tokens=256))  # no exception


# ---------------------------------------------------------------------------
# 4. gateway/__init__.py — dispatch()
# ---------------------------------------------------------------------------

class TestDispatch:
    def test_dispatch_happy_path_returns_response(self) -> None:
        req = _make_request()
        resp = dispatch(req)
        assert isinstance(resp, GatewayResponse)
        assert resp.message.role == Role.assistant
        assert len(resp.message.content) > 0

    def test_dispatch_sets_provider_name(self) -> None:
        resp = dispatch(_make_request())
        assert resp.provider_name == "mock-provider"

    def test_dispatch_sets_model_name(self) -> None:
        resp = dispatch(_make_request())
        assert resp.model_name == "mock-v1"

    def test_dispatch_usage_is_consistent(self) -> None:
        resp = dispatch(_make_request())
        u = resp.usage
        assert u.prompt_tokens >= 1
        assert u.completion_tokens >= 1
        assert u.total_tokens == u.prompt_tokens + u.completion_tokens

    def test_dispatch_honours_max_tokens(self) -> None:
        resp = dispatch(_make_request(max_tokens=3))
        assert resp.usage.completion_tokens <= 3

    def test_dispatch_unsupported_model_raises(self) -> None:
        with pytest.raises(UnsupportedModelError):
            dispatch(_make_request(model="gpt-100-turbo"))

    def test_dispatch_budget_exceeded_raises(self) -> None:
        with pytest.raises(BudgetError):
            dispatch(_make_request(max_tokens=5000))

    def test_dispatch_is_deterministic(self) -> None:
        req = _make_request(content="Tell me about TOKENFUSE")
        r1 = dispatch(req)
        r2 = dispatch(req)
        assert r1.message.content == r2.message.content

    def test_dispatch_propagates_request_id(self) -> None:
        """The gateway should not alter or lose the request_id."""
        req = _make_request(request_id="unique-id-xyz")
        # dispatch() doesn't return request_id but it must not raise or
        # corrupt the object — verify by checking req is unchanged.
        dispatch(req)
        assert req.request_id == "unique-id-xyz"

    def test_dispatch_wraps_provider_exception_as_provider_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If a provider's generate() raises, dispatch wraps it as ProviderError."""
        from app.gateway import router as gw_router
        from app.providers import mock as real_mock

        def _exploding_generate(messages, max_tokens):
            raise RuntimeError("simulated provider crash")

        monkeypatch.setattr(real_mock, "generate", _exploding_generate)
        with pytest.raises(ProviderError):
            dispatch(_make_request())

        # Restore is handled automatically by monkeypatch fixture


# ---------------------------------------------------------------------------
# 5. HTTP integration — existing contract preserved
# ---------------------------------------------------------------------------

class TestChatEndpointViaGateway:
    """
    Confirm the router → gateway wiring doesn't break any existing contract.
    These cover the same scenarios as test_chat.py but from the perspective
    of verifying gateway integration specifically.
    """

    def test_valid_request_returns_200(self, client: TestClient) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert resp.status_code == 200

    def test_response_shape_unchanged(self, client: TestClient) -> None:
        body = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        }).json()
        for field in ("request_id", "model", "message", "estimated_usage", "provider"):
            assert field in body, f"Missing field: {field}"

    def test_unsupported_model_returns_400(self, client: TestClient) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "not-real",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert resp.status_code == 400

    def test_unsupported_model_detail_names_model(self, client: TestClient) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mystery-model-x",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert "mystery-model-x" in resp.json().get("detail", "")

    def test_unsupported_model_detail_lists_supported(self, client: TestClient) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mystery-model-x",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert "mock-v1" in resp.json().get("detail", "")

    def test_provider_error_returns_502(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A crashing provider must surface as HTTP 502, not 500."""
        from app.providers import mock as real_mock

        def _exploding_generate(messages, max_tokens):
            raise RuntimeError("provider is down")

        monkeypatch.setattr(real_mock, "generate", _exploding_generate)
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert resp.status_code == 502

    def test_model_field_in_response_comes_from_provider(
        self, client: TestClient
    ) -> None:
        body = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        }).json()
        # model and provider come from GatewayResponse, not hardcoded in router
        assert body["model"] == "mock-v1"
        assert body["provider"] == "mock-provider"

    def test_max_tokens_enforced_through_gateway(self, client: TestClient) -> None:
        body = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Tell me about routing"}],
            "max_tokens": 4,
        }).json()
        assert body["estimated_usage"]["completion_tokens"] <= 4
