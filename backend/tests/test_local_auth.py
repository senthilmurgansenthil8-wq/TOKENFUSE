"""
Tests for Workstream A & B: Non-AWS application-managed authentication (`AUTH_MODE=local`),
PBKDF2 password hashing, brute-force protection, cross-user isolation, and PostgreSQL SSL normalization.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.gateway import tracker
from app.gateway.postgres_persistence import _normalize_pg_url
from app.main import app
from app.security.auth import (
    hash_password,
    issue_local_token,
    resolve_auth_mode,
    verify_password,
)
from app.security.middleware import rate_limiter


class TestPasswordHashingAndProductionConfig:
    def test_pbkdf2_password_hash_and_verify(self):
        pw_hash = hash_password("S3curePassphrase!")
        assert pw_hash.startswith("pbkdf2_sha256$210000$")
        assert verify_password("S3curePassphrase!", pw_hash) is True
        assert verify_password("WrongPassword!", pw_hash) is False
        assert verify_password("S3curePassphrase!", "invalid-hash-format") is False

    def test_production_local_auth_requires_strong_secret(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "production")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr(""))
        with pytest.raises(RuntimeError, match="AUTH_SECRET"):
            resolve_auth_mode()

        monkeypatch.setattr(settings, "auth_secret", SecretStr("too-short-secret"))
        with pytest.raises(RuntimeError, match="32 characters"):
            resolve_auth_mode()

        monkeypatch.setattr(settings, "auth_secret", SecretStr("a" * 32))
        assert resolve_auth_mode() == "local"

    def test_postgres_url_enforces_sslmode_for_remote_hosts(self):
        assert (
            _normalize_pg_url("postgres://u:p@db.render.com/app")
            == "postgresql://u:p@db.render.com/app?sslmode=require"
        )
        assert (
            _normalize_pg_url("postgresql://u:p@db.render.com/app?connect_timeout=5")
            == "postgresql://u:p@db.render.com/app?connect_timeout=5&sslmode=require"
        )
        assert (
            _normalize_pg_url("postgresql://u:p@db.render.com/app?sslmode=verify-full")
            == "postgresql://u:p@db.render.com/app?sslmode=verify-full"
        )
        assert (
            _normalize_pg_url("postgres://u:p@localhost:5432/app")
            == "postgresql://u:p@localhost:5432/app"
        )


class TestLocalAuthEndpointsAndIsolation:
    def test_register_login_brute_force_and_cross_user_isolation(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("test-local-auth-secret-minimum-32-chars"))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            cfg = client.get("/api/v1/auth/config").json()
            assert cfg["auth_mode"] == "local"
            assert cfg["auth_required"] is True
            assert cfg["local_login_enabled"] is True

            # Unauthenticated access to protected endpoints is rejected
            assert client.get("/api/v1/usage").status_code == 401
            assert client.get("/api/v1/agent/runs").status_code == 401

            # Register Alice (extra role/admin fields are rejected by extra="forbid")
            bad_reg = client.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": "Password123!", "role": "admin"},
            )
            assert bad_reg.status_code == 422

            reg_a = client.post(
                "/api/v1/auth/register",
                json={"username": "Alice", "password": "Password123!", "email": "alice@example.com"},
            )
            assert reg_a.status_code == 201
            tok_a = reg_a.json()["access_token"]
            assert reg_a.json()["is_admin"] is False
            assert reg_a.json()["username"] == "alice"

            # Duplicate username is rejected
            dup = client.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": "Password123!"},
            )
            assert dup.status_code == 409

            # Register Bob
            reg_b = client.post(
                "/api/v1/auth/register",
                json={"username": "bob", "password": "BobPassword123!"},
            )
            assert reg_b.status_code == 201
            tok_b = reg_b.json()["access_token"]

            # Login with valid password succeeds
            login_a = client.post(
                "/api/v1/auth/login",
                json={"username": "alice", "password": "Password123!"},
            )
            assert login_a.status_code == 200
            assert login_a.json()["username"] == "alice"

            # Alice creates a chat record and an agent run
            chat_a = client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"model": "mock-v1", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert chat_a.status_code == 200

            agent_a = client.post(
                "/api/v1/agent/runs",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"task": "echo: alice-secret"},
            )
            assert agent_a.status_code == 200

            # Bob cannot see Alice's usage or agent runs
            usage_b = client.get("/api/v1/usage", headers={"Authorization": f"Bearer {tok_b}"}).json()
            runs_b = client.get("/api/v1/agent/runs", headers={"Authorization": f"Bearer {tok_b}"}).json()
            assert usage_b["total"] == 0
            assert runs_b["total"] == 0

            # Expired or tampered token is rejected
            expired = issue_local_token(
                user_id="usr-x",
                username="alice",
                expires_in_seconds=-10,
            )
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_a}tamper"}).status_code == 401

            # Brute-force protection locks after 5 failed attempts
            for _ in range(5):
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"username": "bob", "password": "wrong-password"},
                )
                assert resp.status_code == 401
            locked = client.post(
                "/api/v1/auth/login",
                json={"username": "bob", "password": "BobPassword123!"},
            )
            assert locked.status_code == 429
