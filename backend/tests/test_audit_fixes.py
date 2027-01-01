"""
Regression tests for the TOKENFUSE engineering audit fixes:
- Phase 2: Auth & security (failed-login-only lockout, email validation, 409 vs 503,
  JWT dict/bool-exp checks, GET /api/v1/languages isolation, loop status 404 fail-closed).
- Phase 3: PostgresLedgerDB query rollback, stale connection cleanup, evidence_json parity.
- Phase 4: Thread-local Ollama estimated-usage flag.
- Phase 5: Cost summary vs cost analytics pricing parity, finite Decimal validation,
  (provider, model) grouping, simulated is_estimated accuracy, failure metadata.
- Phase 6: Canonical WarningLevel enum values for non-admin budget status.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.engines.budget_guardian import BudgetConfig, TokenBudgetGuardian
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import dispatch, tracker
from app.gateway.persistence import DuplicateUserError, LedgerError
from app.gateway.postgres_persistence import PostgresLedgerDB
from app.gateway.tracker import RequestStatus, UsageRecord
from app.gateway.types import GatewayRequest
from app.main import app
from app.models import Message, Role
from app.providers.ollama_provider import OllamaProviderAdapter
from app.security.auth import _verify_dev_jwt, _verify_local_jwt
from app.security.middleware import SlidingWindowRateLimiter, rate_limiter


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign_hs256(header: object, payload: object, secret: str) -> str:
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), f"{h_b64}.{p_b64}".encode("ascii"), hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url(sig)}"


class TestAuthAndSecurityFixes:
    def test_successful_logins_do_not_trigger_lockout_and_reset_failures(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("x" * 32))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"username": "carol", "password": "StrongPassword123!", "email": "   "},
            )
            assert reg.status_code == 201

            # 6 consecutive valid logins must all succeed (previously locked out on #6)
            for _ in range(6):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": "carol", "password": "StrongPassword123!"},
                )
                assert r.status_code == 200

            # 3 failed attempts followed by a valid login resets the failure window
            for _ in range(3):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": "carol", "password": "wrong"},
                )
                assert r.status_code == 401
            ok = client.post(
                "/api/v1/auth/login",
                json={"username": "carol", "password": "StrongPassword123!"},
            )
            assert ok.status_code == 200

            # 4 more wrong passwords still return 401 (counter was reset), 5th triggers 429 on next try
            for _ in range(5):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": "carol", "password": "wrong"},
                )
                assert r.status_code == 401
            locked = client.post(
                "/api/v1/auth/login",
                json={"username": "carol", "password": "StrongPassword123!"},
            )
            assert locked.status_code == 429

    def test_register_validates_email_and_distinguishes_db_error_from_duplicate(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("x" * 32))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            bad = client.post(
                "/api/v1/auth/register",
                json={"username": "dave", "password": "StrongPassword123!", "email": "not-an-email"},
            )
            assert bad.status_code == 422

            orig_create = tracker.store._ledger.create_user

            def _raise_outage(**_kwargs):
                raise LedgerError("connection lost")

            def _raise_dup(**_kwargs):
                raise DuplicateUserError("exists")

            monkeypatch.setattr(tracker.store._ledger, "create_user", _raise_outage)
            r503 = client.post(
                "/api/v1/auth/register",
                json={"username": "dave", "password": "StrongPassword123!"},
            )
            assert r503.status_code == 503

            monkeypatch.setattr(tracker.store._ledger, "create_user", _raise_dup)
            r409 = client.post(
                "/api/v1/auth/register",
                json={"username": "dave", "password": "StrongPassword123!"},
            )
            assert r409.status_code == 409
            monkeypatch.setattr(tracker.store._ledger, "create_user", orig_create)

    def test_jwt_rejects_non_dict_and_boolean_exp(self, monkeypatch):
        secret = "s" * 32
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr(secret))

        arr_tok = _sign_hs256(["bad"], {"exp": int(time.time()) + 60}, secret)
        with pytest.raises(Exception) as exc1:
            _verify_local_jwt(arr_tok)
        assert getattr(exc1.value, "status_code", None) == 401

        bool_exp_tok = _sign_hs256(
            {"alg": "HS256", "typ": "JWT"},
            {
                "sub": "u1",
                "exp": True,
                "token_use": "access",
                "iss": "tokenfuse-local-auth",
            },
            secret,
        )
        with pytest.raises(Exception) as exc2:
            _verify_local_jwt(bool_exp_tok)
        assert getattr(exc2.value, "status_code", None) == 401

        monkeypatch.setattr(settings, "auth_mode", "dev")
        monkeypatch.setattr(settings, "dev_auth_secret", SecretStr(secret))
        dev_arr_tok = _sign_hs256(["bad"], {"exp": int(time.time()) + 60}, secret)
        with pytest.raises(Exception) as exc3:
            _verify_dev_jwt(dev_arr_tok)
        assert getattr(exc3.value, "status_code", None) == 401

        dev_bool_exp_tok = _sign_hs256(
            {"alg": "HS256", "typ": "JWT"},
            {
                "sub": "u1",
                "exp": True,
                "token_use": "access",
                "iss": "tokenfuse-dev-auth",
            },
            secret,
        )
        with pytest.raises(Exception) as exc4:
            _verify_dev_jwt(dev_bool_exp_tok)
        assert getattr(exc4.value, "status_code", None) == 401

    def test_languages_endpoint_does_not_leak_usage_when_auth_enabled(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("x" * 32))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            tok_a = client.post(
                "/api/v1/auth/register",
                json={"username": "languser1", "password": "Password123!"},
            ).json()["access_token"]
            tok_b = client.post(
                "/api/v1/auth/register",
                json={"username": "languser2", "password": "Password123!"},
            ).json()["access_token"]

            chat_r = client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={
                    "model": "mock-v1",
                    "messages": [{"role": "user", "content": "```python\nprint('hi')\n```"}],
                },
            )
            assert chat_r.status_code == 200

            # Unauthenticated: catalog only, zero counts
            anon = client.get("/api/v1/languages").json()
            assert anon["total"] == 13
            assert all(item["request_count"] == 0 and item["total_tokens"] == 0 for item in anon["languages"])

            # User B cannot see User A's python count
            bob = client.get("/api/v1/languages", headers={"Authorization": f"Bearer {tok_b}"}).json()
            py_bob = next(item for item in bob["languages"] if item["id"] == "python")
            assert py_bob["request_count"] == 0

            # User A sees their own python count
            alice = client.get("/api/v1/languages", headers={"Authorization": f"Bearer {tok_a}"}).json()
            py_alice = next(item for item in alice["languages"] if item["id"] == "python")
            assert py_alice["request_count"] == 1

    def test_loop_status_update_fails_closed_for_missing_event_non_admin(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("x" * 32))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            reg_a = client.post(
                "/api/v1/auth/register",
                json={"username": "loopowner", "password": "Password123!"},
            ).json()
            tok_b = client.post(
                "/api/v1/auth/register",
                json={"username": "loopother", "password": "Password123!"},
            ).json()["access_token"]

            resp_missing = client.post(
                "/api/v1/loops/nonexistent-event-id/status",
                headers={"Authorization": f"Bearer {tok_b}"},
                json={"status": "resolved"},
            )
            assert resp_missing.status_code == 404

            now_iso = datetime.now(timezone.utc).isoformat()
            tracker.store._ledger.save_loop_event(
                {
                    "event_id": "ev-owner-a",
                    "signature_hash": "sig-a",
                    "action_id": "act-a",
                    "outcome": "failure",
                    "model": "mock-v1",
                    "provider": "mock-provider",
                    "agent_id": f"user:{reg_a['user_id']}",
                    "task_id": "task-a",
                    "repetition_count": 3,
                    "confidence": 0.9,
                    "severity": "confirmed",
                    "status": "active",
                    "reason": "repeat",
                    "recommended_action": "stop",
                    "evidence": {},
                    "detected_at": now_iso,
                    "updated_at": now_iso,
                }
            )
            assert runtime_monitor.get_loop_event("ev-owner-a") is not None
            resp_other = client.post(
                "/api/v1/loops/ev-owner-a/status",
                headers={"Authorization": f"Bearer {tok_b}"},
                json={"status": "resolved"},
            )
            assert resp_other.status_code == 403

    def test_rate_limiter_prunes_and_resets(self):
        rl = SlidingWindowRateLimiter()
        rl.record("u1", window_seconds=0.05)
        assert rl.check("u1", limit=1, window_seconds=0.05)[0] is False
        rl.reset("u1")
        assert rl.check("u1", limit=1, window_seconds=0.05)[0] is True


class TestPostgresHardeningFixes:
    def test_query_rollback_closes_stale_conn_and_empty_evidence_is_dict(self):
        calls = {"closed": 0, "rolled_back": 0, "connects": 0}

        class FakeCursor:
            def __init__(self, fail_once: bool):
                self._fail_once = fail_once
                self._last = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                if "SELECT event_id" in sql and self._fail_once:
                    raise RuntimeError("dropped connection")
                if "SELECT event_id" in sql:
                    self._last = [
                        (
                            "ev-1", "sig", "act", "failure", "mock-v1", "mock-provider",
                            "user:u1", "t1", 3, 0.9, "confirmed", "active", "loop", "stop",
                            "", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00",
                        )
                    ]
                else:
                    self._last = []

            def fetchall(self):
                return self._last

            def fetchone(self):
                return self._last[0] if self._last else None

        class FakeConn:
            def __init__(self, fail_query_once: bool):
                self.closed = False
                self._fail_query_once = fail_query_once

            def cursor(self):
                return FakeCursor(self._fail_query_once)

            def commit(self):
                pass

            def rollback(self):
                calls["rolled_back"] += 1

            def close(self):
                self.closed = True
                calls["closed"] += 1

        def connect_fn(_dsn: str):
            calls["connects"] += 1
            return FakeConn(fail_query_once=(calls["connects"] == 1))

        db = PostgresLedgerDB("postgresql://u:p@localhost:5432/db", connect_fn=connect_fn)
        events = db.list_loop_events(limit=10)
        assert calls["rolled_back"] >= 1
        assert calls["closed"] >= 1
        assert calls["connects"] == 2
        assert len(events) == 1
        assert events[0]["evidence"] == {}
        assert db.get_loop_event("ev-1")["evidence"] == {}


class TestProviderCostAndMetadataFixes:
    def test_ollama_estimated_flag_is_thread_local(self):
        adapter = OllamaProviderAdapter()
        adapter.last_usage_was_estimated = True
        other_thread_value = {}

        def worker():
            other_thread_value["initial"] = adapter.last_usage_was_estimated
            adapter.last_usage_was_estimated = False
            other_thread_value["after"] = adapter.last_usage_was_estimated

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        assert other_thread_value["initial"] is False
        assert other_thread_value["after"] is False
        assert adapter.last_usage_was_estimated is True

    def test_cost_summary_matches_cost_analytics_and_rejects_non_finite_pricing(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            # Non-finite pricing must be rejected with 400 (never 500)
            for bad_val in ("NaN", "Infinity", "-Infinity"):
                r = client.post(
                    "/api/v1/analytics/pricing",
                    json={
                        "model": "gpt-4o-mini",
                        "provider": "openai",
                        "input_per_million_usd": bad_val,
                        "output_per_million_usd": "1.00",
                    },
                )
                assert r.status_code == 400

            # Seed one simulated mock-v1 record
            tracker.store._ledger.save(
                UsageRecord(
                    request_id="req-mock-1",
                    model="mock-v1",
                    provider="mock-provider",
                    started_at=datetime.now(timezone.utc),
                    duration_ms=10.0,
                    prompt_tokens=1000,
                    completion_tokens=1000,
                    total_tokens=2000,
                    tokens_are_estimated=True,
                    status=RequestStatus.SUCCESS,
                    language="python",
                )
            )
            costs_before = client.get("/api/v1/analytics/costs").json()
            assert costs_before["cost_basis"] == "simulated"
            assert costs_before["is_estimated"] is False

            # Override mock-v1 pricing; summary and cost analytics must agree
            upd = client.post(
                "/api/v1/analytics/pricing",
                json={
                    "model": "mock-v1",
                    "provider": "mock-provider",
                    "input_per_million_usd": "10.00",
                    "output_per_million_usd": "20.00",
                },
            )
            assert upd.status_code == 200

            summary = client.get("/api/v1/usage/summary").json()
            costs_after = client.get("/api/v1/analytics/costs").json()
            assert summary["cost_summary"]["total_cost_usd"] == costs_after["totals"]["total_cost_usd"]
            assert costs_after["cost_basis"] == "estimated"
            assert costs_after["is_estimated"] is True

            # Restore original pricing overrides so subsequent tests see default registry labels.
            runtime_monitor._pricing_overrides.pop("mock-v1", None)

    def test_gateway_budget_failure_records_language_and_user_id(self):
        tracker.store.clear()
        bg = TokenBudgetGuardian(
            BudgetConfig(
                request_token_limit=5,
                task_token_limit=5,
                agent_token_limit=5,
                global_token_limit=5,
            )
        )
        req = GatewayRequest(
            request_id="req-budget-meta-1",
            model="mock-v1",
            messages=[Message(role=Role.user, content="```go\npackage main\n```")],
            max_tokens=16,
            agent_id="user:u-meta",
            language="go",
            user_id="u-meta",
        )
        with pytest.raises(Exception):
            dispatch(req, budget_guardian=bg)

        recs = [r for r in tracker.store.all_records() if r.request_id == "req-budget-meta-1"]
        assert len(recs) == 1
        assert recs[0].status == RequestStatus.BUDGET_EXCEEDED
        assert recs[0].language == "go"
        assert recs[0].user_id == "u-meta"

    def test_non_admin_budget_uses_canonical_warning_levels(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "local")
        monkeypatch.setattr(settings, "auth_secret", SecretStr("x" * 32))
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"username": "budgetu", "password": "Password123!"},
            ).json()
            tok = reg["access_token"]
            uid = reg["user_id"]

            tracker.store._ledger.save(
                UsageRecord(
                    request_id="req-bud-1",
                    model="mock-v1",
                    provider="mock-provider",
                    started_at=datetime.now(timezone.utc),
                    duration_ms=5.0,
                    prompt_tokens=500,
                    completion_tokens=450,
                    total_tokens=950,
                    tokens_are_estimated=True,
                    status=RequestStatus.SUCCESS,
                    user_id=uid,
                )
            )
            upd = client.post(
                "/api/v1/budget/config",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "request_token_limit": 1000,
                    "task_token_limit": 1000,
                    "agent_token_limit": 1000,
                    "global_token_limit": 1000,
                },
            ).json()
            assert upd["global_budget"]["warning_level"] == "strong_warning"

            get_b = client.get(
                "/api/v1/budget",
                headers={"Authorization": f"Bearer {tok}"},
            ).json()
            assert get_b["global_budget"]["warning_level"] == "strong_warning"

    def test_postgres_create_user_distinguishes_unique_violation_from_outage(self):
        class UniqueViolation(Exception):
            pass

        class FakeCursor:
            def __init__(self, exc_to_raise: Exception | None):
                self._exc = exc_to_raise
                self.rowcount = 1

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                if "INSERT INTO users" in sql and self._exc is not None:
                    raise self._exc

        class FakeConn:
            def __init__(self, exc_to_raise: Exception | None):
                self.closed = False
                self._exc = exc_to_raise

            def cursor(self):
                return FakeCursor(self._exc)

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                self.closed = True

        db_dup = PostgresLedgerDB(
            "postgresql://u:p@localhost:5432/db",
            connect_fn=lambda _dsn: FakeConn(UniqueViolation("dup")),
        )
        with pytest.raises(DuplicateUserError):
            db_dup.create_user(
                user_id="u1",
                username="dupuser",
                email=None,
                password_hash="h",
            )

        db_err = PostgresLedgerDB(
            "postgresql://u:p@localhost:5432/db",
            connect_fn=lambda _dsn: FakeConn(RuntimeError("db down")),
        )
        with pytest.raises(LedgerError) as exc_info:
            db_err.create_user(
                user_id="u2",
                username="erruser",
                email=None,
                password_hash="h",
            )
        assert not isinstance(exc_info.value, DuplicateUserError)

    def test_cost_analytics_separates_same_model_across_providers(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        monkeypatch.setattr(settings, "db_path", ":memory:")
        rate_limiter.clear()
        tracker.store.clear()

        with TestClient(app) as client:
            now = datetime.now(timezone.utc)
            tracker.store._ledger.save(
                UsageRecord(
                    request_id="req-pm-1",
                    model="shared-model",
                    provider="provider-a",
                    started_at=now,
                    duration_ms=5.0,
                    prompt_tokens=100,
                    completion_tokens=50,
                    total_tokens=150,
                    tokens_are_estimated=False,
                    status=RequestStatus.SUCCESS,
                )
            )
            tracker.store._ledger.save(
                UsageRecord(
                    request_id="req-pm-2",
                    model="shared-model",
                    provider="provider-b",
                    started_at=now,
                    duration_ms=5.0,
                    prompt_tokens=200,
                    completion_tokens=100,
                    total_tokens=300,
                    tokens_are_estimated=False,
                    status=RequestStatus.SUCCESS,
                )
            )
            data = client.get("/api/v1/analytics/costs").json()
            assert len(data["by_model"]) == 2
            assert {m["provider"] for m in data["by_model"]} == {"provider-a", "provider-b"}
