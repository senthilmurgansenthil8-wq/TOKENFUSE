"""
Internal data types for the TOKENFUSE Runtime Gateway.

These are lightweight dataclasses used only inside the gateway layer.
They are intentionally separate from the public Pydantic models in
app/models.py so that internal routing decisions never leak into the
API response schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from app.models import Message, TokenUsage


@dataclass(frozen=True)
class GatewayRequest:
    """
    Normalised request handed to the gateway by the router endpoint.

    Fields mirror ChatRequest but carry only what the gateway needs,
    keeping provider selection logic independent of HTTP concerns.
    """

    request_id: str
    model: str
    messages: List[Message]
    max_tokens: int


@dataclass(frozen=True)
class GatewayResponse:
    """
    What the gateway returns to the router endpoint after a successful
    provider call.  The router assembles the final ChatResponse from this.
    """

    message: Message
    usage: TokenUsage
    provider_name: str
    model_name: str
