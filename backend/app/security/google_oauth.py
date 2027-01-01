"""
Google OAuth 2.0 / OpenID Connect (Authorization Code Flow with PKCE).

Security invariants:
- `GOOGLE_OAUTH_CLIENT_SECRET` stays strictly on the backend; never sent to browsers.
- Every login attempt generates a single-use random `state`, `nonce`, and PKCE
  `code_verifier` (`S256` challenge).
- Google `id_token` is verified cryptographically (RS256) against Google's JWKS
  certs (`iss`, `aud`, optional `azp`, `exp`, `iat`, `nonce`, `sub`, `email`,
  `email_verified is True`).
- Frontend callback never receives raw JWTs in URLs; instead it receives a
  60-second single-use opaque handoff code exchanged via POST JSON.
- `redirect_to` is strictly allow-listed against exact origins in `CORS_ORIGINS`
  and must use HTTPS in production.
- Pre-account takeover prevention:
  - Returning Google users match strictly on `google_sub`.
  - Unauthenticated Google Sign-In auto-links an existing email-matched account
    ONLY when that existing account's email is already verified and has no
    conflicting `google_sub`. Unverified local password accounts are NOT
    silently auto-linked; users must authenticate with their password and use
    the explicit authenticated link flow (`prepare_google_link_token`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from app.config import settings
from app.gateway.persistence import DuplicateUserError, LedgerError
from app.logging_config import get_logger
from app.security.auth import (
    _b64url_decode,
    _b64url_encode,
    _jwk_to_rsa_public_key,
)

logger = get_logger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_VALID_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

_STATE_TTL_SECONDS = 600.0  # 10 minutes to complete Google consent screen
_HANDOFF_TTL_SECONDS = 60.0  # 60 seconds single-use exchange code
_LINK_TOKEN_TTL_SECONDS = 120.0  # 2 minutes single-use authenticated link token
_JWKS_TTL_SECONDS = 300.0
_MAX_PENDING_ENTRIES = 2048

_state_lock = threading.Lock()
_pending_states: Dict[str, OAuthStateRecord] = {}
_pending_handoffs: Dict[str, tuple[float, Dict[str, Any]]] = {}
_pending_link_tokens: Dict[str, tuple[float, str]] = {}

_jwks_lock = threading.Lock()
_google_jwks_cache: Optional[tuple[float, Dict[str, Any]]] = None

# Optional test hooks to mock external Google HTTP calls without network access.
_google_jwks_override: Optional[Callable[[], Dict[str, Any]]] = None
_google_token_exchange_override: Optional[Callable[[Dict[str, str]], Dict[str, Any]]] = None


class GoogleOAuthError(Exception):
    """Base error raised during Google OAuth validation or exchange."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class OAuthStateRecord:
    code_verifier: str
    nonce: str
    frontend_redirect_uri: str
    expires_at: float
    link_user_id: Optional[str] = None


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool
    name: Optional[str] = None


def set_google_jwks_override(fn: Optional[Callable[[], Dict[str, Any]]]) -> None:
    """Test helper to inject mock Google JWKS without external HTTP calls."""
    global _google_jwks_override, _google_jwks_cache
    _google_jwks_override = fn
    with _jwks_lock:
        _google_jwks_cache = None


def set_google_token_exchange_override(
    fn: Optional[Callable[[Dict[str, str]], Dict[str, Any]]],
) -> None:
    """Test helper to mock Google's token exchange endpoint."""
    global _google_token_exchange_override
    _google_token_exchange_override = fn


def reset_google_oauth_stores() -> None:
    """Clear in-memory OAuth state, handoff, link, and JWKS caches (used in tests)."""
    global _google_jwks_cache
    with _state_lock:
        _pending_states.clear()
        _pending_handoffs.clear()
        _pending_link_tokens.clear()
    with _jwks_lock:
        _google_jwks_cache = None


def _is_production() -> bool:
    return (settings.environment or "development").strip().lower() == "production"


def _allowed_origins() -> list[str]:
    origins: list[str] = []
    for entry in (settings.cors_origins or "").split(","):
        origin = entry.strip().rstrip("/")
        if not origin or origin == "*":
            continue
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        normalized = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        if normalized not in origins:
            origins.append(normalized)
    return origins


def is_google_oauth_configured() -> bool:
    """Return True only when all required Google OAuth settings are safely configured."""
    client_id = settings.google_oauth_client_id.strip()
    client_secret = settings.google_oauth_client_secret.get_secret_value().strip()
    redirect_uri = settings.google_oauth_redirect_uri.strip()
    if not (client_id and client_secret and redirect_uri):
        return False
    parsed = urlparse(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    if _is_production() and parsed.scheme.lower() != "https":
        logger.warning("google_oauth_insecure_redirect_uri_rejected")
        return False
    return True


def default_frontend_redirect_uri() -> Optional[str]:
    """Return a safe fallback frontend URL derived strictly from CORS_ORIGINS."""
    origins = _allowed_origins()
    if not origins:
        return None
    for origin in origins:
        if _is_production() and not origin.startswith("https://"):
            continue
        return f"{origin}/"
    return None


def validate_frontend_redirect_uri(raw: Optional[str]) -> str:
    """
    Validate the requested post-OAuth frontend redirect URI against the exact
    `CORS_ORIGINS` allow-list to prevent open-redirect vulnerabilities.
    """
    if not raw or not raw.strip():
        fallback = default_frontend_redirect_uri()
        if not fallback:
            raise GoogleOAuthError("invalid_redirect", "No allowed frontend origin is configured.")
        return fallback

    candidate = raw.strip()
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise GoogleOAuthError("invalid_redirect", "Invalid frontend redirect URL.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise GoogleOAuthError("invalid_redirect", "Frontend redirect URL must not contain credentials, query, or fragment.")
    if _is_production() and parsed.scheme.lower() != "https":
        raise GoogleOAuthError("invalid_redirect", "HTTPS redirect URL is required in production.")

    origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    if origin not in _allowed_origins():
        raise GoogleOAuthError("invalid_redirect", "Frontend redirect origin is not permitted.")

    path = parsed.path or "/"
    if not path.startswith("/"):
        raise GoogleOAuthError("invalid_redirect", "Invalid frontend redirect path.")
    if ".." in path or "\\" in path:
        raise GoogleOAuthError("invalid_redirect", "Unsafe frontend redirect path.")
    return f"{origin}{path}"


def _prune_expired(now: float) -> None:
    for key in [k for k, v in _pending_states.items() if v.expires_at < now]:
        _pending_states.pop(key, None)
    for key in [k for k, (exp, _) in _pending_handoffs.items() if exp < now]:
        _pending_handoffs.pop(key, None)
    for key in [k for k, (exp, _) in _pending_link_tokens.items() if exp < now]:
        _pending_link_tokens.pop(key, None)


def _evict_oldest_if_full(mapping: Dict[str, Any]) -> None:
    while len(mapping) >= _MAX_PENDING_ENTRIES:
        oldest_key = next(iter(mapping))
        mapping.pop(oldest_key, None)


def prepare_google_link_token(*, user_id: str) -> str:
    """Issue a short-lived single-use opaque token for authenticated Google account linking."""
    now = time.monotonic()
    token = secrets.token_urlsafe(32)
    with _state_lock:
        _prune_expired(now)
        _evict_oldest_if_full(_pending_link_tokens)
        _pending_link_tokens[token] = (now + _LINK_TOKEN_TTL_SECONDS, user_id)
    return token


def consume_google_link_token(token: str) -> Optional[str]:
    """Consume a single-use account-linking token; return bound user_id or None."""
    now = time.monotonic()
    with _state_lock:
        _prune_expired(now)
        entry = _pending_link_tokens.pop(token, None)
    if entry is None or entry[0] < now:
        return None
    return entry[1]


def create_google_authorization_request(
    *,
    frontend_redirect_uri: str,
    link_user_id: Optional[str] = None,
) -> tuple[str, str]:
    """
    Create and persist server-side PKCE + state + nonce state, returning
    `(state, google_authorization_url)`.
    """
    if not is_google_oauth_configured():
        raise GoogleOAuthError("oauth_disabled", "Google OAuth is not configured on this server.")

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    challenge = _b64url_encode(hashlib.sha256(code_verifier.encode("ascii")).digest())

    now = time.monotonic()
    with _state_lock:
        _prune_expired(now)
        _evict_oldest_if_full(_pending_states)
        _pending_states[state] = OAuthStateRecord(
            code_verifier=code_verifier,
            nonce=nonce,
            frontend_redirect_uri=frontend_redirect_uri,
            expires_at=now + _STATE_TTL_SECONDS,
            link_user_id=link_user_id,
        )

    params = {
        "client_id": settings.google_oauth_client_id.strip(),
        "redirect_uri": settings.google_oauth_redirect_uri.strip(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "access_type": "online",
    }
    return state, f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def consume_oauth_state(state: Optional[str]) -> Optional[OAuthStateRecord]:
    """Atomically pop and validate a single-use OAuth state record."""
    if not state or not state.strip():
        return None
    now = time.monotonic()
    with _state_lock:
        _prune_expired(now)
        record = _pending_states.pop(state.strip(), None)
    if record is None or record.expires_at < now:
        return None
    return record


def store_handoff_code(payload: Dict[str, Any]) -> str:
    """Store an auth response payload behind a 60s single-use opaque code."""
    code = secrets.token_urlsafe(32)
    now = time.monotonic()
    with _state_lock:
        _prune_expired(now)
        _evict_oldest_if_full(_pending_handoffs)
        _pending_handoffs[code] = (now + _HANDOFF_TTL_SECONDS, payload)
    return code


def consume_handoff_code(code: str) -> Optional[Dict[str, Any]]:
    """Atomically consume a single-use handoff code."""
    if not code or not code.strip():
        return None
    now = time.monotonic()
    with _state_lock:
        _prune_expired(now)
        entry = _pending_handoffs.pop(code.strip(), None)
    if entry is None or entry[0] < now:
        return None
    return entry[1]


def _fetch_google_jwks(*, force_refresh: bool = False) -> Dict[str, Any]:
    global _google_jwks_cache
    if _google_jwks_override is not None:
        return _google_jwks_override()

    now = time.monotonic()
    if not force_refresh:
        with _jwks_lock:
            if _google_jwks_cache and (now - _google_jwks_cache[0]) < _JWKS_TTL_SECONDS:
                return _google_jwks_cache[1]

    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(GOOGLE_JWKS_URL)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        logger.error("google_jwks_fetch_failed")
        raise GoogleOAuthError("jwks_unavailable", "Unable to fetch Google signing keys.") from exc

    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise GoogleOAuthError("invalid_jwks", "Google returned an invalid JWKS payload.")

    with _jwks_lock:
        _google_jwks_cache = (now, data)
    return data


def exchange_code_for_tokens(*, code: str, code_verifier: str) -> Dict[str, Any]:
    """Exchange an authorization code + PKCE verifier with Google's token endpoint."""
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": settings.google_oauth_client_id.strip(),
        "client_secret": settings.google_oauth_client_secret.get_secret_value().strip(),
        "redirect_uri": settings.google_oauth_redirect_uri.strip(),
        "code_verifier": code_verifier,
    }
    if _google_token_exchange_override is not None:
        return _google_token_exchange_override(payload)

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                GOOGLE_TOKEN_URL,
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except Exception as exc:
        logger.error("google_token_exchange_network_error")
        raise GoogleOAuthError("token_exchange_failed", "Failed to contact Google token service.") from exc

    if resp.status_code != 200:
        logger.warning("google_token_exchange_rejected status=%d", resp.status_code)
        raise GoogleOAuthError("token_exchange_failed", "Google authorization code exchange failed.")

    try:
        data = resp.json()
    except Exception as exc:
        raise GoogleOAuthError("token_exchange_failed", "Google returned invalid token JSON.") from exc

    if not isinstance(data, dict) or not isinstance(data.get("id_token"), str) or not data["id_token"]:
        raise GoogleOAuthError("missing_id_token", "Google did not return an ID token.")
    return data


def verify_google_id_token(*, id_token: str, expected_nonce: str) -> GoogleIdentity:
    """
    Cryptographically verify a Google OpenID Connect `id_token` (RS256) and return
    the validated `GoogleIdentity`. Never trusts unverified claims.
    """
    parts = id_token.split(".")
    if len(parts) != 3:
        raise GoogleOAuthError("invalid_id_token", "Malformed Google ID token.")
    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token encoding.") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token structure.")

    if header.get("alg") != "RS256":
        raise GoogleOAuthError("invalid_id_token", "Unsupported Google ID token algorithm.")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid.strip():
        raise GoogleOAuthError("invalid_id_token", "Google ID token missing key ID.")

    jwks = _fetch_google_jwks()
    matched_jwk = next(
        (k for k in jwks.get("keys", []) if isinstance(k, dict) and k.get("kid") == kid),
        None,
    )
    if matched_jwk is None:
        jwks = _fetch_google_jwks(force_refresh=True)
        matched_jwk = next(
            (k for k in jwks.get("keys", []) if isinstance(k, dict) and k.get("kid") == kid),
            None,
        )
    if matched_jwk is None:
        raise GoogleOAuthError("invalid_id_token", "Unknown Google signing key.")

    try:
        public_key = _jwk_to_rsa_public_key(matched_jwk)
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token signature.") from exc
    except Exception as exc:
        raise GoogleOAuthError("invalid_id_token", "Google ID token signature verification failed.") from exc

    now = int(time.time())
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or int(exp) < (now - 30):
        raise GoogleOAuthError("invalid_id_token", "Google ID token has expired.")

    iat = payload.get("iat")
    if iat is not None:
        if isinstance(iat, bool) or not isinstance(iat, (int, float)) or int(iat) > (now + 60):
            raise GoogleOAuthError("invalid_id_token", "Google ID token issued-at timestamp is invalid.")

    if payload.get("iss") not in GOOGLE_VALID_ISSUERS:
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token issuer.")

    expected_aud = settings.google_oauth_client_id.strip()
    aud = payload.get("aud")
    if aud != expected_aud:
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token audience.")

    azp = payload.get("azp")
    if azp is not None and azp != expected_aud:
        raise GoogleOAuthError("invalid_id_token", "Invalid Google ID token authorized party.")

    token_nonce = payload.get("nonce")
    if (
        not isinstance(token_nonce, str)
        or not expected_nonce
        or not hmac.compare_digest(token_nonce, expected_nonce)
    ):
        raise GoogleOAuthError("invalid_nonce", "Google ID token nonce mismatch.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise GoogleOAuthError("invalid_id_token", "Google ID token missing subject identifier.")

    email = str(payload.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise GoogleOAuthError("invalid_id_token", "Google ID token missing email address.")

    if payload.get("email_verified") is not True:
        raise GoogleOAuthError("email_not_verified", "Google email address is not verified.")

    raw_name = payload.get("name")
    name = str(raw_name).strip()[:64] if isinstance(raw_name, str) and raw_name.strip() else None
    return GoogleIdentity(sub=sub, email=email, email_verified=True, name=name)


def _derive_base_username(email: str) -> str:
    local_part = email.split("@", 1)[0].lower()
    sanitized = re.sub(r"[^a-z0-9_.-]+", "_", local_part).strip("._-")
    if len(sanitized) < 2:
        sanitized = "user"
    return sanitized[:48]


def _create_unique_google_user(ledger: Any, identity: GoogleIdentity) -> Dict[str, Any]:
    base_username = _derive_base_username(identity.email)
    # Non-PBKDF2 sentinel format guarantees local password login can never match.
    unusable_password_hash = f"!google_oauth_only!{secrets.token_hex(16)}"

    for attempt in range(5):
        candidate = base_username if attempt == 0 else f"{base_username[:42]}_{secrets.token_hex(3)}"
        user_id = f"usr-{uuid.uuid4().hex[:16]}"
        try:
            return ledger.create_user(
                user_id=user_id,
                username=candidate,
                email=identity.email,
                password_hash=unusable_password_hash,
                role="user",
                google_sub=identity.sub,
                email_verified=True,
            )
        except DuplicateUserError:
            # Handle race condition if another request created this google_sub concurrently.
            existing = ledger.get_user_by_google_sub(identity.sub)
            if existing is not None:
                return existing
            continue
    raise GoogleOAuthError("account_creation_failed", "Could not create a unique username for Google account.")


def resolve_or_create_google_user(
    ledger: Any,
    identity: GoogleIdentity,
    *,
    link_user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve a verified Google identity into a TOKENFUSE user account while
    preventing pre-account takeover and duplicate/conflicting identity links.
    """
    if ledger is None:
        raise GoogleOAuthError("ledger_unavailable", "User persistence store is unavailable.")

    try:
        # Case 1: Explicit authenticated account linking flow.
        if link_user_id:
            target = ledger.get_user_by_id(link_user_id)
            if target is None:
                raise GoogleOAuthError("link_user_missing", "Authenticated account was not found.")
            existing_sub = ledger.get_user_by_google_sub(identity.sub)
            if existing_sub is not None and existing_sub["user_id"] != link_user_id:
                raise GoogleOAuthError(
                    "google_already_linked",
                    "This Google account is already linked to another TOKENFUSE user.",
                )
            if target.get("google_sub") and target["google_sub"] != identity.sub:
                raise GoogleOAuthError(
                    "account_conflict",
                    "This account is already linked to a different Google identity.",
                )
            return ledger.link_google_account(
                user_id=link_user_id,
                google_sub=identity.sub,
                email=identity.email,
                email_verified=True,
            )

        # Case 2: Returning Google user matched strictly on immutable Google `sub`.
        by_sub = ledger.get_user_by_google_sub(identity.sub)
        if by_sub is not None:
            return by_sub

        # Case 3: Existing user matched on verified email (safe linking only!).
        by_email = ledger.get_user_by_email(identity.email)
        if by_email is not None:
            if by_email.get("google_sub") and by_email["google_sub"] != identity.sub:
                raise GoogleOAuthError(
                    "account_conflict",
                    "An account with this email is already linked to a different Google identity.",
                )
            if not by_email.get("email_verified"):
                # Block silent auto-link against unverified self-asserted email to prevent
                # pre-account takeover attacks.
                raise GoogleOAuthError(
                    "unverified_email_exists",
                    "An account with this email already exists with an unverified email address. "
                    "Sign in with your username and password first to link Google safely.",
                )
            return ledger.link_google_account(
                user_id=by_email["user_id"],
                google_sub=identity.sub,
                email=identity.email,
                email_verified=True,
            )

        # Case 4: Brand-new standard user account.
        return _create_unique_google_user(ledger, identity)
    except GoogleOAuthError:
        raise
    except DuplicateUserError as exc:
        raise GoogleOAuthError("account_conflict", "Account linking conflict detected.") from exc
    except LedgerError as exc:
        raise GoogleOAuthError("ledger_unavailable", "Unable to persist Google account.") from exc
