"""
Mock-based unit and gateway integration tests for Google GeminiProviderAdapter.
Zero live network calls, real API keys, or charges are required.
"""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.engines.cost import CostStatus, calculate as calculate_cost
from app.gateway import ProviderError, dispatch, router, tracker
from app.gateway.persistence import LedgerDB
from app.gateway.types import GatewayRequest
from app.main import app
from app.models import Message, Role
from app.providers.base import (
    ProviderAdapter,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
)
from app.providers.gemini_provider import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_LOGICAL_DEFAULT,
    GEMINI_MODELS,
    GeminiProviderAdapter,
)
from app.security.middleware import rate_limiter


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)
    return lambda timeout: httpx.Client(transport=transport, timeout=timeout)


class TestGeminiRegistrationAndConfig:
    def test_gemini_models_registered_and_implement_protocol(self):
        assert GEMINI_LOGICAL_DEFAULT in router.SUPPORTED_MODELS
        for model_id in GEMINI_MODELS:
            assert model_id in router.SUPPORTED_MODELS
            adapter = router.get_provider(model_id)
            assert isinstance(adapter, ProviderAdapter)
            assert adapter.PROVIDER_NAME == "gemini"
            assert adapter.MODEL_NAME == model_id
            assert adapter.IS_MOCK is False

    def test_missing_key_reports_unavailable_and_raises_auth_error(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        adapter = GeminiProviderAdapter(model="gemini-3.5-flash-lite", api_key="")
        assert adapter.is_available() is False
        assert "Gemini credentials" in adapter.availability_reason()
        with pytest.raises(ProviderAuthError):
            adapter.generate([Message(role=Role.user, content="Hello")])

    def test_env_model_override_and_invalid_model_id_rejected(self, monkeypatch):
        monkeypatch.setenv("GEMINI_MODEL", "models/gemini-4-neon")
        adapter = GeminiProviderAdapter(api_key="test-key")
        assert adapter.MODEL_NAME == "gemini-4-neon"

        monkeypatch.setenv("GEMINI_MODEL", "gemini-4-neon?evil=1")
        with pytest.raises(ProviderUpstreamError):
            _ = adapter.MODEL_NAME

    def test_models_endpoint_exposes_gemini_without_leaking_key(self, monkeypatch):
        secret = "AIza-fake-gemini-secret-never-expose"
        monkeypatch.setenv("GEMINI_API_KEY", secret)
        monkeypatch.setattr(settings, "gemini_model", DEFAULT_GEMINI_MODEL)

        with TestClient(app) as client:
            resp = client.get("/api/v1/models")
            assert resp.status_code == 200
            raw_text = resp.text
            assert secret not in raw_text
            data = resp.json()
            by_id = {m["id"]: m for m in data["models"]}
            for model_id in (*GEMINI_MODELS, GEMINI_LOGICAL_DEFAULT):
                assert model_id in by_id
                assert by_id[model_id]["provider"] == "gemini"
                assert by_id[model_id]["available"] is True
                assert by_id[model_id]["is_mock"] is False
                assert by_id[model_id]["pricing"] is not None


class TestGeminiAdapterBehavior:
    def test_generate_content_success_header_auth_and_usage_with_thoughts(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["api_key"] = request.headers.get("x-goog-api-key")
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "internal thought", "thought": True},
                                    {"text": "Hello from Google Gemini!"},
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 18,
                        "candidatesTokenCount": 10,
                        "thoughtsTokenCount": 5,
                        "totalTokenCount": 33,
                    },
                },
            )

        secret = "AIza-test-header-key"
        adapter = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key=secret,
            base_url="https://generativelanguage.googleapis.com/v1beta",
            client_factory=_mock_client_factory(handler),
        )
        msg, usage = adapter.generate(
            [
                Message(role=Role.system, content="Be brief."),
                Message(role=Role.user, content="First turn"),
                Message(role=Role.assistant, content="Ack"),
                Message(role=Role.user, content="Say hi"),
            ],
            max_tokens=128,
        )

        # Key sent strictly in header, never query string.
        assert captured["url"] == (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-3.5-flash-lite:generateContent"
        )
        assert secret not in captured["url"]
        assert captured["api_key"] == secret

        # Request payload formatting.
        assert captured["body"]["systemInstruction"] == {"parts": [{"text": "Be brief."}]}
        assert captured["body"]["generationConfig"] == {"maxOutputTokens": 128}
        assert [c["role"] for c in captured["body"]["contents"]] == ["user", "model", "user"]

        # Assistant reply excludes internal thought parts.
        assert msg.role == Role.assistant
        assert msg.content == "Hello from Google Gemini!"

        # Thinking tokens are included in completion_tokens (billed at output rate).
        assert usage.prompt_tokens == 18
        assert usage.completion_tokens == 15
        assert usage.total_tokens == 33

    def test_missing_usage_metadata_raises_upstream_error(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": "Reply without usage"}]}}
                    ]
                },
            )

        adapter = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-key",
            client_factory=_mock_client_factory(handler),
        )
        with pytest.raises(ProviderUpstreamError, match="usage metadata"):
            adapter.generate([Message(role=Role.user, content="Hi")])

    def test_safety_block_and_invalid_json_raise_upstream_error(self):
        def blocked_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

        adapter_blocked = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-key",
            client_factory=_mock_client_factory(blocked_handler),
        )
        with pytest.raises(ProviderUpstreamError, match="SAFETY"):
            adapter_blocked.generate([Message(role=Role.user, content="Hi")])

        def bad_json_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"not-json")

        adapter_json = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-key",
            client_factory=_mock_client_factory(bad_json_handler),
        )
        with pytest.raises(ProviderUpstreamError, match="invalid JSON"):
            adapter_json.generate([Message(role=Role.user, content="Hi")])

    @pytest.mark.parametrize(
        "status_code,body,exc_type",
        [
            (401, {"error": {"message": "Unauthorized"}}, ProviderAuthError),
            (403, {"error": {"message": "Forbidden"}}, ProviderAuthError),
            (
                400,
                {"error": {"message": "API key not valid.", "details": [{"reason": "API_KEY_INVALID"}]}},
                ProviderAuthError,
            ),
            (429, {"error": {"message": "Resource exhausted"}}, ProviderRateLimitError),
            (404, {"error": {"message": "Model not found"}}, ProviderUpstreamError),
            (503, {"error": {"message": "Service unavailable"}}, ProviderUpstreamError),
        ],
    )
    def test_error_mapping_never_leaks_key(self, status_code, body, exc_type):
        secret = "AIza-super-secret-do-not-leak"

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code, json=body)

        adapter = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key=secret,
            client_factory=_mock_client_factory(handler),
        )
        with pytest.raises(exc_type) as exc_info:
            adapter.generate([Message(role=Role.user, content="Hi")])
        assert secret not in str(exc_info.value)

    def test_timeout_and_network_errors(self):
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        adapter_t = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-key",
            client_factory=_mock_client_factory(timeout_handler),
        )
        with pytest.raises(ProviderTimeoutError):
            adapter_t.generate([Message(role=Role.user, content="Hi")])

        def net_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        adapter_n = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-key",
            client_factory=_mock_client_factory(net_handler),
        )
        with pytest.raises(ProviderUpstreamError):
            adapter_n.generate([Message(role=Role.user, content="Hi")])


class TestGeminiCostAndGatewayIntegration:
    def test_gemini_cost_calculation(self):
        res = calculate_cost(
            prompt_tokens=1_000_000,
            completion_tokens=1_000_000,
            model="gemini-3.5-flash-lite",
            provider="gemini",
            tokens_are_estimated=False,
        )
        assert res.status == CostStatus.OK
        assert res.input_cost == Decimal("0.30000000")
        assert res.output_cost == Decimal("2.50000000")
        assert res.total_cost == Decimal("2.80000000")

    def test_gateway_dispatch_records_gemini_usage_and_cost_analytics(self, monkeypatch):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": "Gemini gateway reply"}]}}
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 1000,
                        "candidatesTokenCount": 400,
                        "thoughtsTokenCount": 100,
                        "totalTokenCount": 1500,
                    },
                },
            )

        fake_adapter = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-gemini-key",
            client_factory=_mock_client_factory(handler),
        )
        monkeypatch.setitem(router._PROVIDER_MAP, "gemini-3.5-flash-lite", fake_adapter)
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        rate_limiter.clear()

        ledger = LedgerDB(":memory:")
        old_ledger = tracker.store._ledger
        tracker.store.clear()
        tracker.store._ledger = ledger
        try:
            req = GatewayRequest(
                request_id="req-gemini-gw-1",
                model="gemini-3.5-flash-lite",
                messages=[Message(role=Role.user, content="```python\nprint(1)\n```")],
                max_tokens=128,
                language="python",
            )
            resp = dispatch(req)
            assert resp.provider_name == "gemini"
            assert resp.model_name == "gemini-3.5-flash-lite"
            assert resp.message.content == "Gemini gateway reply"
            assert resp.usage.prompt_tokens == 1000
            assert resp.usage.completion_tokens == 500
            assert resp.usage.total_tokens == 1500

            saved = ledger.load_one("req-gemini-gw-1")
            assert saved is not None
            assert saved.provider == "gemini"
            assert saved.model == "gemini-3.5-flash-lite"
            assert saved.tokens_are_estimated is False
            assert saved.total_tokens == 1500
            assert saved.language == "python"

            with TestClient(app) as client:
                # Re-attach in-memory ledger since TestClient lifespan initializes settings.db_path
                tracker.store._ledger = ledger
                costs = client.get("/api/v1/analytics/costs").json()
                assert costs["cost_basis"] == "estimated"
                assert costs["is_estimated"] is True
                # 1000 * 0.30/1M + 500 * 2.50/1M = 0.0003 + 0.00125 = 0.00155
                assert Decimal(costs["totals"]["total_cost_usd"]) == Decimal("0.00155000")
                providers = client.get("/api/v1/usage/providers").json()
                gem = next(p for p in providers["providers"] if p["provider"] == "gemini")
                assert gem["total_tokens"] == 1500
                assert gem["tokens_are_estimated"] is False
        finally:
            tracker.store._ledger = old_ledger
            ledger.close()

    def test_gateway_wraps_gemini_timeout_as_504_provider_error(self, monkeypatch):
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        fake_adapter = GeminiProviderAdapter(
            model="gemini-3.5-flash-lite",
            api_key="test-gemini-key",
            client_factory=_mock_client_factory(timeout_handler),
        )
        monkeypatch.setitem(router._PROVIDER_MAP, "gemini-3.5-flash-lite", fake_adapter)
        req = GatewayRequest(
            request_id="req-gemini-timeout-1",
            model="gemini-3.5-flash-lite",
            messages=[Message(role=Role.user, content="hi")],
            max_tokens=32,
        )
        with pytest.raises(ProviderError) as exc_info:
            dispatch(req)
        assert exc_info.value.status_code == 504


class TestGeminiPricingTransparency:
    def test_gemini_pricing_entries_labeled_as_paid_tier_estimates(self, monkeypatch):
        from app.engines.cost import GEMINI_PRICING_LABEL
        from app.engines.runtime_monitor import runtime_monitor

        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        monkeypatch.setattr(settings, "db_path", ":memory:")
        monkeypatch.setattr(runtime_monitor, "_pricing_overrides", {})
        rate_limiter.clear()

        with TestClient(app) as client:
            pricing_resp = client.get("/api/v1/analytics/pricing")
            assert pricing_resp.status_code == 200
            by_model = {p["model"]: p for p in pricing_resp.json()["pricing"]}

            gemini_entries = [p for m, p in by_model.items() if m.startswith("gemini-")]
            assert len(gemini_entries) >= len(GEMINI_MODELS)
            for entry in gemini_entries:
                assert entry["provider"] == "gemini"
                assert entry["is_simulated"] is False
                assert Decimal(entry["input_per_million"]) > Decimal("0")
                assert Decimal(entry["output_per_million"]) > Decimal("0")
                assert entry["label"] == GEMINI_PRICING_LABEL
                assert "paid-tier" in entry["label"].lower()
                assert "free-tier" in entry["label"].lower()
                assert "$0" in entry["label"]

            # Other providers' labels remain untouched.
            assert by_model["mock-v1"]["label"] == "Default mock pricing (simulated)"
            assert by_model["ollama-local"]["label"] == "Local Ollama inference ($0 API cost)"
            assert by_model["gpt-4o-mini"]["label"] == "Registry default"
            assert by_model["claude-haiku-5-5"]["label"] == "Registry default"

            # /api/v1/models reflects the exact same label and non-zero paid-tier rates.
            models_resp = client.get("/api/v1/models")
            assert models_resp.status_code == 200
            models_by_id = {m["id"]: m for m in models_resp.json()["models"]}
            gem_model = models_by_id["gemini-3.5-flash-lite"]
            assert gem_model["pricing"]["label"] == GEMINI_PRICING_LABEL
            assert gem_model["pricing"]["is_simulated"] is False
            assert Decimal(gem_model["pricing"]["input_per_million_usd"]) == Decimal("0.30")
            assert Decimal(gem_model["pricing"]["output_per_million_usd"]) == Decimal("2.50")

            # Confirm runtime_monitor table matches.
            rm_by_model = {p["model"]: p for p in runtime_monitor.get_pricing_table()}
            assert rm_by_model["gemini-3.5-flash-lite"]["label"] == GEMINI_PRICING_LABEL

    def test_cost_analytics_explains_gemini_estimates_vs_free_tier_and_preserves_overrides(
        self, monkeypatch
    ):
        from datetime import datetime, timezone

        from app.engines.runtime_monitor import runtime_monitor
        from app.gateway.tracker import RequestStatus, UsageRecord

        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        rate_limiter.clear()

        ledger = LedgerDB(":memory:")
        old_ledger = tracker.store._ledger
        old_overrides = dict(runtime_monitor._pricing_overrides)
        tracker.store.clear()
        try:
            with TestClient(app) as client:
                tracker.store._ledger = ledger
                # 1. Non-Gemini estimated cost keeps its existing note verbatim.
                ledger.save(
                    UsageRecord(
                        request_id="req-non-gemini-note-1",
                        model="gpt-4o-mini",
                        provider="openai",
                        started_at=datetime.now(timezone.utc),
                        duration_ms=10.0,
                        prompt_tokens=1_000,
                        completion_tokens=1_000,
                        total_tokens=2_000,
                        tokens_are_estimated=False,
                        status=RequestStatus.SUCCESS,
                    )
                )
                openai_costs = client.get("/api/v1/analytics/costs").json()
                assert openai_costs["note"] == (
                    "Calculated from configured per-1M-token pricing rates. "
                    "Estimates are not actual provider invoices."
                )

                # 2. Adding Gemini usage keeps non-zero paid-tier estimate and adds free-tier disclaimer.
                ledger.save(
                    UsageRecord(
                        request_id="req-gemini-note-1",
                        model="gemini-3.5-flash-lite",
                        provider="gemini",
                        started_at=datetime.now(timezone.utc),
                        duration_ms=10.0,
                        prompt_tokens=1_000_000,
                        completion_tokens=1_000_000,
                        total_tokens=2_000_000,
                        tokens_are_estimated=False,
                        status=RequestStatus.SUCCESS,
                    )
                )
                gem_costs = client.get("/api/v1/analytics/costs").json()
                assert gem_costs["cost_basis"] == "estimated"
                assert gem_costs["is_estimated"] is True
                assert Decimal(gem_costs["totals"]["total_cost_usd"]) > Decimal("0")
                assert "paid-tier" in gem_costs["note"].lower()
                assert "free-tier" in gem_costs["note"].lower()
                assert "not actual provider invoices" in gem_costs["note"].lower()
                assert "$0 is not assumed without verified billing data" in gem_costs["note"]

                # 3. Admin pricing override still works cleanly for Gemini.
                override_resp = client.post(
                    "/api/v1/analytics/pricing",
                    json={
                        "model": "gemini-3.5-flash-lite",
                        "provider": "gemini",
                        "input_per_million_usd": "1.00",
                        "output_per_million_usd": "2.00",
                        "label": "Custom negotiated Gemini estimate",
                    },
                )
                assert override_resp.status_code == 200
                overridden_costs = client.get("/api/v1/analytics/costs").json()
                overridden_summary = client.get("/api/v1/usage/summary").json()
                ov_entry = next(
                    p for p in overridden_costs["pricing"] if p["model"] == "gemini-3.5-flash-lite"
                )
                assert ov_entry["label"] == "Custom negotiated Gemini estimate"
                assert ov_entry["input_per_million"] == "1.00"
                assert (
                    overridden_summary["cost_summary"]["total_cost_usd"]
                    == overridden_costs["totals"]["total_cost_usd"]
                )
        finally:
            runtime_monitor._pricing_overrides = old_overrides
            tracker.store._ledger = old_ledger
            ledger.close()

