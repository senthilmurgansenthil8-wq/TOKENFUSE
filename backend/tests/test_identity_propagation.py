"""
Tests for TOKENFUSE Milestone 11 Phase 3 — Agent/Task Identity Propagation.

Proves that agent_id / task_id stored on AgentExecutionContext flow into
GatewayRequest and onward into Token Budget Guardian scopes, while every
pre-existing caller without identity remains fully compatible.

Coverage
--------
 1.  GatewayRequest identity fields — defaults, keyword construction,
     positional construction, immutability retained.
 2.  Adapter propagation — context ids carried into GatewayRequest
     (stub dispatch) and into guardian scopes (real gateway round-trip
     with an isolated guardian injected via dispatch kwargs).
 3.  Agent budget isolation across distinct agents.
 4.  Task budget isolation across distinct tasks.
 5.  Global budget aggregation across agents and tasks.
 6.  Request-level enforcement preserved with identity present.
 7.  Backward compatibility — requests without ids fall back to the
     "default" scope; blank/whitespace ids normalise to "default".
 8.  Failure paths release scoped reservations (budget block, TRIP
     intervention block, provider crash) without consuming tokens.
"""

from __future__ import annotations

from typing import List

import pytest

from app.engines.agent_session import AgentExecutionAdapter
from app.engines.budget_guardian import (
    BudgetConfig,
    BudgetExceededError,
    TokenBudgetGuardian,
    WarningLevel,
)
from app.engines.decision import DecisionInput
from app.engines.circuit_breaker import CircuitBreaker
from app.gateway import (
    BudgetError,
    InterventionBlockedError,
    ProviderError,
    dispatch as real_dispatch,
)
from app.gateway.types import GatewayRequest
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _messages(content: str = "identity propagation test") -> List[Message]:
    return [Message(role=Role.user, content=content)]


def _req(
    request_id: str,
    *,
    agent_id: str | None = None,
    task_id: str | None = None,
    max_tokens: int = 16,
    model: str = "mock-v1",
) -> GatewayRequest:
    kwargs: dict = {}
    if agent_id is not None:
        kwargs["agent_id"] = agent_id
    if task_id is not None:
        kwargs["task_id"] = task_id
    return GatewayRequest(
        request_id=request_id,
        model=model,
        messages=_messages(),
        max_tokens=max_tokens,
        **kwargs,
    )


def _small_guardian() -> TokenBudgetGuardian:
    """Uniform 1000-token budgets per scope for isolation proofs."""
    return TokenBudgetGuardian(BudgetConfig(
        request_token_limit=1000,
        task_token_limit=1000,
        agent_token_limit=1000,
        global_token_limit=1000,
    ))


def _iso_guardian() -> TokenBudgetGuardian:
    """
    Same per-agent / per-task limits, but a generous global ceiling so
    isolation proofs exercise the AGENT or TASK scope specifically
    instead of tripping the shared global cap first.
    """
    return TokenBudgetGuardian(BudgetConfig(
        request_token_limit=1000,
        task_token_limit=1000,
        agent_token_limit=1000,
        global_token_limit=10_000,
    ))


def _fresh_cb() -> CircuitBreaker:
    cb = CircuitBreaker(failure_threshold=5, recovery_timeout_seconds=30.0)
    cb.reset()
    return cb


def _dispatch_with(g: TokenBudgetGuardian):
    """Real gateway dispatch bound to an isolated guardian."""
    cb = _fresh_cb()
    return lambda req: real_dispatch(req, circuit_breaker=cb, budget_guardian=g)


# ---------------------------------------------------------------------------
# 1. GatewayRequest identity fields
# ---------------------------------------------------------------------------

class TestGatewayRequestIdentity:
    def test_identity_defaults_are_default_scope(self) -> None:
        req = _req("gr-1")
        assert req.agent_id == "default"
        assert req.task_id == "default"

    def test_keyword_identity_stored(self) -> None:
        req = _req("gr-2", agent_id="agent-x", task_id="task-y")
        assert req.agent_id == "agent-x"
        assert req.task_id == "task-y"

    def test_positional_construction_still_works(self) -> None:
        # Existing callers construct GatewayRequest positionally — the new
        # fields must not disturb argument order or arity.
        req = GatewayRequest("gr-3", "mock-v1", _messages(), 16)
        assert req.request_id == "gr-3"
        assert req.model == "mock-v1"
        assert req.max_tokens == 16
        assert req.agent_id == "default"
        assert req.task_id == "default"

    def test_request_remains_frozen(self) -> None:
        req = _req("gr-4", agent_id="a", task_id="t")
        with pytest.raises((AttributeError, TypeError)):
            req.agent_id = "other"  # type: ignore[misc]

    def test_identity_alone_or_paired(self) -> None:
        only_agent = _req("gr-5", agent_id="agent-only")
        assert only_agent.task_id == "default"
        only_task = _req("gr-6", task_id="task-only")
        assert only_task.agent_id == "default"


# ---------------------------------------------------------------------------
# 2. Adapter propagation
# ---------------------------------------------------------------------------

class TestAdapterPropagation:
    def test_execute_carries_context_identity_into_request(self) -> None:
        calls: List[GatewayRequest] = []
        adapter = AgentExecutionAdapter(dispatch_fn=lambda req: calls.append(req))
        ctx = adapter.create_context(agent_id="agent-77", task_id="task-88")
        adapter.execute(ctx, messages=_messages(), request_id="ap-1")
        assert calls[0].agent_id == "agent-77"
        assert calls[0].task_id == "task-88"

    def test_execute_real_dispatch_attributes_usage_to_scopes(self) -> None:
        g = _iso_guardian()
        adapter = AgentExecutionAdapter(dispatch_fn=_dispatch_with(g))
        ctx = adapter.create_context(agent_id="agent-usage", task_id="task-usage")
        response = adapter.execute(ctx, messages=_messages("measure me"),
                                   max_tokens=8)
        snap = g.snapshot()
        # ACTUAL usage lands on the context's own agent/task scopes.
        assert g.task_snapshot("task-usage").consumed_tokens == response.usage.total_tokens
        assert g.agent_snapshot("agent-usage").consumed_tokens == response.usage.total_tokens
        assert snap.consumed_tokens == response.usage.total_tokens
        assert snap.reserved_tokens == 0

    def test_different_contexts_hit_different_guardian_scopes(self) -> None:
        g = _iso_guardian()
        fn = _dispatch_with(g)
        adapter = AgentExecutionAdapter(dispatch_fn=fn)
        ctx_a = adapter.create_context(agent_id="agent-a", task_id="task-a")
        ctx_b = adapter.create_context(agent_id="agent-b", task_id="task-b")
        ra = adapter.execute(ctx_a, messages=_messages(), max_tokens=8,
                            request_id="mix-1")
        rb = adapter.execute(ctx_b, messages=_messages(), max_tokens=8,
                            request_id="mix-2")
        assert g.agent_snapshot("agent-a").consumed_tokens == ra.usage.total_tokens
        assert g.agent_snapshot("agent-b").consumed_tokens == rb.usage.total_tokens
        assert g.task_snapshot("task-a").consumed_tokens == ra.usage.total_tokens
        assert g.task_snapshot("task-b").consumed_tokens == rb.usage.total_tokens


# ---------------------------------------------------------------------------
# 3. Agent budget isolation
# ---------------------------------------------------------------------------

class TestAgentBudgetIsolation:
    def test_agent_a_block_does_not_bind_agent_b(self) -> None:
        g = _iso_guardian()
        # Exhaust agent-a's per-agent budget directly through dispatch.
        assert real_dispatch(
            _req("ag-warm", agent_id="agent-a", task_id="task-a1", max_tokens=8),
            circuit_breaker=_fresh_cb(), budget_guardian=g,
        ).provider_name == "mock-provider"
        g.commit_usage(request_id="ag-fill", prompt_tokens=1000,
                       completion_tokens=0, task_id="task-a2",
                       agent_id="agent-a")
        # agent-a is now exhausted at the agent scope.
        with pytest.raises(BudgetError):
            real_dispatch(
                _req("ag-blocked", agent_id="agent-a", task_id="task-a3",
                     max_tokens=8),
                circuit_breaker=_fresh_cb(), budget_guardian=g,
            )
        assert g.agent_snapshot("agent-a").blocked_request_count == 1
        # agent-b under a DIFFERENT task still executes fine.
        assert real_dispatch(
            _req("ag-ok", agent_id="agent-b", task_id="task-b1", max_tokens=8),
            circuit_breaker=_fresh_cb(), budget_guardian=g,
        ).provider_name == "mock-provider"
        assert g.agent_snapshot("agent-b").blocked_request_count == 0

    def test_agent_snapshots_track_only_their_own_scope(self) -> None:
        g = _iso_guardian()
        real_dispatch(_req("as-1", agent_id="agent-a", task_id="task-x",
                           max_tokens=8),
                     circuit_breaker=_fresh_cb(), budget_guardian=g)
        real_dispatch(_req("as-2", agent_id="agent-b", task_id="task-x",
                           max_tokens=8),
                     circuit_breaker=_fresh_cb(), budget_guardian=g)
        a = g.agent_snapshot("agent-a").consumed_tokens
        b = g.agent_snapshot("agent-b").consumed_tokens
        assert a > 0 and b > 0
        assert g.snapshot().consumed_tokens == a + b


# ---------------------------------------------------------------------------
# 4. Task budget isolation
# ---------------------------------------------------------------------------

class TestTaskBudgetIsolation:
    def test_task_a_block_does_not_bind_task_b(self) -> None:
        g = _iso_guardian()
        real_dispatch(_req("tk-warm", agent_id="agent-a", task_id="task-a",
                           max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        g.commit_usage(request_id="tk-fill", prompt_tokens=1000,
                       completion_tokens=0, task_id="task-a",
                       agent_id="agent-b")
        with pytest.raises(BudgetError):
            real_dispatch(
                _req("tk-blocked", agent_id="agent-c", task_id="task-a",
                     max_tokens=8),
                circuit_breaker=_fresh_cb(), budget_guardian=g,
            )
        assert g.task_snapshot("task-a").blocked_request_count == 1
        assert real_dispatch(
            _req("tk-ok", agent_id="agent-c", task_id="task-b", max_tokens=8),
            circuit_breaker=_fresh_cb(), budget_guardian=g,
        ).provider_name == "mock-provider"
        assert g.task_snapshot("task-b").blocked_request_count == 0

    def test_task_snapshots_track_only_their_own_scope(self) -> None:
        g = _iso_guardian()
        real_dispatch(_req("ts-1", agent_id="agent-a", task_id="task-1",
                           max_tokens=8),
                     circuit_breaker=_fresh_cb(), budget_guardian=g)
        real_dispatch(_req("ts-2", agent_id="agent-a", task_id="task-2",
                           max_tokens=8),
                     circuit_breaker=_fresh_cb(), budget_guardian=g)
        t1 = g.task_snapshot("task-1").consumed_tokens
        t2 = g.task_snapshot("task-2").consumed_tokens
        assert t1 > 0 and t2 > 0
        assert g.snapshot().consumed_tokens == t1 + t2


# ---------------------------------------------------------------------------
# 5. Global budget aggregates across agents and tasks
# ---------------------------------------------------------------------------

class TestGlobalAggregation:
    def test_global_cap_binds_all_scopes(self) -> None:
        g = _small_guardian()
        # Fill the shared global budget from two distinct agent/task scopes.
        real_dispatch(_req("gg-1", agent_id="agent-a", task_id="task-1",
                           max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        real_dispatch(_req("gg-2", agent_id="agent-b", task_id="task-2",
                           max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        g.commit_usage(request_id="gg-fill", prompt_tokens=1000,
                       completion_tokens=0, task_id="task-3",
                       agent_id="agent-c")
        snap = g.snapshot()
        # Global consumption aggregates BOTH warm-up dispatches and the
        # cross-scope filler — every scope feeds the single global total.
        assert snap.consumed_tokens >= 1000
        assert sum(t.consumed_tokens for t in g.overview().tasks.values()) == snap.consumed_tokens
        assert snap.remaining_tokens == 0
        assert snap.warning_level == WarningLevel.EXHAUSTED
        # A brand-new agent+task pair is still blocked by the GLOBAL cap.
        with pytest.raises(BudgetError):
            real_dispatch(
                _req("gg-blocked", agent_id="agent-z", task_id="task-z",
                     max_tokens=8),
                circuit_breaker=_fresh_cb(), budget_guardian=g,
            )
        assert g.snapshot().blocked_request_count == 1

    def test_global_snapshot_sums_every_scope(self) -> None:
        g = _small_guardian()
        real_dispatch(_req("gs-1", agent_id="agent-a", task_id="task-1",
                           max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        real_dispatch(_req("gs-2", agent_id="agent-b", task_id="task-2",
                           max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        agent_total = (g.agent_snapshot("agent-a").consumed_tokens
                       + g.agent_snapshot("agent-b").consumed_tokens)
        assert agent_total == g.snapshot().consumed_tokens


# ---------------------------------------------------------------------------
# 6. Request-level enforcement preserved
# ---------------------------------------------------------------------------

class TestRequestLevelEnforcement:
    def test_request_limit_still_blocks_with_identity(self) -> None:
        tiny = TokenBudgetGuardian(BudgetConfig(
            request_token_limit=3, task_token_limit=10,
            agent_token_limit=10, global_token_limit=10,
        ))
        with pytest.raises(BudgetError):
            real_dispatch(
                _req("rl-1", agent_id="agent-a", task_id="task-a", max_tokens=8),
                circuit_breaker=_fresh_cb(), budget_guardian=tiny,
            )
        assert tiny.snapshot().blocked_request_count == 1
        assert tiny.task_snapshot("task-a").blocked_request_count == 1
        assert tiny.agent_snapshot("agent-a").blocked_request_count == 1


# ---------------------------------------------------------------------------
# 7. Backward compatibility — requests without ids
# ---------------------------------------------------------------------------

class TestBackwardCompatibility:
    def test_request_without_ids_uses_default_scopes(self) -> None:
        g = _small_guardian()
        real_dispatch(_req("bc-1", max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        assert g.task_snapshot("default").consumed_tokens > 0
        assert g.agent_snapshot("default").consumed_tokens > 0

    def test_blank_ids_normalise_to_default_scope(self) -> None:
        g = _small_guardian()
        real_dispatch(_req("bc-2", agent_id="   ", task_id="", max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        assert g.agent_snapshot("default").consumed_tokens > 0
        assert g.task_snapshot("default").consumed_tokens > 0
        # No whitespace-named scopes were created.
        assert "   " not in g.overview().agents
        assert "" not in g.overview().tasks

    def test_default_scope_isolation_from_named_scopes(self) -> None:
        g = _small_guardian()
        real_dispatch(_req("bc-3", max_tokens=8),
                      circuit_breaker=_fresh_cb(), budget_guardian=g)
        assert g.agent_snapshot("agent-a").consumed_tokens == 0
        assert g.task_snapshot("task-a").consumed_tokens == 0

    def test_scope_id_helper_contract(self) -> None:
        from app.gateway import _scope_id
        assert _scope_id(None) == "default"
        assert _scope_id("") == "default"
        assert _scope_id("   ") == "default"
        assert _scope_id(" agent-9 ") == "agent-9"
        assert _scope_id("task-9") == "task-9"

    def test_existing_minimal_callers_still_succeed(self) -> None:
        """The classic no-kwargs dispatch invocation keeps working."""
        response = real_dispatch(_req("bc-4"), circuit_breaker=_fresh_cb())
        assert response.provider_name == "mock-provider"

    def test_http_chat_route_still_200(self, client) -> None:
        resp = client.post("/api/v1/chat", json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "hello identity"}],
        })
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 8. Failure paths release scoped reservations
# ---------------------------------------------------------------------------

class TestFailurePathReservationRelease:
    def test_budget_block_releases_scoped_reservation(self) -> None:
        tiny = TokenBudgetGuardian(BudgetConfig(
            request_token_limit=3, task_token_limit=10,
            agent_token_limit=10, global_token_limit=10,
        ))
        with pytest.raises(BudgetError):
            real_dispatch(
                _req("fb-1", agent_id="agent-a", task_id="task-a", max_tokens=8),
                circuit_breaker=_fresh_cb(), budget_guardian=tiny,
            )
        assert tiny.snapshot().reserved_tokens == 0
        assert tiny.task_snapshot("task-a").reserved_tokens == 0
        assert tiny.agent_snapshot("agent-a").reserved_tokens == 0
        assert tiny.snapshot().consumed_tokens == 0

    def test_trip_block_releases_scoped_reservation(self) -> None:
        g = _small_guardian()
        with pytest.raises(InterventionBlockedError):
            real_dispatch(
                _req("ft-1", agent_id="agent-a", task_id="task-a", max_tokens=8),
                signals=DecisionInput(budget_remaining_pct=0.0),
                circuit_breaker=_fresh_cb(), budget_guardian=g,
            )
        assert g.snapshot().reserved_tokens == 0
        assert g.agent_snapshot("agent-a").reserved_tokens == 0
        assert g.snapshot().consumed_tokens == 0

    def test_provider_failure_releases_scoped_reservation(self) -> None:
        g = _small_guardian()
        from app.providers import mock as real_mock

        def _exploding_generate(messages, max_tokens):
            raise RuntimeError("simulated provider crash")

        original = real_mock.generate
        real_mock.generate = _exploding_generate
        try:
            with pytest.raises(ProviderError):
                real_dispatch(
                    _req("pf-1", agent_id="agent-a", task_id="task-a",
                         max_tokens=8),
                    circuit_breaker=_fresh_cb(), budget_guardian=g,
                )
        finally:
            real_mock.generate = original
        assert g.snapshot().reserved_tokens == 0
        assert g.task_snapshot("task-a").reserved_tokens == 0
        assert g.agent_snapshot("agent-a").reserved_tokens == 0
        assert g.snapshot().consumed_tokens == 0

    def test_guardian_scope_api_still_accepts_default_ids(self) -> None:
        """Direct guardian use with default ids is unchanged by Phase 3."""
        g = _small_guardian()
        g.reserve(request_id="dk-1", tokens=100, task_id="default",
                  agent_id="default")
        assert g.task_snapshot("default").reserved_tokens == 100
        g.release("dk-1")
        assert g.task_snapshot("default").reserved_tokens == 0

    def test_reserve_breach_scope_metadata_unchanged(self) -> None:
        """BudgetExceededError still reports scope/limit/needed attributes."""
        g = _small_guardian()
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="sm-1", tokens=5_000, task_id="task-a",
                      agent_id="agent-a")
        assert exc_info.value.scope == "request"
        assert exc_info.value.limit == g.config.request_token_limit
