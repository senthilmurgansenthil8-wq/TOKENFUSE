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
