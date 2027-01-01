"""
Phase 5 Security, Authentication, Authorization & Multi-User Isolation Tests.
Uses mock RSA/JWKS fixtures and in-memory SQLite — zero AWS calls or charges.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import time

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from app.config import settings
from app.gateway import tracker
from app.gateway.persistence import LedgerDB
from app.main import app
from app.security.auth import resolve_auth_mode, set_jwks_override
from app.security.middleware import rate_limiter


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_to_b64url(val: int) -> str:
    length = (val.bit_length() + 7) // 8
    return _b64url(val.to_bytes(length, "big"))


@pytest.fixture()
def rsa_jwks():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    kid = "test-cognito-kid-1"
    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "kid": kid,
                "use": "sig",
                "alg": "RS256",
                "n": _int_to_b64url(pub_numbers.n),
                "e": _int_to_b64url(pub_numbers.e),
            }
        ]
    }
    set_jwks_override(lambda _iss: jwks)
    yield private_key, kid
    set_jwks_override(None)


def _sign_cognito_jwt(private_key, kid: str, payload: dict, alg: str = "RS256") -> str:
    header = {"alg": alg, "typ": "JWT", "kid": kid}
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    if alg == "none":
        return f"{h_b64}.{p_b64}."
    sig = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{h_b64}.{p_b64}.{_b64url(sig)}"


@pytest.fixture()
def cognito_env(monkeypatch, rsa_jwks):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "auth_mode", "cognito")
    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TestPool")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-app-client-123")
    monkeypatch.setattr(settings, "cognito_domain", "tokenfuse.auth.us-east-1.amazoncognito.com")
    monkeypatch.setattr(settings, "cognito_admin_group", "admin")
    rate_limiter.clear()
    tracker.store.clear()
    yield rsa_jwks
    rate_limiter.clear()
    tracker.store.clear()


def _base_claims(sub: str = "user-a", groups=None, **overrides) -> dict:
    now = int(time.time())
    claims = {
        "sub": sub,
        "username": sub,
        "email": f"{sub}@example.com",
        "iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool",
        "client_id": "test-app-client-123",
        "token_use": "access",
        "exp": now + 600,
        "iat": now,
    }
    if groups is not None:
        claims["cognito:groups"] = groups
    claims.update(overrides)
    return claims


class TestCognitoJWTValidation:
    def test_valid_cognito_access_token_succeeds(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice"))
        client = TestClient(app)
        resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user_id"] == "alice"
        assert body["is_admin"] is False

    def test_missing_credentials_returns_401(self, cognito_env):
        client = TestClient(app)
        assert client.get("/api/v1/usage").status_code == 401
        assert client.post("/api/v1/chat", json={"model": "mock-v1", "messages": [{"role": "user", "content": "hi"}]}).status_code == 401

    def test_expired_token_returns_401(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice", exp=int(time.time()) - 120))
        client = TestClient(app)
        resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401

    def test_wrong_issuer_returns_401(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice", iss="https://evil.example.com"))
        client = TestClient(app)
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    def test_wrong_client_id_returns_401(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice", client_id="wrong-client"))
        client = TestClient(app)
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    def test_wrong_token_use_returns_401(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice", token_use="id"))
        client = TestClient(app)
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    def test_alg_none_rejected_401(self, cognito_env):
        priv, kid = cognito_env
        token = _sign_cognito_jwt(priv, kid, _base_claims("alice"), alg="none")
        client = TestClient(app)
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


class TestProductionFailClosedAndDevAuth:
    def test_production_forbids_dev_and_missing_cognito(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "production")
        monkeypatch.setattr(settings, "auth_mode", "dev")
        with pytest.raises(RuntimeError):
            resolve_auth_mode()

        monkeypatch.setattr(settings, "auth_mode", "cognito")
        monkeypatch.setattr(settings, "cognito_region", "us-east-1")
        monkeypatch.setattr(settings, "cognito_user_pool_id", "")
        monkeypatch.setattr(settings, "cognito_app_client_id", "client-id")
        monkeypatch.setattr(settings, "cognito_domain", "tokenfuse.auth.us-east-1.amazoncognito.com")
        with pytest.raises(RuntimeError):
            resolve_auth_mode()

        monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_pool")
        monkeypatch.setattr(settings, "cognito_domain", "")
        with pytest.raises(RuntimeError, match="COGNITO_DOMAIN"):
            resolve_auth_mode()

    def test_dev_login_issues_non_admin_token_and_works_on_me(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "dev")
        rate_limiter.clear()
        client = TestClient(app)
        login_res = client.post("/api/v1/auth/dev-login", json={"username": "alice", "email": "alice@example.com"})
        assert login_res.status_code == 200
        token = login_res.json()["access_token"]
        assert login_res.json()["is_admin"] is False

        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["username"] == "alice"
        assert me.json()["is_admin"] is False


class TestAuthorizationAndUserIsolation:
    def test_admin_only_endpoints_deny_regular_users(self, cognito_env):
        priv, kid = cognito_env
        user_tok = _sign_cognito_jwt(priv, kid, _base_claims("bob", groups=[]))
        admin_tok = _sign_cognito_jwt(priv, kid, _base_claims("root", groups=["admin"]))
        client = TestClient(app)

        assert client.post(
            "/api/v1/protection/config",
            headers={"Authorization": f"Bearer {user_tok}"},
            json={"enabled": True, "max_requests_per_minute": 60, "max_tokens_per_request": 4096, "abnormal_spike_multiplier": 3.0},
        ).status_code == 403

        assert client.post(
            "/api/v1/protection/config",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"enabled": True, "max_requests_per_minute": 60, "max_tokens_per_request": 4096, "abnormal_spike_multiplier": 3.0},
        ).status_code == 200

    def test_cross_user_usage_and_budget_isolation(self, cognito_env):
        priv, kid = cognito_env
        tok_a = _sign_cognito_jwt(priv, kid, _base_claims("user-a"))
        tok_b = _sign_cognito_jwt(priv, kid, _base_claims("user-b"))
        with TestClient(app) as client:

            # User A sends a mock-v1 chat request
            r_a = client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"model": "mock-v1", "messages": [{"role": "user", "content": "Hello from A"}], "max_tokens": 16},
            )
            assert r_a.status_code == 200

            # User B sends a mock-v1 chat request
            r_b = client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {tok_b}"},
                json={"model": "mock-v1", "messages": [{"role": "user", "content": "Hello from B"}], "max_tokens": 16},
            )
            assert r_b.status_code == 200

            # User A sees ONLY User A's record
            u_a = client.get("/api/v1/usage", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert u_a["total"] == 1
            assert u_a["records"][0]["request_id"] == r_a.json()["request_id"]

            # User B sees ONLY User B's record
            u_b = client.get("/api/v1/usage", headers={"Authorization": f"Bearer {tok_b}"}).json()
            assert u_b["total"] == 1
            assert u_b["records"][0]["request_id"] == r_b.json()["request_id"]

            # User A updates their own budget; User B's budget is unaffected
            client.post(
                "/api/v1/budget/config",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"request_token_limit": 512, "task_token_limit": 5000, "agent_token_limit": 10000, "global_token_limit": 20000},
            )
            b_budget = client.get("/api/v1/budget", headers={"Authorization": f"Bearer {tok_b}"}).json()
            assert b_budget["global_budget"]["configured_budget_tokens"] != 20000

            # Analytics isolation: User A only sees 1 request in summary/tokens/costs/languages
            sum_a = client.get("/api/v1/usage/summary", headers={"Authorization": f"Bearer {tok_a}"}).json()
            tok_stats_a = client.get("/api/v1/analytics/tokens", headers={"Authorization": f"Bearer {tok_a}"}).json()
            cost_a = client.get("/api/v1/analytics/costs", headers={"Authorization": f"Bearer {tok_a}"}).json()
            lang_a = client.get("/api/v1/analytics/languages", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert sum_a["total_requests"] == 1
            assert tok_stats_a["totals"]["total_requests"] == 1
            assert cost_a["by_provider"][0]["requests"] == 1
            assert lang_a["total_requests"] == 1

            # Loop event isolation: User B triggers a loop event; User A cannot see or modify it
            for _ in range(3):
                client.post(
                    "/api/v1/loops/analyze",
                    headers={"Authorization": f"Bearer {tok_b}"},
                    json={"action_id": "repeat_b", "model": "mock-v1", "provider": "mock-provider", "outcome": "success"},
                )
            loops_b = client.get("/api/v1/loops", headers={"Authorization": f"Bearer {tok_b}"}).json()
            loops_a = client.get("/api/v1/loops", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert loops_b["totals"]["total_detected"] >= 1
            assert loops_a["totals"]["total_detected"] == 0
            b_event_id = loops_b["events"][0]["event_id"]
            assert client.post(
                f"/api/v1/loops/{b_event_id}/status",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"status": "resolved"},
            ).status_code == 403

            # Alerts, protection, comparison isolation
            alerts_a = client.get("/api/v1/alerts", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert alerts_a["totals"]["total"] == 0
            assert client.post("/api/v1/alerts/mark-all-read", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403
            prot_a = client.get("/api/v1/protection", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert prot_a["totals"]["total_events"] == 0
            comp_a = client.get("/api/v1/comparison", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert comp_a["summary"]["total_runs"] == 0

    def test_jwks_key_rotation_refreshes_on_unknown_kid(self, monkeypatch):
        from app.security import auth as auth_mod

        priv1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub1 = priv1.public_key().public_numbers()
        pub2 = priv2.public_key().public_numbers()
        jwks1 = {"keys": [{"kty": "RSA", "kid": "kid-1", "use": "sig", "alg": "RS256", "n": _int_to_b64url(pub1.n), "e": _int_to_b64url(pub1.e)}]}
        jwks2 = {"keys": [{"kty": "RSA", "kid": "kid-2", "use": "sig", "alg": "RS256", "n": _int_to_b64url(pub2.n), "e": _int_to_b64url(pub2.e)}]}

        calls = {"n": 0}
        class _FakeResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                pass
            def json(self):
                return self._data
        class _FakeClient:
            def __init__(self, **_kw):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def get(self, _url):
                calls["n"] += 1
                return _FakeResp(jwks1 if calls["n"] == 1 else jwks2)

        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "cognito")
        monkeypatch.setattr(settings, "cognito_region", "us-east-1")
        monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TestPool")
        monkeypatch.setattr(settings, "cognito_app_client_id", "test-app-client-123")
        monkeypatch.setattr(settings, "cognito_domain", "tokenfuse.auth.us-east-1.amazoncognito.com")
        auth_mod.set_jwks_override(None)
        monkeypatch.setattr(auth_mod.httpx, "Client", _FakeClient)

        tok1 = _sign_cognito_jwt(priv1, "kid-1", _base_claims("alice"))
        tok2 = _sign_cognito_jwt(priv2, "kid-2", _base_claims("alice"))
        assert auth_mod.verify_bearer_token(tok1).user_id == "alice"
        # Key rotates to kid-2 within TTL -> force_refresh fetches jwks2
        assert auth_mod.verify_bearer_token(tok2).user_id == "alice"
        assert calls["n"] == 2


class TestPublicApiProtectionAndMigration:
    def test_security_headers_and_rate_limit(self, monkeypatch):
        monkeypatch.setattr(settings, "auth_rate_limit_per_minute", 2)
        monkeypatch.setattr(settings, "auth_mode", "dev")
        monkeypatch.setattr(settings, "environment", "development")
        rate_limiter.clear()
        client = TestClient(app)

        r1 = client.get("/api/v1/auth/config")
        assert r1.headers.get("X-Content-Type-Options") == "nosniff"
        assert r1.headers.get("X-Frame-Options") == "DENY"
        assert r1.headers.get("Cache-Control") == "no-store"

        client.get("/api/v1/auth/config")
        r3 = client.get("/api/v1/auth/config")
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers
        rate_limiter.clear()

    def test_historical_sqlite_migration_preserves_rows_with_null_user_id(self, tmp_path):
        db_file = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_file))
        conn.execute(
            """
            CREATE TABLE usage_ledger (
                request_id TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                provider TEXT NOT NULL,
                started_at TEXT NOT NULL,
                duration_ms REAL NOT NULL,
                prompt_tokens INTEGER NOT NULL,
                completion_tokens INTEGER NOT NULL,
                total_tokens INTEGER NOT NULL,
                tokens_are_estimated INTEGER NOT NULL,
                status TEXT NOT NULL,
                error_detail TEXT,
                language TEXT NOT NULL DEFAULT 'unknown'
            )
            """
        )
        conn.execute(
            "INSERT INTO usage_ledger VALUES ('legacy-1', 'mock-v1', 'mock-provider', '2026-12-29T00:00:00+00:00', 1.5, 2, 4, 6, 1, 'success', NULL, 'unknown')"
        )
        conn.commit()
        conn.close()

        ledger = LedgerDB(str(db_file))
        records = ledger.load_all()
        ledger.close()
        assert len(records) == 1
        assert records[0].request_id == "legacy-1"
        assert records[0].user_id is None
