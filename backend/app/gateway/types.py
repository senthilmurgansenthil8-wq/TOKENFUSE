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

    agent_id / task_id (Milestone 11 Phase 3):
        Optional identity scopes for budget accounting.  Both default to
        "default" so existing callers — positional or keyword — remain
        fully backward compatible.  When supplied, the Token Budget
        Guardian attributes reservations and consumed usage to the
        caller's per-agent / per-task budgets instead of the shared
        "default" scope; global enforcement still aggregates every scope.
    """

    request_id: str
    model: str
    messages: List[Message]
    max_tokens: int
    agent_id: str = "default"
    task_id: str = "default"
    language: str | None = None
    user_id: str | None = None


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
    language: str = "unknown"
