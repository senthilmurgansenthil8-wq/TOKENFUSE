"""
Tests for the Phase 2 autonomous agent package (app.agent).

Covers planning, tool registry, gateway adapter, runtime-decision
mapping, and end-to-end agent runs including bounded retries, NUDGE /
THROTTLE (fake sleeper), TRIP/RECOVER stopping, loop detection,
context isolation, LLM gateway integration and max-steps termination.

Only the mock-v1 provider is used (no real vendor LLM exists here).
"""

from __future__ import annotations

from typing import List, Optional

import pytest

from app.agent import (
    AgentConfig,
    AgentGatewayAdapter,
    AgentRunStatus,
    AutonomousAgent,
    SubTaskStatus,
    TaskPlanner,
    ToolRegistry,
)
from app.agent.runtime_decisions import (
    AgentAction,
    RuntimeEffect,
    effect_from_decision_result,
    effect_from_exception,
    effect_from_loop_result,
    effect_from_signals,
)
from app.engines.agent_session import AgentExecutionAdapter
from app.engines.decision import Decision, DecisionInput, decide
from app.engines.intervention import InterventionConfig, build_intervention
from app.engines.loop_detector import (
    LoopDetectionResult,
    Outcome,
    RecommendedAction,
)
from app.gateway import InterventionBlockedError
from app.gateway.types import GatewayRequest, GatewayResponse
from app.models import Message, Role, TokenUsage


# ---------------------------------------------------------------------------
# Helpers / stubs
# ---------------------------------------------------------------------------

class FakeSleeper:
    def __init__(self) -> None:
        self.calls: List[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _loop(action: RecommendedAction, *, detected: bool = True):
    return LoopDetectionResult(
        detected=detected,
        confidence=1.0 if detected else 0.0,
        reason="test loop",
        repetition_count=7 if detected else 0,
        recommended_action=action,
    )


def _throttle_error(delay: float = 0.5) -> InterventionBlockedError:
    cfg = InterventionConfig(
        throttle_base_delay_seconds=delay, throttle_max_delay_seconds=30.0
    )
    intervention = build_intervention(
        decide(DecisionInput(cost_spike_factor=5.0)), config=cfg
    )
    assert intervention.decision == Decision.THROTTLE
    return InterventionBlockedError(intervention.message, intervention=intervention)


def _intervention_error(signals: DecisionInput) -> InterventionBlockedError:
    intervention = build_intervention(decide(signals))
    return InterventionBlockedError(intervention.message, intervention=intervention)


def _recover_error() -> InterventionBlockedError:
    exc = _intervention_error(
        DecisionInput(loop_result=_loop(RecommendedAction.ESCALATE))
    )
    assert exc.intervention.decision == Decision.RECOVER
    assert exc.intervention.recovery_action == "clear_loop_history"
    return exc


class _ScriptedDispatch:
    """Stub dispatch playing a script: recover/trip/throttle/ok per call."""

    def __init__(self, script: List[str], content: str = "scripted reply") -> None:
        self.script = list(script)
        self.content = content
        self.requests: List[GatewayRequest] = []
        self.signals_seen: List[Optional[DecisionInput]] = []

    def __call__(self, request, *, signals=None) -> GatewayResponse:
        self.requests.append(request)
        self.signals_seen.append(signals)
        action = self.script.pop(0) if self.script else "ok"
        if action == "recover":
            raise _recover_error()
        if action == "trip":
            raise _intervention_error(DecisionInput(budget_remaining_pct=0.0))
        if action == "throttle":
            raise _throttle_error(0.5)
        return GatewayResponse(
            message=Message(role=Role.assistant, content=self.content),
            usage=TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            provider_name="stub-provider",
            model_name="mock-v1",
        )


class _CapturingDispatch:
    """Stub dispatch recording requests + signals; can throttle N times."""

    def __init__(self, *, throttle_times: int = 0, content: str = "stub reply") -> None:
        self.requests: List[GatewayRequest] = []
        self.signals_seen: List[Optional[DecisionInput]] = []
        self.throttle_times = throttle_times
        self.content = content

    def __call__(self, request, *, signals=None) -> GatewayResponse:
        self.requests.append(request)
        self.signals_seen.append(signals)
        if self.throttle_times > 0:
            self.throttle_times -= 1
            raise _throttle_error(0.5)
        return GatewayResponse(
            message=Message(role=Role.assistant, content=self.content),
            usage=TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            provider_name="stub-provider",
            model_name="mock-v1",
        )


def _agent_with_stub(stub, *, sleeper=None, config=None) -> AutonomousAgent:
    gateway = AgentGatewayAdapter(AgentExecutionAdapter(dispatch_fn=stub))
    return AutonomousAgent(
        config=config,
        gateway_adapter=gateway,
        sleeper=sleeper or FakeSleeper(),
    )


def _real_agent(*, sleeper=None, config=None) -> AutonomousAgent:
    return AutonomousAgent(
        config=config, gateway_adapter=AgentGatewayAdapter(), sleeper=sleeper or FakeSleeper()
    )


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

class TestAgentConfig:
    def test_defaults(self) -> None:
        cfg = AgentConfig()
        assert cfg.max_steps >= 1
        assert cfg.max_retries >= 0
        assert cfg.model == "mock-v1"
        assert cfg.max_tokens >= 1

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_steps": 0},
            {"max_retries": -1},
            {"max_tokens": 0},
            {"model": ""},
            {"throttle_delay_seconds": -1.0},
        ],
    )
    def test_invalid_values_rejected(self, kwargs) -> None:
        with pytest.raises(ValueError):
            AgentConfig(**kwargs)


# ---------------------------------------------------------------------------
# Task planner
# ---------------------------------------------------------------------------

class TestTaskPlanner:
    def test_lines_become_subtasks_in_order(self) -> None:
        plan = TaskPlanner().plan("first step\nsecond step\nthird step")
        assert [s.description for s in plan.subtasks] == [
            "first step", "second step", "third step",
        ]
        assert [s.id for s in plan.subtasks] == ["step-1", "step-2", "step-3"]
        assert all(s.status == SubTaskStatus.PENDING for s in plan.subtasks)
        assert plan.progress == 0.0

    def test_semicolon_and_then_separators(self) -> None:
        plan = TaskPlanner().plan("do a; do b then do c")
        assert [s.description for s in plan.subtasks] == ["do a", "do b", "do c"]

    def test_tool_prefix_parsed(self) -> None:
        plan = TaskPlanner().plan("echo: hello there\nllm: explain routing")
        assert plan.subtasks[0].tool_name == "echo"
        assert plan.subtasks[0].description == "hello there"
        assert plan.subtasks[1].tool_name == "llm"
        assert plan.subtasks[1].is_llm_step is True

    def test_default_tool_applied_without_prefix(self) -> None:
        plan = TaskPlanner().plan("plain step", default_tool="echo")
        assert plan.subtasks[0].tool_name == "echo"

    def test_bullets_and_numbering_stripped(self) -> None:
        plan = TaskPlanner().plan("- one\n2. two")
        assert [s.description for s in plan.subtasks] == ["one", "two"]

    def test_list_input(self) -> None:
        plan = TaskPlanner().plan(["a", "b"])
        assert plan.total == 2

    def test_empty_task_rejected(self) -> None:
        with pytest.raises(ValueError):
            TaskPlanner().plan("   \n  ")

    def test_next_pending_and_progress_and_transitions(self) -> None:
        plan = TaskPlanner().plan("one\ntwo")
        assert plan.next_pending().id == "step-1"
        plan.mark_running("step-1")
        plan.mark_completed("step-1", "done")
        assert plan.progress == 0.5
        assert plan.next_pending().id == "step-2"
        plan.mark_failed("step-2", "boom")
        assert plan.is_complete is True
        assert plan.failed_count == 1
        assert plan.next_pending() is None


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

class TestToolRegistry:
    def test_register_and_dispatch(self) -> None:
        registry = ToolRegistry()
        registry.register("shout", lambda args: str(args["text"]).upper())
        result = registry.dispatch("shout", {"text": "hi"})
        assert result.success is True
        assert result.output == "HI"
        assert "shout" in registry.names()

    def test_duplicate_registration_rejected(self) -> None:
        registry = ToolRegistry()
        registry.register("x", lambda args: 1)
        with pytest.raises(ValueError):
            registry.register("x", lambda args: 2)

    def test_invalid_registration_rejected(self) -> None:
        registry = ToolRegistry()
        with pytest.raises(ValueError):
            registry.register("", lambda args: 1)
        with pytest.raises(ValueError):
            registry.register("x", "not-callable")  # type: ignore[arg-type]

    def test_unknown_tool_returns_structured_failure(self) -> None:
        result = ToolRegistry().dispatch("ghost", {})
        assert result.success is False
        assert "ghost" in (result.error or "")

    def test_tool_exception_returns_structured_failure(self) -> None:
        registry = ToolRegistry()
        def boom(args):
            raise RuntimeError("kaboom")
        registry.register("boom", boom)
        result = registry.dispatch("boom", {})
        assert result.success is False
        assert "kaboom" in (result.error or "")

    def test_mock_tools(self) -> None:
        registry = ToolRegistry.with_mock_tools()
        assert registry.dispatch("echo", {"text": "abc"}).output == "abc"
        assert registry.dispatch("upper", {"text": "abc"}).output == "ABC"
        assert registry.dispatch("always_fail", {}).success is False
        flaky = registry.dispatch("flaky", {"text": "x"})
        assert flaky.success is False
        assert registry.dispatch("flaky", {"text": "x"}).output == "x"


# ---------------------------------------------------------------------------
# Runtime decisions mapping
# ---------------------------------------------------------------------------

class TestRuntimeDecisions:
    def test_allow(self) -> None:
        effect = effect_from_signals(DecisionInput())
        assert effect.decision == Decision.ALLOW
        assert effect.allowed is True
        assert effect.action == AgentAction.PROCEED

    def test_optimize_allowed(self) -> None:
        effect = effect_from_signals(DecisionInput(cost_spike_factor=1.6))
        assert effect.decision == Decision.OPTIMIZE
        assert effect.allowed is True

    def test_nudge_allowed_and_distinct_from_throttle(self) -> None:
        nudge = effect_from_signals(DecisionInput(budget_remaining_pct=0.2))
        throttle = effect_from_signals(DecisionInput(cost_spike_factor=5.0))
        assert nudge.decision == Decision.NUDGE
        assert nudge.allowed is True
        assert nudge.action == AgentAction.PROCEED_WITH_WARNING
        assert nudge.throttle_delay_seconds is None
        assert throttle.decision == Decision.THROTTLE
        assert throttle.allowed is False
        assert throttle.action == AgentAction.WAIT_AND_RETRY
        assert throttle.throttle_delay_seconds is not None

    def test_recover_from_loop_escalate(self) -> None:
        effect = effect_from_loop_result(_loop(RecommendedAction.ESCALATE))
        assert effect.decision == Decision.RECOVER
        assert effect.allowed is False
        assert effect.must_stop is True
        assert effect.recovery_action == "clear_loop_history"

    def test_trip_from_loop_abort_and_budget_zero(self) -> None:
        assert effect_from_loop_result(
            _loop(RecommendedAction.ABORT)
        ).decision == Decision.TRIP
        assert effect_from_signals(
            DecisionInput(budget_remaining_pct=0.0)
        ).decision == Decision.TRIP

    def test_throttle_from_loop_backoff(self) -> None:
        effect = effect_from_loop_result(_loop(RecommendedAction.BACKOFF))
        assert effect.decision == Decision.THROTTLE
        assert effect.is_throttle is True

    def test_blocked_exception_preserves_intervention(self) -> None:
        exc = _throttle_error(0.5)
        effect = effect_from_exception(exc)
        assert effect.decision == Decision.THROTTLE
        assert effect.allowed is False
        assert effect.throttle_delay_seconds == 0.5

    def test_generic_exception_never_becomes_allow(self) -> None:
        effect = effect_from_exception(RuntimeError("boom"))
        assert effect.decision is None
        assert effect.allowed is False
        assert effect.action == AgentAction.FAIL
        assert effect.error_type == "RuntimeError"

    def test_decision_result_mapping_keeps_signals(self) -> None:
        result = decide(DecisionInput(cost_spike_factor=2.5))
        effect = effect_from_decision_result(result)
        assert effect.decision == Decision.NUDGE
        assert "cost_spike_moderate" in effect.contributing_signals


# ---------------------------------------------------------------------------
# Gateway adapter
# ---------------------------------------------------------------------------

class TestAgentGatewayAdapter:
    def test_context_create_get_and_progress(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="g-a", task_id="g-t")
        assert gateway.get_context(agent_id="g-a", task_id="g-t") is ctx
        gateway.set_progress(ctx, 0.75)
        assert gateway.progress(ctx) == 0.75

    def test_record_tool_outcome_bool_and_enum(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="rec-a", task_id="rec-t")
        gateway.record_tool_outcome(ctx, "echo", True, task_progress=0.5)
        gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        history = ctx.action_history
        assert history[0].action_id == "tool:echo"
        assert history[0].outcome == Outcome.SUCCESS
        assert history[1].outcome == Outcome.FAILURE

    def test_stalled_progress_detected_and_advancing_exempt(self) -> None:
        gateway = AgentGatewayAdapter()
        stalled = gateway.create_context(agent_id="stall-a", task_id="stall-t")
        for _ in range(4):
            gateway.record_tool_outcome(
                stalled, "echo", Outcome.SUCCESS, task_progress=0.5
            )
        assert gateway.detect_loop(stalled).detected is True

        advancing = gateway.create_context(agent_id="adv-a", task_id="adv-t")
        for i in range(4):
            gateway.record_tool_outcome(
                advancing, "echo", Outcome.SUCCESS, task_progress=0.25 * i
            )
        assert gateway.detect_loop(advancing).detected is False

    def test_execute_llm_real_gateway_and_last_effect(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="llm-a", task_id="llm-t")
        response = gateway.execute_llm(
            ctx, messages=[Message(role=Role.user, content="routing?")],
            model="mock-v1", max_tokens=32,
        )
        assert response.provider_name == "mock-provider"
        assert isinstance(gateway.last_effect, RuntimeEffect)
        assert gateway.last_effect.decision == Decision.ALLOW

    def test_execute_llm_blocked_sets_last_effect_and_reraises(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="blk-a", task_id="blk-t")
        with pytest.raises(InterventionBlockedError):
            gateway.execute_llm(
                ctx,
                messages=[Message(role=Role.user, content="x")],
                signals=DecisionInput(loop_result=_loop(RecommendedAction.ABORT)),
            )
        assert gateway.last_effect is not None
        assert gateway.last_effect.decision == Decision.TRIP
        assert gateway.last_effect.allowed is False

    def test_execute_llm_forwards_loop_signal_to_stub(self) -> None:
        stub = _CapturingDispatch()
        gateway = AgentGatewayAdapter(AgentExecutionAdapter(dispatch_fn=stub))
        ctx = gateway.create_context(agent_id="fwd-a", task_id="fwd-t")
        gateway.execute_llm(
            ctx, messages=[Message(role=Role.user, content="x")]
        )
        assert stub.signals_seen[0] is not None
        assert stub.signals_seen[0].loop_result is not None


# ---------------------------------------------------------------------------
# Autonomous agent end-to-end
# ---------------------------------------------------------------------------

class TestAutonomousAgent:
    def test_successful_tool_run(self) -> None:
        agent = _real_agent()
        result = agent.run(
            "echo: hello\nupper: abc", agent_id="run-a", task_id="run-t"
        )
        assert result.status == AgentRunStatus.COMPLETED
        assert result.outputs == ["hello", "ABC"]
        assert result.progress == 1.0
        assert len(result.history) == 2
        assert all(h.success for h in result.history)

    def test_successful_llm_run_real_gateway(self) -> None:
        agent = _real_agent()
        result = agent.run(
            "Explain TOKENFUSE routing", agent_id="llmrun-a", task_id="llmrun-t"
        )
        assert result.status == AgentRunStatus.COMPLETED
        assert result.outputs and len(result.outputs[0]) > 0
        assert result.history[0].decision == Decision.ALLOW

    def test_llm_gateway_integration_request_fields(self) -> None:
        stub = _CapturingDispatch()
        agent = _agent_with_stub(stub)
        result = agent.run(
            "Explain routing", agent_id="int-a", task_id="int-t"
        )
        assert result.status == AgentRunStatus.COMPLETED
        request = stub.requests[0]
        assert request.agent_id == "int-a"
        assert request.task_id == "int-t"
        assert request.model == "mock-v1"
        assert request.messages[0].content == "Explain routing"
        # Live loop signal reached the gateway dispatch.
        assert stub.signals_seen[0] is not None
        assert stub.signals_seen[0].loop_result is not None

    def test_failed_tool_execution_bounded_retries(self) -> None:
        agent = _real_agent(config=AgentConfig(max_retries=2))
        result = agent.run(
            "always_fail: x", agent_id="fail-a", task_id="fail-t"
        )
        assert result.status == AgentRunStatus.FAILED
        assert result.plan.subtasks[0].status == SubTaskStatus.FAILED
        assert result.history[0].attempts == 3  # 1 initial + 2 retries
        assert "always fails" in (result.history[0].error or "")

    def test_zero_retries_means_single_attempt(self) -> None:
        agent = _real_agent(config=AgentConfig(max_retries=0))
        result = agent.run("always_fail: x", agent_id="zr-a", task_id="zr-t")
        assert result.history[0].attempts == 1

    def test_flaky_tool_succeeds_within_retries(self) -> None:
        agent = _real_agent(config=AgentConfig(max_retries=2))
        result = agent.run("flaky: retryme", agent_id="fl-a", task_id="fl-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.history[0].attempts == 2
        assert result.outputs == ["retryme"]

    def test_unknown_tool_fails_step(self) -> None:
        # Phase 4 Fix 6: an unknown "<word>:" prefix is now an ordinary
        # LLM step; unknown tools are reached via default_tool instead.
        agent = _real_agent()
        result = agent.run(
            "do the thing", agent_id="unk-a", task_id="unk-t",
            default_tool="bogus_tool",
        )
        assert result.status == AgentRunStatus.FAILED
        assert "unknown tool" in (result.history[0].error or "")

    def test_nudge_proceeds_with_warning(self) -> None:
        sleeper = FakeSleeper()
        agent = _real_agent(sleeper=sleeper)
        result = agent.run(
            "Explain routing",
            agent_id="nudge-a",
            task_id="nudge-t",
            signals=DecisionInput(budget_remaining_pct=0.2),
        )
        assert result.status == AgentRunStatus.COMPLETED
        assert any("NUDGE" in w for w in result.warnings)
        assert result.history[0].decision == Decision.NUDGE
        assert sleeper.calls == []

    def test_throttle_then_success_with_fake_sleeper(self) -> None:
        stub = _CapturingDispatch(throttle_times=1)
        sleeper = FakeSleeper()
        agent = _agent_with_stub(stub, sleeper=sleeper)
        result = agent.run("Explain routing", agent_id="th-a", task_id="th-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.outputs == ["stub reply"]
        assert sleeper.calls == [0.5]
        assert result.history[0].attempts == 2

    def test_persistent_throttle_bounded_retries(self) -> None:
        stub = _CapturingDispatch(throttle_times=99)
        sleeper = FakeSleeper()
        agent = _agent_with_stub(
            stub, sleeper=sleeper, config=AgentConfig(max_retries=2)
        )
        result = agent.run("Explain routing", agent_id="pth-a", task_id="pth-t")
        assert result.status == AgentRunStatus.FAILED
        assert result.history[0].attempts == 3
        assert len(stub.requests) == 3
        assert sleeper.calls == [0.5, 0.5]  # slept only before a retry

    def test_trip_stops_run_and_leaves_rest_pending(self) -> None:
        agent = _real_agent()
        result = agent.run(
            "explain one; explain two",
            agent_id="trip-a",
            task_id="trip-t",
            signals=DecisionInput(budget_remaining_pct=0.0),
        )
        assert result.status == AgentRunStatus.STOPPED
        assert result.plan.subtasks[0].status == SubTaskStatus.FAILED
        assert result.plan.subtasks[1].status == SubTaskStatus.PENDING
        assert len(result.history) == 1

    def test_preseeded_loop_abort_blocks_first_llm_step(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="pre-a", task_id="pre-t")
        for _ in range(6):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        agent = AutonomousAgent(gateway_adapter=gateway, sleeper=FakeSleeper())
        result = agent.run("Explain routing", agent_id="pre-a", task_id="pre-t")
        assert result.status == AgentRunStatus.STOPPED
        assert result.history[0].decision == Decision.TRIP

    def test_loop_detection_stops_repeated_failures(self) -> None:
        agent = _real_agent(config=AgentConfig(max_steps=20, max_retries=0))
        task = "\n".join(["always_fail: x"] * 8)
        result = agent.run(task, agent_id="looprun-a", task_id="looprun-t")
        assert result.status == AgentRunStatus.STOPPED
        assert "loop_abort" in result.reason
        assert len(result.history) == 6  # 6 consecutive failures -> ABORT
        assert result.plan.failed_count == 6
        pending = [s for s in result.plan.subtasks if s.status == SubTaskStatus.PENDING]
        assert len(pending) == 2

    def test_max_steps_termination(self) -> None:
        agent = _real_agent(config=AgentConfig(max_steps=2))
        result = agent.run(
            "echo: a\necho: b\necho: c\necho: d",
            agent_id="ms-a",
            task_id="ms-t",
        )
        assert result.status == AgentRunStatus.STOPPED
        assert "max_steps" in result.reason
        assert len(result.history) == 2
        assert result.progress == 0.5

    def test_agent_task_context_isolation(self) -> None:
        agent = _real_agent()
        r1 = agent.run("echo: one", agent_id="iso-a", task_id="iso-t1")
        r2 = agent.run("echo: two", agent_id="iso-a", task_id="iso-t2")
        r3 = agent.run("echo: three", agent_id="iso-b", task_id="iso-t1")
        assert r1.outputs == ["one"] and r2.outputs == ["two"] and r3.outputs == ["three"]
        gw = agent.gateway
        c1 = gw.get_context(agent_id="iso-a", task_id="iso-t1")
        c2 = gw.get_context(agent_id="iso-a", task_id="iso-t2")
        c3 = gw.get_context(agent_id="iso-b", task_id="iso-t1")
        assert c1 is not None and c2 is not None and c3 is not None
        assert [e.action_id for e in c1.action_history] == ["tool:echo"]
        assert [e.action_id for e in c2.action_history] == ["tool:echo"]
        # Loop/progress state does not leak between contexts.
        assert c1.task_progress == 1.0 and c3.task_progress == 1.0

    def test_mixed_tool_and_llm_run(self) -> None:
        stub = _CapturingDispatch(content="llm answer")
        agent = _agent_with_stub(stub)
        result = agent.run(
            "echo: gather\nexplain the thing\nupper: done",
            agent_id="mix-a",
            task_id="mix-t",
        )
        assert result.status == AgentRunStatus.COMPLETED
        assert result.outputs == ["gather", "llm answer", "DONE"]
        assert len(stub.requests) == 1

    def test_four_successful_llm_steps_complete_without_false_loop(self) -> None:
        """Phase 4 Fix 1: advancing progress exempts productive LLM calls."""
        agent = _real_agent()
        task = (
            "Explain routing\nExplain budgets\nExplain loops\nExplain costs"
        )
        result = agent.run(task, agent_id="fix1-a", task_id="fix1-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.progress == 1.0
        assert len(result.outputs) == 4
        assert len(result.history) == 4
        assert all(h.success for h in result.history)
        ctx = agent.gateway.get_context(agent_id="fix1-a", task_id="fix1-t")
        assert ctx is not None
        progresses = [e.task_progress for e in ctx.action_history]
        assert progresses == [0.25, 0.5, 0.75, 1.0]

    def test_empty_task_rejected(self) -> None:
        agent = _real_agent()
        with pytest.raises(ValueError):
            agent.run("   ", agent_id="empty-a", task_id="empty-t")

    def test_generated_task_id(self) -> None:
        agent = _real_agent()
        result = agent.run("echo: hi", agent_id="gen-a")
        assert result.task_id.startswith("task-")
        assert result.status == AgentRunStatus.COMPLETED


# ---------------------------------------------------------------------------
# Phase 4 fixes
# ---------------------------------------------------------------------------

class TestPhase4Recover:
    def test_recover_clears_history_then_successful_retry(self) -> None:
        stub = _ScriptedDispatch(["recover", "ok"], content="recovered")
        agent = _agent_with_stub(stub)
        result = agent.run("Explain routing", agent_id="fx2-a", task_id="fx2-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.outputs == ["recovered"]
        assert result.history[0].attempts == 2
        assert any("RECOVER" in w for w in result.warnings)
        assert len(result.history[0].attempt_errors) == 1
        ctx = agent.gateway.get_context(agent_id="fx2-a", task_id="fx2-t")
        assert ctx is not None
        # Audit history preserved across the clear; both attempts recorded.
        assert [e.outcome for e in ctx.action_history] == [
            Outcome.FAILURE, Outcome.SUCCESS,
        ]

    def test_recover_exhaustion_safe_stop(self) -> None:
        stub = _ScriptedDispatch(["recover"] * 99)
        agent = _agent_with_stub(
            stub, config=AgentConfig(max_retries=2)
        )
        result = agent.run("Explain routing", agent_id="fx2x-a", task_id="fx2x-t")
        assert result.status == AgentRunStatus.STOPPED
        assert result.history[0].attempts == 3
        assert len(stub.requests) == 3
        assert result.history[0].decision == Decision.RECOVER
        assert result.history[0].decision_source == "gateway_blocked"

    def test_clear_loop_history_preserves_audit(self) -> None:
        gateway = AgentGatewayAdapter()
        ctx = gateway.create_context(agent_id="clr-a", task_id="clr-t")
        for _ in range(3):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        assert ctx.detect_loop().detected is True
        ctx.clear_loop_history()
        assert len(ctx.action_history) == 3  # audit preserved
        assert ctx.detect_loop().recommended_action == RecommendedAction.CONTINUE


class TestPhase4LoopProtection:
    def test_live_abort_prevents_tool_execution(self) -> None:
        calls: List[str] = []
        registry = ToolRegistry()
        registry.register(
            "count_echo", lambda args: calls.append(args["text"]) or args["text"]
        )
        gateway = AgentGatewayAdapter()
        agent = AutonomousAgent(
            gateway_adapter=gateway, tool_registry=registry,
            sleeper=FakeSleeper(),
        )
        ctx = gateway.create_context(agent_id="fx3-a", task_id="fx3-t")
        for _ in range(6):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        result = agent.run("count_echo: hi", agent_id="fx3-a", task_id="fx3-t")
        assert result.status == AgentRunStatus.STOPPED
        assert calls == []
        assert result.outputs == []
        assert result.history[0].attempts == 0
        assert result.history[0].decision == Decision.TRIP

    def test_live_abort_cannot_be_overridden_by_continue(self) -> None:
        stub = _CapturingDispatch()
        gateway = AgentGatewayAdapter(AgentExecutionAdapter(dispatch_fn=stub))
        agent = AutonomousAgent(gateway_adapter=gateway, sleeper=FakeSleeper())
        ctx = gateway.create_context(agent_id="fx3b-a", task_id="fx3b-t")
        for _ in range(6):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        cont = _loop(RecommendedAction.CONTINUE, detected=False)
        result = agent.run(
            "Explain routing", agent_id="fx3b-a", task_id="fx3b-t",
            signals=DecisionInput(loop_result=cont),
        )
        assert result.status == AgentRunStatus.STOPPED
        assert stub.requests == []  # gate stopped before any LLM call

    def test_live_loop_wins_in_adapter_signals(self) -> None:
        stub = _CapturingDispatch()
        gateway = AgentGatewayAdapter(AgentExecutionAdapter(dispatch_fn=stub))
        ctx = gateway.create_context(agent_id="fx3c-a", task_id="fx3c-t")
        for _ in range(6):
            gateway.record_tool_outcome(ctx, "echo", Outcome.FAILURE)
        cont = _loop(RecommendedAction.CONTINUE, detected=False)
        gateway.execute_llm(
            ctx, messages=[Message(role=Role.user, content="x")],
            signals=DecisionInput(loop_result=cont),
        )
        seen = stub.signals_seen[0]
        assert seen is not None and seen.loop_result is not None
        assert seen.loop_result.recommended_action == RecommendedAction.ABORT

    def test_repeated_failures_stop_at_abort_within_retries(self) -> None:
        agent = _real_agent(config=AgentConfig(max_retries=10, max_steps=10))
        result = agent.run("always_fail: x", agent_id="fx3d-a", task_id="fx3d-t")
        assert result.status == AgentRunStatus.STOPPED
        assert "loop_abort" in result.reason
        assert result.history[0].attempts == 6  # ABORT at 6 consec failures
        assert len(result.history[0].attempt_errors) == 6

    def test_legitimate_retry_still_works(self) -> None:
        agent = _real_agent(config=AgentConfig(max_retries=2))
        result = agent.run("flaky: retryme", agent_id="fx3e-a", task_id="fx3e-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.history[0].attempts == 2


class TestPhase4DecisionSource:
    def test_success_decision_is_derived_not_gateway_confirmed(self) -> None:
        stub = _CapturingDispatch()
        agent = _agent_with_stub(stub)
        result = agent.run("Explain routing", agent_id="fx4-a", task_id="fx4-t")
        assert result.history[0].decision == Decision.ALLOW
        assert result.history[0].decision_source == "derived_from_signals"

    def test_blocked_decision_source_is_gateway_blocked(self) -> None:
        stub = _ScriptedDispatch(["trip"])
        agent = _agent_with_stub(stub)
        result = agent.run("Explain routing", agent_id="fx4b-a", task_id="fx4b-t")
        assert result.status == AgentRunStatus.STOPPED
        assert result.history[0].decision == Decision.TRIP
        assert result.history[0].decision_source == "gateway_blocked"

    def test_runtime_effect_sources(self) -> None:
        derived = effect_from_signals(DecisionInput())
        assert derived.decision_source == "derived_from_signals"
        blocked = effect_from_exception(
            _intervention_error(DecisionInput(budget_remaining_pct=0.0))
        )
        assert blocked.decision_source == "gateway_blocked"
        generic = effect_from_exception(RuntimeError("boom"))
        assert generic.decision_source is None
        assert generic.allowed is False


class TestPhase4History:
    def test_throttle_then_success_records_warning(self) -> None:
        stub = _CapturingDispatch(throttle_times=1)
        sleeper = FakeSleeper()
        agent = _agent_with_stub(stub, sleeper=sleeper)
        result = agent.run("Explain routing", agent_id="fx5-a", task_id="fx5-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert any("THROTTLE" in w for w in result.warnings)
        assert len(result.history[0].attempt_errors) == 1
        assert "Throttl" in result.history[0].attempt_errors[0]

    def test_intermediate_retry_failures_in_history(self) -> None:
        agent = _real_agent()
        result = agent.run("flaky: retryme", agent_id="fx5b-a", task_id="fx5b-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.history[0].error is None
        assert len(result.history[0].attempt_errors) == 1
        assert "flaky" in result.history[0].attempt_errors[0]

    def test_sleeper_exception_structured_failed_result(self) -> None:
        stub = _ScriptedDispatch(["throttle"] * 99)

        def boom_sleeper(_seconds):
            raise RuntimeError("sleeper boom")

        agent = _agent_with_stub(stub, sleeper=boom_sleeper)
        result = agent.run("Explain routing", agent_id="fx5c-a", task_id="fx5c-t")
        assert result.status == AgentRunStatus.FAILED
        assert result.plan.subtasks[0].status == SubTaskStatus.FAILED
        assert result.plan.subtasks[0].status != SubTaskStatus.RUNNING
        assert "sleeper boom" in (result.history[0].error or "")


class TestPhase4PlannerPrefixes:
    def test_unknown_prefix_remains_llm_step(self) -> None:
        stub = _CapturingDispatch(content="llm answer")
        agent = _agent_with_stub(stub)
        result = agent.run(
            "Research: token costs", agent_id="fx6-a", task_id="fx6-t"
        )
        assert result.status == AgentRunStatus.COMPLETED
        assert result.plan.subtasks[0].tool_name is None
        assert stub.requests[0].messages[0].content == "Research: token costs"

    def test_known_prefix_dispatches_tool(self) -> None:
        agent = _real_agent()
        result = agent.run("echo: hello", agent_id="fx6b-a", task_id="fx6b-t")
        assert result.status == AgentRunStatus.COMPLETED
        assert result.plan.subtasks[0].tool_name == "echo"
        assert result.outputs == ["hello"]

    def test_planner_with_known_tools(self) -> None:
        plan = TaskPlanner(known_tools={"echo"}).plan(
            "Research: token costs\necho: hello"
        )
        assert plan.subtasks[0].tool_name is None
        assert plan.subtasks[0].description == "Research: token costs"
        assert plan.subtasks[1].tool_name == "echo"
        assert plan.subtasks[1].description == "hello"
