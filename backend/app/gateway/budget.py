"""
Budget enforcement for the TOKENFUSE Runtime Gateway.

Milestone 1 scope (unchanged in Milestone 2)
---------------------------------------------
* Validate that max_tokens is within the absolute ceiling the gateway
  allows (a defence-in-depth check on top of Pydantic's model-level
  validation).

Milestone 2 change
------------------
* record_usage() stub removed.  Usage tracking is now handled exclusively
  by app/gateway/tracker.py so there is one place for all UsageRecord
  construction.  budget.py owns enforcement only.

What is deliberately NOT here
------------------------------
* No database writes.
* No cost calculation.
* No per-user quota ledger.
* No external API calls.
"""

from __future__ import annotations

from app.gateway.types import GatewayRequest
from app.logging_config import get_logger

logger = get_logger(__name__)

# Hard ceiling enforced by the gateway regardless of what the model allows.
# Pydantic already rejects max_tokens > 4096; this is an extra safety rail.
_GATEWAY_MAX_TOKENS_CEILING = 4096


class BudgetError(Exception):
    """Raised when a request exceeds the gateway's budget limits."""


def enforce(request: GatewayRequest) -> None:
    """
    Validate that the request's token budget is acceptable.

    Raises
    ------
    BudgetError
        If max_tokens exceeds the gateway ceiling.
    """
    if request.max_tokens > _GATEWAY_MAX_TOKENS_CEILING:
        raise BudgetError(
            f"max_tokens={request.max_tokens} exceeds gateway ceiling "
            f"of {_GATEWAY_MAX_TOKENS_CEILING}."
        )
