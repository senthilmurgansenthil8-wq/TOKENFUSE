"""
Shared pytest fixtures for the TOKENFUSE backend test suite.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def client() -> TestClient:
    """
    A TestClient that spans the full session.

    Using scope='session' means the app starts up only once,
    keeping the test suite fast.
    """
    with TestClient(app) as c:
        yield c
