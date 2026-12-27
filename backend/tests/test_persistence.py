"""
Tests for the TOKENFUSE Persistent Usage Ledger (Milestone 4).

Coverage
--------
1.  LedgerDB initialisation — in-memory and file-based.
2.  Save and retrieve a single record.
3.  Retrieve all records (ordering, count).
4.  Duplicate request_id raises LedgerError.
5.  load_one() returns None for a missing record.
6.  Database restart persistence (close and re-open same file).
7.  Concurrent writes — thread-safety of save().
8.  Invalid / edge-case records (zero tokens, failure records).
9.  Sensitive-data exclusion — no prompt content, no credentials.
10. UsageStore + LedgerDB integration — record() writes to both.
11. LedgerDB failure is swallowed by UsageStore (gateway not broken).
12. Count() accuracy.
13. Round-trip fidelity — all fields survive save → load unchanged.
"""

from __future__ import annotations

import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from typing import Generator

import pytest

from app.gateway.persistence import LedgerDB, LedgerError
from app.gateway.tracker import RequestStatus, UsageRecord, UsageStore


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _make_record(
    request_id: str | None = None,
    model: str = "mock-v1",
    provider: str = "mock-provider",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    status: RequestStatus = RequestStatus.SUCCESS,
    error_detail: str | None = None,
    tokens_are_estimated: bool = True,
) -> UsageRecord:
    rid = request_id or str(uuid.uuid4())
    return UsageRecord(
        request_id=rid,
        model=model,
        provider=provider,
        started_at=_now(),
        duration_ms=12.5,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        tokens_are_estimated=tokens_are_estimated,
        status=status,
        error_detail=error_detail,
    )


@pytest.fixture()
def mem_db() -> Generator[LedgerDB, None, None]:
    """Fresh in-memory LedgerDB for each test."""
    with LedgerDB(":memory:") as db:
        yield db


@pytest.fixture()
def tmp_db() -> Generator[LedgerDB, None, None]:
    """Fresh file-based LedgerDB in a temp directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "test_usage.db")
        with LedgerDB(path) as db:
            yield db


# ---------------------------------------------------------------------------
# 1. Initialisation
# ---------------------------------------------------------------------------

class TestLedgerDBInit:
    def test_in_memory_db_created(self) -> None:
        with LedgerDB(":memory:") as db:
            assert db.count() == 0

    def test_file_db_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "sub", "usage.db")
            with LedgerDB(path) as db:
                assert db.count() == 0
            assert os.path.exists(path)

    def test_parent_directory_created_automatically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "a", "b", "c", "usage.db")
            with LedgerDB(path):
                pass
            assert os.path.exists(path)

    def test_context_manager_closes_cleanly(self) -> None:
        with LedgerDB(":memory:") as db:
            db.save(_make_record())
        # close() after __exit__ must not raise
        db.close()


# ---------------------------------------------------------------------------
# 2. Save and retrieve a single record
# ---------------------------------------------------------------------------

class TestSaveAndRetrieve:
    def test_save_increments_count(self, mem_db: LedgerDB) -> None:
        mem_db.save(_make_record())
        assert mem_db.count() == 1

    def test_load_one_returns_correct_record(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="req-abc")
        mem_db.save(rec)
        loaded = mem_db.load_one("req-abc")
        assert loaded is not None
        assert loaded.request_id == "req-abc"

    def test_load_one_model_matches(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", model="mock-v1")
        mem_db.save(rec)
        assert mem_db.load_one("r1").model == "mock-v1"  # type: ignore[union-attr]

    def test_load_one_provider_matches(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", provider="mock-provider")
        mem_db.save(rec)
        assert mem_db.load_one("r1").provider == "mock-provider"  # type: ignore[union-attr]

    def test_load_one_token_counts_match(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", prompt_tokens=7, completion_tokens=3)
        mem_db.save(rec)
        loaded = mem_db.load_one("r1")
        assert loaded.prompt_tokens == 7       # type: ignore[union-attr]
        assert loaded.completion_tokens == 3   # type: ignore[union-attr]
        assert loaded.total_tokens == 10       # type: ignore[union-attr]

    def test_load_one_status_matches(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", status=RequestStatus.SUCCESS)
        mem_db.save(rec)
        assert mem_db.load_one("r1").status == RequestStatus.SUCCESS  # type: ignore[union-attr]

    def test_load_one_tokens_are_estimated_matches(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", tokens_are_estimated=True)
        mem_db.save(rec)
        assert mem_db.load_one("r1").tokens_are_estimated is True  # type: ignore[union-attr]

    def test_load_one_error_detail_none_on_success(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r1", status=RequestStatus.SUCCESS)
        mem_db.save(rec)
        assert mem_db.load_one("r1").error_detail is None  # type: ignore[union-attr]

    def test_load_one_error_detail_stored_on_failure(self, mem_db: LedgerDB) -> None:
        rec = _make_record(
            request_id="r1",
            status=RequestStatus.PROVIDER_ERROR,
            error_detail="Provider raised RuntimeError",
        )
        mem_db.save(rec)
        loaded = mem_db.load_one("r1")
        assert loaded.error_detail == "Provider raised RuntimeError"  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 3. Retrieve all records
# ---------------------------------------------------------------------------

class TestLoadAll:
    def test_load_all_empty(self, mem_db: LedgerDB) -> None:
        assert mem_db.load_all() == []

    def test_load_all_returns_all(self, mem_db: LedgerDB) -> None:
        for _ in range(5):
            mem_db.save(_make_record())
        assert len(mem_db.load_all()) == 5

    def test_load_all_order_is_chronological(self, mem_db: LedgerDB) -> None:
        ids = [str(i) for i in range(3)]
        for rid in ids:
            mem_db.save(_make_record(request_id=rid))
        loaded_ids = [r.request_id for r in mem_db.load_all()]
        assert loaded_ids == ids


# ---------------------------------------------------------------------------
# 4. Duplicate request_id
# ---------------------------------------------------------------------------

class TestDuplicateRequestId:
    def test_duplicate_raises_ledger_error(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="dup-id")
        mem_db.save(rec)
        with pytest.raises(LedgerError, match="dup-id"):
            mem_db.save(rec)

    def test_duplicate_does_not_add_second_row(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="dup-id")
        mem_db.save(rec)
        try:
            mem_db.save(rec)
        except LedgerError:
            pass
        assert mem_db.count() == 1

    def test_different_ids_both_saved(self, mem_db: LedgerDB) -> None:
        mem_db.save(_make_record(request_id="id-1"))
        mem_db.save(_make_record(request_id="id-2"))
        assert mem_db.count() == 2


# ---------------------------------------------------------------------------
# 5. Missing records
# ---------------------------------------------------------------------------

class TestMissingRecord:
    def test_load_one_missing_returns_none(self, mem_db: LedgerDB) -> None:
        assert mem_db.load_one("does-not-exist") is None

    def test_load_one_after_save_different_id_returns_none(
        self, mem_db: LedgerDB
    ) -> None:
        mem_db.save(_make_record(request_id="present"))
        assert mem_db.load_one("absent") is None


# ---------------------------------------------------------------------------
# 6. Database restart persistence
# ---------------------------------------------------------------------------

class TestDatabaseRestart:
    def test_records_survive_close_and_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "usage.db")
            rec = _make_record(request_id="persistent-id")

            # Write and close
            with LedgerDB(path) as db:
                db.save(rec)
                assert db.count() == 1

            # Re-open and read
            with LedgerDB(path) as db2:
                assert db2.count() == 1
                loaded = db2.load_one("persistent-id")
                assert loaded is not None
                assert loaded.request_id == "persistent-id"
                assert loaded.prompt_tokens == rec.prompt_tokens

    def test_multiple_sessions_accumulate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "usage.db")

            with LedgerDB(path) as db:
                db.save(_make_record(request_id="s1"))

            with LedgerDB(path) as db:
                db.save(_make_record(request_id="s2"))

            with LedgerDB(path) as db:
                assert db.count() == 2

    def test_all_fields_survive_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "usage.db")
            orig = _make_record(
                request_id="full-round-trip",
                model="mock-v1",
                provider="mock-provider",
                prompt_tokens=42,
                completion_tokens=17,
                status=RequestStatus.SUCCESS,
                tokens_are_estimated=True,
            )
            with LedgerDB(path) as db:
                db.save(orig)

            with LedgerDB(path) as db:
                loaded = db.load_one("full-round-trip")

            assert loaded is not None
            assert loaded.model == orig.model
            assert loaded.provider == orig.provider
            assert loaded.prompt_tokens == orig.prompt_tokens
            assert loaded.completion_tokens == orig.completion_tokens
            assert loaded.total_tokens == orig.total_tokens
            assert loaded.tokens_are_estimated == orig.tokens_are_estimated
            assert loaded.status == orig.status
            assert loaded.error_detail == orig.error_detail


# ---------------------------------------------------------------------------
# 7. Concurrent writes
# ---------------------------------------------------------------------------

class TestConcurrentWrites:
    def test_50_concurrent_saves_all_stored(self, tmp_db: LedgerDB) -> None:
        errors: list[Exception] = []

        def _save() -> None:
            try:
                tmp_db.save(_make_record())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_save) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == [], f"Unexpected errors: {errors}"
        assert tmp_db.count() == 50

    def test_concurrent_reads_during_writes(self, tmp_db: LedgerDB) -> None:
        """Writers and readers running concurrently must not raise."""
        errors: list[Exception] = []

        def _write() -> None:
            try:
                tmp_db.save(_make_record())
            except Exception as exc:
                errors.append(exc)

        def _read() -> None:
            try:
                tmp_db.load_all()
            except Exception as exc:
                errors.append(exc)

        threads = (
            [threading.Thread(target=_write) for _ in range(20)]
            + [threading.Thread(target=_read) for _ in range(10)]
        )
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == []


# ---------------------------------------------------------------------------
# 8. Edge-case records
# ---------------------------------------------------------------------------

class TestEdgeCaseRecords:
    def test_zero_token_record_saved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(
            request_id="zero",
            prompt_tokens=0,
            completion_tokens=0,
            status=RequestStatus.UNSUPPORTED_MODEL,
            error_detail="Model not found",
        )
        mem_db.save(rec)
        loaded = mem_db.load_one("zero")
        assert loaded.total_tokens == 0  # type: ignore[union-attr]

    @pytest.mark.parametrize("status", list(RequestStatus))
    def test_all_status_values_round_trip(
        self, mem_db: LedgerDB, status: RequestStatus
    ) -> None:
        rid = f"status-{status.value}"
        rec = _make_record(
            request_id=rid,
            status=status,
            error_detail=None if status == RequestStatus.SUCCESS else "err",
        )
        mem_db.save(rec)
        loaded = mem_db.load_one(rid)
        assert loaded.status == status  # type: ignore[union-attr]

    def test_none_error_detail_preserved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="r-none", error_detail=None)
        mem_db.save(rec)
        assert mem_db.load_one("r-none").error_detail is None  # type: ignore[union-attr]

    def test_non_estimated_tokens_preserved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="exact", tokens_are_estimated=False)
        mem_db.save(rec)
        assert mem_db.load_one("exact").tokens_are_estimated is False  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 9. Sensitive-data exclusion
# ---------------------------------------------------------------------------

class TestSensitiveDataExclusion:
    def test_no_prompt_column_in_schema(self, mem_db: LedgerDB) -> None:
        """The table must not have a column that could store prompt text."""
        import sqlite3
        with sqlite3.connect(":memory:") as conn:
            # Create the same schema via LedgerDB
            pass
        # Inspect the actual schema via mem_db's connection
        rows = mem_db._conn.execute(
            "PRAGMA table_info(usage_ledger)"
        ).fetchall()
        col_names = {r[1] for r in rows}
        forbidden = {"prompt", "content", "message", "api_key",
                     "secret", "password", "token_value"}
        assert col_names.isdisjoint(forbidden), (
            f"Forbidden columns found: {col_names & forbidden}"
        )

    def test_expected_columns_present(self, mem_db: LedgerDB) -> None:
        rows = mem_db._conn.execute(
            "PRAGMA table_info(usage_ledger)"
        ).fetchall()
        col_names = {r[1] for r in rows}
        required = {
            "request_id", "model", "provider", "started_at", "duration_ms",
            "prompt_tokens", "completion_tokens", "total_tokens",
            "tokens_are_estimated", "status", "error_detail",
        }
        assert required.issubset(col_names)

    def test_saving_does_not_store_prompt_text(self, mem_db: LedgerDB) -> None:
        """Even if someone constructed a record with request_id containing
        sensitive text, the DB row must only have the declared columns."""
        rec = _make_record(request_id="safe-id")
        mem_db.save(rec)
        row = mem_db._conn.execute(
            "SELECT * FROM usage_ledger WHERE request_id='safe-id'"
        ).fetchone()
        # Row is a tuple; convert to string for a broad check
        row_str = str(row)
        # None of these should appear — they are not in any column
        assert "api_key" not in row_str
        assert "password" not in row_str
        assert "Bearer" not in row_str


# ---------------------------------------------------------------------------
# 10. UsageStore + LedgerDB integration
# ---------------------------------------------------------------------------

class TestUsageStoreIntegration:
    def test_record_writes_to_both_memory_and_db(self) -> None:
        with LedgerDB(":memory:") as ledger:
            store = UsageStore(ledger=ledger)
            rec = _make_record()
            store.record(rec)

            # In-memory side
            assert store.count() == 1
            assert store.last() is rec

            # DB side
            assert ledger.count() == 1

    def test_all_records_retrievable_from_db(self) -> None:
        with LedgerDB(":memory:") as ledger:
            store = UsageStore(ledger=ledger)
            for _ in range(3):
                store.record(_make_record())

            db_records = ledger.load_all()
            assert len(db_records) == 3

    def test_store_without_ledger_still_works(self) -> None:
        """Passing no ledger must leave behaviour identical to Milestone 2."""
        store = UsageStore()
        store.record(_make_record())
        assert store.count() == 1

    def test_store_clear_does_not_affect_db(self) -> None:
        """clear() removes in-memory records but NOT database rows."""
        with LedgerDB(":memory:") as ledger:
            store = UsageStore(ledger=ledger)
            store.record(_make_record())
            store.clear()
            # Memory cleared
            assert store.count() == 0
            # DB untouched
            assert ledger.count() == 1


# ---------------------------------------------------------------------------
# 11. LedgerDB failure is swallowed by UsageStore
# ---------------------------------------------------------------------------

class TestLedgerFailureIsolation:
    def test_duplicate_in_db_does_not_break_memory_store(self) -> None:
        """If the DB rejects a duplicate, the in-memory store still grows."""
        with LedgerDB(":memory:") as ledger:
            store = UsageStore(ledger=ledger)
            rec = _make_record(request_id="dup")
            store.record(rec)       # first write — OK in both
            store.record(rec)       # duplicate in DB; memory still appends

            # Memory has two entries (store doesn't deduplicate)
            assert store.count() == 2
            # DB still has only one (PRIMARY KEY constraint)
            assert ledger.count() == 1

    def test_broken_ledger_does_not_raise_on_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A completely broken ledger.save() must not propagate the exception."""
        with LedgerDB(":memory:") as ledger:
            def _explode(record: UsageRecord) -> None:
                raise RuntimeError("disk full")
            monkeypatch.setattr(ledger, "save", _explode)

            store = UsageStore(ledger=ledger)
            rec = _make_record()
            store.record(rec)   # must not raise

            assert store.count() == 1


# ---------------------------------------------------------------------------
# 12. Round-trip fidelity
# ---------------------------------------------------------------------------

class TestRoundTripFidelity:
    def test_started_at_timezone_preserved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="tz-check")
        mem_db.save(rec)
        loaded = mem_db.load_one("tz-check")
        assert loaded.started_at.tzinfo is not None  # type: ignore[union-attr]

    def test_duration_ms_preserved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="dur")
        mem_db.save(rec)
        loaded = mem_db.load_one("dur")
        assert abs(loaded.duration_ms - 12.5) < 1e-9  # type: ignore[union-attr]

    def test_model_name_preserved(self, mem_db: LedgerDB) -> None:
        rec = _make_record(request_id="mn", model="mock-v1")
        mem_db.save(rec)
        assert mem_db.load_one("mn").model == "mock-v1"  # type: ignore[union-attr]
