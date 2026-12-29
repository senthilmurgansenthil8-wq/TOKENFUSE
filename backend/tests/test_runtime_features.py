"""
Tests for TOKENFUSE backend expansion (non-AI tasks):
  - GET /api/v1/models (model discovery, zero secrets)
  - GET /api/v1/loops, POST /api/v1/loops/config, POST /api/v1/loops/{id}/status, POST /api/v1/loops/analyze
  - GET /api/v1/protection, POST /api/v1/protection/config (real enforcement!), POST /api/v1/protection/reset-breaker
  - GET /api/v1/alerts, deduplication, POST /api/v1/alerts/{id}, POST /api/v1/alerts/mark-all-read
  - GET /api/v1/analytics/tokens, GET /api/v1/analytics/costs, GET/POST /api/v1/analytics/pricing
  - POST /api/v1/budget/config, GET /api/v1/budget/history (persistent across DB restart!)
  - GET /api/v1/comparison (honest empty state + real optimization run aggregation)
  - SQLite restart persistence across all new tables
"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.engines.budget_guardian import BudgetConfig, TokenBudgetGuardian
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import _default_budget_guardian, reset_circuit_breaker, tracker
from app.gateway.persistence import LedgerDB
from app.gateway.tracker import RequestStatus, UsageRecord
from app.main import app


@pytest.fixture()
def isolated_env():
    """Fresh SQLite ledger file + reset runtime monitor + reset budget guardian."""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    orig_ledger = tracker.store._ledger
    orig_cfg = _default_budget_guardian.config
    ledger = LedgerDB(db_path)
    tracker.store._ledger = ledger
    runtime_monitor.reset_in_memory()
    runtime_monitor.attach_ledger(ledger, budget_guardian=_default_budget_guardian)
    _default_budget_guardian.reset()
    _default_budget_guardian.configure(BudgetConfig())
    reset_circuit_breaker()
    try:
        with TestClient(app) as client:
            # Re-bind inside TestClient lifespan to our temp DB
            runtime_monitor.attach_ledger(ledger, budget_guardian=_default_budget_guardian)
            tracker.store._ledger = ledger
            yield client, ledger, db_path
    finally:
        runtime_monitor.detach_ledger()
        runtime_monitor.reset_in_memory()
        tracker.store._ledger = orig_ledger
        _default_budget_guardian.reset()
        _default_budget_guardian.configure(orig_cfg)
        reset_circuit_breaker()
        ledger.close()
        if os.path.exists(db_path):
            os.remove(db_path)


def test_models_discovery_exposes_no_secrets(isolated_env) -> None:
    client, _, _ = isolated_env
    res = client.get("/api/v1/models")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    assert body["available_count"] >= 1
    raw = str(body).lower()
    assert "api_key" not in raw
    assert "secret" not in raw
    assert "password" not in raw
    m = next(x for x in body["models"] if x["id"] == "mock-v1")
    assert m["provider"] == "mock-provider"
    assert m["available"] is True
    assert m["is_mock"] is True


def test_loop_detection_config_detect_and_status(isolated_env) -> None:
    client, ledger, _ = isolated_env
    cfg_res = client.post(
        "/api/v1/loops/config",
        json={"threshold": 3, "window_seconds": 300, "failure_threshold": 3},
    )
    assert cfg_res.status_code == 200

    # 1st call: not flagged
    assert client.post(
        "/api/v1/loops/analyze",
        json={"agent_id": "agent-x", "task_id": "t-1", "action_id": "tool:fetch", "outcome": "success"},
    ).json()["flagged"] is False

    # 2nd call: suspected pattern
    r2 = client.post(
        "/api/v1/loops/analyze",
        json={"agent_id": "agent-x", "task_id": "t-1", "action_id": "tool:fetch", "outcome": "success"},
    ).json()
    assert r2["flagged"] is True
    assert r2["event"]["severity"] == "suspected"

    # 3rd call: confirmed loop + alert emitted
    r3 = client.post(
        "/api/v1/loops/analyze",
        json={"agent_id": "agent-x", "task_id": "t-1", "action_id": "tool:fetch", "outcome": "success"},
    ).json()
    assert r3["flagged"] is True
    assert r3["event"]["severity"] == "confirmed"
    ev_id = r3["event"]["event_id"]

    listing = client.get("/api/v1/loops").json()
    assert listing["totals"]["confirmed_loops"] >= 1
    assert listing["totals"]["suspected_patterns"] >= 1
    assert len(listing["events"]) >= 2

    # Update loop event status & verify persisted in SQLite
    upd = client.post(f"/api/v1/loops/{ev_id}/status", json={"status": "resolved"})
    assert upd.status_code == 200
    assert any(e["event_id"] == ev_id and e["status"] == "resolved" for e in ledger.list_loop_events())


def test_runtime_protection_actually_enforces_rate_and_token_limits(isolated_env) -> None:
    client, ledger, _ = isolated_env

    # Enforce tight rate limit of 2 req/min
    cfg_res = client.post(
        "/api/v1/protection/config",
        json={
            "enabled": True,
            "max_requests_per_minute": 2,
            "max_tokens_per_request": 200,
            "abnormal_spike_multiplier": 5.0,
        },
    )
    assert cfg_res.status_code == 200

    # Token cap blocks oversized request
    big = client.post(
        "/api/v1/chat",
        json={"model": "mock-v1", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 500},
    )
    assert big.status_code == 503
    assert "token" in big.json()["detail"].lower()

    # Two small requests succeed
    for i in range(2):
        ok = client.post(
            "/api/v1/chat",
            json={"model": "mock-v1", "messages": [{"role": "user", "content": f"msg {i}"}], "max_tokens": 16},
        )
        assert ok.status_code == 200

    # Third request within 60s MUST be blocked by rate limit
    blocked = client.post(
        "/api/v1/chat",
        json={"model": "mock-v1", "messages": [{"role": "user", "content": "msg 3"}], "max_tokens": 16},
    )
    assert blocked.status_code == 503
    assert "rate limit" in blocked.json()["detail"].lower()

    prot = client.get("/api/v1/protection").json()
    assert prot["verified"] is True
    assert prot["status"] == "active"
    assert prot["totals"]["blocked_events"] >= 2
    assert len(ledger.list_protection_events()) >= 2


def test_alerts_deduplication_and_read_persistence(isolated_env) -> None:
    client, _, _ = isolated_env
    a1 = runtime_monitor.emit_alert(
        dedup_key="budget:test:dedup",
        category="budget",
        severity="high",
        title="Budget High",
        description="First hit",
        source="test",
    )
    a2 = runtime_monitor.emit_alert(
        dedup_key="budget:test:dedup",
        category="budget",
        severity="high",
        title="Budget High",
        description="Second hit",
        source="test",
    )
    assert a1["alert_id"] == a2["alert_id"]
    assert a2["occurrence_count"] == 2

    res = client.get("/api/v1/alerts?severity=high").json()
    assert res["totals"]["total"] == 1
    assert res["alerts"][0]["occurrence_count"] == 2

    ack = client.post(f"/api/v1/alerts/{a1['alert_id']}", json={"acknowledged": True})
    assert ack.status_code == 200
    assert client.post("/api/v1/alerts/mark-all-read").json()["updated_count"] == 1

    after = client.get("/api/v1/alerts").json()
    assert after["totals"]["unread"] == 0
    assert after["alerts"][0]["acknowledged"] is True


def test_token_and_cost_analytics_with_configurable_pricing(isolated_env) -> None:
    client, ledger, _ = isolated_env
    ledger.save(
        UsageRecord(
            request_id=str(uuid.uuid4()),
            model="mock-v1",
            provider="mock-provider",
            started_at=datetime.now(tz=timezone.utc),
            duration_ms=12.0,
            prompt_tokens=1000,
            completion_tokens=2000,
            total_tokens=3000,
            tokens_are_estimated=True,
            status=RequestStatus.SUCCESS,
            error_detail=None,
        )
    )

    # Default pricing is $0 simulated
    sim = client.get("/api/v1/analytics/costs").json()
    assert sim["cost_basis"] == "simulated"
    assert Decimal(sim["totals"]["total_cost_usd"]) == Decimal("0")

    # Configure non-zero estimated pricing
    p_res = client.post(
        "/api/v1/analytics/pricing",
        json={
            "model": "mock-v1",
            "provider": "mock-provider",
            "input_per_million_usd": "1.00",
            "output_per_million_usd": "2.00",
            "label": "Test configured estimate",
        },
    )
    assert p_res.status_code == 200

    est = client.get("/api/v1/analytics/costs").json()
    assert est["cost_basis"] == "estimated"
    assert est["is_estimated"] is True
    # 1000 * 1/1M = 0.001, 2000 * 2/1M = 0.004, total = 0.005
    assert Decimal(est["totals"]["input_cost_usd"]) == Decimal("0.001")
    assert Decimal(est["totals"]["output_cost_usd"]) == Decimal("0.004")
    assert Decimal(est["totals"]["total_cost_usd"]) == Decimal("0.005")

    tok = client.get("/api/v1/analytics/tokens").json()
    assert tok["totals"]["total_tokens"] == 3000
    assert len(tok["daily"]) == 1
    assert len(tok["monthly"]) == 1


def test_budget_config_persists_across_restart_and_history_logged(isolated_env) -> None:
    client, _, db_path = isolated_env
    res = client.post(
        "/api/v1/budget/config",
        json={
            "request_token_limit": 2048,
            "task_token_limit": 50000,
            "agent_token_limit": 100000,
            "global_token_limit": 200000,
        },
    )
    assert res.status_code == 200

    hist = client.get("/api/v1/budget/history").json()
    assert hist["total"] >= 1
    assert hist["events"][0]["event_type"] == "config_updated"

    # Simulate process restart on same SQLite file
    fresh_guardian = TokenBudgetGuardian(BudgetConfig())
    with LedgerDB(db_path) as reopened:
        runtime_monitor.reset_in_memory()
        runtime_monitor.attach_ledger(reopened, budget_guardian=fresh_guardian)
        assert fresh_guardian.config.global_token_limit == 200000
        assert fresh_guardian.config.request_token_limit == 2048


def test_comparison_honest_empty_then_real_aggregation(isolated_env) -> None:
    client, _, _ = isolated_env
    empty = client.get("/api/v1/comparison").json()
    assert empty["has_real_data"] is False
    assert empty["runs"] == []

    runtime_monitor.record_optimization_run(
        request_id="req-opt-1",
        model="mock-v1",
        provider="mock-provider",
        original_tokens=1000,
        optimized_tokens=700,
        tokens_saved=300,
        original_latency_ms=120.0,
        optimized_latency_ms=90.0,
        estimated_cost_saved_usd="0.0003",
        status="optimized",
        rationale=["Removed duplicate turn"],
    )
    real = client.get("/api/v1/comparison").json()
    assert real["has_real_data"] is True
    assert real["summary"]["tokens_saved"] == 300
    assert real["summary"]["token_savings_pct"] == 30.0
    assert Decimal(real["summary"]["estimated_cost_saved_usd"]) == Decimal("0.0003")


def test_invalid_pricing_and_budget_inputs_rejected(isolated_env) -> None:
    client, _, _ = isolated_env
    assert client.post(
        "/api/v1/analytics/pricing",
        json={
            "model": "mock-v1",
            "provider": "mock-provider",
            "input_per_million_usd": "-1.0",
            "output_per_million_usd": "2.0",
        },
    ).status_code == 400
    assert client.post(
        "/api/v1/budget/config",
        json={
            "request_token_limit": 500000,
            "task_token_limit": 1000,
            "agent_token_limit": 1000,
            "global_token_limit": 1000,
        },
    ).status_code == 400
