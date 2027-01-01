"""
Security and integration tests for Google OAuth 2.0 / OIDC (PKCE + state + nonce).

All external Google HTTP calls are mocked using RSA keypairs generated in-memory
at test time — no live Google credentials or network calls required.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import time
from typing import Any, Dict, Tuple
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.gateway import tracker as _tracker
from app.gateway.persistence import LedgerDB
from app.main import app
from app.security.auth import hash_password, issue_local_token
from app.security.google_oauth import (
    reset_google_oauth_stores,
    set_google_jwks_override,
    set_google_token_exchange_override,
)
from app.security.middleware import rate_limiter

CLIENT_ID = "1234567890-tokenfuse-test.apps.googleusercontent.com"
CLIENT_SECRET = "google-test-secret-never-exposed-to-frontend"
REDIRECT_URI = "https://api.tokenfuse.test/api/v1/auth/google/callback"
FRONTEND_ORIGIN = "https://senthilmurgansenthil8-wq.github.io"
FRONTEND_CALLBACK = f"{FRONTEND_ORIGIN}/TOKENFUSE/"
TEST_AUTH_SECRET = "x" * 48


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_rsa_keypair(kid: str = "google-kid-1") -> Tuple[rsa.RSAPrivateKey, Dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    n_bytes = pub_numbers.n.to_bytes((pub_numbers.n.bit_length() + 7) // 8, "big")
    e_bytes = pub_numbers.e.to_bytes((pub_numbers.e.bit_length() + 7) // 8, "big")
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64url(n_bytes),
        "e": _b64url(e_bytes),
    }
    return private_key, jwk


def _sign_id_token(
    private_key: rsa.RSAPrivateKey,
    payload: Dict[str, Any],
    *,
    kid: str = "google-kid-1",
    alg: str = "RS256",
) -> str:
    header = {"alg": alg, "typ": "JWT", "kid": kid}
    signing_input = (
        f"{_b64url(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    ).encode("ascii")
    sig = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input.decode('ascii')}.{_b64url(sig)}"


def _base_google_claims(
    nonce: str,
    *,
    sub: str = "google-sub-1001",
    email: str = "alice.google@example.com",
    email_verified: bool = True,
    iss: str = "https://accounts.google.com",
    aud: str = CLIENT_ID,
    azp: str | None = CLIENT_ID,
    exp_offset: int = 300,
) -> Dict[str, Any]:
    now = int(time.time())
    claims: Dict[str, Any] = {
        "iss": iss,
        "sub": sub,
        "aud": aud,
        "email": email,
        "email_verified": email_verified,
        "nonce": nonce,
        "name": "Alice Google",
        "iat": now,
        "exp": now + exp_offset,
    }
    if azp is not None:
        claims["azp"] = azp
    return claims


@pytest.fixture()
def google_env(monkeypatch: pytest.MonkeyPatch):
    private_key, jwk = _generate_rsa_keypair()
    other_private_key, _ = _generate_rsa_keypair(kid="google-kid-1")

    ledger = LedgerDB(":memory:")
    orig_ledger = _tracker.store._ledger
    _tracker.store._ledger = ledger

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "auth_mode", "local")
    monkeypatch.setattr(settings, "auth_secret", SecretStr(TEST_AUTH_SECRET))
    monkeypatch.setattr(settings, "google_oauth_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_oauth_client_secret", SecretStr(CLIENT_SECRET))
    monkeypatch.setattr(settings, "google_oauth_redirect_uri", REDIRECT_URI)
    monkeypatch.setattr(settings, "cors_origins", FRONTEND_ORIGIN)

    rate_limiter.clear()
    reset_google_oauth_stores()
    set_google_jwks_override(lambda: {"keys": [jwk]})

    client = TestClient(app)
    try:
        yield {
            "client": client,
            "ledger": ledger,
            "private_key": private_key,
            "other_private_key": other_private_key,
            "jwk": jwk,
        }
    finally:
        set_google_jwks_override(None)
        set_google_token_exchange_override(None)
        reset_google_oauth_stores()
        rate_limiter.clear()
        _tracker.store._ledger = orig_ledger
        ledger.close()


def _start_flow(client: TestClient, link_token: str | None = None) -> Tuple[str, str, str]:
    params: Dict[str, str] = {"redirect_to": FRONTEND_CALLBACK}
    if link_token:
        params["link_token"] = link_token
    resp = client.get("/api/v1/auth/google/start", params=params, follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers.get("cache-control") == "no-store"
    location = resp.headers["location"]
    assert CLIENT_SECRET not in location
    parsed = urlparse(location)
    assert parsed.scheme == "https"
    assert parsed.netloc == "accounts.google.com"
    assert parsed.path == "/o/oauth2/v2/auth"
    qs = parse_qs(parsed.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["client_id"] == [CLIENT_ID]
    assert qs["redirect_uri"] == [REDIRECT_URI]
    assert qs["response_type"] == ["code"]
    assert "openid" in qs["scope"][0]
    assert "email" in qs["scope"][0]
    return qs["state"][0], qs["nonce"][0], qs["code_challenge"][0]


def test_auth_config_google_enabled_flag_and_https_requirement(
    google_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client = google_env["client"]
    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200
    body = resp.json()
    assert body["google_login_enabled"] is True
    assert CLIENT_SECRET not in resp.text

    # In production, HTTP redirect URI disables Google OAuth safely.
    monkeypatch.setattr(settings, "google_oauth_redirect_uri", "http://api.tokenfuse.test/callback")
    resp_http = client.get("/api/v1/auth/config")
    assert resp_http.status_code == 200
    assert resp_http.json()["google_login_enabled"] is False

    # Missing client secret also disables Google OAuth.
    monkeypatch.setattr(settings, "google_oauth_redirect_uri", REDIRECT_URI)
    monkeypatch.setattr(settings, "google_oauth_client_secret", SecretStr(""))
    resp_missing = client.get("/api/v1/auth/config")
    assert resp_missing.status_code == 200
    assert resp_missing.json()["google_login_enabled"] is False


def test_google_start_blocks_open_redirect(google_env):
    client = google_env["client"]
    resp = client.get(
        "/api/v1/auth/google/start",
        params={"redirect_to": "https://evil.example.com/steal"},
        follow_redirects=False,
    )
    assert resp.status_code == 400

    # HTTP frontend redirect rejected in production.
    resp_http = client.get(
        "/api/v1/auth/google/start",
        params={"redirect_to": "http://senthilmurgansenthil8-wq.github.io/TOKENFUSE/"},
        follow_redirects=False,
    )
    assert resp_http.status_code == 400


def test_google_oauth_new_user_flow_pkce_and_single_use_handoff(google_env):
    client = google_env["client"]
    private_key = google_env["private_key"]

    state, nonce, code_challenge = _start_flow(client)
    seen_exchange: Dict[str, str] = {}

    def fake_exchange(payload: Dict[str, str]) -> Dict[str, Any]:
        seen_exchange.update(payload)
        computed = _b64url(hashlib.sha256(payload["code_verifier"].encode("ascii")).digest())
        assert computed == code_challenge
        assert payload["client_secret"] == CLIENT_SECRET
        assert payload["code"] == "google-auth-code-xyz"
        return {
            "id_token": _sign_id_token(private_key, _base_google_claims(nonce)),
        }

    set_google_token_exchange_override(fake_exchange)

    cb = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code-xyz", "state": state},
        follow_redirects=False,
    )
    assert cb.status_code == 302
    assert cb.headers.get("cache-control") == "no-store"
    cb_url = urlparse(cb.headers["location"])
    assert f"{cb_url.scheme}://{cb_url.netloc}{cb_url.path}" == FRONTEND_CALLBACK
    qs = parse_qs(cb_url.query)
    handoff_code = qs["google_code"][0]
    # Raw JWT must never appear in the redirect URL.
    assert "eyJ" not in cb.headers["location"]

    # Replay of the same OAuth state must fail.
    cb_replay = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code-xyz", "state": state},
        follow_redirects=False,
    )
    assert cb_replay.status_code == 302
    assert "google_error=invalid_state" in cb_replay.headers["location"]

    # Exchange single-use handoff code for TOKENFUSE JWT.
    ex = client.post("/api/v1/auth/google/exchange", json={"code": handoff_code})
    assert ex.status_code == 200
    token_data = ex.json()
    assert token_data["is_admin"] is False
    assert token_data["token_type"] == "Bearer"

    # Second exchange with the same handoff code must fail.
    ex_replay = client.post("/api/v1/auth/google/exchange", json={"code": handoff_code})
    assert ex_replay.status_code == 401

    # Verify /auth/me accepts the issued session token.
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token_data['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["authenticated"] is True
    assert me.json()["email"] == "alice.google@example.com"
    assert me.json()["is_admin"] is False

    # Google-only user must not be able to log in with a password.
    pw_attempt = client.post(
        "/api/v1/auth/login",
        json={"username": token_data["username"], "password": "any-password-123"},
    )
    assert pw_attempt.status_code == 401


def test_google_oauth_cancelled_and_invalid_state(google_env):
    client = google_env["client"]
    state, _, _ = _start_flow(client)

    cancelled = client.get(
        "/api/v1/auth/google/callback",
        params={"error": "access_denied", "state": state},
        follow_redirects=False,
    )
    assert cancelled.status_code == 302
    assert "google_error=access_denied" in cancelled.headers["location"]

    invalid = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "abc", "state": "forged-state"},
        follow_redirects=False,
    )
    assert invalid.status_code == 302
    assert "google_error=invalid_state" in invalid.headers["location"]


@pytest.mark.parametrize(
    "tamper_case,expected_code",
    [
        ("bad_signature", "invalid_id_token"),
        ("wrong_issuer", "invalid_id_token"),
        ("wrong_aud", "invalid_id_token"),
        ("wrong_azp", "invalid_id_token"),
        ("expired", "invalid_id_token"),
        ("wrong_alg", "invalid_id_token"),
        ("wrong_nonce", "invalid_nonce"),
        ("unverified_email", "email_not_verified"),
    ],
)
def test_google_oauth_rejects_invalid_id_tokens(google_env, tamper_case: str, expected_code: str):
    client = google_env["client"]
    private_key = google_env["private_key"]
    other_key = google_env["other_private_key"]
    state, nonce, _ = _start_flow(client)

    claims = _base_google_claims(nonce)
    signing_key = private_key
    alg = "RS256"

    if tamper_case == "bad_signature":
        signing_key = other_key
    elif tamper_case == "wrong_issuer":
        claims["iss"] = "https://evil.example.com"
    elif tamper_case == "wrong_aud":
        claims["aud"] = "different-client-id.apps.googleusercontent.com"
    elif tamper_case == "wrong_azp":
        claims["azp"] = "different-client-id.apps.googleusercontent.com"
    elif tamper_case == "expired":
        claims["exp"] = int(time.time()) - 300
    elif tamper_case == "wrong_alg":
        alg = "HS256"
    elif tamper_case == "wrong_nonce":
        claims["nonce"] = "tampered-nonce"
    elif tamper_case == "unverified_email":
        claims["email_verified"] = False

    token = _sign_id_token(signing_key, claims, alg=alg)
    set_google_token_exchange_override(lambda _payload: {"id_token": token})

    cb = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-123", "state": state},
        follow_redirects=False,
    )
    assert cb.status_code == 302
    assert f"google_error={expected_code}" in cb.headers["location"]


def test_google_oauth_account_takeover_prevention_and_explicit_linking(google_env):
    client = google_env["client"]
    ledger = google_env["ledger"]
    private_key = google_env["private_key"]

    # Create a local account with an UNVERIFIED self-asserted email.
    ledger.create_user(
        user_id="usr-local-victim",
        username="victim_local",
        email="victim@example.com",
        password_hash=hash_password("StrongLocalPass123!"),
        role="admin",
        email_verified=False,
    )

    # 1. Silent Google sign-in MUST NOT auto-link to an unverified local password account.
    state1, nonce1, _ = _start_flow(client)
    set_google_token_exchange_override(
        lambda _p: {
            "id_token": _sign_id_token(
                private_key,
                _base_google_claims(nonce1, sub="google-sub-victim", email="victim@example.com"),
            )
        }
    )
    cb_blocked = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-a", "state": state1},
        follow_redirects=False,
    )
    assert cb_blocked.status_code == 302
    assert "google_error=unverified_email_exists" in cb_blocked.headers["location"]
    assert ledger.get_user_by_id("usr-local-victim")["google_sub"] is None

    # 2. Explicit authenticated linking succeeds and preserves existing user_id & role.
    local_jwt = issue_local_token(
        user_id="usr-local-victim",
        username="victim_local",
        email="victim@example.com",
        role="admin",
    )
    prep = client.post(
        "/api/v1/auth/google/link/prepare",
        headers={"Authorization": f"Bearer {local_jwt}"},
    )
    assert prep.status_code == 200
    link_token = prep.json()["link_token"]

    state2, nonce2, _ = _start_flow(client, link_token=link_token)
    set_google_token_exchange_override(
        lambda _p: {
            "id_token": _sign_id_token(
                private_key,
                _base_google_claims(nonce2, sub="google-sub-victim", email="victim@example.com"),
            )
        }
    )
    cb_link = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-b", "state": state2},
        follow_redirects=False,
    )
    assert cb_link.status_code == 302
    handoff = parse_qs(urlparse(cb_link.headers["location"]).query)["google_code"][0]
    ex = client.post("/api/v1/auth/google/exchange", json={"code": handoff})
    assert ex.status_code == 200
    assert ex.json()["user_id"] == "usr-local-victim"
    assert ex.json()["is_admin"] is True

    # 3. Link token is single-use.
    reused = client.get(
        "/api/v1/auth/google/start",
        params={"redirect_to": FRONTEND_CALLBACK, "link_token": link_token},
        follow_redirects=False,
    )
    assert reused.status_code == 302
    assert "google_error=invalid_link_token" in reused.headers["location"]

    # 4. Returning Google user matches on google_sub and keeps user_id & role.
    state3, nonce3, _ = _start_flow(client)
    set_google_token_exchange_override(
        lambda _p: {
            "id_token": _sign_id_token(
                private_key,
                _base_google_claims(nonce3, sub="google-sub-victim", email="new-primary@example.com"),
            )
        }
    )
    cb_return = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-c", "state": state3},
        follow_redirects=False,
    )
    handoff3 = parse_qs(urlparse(cb_return.headers["location"]).query)["google_code"][0]
    ex3 = client.post("/api/v1/auth/google/exchange", json={"code": handoff3})
    assert ex3.status_code == 200
    assert ex3.json()["user_id"] == "usr-local-victim"
    assert ex3.json()["is_admin"] is True

    # 5. Another local user cannot link the same google_sub.
    ledger.create_user(
        user_id="usr-other",
        username="other_user",
        email="other@example.com",
        password_hash=hash_password("OtherPass123!"),
        role="user",
    )
    other_jwt = issue_local_token(user_id="usr-other", username="other_user", role="user")
    prep_other = client.post(
        "/api/v1/auth/google/link/prepare",
        headers={"Authorization": f"Bearer {other_jwt}"},
    )
    state4, nonce4, _ = _start_flow(client, link_token=prep_other.json()["link_token"])
    set_google_token_exchange_override(
        lambda _p: {
            "id_token": _sign_id_token(
                private_key,
                _base_google_claims(nonce4, sub="google-sub-victim", email="victim@example.com"),
            )
        }
    )
    cb_conflict = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-d", "state": state4},
        follow_redirects=False,
    )
    assert cb_conflict.status_code == 302
    assert "google_error=google_already_linked" in cb_conflict.headers["location"]


def test_google_oauth_preserves_local_auth_and_auto_links_verified_email(google_env):
    client = google_env["client"]
    ledger = google_env["ledger"]
    private_key = google_env["private_key"]

    # Local registration and login keep working seamlessly.
    reg = client.post(
        "/api/v1/auth/register",
        json={"username": "localdev", "password": "Password123!", "email": "local@example.com"},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "localdev", "password": "Password123!"},
    )
    assert login.status_code == 200

    # Existing verified email account with no google_sub CAN safely auto-link.
    ledger.create_user(
        user_id="usr-verified",
        username="verified_user",
        email="verified@example.com",
        password_hash=hash_password("VerifiedPass123!"),
        role="user",
        email_verified=True,
    )
    state, nonce, _ = _start_flow(client)
    set_google_token_exchange_override(
        lambda _p: {
            "id_token": _sign_id_token(
                private_key,
                _base_google_claims(nonce, sub="google-sub-verified", email="verified@example.com"),
            )
        }
    )
    cb = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "code-v", "state": state},
        follow_redirects=False,
    )
    handoff = parse_qs(urlparse(cb.headers["location"]).query)["google_code"][0]
    ex = client.post("/api/v1/auth/google/exchange", json={"code": handoff})
    assert ex.status_code == 200
    assert ex.json()["user_id"] == "usr-verified"
    assert ledger.get_user_by_id("usr-verified")["google_sub"] == "google-sub-verified"


def test_sqlite_additive_migration_for_existing_users_table(tmp_path):
    db_file = tmp_path / "legacy_users.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE users (
            user_id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            email TEXT,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO users VALUES ('u1', 'legacy', 'legacy@example.com', 'pbkdf2_sha256$210000$aa$bb', 'user', '2026-01-01T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    ledger = LedgerDB(str(db_file))
    try:
        user = ledger.get_user_by_username("legacy")
        assert user is not None
        assert user["user_id"] == "u1"
        assert user["google_sub"] is None
        assert user["email_verified"] is False
    finally:
        ledger.close()
