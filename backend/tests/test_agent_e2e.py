"""
End-to-end integration tests for the agent HTTP API against the real
gateway/engines (Phase: full-stack integration verification).

Complements test_agent_api.py (contract/validation) by proving the
complete flow: HTTP -> agent -> gateway -> protection engines ->
usage/budget accounting -> structured response, plus the existing
endpoints continuing to work in the same session.  Mock provider only.
"""

from __future__ import annotations

from app.agent import AgentGatewayAdapter, AutonomousAgent
from app.engines.decision import DecisionInput

ENDPOINT = "/api/v1/agent/runs"


def _ids(prefix: str):
    return {"agent_id": f"{prefix}-a", "task_id": f"{prefix}-t"}


class TestEndToEndFlow:
    def test_multi_step_llm_task_completes_over_http(self, client) -> None:
        payload = {
            "task": "Explain routing\nExplain budgets\nExplain loops\nExplain costs",
            **_ids("e2e-multi"),
        }
        body = client.post(ENDPOINT, json=payload).json()
        assert body["status"] == "completed"
        assert body["progress"] == 1.0
        assert len(body["history"]) == 4
        assert len(body["outputs"]) == 4
        assert all(h["success"] for h in body["history"])

    def test_agent_usage_visible_in_budget_scopes(self, client) -> None:
        ids = _ids("e2e-budget-scopes")
        run = client.post(ENDPOINT, json={"task": "Explain routing", **ids})
        assert run.json()["status"] == "completed"

        budget = client.get("/api/v1/budget").json()
        agent_scopes = {s["scope"]: s for s in budget["agents"]}
        task_scopes = {s["scope"]: s for s in budget["tasks"]}
        assert ids["agent_id"] in agent_scopes
        assert ids["task_id"] in task_scopes
        # Real (mock-estimated) consumption was committed by the gateway.
        assert agent_scopes[ids["agent_id"]]["consumed_tokens"] > 0
        assert task_scopes[ids["task_id"]]["consumed_tokens"] > 0

    def test_agent_llm_calls_recorded_in_usage(self, client) -> None:
        before = client.get("/api/v1/usage/summary").json()["total_requests"]
        run = client.post(
            ENDPOINT, json={"task": "Explain routing", **_ids("e2e-usage")}
        )
        assert run.json()["status"] == "completed"
        after = client.get("/api/v1/usage/summary").json()["total_requests"]
        assert after - before >= 1

    def test_budget_restriction_blocks_oversized_llm_step(self, client) -> None:
        # max_tokens=4096 + prompt tokens exceeds the gateway's 4096
        # request-token limit: BudgetError on every attempt, bounded.
        payload = {
            "task": "Explain routing",
            "max_tokens": 4096,
            "max_retries": 1,
            **_ids("e2e-budget-cap"),
        }
        body = client.post(ENDPOINT, json=payload).json()
        # Integrated baseline (39d4935 gateway) maps a hard budget block to
        # an immediate TRIP/stopped run (gateway_blocked, no futile retry).
        assert body["status"] == "stopped"
        assert body["history"][0]["attempts"] == 1
        assert body["history"][0]["decision"] == "trip"
        assert "4096" in body["history"][0]["error"]

    def test_legitimate_retry_over_http(self, client) -> None:
        body = client.post(
            ENDPOINT, json={"task": "flaky: retryme", **_ids("e2e-flaky")}
        ).json()
        assert body["status"] == "completed"
        assert body["history"][0]["attempts"] == 2
        assert len(body["history"][0]["attempt_errors"]) == 1

    def test_existing_features_work_after_agent_run(self, client) -> None:
        run = client.post(
            ENDPOINT, json={"task": "echo: hello", **_ids("e2e-existing")}
        )
        assert run.json()["status"] == "completed"
        assert client.get("/health").status_code == 200
        chat = client.post(
            "/api/v1/chat",
            json={
                "model": "mock-v1",
                "messages": [{"role": "user", "content": "hello gateway"}],
            },
        )
        assert chat.status_code == 200
        assert chat.json()["provider"] == "mock-provider"
        assert client.get("/api/v1/budget").status_code == 200
        assert client.get("/api/v1/usage").status_code == 200


class TestOptimizationPathPreserved:
    def test_optimize_decision_completes_via_gateway(self) -> None:
        """Cost-spike OPTIMIZE signals: gateway optimizer runs internally;
        the task outcome is preserved (no fabricated savings asserted —
        OptimizationResult.tokens_saved is gateway-internal only)."""
        sleeps: list[float] = []
        agent = AutonomousAgent(
            gateway_adapter=AgentGatewayAdapter(), sleeper=sleeps.append
        )
        result = agent.run(
            "Explain routing",
            agent_id="e2e-opt-a",
            task_id="e2e-opt-t",
            signals=DecisionInput(cost_spike_factor=1.6),
        )
        assert result.status.value == "completed"
        assert result.history[0].decision is not None
        assert result.history[0].decision.value == "optimize"
        assert result.history[0].decision_source == "derived_from_signals"
        assert sleeps == []  # OPTIMIZE never throttles/sleeps
