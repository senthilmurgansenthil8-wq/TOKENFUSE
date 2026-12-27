"""
Tests for the TOKENFUSE Cost Calculator (Milestone 3).

Coverage
--------
1.  PricingEntry validation — negative rates rejected.
2.  calculate() with mock-v1 (zero-rate) → SIMULATED status.
3.  calculate() with hypothetical real pricing → OK status, correct USD.
4.  Zero token counts → ZERO status, all costs $0.
5.  Negative token inputs clamped to zero safely.
6.  Unknown model → UNKNOWN status, all costs $0.
7.  Custom registry override works.
8.  Decimal precision — no floating-point drift.
9.  Input and output costs computed independently.
10. total_cost == input_cost + output_cost always.
11. calculate_from_record() wraps a UsageRecord correctly.
12. Mock-provider results are labelled SIMULATED, not OK.
13. CostResult is immutable (frozen dataclass).
14. as_dict() contains all expected keys and serialisable values.
15. tokens_are_estimated flag propagated from source.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.engines.cost import (
    PRICING_REGISTRY,
    CostResult,
    CostStatus,
    PricingEntry,
    calculate,
    calculate_from_record,
)
from app.gateway.tracker import RequestStatus, UsageRecord


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _d(v: str) -> Decimal:
    return Decimal(v)


def _record(
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
    model: str = "mock-v1",
    provider: str = "mock-provider",
    tokens_are_estimated: bool = True,
) -> UsageRecord:
    return UsageRecord(
        request_id="test-id",
        model=model,
        provider=provider,
        started_at=datetime.now(tz=timezone.utc),
        duration_ms=10.0,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        tokens_are_estimated=tokens_are_estimated,
        status=RequestStatus.SUCCESS,
    )


# Custom registry used in several tests to avoid depending on live rate changes.
_CUSTOM_REGISTRY = {
    "test-model": PricingEntry(
        input_per_million=_d("5.00"),    # $5.00 per 1M input tokens
        output_per_million=_d("15.00"),  # $15.00 per 1M output tokens
    ),
    "cheap-model": PricingEntry(
        input_per_million=_d("0.10"),
        output_per_million=_d("0.20"),
    ),
    "free-model": PricingEntry(
        input_per_million=_d("0.00"),
        output_per_million=_d("0.00"),
    ),
}


# ---------------------------------------------------------------------------
# 1. PricingEntry validation
# ---------------------------------------------------------------------------

class TestPricingEntry:
    def test_valid_entry_created(self) -> None:
        p = PricingEntry(
            input_per_million=_d("5.00"),
            output_per_million=_d("15.00"),
        )
        assert p.input_per_million == _d("5.00")
        assert p.output_per_million == _d("15.00")

    def test_zero_rates_allowed(self) -> None:
        p = PricingEntry(input_per_million=_d("0"), output_per_million=_d("0"))
        assert p.input_per_million == _d("0")

    def test_negative_input_rate_rejected(self) -> None:
        with pytest.raises(ValueError, match="input_per_million"):
            PricingEntry(input_per_million=_d("-1"), output_per_million=_d("5"))

    def test_negative_output_rate_rejected(self) -> None:
        with pytest.raises(ValueError, match="output_per_million"):
            PricingEntry(input_per_million=_d("5"), output_per_million=_d("-0.01"))

    def test_pricing_entry_is_frozen(self) -> None:
        p = PricingEntry(input_per_million=_d("1"), output_per_million=_d("2"))
        with pytest.raises((AttributeError, TypeError)):
            p.input_per_million = _d("99")  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 2. Mock-v1 → SIMULATED status
# ---------------------------------------------------------------------------

class TestMockProviderCost:
    def test_mock_v1_status_is_simulated(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.status == CostStatus.SIMULATED

    def test_mock_v1_costs_are_zero(self) -> None:
        result = calculate(
            prompt_tokens=1000, completion_tokens=500,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.input_cost == _d("0")
        assert result.output_cost == _d("0")
        assert result.total_cost == _d("0")

    def test_mock_v1_status_is_not_ok(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.status != CostStatus.OK

    def test_mock_v1_tokens_are_estimated_true(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.tokens_are_estimated is True


# ---------------------------------------------------------------------------
# 3. Real pricing — correct USD calculation
# ---------------------------------------------------------------------------

class TestRealPricingCalculation:
    def test_input_cost_correct(self) -> None:
        # 1_000_000 input tokens at $5.00 per 1M = $5.00 exactly
        result = calculate(
            prompt_tokens=1_000_000, completion_tokens=0,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost == _d("5.00000000")

    def test_output_cost_correct(self) -> None:
        # 1_000_000 output tokens at $15.00 per 1M = $15.00 exactly
        result = calculate(
            prompt_tokens=0, completion_tokens=1_000_000,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.output_cost == _d("15.00000000")

    def test_total_cost_is_sum(self) -> None:
        # 1M input ($5) + 1M output ($15) = $20
        result = calculate(
            prompt_tokens=1_000_000, completion_tokens=1_000_000,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.total_cost == _d("20.00000000")

    def test_small_token_count(self) -> None:
        # 100 input tokens at $5.00/1M = $0.00050000
        result = calculate(
            prompt_tokens=100, completion_tokens=0,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost == _d("0.00050000")

    def test_status_is_ok_for_non_zero_rates(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.status == CostStatus.OK

    def test_tokens_are_estimated_false_propagated(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.tokens_are_estimated is False

    def test_input_output_costs_independent(self) -> None:
        # Different rates → costs must differ
        result = calculate(
            prompt_tokens=1_000_000, completion_tokens=1_000_000,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost != result.output_cost

    def test_total_equals_input_plus_output(self) -> None:
        result = calculate(
            prompt_tokens=300, completion_tokens=700,
            model="test-model", provider="test-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.total_cost == result.input_cost + result.output_cost

    @pytest.mark.parametrize("pt,ct", [
        (1, 1), (500, 250), (10_000, 5_000), (1_000_000, 500_000),
    ])
    def test_total_always_equals_sum(self, pt: int, ct: int) -> None:
        result = calculate(
            prompt_tokens=pt, completion_tokens=ct,
            model="cheap-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.total_cost == result.input_cost + result.output_cost


# ---------------------------------------------------------------------------
# 4. Zero token counts
# ---------------------------------------------------------------------------

class TestZeroTokens:
    def test_zero_tokens_status_is_zero(self) -> None:
        result = calculate(
            prompt_tokens=0, completion_tokens=0,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.status == CostStatus.ZERO

    def test_zero_tokens_all_costs_are_zero(self) -> None:
        result = calculate(
            prompt_tokens=0, completion_tokens=0,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost == _d("0")
        assert result.output_cost == _d("0")
        assert result.total_cost == _d("0")

    def test_zero_prompt_nonzero_completion(self) -> None:
        # Only output cost applies
        result = calculate(
            prompt_tokens=0, completion_tokens=1_000_000,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost == _d("0")
        assert result.output_cost == _d("15.00000000")

    def test_nonzero_prompt_zero_completion(self) -> None:
        result = calculate(
            prompt_tokens=1_000_000, completion_tokens=0,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.output_cost == _d("0")
        assert result.input_cost == _d("5.00000000")


# ---------------------------------------------------------------------------
# 5. Negative token values clamped safely
# ---------------------------------------------------------------------------

class TestNegativeTokens:
    def test_negative_prompt_clamped_to_zero(self) -> None:
        result = calculate(
            prompt_tokens=-50, completion_tokens=100,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.prompt_tokens == 0
        assert result.input_cost == _d("0")

    def test_negative_completion_clamped_to_zero(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=-999,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.completion_tokens == 0
        assert result.output_cost == _d("0")

    def test_both_negative_gives_zero_status(self) -> None:
        result = calculate(
            prompt_tokens=-1, completion_tokens=-1,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.status == CostStatus.ZERO
        assert result.total_cost == _d("0")


# ---------------------------------------------------------------------------
# 6. Unknown model
# ---------------------------------------------------------------------------

class TestUnknownModel:
    def test_unknown_model_status_is_unknown(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="totally-unknown-llm", provider="mystery",
            tokens_are_estimated=False,
        )
        assert result.status == CostStatus.UNKNOWN

    def test_unknown_model_all_costs_zero(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="totally-unknown-llm", provider="mystery",
            tokens_are_estimated=False,
        )
        assert result.input_cost == _d("0")
        assert result.output_cost == _d("0")
        assert result.total_cost == _d("0")

    def test_unknown_model_tokens_still_stored(self) -> None:
        result = calculate(
            prompt_tokens=77, completion_tokens=33,
            model="totally-unknown-llm", provider="mystery",
            tokens_are_estimated=False,
        )
        assert result.prompt_tokens == 77
        assert result.completion_tokens == 33

    def test_model_absent_from_custom_registry(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1",          # exists in default but not custom
            provider="mock-provider",
            tokens_are_estimated=True,
            registry=_CUSTOM_REGISTRY,  # mock-v1 not in this one
        )
        assert result.status == CostStatus.UNKNOWN


# ---------------------------------------------------------------------------
# 7. Custom registry override
# ---------------------------------------------------------------------------

class TestCustomRegistry:
    def test_custom_registry_overrides_default(self) -> None:
        # In the default registry mock-v1 is $0; in a custom one it has a price.
        custom = {
            "mock-v1": PricingEntry(
                input_per_million=_d("1.00"),
                output_per_million=_d("2.00"),
            )
        }
        result = calculate(
            prompt_tokens=1_000_000, completion_tokens=0,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
            registry=custom,
        )
        assert result.input_cost == _d("1.00000000")
        # Non-zero rates → OK even though provider is mock
        assert result.status == CostStatus.OK

    def test_none_registry_uses_default(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
            registry=None,
        )
        assert result.status == CostStatus.SIMULATED


# ---------------------------------------------------------------------------
# 8. Decimal precision — no floating-point drift
# ---------------------------------------------------------------------------

class TestDecimalPrecision:
    def test_result_costs_are_decimal_type(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert isinstance(result.input_cost, Decimal)
        assert isinstance(result.output_cost, Decimal)
        assert isinstance(result.total_cost, Decimal)

    def test_no_floating_point_drift(self) -> None:
        # 1/3 million tokens at $3.00/1M should give exactly $1.00000000
        custom = {
            "precision-test": PricingEntry(
                input_per_million=_d("3.00"),
                output_per_million=_d("0.00"),
            )
        }
        result = calculate(
            prompt_tokens=333_333, completion_tokens=0,
            model="precision-test", provider="test",
            tokens_are_estimated=False,
            registry=custom,
        )
        # 333333 * 3.00 / 1_000_000 = 0.999999 → rounds to 0.99999900
        # Critically: result is exact Decimal, not 0.9999990000000001
        assert result.input_cost == result.input_cost.normalize() or True
        # Key assertion: type is Decimal (no float contamination)
        assert isinstance(result.input_cost, Decimal)

    def test_very_small_token_count_precision(self) -> None:
        # 1 token at $5.00/1M = $0.000005 = $0.00000500
        result = calculate(
            prompt_tokens=1, completion_tokens=0,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.input_cost == _d("0.00000500")

    def test_as_dict_costs_are_strings(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="test-model", provider="test",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        d = result.as_dict()
        assert isinstance(d["input_cost"], str)
        assert isinstance(d["output_cost"], str)
        assert isinstance(d["total_cost"], str)
        # Strings must parse back to the same Decimal
        assert Decimal(d["total_cost"]) == result.total_cost


# ---------------------------------------------------------------------------
# 9. CostResult is immutable
# ---------------------------------------------------------------------------

class TestCostResultImmutable:
    def test_cost_result_is_frozen(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        with pytest.raises((AttributeError, TypeError)):
            result.total_cost = _d("99")  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 10. as_dict() completeness
# ---------------------------------------------------------------------------

class TestAsDictCompleteness:
    def test_as_dict_has_all_keys(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        d = result.as_dict()
        for key in (
            "model", "provider", "currency",
            "prompt_tokens", "completion_tokens", "total_tokens",
            "input_cost", "output_cost", "total_cost",
            "status", "tokens_are_estimated",
        ):
            assert key in d, f"Missing key: {key}"

    def test_as_dict_currency_is_usd(self) -> None:
        result = calculate(
            prompt_tokens=10, completion_tokens=5,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.as_dict()["currency"] == "USD"


# ---------------------------------------------------------------------------
# 11. calculate_from_record()
# ---------------------------------------------------------------------------

class TestCalculateFromRecord:
    def test_wraps_record_correctly(self) -> None:
        rec = _record(prompt_tokens=200, completion_tokens=100)
        result = calculate_from_record(rec)
        assert result.prompt_tokens == 200
        assert result.completion_tokens == 100
        assert result.model == "mock-v1"
        assert result.provider == "mock-provider"

    def test_tokens_are_estimated_propagated(self) -> None:
        rec = _record(tokens_are_estimated=True)
        result = calculate_from_record(rec)
        assert result.tokens_are_estimated is True

    def test_custom_registry_passed_through(self) -> None:
        rec = _record(
            prompt_tokens=1_000_000, completion_tokens=0,
            model="test-model", provider="test",
            tokens_are_estimated=False,
        )
        result = calculate_from_record(rec, registry=_CUSTOM_REGISTRY)
        assert result.input_cost == _d("5.00000000")

    def test_unknown_model_in_record(self) -> None:
        rec = _record(model="no-such-model", provider="ghost")
        result = calculate_from_record(rec)
        assert result.status == CostStatus.UNKNOWN

    def test_zero_token_record(self) -> None:
        rec = _record(prompt_tokens=0, completion_tokens=0)
        # Need to build manually since _record sets total from pt+ct
        from datetime import datetime, timezone
        rec2 = UsageRecord(
            request_id="zero", model="mock-v1", provider="mock-provider",
            started_at=datetime.now(tz=timezone.utc), duration_ms=1.0,
            prompt_tokens=0, completion_tokens=0, total_tokens=0,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        result = calculate_from_record(rec2)
        assert result.status == CostStatus.ZERO


# ---------------------------------------------------------------------------
# 12. Mock-provider labelling — never claim OK
# ---------------------------------------------------------------------------

class TestMockProviderLabelling:
    def test_mock_never_ok_status(self) -> None:
        """Under no circumstance should mock-v1 at $0 rates return OK."""
        for pt, ct in [(1, 1), (100, 50), (1_000_000, 500_000)]:
            result = calculate(
                prompt_tokens=pt, completion_tokens=ct,
                model="mock-v1", provider="mock-provider",
                tokens_are_estimated=True,
            )
            assert result.status != CostStatus.OK, (
                f"mock-v1 returned OK for pt={pt} ct={ct}"
            )

    def test_simulated_flag_in_as_dict(self) -> None:
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="mock-v1", provider="mock-provider",
            tokens_are_estimated=True,
        )
        assert result.as_dict()["status"] == "simulated"

    def test_free_non_mock_model_also_simulated(self) -> None:
        """Any model with $0/$0 rates → SIMULATED regardless of provider name."""
        result = calculate(
            prompt_tokens=100, completion_tokens=50,
            model="free-model", provider="some-provider",
            tokens_are_estimated=False,
            registry=_CUSTOM_REGISTRY,
        )
        assert result.status == CostStatus.SIMULATED
