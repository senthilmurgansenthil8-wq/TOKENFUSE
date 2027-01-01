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

from fastapi import APIRouter, Depends, HTTPException, status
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
