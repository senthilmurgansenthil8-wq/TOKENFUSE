"""
Unit and integration tests for the Ollama zero-API-cost AI provider adapter.
Uses mocked HTTP transports — never requires a running Ollama server or paid APIs.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.gateway import router as gw_router, tracker
from app.main import app
from app.models import Message, Role
from app.providers.base import ProviderTimeoutError, ProviderUpstreamError
from app.providers.ollama_provider import OllamaProviderAdapter
from app.security.auth import issue_dev_token
from app.security.middleware import rate_limiter


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)
    return lambda timeout: httpx.Client(transport=transport, timeout=timeout)


class TestOllamaProviderAdapter:
    def test_availability_reflects_ollama_base_url(self, monkeypatch):
        monkeypatch.setattr(settings, "ollama_base_url", "")
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        adapter = OllamaProviderAdapter()
        assert adapter.PROVIDER_NAME == "ollama"
        assert adapter.IS_MOCK is False
        assert adapter.is_available() is False
        assert "OLLAMA_BASE_URL" in adapter.availability_reason()

        monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
        assert adapter.is_available() is True

    def test_generate_success_parses_openai_compatible_response_and_usage(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-ollama-1",
                    "model": "qwen2.5-coder",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Hello from local Ollama!"},
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                },
            )

        adapter = OllamaProviderAdapter(
            model="qwen2.5-coder",
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(handler),
        )
        reply, usage = adapter.generate([Message(role=Role.user, content="Hi")], max_tokens=128)
        assert captured["url"] == "http://127.0.0.1:11434/v1/chat/completions"
        assert captured["body"]["model"] == "qwen2.5-coder"
        assert reply.content == "Hello from local Ollama!"
        assert usage.prompt_tokens == 11
        assert usage.completion_tokens == 7
        assert usage.total_tokens == 18

    def test_unavailable_timeout_and_missing_model_errors(self):
        def connect_error(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")

        adapter_down = OllamaProviderAdapter(
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(connect_error),
        )
        with pytest.raises(ProviderUpstreamError, match="unavailable"):
            adapter_down.generate([Message(role=Role.user, content="Hi")])

        def timeout_error(_request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Timed out")

        adapter_timeout = OllamaProviderAdapter(
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(timeout_error),
        )
        with pytest.raises(ProviderTimeoutError, match="timed out"):
            adapter_timeout.generate([Message(role=Role.user, content="Hi")])

        def not_found(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"error": "model not found"})

        adapter_404 = OllamaProviderAdapter(
            model="missing-model",
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(not_found),
        )
        with pytest.raises(ProviderUpstreamError, match="ollama pull missing-model"):
            adapter_404.generate([Message(role=Role.user, content="Hi")])

    def test_context_length_oom_and_estimated_usage_fallback(self):
        def ctx_error(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text="prompt exceeds context length")

        adapter_ctx = OllamaProviderAdapter(
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(ctx_error),
        )
        with pytest.raises(ProviderUpstreamError, match="context window"):
            adapter_ctx.generate([Message(role=Role.user, content="Long prompt")])

        def oom_error(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="model requires more system memory (out of memory)")

        adapter_oom = OllamaProviderAdapter(
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(oom_error),
        )
        with pytest.raises(ProviderUpstreamError, match="Insufficient memory"):
            adapter_oom.generate([Message(role=Role.user, content="Hi")])

        def no_usage_ok(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": "Estimated reply text"}}]},
            )

        adapter_est = OllamaProviderAdapter(
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(no_usage_ok),
        )
        reply, usage = adapter_est.generate([Message(role=Role.user, content="Hello world")])
        assert reply.content == "Estimated reply text"
        assert adapter_est.last_usage_was_estimated is True
        assert usage.total_tokens > 0


class TestOllamaGatewayAndAgentIntegration:
    def test_models_catalog_and_chat_error_when_unconfigured(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        monkeypatch.setattr(settings, "ollama_base_url", "")
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        rate_limiter.clear()

        with TestClient(app) as client:
            catalog = client.get("/api/v1/models").json()
            ollama_entry = next(m for m in catalog["models"] if m["id"] == "ollama-local")
            assert ollama_entry["provider"] == "ollama"
            assert ollama_entry["is_mock"] is False
            assert ollama_entry["available"] is False

            # Never falls back to mock-v1 when unconfigured
            resp = client.post(
                "/api/v1/chat",
                json={"model": "ollama-local", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert resp.status_code == 502
            assert "OLLAMA_BASE_URL" in resp.json()["detail"]

    def test_chat_and_agent_execution_with_user_isolation(self, monkeypatch):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "Local Ollama answer"}}],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14},
                },
            )

        mock_adapter = OllamaProviderAdapter(
            model="llama3.2",
            base_url="http://127.0.0.1:11434",
            client_factory=_mock_client_factory(handler),
        )
        monkeypatch.setitem(gw_router._PROVIDER_MAP, "ollama-local", mock_adapter)
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "dev")
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        tok_a = issue_dev_token(user_id="user-a", username="alice")
        tok_b = issue_dev_token(user_id="user-b", username="bob")

        with TestClient(app) as client:
            chat_resp = client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"model": "ollama-local", "messages": [{"role": "user", "content": "Hello"}]},
            )
            assert chat_resp.status_code == 200
            chat_data = chat_resp.json()
            assert chat_data["provider"] == "ollama"
            assert chat_data["tokens_are_estimated"] is False
            assert chat_data["message"]["content"] == "Local Ollama answer"

            agent_resp = client.post(
                "/api/v1/agent/runs",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"task": "Summarize local architecture", "model": "ollama-local"},
            )
            assert agent_resp.status_code == 200
            agent_data = agent_resp.json()
            assert agent_data["status"] == "completed"
            assert agent_data["progress"] == 1.0
            assert "Local Ollama answer" in agent_data["outputs"]

            # User B cannot see User A's Ollama usage or agent runs
            assert client.get("/api/v1/usage", headers={"Authorization": f"Bearer {tok_b}"}).json()["total"] == 0
            assert client.get("/api/v1/agent/runs", headers={"Authorization": f"Bearer {tok_b}"}).json()["total"] == 0
