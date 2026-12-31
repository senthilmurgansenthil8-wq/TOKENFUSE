"""
Authentication endpoints for TOKENFUSE (Phase 5).

- GET  /api/v1/auth/config     (public — non-secret Cognito / auth-mode config for frontend PKCE)
- POST /api/v1/auth/dev-login  (dev-only — forbidden in production; never grants admin from body)
- GET  /api/v1/auth/me         (authenticated — returns verified caller identity)
"""

from __future__ import annotations

import hashlib
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.config import settings
from app.security.auth import (
    AuthenticatedUser,
    issue_dev_token,
    require_authenticated_user,
    resolve_auth_mode,
)

router = APIRouter()


class AuthConfigOut(BaseModel):
    model_config = {"extra": "forbid"}

    auth_mode: str
    auth_required: bool
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    cognito_domain: str = ""
    dev_login_enabled: bool = False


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
