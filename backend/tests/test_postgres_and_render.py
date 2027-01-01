"""
PostgreSQL persistence, recovery, agent-history isolation, and Render CORS tests.
Uses an in-process SQLite-backed psycopg-compatible connection shim so real
SQL queries, migrations, transactions, and recovery paths are verified without
requiring a live external PostgreSQL server.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.gateway import tracker
from app.gateway.persistence import LedgerDB, LedgerError, create_ledger
from app.gateway.postgres_persistence import PostgresLedgerDB, _normalize_pg_url
from app.gateway.tracker import RequestStatus, UsageRecord
from app.main import _parse_cors_origins, app
from app.security.auth import issue_dev_token
from app.security.middleware import rate_limiter


class _PgToSqliteCursor:
    def __init__(self, cur: sqlite3.Cursor) -> None:
        self._cur = cur

    def execute(self, sql: str, params: tuple = ()) -> None:
        translated = (
            sql.replace("DOUBLE PRECISION", "REAL")
            .replace("ADD COLUMN IF NOT EXISTS", "ADD COLUMN")
            .replace("%s", "?")
        )
        # SQLite does not support ADD COLUMN IF NOT EXISTS; ignore duplicate column errors in test shim.
        try:
            self._cur.execute(translated, params)
        except sqlite3.OperationalError as exc:
            if "duplicate column name" in str(exc).lower():
                return
            raise

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self._cur.close()


class _PgToSqliteConn:
    def __init__(self, db_path: str) -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self.closed = False

    def cursor(self) -> _PgToSqliteCursor:
        return _PgToSqliteCursor(self._conn.cursor())

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self.closed = True
        self._conn.close()


class TestPostgresPersistenceAndRecovery:
    def test_postgres_url_normalization_and_factory(self):
        assert _normalize_pg_url("postgres://u:p@host/db") == "postgresql://u:p@host/db?sslmode=require"
        assert _normalize_pg_url("postgres://u:p@localhost/db") == "postgresql://u:p@localhost/db"
        ledger = create_ledger(db_path=":memory:", database_url="")
        assert isinstance(ledger, LedgerDB)
        ledger.close()

    def test_postgres_ledger_crud_persistence_and_recovery(self, tmp_path):
        db_file = str(tmp_path / "pg_sim.db")
        calls = {"n": 0}

        def connect_fn(_dsn: str):
            calls["n"] += 1
            return _PgToSqliteConn(db_file)

        pg = PostgresLedgerDB("postgres://user:pass@localhost:5432/tokenfuse", connect_fn=connect_fn)
        assert pg.ping() is True

        rec = UsageRecord(
            request_id="pg-req-1",
            model="gpt-4o-mini",
            provider="openai",
            started_at=datetime.now(tz=timezone.utc),
            duration_ms=12.5,
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
            tokens_are_estimated=False,
            status=RequestStatus.SUCCESS,
            language="python",
            user_id="user-pg-1",
        )
        pg.save(rec)
        pg.save_user_budget_config(
            user_id="user-pg-1",
            request_token_limit=1000,
            task_token_limit=5000,
            agent_token_limit=10000,
            global_token_limit=50000,
            updated_at=datetime.now(tz=timezone.utc).isoformat(),
        )
        pg.save_agent_run(
            {
                "run_id": "run-1",
                "agent_id": "user:user-pg-1",
                "task_id": "task-1",
                "user_id": "user-pg-1",
                "model": "mock-v1",
                "status": "completed",
                "progress": 1.0,
                "task_summary": "echo: hi",
                "result": {"ok": True},
                "created_at": datetime.now(tz=timezone.utc).isoformat(),
            }
        )
        pg.create_user(
            user_id="usr-pg-1",
            username="pg-user",
            email="pg-user@example.com",
            password_hash="hashed-password",
            role="user",
        )

        # Simulate connection drop and automatic recovery on next read
        pg._conn.close()
        loaded = pg.load_one("pg-req-1")
        assert loaded is not None
        assert loaded.user_id == "user-pg-1"
        assert calls["n"] >= 2
        assert pg.count() == 1
        assert pg.get_user_budget_config("user-pg-1")["global_token_limit"] == 50000
        assert len(pg.list_agent_runs(user_id="user-pg-1")) == 1
        assert len(pg.list_agent_runs(user_id="other-user")) == 0
        pg.close()

        restarted = PostgresLedgerDB(
            "postgres://user:pass@localhost:5432/tokenfuse",
            connect_fn=connect_fn,
        )
        assert restarted.load_one("pg-req-1") is not None
        assert restarted.get_user_by_username("PG-USER")["user_id"] == "usr-pg-1"
        assert restarted.get_user_budget_config("user-pg-1")["global_token_limit"] == 50000
        assert len(restarted.list_agent_runs(user_id="user-pg-1")) == 1
        restarted.close()

    def test_postgres_ping_reconnects_after_connection_failure(self, tmp_path):
        db_file = str(tmp_path / "pg_ping.db")
        calls = {"n": 0}

        def connect_fn(_dsn: str):
            calls["n"] += 1
            return _PgToSqliteConn(db_file)

        pg = PostgresLedgerDB(
            "postgres://user:pass@localhost:5432/tokenfuse",
            connect_fn=connect_fn,
        )
        pg._conn.close()
        assert pg.ping() is True
        assert calls["n"] >= 2
        pg.close()

    def test_postgres_connection_failure_raises_ledger_error_without_leaking_dsn(self):
        secret_dsn = "postgresql://admin:super-secret-pg-pass@db.render.internal:5432/prod"

        def fail_connect(_dsn: str):
            raise RuntimeError(f"cannot connect to {secret_dsn}")

        with pytest.raises(LedgerError) as exc_info:
            PostgresLedgerDB(secret_dsn, connect_fn=fail_connect)
        assert "super-secret-pg-pass" not in str(exc_info.value)


class TestAgentAuthIsolationAndRenderCors:
    def test_github_pages_cors_origin_parsed_safely(self):
        origins = _parse_cors_origins("https://senthilmurgansenthil8-wq.github.io, *")
        assert origins == ["https://senthilmurgansenthil8-wq.github.io"]

    def test_agent_runs_require_auth_and_isolate_users(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "dev")
        rate_limiter.clear()
        tracker.store.clear()

        tok_a = issue_dev_token(user_id="user-a", username="alice")
        tok_b = issue_dev_token(user_id="user-b", username="bob")

        with TestClient(app) as client:
            assert client.post("/api/v1/agent/runs", json={"task": "echo: hi"}).status_code == 401

            r_a = client.post(
                "/api/v1/agent/runs",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"task": "echo: hello from A"},
            )
            assert r_a.status_code == 200
            assert r_a.json()["agent_id"] == "user:user-a"

            runs_a = client.get("/api/v1/agent/runs", headers={"Authorization": f"Bearer {tok_a}"}).json()
            runs_b = client.get("/api/v1/agent/runs", headers={"Authorization": f"Bearer {tok_b}"}).json()
            assert runs_a["total"] == 1
            assert runs_b["total"] == 0


class TestProductionDatabaseFailClosed:
    def test_production_startup_fails_when_database_url_missing(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "production")
        monkeypatch.setattr(settings, "auth_mode", "cognito")
        monkeypatch.setattr(settings, "cognito_region", "us-east-1")
        monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_pool")
        monkeypatch.setattr(settings, "cognito_app_client_id", "client-123")
        monkeypatch.setattr(settings, "cognito_domain", "tokenfuse.auth.us-east-1.amazoncognito.com")
        monkeypatch.setattr(settings, "database_url", SecretStr(""))

        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            with TestClient(app):
                pass

    def test_production_startup_fails_when_postgres_init_fails_without_leaking_dsn(
        self, monkeypatch, caplog
    ):
        secret_dsn = "postgresql://admin:super-secret-pg-pass@db.render.internal:5432/prod"
        monkeypatch.setattr(settings, "environment", "production")
        monkeypatch.setattr(settings, "auth_mode", "cognito")
        monkeypatch.setattr(settings, "cognito_region", "us-east-1")
        monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_pool")
        monkeypatch.setattr(settings, "cognito_app_client_id", "client-123")
        monkeypatch.setattr(settings, "cognito_domain", "tokenfuse.auth.us-east-1.amazoncognito.com")
        monkeypatch.setattr(settings, "database_url", SecretStr(secret_dsn))

        def fail_create_ledger(_db_path: str, _database_url: str):
            raise LedgerError("PostgreSQL connection failed")

        monkeypatch.setattr("app.gateway.persistence.create_ledger", fail_create_ledger)

        with pytest.raises(RuntimeError, match="PostgreSQL persistence"):
            with TestClient(app):
                pass

        assert "super-secret-pg-pass" not in caplog.text

    def test_development_startup_remains_compatible_without_database_url(self, monkeypatch):
        monkeypatch.setattr(settings, "environment", "development")
        monkeypatch.setattr(settings, "auth_mode", "none")
        monkeypatch.setattr(settings, "database_url", SecretStr(""))
        monkeypatch.setattr(settings, "db_path", ":memory:")

        with TestClient(app) as client:
            resp = client.get("/health")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ok"
