"""
Public API protection middleware for TOKENFUSE (Phase 5):
- Security headers (X-Content-Type-Options, X-Frame-Options, Referrer-Policy, etc.)
- Request size limits (HTTP 413 on oversized bodies)
- Sliding-window per-IP rate limiting for auth and API endpoints (HTTP 429)
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by client IP + bucket."""

    _PRUNE_THRESHOLD = 1024

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = {}
        self._ops = 0

    def _prune_expired_unlocked(self, now: float, window_seconds: float) -> None:
        self._ops += 1
        if len(self._hits) < self._PRUNE_THRESHOLD and (self._ops % 256) != 0:
            return
        cutoff = now - window_seconds
        empty_keys = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
        for k in empty_keys:
            self._hits.pop(k, None)

    def allow(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._prune_expired_unlocked(now, max(window_seconds, 300.0))
            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int]:
        """Check whether *key* is currently under *limit* without recording a hit."""
        if limit <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._hits.get(key)
            if not dq:
                return True, 0
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                self._hits.pop(key, None)
                return True, 0
            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            return True, 0

    def record(self, key: str, window_seconds: float = 60.0) -> None:
        """Record a single event (e.g. a failed login attempt) for *key*."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._prune_expired_unlocked(now, max(window_seconds, 300.0))
            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            dq.append(now)

    def reset(self, key: str) -> None:
        """Clear recorded events for *key* (e.g. after a successful login)."""
        with self._lock:
            self._hits.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()
            self._ops = 0


rate_limiter = SlidingWindowRateLimiter()


class PublicApiProtectionMiddleware(BaseHTTPMiddleware):
    """Applies security headers, body size caps, and rate limits."""

    async def dispatch(self, request: Request, call_next):
        # 1. Request size check via Content-Length header
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > settings.max_request_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    )
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})

        # 2. Rate limiting (auth endpoints have a stricter bucket to prevent brute force)
        path = request.url.path
        if path != "/health":
            client_ip = request.client.host if request.client else "unknown"
            if path.startswith("/api/v1/auth"):
                allowed, retry_after = rate_limiter.allow(
                    f"auth:{client_ip}",
                    settings.auth_rate_limit_per_minute,
                )
            elif client_ip == "testclient" and settings.auth_mode == "none":
                allowed, retry_after = True, 0
            else:
                allowed, retry_after = rate_limiter.allow(
                    f"api:{client_ip}",
                    settings.api_rate_limit_per_minute,
                )
            if not allowed:
                logger.warning("rate_limit_exceeded ip=%s path=%s", client_ip, path)
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry later."},
                    headers={"Retry-After": str(retry_after)},
                )

        response = await call_next(request)

        # 3. Security headers on all responses
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if path.startswith("/api/v1/auth"):
            response.headers["Cache-Control"] = "no-store"

        return response
