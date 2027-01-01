"""
Authentication and authorization layer for TOKENFUSE (Phase 5).

Supports:
- Production Amazon Cognito User Pools RS256 JWT verification via JWKS.
- Explicit development-only HS256 test authentication (`auth_mode="dev"`),
  which is strictly forbidden when `environment == "production"`.
- Deny-by-default FastAPI dependencies (`require_authenticated_user`,
  `require_admin`, `get_optional_user`) and resource ownership checks.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)
_PROCESS_DEV_SECRET = secrets.token_urlsafe(32)

_JWKS_CACHE_TTL_SECONDS = 300.0
_jwks_lock = threading.Lock()
_jwks_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}

# Optional test hook to inject JWKS without network calls.
_jwks_override: Optional[Callable[[str], Dict[str, Any]]] = None


def set_jwks_override(fn: Optional[Callable[[str], Dict[str, Any]]]) -> None:
    """Test helper to inject mock JWKS responses without external HTTP calls."""
    global _jwks_override
    _jwks_override = fn
    with _jwks_lock:
        _jwks_cache.clear()


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified caller identity derived strictly from a validated token."""

    user_id: str
    username: str
    email: Optional[str]
    groups: FrozenSet[str]
    is_admin: bool
    auth_mode: str


def resolve_auth_mode() -> str:
    """
    Determine the active auth mode and fail closed in production.

    In production (`environment == "production"`):
    - `dev` or `none` auth modes are strictly forbidden.
    - `local` requires `AUTH_SECRET` (>= 32 chars).
    - `cognito` requires Cognito region, user pool ID, and app client ID.
    """
    env = (settings.environment or "development").strip().lower()
    mode = (settings.auth_mode or "none").strip().lower()

    if env == "production":
        if mode not in ("local", "cognito"):
            raise RuntimeError(
                "Production environment requires AUTH_MODE=local or AUTH_MODE=cognito; dev/disabled auth is forbidden."
            )
        if mode == "local":
            if len(settings.auth_secret.get_secret_value().strip()) < 32:
                raise RuntimeError(
                    "Production environment with AUTH_MODE=local requires AUTH_SECRET of at least 32 characters."
                )
            return "local"
        if not (
            settings.cognito_region.strip()
            and settings.cognito_user_pool_id.strip()
            and settings.cognito_app_client_id.strip()
        ):
            raise RuntimeError(
                "Production environment requires COGNITO_REGION, COGNITO_USER_POOL_ID, and COGNITO_APP_CLIENT_ID."
            )
        return "cognito"

    if mode not in ("none", "dev", "local", "cognito"):
        raise RuntimeError(f"Unsupported AUTH_MODE '{mode}'. Expected none, dev, local, or cognito.")
    return mode


def validate_auth_startup_config() -> None:
    """Validate auth configuration at application startup (fail closed in production)."""
    mode = resolve_auth_mode()
    if mode == "cognito" and not (
        settings.cognito_region.strip()
        and settings.cognito_user_pool_id.strip()
        and settings.cognito_app_client_id.strip()
    ):
        raise RuntimeError(
            "AUTH_MODE=cognito requires COGNITO_REGION, COGNITO_USER_POOL_ID, and COGNITO_APP_CLIENT_ID."
        )


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


_PBKDF2_ITERATIONS = 210_000


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-HMAC-SHA256 hash in constant time."""
    try:
        scheme, iter_str, salt_b64, digest_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        if iterations < 100_000:
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(digest_b64)
    except Exception:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def _get_local_auth_secret() -> str:
    configured = settings.auth_secret.get_secret_value().strip()
    if (settings.environment or "").strip().lower() == "production":
        if len(configured) < 32:
            raise RuntimeError("AUTH_SECRET (>= 32 chars) is required in production.")
        return configured
    return configured or _PROCESS_DEV_SECRET


def issue_local_token(
    *,
    user_id: str,
    username: str,
    email: Optional[str] = None,
    role: str = "user",
    expires_in_seconds: Optional[int] = None,
) -> str:
    """Issue a signed HS256 access token for application-managed `auth_mode="local"`."""
    now = int(time.time())
    ttl = expires_in_seconds if expires_in_seconds is not None else max(60, settings.auth_token_ttl_seconds)
    groups = ["admin"] if role == "admin" else []
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "username": username,
        "email": email,
        "role": role,
        "cognito:groups": groups,
        "token_use": "access",
        "iss": "tokenfuse-local-auth",
        "client_id": "tokenfuse-web",
        "iat": now,
        "exp": now + ttl,
    }
    signing_input = (
        f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    sig = hmac.new(
        _get_local_auth_secret().encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def _verify_local_jwt(token: str) -> AuthenticatedUser:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token.")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token encoding.") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token structure.")

    if header.get("alg") != "HS256":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported token algorithm.")

    expected_sig = hmac.new(
        _get_local_auth_secret().encode("utf-8"),
        f"{header_b64}.{payload_b64}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature.")

    now = int(time.time())
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int) or exp < now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired.")
    if payload.get("token_use") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token_use; expected access token.")
    if payload.get("iss") != "tokenfuse-local-auth":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token missing subject claim.")

    role = str(payload.get("role") or "user").strip().lower()
    groups = frozenset(["admin"] if role == "admin" else [])
    return AuthenticatedUser(
        user_id=sub,
        username=str(payload.get("username") or sub),
        email=payload.get("email"),
        groups=groups,
        is_admin=(role == "admin"),
        auth_mode="local",
    )


def _get_dev_secret() -> str:
    configured = settings.dev_auth_secret.get_secret_value().strip()
    return configured or _PROCESS_DEV_SECRET


def issue_dev_token(
    *,
    user_id: str,
    username: str,
    email: Optional[str] = None,
    groups: Optional[List[str]] = None,
    expires_in_seconds: int = 3600,
) -> str:
    """
    Issue a signed HS256 token for explicit `auth_mode="dev"` local testing.
    Never callable in production.
    """
    if (settings.environment or "").strip().lower() == "production":
        raise RuntimeError("Dev tokens cannot be issued in production.")
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "username": username,
        "email": email,
        "cognito:groups": list(groups or []),
        "token_use": "access",
        "iss": "tokenfuse-dev-auth",
        "client_id": "tokenfuse-dev-client",
        "iat": now,
        "exp": now + expires_in_seconds,
    }
    signing_input = (
        f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    sig = hmac.new(
        _get_dev_secret().encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def _verify_dev_jwt(token: str) -> AuthenticatedUser:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token.")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token encoding.") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token structure.")

    if header.get("alg") != "HS256":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported token algorithm.")

    expected_sig = hmac.new(
        _get_dev_secret().encode("utf-8"),
        f"{header_b64}.{payload_b64}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature.")

    now = int(time.time())
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int) or exp < now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired.")
    if payload.get("token_use") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token_use; expected access token.")
    if payload.get("iss") != "tokenfuse-dev-auth":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token missing subject claim.")

    groups = frozenset(str(g) for g in (payload.get("cognito:groups") or []) if g)
    admin_group = settings.cognito_admin_group.strip() or "admin"
    return AuthenticatedUser(
        user_id=sub,
        username=str(payload.get("username") or sub),
        email=payload.get("email"),
        groups=groups,
        is_admin=(admin_group in groups),
        auth_mode="dev",
    )


def _cognito_issuer() -> str:
    return f"https://cognito-idp.{settings.cognito_region.strip()}.amazonaws.com/{settings.cognito_user_pool_id.strip()}"


def _fetch_jwks(issuer: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    if _jwks_override is not None:
        return _jwks_override(issuer)

    now = time.monotonic()
    if not force_refresh:
        with _jwks_lock:
            cached = _jwks_cache.get(issuer)
            if cached and (now - cached[0]) < _JWKS_CACHE_TTL_SECONDS:
                return cached[1]

    jwks_url = f"{issuer}/.well-known/jwks.json"
    try:
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(jwks_url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        logger.error("cognito_jwks_fetch_failed")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unable to verify token signing keys.",
        ) from exc

    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid JWKS payload.")

    with _jwks_lock:
        _jwks_cache[issuer] = (now, data)
    return data


def _jwk_to_rsa_public_key(jwk: Dict[str, Any]) -> rsa.RSAPublicKey:
    if jwk.get("kty") != "RSA" or not jwk.get("n") or not jwk.get("e"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported JWK key type.")
    n_int = int.from_bytes(_b64url_decode(jwk["n"]), "big")
    e_int = int.from_bytes(_b64url_decode(jwk["e"]), "big")
    return rsa.RSAPublicNumbers(e_int, n_int).public_key()


def _verify_cognito_jwt(token: str) -> AuthenticatedUser:
    if not (
        settings.cognito_region.strip()
        and settings.cognito_user_pool_id.strip()
        and settings.cognito_app_client_id.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cognito authentication is not configured.",
        )

    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token.")
    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token encoding.") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token structure.")

    # Explicitly restrict signing algorithm to RS256 (Cognito User Pools standard).
    if header.get("alg") != "RS256":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported token signing algorithm.")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token missing key ID (kid).")

    issuer = _cognito_issuer()
    jwks = _fetch_jwks(issuer)
    matched_jwk = next((k for k in jwks.get("keys", []) if isinstance(k, dict) and k.get("kid") == kid), None)
    if matched_jwk is None:
        # Handle Cognito JWKS key rotation by bypassing the TTL cache once.
        jwks = _fetch_jwks(issuer, force_refresh=True)
        matched_jwk = next((k for k in jwks.get("keys", []) if isinstance(k, dict) and k.get("kid") == kid), None)
    if matched_jwk is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown token signing key.")

    public_key = _jwk_to_rsa_public_key(matched_jwk)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature.") from exc

    now = int(time.time())
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or int(exp) < (now - 30):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired.")
    if payload.get("iss") != issuer:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer.")
    if payload.get("token_use") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token_use; expected access token.")
    if payload.get("client_id") != settings.cognito_app_client_id.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid app client_id.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token missing subject claim.")

    groups = frozenset(str(g) for g in (payload.get("cognito:groups") or []) if g)
    admin_group = settings.cognito_admin_group.strip() or "admin"
    return AuthenticatedUser(
        user_id=sub,
        username=str(payload.get("username") or sub),
        email=payload.get("email"),
        groups=groups,
        is_admin=(admin_group in groups),
        auth_mode="cognito",
    )


def verify_bearer_token(token: str) -> AuthenticatedUser:
    """Verify a bearer token according to the active auth mode."""
    mode = resolve_auth_mode()
    if mode == "cognito":
        return _verify_cognito_jwt(token)
    if mode == "local":
        return _verify_local_jwt(token)
    if mode == "dev":
        return _verify_dev_jwt(token)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication is not enabled.",
    )


async def require_authenticated_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> Optional[AuthenticatedUser]:
    """
    FastAPI dependency enforcing authentication when `auth_mode != "none"`.

    Returns:
        - `AuthenticatedUser` when `auth_mode` is `"cognito"` or `"dev"`.
        - `None` only in legacy local `auth_mode == "none"` (forbidden in production).
    """
    mode = resolve_auth_mode()
    if mode == "none":
        return None

    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        logger.warning("auth_missing_credentials path=%s", request.url.path)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Provide a valid Bearer access token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_bearer_token(credentials.credentials)


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> Optional[AuthenticatedUser]:
    """
    Return the verified caller when a Bearer token is supplied, or None when
    unauthenticated. Never raises when credentials are omitted; invalid tokens
    are treated as unauthenticated (None) so catalog endpoints stay safe.
    """
    mode = resolve_auth_mode()
    if mode == "none":
        return None
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        return None
    try:
        return verify_bearer_token(credentials.credentials)
    except HTTPException:
        return None


async def require_admin(
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Optional[AuthenticatedUser]:
    """
    FastAPI dependency enforcing administrator privileges when auth is active.
    Regular users receive HTTP 403 Forbidden.
    """
    if user is None:
        return None
    if not user.is_admin:
        logger.warning("auth_admin_denied user_id=%s", user.user_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required.",
        )
    return user


def assert_resource_owner(
    *,
    user: Optional[AuthenticatedUser],
    resource_user_id: Optional[str],
) -> None:
    """Enforce that non-admin users can only access their own resources."""
    if user is None or user.is_admin:
        return
    if resource_user_id is None or resource_user_id != user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: resource belongs to another user.",
        )
