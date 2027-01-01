"""
Authentication endpoints for TOKENFUSE (Phase 5).

- GET  /api/v1/auth/config     (public — non-secret Cognito / auth-mode config for frontend PKCE)
- POST /api/v1/auth/dev-login  (dev-only — forbidden in production; never grants admin from body)
- GET  /api/v1/auth/me         (authenticated — returns verified caller identity)
"""

from __future__ import annotations

import hashlib
import uuid
from typing import List, Optional

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.gateway import tracker as _tracker
from app.gateway.persistence import DuplicateUserError, LedgerError
from app.security.auth import (
    AuthenticatedUser,
    hash_password,
    issue_dev_token,
    issue_local_token,
    require_authenticated_user,
    resolve_auth_mode,
    verify_password,
)
from app.security.google_oauth import (
    GoogleOAuthError,
    consume_google_link_token,
    consume_handoff_code,
    consume_oauth_state,
    create_google_authorization_request,
    default_frontend_redirect_uri,
    exchange_code_for_tokens,
    is_google_oauth_configured,
    prepare_google_link_token,
    resolve_or_create_google_user,
    store_handoff_code,
    validate_frontend_redirect_uri,
    verify_google_id_token,
)
from app.security.middleware import rate_limiter

router = APIRouter()

# Precomputed once at import time to equalize PBKDF2 work when a username does not exist.
_DUMMY_PASSWORD_HASH = hash_password("__tokenfuse_timing_equalizer__")


def _normalize_optional_email(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@") or " " in cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid email address format.",
        )
    local, _, domain = cleaned.partition("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid email address format.",
        )
    return cleaned


class AuthConfigOut(BaseModel):
    model_config = {"extra": "forbid"}

    auth_mode: str
    auth_required: bool
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    cognito_domain: str = ""
    dev_login_enabled: bool = False
    local_login_enabled: bool = False
    google_login_enabled: bool = False


class GoogleExchangeRequest(BaseModel):
    model_config = {"extra": "forbid"}

    code: str = Field(..., min_length=16, max_length=256)


class GoogleLinkPrepareResponse(BaseModel):
    model_config = {"extra": "forbid"}

    link_token: str
    expires_in: int = 120


class LocalRegisterRequest(BaseModel):
    model_config = {"extra": "forbid"}

    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    email: Optional[str] = Field(default=None, max_length=128)


class LocalLoginRequest(BaseModel):
    model_config = {"extra": "forbid"}

    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class LocalAuthResponse(BaseModel):
    model_config = {"extra": "forbid"}

    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user_id: str
    username: str
    is_admin: bool = False


class DevLoginRequest(BaseModel):
    model_config = {"extra": "forbid"}

    username: str = Field(..., min_length=2, max_length=64)
    email: Optional[str] = Field(default=None, max_length=128)


class DevLoginResponse(BaseModel):
    model_config = {"extra": "forbid"}

    access_token: str
    token_type: str = "Bearer"
    expires_in: int = 3600
    user_id: str
    username: str
    is_admin: bool = False


class AuthMeOut(BaseModel):
    model_config = {"extra": "forbid"}

    authenticated: bool
    user_id: Optional[str] = None
    username: Optional[str] = None
    email: Optional[str] = None
    groups: List[str] = Field(default_factory=list)
    is_admin: bool = False
    auth_mode: str


@router.get("/auth/config", response_model=AuthConfigOut, tags=["Auth"])
def get_auth_config() -> AuthConfigOut:
    """Return public, non-secret authentication configuration for the frontend."""
    mode = resolve_auth_mode()
    is_prod = (settings.environment or "").strip().lower() == "production"
    return AuthConfigOut(
        auth_mode=mode,
        auth_required=(mode != "none"),
        cognito_region=settings.cognito_region.strip() if mode == "cognito" else "",
        cognito_user_pool_id=settings.cognito_user_pool_id.strip() if mode == "cognito" else "",
        cognito_app_client_id=settings.cognito_app_client_id.strip() if mode == "cognito" else "",
        cognito_domain=settings.cognito_domain.strip() if mode == "cognito" else "",
        dev_login_enabled=(mode == "dev" and not is_prod),
        local_login_enabled=(mode == "local"),
        google_login_enabled=(is_google_oauth_configured() and mode == "local"),
    )


@router.post("/auth/register", response_model=LocalAuthResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
def local_register(body: LocalRegisterRequest) -> LocalAuthResponse:
    """
    Application-managed user registration (`AUTH_MODE=local`, non-AWS).
    Always assigns standard `user` role; never trusts role/admin from request input.
    """
    mode = resolve_auth_mode()
    if mode != "local":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local account registration is disabled.",
        )

    ledger = _tracker.store._ledger
    if ledger is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User persistence store is unavailable.",
        )

    clean_user = body.username.strip().lower()
    if len(clean_user) < 2:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Username is too short.")
    clean_email = _normalize_optional_email(body.email)

    user_id = f"usr-{uuid.uuid4().hex[:16]}"
    pw_hash = hash_password(body.password)
    try:
        created = ledger.create_user(
            user_id=user_id,
            username=clean_user,
            email=clean_email,
            password_hash=pw_hash,
            role="user",
        )
    except DuplicateUserError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with that username already exists.",
        ) from exc
    except LedgerError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to persist new user account. Please retry later.",
        ) from exc

    ttl = max(60, settings.auth_token_ttl_seconds)
    token = issue_local_token(
        user_id=created["user_id"],
        username=created["username"],
        email=created["email"],
        role="user",
        expires_in_seconds=ttl,
    )
    return LocalAuthResponse(
        access_token=token,
        expires_in=ttl,
        user_id=created["user_id"],
        username=created["username"],
        is_admin=False,
    )


@router.post("/auth/login", response_model=LocalAuthResponse, tags=["Auth"])
def local_login(body: LocalLoginRequest) -> LocalAuthResponse:
    """
    Application-managed password login (`AUTH_MODE=local`, non-AWS)
    with per-username failed-attempt brute-force protection.
    """
    mode = resolve_auth_mode()
    if mode != "local":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local login is disabled.",
        )

    ledger = _tracker.store._ledger
    if ledger is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User persistence store is unavailable.",
        )

    norm_user = body.username.strip().lower()
    fail_key = f"login-fail:{norm_user}"
    allowed, retry_after = rate_limiter.check(fail_key, 5, window_seconds=300.0)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts for this account. Please retry later.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        record = ledger.get_user_by_username(norm_user)
    except LedgerError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User persistence store is unavailable.",
        ) from exc

    password_ok = verify_password(
        body.password,
        record["password_hash"] if record is not None else _DUMMY_PASSWORD_HASH,
    )
    if record is None or not password_ok:
        rate_limiter.record(fail_key, window_seconds=300.0)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    rate_limiter.reset(fail_key)
    role = str(record.get("role") or "user").strip().lower()
    ttl = max(60, settings.auth_token_ttl_seconds)
    token = issue_local_token(
        user_id=record["user_id"],
        username=record["username"],
        email=record.get("email"),
        role=role,
        expires_in_seconds=ttl,
    )
    return LocalAuthResponse(
        access_token=token,
        expires_in=ttl,
        user_id=record["user_id"],
        username=record["username"],
        is_admin=(role == "admin"),
    )


@router.post("/auth/dev-login", response_model=DevLoginResponse, tags=["Auth"])
def dev_login(body: DevLoginRequest) -> DevLoginResponse:
    """
    Development-only login endpoint (`AUTH_MODE=dev`, non-production only).
    Never grants administrator privileges from request input.
    """
    mode = resolve_auth_mode()
    is_prod = (settings.environment or "").strip().lower() == "production"
    if is_prod or mode != "dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Development login is disabled.",
        )

    clean_user = body.username.strip()
    user_id = "dev-" + hashlib.sha256(clean_user.lower().encode("utf-8")).hexdigest()[:16]
    token = issue_dev_token(
        user_id=user_id,
        username=clean_user,
        email=body.email.strip() if body.email else None,
        groups=[],  # Never trust or grant admin privileges from public login input
    )
    return DevLoginResponse(
        access_token=token,
        user_id=user_id,
        username=clean_user,
        is_admin=False,
    )


@router.get("/auth/me", response_model=AuthMeOut, tags=["Auth"])
def get_me(user: Optional[AuthenticatedUser] = Depends(require_authenticated_user)) -> AuthMeOut:
    """Return the verified identity of the current caller."""
    mode = resolve_auth_mode()
    if user is None:
        return AuthMeOut(authenticated=False, auth_mode=mode)
    return AuthMeOut(
        authenticated=True,
        user_id=user.user_id,
        username=user.username,
        email=user.email,
        groups=sorted(user.groups),
        is_admin=user.is_admin,
        auth_mode=user.auth_mode,
    )


def _google_error_redirect(frontend_uri: Optional[str], error_code: str) -> RedirectResponse:
    target = frontend_uri or default_frontend_redirect_uri()
    if not target:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google sign-in failed ({error_code}).",
        )
    sep = "&" if "?" in target else "?"
    resp = RedirectResponse(
        url=f"{target}{sep}{urlencode({'google_error': error_code})}",
        status_code=status.HTTP_302_FOUND,
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/auth/google/link/prepare", response_model=GoogleLinkPrepareResponse, tags=["Auth"])
def prepare_google_link(
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> GoogleLinkPrepareResponse:
    """
    Issue a short-lived single-use opaque link token so an already-signed-in
    local user can safely link their Google account without placing a Bearer
    JWT in redirect URLs.
    """
    if resolve_auth_mode() != "local" or not is_google_oauth_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on this server.",
        )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to link a Google account.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = prepare_google_link_token(user_id=user.user_id)
    return GoogleLinkPrepareResponse(link_token=token, expires_in=120)


@router.get("/auth/google/start", tags=["Auth"])
def google_oauth_start(
    redirect_to: Optional[str] = Query(default=None, max_length=512),
    link_token: Optional[str] = Query(default=None, max_length=256),
) -> RedirectResponse:
    """
    Initiate Google OAuth 2.0 / OIDC Authorization Code Flow with PKCE (`S256`),
    cryptographic `state`, and `nonce`.
    """
    if resolve_auth_mode() != "local" or not is_google_oauth_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on this server.",
        )
    try:
        safe_frontend_uri = validate_frontend_redirect_uri(redirect_to)
    except GoogleOAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    link_user_id: Optional[str] = None
    if link_token:
        link_user_id = consume_google_link_token(link_token)
        if not link_user_id:
            return _google_error_redirect(safe_frontend_uri, "invalid_link_token")

    try:
        _, auth_url = create_google_authorization_request(
            frontend_redirect_uri=safe_frontend_uri,
            link_user_id=link_user_id,
        )
    except GoogleOAuthError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=exc.message) from exc

    resp = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get("/auth/google/callback", tags=["Auth"])
def google_oauth_callback(
    code: Optional[str] = Query(default=None, max_length=2048),
    state: Optional[str] = Query(default=None, max_length=256),
    error: Optional[str] = Query(default=None, max_length=128),
) -> RedirectResponse:
    """
    Handle Google's OAuth callback server-side: validate single-use `state`,
    exchange authorization code with `client_secret` + PKCE `code_verifier`,
    cryptographically verify Google's RS256 `id_token`, safely resolve/link
    the local user account, and redirect back with a 60s single-use handoff code.
    """
    state_record = consume_oauth_state(state)
    if state_record is None:
        return _google_error_redirect(None, "invalid_state")

    target = state_record.frontend_redirect_uri
    if error:
        safe_err = "access_denied" if error == "access_denied" else "oauth_error"
        return _google_error_redirect(target, safe_err)

    if not code or not code.strip():
        return _google_error_redirect(target, "missing_code")

    if resolve_auth_mode() != "local" or not is_google_oauth_configured():
        return _google_error_redirect(target, "oauth_disabled")

    try:
        tokens = exchange_code_for_tokens(code=code.strip(), code_verifier=state_record.code_verifier)
        identity = verify_google_id_token(
            id_token=tokens["id_token"],
            expected_nonce=state_record.nonce,
        )
        user_record = resolve_or_create_google_user(
            _tracker.store._ledger,
            identity,
            link_user_id=state_record.link_user_id,
        )
    except GoogleOAuthError as exc:
        return _google_error_redirect(target, exc.code)

    role = str(user_record.get("role") or "user").strip().lower()
    ttl = max(60, settings.auth_token_ttl_seconds)
    access_token = issue_local_token(
        user_id=user_record["user_id"],
        username=user_record["username"],
        email=user_record.get("email"),
        role=role,
        expires_in_seconds=ttl,
    )
    handoff = store_handoff_code(
        {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": ttl,
            "user_id": user_record["user_id"],
            "username": user_record["username"],
            "is_admin": (role == "admin"),
        }
    )
    sep = "&" if "?" in target else "?"
    resp = RedirectResponse(
        url=f"{target}{sep}{urlencode({'google_code': handoff})}",
        status_code=status.HTTP_302_FOUND,
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/auth/google/exchange", response_model=LocalAuthResponse, tags=["Auth"])
def google_oauth_exchange(body: GoogleExchangeRequest) -> LocalAuthResponse:
    """
    Exchange a single-use 60-second opaque handoff code for the TOKENFUSE
    access token response (keeps JWTs out of URLs and browser history).
    """
    if resolve_auth_mode() != "local":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google authentication is disabled.",
        )
    payload = consume_handoff_code(body.code)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Google sign-in code. Please try again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return LocalAuthResponse(**payload)
