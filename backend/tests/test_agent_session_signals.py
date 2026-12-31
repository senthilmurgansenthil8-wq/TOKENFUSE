"""
Focused tests for optional decision-signal forwarding in
AgentExecutionAdapter.execute() (Phase 2, Step 1).

Verified against the actual gateway signature:
    dispatch(request, *, signals: DecisionInput | None = None, ...)
"""

from __future__ import annotations

from typing import List, Optional

import pytest

from app.engines.agent_session import AgentExecutionAdapter
from app.engines.decision import Decision, DecisionInput
from app.engines.loop_detector import (
    LoopDetectionResult,
    Outcome,
    RecommendedAction,
)
from app.gateway import InterventionBlockedError, ProviderError
from app.gateway.types import GatewayRequest, GatewayResponse
from app.models import Message, Role, TokenUsage


def _messages(content: str = "hello agent") -> List[Message]:
    return [Message(role=Role.user, content=content)]


def _loop_result(action: RecommendedAction, *, detected: bool = True):
    return LoopDetectionResult(
        detected=detected,
        confidence=1.0 if detected else 0.0,
        reason="test loop",
        repetition_count=7 if detected else 0,
        recommended_action=action,
    )


class _SignalStubDispatch:
    """Stub accepting the real dispatch() signals keyword."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: List[GatewayRequest] = []
        self.signals_seen: List[Optional[DecisionInput]] = []
        self.error = error

    def __call__(self, request, *, signals=None) -> GatewayResponse:
        self.calls.append(request)
        self.signals_seen.append(signals)
        if self.error is not None:
            raise self.error
        return GatewayResponse(
            message=Message(role=Role.assistant, content="stub reply"),
            usage=TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            provider_name="stub-provider",
            model_name="stub-v1",
        )


class _LegacyStubDispatch:
    """Pre-Phase-2 stub shape: exactly one positional argument."""

    def __init__(self) -> None:
        self.calls: List[GatewayRequest] = []

    def __call__(self, request: GatewayRequest) -> GatewayResponse:
        self.calls.append(request)
        return GatewayResponse(
            message=Message(role=Role.assistant, content="legacy reply"),
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            provider_name="stub-provider",
            model_name="stub-v1",
        )


class TestSignalForwarding:
    def test_signals_forwarded_to_dispatch(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="sig-a", task_id="sig-t")
        signals = DecisionInput(budget_remaining_pct=0.2, cost_spike_factor=2.5)
        adapter.execute(ctx, messages=_messages(), signals=signals)
        assert stub.signals_seen == [signals]
        assert ctx.action_history[0].outcome == Outcome.SUCCESS

    def test_loop_result_kwarg_builds_and_forwards_signals(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="loop-a", task_id="loop-t")
        loop = _loop_result(RecommendedAction.WARN, detected=False)
        adapter.execute(ctx, messages=_messages(), loop_result=loop)
        assert len(stub.signals_seen) == 1
        assert stub.signals_seen[0] is not None
        assert stub.signals_seen[0].loop_result is loop

    def test_individual_fields_merge_over_signals(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="merge-a", task_id="merge-t")
        base = DecisionInput(budget_remaining_pct=0.5, cost_spike_factor=1.0)
        adapter.execute(
            ctx, messages=_messages(), signals=base, budget_remaining_pct=0.0
        )
        seen = stub.signals_seen[0]
        assert seen is not None
        assert seen.budget_remaining_pct == 0.0
        assert seen.cost_spike_factor == 1.0

    def test_omitted_signals_preserve_legacy_single_arg_call(self) -> None:
        stub = _LegacyStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="legacy-a", task_id="legacy-t")
        adapter.execute(ctx, messages=_messages())
        assert len(stub.calls) == 1

    def test_zero_budget_is_treated_as_supplied(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="zero-a", task_id="zero-t")
        adapter.execute(ctx, messages=_messages(), budget_remaining_pct=0.0)
        assert stub.signals_seen[0] is not None
        assert stub.signals_seen[0].budget_remaining_pct == 0.0


class TestTaskProgressForwarding:
    """Phase 4 Fix 1: progress recorded on SUCCESS only."""

    def test_success_records_task_progress(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="prog-a", task_id="prog-t")
        adapter.execute(ctx, messages=_messages(), task_progress=0.5)
        assert ctx.action_history[0].outcome == Outcome.SUCCESS
        assert ctx.action_history[0].task_progress == 0.5
        assert ctx.task_progress == 0.5

    def test_failure_records_no_progress(self) -> None:
        stub = _SignalStubDispatch(error=ProviderError("down"))
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="prog-f", task_id="prog-ft")
        with pytest.raises(ProviderError):
            adapter.execute(ctx, messages=_messages(), task_progress=0.9)
        assert ctx.action_history[0].outcome == Outcome.FAILURE
        assert ctx.action_history[0].task_progress is None
        assert ctx.task_progress is None

    def test_omitted_progress_preserves_previous_behaviour(self) -> None:
        stub = _SignalStubDispatch()
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="prog-n", task_id="prog-nt")
        adapter.execute(ctx, messages=_messages())
        assert ctx.action_history[0].task_progress is None


class TestBlockedIntervention:
    def test_loop_abort_signal_trips_real_gateway(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="trip-a", task_id="trip-t")
        loop = _loop_result(RecommendedAction.ABORT)
        with pytest.raises(InterventionBlockedError) as excinfo:
            adapter.execute(
                ctx,
                messages=_messages(),
                signals=DecisionInput(loop_result=loop),
            )
        assert excinfo.value.intervention.decision == Decision.TRIP
        assert excinfo.value.intervention.allowed is False
        assert ctx.action_history[0].outcome == Outcome.FAILURE

    def test_budget_zero_signal_trips_real_gateway(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="btrip-a", task_id="btrip-t")
        with pytest.raises(InterventionBlockedError) as excinfo:
            adapter.execute(
                ctx, messages=_messages(), budget_remaining_pct=0.0
            )
        assert excinfo.value.intervention.decision == Decision.TRIP

    def test_nudge_signal_still_executes_real_gateway(self) -> None:
        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="nudge-a", task_id="nudge-t")
        response = adapter.execute(
            ctx, messages=_messages("nudge me"), budget_remaining_pct=0.2
        )
        assert response.provider_name == "mock-provider"
        assert ctx.action_history[0].outcome == Outcome.SUCCESS

    def test_stub_exception_with_signals_reraises_verbatim(self) -> None:
        stub = _SignalStubDispatch(error=ProviderError("provider down"))
        adapter = AgentExecutionAdapter(dispatch_fn=stub)
        ctx = adapter.create_context(agent_id="err-a", task_id="err-t")
        with pytest.raises(ProviderError):
            adapter.execute(
                ctx,
                messages=_messages(),
                signals=DecisionInput(cost_spike_factor=2.5),
            )
        assert len(stub.calls) == 1
        assert ctx.action_history[0].outcome == Outcome.FAILURE
