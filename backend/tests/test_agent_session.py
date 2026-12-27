"""
Tests for the TOKENFUSE Agent Execution Adapter (M11 Phase 2).

Coverage
--------
 1.  Adapter initialization (default dispatch, injected stub dispatch).
 2.  Task identity — context creation, registry reuse, validation,
     agent/task isolation of histories and detectors.
 3.  Gateway dispatch integration — real dispatch round-trip through the
     mock provider; request construction fidelity; failure propagation
     without retries; recorded FAILURE/SUCCESS actions.
 4.  Action recording — ActionEvent shape, history snapshots, task
     progress updates and clamping, loop detection wiring.
"""

from __future__ import annotations

from typing import List

import pytest

from app.engines.agent_session import (
    AgentExecutionAdapter,
    AgentExecutionContext,
)
from app.engines.loop_detector import (
    ActionEvent,
    LoopDetectionResult,
    Outcome,
    RecommendedAction,
)
from app.gateway import BudgetError, ProviderError, dispatch as real_dispatch
from app.gateway.types import GatewayRequest, GatewayResponse
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _messages(content: str = "hello agent") -> List[Message]:
    return [Message(role=Role.user, content=content)]


class _StubDispatch:
    """Callable standing in for gateway dispatch in isolated tests."""

    def __init__(self, responses=None, error: Exception | None = None) -> None:
        self.calls: List[GatewayRequest] = []
        self.responses = responses or []
        self.error = error

    def __call__(self, request: GatewayRequest) -> GatewayResponse:
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        if self.responses:
            return self.responses.pop(0)
        # Minimal valid GatewayResponse shaped like the mock provider's.
        return GatewayResponse(
            message=Message(role=Role.assistant, content="stub reply"),
            usage=_usage(3, 2),
            provider_name="stub-provider",
            model_name="stub-v1",
        )


def _usage(prompt: int, completion: int):
    from app.models import TokenUsage
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
    )


def _adapter_with_stub(**stub_kwargs) -> tuple[AgentExecutionAdapter, _StubDispatch]:
    stub = _StubDispatch(**stub_kwargs)
    return AgentExecutionAdapter(dispatch_fn=stub), stub


# ---------------------------------------------------------------------------
# 1. Adapter initialization
# ---------------------------------------------------------------------------

class TestAdapterInitialization:
    def test_default_adapter_constructs(self) -> None:
        adapter = AgentExecutionAdapter()
        assert isinstance(adapter, AgentExecutionAdapter)

    def test_default_dispatch_is_real_gateway_dispatch(self) -> None:
        adapter = AgentExecutionAdapter()
        assert adapter._dispatch_fn is real_dispatch

    def test_injected_stub_dispatch_is_used(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="a1", task_id="t1")
        adapter.execute(ctx, messages=_messages())
        assert len(stub.calls) == 1

    def test_llm_call_action_id_is_structural(self) -> None:
        assert AgentExecutionAdapter.LLM_CALL_ACTION_ID == "llm_call"

    def test_fresh_adapter_has_no_contexts(self) -> None:
        assert AgentExecutionAdapter().contexts() == []


# ---------------------------------------------------------------------------
# 2. Task identity — context creation, reuse, isolation, validation
# ---------------------------------------------------------------------------

class TestTaskIdentity:
    def test_create_context_returns_context_with_identity(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="agent-7", task_id="task-9")
        assert isinstance(ctx, AgentExecutionContext)
        assert ctx.agent_id == "agent-7"
        assert ctx.task_id == "task-9"
        assert ctx.identity == ("agent-7", "task-9")

    def test_same_pair_returns_same_context(self) -> None:
        adapter = AgentExecutionAdapter()
        first = adapter.create_context(agent_id="a", task_id="t")
        second = adapter.create_context(agent_id="a", task_id="t")
        assert first is second

    def test_registry_lists_all_identity_pairs(self) -> None:
        adapter = AgentExecutionAdapter()
        adapter.create_context(agent_id="a2", task_id="t1")
        adapter.create_context(agent_id="a1", task_id="t2")
        assert adapter.contexts() == [("a1", "t2"), ("a2", "t1")]

    def test_get_context_returns_none_for_unknown_pair(self) -> None:
        adapter = AgentExecutionAdapter()
        assert adapter.get_context(agent_id="ghost", task_id="none") is None

    def test_get_context_returns_created_context(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="a", task_id="t")
        assert adapter.get_context(agent_id="a", task_id="t") is ctx

    def test_empty_agent_id_rejected(self) -> None:
        with pytest.raises(ValueError, match="agent_id"):
            AgentExecutionAdapter().create_context(agent_id="", task_id="t")

    def test_empty_task_id_rejected(self) -> None:
        with pytest.raises(ValueError, match="task_id"):
            AgentExecutionAdapter().create_context(agent_id="a", task_id="")

    def test_non_string_agent_id_rejected(self) -> None:
        with pytest.raises(ValueError, match="agent_id"):
            AgentExecutionAdapter().create_context(agent_id=123, task_id="t")  # type: ignore[arg-type]

    def test_agent_histories_are_isolated(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx_a = adapter.create_context(agent_id="a1", task_id="t")
        ctx_b = adapter.create_context(agent_id="a2", task_id="t")
        ctx_a.record_action("tool_x", Outcome.SUCCESS)
        ctx_b.record_action("tool_y", Outcome.SUCCESS)
        assert [e.action_id for e in ctx_a.action_history] == ["tool_x"]
        assert [e.action_id for e in ctx_b.action_history] == ["tool_y"]

    def test_task_histories_are_isolated(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx_1 = adapter.create_context(agent_id="a", task_id="task-1")
        ctx_2 = adapter.create_context(agent_id="a", task_id="task-2")
        ctx_1.record_action("step_a", Outcome.FAILURE)
        ctx_1.record_action("step_a", Outcome.FAILURE)
        ctx_1.record_action("step_a", Outcome.FAILURE)
        # Loop is detectable in task-1 only.
        assert ctx_1.detect_loop().detected is True
        assert ctx_2.detect_loop().detected is False


# ---------------------------------------------------------------------------
# 3a. Gateway dispatch integration — real dispatch round-trip
# ---------------------------------------------------------------------------

class TestGatewayDispatchIntegration:
    def test_execute_uses_real_gateway_and_mock_provider(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="live-a", task_id="live-t")
        response = adapter.execute(ctx, messages=_messages("explain routing"),
                                   model="mock-v1", max_tokens=32)
        assert isinstance(response, GatewayResponse)
        assert response.provider_name == "mock-provider"
        assert response.model_name == "mock-v1"
        assert response.message.role == Role.assistant
        assert response.usage.total_tokens == (
            response.usage.prompt_tokens + response.usage.completion_tokens
        )

    def test_execute_records_success_action(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="rec-a", task_id="rec-t")
        adapter.execute(ctx, messages=_messages())
        history = ctx.action_history
        assert len(history) == 1
        assert history[0].action_id == AgentExecutionAdapter.LLM_CALL_ACTION_ID
        assert history[0].outcome == Outcome.SUCCESS

    def test_execute_failure_records_failure_action_and_reraises(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="fail-a", task_id="fail-t")
        with pytest.raises(BudgetError):
            adapter.execute(ctx, messages=_messages(), max_tokens=9_999)
        history = ctx.action_history
        assert len(history) == 1
        assert history[0].outcome == Outcome.FAILURE

    def test_execute_provider_error_reraises_verbatim(self) -> None:
        adapter, stub = _adapter_with_stub(error=ProviderError("provider down"))
        ctx = adapter.create_context(agent_id="pe-a", task_id="pe-t")
        with pytest.raises(ProviderError):
            adapter.execute(ctx, messages=_messages())
        assert ctx.action_history[0].outcome == Outcome.FAILURE

    def test_execute_does_not_retry_on_failure(self) -> None:
        """No automatic retries: exactly one dispatch call, error re-raised."""
        adapter, stub = _adapter_with_stub(error=RuntimeError("boom"))
        ctx = adapter.create_context(agent_id="nr-a", task_id="nr-t")
        with pytest.raises(RuntimeError):
            adapter.execute(ctx, messages=_messages())
        assert len(stub.calls) == 1

    def test_execute_consecutive_failures_feed_loop_detector(self) -> None:
        adapter, stub = _adapter_with_stub(error=RuntimeError("still down"))
        ctx = adapter.create_context(agent_id="loop-a", task_id="loop-t")
        for _ in range(4):
            with pytest.raises(RuntimeError):
                adapter.execute(ctx, messages=_messages())
        result = ctx.detect_loop()
        assert isinstance(result, LoopDetectionResult)
        assert result.detected is True
        assert result.recommended_action in (
            RecommendedAction.BACKOFF, RecommendedAction.ABORT,
        )


# ---------------------------------------------------------------------------
# 3b. Request construction fidelity (via stub dispatch)
# ---------------------------------------------------------------------------

class TestRequestConstruction:
    def test_request_fields_passed_through(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="fq-a", task_id="fq-t")
        msgs = _messages("preserve me")
        adapter.execute(ctx, messages=msgs, model="mock-v1", max_tokens=17,
                        request_id="fixed-id-42")
        req = stub.calls[0]
        assert isinstance(req, GatewayRequest)
        assert req.request_id == "fixed-id-42"
        assert req.model == "mock-v1"
        assert req.max_tokens == 17
        assert req.messages is msgs or list(req.messages) == msgs

    def test_request_id_generated_when_absent(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="id-a", task_id="id-t")
        adapter.execute(ctx, messages=_messages())
        rid = stub.calls[0].request_id
        assert isinstance(rid, str) and len(rid) > 0

    def test_request_ids_unique_across_executions(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="uid-a", task_id="uid-t")
        adapter.execute(ctx, messages=_messages())
        adapter.execute(ctx, messages=_messages())
        ids = [c.request_id for c in stub.calls]
        assert ids[0] != ids[1]

    def test_messages_not_mutated_by_execute(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="mut-a", task_id="mut-t")
        msgs = _messages("stable content")
        before = [m.content for m in msgs]
        adapter.execute(ctx, messages=msgs)
        assert [m.content for m in msgs] == before

    def test_default_model_and_max_tokens(self) -> None:
        adapter, stub = _adapter_with_stub()
        ctx = adapter.create_context(agent_id="def-a", task_id="def-t")
        adapter.execute(ctx, messages=_messages())
        assert stub.calls[0].model == "mock-v1"
        assert stub.calls[0].max_tokens == 256


# ---------------------------------------------------------------------------
# 4. Action recording, task progress, loop detection wiring
# ---------------------------------------------------------------------------

class TestActionRecording:
    def test_record_action_returns_action_event(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="ar", task_id="t")
        event = ctx.record_action("tool:search", Outcome.SUCCESS)
        assert isinstance(event, ActionEvent)
        assert event.action_id == "tool:search"
        assert event.outcome == Outcome.SUCCESS

    def test_record_action_appends_to_history_in_order(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="ord", task_id="t")
        ctx.record_action("one", Outcome.SUCCESS)
        ctx.record_action("two", Outcome.PARTIAL)
        ctx.record_action("three", Outcome.FAILURE)
        assert [e.action_id for e in ctx.action_history] == ["one", "two", "three"]
        assert [e.outcome for e in ctx.action_history] == [
            Outcome.SUCCESS, Outcome.PARTIAL, Outcome.FAILURE,
        ]

    def test_history_snapshot_is_a_copy(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="snap", task_id="t")
        ctx.record_action("x", Outcome.SUCCESS)
        snapshot = ctx.action_history
        snapshot.clear()
        assert len(ctx.action_history) == 1

    def test_record_action_updates_task_progress(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="pg", task_id="t")
        assert ctx.task_progress is None
        ctx.record_action("chunk_process", Outcome.SUCCESS, task_progress=0.25)
        assert ctx.task_progress == 0.25
        ctx.record_action("chunk_process", Outcome.SUCCESS, task_progress=0.5)
        assert ctx.task_progress == 0.5

    def test_record_action_without_progress_keeps_previous(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="keep", task_id="t")
        ctx.record_action("step", Outcome.SUCCESS, task_progress=0.4)
        ctx.record_action("other", Outcome.SUCCESS)
        assert ctx.task_progress == 0.4

    def test_set_task_progress_clamps(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="clamp", task_id="t")
        ctx.set_task_progress(1.7)
        assert ctx.task_progress == 1.0
        ctx.set_task_progress(-0.5)
        assert ctx.task_progress == 0.0
        ctx.set_task_progress(0.5)
        assert ctx.task_progress == 0.5

    def test_set_task_progress_none_clears(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="clr", task_id="t")
        ctx.set_task_progress(0.6)
        ctx.set_task_progress(None)
        assert ctx.task_progress is None

    def test_action_event_timestamps_populated(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="ts", task_id="t")
        ctx.record_action("a", Outcome.SUCCESS)
        ctx.record_action("b", Outcome.SUCCESS)
        ts = [e.timestamp for e in ctx.action_history]
        assert ts[0] is not None and ts[1] is not None
        assert ts[1] >= ts[0]


class TestLoopDetectionWiring:
    def test_repeated_identical_failures_detected(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="ld", task_id="t")
        for _ in range(3):
            ctx.record_action("call_api", Outcome.FAILURE)
        result = ctx.detect_loop()
        assert isinstance(result, LoopDetectionResult)
        assert result.detected is True

    def test_varied_actions_not_detected(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="var", task_id="t")
        for action in ("search", "read", "write", "call"):
            ctx.record_action(action, Outcome.SUCCESS)
        assert ctx.detect_loop().detected is False

    def test_advancing_progress_exempts_repetition(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="adv", task_id="t")
        for i in range(4):
            ctx.record_action("chunk_process", Outcome.SUCCESS,
                               task_progress=0.25 * i)
        assert ctx.detect_loop().detected is False

    def test_stalled_progress_repetition_detected(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="stall", task_id="t")
        for _ in range(4):
            ctx.record_action("chunk_process", Outcome.SUCCESS,
                               task_progress=0.5)
        assert ctx.detect_loop().detected is True

    def test_detect_loop_returns_continue_when_clean(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="clean", task_id="t")
        ctx.record_action("unique", Outcome.SUCCESS)
        result = ctx.detect_loop()
        assert result.detected is False
        assert result.recommended_action == RecommendedAction.CONTINUE

    def test_action_event_carries_progress(self) -> None:
        ctx = AgentExecutionAdapter().create_context(agent_id="pe", task_id="t")
        ctx.record_action("step", Outcome.SUCCESS, task_progress=0.75)
        assert ctx.action_history[0].task_progress == 0.75
