"""
Tests for POST /api/v1/agent/runs (Phase 6).

Uses the session-scoped TestClient fixture from conftest.  Agent runs
share the router's gateway adapter contexts, so every test uses unique
agent_id/task_id pairs.  LLM execution is exercised through the real
gateway against the mock provider only (mock-v1) — no real-provider
functionality is claimed.
"""

from __future__ import annotations

from typing import List, Optional

import pytest

from app.agent.gateway_adapter import AgentGatewayAdapter
from app.engines.agent_session import AgentExecutionAdapter
from app.engines.decision import DecisionInput, decide
from app.engines.intervention import build_intervention
from app.engines.loop_detector import Outcome, RecommendedAction
from app.gateway import InterventionBlockedError
from app.gateway.types import GatewayRequest, GatewayResponse
from app.models import Message, Role, TokenUsage
import app.routers.agent as agent_router

ENDPOINT = "/api/v1/agent/runs"


def _ids(prefix: str):
    return {"agent_id": f"{prefix}-a", "task_id": f"{prefix}-t"}


def _blocked(signals: DecisionInput) -> InterventionBlockedError:
    intervention = build_intervention(decide(signals))
    return InterventionBlockedError(intervention.message, intervention=intervention)


class _ScriptedDispatch:
    """Stub gateway dispatch: recover/trip/ok per call (RECOVER test)."""

    def __init__(self, script: List[str], content: str = "scripted reply") -> None:
        self.script = list(script)
        self.content = content
        self.requests: List[GatewayRequest] = []

    def __call__(self, request, *, signals=None) -> GatewayResponse:
        self.requests.append(request)
        action = self.script.pop(0) if self.script else "ok"
        if action == "recover":
            from app.engines.loop_detector import LoopDetectionResult

            loop = LoopDetectionResult(
                detected=True, confidence=0.6, reason="scripted escalate",
                repetition_count=3,
                recommended_action=RecommendedAction.ESCALATE,
            )
            raise _blocked(DecisionInput(loop_result=loop))
        return GatewayResponse(
            message=Message(role=Role.assistant, content=self.content),
            usage=TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            provider_name="stub-provider",
            model_name="mock-v1",
        )


# ---------------------------------------------------------------------------
# Successful execution
# ---------------------------------------------------------------------------

class TestAgentRunSuccess:
    def test_tool_execution(self, client) -> None:
        payload = {
            "task": "echo: hello\nupper: abc",
            **_ids("api-tool"),
        }
        response = client.post(ENDPOINT, json=payload)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["progress"] == 1.0
        assert body["outputs"] == ["hello", "ABC"]
        assert body["agent_id"] == "api-tool-a"
        assert body["task_id"] == "api-tool-t"

    def test_llm_execution_through_gateway(self, client) -> None:
        payload = {"task": "Explain routing", **_ids("api-llm")}
        response = client.post(ENDPOINT, json=payload)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["outputs"] and len(body["outputs"][0]) > 0
        step = body["history"][0]
        assert step["tool_name"] is None
        assert step["success"] is True
        assert step["decision"] == "allow"
        # Successful-call decision is derived, never gateway-confirmed.
        assert step["decision_source"] == "derived_from_signals"

    def test_generated_ids_when_omitted(self, client) -> None:
        body = client.post(ENDPOINT, json={"task": "echo: hi"}).json()
        assert body["agent_id"] == "agent-1"
        assert body["task_id"].startswith("task-")

    def test_default_tool_applied(self, client) -> None:
        payload = {
            "task": "hello there",
            "default_tool": "upper",
            **_ids("api-dtool"),
        }
        body = client.post(ENDPOINT, json=payload).json()
        assert body["status"] == "completed"
        assert body["outputs"] == ["HELLO THERE"]

    def test_unknown_prefix_remains_llm_step(self, client) -> None:
        payload = {"task": "Research: token costs", **_ids("api-research")}
        body = client.post(ENDPOINT, json=payload).json()
        assert body["status"] == "completed"
        assert body["steps"][0]["tool_name"] is None
        assert body["steps"][0]["description"] == "Research: token costs"

    def test_max_steps_bound(self, client) -> None:
        payload = {
            "task": "echo: a\necho: b\necho: c\necho: d",
            "max_steps": 2,
            **_ids("api-maxsteps"),
        }
        body = client.post(ENDPOINT, json=payload).json()
        assert body["status"] == "stopped"
        assert "max_steps" in body["reason"]
        assert body["progress"] == 0.5
        assert len(body["history"]) == 2

    def test_unsupported_model_is_structured_failure(self, client) -> None:
        payload = {
            "task": "Explain routing",
            "model": "nope-v1",
            **_ids("api-badmodel"),
        }
        response = client.post(ENDPOINT, json=payload)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "failed"
        assert body["history"][0]["attempts"] == 3  # bounded retries
        assert "UnsupportedModelError" in body["history"][0]["error"]


# ---------------------------------------------------------------------------
# Structured response shape
# ---------------------------------------------------------------------------

class TestAgentRunResponseShape:
    def test_structured_history_and_plan(self, client) -> None:
        payload = {
            "task": "echo: hello\nExplain routing",
            **_ids("api-shape"),
        }
        body = client.post(ENDPOINT, json=payload).json()
        for field in (
            "agent_id", "task_id", "status", "progress", "outputs",
            "warnings", "reason", "history", "steps", "plan",
        ):
            assert field in body, f"Missing field: {field}"
        step = body["history"][0]
        assert set(step) == {
            "subtask_id", "description", "tool_name", "attempts", "success",
            "output", "error", "decision", "decision_source", "attempt_errors",
        }
        assert isinstance(step["attempts"], int)
        assert isinstance(step["success"], bool)
        assert isinstance(step["attempt_errors"], list)
        plan_step = body["steps"][0]
        assert set(plan_step) == {
            "id", "description", "tool_name", "status", "attempts",
            "result", "error",
        }
        assert plan_step["status"] == "completed"
        assert body["plan"]["progress"] == 1.0
        assert len(body["plan"]["subtasks"]) == 2
        assert body["plan"]["task"] == payload["task"]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class TestAgentRunValidation:
    @pytest.mark.parametrize(
        "payload",
        [
            {"task": "   "},                                   # blank task
            {},                                               # missing task
            {"task": "x", "max_steps": 0},                    # below bound
            {"task": "x", "max_steps": 101},                  # above bound
            {"task": "x", "max_retries": -1},                 # negative
            {"task": "x", "max_retries": 11},                 # above bound
            {"task": "x", "max_tokens": 0},                   # bad tokens
            {"task": "x", "max_tokens": 99999},               # bad tokens
            {"task": "x", "agent_id": "has space"},           # bad id
            {"task": "x", "task_id": ""},                     # empty id
            {"task": "x", "signals": {"loop": "abort"}},      # caller signals rejected
            {"task": "x", "loop_result": {}},                 # caller loop rejected
            {"task": "x", "not_a_field": 1},                  # extra field
        ],
    )
    def test_invalid_requests_rejected_422(self, client, payload) -> None:
        response = client.post(ENDPOINT, json=payload)
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# Backend intervention through HTTP
# ---------------------------------------------------------------------------

class TestAgentRunInterventions:
    def test_live_loop_trip_prevents_execution(self, client) -> None:
        # Pre-seed the shared adapter context (same ids the HTTP run
        # will use) with an ABORT-level consecutive-failure loop.
        ids = _ids("api-trip")
        gateway = agent_router._gateway_adapter
        ctx = gateway.create_context(**ids)
        for _ in range(6):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)

        response = client.post(
            ENDPOINT, json={"task": "echo: hi", **ids}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "stopped"
        assert body["outputs"] == []
        assert body["history"][0]["attempts"] == 0
        assert body["history"][0]["decision"] == "trip"
        assert body["steps"][0]["status"] == "failed"

    def test_recover_then_retry_succeeds(self, client, monkeypatch) -> None:
        stub = _ScriptedDispatch(["recover", "ok"], content="recovered")
        gateway = AgentGatewayAdapter(AgentExecutionAdapter(dispatch_fn=stub))
        monkeypatch.setattr(agent_router, "_gateway_adapter", gateway)
        payload = {"task": "Explain routing", **_ids("api-recover")}
        response = client.post(ENDPOINT, json=payload)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["outputs"] == ["recovered"]
        assert body["history"][0]["attempts"] == 2
        assert any("RECOVER" in w for w in body["warnings"])
        assert len(body["history"][0]["attempt_errors"]) == 1


# ---------------------------------------------------------------------------
# Existing endpoints preserved
# ---------------------------------------------------------------------------

class TestExistingEndpointsUnaffected:
    def test_health(self, client) -> None:
        assert client.get("/health").status_code == 200

    def test_chat_still_works(self, client) -> None:
        response = client.post(
            "/api/v1/chat",
            json={
                "model": "mock-v1",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        assert response.status_code == 200
        assert response.json()["provider"] == "mock-provider"

    def test_budget_endpoint_still_works(self, client) -> None:
        response = client.get("/api/v1/budget")
        assert response.status_code == 200
        body = response.json()
        assert "global_budget" in body
        assert "agents" in body

    def test_usage_endpoint_still_works(self, client) -> None:
        assert client.get("/api/v1/usage").status_code == 200
