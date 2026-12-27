"""
Tests for the TOKENFUSE CORS configuration (Final Integration Stage 3).

Coverage
--------
 1.  Origin allow-list parsing — defaults contain the local dev origins,
     env-style parsing, dedupe, wildcard never honoured, blank denies all.
 2.  Middleware registration — exact methods/headers, credentials off,
     no wildcard configuration reachable through the parser.
 3.  Allowed origins — simple cross-origin GET/POST carry an exact
     Access-Control-Allow-Origin echo (never "*").
 4.  Rejected origins — unknown origin gets no CORS headers; preflight
     from an unknown origin is refused with HTTP 400.
 5.  Preflight OPTIONS — allowed origin receives 200 with correct
     Allow-Methods and Allow-Headers, on a route that only registers POST.
 6.  Existing route/response contracts preserved under CORS.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import (
    _CORS_ALLOW_HEADERS,
    _CORS_ALLOW_METHODS,
    _parse_cors_origins,
    app,
)

ALLOWED = "http://localhost:5173"
ALLOWED_ALT = "http://localhost:3000"
DISALLOWED = "http://evil.example.com"


# ---------------------------------------------------------------------------
# 1. Origin allow-list parsing
# ---------------------------------------------------------------------------

class TestParseCorsOrigins:
    def test_defaults_include_local_dev_origins(self) -> None:
        origins = _parse_cors_origins(
            "http://localhost:3000,http://127.0.0.1:3000,"
            "http://localhost:5173,http://127.0.0.1:5173"
        )
        assert "http://localhost:3000" in origins
        assert "http://127.0.0.1:3000" in origins
        assert "http://localhost:5173" in origins
        assert "http://127.0.0.1:5173" in origins

    def test_settings_field_defaults_cover_dev_ports(self) -> None:
        from app.config import settings
        parsed = _parse_cors_origins(settings.cors_origins)
        for expected in ("http://localhost:3000", "http://localhost:5173"):
            assert expected in parsed

    def test_env_style_comma_list_parsed(self) -> None:
        assert _parse_cors_origins(
            "https://app.example.com, https://staging.example.com"
        ) == ["https://app.example.com", "https://staging.example.com"]

    def test_duplicates_removed_order_preserved(self) -> None:
        assert _parse_cors_origins("http://a.example,http://b.example,http://a.example") == [
            "http://a.example", "http://b.example",
        ]

    def test_whitespace_only_entries_dropped(self) -> None:
        assert _parse_cors_origins("  , http://a.example ,,") == ["http://a.example"]

    def test_wildcard_never_returned(self) -> None:
        assert _parse_cors_origins("*") == []
        assert _parse_cors_origins("*,http://a.example") == ["http://a.example"]

    def test_blank_value_denies_all(self) -> None:
        assert _parse_cors_origins("") == []
        assert _parse_cors_origins(None) == []


# ---------------------------------------------------------------------------
# 2. Middleware configuration
# ---------------------------------------------------------------------------

class TestMiddlewareConfiguration:
    def test_allowed_methods_exact(self) -> None:
        assert sorted(_CORS_ALLOW_METHODS) == ["GET", "OPTIONS", "POST"]

    def test_allowed_headers_exact(self) -> None:
        assert sorted(_CORS_ALLOW_HEADERS) == ["Authorization", "Content-Type"]

    def test_credentials_disabled_in_parser_contract(self) -> None:
        # allow_credentials is hardcoded False in app/main.py; the parser
        # never produces wildcard origins, which credentials would require.
        assert "*" not in _parse_cors_origins("*")


# ---------------------------------------------------------------------------
# 3 & 4. Allowed vs rejected origins (simple requests)
# ---------------------------------------------------------------------------

class TestOriginEnforcement:
    def test_allowed_origin_get_health_echoes_exact_origin(self, client) -> None:
        resp = client.get("/health", headers={"Origin": ALLOWED})
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == ALLOWED
        assert resp.headers.get("access-control-allow-origin") != "*"

    def test_allowed_origin_post_chat_echoes_exact_origin(self, client) -> None:
        resp = client.post(
            "/api/v1/chat",
            json={
                "model": "mock-v1",
                "messages": [{"role": "user", "content": "cors chat check"}],
                "max_tokens": 8,
            },
            headers={"Origin": ALLOWED_ALT},
        )
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == ALLOWED_ALT

    def test_disallowed_origin_gets_no_cors_headers(self, client) -> None:
        resp = client.get("/health", headers={"Origin": DISALLOWED})
        assert resp.status_code == 200   # same-origin semantics unaffected
        assert "access-control-allow-origin" not in resp.headers

    def test_unknown_local_port_origin_not_allowed(self, client) -> None:
        resp = client.get("/health", headers={"Origin": "http://localhost:9999"})
        assert "access-control-allow-origin" not in resp.headers

    def test_credentials_header_not_advertised(self, client) -> None:
        resp = client.get("/health", headers={"Origin": ALLOWED})
        assert resp.headers.get("access-control-allow-credentials") != "true"


# ---------------------------------------------------------------------------
# 5. Preflight OPTIONS requests
# ---------------------------------------------------------------------------

class TestPreflight:
    def _preflight(self, client, origin: str, method: str = "POST"):
        return client.options(
            "/api/v1/chat",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "Content-Type",
            },
        )

    def test_preflight_allowed_origin_ok(self, client) -> None:
        resp = self._preflight(client, ALLOWED)
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == ALLOWED
        methods = resp.headers.get("access-control-allow-methods", "")
        for m in ("GET", "POST", "OPTIONS"):
            assert m in methods
        headers = resp.headers.get("access-control-allow-headers", "")
        assert "Content-Type" in headers
        assert "Authorization" in headers

    def test_preflight_disallowed_origin_rejected_400(self, client) -> None:
        resp = self._preflight(client, DISALLOWED)
        assert resp.status_code == 400
        assert "access-control-allow-origin" not in resp.headers

    def test_preflight_wildcard_origin_rejected(self, client) -> None:
        resp = self._preflight(client, "*")
        assert resp.status_code == 400

    def test_preflight_unknown_port_rejected(self, client) -> None:
        resp = self._preflight(client, "http://127.0.0.1:9999")
        assert resp.status_code == 400

    def test_preflight_served_without_route_options(self, client) -> None:
        """POST-only route still answers CORS preflight via middleware."""
        resp = self._preflight(client, ALLOWED_ALT)
        assert resp.status_code == 200

    def test_preflight_credentials_not_allowed(self, client) -> None:
        resp = self._preflight(client, ALLOWED)
        assert resp.headers.get("access-control-allow-credentials") != "true"


# ---------------------------------------------------------------------------
# 6. Existing contracts preserved under CORS
# ---------------------------------------------------------------------------

class TestExistingContractsPreserved:
    def test_health_body_shape_unchanged(self, client) -> None:
        body = client.get("/health").json()
        for field in ("status", "version", "environment"):
            assert field in body

    def test_chat_contract_unchanged(self, client) -> None:
        body = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "contract check"}],
            "max_tokens": 8,
        }).json()
        for field in ("request_id", "model", "message", "estimated_usage", "provider"):
            assert field in body

    def test_chat_validation_error_still_422(self, client) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1", "messages": [],
        }, headers={"Origin": ALLOWED})
        assert resp.status_code == 422

    def test_usage_and_budget_routes_still_200(self, client) -> None:
        assert client.get("/api/v1/usage").status_code == 200
        assert client.get("/api/v1/usage/summary").status_code == 200
        assert client.get("/api/v1/usage/providers").status_code == 200
        assert client.get("/api/v1/budget").status_code == 200

    def test_unknown_route_still_404(self, client) -> None:
        assert client.get("/api/v9/none").status_code == 404
