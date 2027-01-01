"""
Tests for GET /health.
"""

from __future__ import annotations


def test_health_returns_200(client):
    response = client.get("/health")
    assert response.status_code == 200


def test_health_body_has_status_ok(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"


def test_health_reports_database_connectivity(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["database"] in ("connected", "not_required")


def test_production_health_is_unavailable_when_database_is_unreachable(client, monkeypatch):
    from app.config import settings
    from app.gateway import tracker

    class UnavailableLedger:
        @staticmethod
        def ping():
            return False

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(tracker.store, "_ledger", UnavailableLedger())
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["database"] == "unavailable"


def test_production_health_succeeds_when_database_is_reachable(client, monkeypatch):
    from app.config import settings
    from app.gateway import tracker

    class HealthyLedger:
        @staticmethod
        def ping():
            return True

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(tracker.store, "_ledger", HealthyLedger())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == "connected"


def test_health_body_has_version(client):
    body = client.get("/health").json()
    assert isinstance(body["version"], str)
    assert len(body["version"]) > 0


def test_health_body_has_environment(client):
    body = client.get("/health").json()
    assert isinstance(body["environment"], str)
    assert len(body["environment"]) > 0


def test_health_no_extra_sensitive_fields(client):
    """The health response must not leak configuration secrets."""
    body = client.get("/health").json()
    for forbidden in ("api_key", "secret", "password", "token"):
        for key in body:
            assert forbidden not in key.lower(), (
                f"Field '{key}' looks like it may contain a secret."
            )
