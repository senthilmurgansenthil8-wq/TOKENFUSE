"""
Cost calculator for the TOKENFUSE Runtime Gateway.

Design goals
------------
* Calculate input, output and total token costs separately using the
  token counts already captured in UsageRecord.
* Use Python Decimal throughout — floating-point is not acceptable for
  financial figures.
* Support a configurable pricing registry (USD per 1 000 000 tokens) so
  new providers/models can be added without touching calculation logic.
* Handle edge cases safely: zero tokens, negative values, unknown models.
* Label mock-provider results as SIMULATED.  Never present them as real
  savings or actual costs.

Milestone 3 scope
-----------------
* PricingEntry             — rate pair (input + output per 1M tokens).
* PRICING_REGISTRY         — default rates for known models.
* CostResult               — immutable result dataclass.
* calculate()              — core calculation function.
* calculate_from_record()  — convenience wrapper over UsageRecord.

What is deliberately NOT here
------------------------------
* No database writes.
* No API endpoints.
* No budget enforcement (that is budget.py).
* No loop detection.
* No AWS or cloud integrations.
* No changes to gateway dispatch, tracker or existing API responses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Dict, Optional, Tuple

from app.gateway.tracker import UsageRecord


# ---------------------------------------------------------------------------
# Pricing registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PricingEntry:
    """
    USD price per 1 000 000 tokens for a single model.

    Both rates must be non-negative Decimal values.
    """
    input_per_million: Decimal   # cost per 1M prompt/input tokens
    output_per_million: Decimal  # cost per 1M completion/output tokens

    def __post_init__(self) -> None:
        if self.input_per_million < Decimal("0"):
            raise ValueError(
                f"input_per_million must be >= 0, got {self.input_per_million}"
            )
        if self.output_per_million < Decimal("0"):
            raise ValueError(
                f"output_per_million must be >= 0, got {self.output_per_million}"
            )


def _d(value: str) -> Decimal:
    """Convenience shorthand for Decimal string literals."""
    return Decimal(value)


# Default pricing registry.
# Keys are the model names returned by providers (provider.MODEL_NAME).
# Rates are USD per 1 000 000 tokens, as of Milestone 3 baseline figures.
# These are placeholder rates for the mock provider only.
# Real provider rates should be sourced from their published pricing pages
# and kept up to date as they change.
PRICING_REGISTRY: Dict[str, PricingEntry] = {
    # Mock provider — rates are $0 because no real API call is made.
    # Costs computed from these rates are labelled SIMULATED.
    "mock-v1": PricingEntry(
        input_per_million=_d("0.00"),
        output_per_million=_d("0.00"),
    ),
    # Local Ollama inference — $0 external API cost (real local model).
    "ollama-local": PricingEntry(
        input_per_million=_d("0.00"),
        output_per_million=_d("0.00"),
    ),
    # OpenAI published rates (USD per 1M tokens)
    "gpt-4o-mini": PricingEntry(
        input_per_million=_d("0.15"),
        output_per_million=_d("0.60"),
    ),
    "gpt-4o": PricingEntry(
        input_per_million=_d("2.50"),
        output_per_million=_d("10.00"),
    ),
    "gpt-4.1-mini": PricingEntry(
        input_per_million=_d("0.40"),
        output_per_million=_d("1.60"),
    ),
    "gpt-4.1": PricingEntry(
        input_per_million=_d("2.00"),
        output_per_million=_d("8.00"),
    ),
    # Anthropic Claude published rates (USD per 1M tokens)
    "claude-haiku-5-5": PricingEntry(
        input_per_million=_d("0.10"),
        output_per_million=_d("0.50"),
    ),
    "claude-sonnet-5-6": PricingEntry(
        input_per_million=_d("2.00"),
        output_per_million=_d("10.00"),
    ),
    "claude-opus-5-6": PricingEntry(
        input_per_million=_d("4.00"),
        output_per_million=_d("20.00"),
    ),
    # Google Gemini Developer API paid-tier list-rate estimates (USD per 1M tokens;
    # thinking tokens billed as output). Eligible Google AI Studio free-tier usage
    # may have zero API charges, so these figures are estimates — not verified bills.
    "gemini-3.5-flash-lite": PricingEntry(
        input_per_million=_d("0.30"),
        output_per_million=_d("2.50"),
    ),
    "gemini-helium": PricingEntry(
        input_per_million=_d("1.50"),
        output_per_million=_d("7.50"),
    ),
    "gemini-4-neon": PricingEntry(
        input_per_million=_d("3.00"),
        output_per_million=_d("15.00"),
    ),
    "gemini-4-carbon": PricingEntry(
        input_per_million=_d("4.00"),
        output_per_million=_d("20.00"),
    ),
    "gemini-4-hydrogen": PricingEntry(
        input_per_million=_d("1.50"),
        output_per_million=_d("7.50"),
    ),
    "gemini-2.5-flash-lite": PricingEntry(
        input_per_million=_d("0.10"),
        output_per_million=_d("0.40"),
    ),
}

GEMINI_PRICING_LABEL = (
    "Paid-tier list-rate estimate (eligible Google AI Studio free-tier usage may have $0 API charges)"
)

_MILLION = Decimal("1_000_000")

# Precision: round to 10 decimal places then report at 8 for display.
# This avoids accumulating rounding errors on intermediate values.
_INTERNAL_PRECISION = Decimal("0.0000000001")   # 10 dp
_DISPLAY_PRECISION = Decimal("0.00000001")       # 8 dp


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

class CostStatus(str):
    """String constants for CostResult.status."""
    OK        = "ok"
    SIMULATED = "simulated"   # mock provider — not a real charge
    UNKNOWN   = "unknown"     # model not in pricing registry
    ZERO      = "zero"        # all token counts were zero


@dataclass(frozen=True)
class CostResult:
    """
    Immutable cost calculation result for a single request.

    All monetary values are Decimal, in USD.
    ``status`` indicates whether the figures should be treated as real,
    simulated or unknown.
    """

    # Token counts (echoed from the source record for auditability)
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

    # Monetary values (USD, 8 decimal places)
    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal

    # Metadata
    model: str
    provider: str
    currency: str               # always "USD" in Milestone 3
    status: str                 # CostStatus constant
    tokens_are_estimated: bool  # propagated from UsageRecord

    def as_dict(self) -> dict:
        """Return a plain dict suitable for logging or future API serialisation."""
        return {
            "model":               self.model,
            "provider":            self.provider,
            "currency":            self.currency,
            "prompt_tokens":       self.prompt_tokens,
            "completion_tokens":   self.completion_tokens,
            "total_tokens":        self.total_tokens,
            "input_cost":          str(self.input_cost),
            "output_cost":         str(self.output_cost),
            "total_cost":          str(self.total_cost),
            "status":              self.status,
            "tokens_are_estimated": self.tokens_are_estimated,
        }


# ---------------------------------------------------------------------------
# Core calculation
# ---------------------------------------------------------------------------

def calculate(
    *,
    prompt_tokens: int,
    completion_tokens: int,
    model: str,
    provider: str,
    tokens_are_estimated: bool,
    registry: Optional[Dict[str, PricingEntry]] = None,
) -> CostResult:
    """
    Calculate the USD cost for a single request.

    Parameters
    ----------
    prompt_tokens:
        Number of input tokens (must be >= 0; negatives treated as 0).
    completion_tokens:
        Number of output tokens (must be >= 0; negatives treated as 0).
    model:
        The model name used to look up pricing (e.g. ``"mock-v1"``).
    provider:
        The provider name (used for labelling only in Milestone 3).
    tokens_are_estimated:
        Propagated from UsageRecord; True for the mock provider.
    registry:
        Optional override for the pricing registry.  Uses the module-level
        PRICING_REGISTRY when None.

    Returns
    -------
    CostResult
        An immutable result.  ``status`` is set to:
        * ``CostStatus.UNKNOWN``   — model not found in registry.
        * ``CostStatus.ZERO``      — all tokens are zero.
        * ``CostStatus.SIMULATED`` — both rates are $0 (mock provider).
        * ``CostStatus.OK``        — real rates, non-zero tokens.
    """
    if registry is None:
        registry = PRICING_REGISTRY

    # Clamp negative inputs to zero — defensive, since Pydantic already
    # enforces ge=0 on TokenUsage, but calculate() may be called directly.
    pt = max(0, prompt_tokens)
    ct = max(0, completion_tokens)
    total = pt + ct

    # Look up pricing.
    pricing = registry.get(model)
    if pricing is None:
        return CostResult(
            prompt_tokens=pt,
            completion_tokens=ct,
            total_tokens=total,
            input_cost=Decimal("0"),
            output_cost=Decimal("0"),
            total_cost=Decimal("0"),
            model=model,
            provider=provider,
            currency="USD",
            status=CostStatus.UNKNOWN,
            tokens_are_estimated=tokens_are_estimated,
        )

    # Zero tokens — no calculation needed.
    if total == 0:
        return CostResult(
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            input_cost=Decimal("0"),
            output_cost=Decimal("0"),
            total_cost=Decimal("0"),
            model=model,
            provider=provider,
            currency="USD",
            status=CostStatus.ZERO,
            tokens_are_estimated=tokens_are_estimated,
        )

    # Compute costs.
    input_cost = (
        Decimal(pt) * pricing.input_per_million / _MILLION
    ).quantize(_INTERNAL_PRECISION, rounding=ROUND_HALF_UP)

    output_cost = (
        Decimal(ct) * pricing.output_per_million / _MILLION
    ).quantize(_INTERNAL_PRECISION, rounding=ROUND_HALF_UP)

    total_cost = (input_cost + output_cost).quantize(
        _INTERNAL_PRECISION, rounding=ROUND_HALF_UP
    )

    # Round to display precision for the result.
    input_cost  = input_cost.quantize(_DISPLAY_PRECISION, rounding=ROUND_HALF_UP)
    output_cost = output_cost.quantize(_DISPLAY_PRECISION, rounding=ROUND_HALF_UP)
    total_cost  = total_cost.quantize(_DISPLAY_PRECISION, rounding=ROUND_HALF_UP)

    # Determine status.
    both_zero = (
        pricing.input_per_million == Decimal("0")
        and pricing.output_per_million == Decimal("0")
    )
    if both_zero:
        status = CostStatus.SIMULATED
    else:
        status = CostStatus.OK

    return CostResult(
        prompt_tokens=pt,
        completion_tokens=ct,
        total_tokens=total,
        input_cost=input_cost,
        output_cost=output_cost,
        total_cost=total_cost,
        model=model,
        provider=provider,
        currency="USD",
        status=status,
        tokens_are_estimated=tokens_are_estimated,
    )


def calculate_from_record(
    record: UsageRecord,
    registry: Optional[Dict[str, PricingEntry]] = None,
) -> CostResult:
    """
    Convenience wrapper: derive a CostResult directly from a UsageRecord.

    Uses the record's token counts, model, provider and estimate flag.
    """
    return calculate(
        prompt_tokens=record.prompt_tokens,
        completion_tokens=record.completion_tokens,
        model=record.model,
        provider=record.provider,
        tokens_are_estimated=record.tokens_are_estimated,
        registry=registry,
    )
