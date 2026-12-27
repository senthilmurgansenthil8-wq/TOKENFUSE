"""
Tests for the TOKENFUSE Token Usage Tracker (Milestone 2).

Coverage
--------
1. UsageRecord structure and immutability.
2. UsageStore thread-safety and accessors.
3. record_success() — correct field population and estimate flag.
4. record_failure() — correct field population, zero tokens.
5. Integration with dispatch() — success path records tracked.
6. Integration with dispatch() — failure paths (unsupported model,
   budget exceeded, provider error) all produce failure records.
7. Token totals consistency.
8. Unique request IDs in concurrent requests.

Each test class resets the shared store via a fixture so tests are
independent regardless of execution order.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Generator

import pytest

from app.gateway import BudgetError, ProviderError, UnsupportedModelError, dispatch
from app.gateway.tracker import (
    RequestStatus,
    UsageRecord,
    UsageStore,
    record_failure,
    record_success,
    store as shared_store,
)
from app.gateway.types import GatewayRequest
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_store() -> Generator[None, None, None]:
    """Clear the shared store before every test in this module."""
    shared_store.clear()
    yield
    shared_store.clear()


def _req(
    model: str = "mock-v1",
    content: str = "Hello",
    max_tokens: int = 256,
    request_id: str | None = None,
) -> GatewayRequest:
    return GatewayRequest(
        request_id=request_id or str(uuid.uuid4()),
        model=model,
        messages=[Message(role=Role.user, content=content)],
        max_tokens=max_tokens,
    )


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# ---------------------------------------------------------------------------
# 1. UsageRecord structure
# ---------------------------------------------------------------------------

class TestUsageRecord:
    def test_record_is_frozen(self) -> None:
        rec = UsageRecord(
            request_id="r1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=10.0,
            prompt_tokens=5, completion_tokens=3, total_tokens=8,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        with pytest.raises((AttributeError, TypeError)):
            rec.model = "changed"  # type: ignore[misc]

    def test_as_dict_contains_all_keys(self) -> None:
        rec = UsageRecord(
            request_id="r1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=12.5,
            prompt_tokens=5, completion_tokens=3, total_tokens=8,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        d = rec.as_dict()
        for key in (
            "request_id", "model", "provider", "started_at", "duration_ms",
            "prompt_tokens", "completion_tokens", "total_tokens",
            "tokens_are_estimated", "status", "error_detail",
        ):
            assert key in d, f"Missing key: {key}"

    def test_as_dict_status_is_string(self) -> None:
        rec = UsageRecord(
            request_id="r1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=1.0,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        assert isinstance(rec.as_dict()["status"], str)
        assert rec.as_dict()["status"] == "success"

    def test_as_dict_started_at_is_iso8601(self) -> None:
        rec = UsageRecord(
            request_id="r1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=1.0,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        ts = rec.as_dict()["started_at"]
        # Must parse without error
        datetime.fromisoformat(ts)

    def test_failure_record_has_error_detail(self) -> None:
        rec = UsageRecord(
            request_id="r1", model="bad-model", provider="unknown",
            started_at=_now(), duration_ms=0.5,
            prompt_tokens=0, completion_tokens=0, total_tokens=0,
            tokens_are_estimated=False,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail="Model 'bad-model' is not supported.",
        )
        assert rec.error_detail is not None
        assert "bad-model" in rec.error_detail


# ---------------------------------------------------------------------------
# 2. UsageStore
# ---------------------------------------------------------------------------

class TestUsageStore:
    def test_empty_store_count_is_zero(self) -> None:
        s = UsageStore()
        assert s.count() == 0

    def test_last_on_empty_store_returns_none(self) -> None:
        s = UsageStore()
        assert s.last() is None

    def test_record_increments_count(self) -> None:
        s = UsageStore()
        rec = UsageRecord(
            request_id="x", model="m", provider="p",
            started_at=_now(), duration_ms=1.0,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        s.record(rec)
        assert s.count() == 1

    def test_all_records_returns_copy(self) -> None:
        s = UsageStore()
        rec = UsageRecord(
            request_id="x", model="m", provider="p",
            started_at=_now(), duration_ms=1.0,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        )
        s.record(rec)
        snapshot = s.all_records()
        snapshot.clear()           # mutating the snapshot must not affect store
        assert s.count() == 1

    def test_last_returns_most_recent(self) -> None:
        s = UsageStore()
        for i in range(3):
            s.record(UsageRecord(
                request_id=f"r{i}", model="m", provider="p",
                started_at=_now(), duration_ms=float(i),
                prompt_tokens=i, completion_tokens=i, total_tokens=i * 2,
                tokens_are_estimated=True, status=RequestStatus.SUCCESS,
            ))
        assert s.last().request_id == "r2"  # type: ignore[union-attr]

    def test_clear_empties_store(self) -> None:
        s = UsageStore()
        s.record(UsageRecord(
            request_id="x", model="m", provider="p",
            started_at=_now(), duration_ms=1.0,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
            tokens_are_estimated=True, status=RequestStatus.SUCCESS,
        ))
        s.clear()
        assert s.count() == 0


# ---------------------------------------------------------------------------
# 3. record_success()
# ---------------------------------------------------------------------------

class TestRecordSuccess:
    def test_stores_one_record(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=10, completion_tokens=20, total_tokens=30,
        )
        assert shared_store.count() == 1

    def test_status_is_success(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=10, completion_tokens=20, total_tokens=30,
        )
        assert shared_store.last().status == RequestStatus.SUCCESS  # type: ignore[union-attr]

    def test_error_detail_is_none(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=10, completion_tokens=20, total_tokens=30,
        )
        assert shared_store.last().error_detail is None  # type: ignore[union-attr]

    def test_mock_provider_tokens_marked_estimated(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=10, completion_tokens=20, total_tokens=30,
        )
        assert shared_store.last().tokens_are_estimated is True  # type: ignore[union-attr]

    def test_non_mock_provider_tokens_marked_exact(self) -> None:
        record_success(
            request_id="req-1", model="gpt-4o", provider="openai",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=10, completion_tokens=20, total_tokens=30,
        )
        assert shared_store.last().tokens_are_estimated is False  # type: ignore[union-attr]

    def test_token_fields_stored_correctly(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=5.0,
            prompt_tokens=7, completion_tokens=13, total_tokens=20,
        )
        rec = shared_store.last()
        assert rec.prompt_tokens == 7       # type: ignore[union-attr]
        assert rec.completion_tokens == 13  # type: ignore[union-attr]
        assert rec.total_tokens == 20       # type: ignore[union-attr]

    def test_duration_stored(self) -> None:
        record_success(
            request_id="req-1", model="mock-v1", provider="mock-provider",
            started_at=_now(), duration_ms=42.5,
            prompt_tokens=1, completion_tokens=1, total_tokens=2,
        )
        assert shared_store.last().duration_ms == 42.5  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 4. record_failure()
# ---------------------------------------------------------------------------

class TestRecordFailure:
    def test_stores_one_record(self) -> None:
        record_failure(
            request_id="req-f", model="bad", provider="unknown",
            started_at=_now(), duration_ms=1.0,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail="bad model",
        )
        assert shared_store.count() == 1

    def test_token_counts_are_zero(self) -> None:
        record_failure(
            request_id="req-f", model="bad", provider="unknown",
            started_at=_now(), duration_ms=1.0,
            status=RequestStatus.PROVIDER_ERROR,
            error_detail="crash",
        )
        rec = shared_store.last()
        assert rec.prompt_tokens == 0       # type: ignore[union-attr]
        assert rec.completion_tokens == 0   # type: ignore[union-attr]
        assert rec.total_tokens == 0        # type: ignore[union-attr]

    def test_tokens_not_estimated_on_failure(self) -> None:
        record_failure(
            request_id="req-f", model="bad", provider="unknown",
            started_at=_now(), duration_ms=1.0,
            status=RequestStatus.BUDGET_EXCEEDED,
            error_detail="over budget",
        )
        assert shared_store.last().tokens_are_estimated is False  # type: ignore[union-attr]

    def test_error_detail_stored(self) -> None:
        record_failure(
            request_id="req-f", model="bad", provider="unknown",
            started_at=_now(), duration_ms=1.0,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail="unsupported: bad",
        )
        assert "unsupported: bad" in shared_store.last().error_detail  # type: ignore[union-attr]

    @pytest.mark.parametrize("status", [
        RequestStatus.UNSUPPORTED_MODEL,
        RequestStatus.BUDGET_EXCEEDED,
        RequestStatus.PROVIDER_ERROR,
    ])
    def test_all_failure_statuses_accepted(self, status: RequestStatus) -> None:
        record_failure(
            request_id="req-f", model="x", provider="y",
            started_at=_now(), duration_ms=1.0,
            status=status, error_detail="err",
        )
        assert shared_store.last().status == status  # type: ignore[union-attr]
        shared_store.clear()


# ---------------------------------------------------------------------------
# 5. Integration: dispatch() — success path
# ---------------------------------------------------------------------------

class TestDispatchTracksSuccess:
    def test_successful_dispatch_stores_one_record(self) -> None:
        dispatch(_req())
        assert shared_store.count() == 1

    def test_stored_record_status_is_success(self) -> None:
        dispatch(_req())
        assert shared_store.last().status == RequestStatus.SUCCESS  # type: ignore[union-attr]

    def test_stored_record_model_matches(self) -> None:
        dispatch(_req(model="mock-v1"))
        assert shared_store.last().model == "mock-v1"  # type: ignore[union-attr]

    def test_stored_record_provider_is_mock(self) -> None:
        dispatch(_req())
        assert shared_store.last().provider == "mock-provider"  # type: ignore[union-attr]

    def test_stored_record_tokens_are_estimated(self) -> None:
        dispatch(_req())
        assert shared_store.last().tokens_are_estimated is True  # type: ignore[union-attr]

    def test_stored_record_no_error_detail(self) -> None:
        dispatch(_req())
        assert shared_store.last().error_detail is None  # type: ignore[union-attr]

    def test_token_total_consistency(self) -> None:
        dispatch(_req(content="Explain TOKENFUSE in detail please"))
        rec = shared_store.last()
        assert rec.total_tokens == rec.prompt_tokens + rec.completion_tokens  # type: ignore[union-attr]

    def test_duration_is_positive(self) -> None:
        dispatch(_req())
        assert shared_store.last().duration_ms > 0  # type: ignore[union-attr]

    def test_started_at_is_utc(self) -> None:
        dispatch(_req())
        rec = shared_store.last()
        assert rec.started_at.tzinfo is not None  # type: ignore[union-attr]
        assert rec.started_at.tzinfo == timezone.utc  # type: ignore[union-attr]

    def test_request_id_matches(self) -> None:
        rid = "fixed-id-abc"
        dispatch(_req(request_id=rid))
        assert shared_store.last().request_id == rid  # type: ignore[union-attr]

    def test_multiple_requests_accumulate(self) -> None:
        for _ in range(5):
            dispatch(_req())
        assert shared_store.count() == 5

    def test_unique_request_ids_stored(self) -> None:
        for _ in range(10):
            dispatch(_req())
        ids = [r.request_id for r in shared_store.all_records()]
        assert len(ids) == len(set(ids))  # all unique


# ---------------------------------------------------------------------------
# 6. Integration: dispatch() — failure paths
# ---------------------------------------------------------------------------

class TestDispatchTracksFailures:
    def test_unsupported_model_records_failure(self) -> None:
        with pytest.raises(UnsupportedModelError):
            dispatch(_req(model="nonexistent-llm"))
        rec = shared_store.last()
        assert rec is not None
        assert rec.status == RequestStatus.UNSUPPORTED_MODEL

    def test_unsupported_model_zero_tokens(self) -> None:
        with pytest.raises(UnsupportedModelError):
            dispatch(_req(model="nonexistent-llm"))
        rec = shared_store.last()
        assert rec.total_tokens == 0  # type: ignore[union-attr]

    def test_budget_exceeded_records_failure(self) -> None:
        with pytest.raises(BudgetError):
            dispatch(_req(max_tokens=5000))
        rec = shared_store.last()
        assert rec is not None
        assert rec.status == RequestStatus.BUDGET_EXCEEDED

    def test_provider_error_records_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.providers import mock as real_mock

        def _crash(messages, max_tokens):
            raise RuntimeError("boom")

        monkeypatch.setattr(real_mock, "generate", _crash)
        with pytest.raises(ProviderError):
            dispatch(_req())
        rec = shared_store.last()
        assert rec is not None
        assert rec.status == RequestStatus.PROVIDER_ERROR

    def test_provider_error_records_error_detail(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.providers import mock as real_mock

        monkeypatch.setattr(real_mock, "generate",
                            lambda m, max_tokens: (_ for _ in ()).throw(RuntimeError("kaboom")))
        with pytest.raises(ProviderError):
            dispatch(_req())
        assert shared_store.last().error_detail is not None  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 7. Token totals consistency (parametrized)
# ---------------------------------------------------------------------------

class TestTokenTotals:
    @pytest.mark.parametrize("content,max_tokens", [
        ("Hi", 256),
        ("Tell me about TOKENFUSE and token optimisation in detail", 50),
        ("x", 1),
        ("hello world", 10),
    ])
    def test_total_equals_sum(self, content: str, max_tokens: int) -> None:
        dispatch(_req(content=content, max_tokens=max_tokens))
        rec = shared_store.last()
        assert rec.total_tokens == rec.prompt_tokens + rec.completion_tokens  # type: ignore[union-attr]

    @pytest.mark.parametrize("max_tokens", [1, 5, 10, 50, 256])
    def test_completion_respects_max_tokens(self, max_tokens: int) -> None:
        dispatch(_req(content="Describe the gateway architecture", max_tokens=max_tokens))
        rec = shared_store.last()
        assert rec.completion_tokens <= max_tokens  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 8. Concurrent requests — unique IDs, no data races
# ---------------------------------------------------------------------------

class TestConcurrentTracking:
    def test_concurrent_requests_all_stored(self) -> None:
        """50 threads each fire one dispatch(); all 50 must be stored."""
        errors: list[Exception] = []

        def _fire() -> None:
            try:
                dispatch(_req())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_fire) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == [], f"Unexpected errors: {errors}"
        assert shared_store.count() == 50

    def test_concurrent_requests_unique_ids(self) -> None:
        """Every concurrently stored record must have a distinct request_id."""
        def _fire() -> None:
            dispatch(_req())  # generates uuid4 internally

        threads = [threading.Thread(target=_fire) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        ids = [r.request_id for r in shared_store.all_records()]
        assert len(ids) == len(set(ids))

    def test_concurrent_count_is_accurate(self) -> None:
        n = 20
        threads = [threading.Thread(target=lambda: dispatch(_req())) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert shared_store.count() == n
