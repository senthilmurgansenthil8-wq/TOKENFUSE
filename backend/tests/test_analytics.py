"""
Tests for the TOKENFUSE Usage Analytics API (Milestone 5).

Coverage
--------
1.  GET /api/v1/usage           — shape, pagination, filters, empty DB.
2.  GET /api/v1/usage/summary   — totals, cost labelling, filters.
3.  GET /api/v1/usage/providers — grouping, empty DB, mixed providers.
4.  Invalid query parameters    — bad status, bad page values.
5.  No sensitive data exposure  — no prompt, no credentials in responses.
6.  Existing routes unaffected  — /health and /api/v1/chat still work.

Each test class seeds a fresh LedgerDB (in-memory) and patches the
router's dependency so tests are fully isolated from the shared store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Generator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.gateway.persistence import LedgerDB
from app.gateway.tracker import RequestStatus, UsageRecord
from app.main import app


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _rec(
    request_id: str,
    model: str = "mock-v1",
    provider: str = "mock-provider",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    status: RequestStatus = RequestStatus.SUCCESS,
    error_detail: str | None = None,
    tokens_are_estimated: bool = True,
) -> UsageRecord:
    return UsageRecord(
        request_id=request_id,
        model=model,
        provider=provider,
        started_at=_now(),
        duration_ms=10.0,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        tokens_are_estimated=tokens_are_estimated,
        status=status,
        error_detail=error_detail,
    )


@pytest.fixture()
def seeded_ledger() -> Generator[LedgerDB, None, None]:
    """In-memory LedgerDB pre-seeded with 5 success + 2 failure records."""
    with LedgerDB(":memory:") as ledger:
        ledger.save(_rec("r1", prompt_tokens=10, completion_tokens=5))
        ledger.save(_rec("r2", prompt_tokens=20, completion_tokens=10))
        ledger.save(_rec("r3", prompt_tokens=30, completion_tokens=15))
        ledger.save(_rec("r4", prompt_tokens=40, completion_tokens=20))
        ledger.save(_rec("r5", prompt_tokens=50, completion_tokens=25))
        ledger.save(_rec("r6", status=RequestStatus.PROVIDER_ERROR,
                          error_detail="Provider raised RuntimeError",
                          prompt_tokens=0, completion_tokens=0))
        ledger.save(_rec("r7", status=RequestStatus.UNSUPPORTED_MODEL,
                          error_detail="unsupported_model",
                          prompt_tokens=0, completion_tokens=0))
        yield ledger


@pytest.fixture()
def empty_ledger() -> Generator[LedgerDB, None, None]:
    with LedgerDB(":memory:") as ledger:
        yield ledger


def _client_with(ledger: LedgerDB | None) -> TestClient:
    """Return a TestClient whose analytics dependency yields *ledger*."""
    with patch(
        "app.routers.analytics._get_ledger",
        return_value=lambda: ledger,   # Depends() will call this
    ):
        # FastAPI Depends calls the callable; patch it to return ledger directly.
        pass
    # Simpler: override the dependency on the app directly.
    from app.routers.analytics import _get_ledger
    app.dependency_overrides[_get_ledger] = lambda: ledger
    client = TestClient(app)
    return client


@pytest.fixture()
def client_seeded(seeded_ledger: LedgerDB) -> Generator[TestClient, None, None]:
    from app.routers.analytics import _get_ledger
    app.dependency_overrides[_get_ledger] = lambda: seeded_ledger
    yield TestClient(app)
    app.dependency_overrides.pop(_get_ledger, None)


@pytest.fixture()
def client_empty(empty_ledger: LedgerDB) -> Generator[TestClient, None, None]:
    from app.routers.analytics import _get_ledger
    app.dependency_overrides[_get_ledger] = lambda: empty_ledger
    yield TestClient(app)
    app.dependency_overrides.pop(_get_ledger, None)


@pytest.fixture()
def client_no_ledger() -> Generator[TestClient, None, None]:
    from app.routers.analytics import _get_ledger
    app.dependency_overrides[_get_ledger] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.pop(_get_ledger, None)


# ---------------------------------------------------------------------------
# 1a. GET /api/v1/usage — shape and defaults
# ---------------------------------------------------------------------------

class TestUsageListShape:
    def test_returns_200(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage")
        assert resp.status_code == 200

    def test_response_has_required_fields(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        for field in ("total", "page", "page_size", "records"):
            assert field in body

    def test_total_matches_seeded_count(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        assert body["total"] == 7

    def test_records_is_list(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        assert isinstance(body["records"], list)

    def test_record_has_no_prompt_field(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        for rec in body["records"]:
            assert "prompt" not in rec
            assert "content" not in rec
            assert "message" not in rec

    def test_record_shape(self, client_seeded: TestClient) -> None:
        rec = client_seeded.get("/api/v1/usage").json()["records"][0]
        for field in (
            "request_id", "model", "provider", "started_at",
            "duration_ms", "prompt_tokens", "completion_tokens",
            "total_tokens", "tokens_are_estimated", "status",
        ):
            assert field in rec, f"Missing field: {field}"

    def test_default_page_is_1(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        assert body["page"] == 1


# ---------------------------------------------------------------------------
# 1b. GET /api/v1/usage — pagination
# ---------------------------------------------------------------------------

class TestUsageListPagination:
    def test_page_size_respected(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?page_size=3").json()
        assert len(body["records"]) == 3

    def test_page_2_returns_remainder(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?page=2&page_size=3").json()
        # 7 total, 3 on page 1 → 3 on page 2 (records r4, r5, r6)
        assert len(body["records"]) == 3

    def test_page_3_returns_last(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?page=3&page_size=3").json()
        assert len(body["records"]) == 1

    def test_page_beyond_end_returns_empty(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?page=99&page_size=10").json()
        assert body["records"] == []
        assert body["total"] == 7   # total unchanged

    def test_page_size_zero_rejected(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage?page_size=0")
        assert resp.status_code == 422

    def test_page_zero_rejected(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage?page=0")
        assert resp.status_code == 422

    def test_page_size_above_max_rejected(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage?page_size=201")
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 1c. GET /api/v1/usage — filters
# ---------------------------------------------------------------------------

class TestUsageListFilters:
    def test_filter_by_status_success(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?status=success").json()
        assert body["total"] == 5
        assert all(r["status"] == "success" for r in body["records"])

    def test_filter_by_status_failure(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?status=provider_error").json()
        assert body["total"] == 1

    def test_filter_by_provider(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?provider=mock-provider").json()
        assert body["total"] == 7

    def test_filter_by_nonexistent_provider(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?provider=ghost").json()
        assert body["total"] == 0
        assert body["records"] == []

    def test_filter_by_model(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage?model=mock-v1").json()
        assert body["total"] == 7

    def test_invalid_status_returns_400(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage?status=not_a_status")
        assert resp.status_code == 400

    def test_invalid_status_detail_lists_valid(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage?status=bad_status")
        assert "success" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# 1d. GET /api/v1/usage — empty database
# ---------------------------------------------------------------------------

class TestUsageListEmpty:
    def test_empty_db_returns_200(self, client_empty: TestClient) -> None:
        assert client_empty.get("/api/v1/usage").status_code == 200

    def test_empty_db_total_is_zero(self, client_empty: TestClient) -> None:
        body = client_empty.get("/api/v1/usage").json()
        assert body["total"] == 0
        assert body["records"] == []

    def test_no_ledger_returns_empty(self, client_no_ledger: TestClient) -> None:
        body = client_no_ledger.get("/api/v1/usage").json()
        assert body["total"] == 0


# ---------------------------------------------------------------------------
# 2a. GET /api/v1/usage/summary — shape and totals
# ---------------------------------------------------------------------------

class TestSummaryShape:
    def test_returns_200(self, client_seeded: TestClient) -> None:
        assert client_seeded.get("/api/v1/usage/summary").status_code == 200

    def test_response_has_required_fields(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        for field in (
            "total_requests", "successful_requests", "failed_requests",
            "total_prompt_tokens", "total_completion_tokens", "total_tokens",
            "cost_summary",
        ):
            assert field in body

    def test_total_requests_correct(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["total_requests"] == 7

    def test_successful_requests_correct(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["successful_requests"] == 5

    def test_failed_requests_correct(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["failed_requests"] == 2

    def test_total_prompt_tokens_correct(self, client_seeded: TestClient) -> None:
        # r1=10, r2=20, r3=30, r4=40, r5=50, r6=0, r7=0
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["total_prompt_tokens"] == 150

    def test_total_completion_tokens_correct(self, client_seeded: TestClient) -> None:
        # r1=5, r2=10, r3=15, r4=20, r5=25, r6=0, r7=0
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["total_completion_tokens"] == 75

    def test_total_tokens_equals_sum(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert body["total_tokens"] == (
            body["total_prompt_tokens"] + body["total_completion_tokens"]
        )

    def test_successful_plus_failed_equals_total(
        self, client_seeded: TestClient
    ) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        assert (
            body["successful_requests"] + body["failed_requests"]
            == body["total_requests"]
        )


# ---------------------------------------------------------------------------
# 2b. GET /api/v1/usage/summary — cost labelling
# ---------------------------------------------------------------------------

class TestSummaryCost:
    def test_cost_summary_has_required_fields(
        self, client_seeded: TestClient
    ) -> None:
        cost = client_seeded.get("/api/v1/usage/summary").json()["cost_summary"]
        for field in ("input_cost_usd", "output_cost_usd", "total_cost_usd", "is_simulated"):
            assert field in cost

    def test_mock_provider_costs_marked_simulated(
        self, client_seeded: TestClient
    ) -> None:
        cost = client_seeded.get("/api/v1/usage/summary").json()["cost_summary"]
        assert cost["is_simulated"] is True

    def test_costs_are_string_serialised_decimals(
        self, client_seeded: TestClient
    ) -> None:
        cost = client_seeded.get("/api/v1/usage/summary").json()["cost_summary"]
        # Must parse as Decimal without raising
        for field in ("input_cost_usd", "output_cost_usd", "total_cost_usd"):
            Decimal(cost[field])   # no exception

    def test_total_cost_equals_input_plus_output(
        self, client_seeded: TestClient
    ) -> None:
        cost = client_seeded.get("/api/v1/usage/summary").json()["cost_summary"]
        assert (
            Decimal(cost["total_cost_usd"])
            == Decimal(cost["input_cost_usd"]) + Decimal(cost["output_cost_usd"])
        )


# ---------------------------------------------------------------------------
# 2c. GET /api/v1/usage/summary — filters
# ---------------------------------------------------------------------------

class TestSummaryFilters:
    def test_filter_by_status_success_only(
        self, client_seeded: TestClient
    ) -> None:
        body = client_seeded.get("/api/v1/usage/summary?status=success").json()
        assert body["total_requests"] == 5
        assert body["failed_requests"] == 0

    def test_filter_by_provider(self, client_seeded: TestClient) -> None:
        body = client_seeded.get(
            "/api/v1/usage/summary?provider=mock-provider"
        ).json()
        assert body["total_requests"] == 7

    def test_filter_nonexistent_provider(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary?provider=ghost").json()
        assert body["total_requests"] == 0
        assert body["total_tokens"] == 0

    def test_invalid_status_returns_400(self, client_seeded: TestClient) -> None:
        resp = client_seeded.get("/api/v1/usage/summary?status=bad")
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 2d. GET /api/v1/usage/summary — empty database
# ---------------------------------------------------------------------------

class TestSummaryEmpty:
    def test_empty_db_returns_200(self, client_empty: TestClient) -> None:
        assert client_empty.get("/api/v1/usage/summary").status_code == 200

    def test_empty_db_all_zeros(self, client_empty: TestClient) -> None:
        body = client_empty.get("/api/v1/usage/summary").json()
        assert body["total_requests"] == 0
        assert body["total_tokens"] == 0

    def test_no_ledger_returns_zero_summary(
        self, client_no_ledger: TestClient
    ) -> None:
        body = client_no_ledger.get("/api/v1/usage/summary").json()
        assert body["total_requests"] == 0


# ---------------------------------------------------------------------------
# 3a. GET /api/v1/usage/providers — shape and grouping
# ---------------------------------------------------------------------------

class TestProvidersShape:
    def test_returns_200(self, client_seeded: TestClient) -> None:
        assert client_seeded.get("/api/v1/usage/providers").status_code == 200

    def test_has_required_fields(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/providers").json()
        assert "total_providers" in body
        assert "providers" in body

    def test_provider_entry_has_required_fields(
        self, client_seeded: TestClient
    ) -> None:
        prov = client_seeded.get("/api/v1/usage/providers").json()["providers"][0]
        for field in (
            "provider", "model", "request_count",
            "successful_requests", "failed_requests",
            "total_prompt_tokens", "total_completion_tokens",
            "total_tokens", "tokens_are_estimated",
        ):
            assert field in prov

    def test_single_provider_returned(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/providers").json()
        assert body["total_providers"] == 1
        assert len(body["providers"]) == 1

    def test_provider_name_correct(self, client_seeded: TestClient) -> None:
        prov = client_seeded.get("/api/v1/usage/providers").json()["providers"][0]
        assert prov["provider"] == "mock-provider"
        assert prov["model"] == "mock-v1"

    def test_request_count_correct(self, client_seeded: TestClient) -> None:
        prov = client_seeded.get("/api/v1/usage/providers").json()["providers"][0]
        assert prov["request_count"] == 7

    def test_successful_failed_sum(self, client_seeded: TestClient) -> None:
        prov = client_seeded.get("/api/v1/usage/providers").json()["providers"][0]
        assert prov["successful_requests"] + prov["failed_requests"] == 7

    def test_tokens_are_estimated_true_for_mock(
        self, client_seeded: TestClient
    ) -> None:
        prov = client_seeded.get("/api/v1/usage/providers").json()["providers"][0]
        assert prov["tokens_are_estimated"] is True


# ---------------------------------------------------------------------------
# 3b. GET /api/v1/usage/providers — multiple providers
# ---------------------------------------------------------------------------

class TestProvidersMultiple:
    def test_two_providers_returned(self) -> None:
        with LedgerDB(":memory:") as ledger:
            ledger.save(_rec("a1", provider="mock-provider", model="mock-v1"))
            ledger.save(_rec("a2", provider="openai", model="gpt-4o",
                              tokens_are_estimated=False))

            from app.routers.analytics import _get_ledger
            app.dependency_overrides[_get_ledger] = lambda: ledger
            try:
                with TestClient(app) as c:
                    body = c.get("/api/v1/usage/providers").json()
            finally:
                app.dependency_overrides.pop(_get_ledger, None)

        assert body["total_providers"] == 2
        provider_names = {p["provider"] for p in body["providers"]}
        assert "mock-provider" in provider_names
        assert "openai" in provider_names

    def test_two_models_same_provider(self) -> None:
        with LedgerDB(":memory:") as ledger:
            ledger.save(_rec("b1", provider="acme", model="acme-small"))
            ledger.save(_rec("b2", provider="acme", model="acme-large"))

            from app.routers.analytics import _get_ledger
            app.dependency_overrides[_get_ledger] = lambda: ledger
            try:
                with TestClient(app) as c:
                    body = c.get("/api/v1/usage/providers").json()
            finally:
                app.dependency_overrides.pop(_get_ledger, None)

        assert body["total_providers"] == 2
        models = {p["model"] for p in body["providers"]}
        assert "acme-small" in models
        assert "acme-large" in models


# ---------------------------------------------------------------------------
# 3c. GET /api/v1/usage/providers — empty database
# ---------------------------------------------------------------------------

class TestProvidersEmpty:
    def test_empty_db_returns_200(self, client_empty: TestClient) -> None:
        assert client_empty.get("/api/v1/usage/providers").status_code == 200

    def test_empty_db_zero_providers(self, client_empty: TestClient) -> None:
        body = client_empty.get("/api/v1/usage/providers").json()
        assert body["total_providers"] == 0
        assert body["providers"] == []

    def test_no_ledger_zero_providers(self, client_no_ledger: TestClient) -> None:
        body = client_no_ledger.get("/api/v1/usage/providers").json()
        assert body["total_providers"] == 0


# ---------------------------------------------------------------------------
# 4. Existing routes unaffected
# ---------------------------------------------------------------------------

class TestExistingRoutesUnaffected:
    def test_health_still_200(self, client_seeded: TestClient) -> None:
        assert client_seeded.get("/health").status_code == 200

    def test_chat_still_200(self, client_seeded: TestClient) -> None:
        resp = client_seeded.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        assert resp.status_code == 200

    def test_chat_response_shape_unchanged(self, client_seeded: TestClient) -> None:
        body = client_seeded.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Hello"}],
        }).json()
        for field in ("request_id", "model", "message", "estimated_usage", "provider"):
            assert field in body


# ---------------------------------------------------------------------------
# 5. Sensitive data not exposed
# ---------------------------------------------------------------------------

class TestSensitiveDataNotExposed:
    def test_no_prompt_in_usage_records(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage").json()
        raw = str(body)
        assert "prompt_text" not in raw
        assert "content" not in raw.lower().replace("completion_", "")

    def test_no_api_key_in_summary(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/summary").json()
        raw = str(body)
        assert "api_key" not in raw
        assert "password" not in raw
        assert "Bearer" not in raw

    def test_no_api_key_in_providers(self, client_seeded: TestClient) -> None:
        body = client_seeded.get("/api/v1/usage/providers").json()
        raw = str(body)
        assert "api_key" not in raw
        assert "secret" not in raw
