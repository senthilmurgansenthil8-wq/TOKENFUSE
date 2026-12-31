"""
Mock-based unit and integration tests for OpenAI, Anthropic Claude, and Mock
provider adapters. Zero live network calls or API charges are made.
"""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from app.engines.cost import CostStatus, calculate as calculate_cost
from app.gateway import ProviderError, dispatch, router, tracker
from app.gateway.types import GatewayRequest
from app.main import app
from app.models import Message, Role
from app.providers import mock as mock_provider
from app.providers.anthropic_provider import AnthropicProviderAdapter
from app.providers.base import (
    ProviderAdapter,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
)
from app.providers.openai_provider import OpenAIProviderAdapter


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)
    return lambda timeout: httpx.Client(transport=transport, timeout=timeout)


class TestProviderInterfaceAndConfig:
    def test_all_registered_providers_implement_protocol(self):
        for model_id in router.SUPPORTED_MODELS:
            provider = router.get_provider(model_id)
            assert isinstance(provider, ProviderAdapter)
            assert isinstance(provider.PROVIDER_NAME, str)
            assert isinstance(provider.MODEL_NAME, str)

    def test_mock_provider_is_marked_as_mock(self):
        assert mock_provider.IS_MOCK is True
        assert mock_provider.is_available() is True

    def test_openai_missing_key_reports_unavailable_and_raises_auth_error(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIProviderAdapter(model="gpt-4o-mini", api_key="")
        assert adapter.is_available() is False
        assert "OpenAI credentials" in adapter.availability_reason()
        with pytest.raises(ProviderAuthError):
            adapter.generate([Message(role=Role.user, content="Hello")])

    def test_anthropic_missing_key_reports_unavailable_and_raises_auth_error(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicProviderAdapter(model="claude-haiku-5-5", api_key="")
        assert adapter.is_available() is False
        assert "Anthropic credentials" in adapter.availability_reason()
        with pytest.raises(ProviderAuthError):
            adapter.generate([Message(role=Role.user, content="Hello")])

    def test_models_endpoint_exposes_only_active_models_and_pricing(self):
        client = TestClient(app)
        resp = client.get("/api/v1/models")
        assert resp.status_code == 200
        data = resp.json()
        model_ids = {m["id"] for m in data["models"]}
        assert "claude-3-5-haiku-latest" not in model_ids
        assert "claude-3-5-sonnet-latest" not in model_ids
        assert {"claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"}.issubset(model_ids)
        assert {"gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "mock-v1"}.issubset(model_ids)
        for item in data["models"]:
            assert item["pricing"] is not None


class TestOpenAIAdapter:
    def test_responses_api_success_and_usage_parsing(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["auth"] = request.headers.get("Authorization")
            captured["body"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "id": "resp_123",
                    "output_text": "Hello from OpenAI Responses API.",
                    "usage": {
                        "input_tokens": 14,
                        "output_tokens": 7,
                        "total_tokens": 21,
                    },
                },
            )

        adapter = OpenAIProviderAdapter(
            model="gpt-4o-mini",
            api_key="test-openai-key",
            base_url="https://api.openai.com/v1",
            client_factory=_mock_client_factory(handler),
        )
        msg, usage = adapter.generate(
            [
                Message(role=Role.system, content="Be concise."),
                Message(role=Role.user, content="Say hi"),
            ],
            max_tokens=64,
        )

        assert captured["url"] == "https://api.openai.com/v1/responses"
        assert captured["auth"] == "Bearer test-openai-key"
        assert captured["body"]["model"] == "gpt-4o-mini"
        assert captured["body"]["instructions"] == "Be concise."
        assert captured["body"]["max_output_tokens"] == 64
        assert msg.role == Role.assistant
        assert msg.content == "Hello from OpenAI Responses API."
        assert usage.prompt_tokens == 14
        assert usage.completion_tokens == 7
        assert usage.total_tokens == 21

    @pytest.mark.parametrize(
        "status_code,exc_type",
        [
            (401, ProviderAuthError),
            (429, ProviderRateLimitError),
            (500, ProviderUpstreamError),
        ],
    )
    def test_error_mapping_never_leaks_key(self, status_code, exc_type):
        secret = "sk-super-secret-do-not-leak"

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code, json={"error": {"message": "failed"}})

        adapter = OpenAIProviderAdapter(
            model="gpt-4o-mini",
            api_key=secret,
            client_factory=_mock_client_factory(handler),
        )
        with pytest.raises(exc_type) as exc_info:
            adapter.generate([Message(role=Role.user, content="Hi")])
        assert secret not in str(exc_info.value)

    def test_timeout_raises_provider_timeout_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        adapter = OpenAIProviderAdapter(
            model="gpt-4o-mini",
            api_key="test-key",
            client_factory=_mock_client_factory(handler),
        )
        with pytest.raises(ProviderTimeoutError):
            adapter.generate([Message(role=Role.user, content="Hi")])


class TestAnthropicAdapter:
    def test_messages_api_success_and_usage_parsing(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["api_key"] = request.headers.get("x-api-key")
            captured["version"] = request.headers.get("anthropic-version")
            captured["body"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "id": "msg_123",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Hello from Claude Messages API."}],
                    "usage": {
                        "input_tokens": 12,
                        "output_tokens": 8,
                    },
                },
            )

        adapter = AnthropicProviderAdapter(
            model="claude-haiku-5-5",
            api_key="test-anthropic-key",
            base_url="https://api.anthropic.com/v1",
            client_factory=_mock_client_factory(handler),
        )
        msg, usage = adapter.generate(
            [
                Message(role=Role.system, content="Be helpful."),
                Message(role=Role.user, content="Say hi"),
            ],
            max_tokens=128,
        )

        assert captured["url"] == "https://api.anthropic.com/v1/messages"
        assert captured["api_key"] == "test-anthropic-key"
        assert captured["version"] == "2023-06-01"
        assert captured["body"]["model"] == "claude-haiku-5-5"
        assert captured["body"]["system"] == "Be helpful."
        assert captured["body"]["max_tokens"] == 128
        assert msg.role == Role.assistant
        assert msg.content == "Hello from Claude Messages API."
        assert usage.prompt_tokens == 12
        assert usage.completion_tokens == 8
        assert usage.total_tokens == 20

    @pytest.mark.parametrize(
        "status_code,exc_type",
        [
            (401, ProviderAuthError),
            (429, ProviderRateLimitError),
            (502, ProviderUpstreamError),
        ],
    )
    def test_error_mapping_never_leaks_key(self, status_code, exc_type):
        secret = "sk-ant-super-secret-do-not-leak"

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code, json={"error": {"message": "failed"}})

        adapter = AnthropicProviderAdapter(
            model="claude-haiku-5-5",
            api_key=secret,
            client_factory=_mock_client_factory(handler),
        )
        with pytest.raises(exc_type) as exc_info:
            adapter.generate([Message(role=Role.user, content="Hi")])
        assert secret not in str(exc_info.value)


class TestGatewayTrackingAndCostIntegration:
    def test_real_provider_usage_marks_exact_tokens_and_real_cost(self, monkeypatch):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "output_text": "Tracked response.",
                    "usage": {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500},
                },
            )

        fake_adapter = OpenAIProviderAdapter(
            model="gpt-4o-mini",
            api_key="test-key",
            client_factory=_mock_client_factory(handler),
        )
        monkeypatch.setitem(router._PROVIDER_MAP, "gpt-4o-mini", fake_adapter)
        tracker.store.clear()

        gw_resp = dispatch(
            GatewayRequest(
                request_id="req-openai-cost-1",
                model="gpt-4o-mini",
                messages=[Message(role=Role.user, content="Test")],
                max_tokens=64,
            )
        )
        assert gw_resp.provider_name == "openai"
        assert gw_resp.model_name == "gpt-4o-mini"
        assert gw_resp.usage.total_tokens == 1500

        rec = tracker.store.last()
        assert rec is not None
        assert rec.tokens_are_estimated is False

        cost = calculate_cost(
            prompt_tokens=rec.prompt_tokens,
            completion_tokens=rec.completion_tokens,
            model=rec.model,
            provider=rec.provider,
            tokens_are_estimated=rec.tokens_are_estimated,
        )
        assert cost.status == CostStatus.OK
        assert cost.total_cost > Decimal("0")

    def test_chat_endpoint_marks_real_provider_usage_not_estimated(self, monkeypatch):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "msg_test",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Claude Haiku 5.5 OK"}],
                    "usage": {"input_tokens": 500, "output_tokens": 200},
                },
            )

        fake_adapter = AnthropicProviderAdapter(
            model="claude-haiku-5-5",
            api_key="test-key",
            client_factory=_mock_client_factory(handler),
        )
        monkeypatch.setitem(router._PROVIDER_MAP, "claude-haiku-5-5", fake_adapter)
        client = TestClient(app)
        resp = client.post(
            "/api/v1/chat",
            json={
                "model": "claude-haiku-5-5",
                "messages": [{"role": "user", "content": "Hi"}],
                "max_tokens": 32,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["tokens_are_estimated"] is False
        assert body["usage"] == {"prompt_tokens": 500, "completion_tokens": 200, "total_tokens": 700}
        assert body["estimated_usage"] == body["usage"]

    def test_unconfigured_provider_returns_401_via_chat_endpoint(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        client = TestClient(app)
        resp = client.post(
            "/api/v1/chat",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "Hello"}],
                "max_tokens": 32,
            },
        )
        assert resp.status_code == 401
        assert "OPENAI_API_KEY" in resp.json()["detail"]
