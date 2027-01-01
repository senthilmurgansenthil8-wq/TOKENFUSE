"""
GET /api/v1/languages & POST /api/v1/languages/detect

Exposes TOKENFUSE's supported programming languages and deterministic,
privacy-preserving language detection (never stores prompt text or code).
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.engines.language import (
    SUPPORTED_LANGUAGES,
    detect_language_from_text,
)
from app.gateway import tracker as _tracker
from app.gateway.persistence import LedgerDB, LedgerError
from app.logging_config import get_logger
from app.security.auth import AuthenticatedUser, get_optional_user, resolve_auth_mode

router = APIRouter()
logger = get_logger(__name__)


def _get_ledger() -> Optional[LedgerDB]:
    return _tracker.store._ledger


class LanguageItemOut(BaseModel):
    model_config = {"extra": "forbid"}

    id: str
    display_name: str
    aliases: List[str]
    extensions: List[str]
    detection_supported: bool
    request_count: int = 0
    total_tokens: int = 0


class LanguagesListResponse(BaseModel):
    model_config = {"extra": "forbid"}

    total: int
    detection_methods: List[str]
    languages: List[LanguageItemOut]
    note: str


class LanguageDetectRequest(BaseModel):
    model_config = {"extra": "forbid"}

    text: str = Field(..., min_length=1, max_length=32_768)
    language_hint: Optional[str] = Field(default=None, max_length=32)


class LanguageDetectResponse(BaseModel):
    model_config = {"extra": "forbid"}

    language: str
    display_name: str
    confidence: float
    method: str
    supported: bool


@router.get(
    "/languages",
    response_model=LanguagesListResponse,
    summary="List all supported programming languages and live usage totals.",
    tags=["Languages"],
)
def list_languages(
    ledger: Optional[LedgerDB] = Depends(_get_ledger),
    user: Optional[AuthenticatedUser] = Depends(get_optional_user),
) -> LanguagesListResponse:
    req_counts: Counter[str] = Counter()
    tok_counts: Counter[str] = Counter()
    mode = resolve_auth_mode()
    include_usage = (mode == "none") or (user is not None)
    if ledger is not None and include_usage:
        try:
            for rec in ledger.load_all():
                if user is not None and not user.is_admin:
                    if getattr(rec, "user_id", None) != user.user_id:
                        continue
                lang = getattr(rec, "language", "unknown") or "unknown"
                req_counts[lang] += 1
                tok_counts[lang] += rec.total_tokens
        except LedgerError:
            logger.error("languages_load_failed")

    items = [
        LanguageItemOut(
            id=spec.id,
            display_name=spec.display_name,
            aliases=list(spec.aliases),
            extensions=list(spec.extensions),
            detection_supported=True,
            request_count=req_counts[spec.id],
            total_tokens=tok_counts[spec.id],
        )
        for spec in SUPPORTED_LANGUAGES
    ]

    return LanguagesListResponse(
        total=len(items),
        detection_methods=["explicit_hint", "code_fence", "syntax_heuristic"],
        languages=items,
        note=(
            "TOKENFUSE detects, meters, and groups AI requests across these 13 "
            "programming languages. The gateway API service itself runs on FastAPI "
            "(Python) and the dashboard UI runs on React/TypeScript."
        ),
    )


@router.post(
    "/languages/detect",
    response_model=LanguageDetectResponse,
    summary="Detect programming language from text or code snippet (not persisted).",
    tags=["Languages"],
)
def detect_language_endpoint(body: LanguageDetectRequest) -> LanguageDetectResponse:
    result = detect_language_from_text(body.text, hint=body.language_hint)
    return LanguageDetectResponse(**result.as_dict())
