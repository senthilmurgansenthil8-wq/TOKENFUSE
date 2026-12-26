"""
Tests for POST /api/v1/chat.

Coverage
--------
* Happy path: valid request returns 200 with correct shape.
* Token usage: all three counts present, non-negative, and consistent.
* Determinism: same input always returns the same response text.
* Request ID: present, non-empty, and unique across calls.
* Provider field: present and non-empty.
* Model field: present and non-empty.
* Validation errors: missing messages, wrong role ordering, bad max_tokens.
* Safety: message content is NOT echoed in top-level response fields.
"""

from __future__ import annotations

import pytest

ENDPOINT = "/api/v1/chat"

MINIMAL_PAYLOAD = {
    "model": "mock-v1",
    "messages": [{"role": "user", "content": "Hello, what is TOKENFUSE?"}],
}


# ---------------------------------------------------------------------------
# Happy-path shape tests
# ---------------------------------------------------------------------------


def test_chat_returns_200(client):
    response = client.post(ENDPOINT, json=MINIMAL_PAYLOAD)
    assert response.status_code == 200


def test_chat_response_has_required_fields(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    for field in ("request_id", "model", "message", "estimated_usage", "provider"):
        assert field in body, f"Missing field: {field}"


def test_chat_message_is_assistant(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert body["message"]["role"] == "assistant"


def test_chat_message_content_is_non_empty(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert isinstance(body["message"]["content"], str)
    assert len(body["message"]["content"]) > 0


# ---------------------------------------------------------------------------
# Token usage tests
# ---------------------------------------------------------------------------


def test_chat_estimated_usage_fields_present(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    usage = body["estimated_usage"]
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        assert field in usage, f"Missing usage field: {field}"


def test_chat_token_counts_are_non_negative(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    usage = body["estimated_usage"]
    assert usage["prompt_tokens"] >= 0
    assert usage["completion_tokens"] >= 0
    assert usage["total_tokens"] >= 0


def test_chat_total_tokens_equals_sum(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    usage = body["estimated_usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


def test_chat_prompt_tokens_reflect_input_length(client):
    """A longer prompt should produce more prompt tokens."""
    short_payload = {
        "model": "mock-v1",
        "messages": [{"role": "user", "content": "Hi"}],
    }
    long_payload = {
        "model": "mock-v1",
        "messages": [
            {
                "role": "user",
                "content": (
                    "Please explain in great detail how the TOKENFUSE gateway "
                    "selects the optimal AI model for a given prompt, including "
                    "the cost estimation algorithm and fallback strategy."
                ),
            }
        ],
    }
    short_tokens = client.post(ENDPOINT, json=short_payload).json()["estimated_usage"]["prompt_tokens"]
    long_tokens = client.post(ENDPOINT, json=long_payload).json()["estimated_usage"]["prompt_tokens"]
    assert long_tokens > short_tokens


# ---------------------------------------------------------------------------
# Determinism test
# ---------------------------------------------------------------------------


def test_chat_is_deterministic(client):
    """The mock provider must return identical content for identical input."""
    body1 = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    body2 = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert body1["message"]["content"] == body2["message"]["content"]


# ---------------------------------------------------------------------------
# Request ID tests
# ---------------------------------------------------------------------------


def test_chat_request_id_is_present_and_non_empty(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert isinstance(body["request_id"], str)
    assert len(body["request_id"]) > 0


def test_chat_request_ids_are_unique(client):
    id1 = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()["request_id"]
    id2 = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()["request_id"]
    assert id1 != id2


# ---------------------------------------------------------------------------
# Provider / model metadata
# ---------------------------------------------------------------------------


def test_chat_provider_field_is_non_empty(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert isinstance(body["provider"], str)
    assert len(body["provider"]) > 0


def test_chat_model_field_is_non_empty(client):
    body = client.post(ENDPOINT, json=MINIMAL_PAYLOAD).json()
    assert isinstance(body["model"], str)
    assert len(body["model"]) > 0


# ---------------------------------------------------------------------------
# Multi-turn conversation
# ---------------------------------------------------------------------------


def test_chat_multi_turn_conversation(client):
    payload = {
        "model": "mock-v1",
        "messages": [
            {"role": "user", "content": "What is TOKENFUSE?"},
            {"role": "assistant", "content": "It is an AI gateway."},
            {"role": "user", "content": "How does it save money?"},
        ],
    }
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["message"]["role"] == "assistant"


# ---------------------------------------------------------------------------
# Validation error tests
# ---------------------------------------------------------------------------


def test_chat_rejects_empty_messages(client):
    payload = {"model": "mock-v1", "messages": []}
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_last_message_not_user(client):
    payload = {
        "model": "mock-v1",
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"},
        ],
    }
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_invalid_max_tokens(client):
    payload = {**MINIMAL_PAYLOAD, "max_tokens": 0}
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_max_tokens_too_large(client):
    payload = {**MINIMAL_PAYLOAD, "max_tokens": 99999}
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_unknown_role(client):
    payload = {
        "model": "mock-v1",
        "messages": [{"role": "banana", "content": "Hello"}],
    }
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_extra_fields_in_message(client):
    payload = {
        "model": "mock-v1",
        "messages": [{"role": "user", "content": "Hello", "injected": "field"}],
    }
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


def test_chat_rejects_extra_fields_in_request(client):
    payload = {**MINIMAL_PAYLOAD, "not_a_field": "oops"}
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Safety: content is not reflected in metadata fields
# ---------------------------------------------------------------------------


def test_chat_content_not_in_request_id(client):
    """Message content must not appear in structural fields."""
    secret = "supersecretstring12345"
    payload = {
        "model": "mock-v1",
        "messages": [{"role": "user", "content": secret}],
    }
    body = client.post(ENDPOINT, json=payload).json()
    assert secret not in body["request_id"]
    assert secret not in body["model"]
    assert secret not in body["provider"]
